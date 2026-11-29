# 뉴스 봐 - 시험 실행 스크립트 (`script/`)

| 항목 | 내용 |
|---|---|
| 무엇 | 서버 쪽 처리(모으기 → 원문 주소 → 본문 추출 → AI 정리 → 알림용 고르기)를 **내 컴퓨터에서 한 번** 돌려 보는 시험판 |
| 근거 | [API 명세서](../docs/design/07_API명세서.md) · [아키텍처 ADR-007~009·011](../docs/design/08_아키텍처_ADR.md) · [기능명세서](../docs/design/03_기능명세서.md) |
| 운영판과 다른 점 | 결과는 늘 `sample_output/` 파일로 저장하고, **Firebase 열쇠가 있을 때만 Firestore 에도 저장**(4장). 추천 뉴스 탭 없음, 관심 분야는 네이버 키가 있을 때 1개만 |
| 기준 환경 | Windows 11 + PowerShell, 파이썬 3.11 이상 (확인한 버전: 3.13.2) |

> 약어: **API**(Application Programming Interface, 프로그램끼리 데이터를 주고받는 창구) · **RSS**(새 글 목록을 정해진 형식으로 내보내는 방식) · **JSON**("이름: 값" 형태의 데이터 글자 형식) · **RPM/RPD**(분당/하루 요청 수 한도)

## 1. 처음 한 번만 - 설치

PowerShell 을 열고 이 폴더로 이동한 뒤:

```powershell
cd C:\Users\Sonyul\adventure_design\script
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

- `.venv` 는 이 프로젝트 전용 파이썬 부품 상자(가상환경)입니다. 컴퓨터 전체에는 아무것도 설치되지 않습니다.
- 부품 버전은 `requirements.txt` 에 고정돼 있습니다 (2026-10-28 PyPI 기준 최신).

## 2. 키 발급 (무료)

### 2-1. Gemini API 키 (필수 - AI 단계)

1. <https://aistudio.google.com/apikey> 에 구글 계정으로 들어갑니다.
2. **Create API key**(키 만들기)를 누릅니다. 카드 등록은 필요 없습니다.
3. 나온 키를 복사합니다. **이 키는 비밀번호처럼 다룹니다** - 파일·코드·메신저·문서에 붙여 넣지 마세요.
4. 무료 한도(분당·하루 호출 수)는 <https://aistudio.google.com/rate-limit> 화면에서 내 프로젝트 기준으로 확인합니다. 공식 문서에는 무료 한도 숫자가 적혀 있지 않습니다(07 명세서 1-3).

### 2-2. 네이버 검색 API 키 (선택 - "나의 관심 분야" 시험)

1. <https://developers.naver.com/apps/#/register> 에서 애플리케이션 등록.
2. **사용 API** 에서 **검색** 을 고릅니다. 환경은 "WEB 설정"에 `http://localhost` 를 넣으면 됩니다.
3. 등록 후 **Client ID** 와 **Client Secret** 을 확인합니다. (하루 25,000회 무료)

## 3. 실행

키는 **환경변수**로만 넣습니다. 아래처럼 넣으면 그 PowerShell 창을 닫을 때 사라집니다(안전).

```powershell
cd C:\Users\Sonyul\adventure_design\script
$env:GEMINI_API_KEY = "여기에_Gemini_키"
# (선택) 네이버
$env:NAVER_CLIENT_ID = "여기에_Client_ID"
$env:NAVER_CLIENT_SECRET = "여기에_Client_Secret"

.\.venv\Scripts\python.exe main.py
```

| 선택 옵션 | 뜻 |
|---|---|
| `--max-groups 1` | 오늘의 화제 묶음을 최대 1개만 (AI 호출을 아끼고 싶을 때, 기본 3) |
| `--no-naver` | 네이버 키가 있어도 관심 분야를 건너뜀 |
| `--other-lines` | "다른 분야 한 줄"(FR-01-9)도 시도 (네이버 키 필요, 네이버 검색 8번 + AI 1번 추가) |
| `--no-weather` | 날씨(FR-01-10, 네이버 `날씨` 검색 + AI T6)를 건너뜀 — 회차 `weather` 는 null + 경고 `WEATHER_SKIPPED` (기본은 켜짐, 네이버 키 필요, 2026-11-19) |
| `--no-firestore` | Firebase 열쇠가 있어도 Firestore 에 저장하지 않고 파일로만 |
| `--no-push` | VAPID 열쇠가 있어도 웹 푸시 알림을 보내지 않음 (4-5) |

