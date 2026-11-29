"""설정값 (08 ADR-009 `config`) - 숫자·분야 목록·AI 모델 이름을 한 곳에 모은다.

근거 문서: docs/design/03_기능명세서.md (FR-01-4~6·9, FR-02-1~4, FR-03-2), 06_데이터모델_ERD.md 4-8(분야 코드).
비밀키는 여기에 적지 않는다. 키는 환경변수에서만 읽는다 (NFR-06).
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PROMPTS_DIR = BASE_DIR / "prompts"
OUTPUT_DIR = BASE_DIR / "sample_output"

# ---- AI (A4, 07 API명세서 3장) ----
# 기본 모델: Gemini 3.1 Flash-Lite (무료 요금제 대상, ai.google.dev 확인 2026-10-28).
# 바꿀 때는 환경변수 GEMINI_MODEL 로 덮어쓴다 (NFR-09, ADR-008).
AI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.1-flash-lite")
AI_TEMPERATURE = 0.7
AI_BUSY_WAIT_SEC = 20         # 서버 혼잡(503)·한도 초과(429)이면 다음 호출 전에 이만큼 쉬었다가 다시 시도
AI_RETRY = 1                 # 실패 시 다시 시도 횟수 (FR-02-3)
AI_MIN_INTERVAL_SEC = 4.5    # 호출 사이 최소 간격. 분당 15회(RPM) 한도 가정 -> 60/15 = 4초 + 여유
AI_TIMEOUT_SEC = 60
# 늦은 재시도 (2026-11-29): 서버 혼잡(503·429)이 몇 분씩 이어지면 묶음마다 2번 시도로는 모두 실패해 페이지가 비었다 (11-24 06:30 회차).
# 혼잡으로 실패한 묶음은 따로 두었다가, 기사 0개로 끝난 페이지만 이만큼 쉬고 한 번 더 시도한다 (페이지당 최대 MAX_GROUPS_PER_PAGE 묶음).
# 회차당 늘어나는 AI 호출: 최대 3페이지 x 3묶음 x 2번 = 18번 (아래 다중 사용자 칸의 계산 참고).
AI_LATE_RETRY_WAIT_SEC = 90
AI_LATE_RETRY_GIVE_UP = 2    # 늦은 재시도가 연속 이만큼 실패하면 혼잡이 안 끝난 것으로 보고 남은 묶음은 포기 (실행 시간 묶기)

# ---- 모으기 (A1·A2) ----
GOOGLE_RSS_URL = "https://news.google.com/rss?hl=ko&gl=KR&ceid=KR:ko"
CANDIDATE_GROUPS = 5         # 페이지마다 후보 묶음 수 (03 v1.4 상자)
MAX_GROUPS_PER_PAGE = 3      # 페이지마다 최대 묶음 수 (03 v1.3)
OTHER_LINES_SKIP = ("politics",)   # 다른 분야 한 줄에서 빼는 분야 (사용자가 직접 고른 분야면 빼지 않음) — 정치 기사 과다 (사용자 결정 2026-11-03)
MIN_GROUPS_NAVER_PAGE = 2    # 관심 분야·추천 뉴스는 최소 2개 보여주기 (03 v1.9 사용자 결정, 묶음이 모자라면 있는 만큼)
MAX_ARTICLES_PER_GROUP = 5   # 묶음당 원문 기사 수 (FR-02-1)
# 2026-11-02: 네이버 개발자센터는 검색 API 신규 발급이 막혀 NAVER API HUB(네이버 클라우드)로 바뀜.
# HUB 키는 옛 주소에서, 옛 키는 HUB 주소에서 동작하지 않는다 (공식 이관 가이드 guide.ncloud-docs.com/docs/apihub-migration).
# 옛 개발자센터 키를 쓰려면: URL = "https://openapi.naver.com/v1/search/news.json",
#                          머리글 = "X-Naver-Client-Id" / "X-Naver-Client-Secret"
NAVER_URL = "https://naverapihub.apigw.ntruss.com/search/v1/news"
NAVER_HEADER_ID = "X-NCP-APIGW-API-KEY-ID"
NAVER_HEADER_SECRET = "X-NCP-APIGW-API-KEY"
NAVER_DISPLAY = 20           # 키워드마다 최신순 20개 (FR-01-5)
NAVER_DISPLAY_OTHER = 10     # 다른 분야 한 줄: 분야마다 10개 (FR-01-9)
WINDOW_HOURS = 24            # 최근 24시간 (FR-01-5)
WINDOW_HOURS_WIDE = 48       # 부족하면 48시간 (FR-01-5 예외)
HTTP_TIMEOUT_SEC = 10
# RSS 다시 받기 (2026-11-29): 구글이 GitHub 실행 서버에 가끔 오류로 답해 오늘의 화제가 통째로 빠졌다 (11-26·11-29 11:30 회차).
# 시도 사이에 쉬는 초. (15, 45) = 최대 3번 시도, 더 기다리는 시간 최대 60초 (+ 시도마다 응답 대기 최대 HTTP_TIMEOUT_SEC).
RSS_RETRY_WAITS_SEC = (15, 45)
TRENDS_RETRY_WAITS_SEC = (15,)   # 구글 트렌드는 없어도 되는 재료라 1번만 더 (최대 2번 시도)

# ---- 요즘 화제 키워드 (A7, FR-03-4) ----
TRENDS_RSS_URL = "https://trends.google.com/trending/rss?geo=KR"   # 구글 트렌드 한국 급상승 검색어
TRENDS_MAX = 10              # 구글에서 가져올 키워드 수
TRENDS_NEWS_PER = 2          # 키워드마다 함께 건넬 관련 뉴스 제목 수 (AI가 뜻을 오해하지 않게)
TRENDS_FILE = "trends.txt"   # 사용자가 직접 적는 유행 목록 (prompts/ 안)

# ---- 본문 추출 (A3, FR-02-2) ----
EXTRACT_TIMEOUT_SEC = 10
EXTRACT_MIN_CHARS = 200
EXTRACT_MAX_CHARS = 3000
GOOGLE_DECODE_INTERVAL_SEC = 1  # googlenewsdecoder 요청 사이 쉬는 시간 (429 막기)

# ---- AI 결과 검사 (07 API명세서 4장) ----
HOOK_MAX_CHARS = 40          # 어그로 한 줄 공백 포함 40자 (FR-03-2)
HOOK_ELLIPSIS = "…"
HOOK_SOFT_MAX_CHARS = 30     # 말투 검사: 이보다 길면 경고만 (목표 25자 안팎, hook_rules.txt)
HOOK_BANNED_ENDINGS = ("총정리", "정리", "한 번에 보기", "전망", "상황")   # 말투 검사: 기사체 끝맺음 -> 경고만
HOOK_BANNED_WORDS = ("실화",)   # 금지어 (사용자 결정 2026-11-02): 들어 있으면 다른 후보로 바꾸고, 없으면 제목으로
HOOK_CANDIDATES_MAX = 3      # T3 한 줄 후보 수
BODY_MIN_CHARS = 400         # 종합 기사 본문 (FR-02-3, 2026-11-02 사용자 결정 600 -> 400)
BODY_MAX_CHARS = 1000
BODY_HARD_MIN_CHARS = 300    # 이보다 짧으면 실패로 봄 (07에서 새로 정함)
COPY_MAX_RUN = 50            # 원문과 50자 이상 같은 글자가 이어지면 실패 (FR-02-3 완료 기준)
WORDS_MAX = 5                # 어려운 단어 최대 5개 (FR-02-4)

# ---- 주의 뱃지 (FR-02-9, 2026-11-19) ----
BADGES = ("crime", "politics", "sensational", "unverified")   # 허용값 + 저장 순서 (06 4-9)
POLITICS_MAX_PER_EDITION = 1  # 오늘의 화제: 한 회차 정치 기사 최대 수 (FR-01-4 v2.6, 2026-11-19)
PREV_EDITIONS_READ = 10      # 같은 한국 날짜 앞 회차를 찾으려고 읽는 최근 회차 수 (하루 3회 + 수동 실행 여유)

# ---- 날씨 (FR-01-10, A2 네이버 검색 + T6, 2026-11-19) ----
# 아주 짧은 한 줄 (사용자 결정 2026-11-19): 이틀(회차 6번)에 한 번 알림 한 줄로 씀
SHORT_LINE_MAX_CHARS = 15   # 이보다 길면 버림 (느낌표 포함)
SHORT_LINE_EVERY_RUNS = 6   # 회차 몇 번에 한 번 (하루 3회차 x 이틀)
WEATHER_QUERY = "오늘 날씨"    # 네이버 뉴스 검색어 (최신순). "날씨" 하나만 쓰면 지역 소식 등 엉뚱한 기사가 섞였음 (2026-11-19 시험)
WEATHER_DISPLAY = 30         # 검색 결과 수 (제목 거르기 뒤에도 충분히 남게)
# 제목에 이 말 중 하나가 있어야 날씨 기사로 씀 (엉뚱한 기사 거르기)
WEATHER_TITLE_WORDS = ("날씨", "기온", "한파", "추위", "더위", "폭염", "강수", "미세먼지", "기상", "영하",
                       "특보", "소나기", "태풍", "일교차", "황사", "예보", "쌀쌀", "포근", "장마", "눈 ", "비 ")
WEATHER_ARTICLES = 8         # AI(T6)에 건네는 기사 수
WEATHER_TEXT_MAX_CHARS = 1500  # 기사당 AI 에 건네는 본문 글자 수 (날씨 기사는 짧아 이 정도면 충분)
WEATHER_SKY = ("sun", "cloud", "rain", "snow", "mix")   # 띠 아이콘 값. 모르면 cloud
WEATHER_SKY_DEFAULT = "cloud"
WEATHER_LINE_MAX_CHARS = 30  # 띠 한 줄 공백 포함 30자 이내
WEATHER_BODY_MIN_CHARS = 150  # 이보다 짧으면 실패로 봄
WEATHER_SOURCES_MAX = 5      # 출처 최대 5개

# ---- 분야 코드(06 4-8) + 검색 키워드(02 기획서 3-1 분야 목록) ----
# 키워드 원본은 기획서 3-1. 여기 값은 그 표를 옮긴 것이다.
CATEGORIES: dict[str, dict] = {
    "politics": {"name": "정치", "deep": {
        "politics_gov": ("대통령·정부", ["대통령실", "국무회의"]),
        "politics_assembly": ("국회·정당", ["국회", "여당", "야당"]),
        "politics_election": ("선거", ["선거", "여론조사"]),
        "politics_northkorea": ("북한", ["북한", "남북"]),
        "politics_diplomacy": ("외교·국방", ["외교부", "국방"]),
    }},
    "economy": {"name": "경제", "deep": {
        "economy_finance": ("금융·증권", ["주식", "금리", "코스피"]),
        "economy_realestate": ("부동산", ["부동산", "아파트", "전세"]),
        "economy_industry": ("산업·기업", ["대기업", "실적"]),
        "economy_jobs": ("취업·창업", ["취업", "채용", "스타트업"]),
        "economy_living": ("생활경제", ["물가", "세금", "환율"]),
    }},
    "society": {"name": "사회", "deep": {
        "society_incident": ("사건·사고", ["사건", "사고"]),
        "society_education": ("교육", ["교육부", "대학", "입시"]),
        "society_labor": ("노동", ["노동", "임금", "파업"]),
        "society_law": ("법·재판", ["재판", "판결", "검찰"]),
        "society_welfare": ("복지·인권", ["복지", "인권", "저출생"]),
    }},
    "world": {"name": "세계", "deep": {
        "world_us": ("미국", ["미국", "백악관"]),
        "world_chinajapan": ("중국·일본", ["중국", "일본"]),
        "world_europe": ("유럽", ["유럽", "EU"]),
        "world_conflict": ("분쟁·중동", ["전쟁", "중동", "우크라이나"]),
        "world_intl": ("국제기구·외교", ["유엔", "정상회담"]),
    }},
    "it": {"name": "IT·컴퓨터", "deep": {
        "it_ai": ("인공지능", ["인공지능", "AI", "생성형 AI"]),
        "it_security": ("보안·해킹", ["해킹", "보안", "개인정보 유출"]),
        "it_mobile": ("모바일·기기", ["스마트폰", "갤럭시", "아이폰"]),
        "it_internet": ("인터넷·플랫폼", ["SNS", "유튜브", "플랫폼"]),
        "it_chip": ("반도체", ["반도체", "HBM"]),
        "it_game": ("게임", ["게임", "e스포츠"]),
    }},
    "science": {"name": "과학", "deep": {
        "science_space": ("우주", ["우주", "NASA", "누리호"]),
        "science_bio": ("생명과학", ["유전자", "바이오", "신약"]),
        "science_physchem": ("물리·화학", ["물리학", "화학", "노벨상"]),
        "science_robot": ("로봇·공학", ["로봇", "자율주행"]),
        "science_energy": ("에너지", ["원전", "배터리", "수소"]),
    }},
    "nature": {"name": "자연·환경", "deep": {
        "nature_climate": ("기후변화", ["기후변화", "탄소중립"]),
        "nature_weather": ("날씨·재난", ["폭염", "태풍", "지진"]),
        "nature_ecology": ("동물·생태", ["멸종위기", "생태계"]),
        "nature_pollution": ("환경오염", ["미세먼지", "플라스틱"]),
    }},
    "culture": {"name": "문화·연예", "deep": {
        "culture_screen": ("영화·드라마", ["영화", "드라마", "OTT"]),
        "culture_music": ("음악", ["K팝", "음원", "콘서트"]),
        "culture_books": ("책·전시", ["베스트셀러", "전시회"]),
        "culture_travel": ("여행", ["여행", "관광"]),
    }},
    "sports": {"name": "스포츠", "deep": {
        "sports_soccer": ("축구", ["축구", "손흥민", "K리그"]),
        "sports_baseball": ("야구", ["프로야구", "KBO", "MLB"]),
        "sports_ballgames": ("농구·배구", ["농구", "배구"]),
        "sports_intl": ("국제대회", ["올림픽", "월드컵"]),
    }},
    "life": {"name": "생활·건강", "deep": {
        "life_health": ("건강·의학", ["건강", "질병", "병원"]),
        "life_food": ("음식", ["맛집", "식품"]),
        "life_fashion": ("패션·뷰티", ["패션", "뷰티"]),
        "life_family": ("육아·반려동물", ["육아", "반려동물"]),
    }},
}

# ---- 다중 사용자 (2026-11-27, 03 FR-01-11·NFR-05, 08 ADR-014) ----
# 사용자가 몇 명이든 한 회차에 만드는 분야 수에 상한을 둔다 -> AI 호출 수가 사용자 수와 상관없이 묶인다.
# 분야 1개 = AI 최대 4번 (T2 묶기·고르기 1 + T3 종합 기사 최대 3).
# 상한 5 + 5 이면 회차당 AI 최대 52번(아래 계산), 하루 3회차 156번 -> Gemini 3.1 Flash-Lite 무료 하루 500번
# (비공식 정리값, 07 1-3)의 약 1/3. 다시 시도가 모두 겹치는 최악(약 312번)도 500번 안.
#   회차당 최대 = T1 1 + T3 오늘의 화제 3 + 관심 분야 5 x 4 + 추천 5 x 4 + T4 1 + T6 1 + T5 (기본 1 + 조합 5) = 52
# 늦은 재시도(AI_LATE_RETRY, 2026-11-29)는 기사 0개 페이지만, 페이지당 묶음 3개 x 2번 -> 회차당 최대 +18번.
#   이것까지 모두 겹치는 최악도 하루 312 + 3 x 18 = 366번으로 500번 안 (보통은 혼잡한 회차에만 몇 번).
# 실행 시간도 묶인다: 분야 10개 x 묶음 3 x 기사 5 = 본문 추출 최대 150개 (+ 오늘의 화제 15개).
MAX_INTEREST_FIELDS = 5      # 한 회차에 만드는 깊은 분야(나의 관심 분야) 최대 수
MAX_RECOMMEND_FIELDS = 5     # 한 회차에 만드는 2순위 큰 분야(추천 뉴스) 최대 수
MAX_NOTIFY_AI_PICKS = 5      # 알림 한 줄을 AI(T5)로 고르는 (깊은 분야, 2순위) 조합 최대 수. 넘으면 규칙으로 고름
LEGACY_SETTINGS_DOC = "me"   # 옛 1인용 설정 문서 settings/me - 더 이상 읽지 않음 (주인도 S01 에서 다시 고름)

# 시험 실행용 기본 분야 (Firestore settings 대신). 환경변수로 바꿀 수 있다.
TRIAL_FIRST = os.environ.get("TRIAL_FIRST_CATEGORY", "science")
TRIAL_DEEP = os.environ.get("TRIAL_DEEP_CATEGORY", "science_space")
TRIAL_SECOND = os.environ.get("TRIAL_SECOND_CATEGORY", "economy")


def deep_keywords(deep_code: str) -> list[str]:
    """깊은 분야 코드 -> 검색 키워드 목록."""
    for cat in CATEGORIES.values():
        if deep_code in cat["deep"]:
            return list(cat["deep"][deep_code][1])
    raise KeyError(deep_code)


def category_of_deep(deep_code: str) -> str:
    """깊은 분야 코드 -> 그 깊은 분야가 속한 큰 분야 코드."""
    for code, cat in CATEGORIES.items():
        if deep_code in cat["deep"]:
            return code
    raise KeyError(deep_code)


def first_keyword_of_category(cat_code: str) -> str:
    """큰 분야의 대표 키워드 = 첫 깊은 분야의 첫 키워드 (FR-01-9)."""
    first_deep = next(iter(CATEGORIES[cat_code]["deep"].values()))
    return first_deep[1][0]
