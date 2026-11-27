"""Firestore 저장 창구 (08 ADR-009 `settings_store.py`, A5) - Firestore 와 이야기하는 유일한 파일.

하는 일
- 실행 첫 단계에서 D1 사용자 설정 `settings` 컬렉션 **전체**(사용자마다 `settings/{uid}`)를 읽고 값을 검사한다
  (06 3-1·8-2 R9, 다중 사용자 2026-11-27). 쓰기는 앱만 한다. 옛 1인용 `settings/me` 는 읽지 않는다(fields.py).
- 알림 한 줄 조합(T5)을 셀 때 `pushSubs` 문서 번호(uid)만 읽는다(구독 내용은 push.py 가 읽음).
- D2 실행 기록 `runs/{runId}` 와 회차 결과 `editions/{editionId}` 를
  docs/design/06_데이터모델_ERD.md 3-2~3-7 모양 그대로 저장한다.
- 앱은 `editions` 를 `createdAt` 늦은 순으로 1개 읽어 최신 회차를 찾는다(06 5-1).
- 스크립트도 실행 중에 최근 `editions` 몇 개를 읽는다: 같은 한국 날짜 앞 회차 오늘의 화제에
  정치 기사(뱃지 politics)가 있었는지 보려고 (FR-01-4 정치 하루 1개, 2026-11-19).
  따로 "최신" 표시 문서(포인터)는 두지 않는다(06 2-3 ① 채택). 그래서 `createdAt` 은 꼭 타임스탬프로 저장한다.
- 원문 기사 본문은 저장하지 않는다(NFR-08). 06 에 정해진 칸만 골라 옮기므로(허용 목록 방식)
  모르는 칸(예: 원문 `text`)이 섞여 있어도 Firestore 에는 들어가지 않는다.

열쇠 (09 4-1·4-5)
- 환경변수 `FIREBASE_SERVICE_ACCOUNT_JSON` 하나만 읽는다. 값은 열쇠 JSON 글자 그대로(운영: GitHub Secrets)
  또는 내 컴퓨터에서 시험할 때 열쇠 JSON 파일 경로, 둘 다 된다.
- 열쇠 내용은 메모리에서 바로 firebase-admin 에 넘기고, 파일로 쓰거나 출력하지 않는다(L2·L3).
  오류 메시지도 오류 종류 이름만 남긴다(L5·L6).

이미 만든 시험 결과 JSON 올리기 (AI 를 다시 돌리지 않음):
    .\\.venv\\Scripts\\python.exe settings_store.py sample_output\\run_20261102-0622.json [다른 파일 ...]
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ENV_KEY = "FIREBASE_SERVICE_ACCOUNT_JSON"   # 09 4-1 Secrets 이름
APP_NAME = "news-bwa-script"
SCHEMA_VERSION = 2          # 2026-11-27 다중 사용자: editions 기사 category·deepCategory + fields, runs categoriesUsed 모양 (06)

RUNS = "runs"
EDITIONS = "editions"
SETTINGS = "settings"      # D1 사용자 설정 `settings/{uid}` (06 3-1) - 스크립트는 읽기만
PUSH_SUBS = "pushSubs"     # D8 웹 푸시 구독 `pushSubs/{uid}` (06 3-9) - 여기서는 문서 번호만 읽음

# ---- 06 문서에 정해진 칸 (이 목록에 없는 칸은 저장하지 않는다) ----
RUN_FIELDS = ("runId", "slot", "trigger", "startedAt", "finishedAt", "durationSec", "status",
              "editionId", "categoriesUsed", "pageResults", "otherLinesCount", "aiCalls",
              "googleDecode", "extract", "warnings", "errorMessage", "push", "schemaVersion")  # 06 3-2
PUSH_FIELDS = ("result", "articleId", "subscriptions", "sent", "duplicate", "expired", "failed",
               "waitedSec", "sentAt", "personalized")                                        # 06 3-2 push (2026-11-12, personalized 2026-11-27)
EDITION_FIELDS = ("editionId", "slot", "createdAt", "notifyArticleId", "articles", "otherLines",
                  "weather", "fields", "schemaVersion")                                      # 06 3-3 (weather 2026-11-19, fields 2026-11-27)
ARTICLE_FIELDS = ("articleId", "page", "category", "deepCategory", "order", "hookLine", "hookCandidates", "hookNote", "trendUsed",
                  "sensitive", "badges", "shortLine", "title", "body", "conclusion", "isNotify", "createdAt", "carriedFrom",
                  "words", "sources")                                    # 06 3-4 (badges 2026-11-19, category·deepCategory 2026-11-27)
WORD_FIELDS = ("word", "explanation")                                                        # 06 3-5
SOURCE_FIELDS = ("press", "title", "url", "linkType", "publishedAt", "extractResult")       # 06 3-6
OTHER_LINE_FIELDS = ("category", "hookLine", "sensitive", "badges", "trendUsed", "articleTitle", "url",
                     "linkType", "press", "publishedAt")                                     # 06 3-7 (badges 2026-11-19)
WEATHER_FIELDS = ("sky", "line", "title", "body", "sources")                                 # 06 3-10 (2026-11-19)
WEATHER_SOURCE_FIELDS = ("press", "title", "url")
PAGE_RANK = {"today": 0, "interest": 1, "recommend": 2}


class StoreError(Exception):
    """열쇠 형식·연결·저장 문제. 메시지에는 열쇠 내용을 절대 넣지 않는다."""


# ---------------- 열쇠·연결 ----------------
def has_key() -> bool:
    return bool(os.environ.get(ENV_KEY, "").strip())


def load_credentials_info() -> dict:
    """환경변수 -> 열쇠 dict. JSON 글자(`{`로 시작)면 그대로, 아니면 파일 경로로 본다."""
    raw = os.environ.get(ENV_KEY, "").strip()
    if not raw:
        raise StoreError(f"환경변수 {ENV_KEY} 가 비어 있음")
    if not raw.startswith("{"):
        p = Path(raw.strip('"'))
        if not p.is_file():
            raise StoreError(f"{ENV_KEY} 의 파일 경로에서 열쇠 파일을 찾지 못함")
        try:
            raw = p.read_text(encoding="utf-8-sig")
        except OSError as e:
            raise StoreError(f"열쇠 파일 읽기 오류 ({type(e).__name__})") from None
    try:
        info = json.loads(raw)
    except ValueError:
        raise StoreError("열쇠가 JSON 형식이 아님") from None
    if not isinstance(info, dict) or info.get("type") != "service_account":
        raise StoreError("서비스 계정 열쇠 JSON 이 아님 (type 칸 확인)")
    return info


def connect():
    """firebase-admin Firestore 클라이언트. 실패하면 StoreError (오류 종류 이름만)."""
    info = load_credentials_info()
    try:
        import firebase_admin
        from firebase_admin import credentials, firestore
        try:
            app = firebase_admin.get_app(APP_NAME)
        except ValueError:
            app = firebase_admin.initialize_app(credentials.Certificate(info), name=APP_NAME)
        return firestore.client(app)
    except ImportError:
        raise StoreError("firebase-admin 부품이 설치되지 않음 (requirements.txt 설치)") from None
    except Exception as e:
        raise StoreError(f"Firestore 연결 오류 ({type(e).__name__})") from None


# ---------------- 06 모양으로 바꾸기 ----------------
def to_ts(v: Any) -> datetime | None:
    """ISO 글자('2026-11-02T06:22:10+09:00') -> 시간대가 있는 datetime (Firestore 타임스탬프로 저장됨)."""
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v
    try:
        return datetime.fromisoformat(str(v))
    except ValueError:
        return None


def _pick(src: dict, fields: tuple[str, ...]) -> dict:
    return {f: src.get(f) for f in fields}


def run_doc(run: dict) -> dict:
    """시험 결과의 `run` -> 06 3-2 `runs/{runId}` 문서. 시험용 칸(stepTimingsSec 등)은 빠진다."""
    d = _pick(run, RUN_FIELDS)
    d["trigger"] = d.get("trigger") or "manual"
    d["startedAt"] = to_ts(d["startedAt"])
    d["finishedAt"] = to_ts(d["finishedAt"])
    d["warnings"] = [{"code": str(w.get("code", "")), "detail": str(w.get("detail", ""))}
                     for w in (run.get("warnings") or [])]
    d["otherLinesCount"] = d.get("otherLinesCount") or 0
    d["aiCalls"] = d.get("aiCalls") or 0
    d["push"] = push_doc(d["push"]) if d.get("push") else None   # 웹 푸시 단계 전에는 null
    d["schemaVersion"] = SCHEMA_VERSION
    return d


def push_doc(push: dict) -> dict:
    """push.py 결과 -> 06 3-2 `runs.push` 칸 (정해진 칸만, sentAt 은 타임스탬프)."""
    d = _pick(push, PUSH_FIELDS)
    d["sentAt"] = to_ts(d["sentAt"])
    d["personalized"] = int(d.get("personalized") or 0)   # 자기 분야 기사로 보낸 구독 수 (2026-11-27)
    return d


def _article(a: dict) -> dict:
    d = _pick(a, ARTICLE_FIELDS)
    d["hookCandidates"] = list(a.get("hookCandidates") or [])
    d["hookNote"] = a.get("hookNote") or ""
    d["trendUsed"] = a.get("trendUsed") or ""
    d["sensitive"] = bool(a.get("sensitive"))
    d["badges"] = [str(b) for b in (a.get("badges") or [])]   # 값 검사는 ai_tasks.clean_badges (옛 결과 파일은 [])
    d["shortLine"] = a.get("shortLine") or ""   # 아주 짧은 한 줄 (2026-11-19, 옛 결과 파일은 "")
    d["category"] = str(a.get("category") or "")       # 큰 분야 코드 (오늘의 화제는 "", 옛 결과 파일도 "")
    d["deepCategory"] = str(a.get("deepCategory") or "")  # 깊은 분야 코드 (interest 만)
    d["isNotify"] = bool(a.get("isNotify"))
    d["createdAt"] = to_ts(a.get("createdAt"))
    d["words"] = [_pick(w, WORD_FIELDS) for w in (a.get("words") or [])]
    d["sources"] = [dict(_pick(s, SOURCE_FIELDS), press=s.get("press") or "",
                         publishedAt=to_ts(s.get("publishedAt"))) for s in (a.get("sources") or [])]
    return d


def weather_doc(w: Any) -> dict | None:
    """회차 날씨 -> 06 3-10 `weather` 칸 (정해진 칸만). 없거나 모양이 틀리면 None (앱은 날씨 띠를 숨김)."""
    if not isinstance(w, dict) or not w.get("line") or not w.get("sources"):
        return None
    d = _pick(w, WEATHER_FIELDS)
    d["sources"] = [_pick(s, WEATHER_SOURCE_FIELDS) for s in w["sources"] if isinstance(s, dict)]
    return d


def fields_doc(f: Any) -> dict:
    """회차 `fields` (06 3-3, 2026-11-27): 이번 회차에 만든 깊은 분야·큰 분야 코드 목록. 정해진 코드만 남긴다.
    옛 결과 파일(칸 없음)은 빈 목록 - 앱은 '아직 안 만든 분야'로 본다."""
    import config
    f = f if isinstance(f, dict) else {}
    deeps = {d for c in config.CATEGORIES.values() for d in c["deep"]}
    return {"interest": [str(x) for x in (f.get("interest") or []) if x in deeps],
            "recommend": [str(x) for x in (f.get("recommend") or []) if x in config.CATEGORIES]}


def edition_doc(edition: dict) -> tuple[dict, list[str]]:
    """시험 결과의 `edition` -> 06 3-3 `editions/{editionId}` 문서 + 고친 내용 메모.

    저장 직전 검사 (06 8-2): R4 출처 0개 기사는 뺀다, 기사 순서 정렬(3-3),
    R2 알림 기사 표시(`notifyArticleId` 와 `isNotify` 일치, 복사해 온 기사는 알림 후보 아님).
    """
    notes: list[str] = []
    arts = []
    for a in edition.get("articles") or []:
        art = _article(a)
        if not art["sources"]:
            notes.append(f"R4 출처 0개라 뺌: {art['articleId']}")
            continue
        arts.append(art)
    arts.sort(key=lambda a: (PAGE_RANK.get(a["page"], 9), a["order"] or 0))
    notify = edition.get("notifyArticleId")
    ok_ids = {a["articleId"] for a in arts if not a["carriedFrom"]}
    if notify is not None and notify not in ok_ids:
        notes.append(f"R2 알림 기사 번호가 기사 목록에 없어 비움: {notify}")
        notify = None
    for a in arts:
        a["isNotify"] = a["articleId"] == notify
    d = _pick(edition, EDITION_FIELDS)
    d.update(articles=arts, notifyArticleId=notify, createdAt=to_ts(edition.get("createdAt")),
             otherLines=[dict(_pick(o, OTHER_LINE_FIELDS), sensitive=bool(o.get("sensitive")),
                              badges=[str(b) for b in (o.get("badges") or [])],
                              trendUsed=o.get("trendUsed") or "", publishedAt=to_ts(o.get("publishedAt")))
                         for o in (edition.get("otherLines") or [])],
             weather=weather_doc(edition.get("weather")),
             fields=fields_doc(edition.get("fields")),
             schemaVersion=SCHEMA_VERSION)
    if not d.get("editionId"):
        raise StoreError("editionId 가 비어 있음")
    if d["createdAt"] is None:
        raise StoreError("createdAt 이 없어 앱이 최신 회차를 찾을 수 없음")
    return d, notes


# ---------------- D1 사용자 설정 검사 (06 3-1, 8-2 R9) ----------------
def check_settings(data: Any, categories: dict | None = None) -> tuple[dict | None, str]:
    """`settings/{uid}` 문서 1개 내용 -> (이번 실행에 쓸 분야 `{first, deep, second}`, "") 또는 (None, 어긋난 이유).

    규칙(06 3-1 값 검사·R9): 큰 분야·깊은 분야는 정해진 코드(06 4-8 = config.CATEGORIES)여야 하고,
    `deepCategory` 는 `firstCategory` 소속, `secondCategory` 는 `firstCategory` 와 달라야 한다.
    이유 글자에는 값 자체를 넣지 않는다(앱이 쓴 값을 그대로 기록에 옮기지 않음).
    """
    if categories is None:
        import config
        categories = config.CATEGORIES
    if not isinstance(data, dict):
        return None, "문서 모양이 맞지 않음"
    first, deep, second = data.get("firstCategory"), data.get("deepCategory"), data.get("secondCategory")
    if not isinstance(first, str) or first not in categories:
        return None, "firstCategory 없는 코드"
    if not isinstance(second, str) or second not in categories:
        return None, "secondCategory 없는 코드"
    if not isinstance(deep, str) or deep not in categories[first]["deep"]:
        return None, "deepCategory 불일치"
    if first == second:
        return None, "secondCategory 가 firstCategory 와 같음"
    return {"first": first, "deep": deep, "second": second}, ""


# ---------------- 저장 ----------------
class FirestoreStore:
    """client 는 firebase-admin Firestore 클라이언트(시험에서는 가짜)."""

    def __init__(self, client) -> None:
        self.client = client

    def read_all_settings(self) -> list[tuple[str, Any]]:
        """D1 `settings` 컬렉션 전체 읽기 (실행 첫 단계, 06 3-1, 다중 사용자 2026-11-27) -> [(uid, 내용)].
        문서가 없으면 빈 목록(= 아무도 분야를 고르지 않음). 서비스 계정이라 보안 규칙을 거치지 않는다.

        읽기 자체가 실패하면(인터넷·권한 등) StoreError (오류 종류 이름만). 값 검사는 check_settings(fields.py).
        """
        try:
            return [(d.id, d.to_dict() or {}) for d in self.client.collection(SETTINGS).stream()]
        except Exception as e:
            raise StoreError(f"Firestore 읽기 오류 ({type(e).__name__})") from None

    def read_push_uids(self) -> set[str]:
        """`pushSubs` 문서 번호(= 알림 받는 사람 uid)만. 실패는 StoreError. 알림 한 줄 조합(T5)을 셀 때 씀."""
        try:
            return {d.id for d in self.client.collection(PUSH_SUBS).stream()}
        except Exception as e:
            raise StoreError(f"Firestore 읽기 오류 ({type(e).__name__})") from None

    def read_recent_editions(self, limit: int = 10) -> list[dict]:
        """최근 회차 `editions` 를 createdAt 늦은 순으로 limit 개 읽는다 (앱과 같은 한 칸 정렬이라 색인 추가 불필요).
        읽기 실패는 StoreError (오류 종류 이름만). 정치 하루 1개 확인용 (FR-01-4)."""
        try:
            docs = (self.client.collection(EDITIONS).order_by("createdAt", direction="DESCENDING")
                    .limit(limit).stream())
            return [d.to_dict() or {} for d in docs]
        except Exception as e:
            raise StoreError(f"Firestore 읽기 오류 ({type(e).__name__})") from None

    def save_run_started(self, run: dict) -> None:
        """06 3-2 쓰는 시점 ①: 시작할 때 status "running" 으로 1번."""
        d = run_doc(run)
        self.client.collection(RUNS).document(d["runId"]).set(d)

    def save_result(self, run: dict, edition: dict | None) -> list[str]:
        """06 3-2 쓰는 시점 ② + 3-3: 끝날 때 회차 결과와 실행 기록을 한 번에(묶음 쓰기) 저장.

        새 기사가 1개 이상인 회차만 `editions` 에 저장한다(FR-02-6 예외). 0개면 실행 기록만.
        """
        r = run_doc(run)
        notes: list[str] = []
        batch = self.client.batch()
        if edition and edition.get("articles"):
            e, notes = edition_doc(edition)
            if e["articles"]:
                if e["editionId"] != r["runId"]:          # R1: 같은 ID
                    raise StoreError("editionId 와 runId 가 다름 (06 8-2 R1)")
                r["editionId"] = e["editionId"]
                batch.set(self.client.collection(EDITIONS).document(e["editionId"]), e)
            else:
                r["editionId"] = None
        else:
            r["editionId"] = None
        batch.set(self.client.collection(RUNS).document(r["runId"]), r)
        try:
            batch.commit()
        except Exception as e:
            raise StoreError(f"Firestore 저장 오류 ({type(e).__name__})") from None
        return notes

    def save_push_result(self, run_id: str, push: dict, warnings: list[dict]) -> None:
        """웹 푸시 단계가 끝난 뒤 `runs/{runId}` 의 push·warnings 두 칸만 고쳐 쓴다 (06 3-2 쓰는 시점 ③)."""
        try:
            self.client.collection(RUNS).document(run_id).update({
                "push": push_doc(push),
                "warnings": [{"code": str(w.get("code", "")), "detail": str(w.get("detail", ""))} for w in warnings],
            })
        except Exception as e:
            raise StoreError(f"Firestore 저장 오류 ({type(e).__name__})") from None


def upload_file(path: str | Path, client=None) -> tuple[str, str | None, list[str]]:
    """시험 실행 결과 JSON(`sample_output/run_*.json`) 1개를 Firestore 에 올린다."""
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(doc, dict) or "run" not in doc:
        raise StoreError("시험 실행 결과 JSON 모양이 아님 (run 칸 없음)")
    store = FirestoreStore(client if client is not None else connect())
    notes = store.save_result(doc["run"], doc.get("edition"))
    edition = doc.get("edition") or {}
    eid = edition.get("editionId") if edition.get("articles") else None
    return doc["run"]["runId"], eid, notes


def main(argv: list[str] | None = None, client=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    files = sys.argv[1:] if argv is None else argv
    if not files:
        print("사용법: python settings_store.py sample_output\\run_YYYYMMDD-HHmm.json [...]")
        return 1
    if client is None and not has_key():
        print(f"열쇠가 없습니다: 환경변수 {ENV_KEY} 에 서비스 계정 열쇠 JSON(또는 그 파일 경로)을 넣어 주세요.")
        return 1
    try:
        client = client if client is not None else connect()
    except StoreError as e:
        print(f"Firestore 연결 실패: {e}")
        return 1
    code = 0
    for f in files:
        try:
            rid, eid, notes = upload_file(f, client)
            print(f"올림: runs/{rid}" + (f" + editions/{eid}" if eid else " (새 기사 없음 -> editions 저장 안 함)"))
            for n in notes:
                print(f"   고침: {n}")
        except (OSError, ValueError, KeyError, StoreError) as e:
            msg = str(e) if isinstance(e, StoreError) else type(e).__name__
            print(f"실패: {Path(f).name} - {msg}")
            code = 1
    return code


if __name__ == "__main__":
    sys.exit(main())
