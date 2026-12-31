#!/usr/bin/env python3
"""벤츠 모니터 - 소식 수집 스크립트 (Python 3 표준 라이브러리만 사용)

GitHub Actions가 약 10분마다 실행해서 data/*.json 파일을 만듭니다.

내 컴퓨터에서 직접 실행:
  python3 scripts/fetch.py                 → data/ 폴더에 한 번 수집
  python3 scripts/fetch.py --serve         → 2분마다 수집 + http://localhost:8787 에서 화면 보기

토큰(선택)은 환경변수로 받습니다. GitHub에서는 Settings → Secrets 에 넣습니다.
  THREADS_TOKEN               쓰레드 API 토큰
  IG_USER_ID, IG_TOKEN        인스타그램 비즈니스 계정 ID, 그래프 API 토큰
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept-Language": "ko-KR,ko;q=0.9",
        # 유튜브 쿠키 동의 화면(해외 서버에서 접속 시) 건너뛰기
        "Cookie": "CONSENT=YES+cb; SOCS=CAI",
    })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def load_raw(prev_base, name):
    """이전에 만든 data/<name>.json 전체. 없으면 {}."""
    if not prev_base:
        return {}
    try:
        prev_base = str(prev_base)
        if prev_base.startswith("http"):
            raw = http_get(f"{prev_base.rstrip('/')}/{name}.json?t={int(time.time())}")
        else:
            raw = (Path(prev_base) / f"{name}.json").read_text(encoding="utf-8")
        return json.loads(raw)
    except Exception:
        return {}


def load_prev(prev_base, name):
    """이전에 수집한 결과. 유튜브의 '3시간 전' 같은 상대 시간을 처음 본 시각으로 고정하는 데 씁니다."""
    return {x["id"]: x for x in load_raw(prev_base, name).get("items", []) if "id" in x}


# ───────────────────────── 뉴스 (Google 뉴스 RSS) ─────────────────────────
def fetch_news(keywords):
    items, seen = [], set()
    for kw in keywords:
        q = urllib.parse.quote(f'"{kw}" when:7d')
        root = ET.fromstring(http_get(f"https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"))
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            src_el = it.find("source")
            source = src_el.text.strip() if src_el is not None and src_el.text else ""
            if source.startswith("http"):   # 언론사 이름 대신 주소가 오는 경우 → 도메인만
                source = re.sub(r"^https?://(www\.)?", "", source).split("/")[0]
            if source and title.endswith(" - " + source):
                title = title[: -len(" - " + source)]
            key = re.sub(r"\W", "", title)[:40]
            if key in seen:
                continue
            seen.add(key)
            try:
                ts = parsedate_to_datetime(it.findtext("pubDate")).timestamp()
            except Exception:
                ts = time.time()
            items.append({"id": "n_" + (it.findtext("guid") or title)[-40:], "type": "news",
                          "title": title, "source": source, "url": it.findtext("link"),
                          "ts": ts, "keyword": kw})
    items.sort(key=lambda x: -x["ts"])
    return items[:200]


# ───────────────────────── 유튜브 (검색 결과 페이지) ─────────────────────────
REL = [(r"(\d+)\s*초", 1), (r"(\d+)\s*분", 60), (r"(\d+)\s*시간", 3600), (r"(\d+)\s*일", 86400),
       (r"(\d+)\s*주", 604800), (r"(\d+)\s*개월", 2592000), (r"(\d+)\s*년", 31536000),
       (r"(\d+)\s*second", 1), (r"(\d+)\s*minute", 60), (r"(\d+)\s*hour", 3600),
       (r"(\d+)\s*day", 86400), (r"(\d+)\s*week", 604800), (r"(\d+)\s*month", 2592000)]


def rel_to_ts(text):
    for pat, mul in REL:
        m = re.search(pat, text or "")
        if m:
            return time.time() - int(m.group(1)) * mul
    return None


def _txt(o):
    if not o:
        return ""
    if "simpleText" in o:
        return o["simpleText"]
    return "".join(r.get("text", "") for r in o.get("runs", []))


def _views_int(text):
    """'조회수 268,828회' → 268828 (실시간 방송 '명 시청 중'은 제외)"""
    if not text or "시청" in text:
        return None
    d = re.sub(r"[^0-9]", "", text)
    return int(d) if d else (0 if "없음" in text else None)


def _walk(o, out):
    if isinstance(o, dict):
        if "videoRenderer" in o:
            out.append(o["videoRenderer"])
            return
        for v in o.values():
            _walk(v, out)
    elif isinstance(o, list):
        for v in o:
            _walk(v, out)


HANGUL = re.compile(r"[가-힣]")

# ── 영업사원 채널 판별 ──
DEFAULT_SALES_WORDS = ["부장", "차장", "과장", "팀장", "실장", "딜러", "영업", "세일즈",
                       "컨설턴트", "판매왕", "카마스터", "한성자동차", "효성", "더클래스", "KCC오토",
                       "중앙모터스", "스타자동차", "신성자동차", "모터원", "진모터스"]
# 벤츠 공식 딜러사: 채널 이름에 '벤츠'가 없어도 이 말이 있으면 벤츠 직원으로 봄
BENZ_DEALERS = ["한성자동차", "효성", "더클래스", "kcc오토", "중앙모터스", "스타자동차", "신성자동차", "모터원", "진모터스"]
# 자동차 판매 직원·매장으로 보이는 이름 (벤츠가 아니면 중고차·타 브랜드 딜러로 봄)
DEALER_NAME = re.compile(r"딜러|(?<!주)차장|과장|부장|팀장|실장|세일즈|컨설턴트|판매왕|카마스터|카매니저|전시장")
BENZ_WORD = re.compile(r"벤츠|benz|메르세데스|mercedes|amg", re.I)
# '벤츠 홍길동', '송파벤츠김동언', 'BENZ강도빈' 처럼 벤츠 바로 뒤에 사람 이름이 붙는 채널
NAME_AFTER_BRAND = re.compile(r"(벤츠|BENZ|Benz|benz|메르세데스)\s*([가-힣]{2,3})(?![가-힣])")
# 채널 이름에 '벤츠'가 있을 때만 영업사원 표시로 보는 말 (단독으로 쓰면 '대리운전'처럼 엉뚱하게 걸림)
BENZ_SALES_WORDS = ["대리", "주임", "전시장", "출고일기", "입니다"]
NAME_AFTER_BRAND_SEP = re.compile(r"(벤츠|BENZ|Benz|benz)\s*[_|·\-]?\s*([가-힣]{2,3})(입니다)?(?![가-힣])")
NOT_A_NAME = {"오너", "매니아", "마니아", "정보", "리뷰", "중고", "중고차", "공식", "코리아", "클럽", "동호회",
              "연구소", "이야기", "채널", "뉴스", "라이프", "갤러리", "전문", "수입차", "모음", "사랑", "튜닝",
              "마켓", "속보", "트럭", "서비스", "정비", "오너들", "매거진", "스토리"}


def _norm(s):
    return re.sub(r"\s+", "", (s or "")).lower()


class SalesRule:
    def __init__(self, cfg):
        sc = cfg.get("sales") or {}
        self.auto = sc.get("auto_detect", True)
        self.words = sc.get("channel_words") or DEFAULT_SALES_WORDS
        self.include = [_norm(x) for x in sc.get("include_channels", [])]
        self.exclude = [_norm(x) for x in sc.get("exclude_channels", [])]
        self.staff = set(sc.get("staff_channels") or {})   # 소개글로 확인한 벤츠 직원 채널 ID

    @staticmethod
    def _hit(lst, name, cid, handle):
        keys = {_norm(name), _norm(cid), _norm(handle), _norm(handle).lstrip("@")}
        return any(x and (x in keys or x.lstrip("@") in keys or (len(x) > 3 and x in _norm(name))) for x in lst)

    @staticmethod
    def is_benz(name):
        return bool(BENZ_WORD.search(name or "")) or any(w in _norm(name) for w in BENZ_DEALERS)

    def check(self, name, cid="", handle=""):
        if self._hit(self.exclude, name, cid, handle):
            return False
        if cid in self.staff or self._hit(self.include, name, cid, handle):
            return True
        if not self.auto:
            return False
        # 이름에 벤츠나 벤츠 딜러사가 없으면 벤츠 직원으로 보지 않음 (중고차·타 브랜드·렌트 딜러가 섞이지 않게)
        if not self.is_benz(name):
            return False
        if any(w.lower() in (name or "").lower() for w in self.words):
            return True
        if BENZ_WORD.search(name or "") and any(w in (name or "").replace("대리운전", "") for w in BENZ_SALES_WORDS):
            return True
        m = NAME_AFTER_BRAND.search(name or "") or NAME_AFTER_BRAND_SEP.search(name or "")
        return bool(m and m.group(2) not in NOT_A_NAME)


# ── 유튜브에서 아예 뺄 채널·영상 (중고차 등) ──
DEFAULT_BLOCK_CHANNEL = ["중고", "싼마이카", "알뜰카", "차굴러가유", "헤이딜러", "엔카", "케이카", "K카", "매입"]
DEFAULT_BLOCK_TITLE = ["중고차", "중고 시세", "중고시세", "매입가", "허위매물", "감가율"]
MILEAGE = re.compile(r"(\d+(\.\d+)?\s*만|\d{1,3},\d{3})\s*(km|키로|킬로)", re.I)   # '4만km 탄' 같은 중고 매물 표현


class Block:
    def __init__(self, cfg):
        b = cfg.get("youtube_block") or {}
        self.ch = [w.lower() for w in b.get("channel_words", DEFAULT_BLOCK_CHANNEL)]
        self.title = [w.lower() for w in b.get("title_words", DEFAULT_BLOCK_TITLE)]
        self.mileage = b.get("block_mileage_titles", True)
        # 채널 하나를 통째로 뺌: 채널 이름이 정확히 같거나 채널 ID(UC…)가 같을 때만 (영업사원 개인 채널은 안 건드림)
        self.exact = {(w or "").strip().lower() for w in b.get("channels", [])}
        self.ids = set(b.get("channel_ids") or {})   # 확인한 중고차·타 브랜드·리스 딜러 채널 ID
        self.dealers = b.get("block_other_dealers", True)

    def blocked(self, channel, title, sales, cid=""):
        c, t = (channel or "").lower(), (title or "").lower()
        if c.strip() in self.exact or (cid and cid.lower() in self.exact) or cid in self.ids:
            return True
        if any(w in c for w in self.ch):
            return True
        if sales:   # 영업사원 영상은 채널 이름으로만 거름 (신차 영상에 '중고차 대비' 같은 말이 나올 수 있음)
            return False
        if self.dealers and DEALER_NAME.search(channel or "") and not SalesRule.is_benz(channel):
            return True   # 벤츠가 아닌 딜러 채널
        return any(w in t for w in self.title) or bool(self.mileage and MILEAGE.search(title or ""))


def _channel_ids(entries):
    """config의 include_channels(채널 ID 'UC…', 핸들 '@…', 채널 주소)를 채널 ID로 바꿉니다."""
    ids = []
    for e in entries:
        e = e.strip()
        m = re.search(r"(UC[\w-]{22})", e)
        if m:
            ids.append(m.group(1))
            continue
        h = re.search(r"@[\w.\-가-힣%]+", e)
        if not h:
            continue
        try:
            html = http_get("https://www.youtube.com/" + urllib.parse.quote(urllib.parse.unquote(h.group(0)), safe="@"))
            m = re.search(r'"externalId":"(UC[\w-]{22})"', html) or re.search(r'"channelId":"(UC[\w-]{22})"', html)
            if m:
                ids.append(m.group(1))
        except Exception:
            pass
    return ids


def _fetch_channel_feed(cid):
    """지정 채널의 최근 영상 (유튜브 공식 RSS). 정확한 업로드 시각과 조회수가 들어 있음."""
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
          "media": "http://search.yahoo.com/mrss/"}
    root = ET.fromstring(http_get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"))
    out = []
    for e in root.findall("a:entry", ns):
        vid = e.findtext("yt:videoId", namespaces=ns)
        stats = e.find("media:group/media:community/media:statistics", ns)
        views = stats.get("views") if stats is not None else ""
        try:
            ts = datetime.fromisoformat(e.findtext("a:published", namespaces=ns)).timestamp()
        except Exception:
            ts = time.time()
        link = e.find("a:link", ns)
        out.append({"short": "/shorts/" in (link.get("href", "") if link is not None else ""),
                    "vid": vid, "title": e.findtext("a:title", namespaces=ns) or "",
                    "channel": e.findtext("a:author/a:name", namespaces=ns) or "", "cid": cid,
                    "ts": ts, "views": f"조회 {int(views):,}회" if views and views.isdigit() else "",
                    "view_count": int(views) if views and views.isdigit() else None})
    return out


# ───────────── 이름에 '벤츠'가 들어간 채널 자동 찾기 ─────────────
def _walk_channels(o, acc):
    if isinstance(o, dict):
        c = o.get("channelRenderer")
        if c and c.get("channelId"):
            acc[c["channelId"]] = _txt(c.get("title"))
        for v in o.values():
            _walk_channels(v, acc)
    elif isinstance(o, list):
        for v in o:
            _walk_channels(v, acc)


class ChannelFinder:
    """유튜브 채널 검색(일반 검색 화면)과 영상 검색 결과에서 이름에 name_words가 들어간 채널을 모읍니다.
    찾은 채널은 data/channels.json 에 남겨 다음 수집 때 이어서 씁니다 (목록이 계속 늘어남)."""

    def __init__(self, cfg, prev_raw):
        d = cfg.get("channel_discovery") or {}
        self.on = d.get("enabled", True)
        self.words = [w.lower() for w in d.get("name_words", ["벤츠", "benz"])]
        self.queries = d.get("queries", ["벤츠"])
        self.every = d.get("every_min", 60) * 60
        self.batch = d.get("feeds_per_run", 40)   # 한 번에 너무 많이 받으면 유튜브가 503으로 막음 → 나눠서 돌아가며
        self.searched_at = prev_raw.get("searched_at", 0)
        self.ch = {x["id"]: x for x in prev_raw.get("items", []) if "id" in x}

    def match(self, name):
        n = (name or "").lower()
        return any(w in n for w in self.words)

    def note(self, cid, name):
        """영상 검색 결과에서 본 채널도 이름이 맞으면 목록에 추가"""
        if self.on and cid and cid.startswith("UC") and self.match(name):
            old = self.ch.get(cid)
            self.ch[cid] = {"id": cid, "name": name, "found": old["found"] if old else time.time(),
                            "checked": (old or {}).get("checked", 0)}

    def search(self):
        if not self.on or time.time() - self.searched_at < self.every:
            return
        for q in self.queries:
            try:
                html = http_get("https://www.youtube.com/results?search_query=" + urllib.parse.quote(q)
                                + "&sp=EgIQAg%253D%253D&hl=ko&gl=KR&persist_hl=1&persist_gl=1")
                m = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.S)
                acc = {}
                _walk_channels(json.loads(m.group(1)), acc)
            except Exception:
                continue
            for cid, name in acc.items():
                self.note(cid, name)
        self.searched_at = time.time()

    def dump(self):
        return {"searched_at": self.searched_at, "feed_fail": getattr(self, "feed_fail", 0),
                "feed_err": getattr(self, "feed_err", ""), "items": sorted(self.ch.values(), key=lambda x: x["name"])}


SHORTS_TAG = re.compile(r"#\s*shorts?\b", re.I)


def _short_len(d):
    """'0:45' 처럼 1분 이하면 쇼츠로 봄"""
    m = re.fullmatch(r"(\d+):(\d\d)", (d or "").strip())
    return bool(m and int(m.group(1)) * 60 + int(m.group(2)) <= 60)


def fetch_youtube(keywords, prev, cfg, finder=None):
    korean_only = cfg.get("korean_only", True)
    no_shorts = cfg.get("exclude_shorts", True)
    shorts = set()   # 이번 수집에서 쇼츠로 확인된 영상 (이전에 담긴 것도 빼기 위해)

    def is_short(title, duration="", flag=False):
        return no_shorts and (flag or bool(SHORTS_TAG.search(title or "")) or _short_len(duration))
    rule = SalesRule(cfg)
    block = Block(cfg)
    sc = cfg.get("sales") or {}
    items, seen = [], set()

    def add(vid, title, channel, ts, kw, sales, **extra):
        items.append(dict({
            "id": "y_" + vid, "type": "youtube", "title": title, "source": channel,
            "url": f"https://www.youtube.com/watch?v={vid}",
            "thumb": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
            "ts": ts, "keyword": kw, "sales": sales}, **extra))

    # 1) 검색: 기본 키워드 + 영업사원 영상이 잘 걸리는 추가 검색어(영업사원 영상만 남김)
    searches = [(kw, False) for kw in keywords] + [(kw, True) for kw in sc.get("extra_search", [])]
    for kw, sales_only in searches:
        # EgQIAhAB = 오늘 업로드, EgQIAxAB = 이번 주 업로드
        for sp in ("EgQIAhAB", "EgQIAxAB"):
            html = http_get("https://www.youtube.com/results?search_query=" + urllib.parse.quote(kw)
                            + f"&sp={sp}&hl=ko&gl=KR&persist_hl=1&persist_gl=1")
            m = re.search(r"var ytInitialData = (\{.*?\});</script>", html, re.S)
            if not m:
                continue
            vids = []
            _walk(json.loads(m.group(1)), vids)
            for v in vids:
                vid = v.get("videoId")
                if not vid or vid in seen:
                    continue
                title, channel = _txt(v.get("title")), _txt(v.get("ownerText"))
                # GitHub 서버는 미국에 있어 영어 영상이 섞여 들어옴 → 제목·채널에 한글이 있는 영상만
                if korean_only and not (HANGUL.search(title) or HANGUL.search(channel)):
                    continue
                try:
                    be = v["ownerText"]["runs"][0]["navigationEndpoint"]["browseEndpoint"]
                    cid, handle = be.get("browseId", ""), be.get("canonicalBaseUrl", "").lstrip("/")
                except Exception:
                    cid, handle = "", ""
                if finder:
                    finder.note(cid, channel)
                url = (((v.get("navigationEndpoint") or {}).get("commandMetadata") or {}).get("webCommandMetadata") or {}).get("url", "")
                if is_short(title, _txt(v.get("lengthText")), url.startswith("/shorts/")):
                    shorts.add(vid)
                    continue
                sales = rule.check(channel, cid, handle)
                if block.blocked(channel, title, sales, cid):
                    continue
                if sales_only and not sales:
                    continue
                seen.add(vid)
                pub = _txt(v.get("publishedTimeText"))
                old = prev.get("y_" + vid)
                ts = old["ts"] if old else (rel_to_ts(pub) or time.time())
                add(vid, title, channel, ts, kw, sales, channel_id=cid,
                    duration=_txt(v.get("lengthText")),
                    views=_txt(v.get("shortViewCountText")) or _txt(v.get("viewCountText")),
                    view_count=_views_int(_txt(v.get("viewCountText"))),
                    live=any("LIVE" in json.dumps(b) for b in v.get("badges", [])))

    # 2) 직접 지정한 채널: 검색에 안 걸려도 최근 7일 영상을 모두 가져옴
    #    + 이름에 '벤츠'가 들어간 채널(자동으로 찾은 것)도 최근 7일 영상을 모두 가져옴
    week = time.time() - 7 * 86400
    pinned = _channel_ids(sc.get("include_channels", []))
    found = []
    if finder:
        finder.search()
        # 가장 오래 확인 안 한 채널부터 이번 차례만큼
        found = sorted((c for c in finder.ch if c not in pinned), key=lambda c: finder.ch[c].get("checked", 0))[:finder.batch]

    fails = []

    def feed_of(cid):
        for i in range(3):   # 유튜브가 가끔 빈 응답·오류를 줌 → 조금 쉬었다가 다시
            try:
                time.sleep(0.4)
                r = _fetch_channel_feed(cid)
                if finder and cid in finder.ch:
                    finder.ch[cid]["checked"] = time.time()
                return cid, r
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
                time.sleep(1.5 * (i + 1))
        fails.append(err)
        return cid, []

    with ThreadPoolExecutor(max_workers=2) as ex:
        feeds = list(ex.map(feed_of, pinned + found))
    if finder:
        finder.feed_fail = len(fails)
        finder.feed_err = fails[0][:120] if fails else ""
    for cid, feed in feeds:
        is_pinned = cid in pinned
        for f in feed:
            if is_short(f["title"], "", f.get("short")):
                shorts.add(f["vid"])
                continue
            if f["vid"] in seen or f["ts"] < week:
                continue
            if is_pinned:
                if rule._hit(rule.exclude, f["channel"], cid, ""):
                    continue
                sales = True
            else:
                if korean_only and not (HANGUL.search(f["title"]) or HANGUL.search(f["channel"])):
                    continue
                sales = rule.check(f["channel"], cid, "")
                if block.blocked(f["channel"], f["title"], sales, cid):
                    continue
            seen.add(f["vid"])
            old = prev.get("y_" + f["vid"])
            add(f["vid"], f["title"], f["channel"], f["ts"], "지정 채널" if is_pinned else "벤츠 채널", sales,
                channel_id=cid, views=f["views"], view_count=f["view_count"], duration=(old or {}).get("duration", ""), live=False)

    # 3) 이전 수집에서 찾은 영상도 7일간 유지: 검색 결과가 매번 달라도 목록이 줄지 않게
    for pid, p in prev.items():
        if p.get("type") != "youtube" or p["id"] in {x["id"] for x in items}:
            continue
        keep = 7 * 86400
        if p["ts"] < time.time() - keep:
            continue
        p = dict(p)
        if p["id"][2:] in shorts or is_short(p.get("title"), p.get("duration", "")):
            continue
        if block.blocked(p.get("source", ""), p.get("title", ""), rule.check(p.get("source", ""), p.get("channel_id", "")), p.get("channel_id", "")):
            continue
        p["sales"] = rule.check(p.get("source", ""), p.get("channel_id", "")) or (p.get("keyword") == "지정 채널" and not rule._hit(rule.exclude, p.get("source", ""), p.get("channel_id", ""), ""))
        items.append(p)

    items.sort(key=lambda x: -x["ts"])
    # 최근 7일 영상만, 일반 영상은 최대 400개
    week_ago = time.time() - 7 * 86400
    items = [x for x in items if x["ts"] >= week_ago]
    general = [x for x in items if not x["sales"]][:400]
    return sorted(general + [x for x in items if x["sales"]], key=lambda x: -x["ts"])


# ───────────────────────── 쓰레드 / 인스타그램 (토큰이 있을 때만) ─────────────────────────
def _iso_ts(s):
    try:
        return datetime.strptime(s.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z").timestamp()
    except Exception:
        return time.time()


def fetch_threads(keywords):
    token = os.environ.get("THREADS_TOKEN", "").strip()
    if not token:
        return {"needs_token": True, "items": []}
    items, seen = [], set()
    for kw in keywords:
        params = urllib.parse.urlencode({
            "q": kw, "search_type": "RECENT", "limit": 25, "access_token": token,
            "fields": "id,text,media_type,media_url,thumbnail_url,permalink,timestamp,username"})
        for p in json.loads(http_get("https://graph.threads.net/v1.0/keyword_search?" + params)).get("data", []):
            if p["id"] in seen:
                continue
            seen.add(p["id"])
            items.append({"id": "t_" + p["id"], "type": "threads", "title": p.get("text") or "(텍스트 없음)",
                          "source": "@" + p.get("username", ""), "url": p.get("permalink"),
                          "ts": _iso_ts(p.get("timestamp")), "keyword": kw})
    items.sort(key=lambda x: -x["ts"])
    return {"needs_token": False, "items": items[:50]}


def fetch_instagram(hashtags):
    token, uid = os.environ.get("IG_TOKEN", "").strip(), os.environ.get("IG_USER_ID", "").strip()
    if not token or not uid:
        return {"needs_token": True, "items": []}
    items, seen = [], set()
    for tag in hashtags:
        tag = tag.lstrip("#")
        q = urllib.parse.urlencode({"user_id": uid, "q": tag, "access_token": token})
        hid = json.loads(http_get("https://graph.facebook.com/v21.0/ig_hashtag_search?" + q))["data"][0]["id"]
        q = urllib.parse.urlencode({"user_id": uid, "limit": 30, "access_token": token,
                                    "fields": "id,caption,permalink,timestamp,like_count,comments_count"})
        for p in json.loads(http_get(f"https://graph.facebook.com/v21.0/{hid}/recent_media?" + q)).get("data", []):
            if p["id"] in seen:
                continue
            seen.add(p["id"])
            items.append({"id": "i_" + p["id"], "type": "instagram", "title": p.get("caption") or "(캡션 없음)",
                          "source": "#" + tag, "url": p.get("permalink"),
                          "ts": _iso_ts(p.get("timestamp")), "keyword": tag})
    items.sort(key=lambda x: -x["ts"])
    return {"needs_token": False, "items": items[:50]}


# ───────────────────────── 실행 ─────────────────────────
def run(out_dir, prev_base=None):
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    keywords = cfg.get("keywords") or ["벤츠"]
    hashtags = cfg.get("hashtags") or ["벤츠"]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    finder = ChannelFinder(cfg, load_raw(prev_base, "channels"))
    jobs = {
        "news": lambda: {"items": fetch_news(keywords)},
        "youtube": lambda: {"items": fetch_youtube(keywords, load_prev(prev_base, "youtube"), cfg, finder)},
        "threads": lambda: fetch_threads(keywords),
        "instagram": lambda: fetch_instagram(hashtags),
    }
    status = {}
    for name, fn in jobs.items():
        try:
            data = fn()
        except Exception as e:  # 한 곳이 실패하면 직전 결과를 유지
            old = load_prev(prev_base, name)
            data = {"items": sorted(old.values(), key=lambda x: -x["ts"]), "error": f"{type(e).__name__}: {e}"}
        status[name] = len(data.get("items", [])) if not data.get("error") else "실패: " + data["error"]
        (out / f"{name}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    (out / "channels.json").write_text(json.dumps(finder.dump(), ensure_ascii=False), encoding="utf-8")
    status["channels"] = len(finder.ch)
    status["feed_fail"] = getattr(finder, "feed_fail", 0)
    if getattr(finder, "feed_err", ""):
        status["feed_err"] = finder.feed_err
    meta = {"generated_at": time.time(), "keywords": keywords, "hashtags": hashtags,
            "interval_min": cfg.get("interval_min", 10)}
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    print(datetime.now(timezone.utc).astimezone().strftime("%H:%M:%S"), "수집 완료", status)


def serve(interval):
    import threading
    from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

    class H(SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(ROOT), **kw)

        def log_message(self, *a):
            pass

    def loop():
        while True:
            try:
                run(ROOT / "data", ROOT / "data")
            except Exception as e:
                print("수집 오류:", e)
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True).start()
    print("http://localhost:8787 에서 보기 (종료: Ctrl+C)")
    ThreadingHTTPServer(("127.0.0.1", 8787), H).serve_forever()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data"))
    ap.add_argument("--prev", help="이전 결과 위치 (폴더 또는 웹 주소)")
    ap.add_argument("--serve", action="store_true")
    a = ap.parse_args()
    if a.serve:
        serve(120)
    else:
        run(a.out, a.prev or a.out)
        sys.exit(0)