다른 모델로 바꿔 보기 (교체 가능 구조, NFR-09):

```powershell
$env:GEMINI_MODEL = "gemini-3.5-flash-lite"
.\.venv\Scripts\python.exe main.py
```

시험용 분야를 바꾸려면 `TRIAL_FIRST_CATEGORY`, `TRIAL_DEEP_CATEGORY`, `TRIAL_SECOND_CATEGORY` 환경변수에 [데이터 모델 4-8](../docs/design/06_데이터모델_ERD.md) 의 코드(예: `it`, `it_ai`, `science`)를 넣습니다. 기본은 과학 → 우주 / 2순위 경제.

### 결과 보기

- `sample_output/run_YYYYMMDD-HHmm.md` : 사람이 읽기 쉬운 결과 (종합 기사, 단어 해설, 어그로 한 줄, 출처, 단계별 걸린 시간)
- `sample_output/run_YYYYMMDD-HHmm.json` : 데이터 모델(06)의 `runs`·`editions` 모양 그대로 + 시험용 칸(`stepTimingsSec`, `collected`)
- **원문 기사 본문은 저장하지 않습니다**(NFR-08). 추출한 글자 **수**만 남깁니다.

### 종료 코드

| 코드 | 뜻 |
|:---:|---|
| 0 | 끝까지 완료 |
| 2 | Gemini 키가 없어 AI 단계 전에 멈춤 (모으기·링크 해독·본문 추출 결과는 저장됨) |
| 1 | 그 밖의 오류, 또는 **Firestore 저장 실패**(이때도 파일 결과는 남음 - 4-4 로 다시 올리면 됨) |

## 4. Firestore 에 저장해서 웹앱에 보이기

웹앱은 Firestore 의 `editions` 에서 **`createdAt` 이 가장 늦은 회차 1개**를 읽어 보여줍니다([데이터 모델 5장](../docs/design/06_데이터모델_ERD.md)).
스크립트는 실행이 끝나면 `runs/{실행번호}`(실행 기록)와 `editions/{실행번호}`(회차 결과)를 저장합니다. 원문 기사 본문은 저장하지 않습니다(NFR-08).

> 약어: **Firebase**(구글의 앱 뒷단 서비스 모음) · **Firestore**(Firebase 의 문서형 데이터베이스) · **서비스 계정 열쇠**(사람 대신 프로그램이 Firebase 에 들어갈 때 쓰는 JSON 파일. 비밀번호와 같음)

### 4-1. 처음 한 번만 - Firebase 준비 (사용자가 직접)

1. **프로젝트 만들기**: <https://console.firebase.google.com> → **프로젝트 추가** → 이름(예: `news-bwa`) 입력. Google 애널리틱스는 꺼도 됩니다. 요금제는 무료(Spark) 그대로 둡니다.
2. **Firestore 만들기**: 왼쪽 메뉴 **Firestore Database** → **데이터베이스 만들기**
   - 위치(지역): **서울 `asia-northeast3`** ([데이터 모델](../docs/design/06_데이터모델_ERD.md) Q1 확정). **나중에 바꿀 수 없습니다.**
   - 시작 모드: **프로덕션 모드**를 고릅니다. **테스트 모드는 쓰지 마세요** - 한 달 동안 누구나 읽고 쓸 수 있게 열립니다([보안 설계서](../docs/design/09_보안_개인정보.md) 3장).
   - 보안 규칙은 웹앱 담당이 09 문서 3-4 초안대로 넣습니다. 스크립트는 서비스 계정이라 보안 규칙을 거치지 않습니다.
