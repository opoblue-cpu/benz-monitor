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


def load_prev(prev_base, name):
    """이전에 수집한 결과. 유튜브의 '3시간 전' 같은 상대 시간을 처음 본 시각으로 고정하는 데 씁니다."""
    if not prev_base:
        return {}
    try:
        if prev_base.startswith("http"):
            raw = http_get(f"{prev_base.rstrip('/')}/{name}.json?t={int(time.time())}")
        else:
            raw = (Path(prev_base) / f"{name}.json").read_text(encoding="utf-8")
        return {x["id"]: x for x in json.loads(raw).get("items", [])}
    except Exception:
        return {}


# ───────────────────────── 뉴스 (Google 뉴스 RSS) ─────────────────────────
def fetch_news(keywords):
    items, seen = [], set()
    for kw in keywords:
        q = urllib.parse.quote(f'"{kw}" when:2d')
        root = ET.fromstring(http_get(f"https://news.google.com/rss/search?q={q}&hl=ko&gl=KR&ceid=KR:ko"))
        for it in root.iter("item"):
            title = (it.findtext("title") or "").strip()
            src_el = it.find("source")
            source = src_el.text.strip() if src_el is not None and src_el.text else ""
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
    return items[:80]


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


def fetch_youtube(keywords, prev, korean_only=True):
    items, seen = [], set()
    # EgQIAhAB = 오늘 업로드, EgQIAxAB = 이번 주 업로드
    for kw in keywords:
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
                seen.add(vid)
                title, channel = _txt(v.get("title")), _txt(v.get("ownerText"))
                # GitHub 서버는 미국에 있어 영어 영상이 섞여 들어옴 → 제목·채널에 한글이 있는 영상만
                if korean_only and not (HANGUL.search(title) or HANGUL.search(channel)):
                    continue
                pub = _txt(v.get("publishedTimeText"))
                old = prev.get("y_" + vid)
                ts = old["ts"] if old else (rel_to_ts(pub) or time.time())
                items.append({
                    "id": "y_" + vid, "type": "youtube",
                    "title": title, "source": channel,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "thumb": f"https://i.ytimg.com/vi/{vid}/mqdefault.jpg",
                    "duration": _txt(v.get("lengthText")),
                    "views": _txt(v.get("shortViewCountText")) or _txt(v.get("viewCountText")),
                    "live": any("LIVE" in json.dumps(b) for b in v.get("badges", [])),
                    "ts": ts, "keyword": kw,
                })
    items.sort(key=lambda x: -x["ts"])
    return items[:80]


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
    jobs = {
        "news": lambda: {"items": fetch_news(keywords)},
        "youtube": lambda: {"items": fetch_youtube(keywords, load_prev(prev_base, "youtube"), cfg.get("korean_only", True))},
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
