"""웹 푸시 보내기 (08 ADR-013, 07 2-7 A8, 06 3-9 D8 `pushSubs`·5-2) - FR-04-1·2.

하는 일
- 방금 Firestore 에 저장한 회차에서 구독자마다 알림 기사 1개를 골라 `pushSubs` 의 모든 구독에 웹 푸시로 보낸다.
- 회차 기본 알림 기사 (06 5-2 ②): `notifyArticleId` -> 없으면 오늘의 화제 order 1 -> 없으면 맨 앞 기사.
- 사람별 알림 기사 (다중 사용자 2026-11-27, FR-01-11): 구독 문서 번호 = uid 이므로 `settings/{uid}` 분야가 있으면
  그 사람에게 보이는 기사(관심 분야 -> 추천 뉴스 -> 오늘의 화제) 중에서 고른다. main 이 AI(T5)로 미리 고른
  조합(picks)이 있으면 그것, 없으면 규칙(fields.rule_pick). 분야 설정이 없는 구독자는 기본 알림 기사.
- 구독마다 자기 `lastSentArticleId` 가 보낼 기사와 같으면 보내지 않는다(중복 방지). 보내면 `lastSentArticleId`·`lastSentAt` 기록.
- 응답 404·410 = 구독이 끊김 -> 그 구독 문서를 지움(경고 PUSH_EXPIRED). 그 밖의 실패는 경고(PUSH_FAILED)만.
- 보내는 시각 (08 ADR-013 3번, 2026-11-12 구현 결정):
  예약 실행(RUN_TRIGGER=schedule)이고 처리가 그 회차 정각(아침 7시, 점심 12시, 저녁 19시 KST) **전에** 끝났으면
  정각까지 기다렸다 보낸다(최대 45분). 이미 지났으면 바로 보낸다. 수동 실행(manual)은 기다리지 않는다.
  단, 예약 실행이 늦어져 보낼 시각이 밤·새벽(22시~7시 전)이면 보내지 않는다(result "quiet_hours", 2026-11-18).

열쇠 (09 4-1·4-5)
- `VAPID_PRIVATE_KEY`: 비공개 열쇠. base64url 한 줄(32바이트 원시값) 또는 PEM 글자, 또는 그 내용이 든 파일 경로.
- `VAPID_SUBJECT`: 보내는 쪽 연락처 (`mailto:` 주소).
- 둘 중 하나라도 없으면 "알림 건너뜀" 안내만 한다(실패 아님). 열쇠 내용·구독 열쇠는 출력하지 않고,
  구독 주소(endpoint)는 앞부분만 보여 준다.

시험 명령 (script 폴더에서, 열쇠 환경변수 3개 필요 - FIREBASE_SERVICE_ACCOUNT_JSON + VAPID 2개):
    .\\.venv\\Scripts\\python.exe push.py --test            # 최신 회차의 알림용 기사를 지금 바로 보냄 (중복이면 건너뜀)
    .\\.venv\\Scripts\\python.exe push.py --test --force    # 이미 보낸 기사여도 다시 보냄
    .\\.venv\\Scripts\\python.exe push.py --test --dry-run  # 보내지 않고 무엇을 누구에게 보낼지만 보여 줌 (VAPID 열쇠 불필요)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

KST = timezone(timedelta(hours=9))

ENV_PRIVATE_KEY = "VAPID_PRIVATE_KEY"     # 09 4-1 Secrets 이름
ENV_SUBJECT = "VAPID_SUBJECT"             # 09 4-1 Secrets 이름
PUSH_SUBS = "pushSubs"                    # 06 3-9 D8
EDITIONS = "editions"

TITLE = "새 뉴스"                          # 한 줄이 비었을 때만 쓰는 제목
# 알림 모양 (2026-11-16 사용자 결정): 제목 = 한 줄 기사(굵게), 내용 = 비움 → "한 줄 / from 뉴스 봐" 두 줄.
# 아이폰 웹앱 알림은 "제목 / from 뉴스 봐 / 내용" 3줄이 고정이라, 제목에 "뉴스 봐"를 넣으면 같은 말이 반복된다.
ICON = "/icons/icon-192.png"
TTL_SEC = 3600                            # 07 2-7 보관 시간 1시간
TIMEOUT_SEC = 15                          # 보내기 1번의 응답 기다림 한도
SLOT_HOUR = {"morning": 7, "noon": 12, "evening": 19}   # 06 4-2 회차 -> 알림 정각 (KST)
MAX_WAIT_SEC = 45 * 60                    # 정각까지 기다리는 최대 시간
QUIET_START, QUIET_END = 22, 7            # 예약 실행은 이 사이(22시~7시 전 KST)에 알림을 보내지 않음
ARTICLE_ID_RE = re.compile(r"^\d{8}-\d{4}_(today|interest|recommend)_\d+$")   # 06 기사 번호 형식 (09 WS3)
PAGE_RANK = {"today": 0, "interest": 1, "recommend": 2}


class PushError(Exception):
    """열쇠 형식 등 설정 문제. 메시지에는 열쇠 내용을 넣지 않는다."""


# ---------------- 열쇠 ----------------
def has_keys() -> bool:
    return bool(os.environ.get(ENV_PRIVATE_KEY, "").strip()) and bool(os.environ.get(ENV_SUBJECT, "").strip())


def _read_key_text(raw: str) -> str:
    """환경변수 값 -> 열쇠 글자. 파일 경로면 파일 내용을 읽는다 (내용은 출력하지 않음)."""
    raw = raw.strip()
    if "-----BEGIN" in raw:
        return raw
    cand = raw.strip('"')
    try:
        p = Path(cand)
        is_file = len(cand) < 400 and p.is_file()
    except (OSError, ValueError):
        is_file = False
    if is_file:
        try:
            return p.read_text(encoding="utf-8-sig").strip()
        except OSError as e:
            raise PushError(f"{ENV_PRIVATE_KEY} 파일 읽기 오류 ({type(e).__name__})") from None
    return raw


def load_vapid():
    """(Vapid02 열쇠 - RFC 8292 "vapid t=,k=" 머리글, subject). 열쇠가 없으면 None. 형식이 틀리면 PushError (열쇠 내용 없이)."""
    if not has_keys():
        return None
    text = _read_key_text(os.environ[ENV_PRIVATE_KEY])
    subject = os.environ[ENV_SUBJECT].strip()
    if not (subject.startswith("mailto:") or subject.startswith("https://")):
        raise PushError(f"{ENV_SUBJECT} 는 mailto: 또는 https:// 로 시작해야 함")
    try:
        from py_vapid import Vapid02   # Vapid01 은 옛 초안(WebPush) 머리글이라 쓰지 않음
    except ImportError:
        raise PushError("pywebpush 부품이 설치되지 않음 (requirements.txt 설치)") from None
    try:
        if "-----BEGIN" in text:
            key = Vapid02.from_pem(text.encode("utf-8"))
        else:
            key = Vapid02.from_string(private_key="".join(text.split()))
    except Exception as e:
        raise PushError(f"{ENV_PRIVATE_KEY} 형식 오류 ({type(e).__name__})") from None
    return key, subject


# ---------------- 고르기·내용 ----------------
def pick_article(edition: dict | None) -> dict | None:
    """06 5-2 ②: notifyArticleId -> 오늘의 화제 order 1 -> 맨 앞 기사. 복사해 온 기사는 알림 후보 아님(06 8-2 R2)."""
    arts = [a for a in (edition or {}).get("articles") or [] if not a.get("carriedFrom")]
    if not arts:
        return None
    nid = (edition or {}).get("notifyArticleId")
    for a in arts:
        if nid and a.get("articleId") == nid:
            return a
    today = sorted((a for a in arts if a.get("page") == "today"), key=lambda a: a.get("order") or 0)
    if today:
        return today[0]
    return sorted(arts, key=lambda a: (PAGE_RANK.get(a.get("page"), 9), a.get("order") or 0))[0]


def build_payload(article: dict) -> dict:
    """웹 푸시 내용 (07 2-7). 서비스 워커는 articleId 로 주소를 다시 조립해 확인하는 것을 권장(09 WS3)."""
    aid = str(article["articleId"])
    if not ARTICLE_ID_RE.match(aid):
        raise PushError("기사 번호 형식이 06 규칙과 다름")
    hook = str(article.get("hookLine") or "").strip()
    return {"title": hook or TITLE, "body": "", "articleId": aid,
            "url": f"/#/article/{aid}", "icon": ICON}


def mask_endpoint(endpoint: str) -> str:
    """구독 주소는 앞부분만 (09 4-5): 'https://web.push.apple.com/QK3s…'."""
    try:
        u = urlparse(str(endpoint))
        return f"{u.scheme}://{u.netloc}{u.path[:5]}…"
    except ValueError:
        return "(주소 모양 이상)"


def mask_id(doc_id: str) -> str:
    return f"{str(doc_id)[:4]}…"


# ---------------- 보내는 시각 ----------------
def wait_seconds(slot: str, started: datetime, now: datetime, trigger: str) -> float:
    """정각 전이면 정각까지 남은 초(최대 45분), 지났거나 수동 실행이면 0."""
    if trigger != "schedule":
        return 0.0
    hour = SLOT_HOUR.get(slot)
    if hour is None:
        return 0.0
    target = started.astimezone(KST).replace(hour=hour, minute=0, second=0, microsecond=0)
    remaining = (target - now.astimezone(KST)).total_seconds()
    if remaining <= 0:
        return 0.0
    return float(min(remaining, MAX_WAIT_SEC))


def in_quiet_hours(when: datetime, trigger: str) -> bool:
    """예약 실행이 보낼 시각이 밤·새벽(22시~7시 전, KST)이면 True. 수동 실행은 늘 False.
    GitHub 예약 실행이 몇 시간씩 늦게 돌아 새벽 3~4시에 알림이 간 일이 있어 넣음 (2026-11-18 사용자 의견)."""
    if trigger != "schedule":
        return False
    h = when.astimezone(KST).hour
    return h >= QUIET_START or h < QUIET_END


# ---------------- 보내기 ----------------
def _status_of(exc: Exception) -> int | None:
    resp = getattr(exc, "response", None)
    code = getattr(resp, "status_code", None)
    return code if isinstance(code, int) else None


def send_one(sub: dict, data: str, vapid_key, subject: str, webpush_fn: Callable) -> tuple[str, str]:
    """구독 1개에 보내기 -> ("sent"|"expired"|"failed", 짧은 사유). 오류 글은 응답 코드·오류 종류 이름만."""
    info = {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"], "auth": sub["keys"]["auth"]}}
    try:
        resp = webpush_fn(subscription_info=info, data=data, vapid_private_key=vapid_key,
                          vapid_claims={"sub": subject},   # 구독마다 새 dict (pywebpush 가 aud 를 채워 넣음)
                          ttl=TTL_SEC, timeout=TIMEOUT_SEC)
        return "sent", str(getattr(resp, "status_code", 201))
    except Exception as e:   # WebPushException(응답 있음) 또는 연결·시간 초과 오류
        code = _status_of(e)
        if code in (404, 410):
            return "expired", str(code)
        return "failed", str(code) if code else type(e).__name__


def _valid_sub(d: dict) -> bool:
    keys = d.get("keys")
    return (isinstance(d.get("endpoint"), str) and d["endpoint"].startswith("https://")
            and isinstance(keys, dict) and isinstance(keys.get("p256dh"), str) and isinstance(keys.get("auth"), str)
            and bool(keys["p256dh"]) and bool(keys["auth"]))


def new_result(article_id: str | None = None) -> dict:
    """runs/{runId}.push 칸 모양 (06 3-2, 2026-11-12 추가). personalized = 자기 분야 기사로 보낸 구독 수 (2026-11-27)."""
    return {"result": "skipped", "articleId": article_id, "subscriptions": 0, "sent": 0, "duplicate": 0,
            "expired": 0, "failed": 0, "waitedSec": 0, "sentAt": None, "personalized": 0}


def article_for(edition: dict, base: dict, uid: str, users: dict | None, picks: dict | None) -> dict:
    """구독자(uid) 1명에게 보낼 기사. 분야 설정이 없거나 고른 번호가 회차에 없으면 기본 알림 기사."""
    u = (users or {}).get(uid)
    if not u:
        return base
    import fields
    arts = [a for a in edition.get("articles") or [] if not a.get("carriedFrom")]
    aid = (picks or {}).get((u["deep"], u["second"])) or fields.rule_pick(arts, u["deep"], u["second"], base["articleId"])
    for a in arts:
        if a.get("articleId") == aid:
            return a
    return base


def send_edition(client, edition: dict | None, *, slot: str, started: datetime, trigger: str,
                 force: bool = False, dry_run: bool = False,
                 users: dict | None = None, picks: dict | None = None,
                 webpush_fn: Callable | None = None,
                 now_fn: Callable[[], datetime] = lambda: datetime.now(KST),
                 sleep_fn: Callable[[float], None] = time.sleep,
                 log: Callable[[str], None] | None = None) -> tuple[dict, list[dict]]:
    """06 5-2 순서대로 웹 푸시 단계를 한다 -> (runs.push 결과, 경고 목록). 예외를 밖으로 던지지 않는다.
    users = {uid: {deep, second, ...}} (분야를 고른 사용자), picks = {(깊은 분야, 2순위): 기사 번호} (main 의 AI 고르기)."""
    log = log or (lambda m: print(m))   # 부를 때의 print (시험에서 바꿔 끼울 수 있게)
    warnings: list[dict] = []

    def warn(code: str, detail: str = "") -> None:
        warnings.append({"code": code, "detail": detail})

    res = new_result()
    # ① 열쇠
    vapid = None
    if not dry_run:
        try:
            vapid = load_vapid()
        except PushError as e:
            warn("PUSH_FAILED", str(e))
            res["result"] = "failed"
            return res, warnings
        if vapid is None:
            log(f"알림 건너뜀 (열쇠 환경변수 {ENV_PRIVATE_KEY}·{ENV_SUBJECT} 없음). 실패가 아닙니다.")
            return res, warnings
    # ② 회차 기본 알림 기사
    art = pick_article(edition)
    if art is None:
        log("알림 건너뜀: 알림으로 보낼 기사가 없음")
        res["result"] = "no_article"
        return res, warnings
    payloads: dict[str, str] = {}   # 기사 번호 -> 보낼 내용(JSON 글자)

    def payload_of(a: dict) -> str:
        p = build_payload(a)
        if p["articleId"] not in payloads:
            payloads[p["articleId"]] = json.dumps(p, ensure_ascii=False)
        return p["articleId"]
    try:
        aid = payload_of(art)
    except PushError as e:
        warn("PUSH_FAILED", str(e))
        res["result"] = "failed"
        return res, warnings
    res["articleId"] = aid
    log(f"알림 기사(기본): {aid} / {json.loads(payloads[aid])['title']}")
    # ③ 구독 읽기
    try:
        subs = [(d.id, d.to_dict() or {}) for d in client.collection(PUSH_SUBS).stream()]
    except Exception as e:
        warn("PUSH_FAILED", f"구독 읽기 오류 ({type(e).__name__})")
        res["result"] = "failed"
        return res, warnings
    res["subscriptions"] = len(subs)
    if not subs:
        warn("PUSH_NO_SUBSCRIPTION")
        res["result"] = "no_subscription"
        return res, warnings
    # ④ 사람별 기사 고르기 + 중복 빼기 (lastSentArticleId 는 사람마다)
    targets = []   # (구독 번호, 구독 내용, 보낼 기사 번호)
    for sid, d in subs:
        if not _valid_sub(d):
            res["failed"] += 1
            warn("PUSH_FAILED", f"구독 {mask_id(sid)} 정보 모양 이상")
            continue
        try:
            my = payload_of(article_for(edition, art, sid, users, picks))
        except PushError:
            my = aid   # 사람별 기사 번호가 형식에 어긋나면 기본 알림 기사로
        if not force and d.get("lastSentArticleId") == my:
            res["duplicate"] += 1
            log(f"  구독 {mask_id(sid)} ({mask_endpoint(d['endpoint'])}): 이미 보낸 기사라 건너뜀")
            continue
        targets.append((sid, d, my))
    if not targets:
        res["result"] = "duplicate" if res["duplicate"] and not res["failed"] else "failed"
        return res, warnings
    if dry_run:
        for sid, d, my in targets:
            log(f"  [시험 보기] 보낼 구독 {mask_id(sid)} ({mask_endpoint(d['endpoint'])}): {payloads[my]}")
        res["result"] = "dry_run"
        return res, warnings
    # ⑤ 정각까지 기다리기 (보낼 시각이 밤·새벽이면 기다리지 않고 건너뜀)
    now = now_fn()
    wait = wait_seconds(slot, started, now, trigger)
    if in_quiet_hours(now + timedelta(seconds=wait), trigger):
        log(f"알림 건너뜀: 예약 실행이 늦어져 밤·새벽({QUIET_START}시~{QUIET_END}시)에 끝남 (회차 {slot})")
        res["result"] = "quiet_hours"
        return res, warnings
    if wait > 0:
        log(f"알림 정각까지 {round(wait / 60, 1)}분 기다립니다 (회차 {slot})")
        sleep_fn(wait)
        res["waitedSec"] = round(wait)
    if webpush_fn is None:
        try:
            from pywebpush import webpush as webpush_fn
        except ImportError:
            warn("PUSH_FAILED", "pywebpush 부품이 설치되지 않음")
            res["result"] = "failed"
            return res, warnings
    key, subject = vapid
    # ⑥ 보내기 + 기록
    for sid, d, my in targets:
        ref = client.collection(PUSH_SUBS).document(sid)
        status, why = send_one(d, payloads[my], key, subject, webpush_fn)
        log(f"  구독 {mask_id(sid)} ({mask_endpoint(d['endpoint'])}): {status} {why}")
        if status == "sent":
            res["sent"] += 1
            res["personalized"] += my != aid
            sent_at = now_fn()
            res["sentAt"] = sent_at
            try:
                ref.update({"lastSentArticleId": my, "lastSentAt": sent_at})
            except Exception as e:
                warn("PUSH_FAILED", f"보낸 기록 저장 오류 ({type(e).__name__})")
        elif status == "expired":
            res["expired"] += 1
            warn("PUSH_EXPIRED", why)
            try:
                ref.delete()
            except Exception as e:
                warn("PUSH_FAILED", f"끊긴 구독 지우기 오류 ({type(e).__name__})")
        else:
            res["failed"] += 1
            warn("PUSH_FAILED", why)
    res["result"] = ("sent" if res["sent"] == len(targets) and not res["failed"]
                     else ("partial" if res["sent"] else "failed"))
    return res, warnings


# ---------------- 시험 명령 ----------------
def latest_edition(client) -> dict | None:
    """06 5-1: editions 를 createdAt 늦은 순으로 1개."""
    docs = list(client.collection(EDITIONS).order_by("createdAt", direction="DESCENDING").limit(1).stream())
    return docs[0].to_dict() if docs else None


def main(argv: list[str] | None = None, client=None, webpush_fn: Callable | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="뉴스 봐 웹 푸시 시험 보내기")
    ap.add_argument("--test", action="store_true", help="Firestore 최신 회차의 알림용 기사를 지금 바로 모든 구독에 보냄")
    ap.add_argument("--force", action="store_true", help="이미 보낸 기사여도 다시 보냄 (중복 방지 무시)")
    ap.add_argument("--dry-run", action="store_true", help="보내지 않고 무엇을 누구에게 보낼지만 보여 줌")
    args = ap.parse_args(argv)
    if not args.test:
        print(ap.format_help())
        return 1
    import settings_store
    if client is None:
        if not settings_store.has_key():
            print(f"Firestore 열쇠가 없습니다: 환경변수 {settings_store.ENV_KEY} 를 넣어 주세요.")
            return 1
        try:
            client = settings_store.connect()
        except settings_store.StoreError as e:
            print(f"Firestore 연결 실패: {e}")
            return 1
    if not args.dry_run and not has_keys():
        print(f"VAPID 열쇠가 없습니다: 환경변수 {ENV_PRIVATE_KEY}·{ENV_SUBJECT} 를 넣어 주세요 (--dry-run 은 없어도 됨).")
        return 1
    try:
        edition = latest_edition(client)
    except Exception as e:
        print(f"최신 회차 읽기 실패 ({type(e).__name__})")
        return 1
    if not edition:
        print("저장된 회차가 없습니다.")
        return 1
    print(f"최신 회차: {edition.get('editionId')}")
    users = None   # 사람별 기사는 규칙으로 고른다 (AI 를 부르지 않음). 설정을 못 읽으면 모두 기본 알림 기사
    try:
        import fields
        users, _invalid, _why = fields.collect_users(settings_store.FirestoreStore(client).read_all_settings())
    except Exception as e:
        print(f"  [경고] 분야 설정을 읽지 못해 모두 기본 알림 기사로 보냄 ({type(e).__name__})")
    res, warns = send_edition(client, edition, slot=str(edition.get("slot") or ""), started=datetime.now(KST),
                              trigger="manual", force=args.force, dry_run=args.dry_run, webpush_fn=webpush_fn,
                              users=users)
    for w in warns:
        print(f"  [경고] {w['code']} {w['detail']}".rstrip())
    shown = dict(res, sentAt=res["sentAt"].isoformat(timespec="seconds") if res["sentAt"] else None)
    print("결과: " + json.dumps(shown, ensure_ascii=False))
    return 0 if res["result"] in ("sent", "duplicate", "dry_run") else 1


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())