3. **스크립트 전용 서비스 계정 열쇠 받기** ([09 문서 4-2](../docs/design/09_보안_개인정보.md)):
   1. <https://console.cloud.google.com/iam-admin/serviceaccounts> 에서 위 Firebase 프로젝트를 고릅니다.
   2. **서비스 계정 만들기** → 이름 `news-script` → 역할 **Cloud Datastore 사용자**(Cloud Datastore User) 하나만 줍니다(Firestore 읽기·쓰기만 가능).
   3. 만든 계정 → **키** 탭 → **키 추가 → 새 키 만들기 → JSON** → 파일이 내려받아집니다.
   4. 이 파일은 비밀번호입니다. **저장소 폴더(`adventure_design`) 안에 두지 말고**, 메신저·문서·코드에 붙여 넣지 마세요. GitHub Actions 에 넣은 뒤에는 PC 에서 지웁니다(09 4-2).
   - 어려우면 Firebase 콘솔 → ⚙ 프로젝트 설정 → **서비스 계정** → **새 비공개 키 생성**(관리자용 자동 계정)으로 시작해도 되지만, 권한이 넓으니 나중에 전용 계정으로 바꾸세요.
4. **익명 로그인 켜기** (웹앱용, 스크립트에는 필요 없음): **Authentication** → **시작하기** → 로그인 방법 → **익명** 사용 설정.
5. (권장) Firestore → **색인** → 단일 필드 예외에서 `editions` 의 `articles`·`otherLines` 를 색인 제외로(용량 절약, 06 8-3).

### 4-2. 열쇠 넣고 실행하기

열쇠는 환경변수 **`FIREBASE_SERVICE_ACCOUNT_JSON`** 하나로만 넣습니다(09 4-1 에서 정한 이름). 값은 둘 중 하나:
- 열쇠 **파일 경로** (내 컴퓨터에서 시험할 때 편함), 또는
- 열쇠 **JSON 글자 전체** (GitHub Actions Secrets 에 넣을 때)

```powershell
cd C:\Users\Sonyul\adventure_design\script
$env:GEMINI_API_KEY = "여기에_Gemini_키"
$env:FIREBASE_SERVICE_ACCOUNT_JSON = "C:\Users\Sonyul\keys\news-script.json"   # 저장소 밖 경로
.\.venv\Scripts\python.exe main.py
```

- 시작할 때 `Firestore 저장 켜짐` 이 나오고, 끝에 `Firestore 저장 완료: runs/… + editions/…` 가 나오면 성공입니다.
- 열쇠가 없으면 `Firestore 저장 건너뜀` 이라고만 나오고 **파일 저장은 그대로** 합니다(실패 아님).
- 스크립트는 열쇠 내용을 화면·파일에 **출력하지 않습니다**. 오류가 나도 오류 종류 이름만 보여줍니다(09 4-5).

### 4-3. 저장 모양 (웹앱 담당 참고)

| 경로 | 언제 | 내용 |
|---|---|---|
| `runs/{runId}` | 시작할 때 `status: "running"`, 끝날 때 결과로 고쳐 씀 | 06 3-2 의 칸만 (시험용 `stepTimingsSec` 은 빠짐) |
| `editions/{editionId}` | 새 기사가 1개 이상일 때만, 끝날 때 1번 | 06 3-3~3-7 의 칸만. `editionId` = `runId` = `YYYYMMDD-HHmm` |

- 날짜·시각 칸(`createdAt`, `startedAt`, `publishedAt` 등)은 **Firestore 타임스탬프**로 저장됩니다.
- 따로 "최신" 표시 문서는 없습니다. 웹앱은 `editions` 를 `createdAt` 내림차순 1개로 읽습니다.

### 4-4. 이미 만든 결과를 올리기 (AI 를 다시 돌리지 않음)

시연할 때 예전 시험 결과(`sample_output/run_*.json`)를 그대로 올릴 수 있습니다. 여러 개를 한꺼번에 줘도 됩니다.

```powershell
$env:FIREBASE_SERVICE_ACCOUNT_JSON = "C:\Users\Sonyul\keys\news-script.json"
.\.venv\Scripts\python.exe settings_store.py sample_output\run_20261103-1410.json
```

- 기사가 있는 결과는 `runs` + `editions` 둘 다, 기사가 없는 결과(키 없이 돌린 것 등)는 `runs` 만 올라갑니다.
- 웹앱에는 `createdAt` 이 가장 늦은 회차가 보이므로, **가장 최근 결과를 마지막에 올릴 필요는 없습니다**(시각 기준).
- 시험용 칸(`trial`·`collected`·`trends`·`stepTimingsSec`)은 올리지 않습니다.

### 4-5. 웹 푸시 알림 (08 ADR-013, `push.py`)

