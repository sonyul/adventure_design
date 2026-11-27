"""다중 사용자 분야 고르기 (2026-11-27, 03 FR-01-11, 08 ADR-014) - 이번 회차에 어떤 분야를 만들지 정한다.

하는 일
- `settings` 컬렉션의 모든 문서(사용자마다 `settings/{uid}`)를 검사해(settings_store.check_settings)
  깊은 분야(나의 관심 분야)·2순위 큰 분야(추천 뉴스)를 **고른 사람 수**로 센다.
- 상한(config.MAX_INTEREST_FIELDS·MAX_RECOMMEND_FIELDS) 안에서 고른다.
  · 고른 분야가 상한 이하면 모두 만든다.
  · 상한을 넘으면 **바로 앞 회차 `fields` 에 없던 분야 먼저**(순서 돌리기 - 지난번에 못 만든 분야가 이번에 먼저),
    그다음 고른 사람이 많은 분야, 같으면 최근에 설정을 바꾼(updatedAt 늦은) 분야, 그래도 같으면 코드 글자 순.
- 알림 한 줄 고르기(T5)를 할 (깊은 분야, 2순위) 조합도 사람 수 순으로 센다.

모든 함수는 Firestore·AI 없이 동작하는 순수 계산이라 시험하기 쉽다.
사용자 번호(uid)는 출력·경고에 그대로 쓰지 않는다(09 4-5) - 숫자(사람 수)만 남긴다.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

import config
import settings_store


def _ts(v: Any) -> float:
    """updatedAt -> 비교용 숫자. 없거나 모양이 틀리면 0 (가장 오래된 것으로 봄)."""
    if isinstance(v, datetime):
        try:
            return v.timestamp()
        except (OverflowError, OSError, ValueError):
            return 0.0
    t = settings_store.to_ts(v) if isinstance(v, str) else None
    return t.timestamp() if t and t.tzinfo else 0.0


def collect_users(docs: Iterable[tuple[str, Any]],
                  categories: dict | None = None) -> tuple[dict[str, dict], int, list[str]]:
    """settings 문서들 [(uid, 내용)] -> ({uid: {first, deep, second, updatedAt}}, 어긋난 문서 수, 어긋난 이유들).

    옛 1인용 문서 `settings/me` 는 건너뛴다(config.LEGACY_SETTINGS_DOC). 이유 글자에는 값·uid 를 넣지 않는다.
    """
    users: dict[str, dict] = {}
    invalid, reasons = 0, []
    for uid, data in docs:
        if uid == config.LEGACY_SETTINGS_DOC:
            continue
        cats, why = settings_store.check_settings(data, categories)
        if cats is None:
            invalid += 1
            reasons.append(why)
            continue
        users[uid] = dict(cats, updatedAt=_ts((data or {}).get("updatedAt")))
    return users, invalid, reasons


def rank_fields(users: dict[str, dict], key: str, cap: int,
                last_fields: Iterable[str] | None = None) -> tuple[list[str], list[str]]:
    """사용자들이 고른 분야(key = "deep" 또는 "second") -> (이번 회차에 만들 분야, 상한 때문에 미룬 분야).

    돌려주는 '만들 분야' 순서는 사람 수 많은 순(같으면 최근 설정 순) - 처리 순서일 뿐 화면과는 상관없다.
    """
    count: dict[str, int] = {}
    latest: dict[str, float] = {}
    for u in users.values():
        code = u[key]
        count[code] = count.get(code, 0) + 1
        latest[code] = max(latest.get(code, 0.0), u.get("updatedAt", 0.0))
    popular = sorted(count, key=lambda c: (-count[c], -latest[c], c))
    if len(popular) <= cap:
        return popular, []
    served = set(last_fields or [])
    rotated = sorted(popular, key=lambda c: (c in served, -count[c], -latest[c], c))
    chosen = set(rotated[:cap])
    return [c for c in popular if c in chosen], [c for c in popular if c not in chosen]


def choose_fields(users: dict[str, dict], last_fields: dict | None = None,
                  max_interest: int | None = None, max_recommend: int | None = None) -> dict:
    """-> {"interest": [깊은 분야], "recommend": [큰 분야], "deferred": {"interest": [...], "recommend": [...]}}"""
    last_fields = last_fields if isinstance(last_fields, dict) else {}
    mi = config.MAX_INTEREST_FIELDS if max_interest is None else max_interest
    mr = config.MAX_RECOMMEND_FIELDS if max_recommend is None else max_recommend
    interest, di = rank_fields(users, "deep", mi, last_fields.get("interest"))
    recommend, dr = rank_fields(users, "second", mr, last_fields.get("recommend"))
    return {"interest": interest, "recommend": recommend, "deferred": {"interest": di, "recommend": dr}}


def last_edition_fields(editions: list[dict]) -> dict:
    """최근 회차 목록(createdAt 늦은 순) 중 맨 앞 회차의 `fields`. 옛 회차(v1, fields 없음)면 빈 dict."""
    for ed in editions or []:
        f = ed.get("fields") if isinstance(ed, dict) else None
        return f if isinstance(f, dict) else {}
    return {}


def notify_combos(users: dict[str, dict], uids: Iterable[str] | None = None) -> list[tuple[str, str]]:
    """알림을 받을 사람들의 (깊은 분야, 2순위 큰 분야) 조합을 사람 수 많은 순으로 (같으면 최근 설정 순).
    uids 가 None 이면 모든 사용자, 주면 그 사람들만(알림 구독이 있는 사람)."""
    pick = users if uids is None else {u: users[u] for u in uids if u in users}
    count: dict[tuple[str, str], int] = {}
    latest: dict[tuple[str, str], float] = {}
    for u in pick.values():
        k = (u["deep"], u["second"])
        count[k] = count.get(k, 0) + 1
        latest[k] = max(latest.get(k, 0.0), u.get("updatedAt", 0.0))
    return sorted(count, key=lambda k: (-count[k], -latest[k], k))


def candidates_for(articles: list[dict], deep: str, second: str) -> tuple[list[dict], list[dict], list[dict]]:
    """한 사람(깊은 분야, 2순위)에게 보일 기사 -> (관심 분야, 추천 뉴스, 오늘의 화제). 복사해 온 기사는 뺀다."""
    arts = [a for a in articles or [] if not a.get("carriedFrom")]
    interest = [a for a in arts if a.get("page") == "interest" and a.get("deepCategory") == deep]
    recommend = [a for a in arts if a.get("page") == "recommend" and a.get("category") == second]
    today = [a for a in arts if a.get("page") == "today"]
    return interest, recommend, today


def rule_pick(articles: list[dict], deep: str, second: str, base_id: str | None) -> str | None:
    """AI 없이 한 사람의 알림 기사 고르기: 관심 분야 -> 추천 뉴스 중 원문 기사 수가 가장 많은 것(같으면 앞 순서),
    둘 다 없으면 회차 기본 알림 기사(notifyArticleId), 그것도 없으면 오늘의 화제 맨 앞."""
    interest, recommend, today = candidates_for(articles, deep, second)
    for group in (interest, recommend):
        if group:
            best = max(group, key=lambda a: (len(a.get("sources") or []), -(a.get("order") or 0)))
            return best["articleId"]
    if base_id:
        return base_id
    return today[0]["articleId"] if today else None
