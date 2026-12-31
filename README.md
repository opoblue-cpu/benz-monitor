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

## 영업사원 영상만 보기
유튜브 칸 위쪽의 **[전체] [영업사원만]** 버튼으로 바꿉니다. '전체'에서는 영업사원 영상에 파란 **영업** 표시가 붙습니다.

영업사원 채널은 이렇게 정합니다 (`config.json`의 `sales`).
- **자동 판별** (`auto_detect`): 채널 이름에 부장·차장·과장·팀장·딜러·영업·세일즈·판매왕·딜러사 이름(한성자동차, 효성, KCC오토 등)이 있거나, '벤츠 홍길동'처럼 벤츠 뒤에 사람 이름이 붙은 채널. 아우디·BMW 등 다른 브랜드 영업사원은 뺍니다.
- **추가 검색어** (`extra_search`): "벤츠 출고", "벤츠 프로모션"처럼 영업사원이 자주 올리는 주제로 한 번 더 검색합니다. 여기서 찾은 영상은 영업사원 영상만 남깁니다.
- **꼭 볼 채널** (`include_channels`): 검색에 안 걸려도 최근 7일 영상을 모두 가져옵니다. 채널 주소, `@핸들`, 채널 ID(UC…) 아무거나 넣으면 됩니다.
  예: `"include_channels": ["@벤츠김민수", "https://www.youtube.com/@handle"]`
- **확인한 벤츠 직원 채널** (`staff_channels`): 이름만으로는 직원인지 알기 어려운 채널(예: 벤츠진, 거북이 벤츠)을 소개글로 확인해 적어 둔 목록 (채널 ID: 이름). 영업사원으로 표시됩니다.
- **뺄 채널** (`exclude_channels`): 자동 판별이 잘못 잡은 채널 이름이나 `@핸들`을 넣습니다.

## 이름에 '벤츠'가 들어간 채널 자동 찾기
`config.json`의 `channel_discovery`가 켜져 있으면, 채널 이름에 `name_words`(기본: 벤츠, benz)가 들어간 채널을 자동으로 찾아 최근 7일 영상을 모두 가져옵니다.
- 1시간마다(`every_min`) 유튜브 채널 검색을 `queries`의 검색어로 돌려 채널을 찾고, 영상 검색 결과에 나온 채널도 함께 모읍니다.
- 찾은 채널 목록은 `data/channels.json`에 남아 다음 수집 때 이어서 쓰므로 계속 늘어납니다.
- 유튜브가 한꺼번에 많은 요청을 막기 때문에, 수집할 때마다 오래 확인 안 한 채널부터 `feeds_per_run`개(기본 40)씩 돌아가며 확인합니다.
- 찾은 채널도 아래 제외 규칙(중고차, `channels`)은 그대로 적용됩니다. 영업사원 표시는 채널 이름 규칙으로 정합니다.
- 이름에 '벤츠'가 없는 채널(예: 압구정벤츠처럼 검색에 잘 안 잡히는 채널 포함)은 `sales.include_channels`에 넣으면 됩니다.

## 유튜브에서 빼는 영상 (중고차 등)
쇼츠는 `exclude_shorts`가 true면 모두 뺍니다 (쇼츠 주소, #shorts 표시, 1분 이하 영상).
`config.json`의 `youtube_block`에 있는 말이 들어간 영상은 유튜브 칸에 아예 나오지 않습니다.
- `channel_words`: 채널 이름에 이 말이 있으면 제외 (기본: 중고, 싼마이카, 헤이딜러, 엔카, 매입 등)
- `title_words`: 제목에 이 말이 있으면 제외 (기본: 중고차, 중고 시세, 매입가, 허위매물 등). 영업사원 영상은 제목으로는 빼지 않습니다.
- `channel_ids`: 채널 소개글로 확인한 중고차·타 브랜드·리스/렌트 딜러 채널 (채널 ID: 이름). 통째로 제외합니다.
- `block_other_dealers`: 이름에 딜러·차장·팀장·전시장 같은 말이 있는데 벤츠나 벤츠 딜러사 이름이 없으면 다른 브랜드·중고차 딜러로 보고 제외합니다. 이름에 벤츠가 없는 벤츠 직원 채널은 `sales.include_channels`에 넣으면 나옵니다.
- `block_mileage_titles`: "4만km 탄"처럼 주행거리가 적힌 매물 영상 제외

- `channels`: 이 채널은 통째로 제외. 채널 이름이 정확히 같거나 채널 ID(UC…)가 같을 때만 빠집니다 (지금: 한성자동차 공식 채널). 이름에 같은 말이 들어간 영업사원 개인 채널은 그대로 나옵니다.

더 빼고 싶은 채널이 보이면 `channels`에 그 채널 이름을 넣으면 됩니다. 이름에 특정 말이 들어간 채널을 모두 빼려면 `channel_words`에 넣으세요.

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