Firestore 저장이 성공하면 마지막 단계에서 `pushSubs` 에 있는 모든 구독(홈 화면 웹앱에서 "알림 받기"를 누른 휴대폰)에 알림을 보냅니다.
**사람마다 자기 분야 기사**(관심 분야 → 추천 뉴스 → 오늘의 화제 중)를 보내고, 분야 설정이 없는 구독자에게는 회차 기본 알림 기사(오늘의 화제 중)를 보냅니다(4-6).

- **처음 한 번만 - GitHub Secrets 2개 등록** (저장소 Settings → Secrets and variables → Actions → New repository secret)
  - `VAPID_PRIVATE_KEY`: VAPID 비공개 열쇠 **한 줄**(base64url, 열쇠 파일 안의 글자 그대로). 비밀번호와 같으니 다른 곳에 붙여 넣지 마세요.
  - `VAPID_SUBJECT`: 보내는 쪽 연락처, 예: `mailto:내메일@example.com`
  - 공개 열쇠는 비밀이 아니고 웹앱 코드 안에 들어 있습니다.
- 두 열쇠가 없으면 `알림 건너뜀` 이라고만 나오고 실행은 성공입니다.
- **보내는 시각**: 예약 실행이 7·12·19시(한국) **정각 전에** 끝나면 정각까지 기다렸다 보냅니다(최대 45분). 예약 실행이 늦어 정각이 지났으면 바로 보냅니다. 수동 실행은 기다리지 않습니다.
- 이미 보낸 기사(그 사람의 `lastSentArticleId` 와 같음)는 다시 보내지 않습니다. 구독이 끊겼다는 응답(404·410)이면 그 구독 문서를 지웁니다(웹앱을 다시 열면 새로 구독).
- 결과는 실행 기록 `runs/{runId}.push` 칸과 경고(`PUSH_*`)에 남습니다.

내 컴퓨터에서 알림 시험 보내기 (Firebase 열쇠 + VAPID 열쇠 2개 환경변수 필요, **실제로 휴대폰에 알림이 갑니다**):

```powershell
$env:FIREBASE_SERVICE_ACCOUNT_JSON = "C:\Users\Sonyul\keys\news-script.json"
$env:VAPID_PRIVATE_KEY = "C:\Users\Sonyul\keys\vapid_private.txt"   # 열쇠 한 줄 또는 그 파일 경로
$env:VAPID_SUBJECT = "mailto:내메일@example.com"
.\.venv\Scripts\python.exe push.py --test --dry-run   # 보내지 않고 무엇을 누구에게 보낼지만 확인
.\.venv\Scripts\python.exe push.py --test             # 최신 회차의 알림용 기사를 지금 바로 보냄
.\.venv\Scripts\python.exe push.py --test --force     # 이미 보낸 기사여도 다시 보냄
```

### 4-6. 여러 사람이 쓸 때 (다중 사용자, 2026-11-27)

- 앱을 연 사람마다 익명 로그인 번호(uid)가 생기고, 분야 설정은 `settings/{uid}` 에 따로 저장됩니다. 옛 1인용 `settings/me` 는 더 이상 읽지 않습니다(주인도 앱에서 한 번 다시 고르면 됩니다).
- 스크립트는 실행할 때 `settings` 를 **모두** 읽어, 고른 사람이 많은 분야부터 한 회차에 **관심 분야 최대 5개 + 추천 뉴스 최대 5개**만 만듭니다(`config.MAX_INTEREST_FIELDS`·`MAX_RECOMMEND_FIELDS`). 그래서 사람이 아무리 많아도 AI 호출은 회차당 최대 52번, 하루 156번으로 묶입니다.
- 분야가 상한보다 많으면 이번에 못 만든 분야는 경고 `FIELDS_DEFERRED` 로 남고, **다음 회차에 먼저** 만듭니다. 앱은 회차의 `fields` 칸을 보고 "아직 안 만든 분야"를 안내합니다.
- 알림 한 줄은 (깊은 분야, 2순위) 조합마다 AI 로 고르되 최대 5조합(`config.MAX_NOTIFY_AI_PICKS`), 나머지는 규칙(관심·추천 기사 중 원문 기사가 가장 많은 것)으로 고릅니다.
- `push.py --test` 는 AI 를 부르지 않고 규칙으로만 사람별 기사를 고릅니다.

