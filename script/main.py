"""뉴스 봐 - 시험 실행 스크립트 (08 ADR-009 `main.py`, 가벼운 시험판).

실제 운영판과 다른 점 (시험용):
- 분야 (다중 사용자, 2026-11-27, FR-01-11): Firestore 열쇠가 있으면 실행 첫 단계에서 `settings` 컬렉션 전체
  (사용자마다 `settings/{uid}`)를 읽어, 고른 사람이 많은 깊은 분야·2순위 큰 분야부터 상한
  (config.MAX_INTEREST_FIELDS·MAX_RECOMMEND_FIELDS) 안에서 만든다. 상한을 넘으면 앞 회차에 못 만든 분야가
  다음 회차에 먼저 만들어진다(fields.py). 옛 1인용 `settings/me` 는 읽지 않는다.
  유효한 문서가 하나도 없으면(NO_SETTINGS / 모두 어긋나면 SETTINGS_INVALID) 오늘의 화제만 처리하고,
  읽기 자체가 실패하면 PAGE_SKIPPED 경고와 함께 오늘의 화제만 처리한다.
  열쇠가 없거나 --no-firestore 이면(내 컴퓨터 시험) config.TRIAL_* 기본 분야 1명분을 쓴다.
- 회차 문서는 schemaVersion 2: 기사마다 category·deepCategory, 회차에 fields(만든 분야 목록) (06 3-3·3-4).
- 알림: 구독자마다 자기 분야 기사(관심 → 추천 → 오늘의 화제) 중 한 줄을 보낸다. (깊은 분야, 2순위) 조합마다
  AI(T5) 1번, 최대 config.MAX_NOTIFY_AI_PICKS 조합 - 넘으면 규칙으로 고른다(fields.rule_pick).
- 결과는 늘 sample_output/ 에 JSON·Markdown 으로 저장하고,
  Firestore 열쇠(환경변수 FIREBASE_SERVICE_ACCOUNT_JSON)가 있으면 Firestore 에도 저장한다(settings_store.py).
  열쇠가 없으면 "Firestore 저장 건너뜀" 안내만 하고 계속한다(실패 아님).
- 나의 관심 분야(FR-01-5)·추천 뉴스(FR-01-6)·다른 분야 한 줄(FR-01-9)은 네이버 키가 있고 분야가 정해졌을 때만 한다.
  추천 뉴스는 2순위 큰 분야의 깊은 분야마다 대표 키워드 1개씩 검색해 같은 수만큼 모은다.
  다른 분야 한 줄은 기본으로 켜져 있고 --no-other-lines 로 끈다 (--other-lines 는 예전 옵션, 지금은 아무 일도 안 함).
- 날씨(FR-01-10): 네이버 키가 있으면 매 회차 `날씨` 최신 기사를 모아 AI(T6)로 짧게 정리해 회차의 `weather` 칸에 둔다.
  못 만들면(키 없음·검색 실패·AI 실패·--no-naver·--no-weather) weather=null + WEATHER_SKIPPED 경고만 남기고 실행은 계속한다.
- 주의 뱃지(FR-02-9): T3·T4 결과의 badges 를 검사해 저장한다. 오늘의 화제 정치 기사는 한 회차 최대 1개,
  같은 한국 날짜 앞 회차 오늘의 화제에 정치 기사가 이미 있으면 이번 회차는 0개(초대형 huge 예외, FR-01-4).
- 원문 본문은 메모리에서만 쓰고 파일에 저장하지 않는다 (NFR-08). 저장하는 것은 글자 수뿐.

실행: .\\.venv\\Scripts\\python.exe main.py [--max-groups 1~3] [--no-naver] [--no-other-lines] [--no-weather] [--no-firestore] [--no-push]
종료 코드: 0 = 끝까지 완료, 2 = Gemini 키가 없어 AI 단계 전에 멈춤(모으기·추출 결과는 저장됨),
          1 = 오류 (Firestore 저장 실패 포함 - 이때도 파일 결과는 남는다, FR-02-6).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from datetime import datetime

import config
import fields as fields_mod
import push
import settings_store
from ai_client import KEY_HELP, AiClient, AiError, is_busy
from ai_tasks import Tasks, add_badge, fill_min_picks, hook_style_issue
from collect import (KST, FetchError, Group, RawArticle, _filter_window, collect_naver, fetch_google_top,
                     naver_keys, naver_search)
from extract import extract_text
from google_link import decode
from trends import fetch_google_trends, load_user_trends, merge_trends


# ---------------- 실행 기록 (D2 runs 모양 + 시험용 단계별 시간) ----------------
class Run:
    def __init__(self) -> None:
        self.started = datetime.now(KST)
        self.run_id = self.started.strftime("%Y%m%d-%H%M")
        h = self.started.hour
        self.slot = "morning" if h < 10 else ("noon" if h < 16 else "evening")  # 06 4-2
        self.timings: dict[str, float] = {}
        self.warnings: list[dict] = []
        self.page_results = {"today": {"result": "empty", "count": 0},
                             "interest": {"result": "empty", "count": 0},
                             "recommend": {"result": "empty", "count": 0}}
        self.decode = {"tried": 0, "succeeded": 0}
        self.extract = {"tried": 0, "succeeded": 0}
        self.store: settings_store.FirestoreStore | None = None   # Firestore 저장 (열쇠 있을 때만)
        self.store_failed = False
        self.push: dict | None = None     # 웹 푸시 단계 결과 (push.new_result 모양)
        self.users: dict[str, dict] = {}      # 분야를 고른 사용자 {uid: {first, deep, second, updatedAt}} - uid 는 출력하지 않음
        self.fields = {"interest": [], "recommend": []}    # 이번 회차에 만들 분야 (fields.choose_fields)
        self.deferred = {"interest": [], "recommend": []}  # 상한 때문에 다음 회차로 미룬 분야
        self.notify_picks: dict[tuple[str, str], str] = {}  # (깊은 분야, 2순위) -> 알림 기사 번호
        self._recent: list[dict] | None = None     # 최근 회차 (한 번만 읽어 정치 확인·분야 순서 돌리기에 같이 씀)
        self._recent_error: str | None = None
        self.use_naver = False                # 관심 분야(네이버) 단계를 할 수 있는지 (키 있음 + --no-naver 아님)
        self._t0 = time.monotonic()

    def warn(self, code: str, detail: str = "") -> None:
        self.warnings.append({"code": code, "detail": detail})
        print(f"  [경고] {code} {detail}".rstrip())

    def step(self, name: str):
        run = self

        class _Step:
            def __enter__(self_inner):
                self_inner.t = time.monotonic()
                print(f"\n== {name} ==")

            def __exit__(self_inner, *exc):
                sec = round(time.monotonic() - self_inner.t, 2)
                run.timings[name] = round(run.timings.get(name, 0) + sec, 2)
                print(f"   ({sec}초)")
                return False
        return _Step()

    def total_sec(self) -> float:
        return round(time.monotonic() - self._t0, 2)


def iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


# ---------------- 단계 함수 ----------------
def prepare_group(g: Group, run: Run) -> None:
    """구글 링크 해독(ADR-007) + 본문 추출(FR-02-2). 본문은 g.articles[].text (메모리)."""
    for a in g.articles:
        if a.link_type == "google":
            run.decode["tried"] += 1
            a.decode_tried = True
            url, ok = decode(a.url)
            if ok:
                run.decode["succeeded"] += 1
                a.url, a.link_type = url, "original"
        if a.link_type == "google":       # 해독 실패 -> 원문 주소가 없으니 추출 시도 안 함
            a.extract_result = "not_tried"
            continue
        run.extract["tried"] += 1
        text, result = extract_text(a.url)
        a.text, a.extract_result = text, result
        if result == "ok":
            run.extract["succeeded"] += 1
        print(f"   - {a.extract_result:<11} {len(a.text):>5}자  {(a.press or '')[:12]:<12} {a.title[:40]}")


def ai_inputs(g: Group) -> list[dict]:
    """T3 입력: 본문 > 요약 > 빈 값 순서 (FR-02-2 '실패하면 요약만')."""
    return [{"press": a.press or "", "title": a.title, "text": a.text or a.summary}
            for a in g.articles]


def build_article(run: Run, g: Group, order: int, res: dict) -> dict:
    """AI 결과 + 출처 -> D3 articles 한 칸 (06 3-4)."""
    return {
        "articleId": f"{run.run_id}_{g.page}_{order}",
        "page": g.page, "category": g.category, "deepCategory": g.deep, "order": order,
        "hookLine": res["hookLine"], "hookNote": res["hookNote"], "hookCandidates": res["hookCandidates"],
        "sensitive": res["sensitive"], "badges": res["badges"], "shortLine": res.get("shortLine", ""),
        "trendUsed": res["trendUsed"],
        "title": res["title"], "body": res["body"],
        "conclusion": res["conclusion"], "isNotify": False,
        "createdAt": iso(datetime.now(KST)), "carriedFrom": None,
        "words": res["words"],
        "sources": [{"press": a.press or "", "title": a.title, "url": a.url,
                     "linkType": a.link_type, "publishedAt": iso(a.published_at),
                     "extractResult": a.extract_result} for a in g.articles],
    }


def describe_candidates(groups: list[Group], chosen: list[Group]) -> list[dict]:
    """sample_output 에 남길 수집 결과. 본문은 남기지 않고 글자 수만."""
    out = []
    for g in groups:
        out.append({
            "page": g.page, "topic": g.topic, "chosen": any(g is c for c in chosen),
            "sources": [{"press": a.press, "title": a.title, "url": a.url, "linkType": a.link_type,
                         "decodeTried": a.decode_tried, "extractResult": a.extract_result,
                         "extractedChars": len(a.text)} for a in g.articles],
        })
    return out


NAVER_AI_ITEMS_MAX = 40   # 관심 분야·추천 뉴스: AI(T2)에 보내는 기사 수 제한 (시험용)


def group_naver_page(run: Run, tasks: Tasks, page: str, field_name: str,
                     items: list[RawArticle], has_key: bool) -> list[Group]:
    """네이버 기사 목록 -> AI 로 같은 사건끼리 묶고 고르기(T2, FR-02-1) -> 고른 묶음 (관심 분야·추천 뉴스 공통).
    묶기 실패 -> GROUP_FALLBACK(최신순 1개씩), 고르기 실패 -> PICK_FALLBACK(위에서 3개),
    그 뒤 최소 2개 채우기(03 v1.9, 묶음이 모자라면 있는 만큼)."""
    groups_idx: list[list[int]] = []
    topics: list[str] = []
    picked_g: list[int] | None = None
    if items and has_key:
        try:
            groups_idx, topics, picked_g = tasks.group_and_pick(
                field_name, [{"title": a.title, "summary": a.summary} for a in items])
        except AiError as e:
            run.warn("GROUP_FALLBACK", f"{page}: {e}")
    if not groups_idx:   # 키 없음 or 묶기 실패 -> 최신순 1개씩
        groups_idx = [[i] for i in range(len(items))]
        topics = [a.title for a in items]
    if picked_g is None:
        if has_key and items:
            run.warn("PICK_FALLBACK", page)
        picked_g = list(range(min(config.MAX_GROUPS_PER_PAGE, len(groups_idx))))
    picked_g = fill_min_picks(groups_idx, picked_g)   # 최소 2개 보여주기 (03 v1.9)
    return [Group(page=page, topic=topics[p] or items[groups_idx[p][0]].title,
                  articles=[items[i] for i in groups_idx[p]]) for p in picked_g]


def collect_recommend(cat_code: str, exclude_urls: set[str]) -> tuple[list[RawArticle], bool]:
    """추천 뉴스 모으기 (FR-01-6): 큰 분야의 깊은 분야마다 대표 키워드(목록의 첫 번째) 1개로 검색해
    깊은 분야마다 같은 수(최대 NAVER_AI_ITEMS_MAX / 깊은 분야 수)만큼 모은다.
    최신순·24시간(부족하면 48시간)·같은 링크 중복 제거는 관심 분야와 같다(collect_naver).
    exclude_urls: 이미 다른 페이지에 고른 기사 링크 - 같은 기사가 두 페이지에 나오지 않게 뺀다.
    돌려주는 값: (깊은 분야를 번갈아 섞은 기사 목록, 어느 깊은 분야든 48시간으로 늘렸는지).
    검색 오류는 예외 (호출한 쪽이 PAGE_SKIPPED 처리)."""
    deeps = list(config.CATEGORIES[cat_code]["deep"].values())
    per = max(1, NAVER_AI_ITEMS_MAX // len(deeps))
    seen = set(exclude_urls)
    per_deep: list[list[RawArticle]] = []
    widened_any = False
    for _name, kws in deeps:
        found, widened = collect_naver([kws[0]])
        widened_any = widened_any or widened
        keep: list[RawArticle] = []
        for a in found:
            if a.url in seen:
                continue
            seen.add(a.url)
            keep.append(a)
            if len(keep) >= per:
                break
        per_deep.append(keep)
    mixed: list[RawArticle] = []   # 골고루: 깊은 분야를 번갈아 하나씩
    for i in range(per):
        mixed += [lst[i] for lst in per_deep if i < len(lst)]
    return mixed, widened_any


# ---------------- 최근 회차 (정치 하루 1개 + 분야 순서 돌리기, 한 번만 읽음) ----------------
def recent_editions(run: Run, store: settings_store.FirestoreStore) -> list[dict] | None:
    """최근 회차를 createdAt 늦은 순으로 읽어 run 에 보관한다. 실패하면 None (이유는 run._recent_error)."""
    if run._recent is None and run._recent_error is None:
        try:
            run._recent = store.read_recent_editions(config.PREV_EDITIONS_READ)
        except settings_store.StoreError as e:
            run._recent_error = str(e)
    return run._recent


# ---------------- 정치 하루 1개 (FR-01-4, 2026-11-19) ----------------
def today_had_politics(editions: list[dict], day, exclude_id: str | None = None) -> bool:
    """같은 한국 날짜(day)의 앞 회차 오늘의 화제에 정치 기사(뱃지 politics)가 있었는지.
    badges 칸이 없는 옛 회차는 판단할 수 없으므로 정치 기사가 없는 것으로 본다(무시)."""
    for ed in editions:
        if exclude_id and ed.get("editionId") == exclude_id:
            continue
        ts = settings_store.to_ts(ed.get("createdAt"))
        if ts is None or ts.tzinfo is None or ts.astimezone(KST).date() != day:
            continue
        for a in ed.get("articles") or []:
            if isinstance(a, dict) and a.get("page") == "today" and "politics" in (a.get("badges") or []):
                return True
    return False


def politics_allowed_today(run: Run) -> bool:
    """이번 회차 오늘의 화제에 (초대형이 아닌) 정치 기사를 1개 고를 수 있는지.
    Firestore 를 쓰지 않거나(열쇠 없음·--no-firestore) 앞 회차 읽기가 실패하면 '최대 1개'만 적용(True)."""
    if run.store is None:
        return True
    eds = recent_editions(run, run.store)
    if eds is None:
        run.warn("POLITICS_CHECK_FAILED", f"앞 회차를 읽지 못해 정치 최대 1개만 적용 ({run._recent_error})")
        return True
    had = today_had_politics(eds, run.started.date(), run.run_id)
    if had:
        print("   오늘 앞 회차에 정치 기사가 있어 이번 회차는 정치 기사를 고르지 않음 (초대형 예외)")
    return not had


# ---------------- 아주 짧은 한 줄 차례 (사용자 결정 2026-11-19) ----------------
def is_short_line_run(started: datetime, slot: str) -> bool:
    """회차 6번(이틀) 묶음마다 정확히 1번 True. 묶음 안 몇 번째인지는 날짜로 정해지는 고정된 무작위라
    같은 회차를 다시 돌려도 결과가 같고, 늘 같은 시각(예: 매번 아침)만 걸리지 않는다."""
    n = config.SHORT_LINE_EVERY_RUNS
    day = started.astimezone(KST).date().toordinal()
    pos = (day % 2) * 3 + {"morning": 0, "noon": 1, "evening": 2}.get(slot, 0)
    block = day // 2
    pick = int(hashlib.md5(str(block).encode()).hexdigest(), 16) % n
    return pos == pick


# ---------------- 날씨 (FR-01-10, 2026-11-19) ----------------
def collect_weather(now: datetime | None = None) -> list[RawArticle]:
    """네이버 뉴스 검색 `오늘 날씨` 최신순 -> 제목에 날씨 말이 있는 것만 -> 24시간(없으면 48시간) 안, 같은 링크 중복 제거 -> 앞에서 몇 개."""
    now = now or datetime.now(KST)
    found = naver_search(config.WEATHER_QUERY, config.WEATHER_DISPLAY)
    found = [a for a in found if any(w in a.title for w in config.WEATHER_TITLE_WORDS)]   # 제목에 날씨 말이 있는 기사만
    recent = _filter_window(found, now, config.WINDOW_HOURS) or _filter_window(found, now, config.WINDOW_HOURS_WIDE)
    return recent[: config.WEATHER_ARTICLES]


def make_weather(run: Run, tasks: Tasks) -> dict | None:
    """날씨 기사 모으기 + 본문 추출(FR-02-2 와 같은 extract_text) + AI 정리(T6) -> weather 칸.
    어떤 실패도 실행을 멈추지 않는다: weather=null + WEATHER_SKIPPED 경고. 본문은 메모리에서만 쓴다(NFR-08).
    날씨 기사 본문 추출은 실행 기록의 extract 숫자(종합 기사용)에 넣지 않는다."""
    try:
        arts = collect_weather()
        if not arts:
            run.warn("WEATHER_SKIPPED", "날씨 기사 없음")
            return None
        items, ok = [], 0
        for a in arts:
            text, result = extract_text(a.url)
            ok += result == "ok"
            items.append({"press": a.press or "", "title": a.title, "url": a.url,
                          "text": (text or a.summary)[: config.WEATHER_TEXT_MAX_CHARS]})
        print(f"   날씨 기사 {len(arts)}개 (본문 추출 {ok}개 성공)")
        w = tasks.weather(items, {"date": run.started.date().isoformat(), "slot": run.slot})
        print(f"   날씨 띠: [{w['sky']}] {w['line']} (출처 {len(w['sources'])}개)")
        return w
    except AiError as e:
        run.warn("WEATHER_SKIPPED", f"AI 실패: {str(e)[:80]}")
    except Exception as e:   # 검색 오류·예상 못 한 오류
        run.warn("WEATHER_SKIPPED", f"{type(e).__name__} {str(e)[:80]}")
    return None


# ---------------- 사람별 알림 한 줄 (FR-01-11·FR-04-2, 2026-11-27) ----------------
def pick_personal(run: Run, tasks: Tasks, articles: list[dict], base_id: str) -> dict[tuple[str, str], str]:
    """알림 구독이 있는 사용자들의 (깊은 분야, 2순위) 조합마다 알림 기사 1개 -> {조합: 기사 번호}.

    - 후보 = 그 사람에게 보이는 기사: 관심 분야(깊은 분야 일치) -> 추천 뉴스(2순위 일치) -> 오늘의 화제.
    - 관심·추천 기사가 하나도 없는 조합은 넣지 않는다 (push 가 회차 기본 알림 기사를 보냄, AI 호출 없음).
    - 사람 수 많은 조합부터 최대 config.MAX_NOTIFY_AI_PICKS 개만 AI(T5)로 고르고, 나머지·AI 실패는 규칙으로 고른다.
    - 구독 목록을 못 읽으면 분야를 고른 모든 사용자 기준으로 센다.
    """
    try:
        uids = run.store.read_push_uids() if run.store is not None else None
    except settings_store.StoreError:
        uids = None
    picks: dict[tuple[str, str], str] = {}
    ai_left = config.MAX_NOTIFY_AI_PICKS
    for deep, second in fields_mod.notify_combos(run.users, uids):
        interest, recommend, today = fields_mod.candidates_for(articles, deep, second)
        if not interest and not recommend:
            continue
        cands = interest + recommend + today
        if ai_left > 0 and len(cands) > 1:
            ai_left -= 1
            try:
                i = tasks.pick_notify([{"hookLine": a["hookLine"], "title": a["title"],
                                        "sourceCount": len(a["sources"])} for a in cands])
                picks[(deep, second)] = cands[i]["articleId"]
                continue
            except AiError as e:
                run.warn("NOTIFY_FALLBACK", f"{deep}/{second}: {e}")
        picks[(deep, second)] = fields_mod.rule_pick(articles, deep, second, base_id)
    return picks


# ---------------- 저장 ----------------
def run_record(run: Run, status: str, edition: dict | None, ai: AiClient, finished: bool = True) -> dict:
    """D2 runs 모양 (06 3-2) + 시험용 칸 stepTimingsSec. finished=False 는 시작할 때의 "running" 기록."""
    return {
        "runId": run.run_id, "slot": run.slot, "trigger": os.environ.get("RUN_TRIGGER", "manual"),  # 예약 실행이면 워크플로가 schedule 로 넣음 (06 3-2)
        "startedAt": iso(run.started), "finishedAt": iso(datetime.now(KST)) if finished else None,
        "durationSec": run.total_sec() if finished else None, "status": status,
        "editionId": edition["editionId"] if edition else None,
        "categoriesUsed": categories_used(run),   # 06 3-2 (2026-11-27 모양 바뀜): 분야 없으면 null
        "pageResults": run.page_results,
        "otherLinesCount": len(edition["otherLines"]) if edition else 0,
        "aiCalls": ai.calls, "googleDecode": run.decode, "extract": run.extract,
        "warnings": run.warnings, "errorMessage": None,
        "push": run.push,                 # 웹 푸시 단계 결과 (push.py, 06 3-2) - 그 단계 전에는 None
        "schemaVersion": settings_store.SCHEMA_VERSION,
        # ---- 시험 실행에만 있는 칸 (Firestore 에는 올리지 않음) ----
        "stepTimingsSec": run.timings,
    }


TRIAL_CATEGORIES = {"first": config.TRIAL_FIRST, "deep": config.TRIAL_DEEP, "second": config.TRIAL_SECOND}
TRIAL_UID = "trial"   # 시험 실행(열쇠 없음·--no-firestore)의 가상 사용자 1명


def has_fields(run: Run) -> bool:
    return bool(run.fields["interest"] or run.fields["recommend"])


def categories_used(run: Run) -> dict | None:
    """06 3-2 `categoriesUsed` (2026-11-27 다중 사용자 모양): 이번 회차에 만든 분야 + 미룬 분야 + 사용자 수.
    분야가 없거나 네이버 단계를 못 하면 null. uid 는 남기지 않는다(사람 수만)."""
    if not has_fields(run) or not run.use_naver:
        return None
    return {"interest": list(run.fields["interest"]), "recommend": list(run.fields["recommend"]),
            "deferred": {"interest": list(run.deferred["interest"]), "recommend": list(run.deferred["recommend"])},
            "users": len(run.users)}


def set_users(run: Run, users: dict[str, dict], last_fields: dict | None) -> None:
    """사용자 목록 -> 이번 회차에 만들 분야 (상한 + 순서 돌리기, fields.py)."""
    run.users = users
    ch = fields_mod.choose_fields(users, last_fields)
    run.fields = {"interest": ch["interest"], "recommend": ch["recommend"]}
    run.deferred = ch["deferred"]
    print(f"분야 설정: 사용자 {len(users)}명 / 관심 분야 {run.fields['interest']} / 추천 뉴스 {run.fields['recommend']}")
    n_def = len(run.deferred["interest"]) + len(run.deferred["recommend"])
    if n_def:
        run.warn("FIELDS_DEFERRED", f"상한 때문에 다음 회차로 미룸: interest {run.deferred['interest']}, "
                                    f"recommend {run.deferred['recommend']}")


def load_categories(run: Run, store: settings_store.FirestoreStore | None) -> None:
    """실행 첫 단계: `settings` 컬렉션 전체 읽기 + 검사 (06 3-1·8-2 R9, FR-01-2 예외·FR-01-11). 결과는 run.users·run.fields.

    - 유효한 문서가 하나도 없음 -> NO_SETTINGS (어긋난 문서만 있으면 SETTINGS_INVALID): 분야 없음(오늘의 화제만).
      어긋난 문서가 섞여 있으면 그 문서만 빼고 SETTINGS_INVALID 경고(문서 수와 이유만, uid·값은 남기지 않음).
    - 읽기 실패(연결·인터넷 등) -> 분야를 모르는 것이므로 오늘의 화제만 + PAGE_SKIPPED (외부 오류로 페이지를
      건너뜀, 06 4-6). 시험 기본 분야로 대신하지 않는다(사용자가 고르지 않은 분야를 처리하게 되므로, FR-01-2).
    """
    run.users, run.fields = {}, {"interest": [], "recommend": []}
    if store is None:
        run.warn("PAGE_SKIPPED", "interest: 분야 설정을 읽지 못함 (Firestore 연결 실패)")
        return
    try:
        docs = store.read_all_settings()
    except settings_store.StoreError as e:
        run.warn("PAGE_SKIPPED", f"interest: 분야 설정을 읽지 못함 ({e})")
        return
    users, invalid, reasons = fields_mod.collect_users(docs)
    if invalid:
        run.warn("SETTINGS_INVALID", f"{invalid}개 문서: {', '.join(sorted(set(reasons)))}")
    if not users:
        if not invalid:
            run.warn("NO_SETTINGS")
        return
    eds = recent_editions(run, store)   # 실패하면 순서 돌리기 없이 사람 수 순 (정치 확인 단계에서 경고)
    set_users(run, users, fields_mod.last_edition_fields(eds or []))


def open_store(run: Run, ai: AiClient, disabled: bool) -> None:
    """열쇠가 있으면 Firestore 에 연결해 `settings` 전체를 읽고, runs/{runId} 에 "running" 을 1번 쓴다
    (06 3-2 쓰는 시점 ①). 열쇠가 없거나 --no-firestore 이면 시험 기본 분야(config.TRIAL_*)를 쓴다."""
    if disabled or not settings_store.has_key():
        set_users(run, {TRIAL_UID: dict(TRIAL_CATEGORIES, updatedAt=0.0)}, None)
        why = "--no-firestore" if disabled else f"열쇠 환경변수 {settings_store.ENV_KEY} 없음"
        print(f"Firestore 저장 건너뜀 ({why}). 결과는 파일로만 저장합니다. 분야는 시험 기본값(config.TRIAL_*)을 씁니다.")
        return
    try:
        store = settings_store.FirestoreStore(settings_store.connect())
    except settings_store.StoreError as e:
        run.store_failed = True
        run.warn("FIRESTORE_SAVE_FAILED", str(e))
        load_categories(run, None)
        return
    load_categories(run, store)
    try:
        store.save_run_started(run_record(run, "running", None, ai, finished=False))
        run.store = store
        print(f"Firestore 저장 켜짐: runs/{run.run_id} 에 실행 시작을 기록했습니다.")
    except settings_store.StoreError as e:
        run.store_failed = True
        run.warn("FIRESTORE_SAVE_FAILED", str(e))


def save(run: Run, status: str, edition: dict | None, candidates: list[dict],
         ai: AiClient, notes: list[str], trends: list[dict] | None = None) -> tuple[str, str]:
    """Firestore(열쇠 있을 때) -> 파일 순서로 저장. Firestore 가 실패해도 파일은 늘 남고 경고가 기록된다."""
    config.OUTPUT_DIR.mkdir(exist_ok=True)
    record = run_record(run, status, edition, ai)
    if run.store is not None:
        try:
            for n in run.store.save_result(record, edition):
                print(f"  [Firestore 저장 전 검사] {n}")
            print(f"Firestore 저장 완료: runs/{run.run_id}" + (f" + editions/{edition['editionId']}" if edition else ""))
        except settings_store.StoreError as e:
            run.store_failed = True
            run.warn("FIRESTORE_SAVE_FAILED", str(e))   # record["warnings"] 는 run.warnings 와 같은 목록
            record["errorMessage"] = str(e)
    doc = {
        "trial": {
            "about": "시험 실행 결과. Firestore 열쇠가 있으면 runs·editions 에도 저장(시험용 칸 제외). "
                     "원문 본문은 저장하지 않고 글자 수만 남김(NFR-08).",
            "model": config.AI_MODEL, "geminiKey": AiClient.has_key(),
            "naverKey": naver_keys() is not None, "notes": notes,
            "firestore": "saved" if run.store is not None and not run.store_failed
                         else ("failed" if run.store_failed else "skipped"),
        },
        "run": record, "edition": edition, "collected": candidates, "trends": trends or [],
    }
    base = config.OUTPUT_DIR / f"run_{run.run_id}"
    jpath, mpath = base.with_suffix(".json"), base.with_suffix(".md")
    jpath.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    mpath.write_text(to_markdown(doc), encoding="utf-8")
    return str(jpath), str(mpath)


def to_markdown(doc: dict) -> str:
    r, e, t = doc["run"], doc["edition"], doc["trial"]
    L = [f"# 뉴스 봐 시험 실행 결과 - {r['runId']}", "",
         "| 항목 | 값 |", "|---|---|",
         f"| 상태 | {r['status']} |", f"| 회차 | {r['slot']} |",
         f"| AI 모델 | {t['model']} (키 {'있음' if t['geminiKey'] else '없음'}) |",
         f"| 네이버 키 | {'있음' if t['naverKey'] else '없음'} |",
         f"| 전체 걸린 시간 | {r['durationSec']}초 |",
         f"| AI 호출 수 | {r['aiCalls']} |",
         f"| 구글 링크 해독 | {r['googleDecode']['succeeded']}/{r['googleDecode']['tried']} 성공 |",
         f"| 본문 추출 | {r['extract']['succeeded']}/{r['extract']['tried']} 성공 |", "",
         "## 단계별 걸린 시간", "", "| 단계 | 초 |", "|---|---:|"]
    L += [f"| {k} | {v} |" for k, v in r["stepTimingsSec"].items()]
    if t["notes"]:
        L += ["", "## 메모", ""] + [f"- {n}" for n in t["notes"]]
    if doc.get("trends"):
        L += ["", "## 요즘 화제 키워드 (AI에게 건넨 재료)", ""]
        L += [f"- {x['keyword']} ({'직접 적음' if x['from'] == 'user' else '구글 트렌드'})"
              + (f" — {x['about'][0]}" if x["about"] else "") for x in doc["trends"]]
    if r["warnings"]:
        L += ["", "## 경고", ""] + [f"- `{w['code']}` {w['detail']}" for w in r["warnings"]]
    if e:
        w = e.get("weather")
        if w:
            L += ["", f"## 날씨 띠 [{w['sky']}] {w['line']}", "", f"**{w['title']}**", "", w["body"], "",
                  "출처:"] + [f"- {s['press']} · [{s['title']}]({s['url']})" for s in w["sources"]]
        else:
            L += ["", "## 날씨 띠", "", "(이번 회차는 날씨를 만들지 못해 띠를 숨김 - 경고 WEATHER_SKIPPED)"]
        L += ["", "## 종합 기사", ""]
        for a in e["articles"]:
            mark = (" 🔔 알림용" if a["isNotify"] else "") + (" (조심할 기사: 차분한 한 줄)" if a.get("sensitive") else "")
            mark += f" 뱃지 {a['badges']}" if a.get("badges") else ""
            L += [f"### [{a['page']} #{a['order']}] {a['hookLine']}{mark}", ""]
            if not a.get("sensitive"):
                L += ["> \"오늘의 한 문장\"은 흥미를 위해 사실을 과장할 수 있어요. 정확한 내용은 꼭 기사 본문에서 확인해 주세요.", ""]
            L += [
                  f"**{a['title']}** ({len(a['body'])}자)", "", a["body"], "",
                  f"**한 줄 결론**: {a['conclusion']}", ""]
            if a.get("trendUsed"):
                L += [f"**엮은 화제 키워드**: {a['trendUsed']}", ""]
            if a.get("hookCandidates"):
                L += ["**한 줄 후보** (AI가 이 중에서 골라 다듬음):"] + [f"- {c}" for c in a["hookCandidates"]] + [""]
            if a.get("hookNote"):
                L += [f"**AI 이해 메모** (이 메모로 한 줄을 만듦): {a['hookNote']}", ""]
            if a["words"]:
                L += ["어려운 단어:"] + [f"- **{w['word']}**: {w['explanation']}" for w in a["words"]] + [""]
            L += ["출처:"] + [f"- {s['press']} · [{s['title']}]({s['url']}) ({s['linkType']}, 추출 {s['extractResult']})"
                             for s in a["sources"]] + [""]
        if e["otherLines"]:
            L += ["## 다른 분야 한 줄", ""] + [f"- [{o['category']}] [{o['hookLine']}]({o['url']})" + (f" (엮은 키워드: {o['trendUsed']})" if o.get("trendUsed") else "")
                                                + (f" 뱃지 {o['badges']}" if o.get("badges") else "")
                                                for o in e["otherLines"]]
    L += ["", "## 모은 기사 묶음 (본문은 저장하지 않음, 글자 수만)", ""]
    for c in doc["collected"]:
        L += [f"### {'✅ 선택' if c['chosen'] else '후보'} [{c['page']}] {c['topic']}", "",
              "| 언론사 | 제목 | 링크 종류 | 추출 결과 | 추출 글자 수 |", "|---|---|---|---|---:|"]
        L += [f"| {s['press'] or ''} | {s['title'].replace('|', '/')} | {s['linkType']} | {s['extractResult']} | {s['extractedChars']} |"
              for s in c["sources"]]
        L.append("")
    return "\n".join(L) + "\n"


# ---------------- 웹 푸시 (ADR-013, 06 5-2) ----------------
def push_step(run: Run, edition: dict | None, disabled: bool) -> None:
    """Firestore 저장이 성공한 회차만 알림을 보낸다. 실패해도 회차 저장 결과는 그대로, 경고만 (ADR-013 6번)."""
    if disabled:
        print("알림 건너뜀 (--no-push).")
        return
    if run.store is None or run.store_failed or not edition:
        print("알림 건너뜀 (Firestore 에 저장한 새 회차가 없음).")
        return
    with run.step("8 웹 푸시 보내기"):
        try:
            stored, _ = settings_store.edition_doc(edition)   # Firestore 에 실제로 저장된 모양 기준 (R2·R4 고침 반영)
            res, warns = push.send_edition(run.store.client, stored, slot=run.slot, started=run.started,
                                           trigger=os.environ.get("RUN_TRIGGER", "manual"),
                                           users=run.users, picks=run.notify_picks)
        except Exception as e:                                 # 예상 못 한 오류도 실행은 성공으로 둠
            res = dict(push.new_result(), result="failed")
            warns = [{"code": "PUSH_FAILED", "detail": f"알림 단계 오류 ({type(e).__name__})"}]
        for w in warns:
            run.warn(w["code"], w["detail"])
        run.push = res
        print(f"   알림 결과: {res['result']} (보냄 {res['sent']}, 중복 {res['duplicate']}, "
              f"끊김 {res['expired']}, 실패 {res['failed']})")
        try:
            run.store.save_push_result(run.run_id, res, run.warnings)
        except settings_store.StoreError as e:
            print(f"  [경고] 알림 결과를 실행 기록에 쓰지 못함: {e}")


def pick_late_retry(deferred: list[tuple[Group, str]], counters: dict[str, int]
                    ) -> tuple[list[tuple[Group, str]], list[tuple[Group, str]]]:
    """혼잡으로 따로 둔 묶음 중 늦은 재시도할 것 / 그냥 건너뛸 것을 나눈다 (2026-11-29).
    기사 0개로 끝난 페이지만, 페이지당 최대 MAX_GROUPS_PER_PAGE 묶음. 순서는 페이지(오늘의 화제 -> 관심 -> 추천),
    그 안에서는 분야마다 첫 묶음부터 돌아가며 (여러 사람 분야가 고루 다시 시도되게), 같은 분야 안은 원래 순서."""
    retry: list[tuple[Group, str]] = []
    for page in counters:
        if counters[page]:
            continue
        mine = [d for d in deferred if d[0].page == page]
        seen: dict[tuple, int] = {}
        ranked = []
        for i, d in enumerate(mine):
            key = (d[0].category, d[0].deep)
            ranked.append((seen.get(key, 0), i, d))
            seen[key] = seen.get(key, 0) + 1
        retry += [d for _, _, d in sorted(ranked, key=lambda x: (x[0], x[1]))][: config.MAX_GROUPS_PER_PAGE]
    left = [d for d in deferred if not any(d is r for r in retry)]
    return retry, left


# ---------------- 전체 흐름 ----------------
def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # PowerShell 한글 깨짐 방지
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="뉴스 봐 시험 실행")
    ap.add_argument("--max-groups", type=int, default=3, choices=[1, 2, 3],
                    help="오늘의 화제 묶음 최대 수 (기본 3)")
    ap.add_argument("--no-naver", action="store_true", help="네이버 키가 있어도 관심 분야를 건너뜀")
    ap.add_argument("--no-other-lines", action="store_true", help="다른 분야 한 줄(T4)을 건너뜀 (기본은 켜짐, 네이버 키 필요)")
    ap.add_argument("--other-lines", action="store_true", help="예전 옵션 - 지금은 기본으로 켜져 있어 아무 일도 안 함")
    ap.add_argument("--no-weather", action="store_true", help="날씨(T6)를 건너뜀 - 회차 weather 는 null (기본은 켜짐, 네이버 키 필요)")
    ap.add_argument("--no-firestore", action="store_true", help="열쇠가 있어도 Firestore 에 저장하지 않고 파일로만")
    ap.add_argument("--no-push", action="store_true", help="VAPID 열쇠가 있어도 웹 푸시를 보내지 않음")
    args = ap.parse_args(argv)

    run, ai = Run(), AiClient()
    tasks = Tasks(ai)
    has_key = AiClient.has_key()
    use_naver = naver_keys() is not None and not args.no_naver
    run.use_naver = use_naver
    notes: list[str] = []
    print(f"뉴스 봐 시험 실행 {run.run_id} / 모델 {config.AI_MODEL} / "
          f"Gemini 키 {'있음' if has_key else '없음'} / 네이버 키 {'있음' if naver_keys() else '없음'}")
    if not tasks.hook_examples:
        run.warn("EXAMPLES_FILE_MISSING")
    open_store(run, ai, args.no_firestore)

    # ⓪ 요즘 화제 키워드 (A7 + trends.txt, FR-03-4) - 실패해도 한 줄은 키워드 없이 그대로 만든다
    trends: list[dict] = []
    with run.step("0 요즘 화제 키워드 모으기"):
        google: list[dict] = []
        try:
            google = fetch_google_trends()
        except Exception as e:
            run.warn("TRENDS_SKIPPED", f"구글 트렌드 오류 {e if isinstance(e, FetchError) else type(e).__name__}")
        trends = merge_trends(load_user_trends(), google)
        print(f"   키워드 {len(trends)}개 (직접 적은 것 {sum(t['from'] == 'user' for t in trends)}개)")

    all_groups: list[Group] = []
    chosen: list[Group] = []
    backups: list[Group] = []      # 오늘의 화제: 고르지 않은 후보 (건너뛸 때 다음 순서로 사용)

    # ① 오늘의 화제 모으기 (A1, FR-01-4)
    today: list[Group] = []
    with run.step("1 오늘의 화제 RSS 모으기"):
        try:
            today = fetch_google_top()
            print(f"   후보 묶음 {len(today)}개, 기사 {sum(len(g.articles) for g in today)}개")
        except Exception as e:
            # FetchError 글 = "HTTPError 503 (3번 시도)" 처럼 상태 번호·시도 횟수까지
            run.warn("PAGE_SKIPPED", f"today: RSS 오류 {e if isinstance(e, FetchError) else type(e).__name__}")
    all_groups += today

    # ② 오늘의 화제 고르기 (T1) - 정치 기사는 한 회차 최대 1개, 오늘 앞 회차에 있었으면 0개 (FR-01-4)
    politics_groups: list[Group] = []   # T1 이 정치 기사로 본 후보 묶음 -> 종합 기사에 politics 뱃지 보장
    if today:
        with run.step("2 오늘의 화제 고르기(AI T1)"):
            order = list(range(len(today)))
            if has_key:
                try:
                    picked, pol = tasks.pick_today([{"title": g.topic, "related": [a.title for a in g.articles[1:]]}
                                                    for g in today], politics_allowed_today(run))
                    politics_groups = [today[i] for i in sorted(pol)]
                    # 건너뛸 때 대신 쓰는 후보에는 정치 기사를 넣지 않는다 (정치 제한이 대체로 깨지지 않게)
                    order = picked + [i for i in range(len(today)) if i not in picked and i not in pol]
                    n = len(picked)
                except AiError as e:
                    run.warn("PICK_FALLBACK", f"today: {e}")
                    n = args.max_groups
            else:
                notes.append("Gemini 키 없음 -> 오늘의 화제는 AI 고르기 대신 RSS 위에서부터 사용 (PICK_FALLBACK 과 같은 동작)")
                n = args.max_groups
            n = min(n, args.max_groups)
            chosen += [today[i] for i in order[:n]]
            backups = [today[i] for i in order[n:]]
            print(f"   고른 묶음: {[g.topic[:25] for g in chosen]}")

    # ③ 나의 관심 분야 (A2 + T2, FR-01-5) + ③-2 추천 뉴스 (A2 + T2, FR-01-6) - 네이버 키가 있고 분야가 정해졌을 때만
    #    다중 사용자 (FR-01-11): 이번 회차에 만들 깊은 분야·큰 분야마다 한 번씩 (상한 안, run.fields)
    if use_naver and not has_fields(run):
        notes.append("분야 없음(설정 없음·규칙 어긋남·읽기 실패) -> 오늘의 화제만 처리, 관심 분야·추천 뉴스·다른 분야 한 줄 건너뜀 (FR-01-2 예외)")
    elif use_naver:
        for deep in run.fields["interest"]:
            first = config.category_of_deep(deep)
            with run.step("3 나의 관심 분야 네이버 검색 + 묶기(AI T2)"):
                try:
                    kws = config.deep_keywords(deep)
                    items, widened = collect_naver(kws)
                    if widened:
                        run.warn("WINDOW_48H", "interest")
                    items = items[:NAVER_AI_ITEMS_MAX]   # AI 에 보내는 양 제한 (시험용)
                    print(f"   [{deep}] 키워드 {kws} -> 기사 {len(items)}개")
                    ig = group_naver_page(run, tasks, "interest", config.CATEGORIES[first]["name"], items, has_key)
                    for g in ig:
                        g.category, g.deep = first, deep
                    chosen += ig
                    all_groups += ig
                except Exception as e:
                    run.warn("PAGE_SKIPPED", f"interest {deep}: {type(e).__name__} {str(e)[:80]}")
        for second in run.fields["recommend"]:
            with run.step("3-2 추천 뉴스 네이버 검색 + 묶기(AI T2)"):
                try:
                    used = {a.url for g in chosen for a in g.articles}   # 다른 분야에 이미 고른 기사는 빼기
                    items, widened = collect_recommend(second, used)
                    if widened:
                        run.warn("WINDOW_48H", "recommend")
                    print(f"   {config.CATEGORIES[second]['name']} 깊은 분야별 대표 키워드 -> 기사 {len(items)}개")
                    rg = group_naver_page(run, tasks, "recommend", config.CATEGORIES[second]["name"], items, has_key)
                    for g in rg:
                        g.category = second
                    chosen += rg
                    all_groups += rg
                except Exception as e:
                    run.warn("PAGE_SKIPPED", f"recommend {second}: {type(e).__name__} {str(e)[:80]}")
    else:
        notes.append("네이버 키 없음(또는 --no-naver) -> 나의 관심 분야·추천 뉴스·다른 분야 한 줄 건너뜀")

    # ④ 링크 해독 + 본문 추출 (ADR-007, FR-02-2)
    with run.step("4 구글 링크 해독 + 본문 추출"):
        for g in chosen:
            print(f"  [{g.page}] {g.topic[:40]}")
            prepare_group(g, run)
    if run.decode["tried"] and run.decode["succeeded"] < run.decode["tried"]:
        run.warn("GOOGLE_DECODE_LOW", f"{run.decode['succeeded']}/{run.decode['tried']}")

    # ⑤ AI 단계 - 키가 없으면 여기서 친절하게 멈춘다
    if not has_key:
        print("\n" + KEY_HELP)
        run.warn("AI_KEY_MISSING", "시험 실행 전용 경고")
        for g in chosen:
            run.page_results[g.page]["result"] = "empty"
        j, m = save(run, "no_result", None, describe_candidates(all_groups, chosen), ai, notes, trends)
        print(f"\n모으기·추출 결과만 저장했습니다:\n  {j}\n  {m}")
        return 2

    articles: list[dict] = []
    group_of: dict[str, Group] = {}
    with run.step("5 종합 기사 + 단어 해설 + 이해 메모 + 어그로 한 줄(AI T3)"):
        queue = list(chosen)
        counters = {"today": 0, "interest": 0, "recommend": 0}
        deferred: list[tuple[Group, str]] = []   # AI 혼잡(503·429)으로 실패해 따로 둔 (묶음, 오류 글)

        def write_one(g: Group) -> str | None:
            """묶음 1개 -> 종합 기사 1개 (번호·정치 뱃지·group_of 까지). 성공 None, 실패하면 오류 글."""
            order = counters[g.page] + 1
            try:
                res, warns = tasks.write_article(ai_inputs(g), trends)
            except AiError as e:
                return str(e)
            for w in warns:
                code, _, detail = w.partition(" ")
                run.warn(code, f"{g.page} #{order}: {detail}")
            counters[g.page] = order
            art = build_article(run, g, order, res)
            if any(g is p for p in politics_groups):     # T1 판정과 뱃지가 어긋나지 않게 (FR-02-9)
                art["badges"] = add_badge(art["badges"], "politics")
            articles.append(art)
            group_of[art["articleId"]] = g
            print(f"  [{g.page} #{order}] {res['hookLine']}  (본문 {len(res['body'])}자, 단어 {len(res['words'])}개)")
            return None

        while queue:
            g = queue.pop(0)
            no_text = all(not a.text for a in g.articles) and all(not a.summary for a in g.articles)
            if no_text:
                if len(g.articles) <= 1:        # 제목 1개뿐 -> 건너뛰고 다음 순서 묶음 (FR-02-2)
                    run.warn("AI_GROUP_SKIPPED", f"{g.page}: 제목 1개뿐, 본문 없음")
                    if g.page == "today" and backups:
                        nxt = backups.pop(0)
                        print(f"  다음 순서 묶음으로 대체: {nxt.topic[:40]}")
                        prepare_group(nxt, run)
                        chosen.append(nxt)
                        queue.insert(0, nxt)
                    continue
                run.warn("TITLE_ONLY", f"{g.page}: {g.topic[:30]}")
            err = write_one(g)
            if err is None:
                continue
            if is_busy(err):   # 서버 혼잡·한도 초과 -> 버리지 않고 따로 둔다 (아래 늦은 재시도 후보)
                deferred.append((g, err))
                print(f"  [{g.page}] AI 혼잡으로 실패 - 따로 둠: {g.topic[:30]}")
            else:
                run.warn("AI_GROUP_SKIPPED", f"{g.page} #{counters[g.page] + 1}: {err}")
        # 늦은 재시도 (2026-11-29): 혼잡이 몇 분 이어져 기사 0개로 끝난 페이지만, 쉬었다가 한 번 더 (같은 길로)
        retry, left = pick_late_retry(deferred, counters)
        for g, err in left:   # 이미 기사가 있는 페이지 / 상한 밖 -> 다시 시도하지 않음 (AI 호출 묶기)
            run.warn("AI_GROUP_SKIPPED", f"{g.page}: {err}")
        if retry:
            pages = sorted({g.page for g, _ in retry}, key=list(counters).index)
            run.warn("AI_LATE_RETRY", f"{len(retry)}묶음 ({', '.join(pages)}) - "
                                      f"{config.AI_LATE_RETRY_WAIT_SEC}초 쉬고 다시 시도")
            time.sleep(config.AI_LATE_RETRY_WAIT_SEC)
            fails = 0
            for g, err in retry:
                if fails >= config.AI_LATE_RETRY_GIVE_UP:   # 혼잡이 안 끝남 -> 남은 묶음은 포기 (실행 시간 묶기)
                    run.warn("AI_GROUP_SKIPPED", f"{g.page}: {err} (늦은 재시도 중단)")
                    continue
                err2 = write_one(g)
                if err2 is None:
                    fails = 0
                    run.warn("AI_LATE_RETRY", f"{g.page} #{counters[g.page]}: 성공")
                else:
                    fails += 1
                    run.warn("AI_GROUP_SKIPPED", f"{g.page}: {err2} (늦은 재시도도 실패)")
        for p, c in counters.items():
            if c:
                run.page_results[p] = {"result": "new", "count": c}

    # ⑥ 다른 분야 한 줄 (T4, FR-01-9) - 기본으로 켜짐. 어떤 실패도 실행을 멈추지 않고 칸만 숨긴다
    other_lines: list[dict] = []
    if args.no_other_lines:
        notes.append("--no-other-lines -> 다른 분야 한 줄 건너뜀")
    elif use_naver and has_fields(run):   # 아무도 분야를 고르지 않았으면 미표시 (FR-01-9 v1.5)
        with run.step("6 다른 분야 한 줄(AI T4)"):
            # 다중 사용자 (FR-01-11): 큰 분야 모두 1줄씩 만들고, 앱이 각자 1·2순위 분야 줄을 숨긴다.
            # 정치 칸은 그대로 뺀다 (03 v2.1) - 정치를 고른 사람은 어차피 자기 분야 줄이 숨겨지므로 예외가 필요 없다.
            others = [c for c in config.CATEGORIES if c not in config.OTHER_LINES_SKIP]
            cands: dict[str, list[RawArticle]] = {}
            for cat in others:
                try:
                    found = naver_search(config.first_keyword_of_category(cat), config.NAVER_DISPLAY_OTHER)
                    if found:
                        cands[cat] = found
                except Exception as e:
                    run.warn("PAGE_SKIPPED", f"other {cat}: {type(e).__name__}")
            try:
                if not cands:
                    raise AiError("모든 분야에 기사가 없음")   # AI 호출 없이 칸 숨김
                lines = tasks.other_lines({c: [{"title": a.title, "summary": a.summary} for a in arts]
                                           for c, arts in cands.items()}, trends)
                for ln in lines:
                    a = cands[ln["category"]][ln["index"]]
                    issue = hook_style_issue(ln["hookLine"])
                    if issue:
                        run.warn("HOOK_STYLE", f"other {ln['category']}: {issue}")
                    other_lines.append({"category": ln["category"], "hookLine": ln["hookLine"],
                                        "sensitive": ln["sensitive"], "badges": ln["badges"],
                                        "trendUsed": ln["trendUsed"],
                                        "articleTitle": a.title, "url": a.url, "linkType": a.link_type,
                                        "press": a.press, "publishedAt": iso(a.published_at)})
                print(f"   한 줄 {len(other_lines)}개 (후보 분야 {len(cands)}개)")
            except Exception as e:   # AI 실패·예상 못 한 오류 -> 이번 회차 칸 숨김 (FR-01-9 예외)
                other_lines = []
                run.warn("OTHER_LINES_HIDDEN", f"{type(e).__name__} {str(e)[:80]}")

    # ⑥-2 날씨 (네이버 검색 + T6, FR-01-10) - 실패해도 실행은 계속, weather=null + WEATHER_SKIPPED
    weather = None
    if args.no_weather:
        run.warn("WEATHER_SKIPPED", "--no-weather")
    elif not use_naver:
        run.warn("WEATHER_SKIPPED", "네이버 키 없음 또는 --no-naver")
    elif articles:   # 새 기사가 없으면 회차를 저장하지 않으므로 날씨도 만들지 않는다 (AI 호출 아낌)
        with run.step("6-2 날씨 기사 모으기 + 정리(AI T6)"):
            weather = make_weather(run, tasks)

    # ⑦ 알림용 한 줄 고르기 (T5, FR-04-2) - 회차 기본 1개(오늘의 화제 중) + 사람별 조합 (FR-01-11)
    notify_id = None
    if articles:
        with run.step("7 알림용 한 줄 고르기(AI T5)"):
            pool = [a for a in articles if a["page"] == "today"] or articles   # 설정 없는 구독자용 기본 = 오늘의 화제 중
            try:
                pi = tasks.pick_notify([{"hookLine": a["hookLine"], "title": a["title"],
                                         "sourceCount": len(a["sources"])} for a in pool])
            except AiError as e:
                run.warn("NOTIFY_FALLBACK", str(e))
                pi = max(range(len(pool)), key=lambda i: len(pool[i]["sources"]))
            base = pool[pi]
            base["isNotify"] = True
            notify_id = base["articleId"]
            if not args.no_push and run.store is not None and push.has_keys():
                run.notify_picks = pick_personal(run, tasks, articles, notify_id)
            if is_short_line_run(run.started, run.slot):
                # 이틀에 한 번: 알림 한 줄을 아주 짧은 한 줄로 바꿈. 목록·기사 화면도 같은 한 줄 (사용자 결정 2026-11-19)
                picked_ids = {notify_id} | set(run.notify_picks.values())
                swapped = 0
                for a in articles:
                    short = a.get("shortLine") or ""
                    if a["articleId"] in picked_ids and short:
                        a["hookCandidates"] = [a["hookLine"]] + list(a["hookCandidates"])
                        a["hookLine"] = short
                        swapped += 1
                if swapped:
                    print("   (이번 회차는 아주 짧은 한 줄 차례)")
            print(f"   알림용(기본): {base['hookLine']}" + (f" / 사람별 조합 {len(run.notify_picks)}개" if run.notify_picks else ""))

    page_rank = {"today": 0, "interest": 1, "recommend": 2}
    articles.sort(key=lambda a: (page_rank[a["page"]], a["order"]))
    edition = None
    if articles:
        edition = {"editionId": run.run_id, "slot": run.slot, "createdAt": iso(datetime.now(KST)),
                   "notifyArticleId": notify_id, "articles": articles,
                   "otherLines": other_lines, "weather": weather,
                   "fields": {"interest": list(run.fields["interest"]) if use_naver else [],
                              "recommend": list(run.fields["recommend"]) if use_naver else []},
                   "schemaVersion": settings_store.SCHEMA_VERSION}
    failed_any = any(w["code"] in ("AI_GROUP_SKIPPED", "PAGE_SKIPPED") for w in run.warnings)
    status = "no_result" if not articles else ("partial" if failed_any else "success")
    j, m = save(run, status, edition, describe_candidates(all_groups, chosen), ai, notes, trends)
    print(f"\n완료 ({status}). AI 호출 {ai.calls}번, 전체 {run.total_sec()}초\n  {j}\n  {m}")
    push_step(run, edition, args.no_push)
    if run.store_failed:
        print("Firestore 저장에 실패했습니다(경고 FIRESTORE_SAVE_FAILED). 파일 결과는 남아 있으니 "
              "열쇠를 확인한 뒤 settings_store.py 로 다시 올릴 수 있습니다.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
