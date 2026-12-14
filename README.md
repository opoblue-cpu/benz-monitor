# 벤츠 모니터

벤츠 관련 유튜브 영상과 뉴스를 한 화면(유튜브 2줄 + 뉴스 1줄)에서 보는 세로형 페이지입니다.
GitHub Actions가 약 10분마다 소식을 모아 GitHub Pages에 올리고, 화면은 1분마다 새 소식이 있는지 확인합니다.

## 파일
- `index.html` — 화면
- `config.json` — 검색 키워드와 인스타 해시태그 (여기만 고치면 다음 수집부터 반영)
- `scripts/fetch.py` — 소식 수집
- `.github/workflows/update.yml` — 10분마다 수집하고 페이지를 올리는 자동 실행 설정

## 키워드 바꾸기
GitHub에서 `config.json`을 열고 연필(✏️) 버튼을 눌러 `keywords`를 고친 뒤 Commit 하면 됩니다. `korean_only`를 `false`로 바꾸면 영어 등 해외 영상도 함께 나옵니다. 화면 위쪽 키워드 칩은 눌러서 켜고 끄는 필터입니다.

## 쓰레드·인스타 연결 (선택)
저장소 Settings → Secrets and variables → Actions → New repository secret 에 아래 이름으로 넣습니다.
- `THREADS_TOKEN` — Threads API 토큰 (`threads_basic`, `threads_keyword_search` 권한. 앱 심사 전에는 내 글만 검색됨)
- `IG_USER_ID`, `IG_TOKEN` — 인스타 비즈니스 계정 ID와 Graph API 토큰 (Instagram Public Content Access 필요)

토큰은 Secrets에만 들어가며 저장소나 페이지에는 노출되지 않습니다.

## 내 컴퓨터에서 보기
```bash
python3 scripts/fetch.py --serve
```
http://localhost:8787 에서 2분마다 갱신됩니다.