## 5. 시험(테스트) 돌리기 - 키·인터넷 없이

```powershell
cd C:\Users\Sonyul\adventure_design\script
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

- 가짜 AI 응답으로 결과 검사 규칙(40자 자르기, 본문에 없는 단어 버리기, 50자 이상 원문 복사 금지, JSON 아님 → 실패, 1번 재시도)을 확인합니다.
- `07_API명세서.md` 에 실린 지시문 전문이 `prompts/` 파일과 글자 하나까지 같은지도 확인합니다.
- **가짜 Firestore** 로 저장 모양(06 의 칸만, 타임스탬프, 원문 본문 없음, 알림 기사 표시)과 열쇠 처리(내용이 오류에 안 나옴)를 확인합니다. 진짜 Firebase 에는 연결하지 않습니다.
- **가짜 웹 푸시**로 알림 단계(중복 방지, 404·410 이면 구독 삭제, 열쇠 없으면 건너뜀, 정각까지 기다리는 시간, `push.py --test`)를 확인합니다. 실제 알림은 보내지 않습니다.

## 6. 파일 구성 (08 ADR-009 를 따름)

| 파일 | 하는 일 |
|---|---|
| `main.py` | 처리 순서대로 부르기, 단계별 걸린 시간·AI 호출 수·추출 성공 수 기록, 결과 저장 |
| `config.py` | 숫자(40자·600~1,000자·10초 등), 분야·키워드 목록, AI 모델 이름 |
| `collect.py` | A1 구글 뉴스 RSS, A2 네이버 뉴스 검색 |
| `google_link.py` | 구글 뉴스 링크 → 원문 주소 (`googlenewsdecoder`) |
| `extract.py` | A3 본문 추출 (`trafilatura`), 실패 판정 |
| `ai_client.py` | A4 Gemini 호출 창구 1곳 (키는 환경변수에서만) |
| `ai_tasks.py` | AI 작업 T1~T6 와 결과 검사 (주의 뱃지 정리 `clean_badges`, 날씨 검사 `validate_weather` 포함) |
| `settings_store.py` | A5 Firestore 저장 창구 1곳 (`settings` 전체 읽기, `runs`·`editions` 저장, 결과 JSON 올리기 명령) |
| `fields.py` | 다중 사용자 분야 고르기 (사람 수 순·상한·순서 돌리기, 사람별 알림 기사 규칙 고르기) — 2026-11-27 |
| `push.py` | A8 웹 푸시 보내기 (`pywebpush` + VAPID, `pushSubs` 읽기·기록·끊긴 구독 삭제, 시험 명령 `--test`) |
| `prompts/` | 지시문 6개(T6 날씨 `06_weather.txt` 2026-11-19 추가) + 어그로 예시 제목 15개(**초안 - 사용자가 교체 예정**) |
| `tests/` | 단위 시험 |

## 7. 주의

- `prompts/hook_examples.txt` 의 15개는 **작성자가 만든 초안**입니다. 기능명세서 FR-03-1 확정 사항대로 **사용자가 직접 고른 15개로 바꿔 주세요.**
- 일시 오류 버티기 (2026-11-29): 구글 뉴스 RSS 는 오류·빈 응답이면 15초·45초 쉬며 최대 3번 받고, 끝내 실패하면 `PAGE_SKIPPED today: RSS 오류 HTTPError 503 (3번 시도)` 처럼 상태 번호를 남깁니다(구글 트렌드는 15초 쉬고 1번 더).
- AI 가 혼잡(503·429)으로 실패한 묶음은 따로 두었다가, 기사 0개로 끝난 페이지만 90초 쉬고 한 번 더 시도합니다(경고 `AI_LATE_RETRY`, 페이지당 최대 3묶음, 연속 2번 실패하면 중단). 값은 `config.py` 의 `RSS_RETRY_WAITS_SEC`·`AI_LATE_RETRY_*`.
- 구글 뉴스 링크 해독 부품은 구글이 방식을 바꾸면 갑자기 실패할 수 있습니다. 실패하면 구글 링크를 그대로 두고 그 기사는 본문 추출을 건너뜁니다(ADR-007).
- 이 폴더를 공개 저장소에 올릴 때 `sample_output/` 결과 파일은 `.gitignore` 로 빠집니다.
