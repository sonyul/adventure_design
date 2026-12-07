"""AI 작업 6가지와 결과 검사 (08 ADR-009 `ai_tasks.py`, 07 API명세서 3·4장).

T1 오늘의 화제 고르기 / T2 네이버 묶기·고르기 / T3 종합 기사+단어 해설+이해 메모+어그로 한 줄+주의 뱃지 (한 번 호출 안에서 기사 → 이해 → 한 줄 순서)
T4 다른 분야 한 줄(+주의 뱃지) / T5 알림용 한 줄 고르기 / T6 날씨 정리 (FR-01-10, 2026-11-19).
검사 함수(validate_*)는 AI 없이도 시험할 수 있게 순수 함수로 둔다 (tests/test_ai_tasks.py).
"""
from __future__ import annotations

import re

import config
from ai_client import AiClient, AiError, AiKeyMissing

PROMPT_FILES = {
    "T1": "01_pick_today.txt",
    "T2": "02_group_pick.txt",
    "T3": "03_write_article.txt",
    "T4": "04_other_lines.txt",
    "T5": "05_pick_notify.txt",
    "T6": "06_weather.txt",
}
HOOK_EXAMPLES_FILE = "hook_examples.txt"
HOOK_RULES_FILE = "hook_rules.txt"          # 사용자가 직접 고치는 말투 규칙
NO_EXAMPLES_TEXT = "(예시 없음 - 위 규칙만 따른다)"
NO_RULES_TEXT = "  (따로 정한 말투 규칙 없음)"


# ---------------- 지시문 읽기 (FR-03-1) ----------------
def _load_lines(name: str) -> list[str]:
    """글 파일 읽기. '#' 줄과 빈 줄은 뺀다. 파일이 없으면 빈 목록."""
    path = config.PROMPTS_DIR / name
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def load_hook_examples() -> list[str]:
    return _load_lines(HOOK_EXAMPLES_FILE)


def load_hook_rules() -> list[str]:
    return _load_lines(HOOK_RULES_FILE)


def load_prompt(task: str, hook_examples: list[str] | None = None) -> str:
    text = (config.PROMPTS_DIR / PROMPT_FILES[task]).read_text(encoding="utf-8")
    if "{{HOOK_EXAMPLES}}" in text:
        ex = hook_examples if hook_examples is not None else load_hook_examples()
        filled = "\n".join(f"- {e}" for e in ex) if ex else NO_EXAMPLES_TEXT
        text = text.replace("{{HOOK_EXAMPLES}}", filled)
    if "{{HOOK_RULES}}" in text:
        rules = load_hook_rules()
        filled = "\n".join(f"  - {r}" for r in rules) if rules else NO_RULES_TEXT
        text = text.replace("{{HOOK_RULES}}", filled)
    return text


# ---------------- 공통 검사 도구 ----------------
def cut_hook(hook: str | None, fallback_title: str) -> str:
    """FR-03-2: 비면 제목으로 대신, 공백 포함 40자를 넘으면 앞 40자 + '…'."""
    h = " ".join((hook or "").split())
    if not h:
        h = " ".join((fallback_title or "").split())
    if len(h) > config.HOOK_MAX_CHARS:
        h = h[: config.HOOK_MAX_CHARS] + config.HOOK_ELLIPSIS
    return h


def clean_title(title: str) -> str:
    """원문 기사 제목을 한 줄 대신 쓸 때: [단독]·【속보】 같은 꼬리표와 따옴표를 빼고 공백을 정리."""
    t = re.sub(r"\[[^\]]*\]|【[^】]*】|<[^>]*>", " ", title or "")
    t = re.sub("[\"'“”‘’]", "", t)
    return " ".join(t.split()) or " ".join((title or "").split())


def has_banned_word(hook: str) -> bool:
    return any(w in (hook or "") for w in config.HOOK_BANNED_WORDS)


def drop_banned(hook: str, candidates: list[str], fallback_title: str) -> tuple[str, bool]:
    """금지어(실화 등)가 든 한 줄은 쓰지 않는다: 금지어 없는 후보 → 없으면 제목. (한 줄, 바꿨는지)"""
    if not has_banned_word(hook):
        return hook, False
    for c in candidates:
        if not has_banned_word(c):
            return cut_hook(c, fallback_title), True
    return cut_hook("", fallback_title), True


def hook_style_issue(hook: str) -> str | None:
    """말투 검사 (경고만, 결과는 그대로 둔다): 기사체 끝맺음 또는 너무 긴 한 줄."""
    tail = (hook or "").rstrip(" ?!.…~")
    for w in config.HOOK_BANNED_ENDINGS:
        if tail.endswith(w):
            return f"기사체 끝맺음 '{w}'"
    if len(hook or "") > config.HOOK_SOFT_MAX_CHARS:
        return f"{len(hook)}자 (목표 {config.HOOK_SOFT_MAX_CHARS}자 이하)"
    return None


# 한 줄 고르기 검사 (사용자 결정 2026-12-07: 똑같은 패턴 반복·기사 제목 같은 밋밋한 줄을 줄인다)
# 문제가 있는 한 줄은 문제가 없는 다른 후보가 있을 때만 바꾼다. 후보가 모두 문제면 그대로 둔다.
HOOK_OVERUSED = (
    r"(이유|사연|까닭|비밀|정체)\s*(는|은)?\s*[?!.~ㅋㅎ]*$",   # ~한 이유 / ~한 사연 끝맺음
    r"(^|\s)(내|우리)\s*(통장|월급|지갑|몫|대출|월세|전세금)",       # 내 통장은 왜 이럴까 류
    r"미친",                                                    # 미친 실력 / 미친 근황
    r"역대급|레전드",                                          # 올드한 말투 (hook_rules.txt)
    r"라는데\s*[?!.~ㅋㅎ]*$",
)
# 명사로 뚝 끝나는 기사 제목체 끝말
HOOK_HEADLINE_ENDINGS = (
    "확정", "탈락", "복귀", "발표", "결정", "추진", "소식", "돌입", "개최", "공개", "출시", "선정",
    "체결", "합의", "검토", "착수", "경신", "달성", "우승", "진출", "위기", "임박", "예고", "마감",
    "강화", "완화", "인상", "인하", "급등", "급락", "도입", "시행", "확대", "축소", "논란", "대결",
)


def _bigrams(s: str) -> set[str]:
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", s or "")
    return {t[i:i + 2] for i in range(len(t) - 1)}


def is_question(hook: str) -> bool:
    """묻는 한 줄: 물음표가 있거나 ~까/~나요/~다고 처럼 묻는 끝맺음."""
    h = (hook or "").rstrip(" .~ㅋㅎ!")
    return "?" in h or "？" in h or bool(re.search(r"(까|까요|나요|다고|다고요|는지)$", h))


def hook_pick_issue(hook: str, title: str, allow_question: bool = True) -> str | None:
    """한 줄 고르기 검사. 문제가 있으면 이유를, 없으면 None."""
    h = hook or ""
    tail = h.rstrip(" ?!.…~")
    hb, tb = _bigrams(h), _bigrams(title)
    if hb and len(hb & tb) / len(hb) >= 0.7:
        return "제목과 거의 같음"
    if any(tail.endswith(w) for w in HOOK_HEADLINE_ENDINGS + config.HOOK_BANNED_ENDINGS):
        return "기사 제목체 끝맺음"
    if re.match(r"^[^\s,]{1,12},\s", h):
        return "기사 제목체 (누구, ~)"
    for pat in HOOK_OVERUSED:
        if re.search(pat, h):
            return "자주 쓴 패턴"
    if not allow_question and is_question(h):
        return "물음표가 많음"
    return None


def pick_better_hook(hook: str, candidates: list[str], title: str,
                     allow_question: bool = True) -> tuple[str, str | None]:
    """hookLine 에 문제가 있으면 문제 없는(금지어도 없는) 후보로 바꾼다. (한 줄, 바꾼 이유 또는 None)"""
    issue = hook_pick_issue(hook, title, allow_question)
    if not issue:
        return hook, None
    for c in candidates:
        c2 = cut_hook(c, title)
        if c2 != hook and not has_banned_word(c2) and not hook_pick_issue(c2, title, allow_question):
            return c2, issue
    return hook, None


def _norm(s: str) -> str:
    """비교용: 공백을 모두 지운다 (줄바꿈·띄어쓰기 차이로 복사를 놓치지 않게)."""
    return re.sub(r"\s+", "", s or "")


def longest_copied_run(body: str, sources: list[str], limit: int = config.COPY_MAX_RUN) -> bool:
    """본문(body)에 원문과 똑같은 글자가 limit자 이상 이어지는 곳이 있으면 True.
    공백은 무시하고 비교한다 (FR-02-3 완료 기준 '50자 이상 원문 복사 금지')."""
    b = _norm(body)
    if len(b) < limit:
        return False
    windows: set[str] = set()
    for src in sources:
        s = _norm(src)
        for i in range(0, len(s) - limit + 1):
            windows.add(s[i:i + limit])
    if not windows:
        return False
    return any(b[i:i + limit] in windows for i in range(0, len(b) - limit + 1))


def _int_list(v) -> list[int]:
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        if isinstance(x, bool):
            continue
        if isinstance(x, int):
            out.append(x)
        elif isinstance(x, str) and x.strip().isdigit():
            out.append(int(x.strip()))
    return out


# ---------------- 주의 뱃지 (FR-02-9) ----------------
def clean_badges(value) -> list[str]:
    """뱃지 목록 정리 (06 4-9): 허용값(config.BADGES)만, 중복 없이, 정해진 순서로. 목록이 아니면 []."""
    if not isinstance(value, list):
        return []
    got = {x.strip().lower() for x in value if isinstance(x, str)}
    return [b for b in config.BADGES if b in got]


def add_badge(badges: list[str], badge: str) -> list[str]:
    """뱃지 1개를 더하고 다시 정리 (오늘의 화제: T1 이 정치로 본 후보면 politics 보장)."""
    return clean_badges(list(badges) + [badge])


# ---------------- T1 오늘의 화제 고르기 ----------------
def politics_of(resp: dict, n_candidates: int) -> tuple[set[int], set[int]]:
    """T1 결과의 (정치 기사 후보 위치, 초대형 정치 사건 후보 위치). 0부터 센 위치."""
    politics = {n - 1 for n in _int_list(resp.get("politics")) if 1 <= n <= n_candidates}
    huge = {n - 1 for n in _int_list(resp.get("huge")) if 1 <= n <= n_candidates}
    return politics, huge & politics


def validate_pick(resp: dict, n_candidates: int, max_pick: int = config.MAX_GROUPS_PER_PAGE,
                  politics_ok: bool = True) -> list[int]:
    """{"picked":[번호...], "politics":[...], "huge":[...]} -> 0부터 센 위치 목록.
    하나도 못 고르면 AiError (-> 위에서 3개, PICK_FALLBACK).

    정치 기사 제한 (FR-01-4, 사용자 결정 2026-11-19) — AI가 어겨도 코드로 막는다:
    - 한 회차에 정치 기사는 최대 config.POLITICS_MAX_PER_EDITION(1)개. 넘는 것은 뺀다.
    - politics_ok=False(같은 한국 날짜 앞 회차 오늘의 화제에 이미 정치 기사가 있음)면
      초대형 정치 사건(huge)이 아닌 정치 기사는 모두 뺀다. huge 도 한 회차 최대 1개.
    """
    seen, out = set(), []
    for no in _int_list(resp.get("picked")):
        if 1 <= no <= n_candidates and no not in seen:
            seen.add(no)
            out.append(no - 1)
    if not out:
        raise AiError("picked 가 비었거나 범위 밖")
    politics, huge = politics_of(resp, n_candidates)
    kept: list[int] = []
    n_pol = 0
    for i in out:
        if i in politics:
            if n_pol >= config.POLITICS_MAX_PER_EDITION or (not politics_ok and i not in huge):
                continue
            n_pol += 1
        kept.append(i)
    if not kept:   # 고른 게 모두 빠졌으면, 정치가 아닌 후보 중 위에서부터 1개
        kept = [i for i in range(n_candidates) if i not in politics][:1]
        if not kept:
            raise AiError("후보가 모두 정치 기사")
    return kept[:max_pick]


# ---------------- T2 네이버 묶기·고르기 ----------------
def validate_groups(resp: dict, n_items: int) -> tuple[list[list[int]], list[str], list[int] | None]:
    """{"groups":[{"topic","items"}], "picked":[...]}
    -> (묶음별 기사 위치 목록, 묶음 주제, 고른 묶음 위치 목록 또는 None(고르기 실패)).
    묶기 자체가 틀리면 AiError (-> 최신순 1개씩 묶음, GROUP_FALLBACK)."""
    raw_groups = resp.get("groups")
    if not isinstance(raw_groups, list):
        raise AiError("groups 가 목록이 아님")
    used: set[int] = set()
    groups: list[list[int]] = []
    topics: list[str] = []
    index_map: dict[int, int] = {}   # AI 묶음 순번(1~) -> 정리 후 위치(0~)
    for gi, g in enumerate(raw_groups, start=1):
        if not isinstance(g, dict):
            continue
        items = []
        for no in _int_list(g.get("items")):
            if 1 <= no <= n_items and no not in used:
                used.add(no)
                items.append(no - 1)
        items = items[: config.MAX_ARTICLES_PER_GROUP]
        if items:
            index_map[gi] = len(groups)
            groups.append(items)
            topics.append(str(g.get("topic") or "").strip())
    if not groups:
        raise AiError("쓸 수 있는 묶음이 없음")
    picked: list[int] = []
    for no in _int_list(resp.get("picked")):
        pos = index_map.get(no)
        if pos is not None and pos not in picked:
            picked.append(pos)
    return groups, topics, (picked[: config.MAX_GROUPS_PER_PAGE] or None)


def fill_min_picks(groups: list[list[int]], picked: list[int], min_n: int = config.MIN_GROUPS_NAVER_PAGE) -> list[int]:
    """고른 묶음이 min_n 개보다 적으면, 안 고른 묶음 중 기사가 많은 것부터 채운다 (FR-01-5, 사용자 결정).
    묶음 자체가 모자라면 있는 만큼만."""
    out = list(picked)
    rest = sorted((i for i in range(len(groups)) if i not in out), key=lambda i: -len(groups[i]))
    while len(out) < min_n and rest:
        out.append(rest.pop(0))
    return out


# ---------------- T3 종합 기사 + 단어 해설 + 어그로 한 줄 ----------------
def off_style_sentences(text: str) -> list[str]:
    """본문 말투 검사 (사용자 결정 2026-11-19: "~습니다·~입니다" 합쇼체로 고정).
    문장 끝이 "니다"·"니까"가 아닌 문장 목록. 끝의 따옴표·괄호는 무시한다. 고치지는 않고 경고만 남긴다."""
    off = []
    for s in re.split(r"(?<=[.!?。])\s+|\n+", text):
        core = s.strip().rstrip(".!?。…\"'”’)]》」』 ")
        if len(core) >= 6 and not core.endswith(("니다", "니까")):
            off.append(s.strip())
    return off


def validate_article(resp: dict, source_texts: list[str],
                     trend_keywords: list[str] | None = None,
                     allow_question: bool = True) -> tuple[dict, list[str]]:
    """T3 결과 검사. 돌려주는 값: (D3 필드로 옮길 dict, 경고 목록).
    실패(AiError): title/body/conclusion 이 비어 있음, 본문이 너무 짧음(300자 미만), 원문 50자 이상 복사."""
    title = " ".join(str(resp.get("title") or "").split())
    body = str(resp.get("body") or "").strip()
    conclusion = " ".join(str(resp.get("conclusion") or "").split())
    if not title or not body or not conclusion:
        raise AiError("title/body/conclusion 중 빈 값이 있음")
    if len(body) < config.BODY_HARD_MIN_CHARS:
        raise AiError(f"본문이 너무 짧음 ({len(body)}자)")
    if longest_copied_run(body, source_texts):
        raise AiError(f"원문과 {config.COPY_MAX_RUN}자 이상 같은 부분이 있음")
    warnings: list[str] = []
    if not (config.BODY_MIN_CHARS <= len(body) <= config.BODY_MAX_CHARS):
        warnings.append(f"BODY_LENGTH {len(body)}자")
    off = off_style_sentences(body)
    if off:
        warnings.append(f"BODY_STYLE {len(off)}문장: {off[0][-20:]}")

    words: list[dict] = []
    seen: set[str] = set()
    raw_words = resp.get("words") if isinstance(resp.get("words"), list) else []
    for w in raw_words:
        if not isinstance(w, dict):
            continue
        word = str(w.get("word") or "").strip()
        expl = " ".join(str(w.get("explanation") or "").split())
        if not word or not expl or word in seen:
            continue
        if word not in body:          # 본문에 없는 단어는 버린다 (FR-02-4)
            continue
        seen.add(word)
        words.append({"word": word, "explanation": expl})
    words.sort(key=lambda x: body.find(x["word"]))   # 본문에 처음 나오는 순서 (06 3-5)
    words = words[: config.WORDS_MAX]

    raw_c = resp.get("hookCandidates") if isinstance(resp.get("hookCandidates"), list) else []
    candidates = [c for c in (" ".join(str(x or "").split()) for x in raw_c) if c][: config.HOOK_CANDIDATES_MAX]
    # 한 줄이 비면 후보 첫 번째 -> 그것도 없으면 제목 (FR-03-2 예외)
    hook = cut_hook(resp.get("hookLine") or (candidates[0] if candidates else ""), title)
    hook, replaced = drop_banned(hook, candidates, title)
    if replaced:
        warnings.append("HOOK_BANNED 금지어가 들어 있어 다른 후보로 바꿈")
    # 조심할 기사(범죄·재난·사고·자살·실존 인물 의혹): 과장 안내문을 붙이지 않음 (FR-03-1).
    # AI가 차분하게 쓰라는 규칙을 어기는 일이 있어(2026-11-02 실행: 9명 숨진 추락 사고를 '미사일처럼')
    # 제목을 썼으나(2026-11-03), 긴 제목이 잘려 보여 2026-12-07부터 차분한 한 줄을 코드로 검사해 쓴다.
    # 주의 뱃지 (FR-02-9): 허용값만·중복 없이·정해진 순서. 범죄·사고(crime)면 조심할 기사로 맞춘다
    badges = clean_badges(resp.get("badges"))
    sensitive = resp.get("sensitive") is True or "crime" in badges
    if sensitive:
        # 2026-12-07 사용자 결정: 긴 제목 대신 AI가 쓴 차분한 짧은 한 줄을 쓴다.
        # 40자를 넘거나 금지 규칙(calm_hook_issue)에 걸리면 예전처럼 제목을 쓴다.
        calm = " ".join(str(resp.get("hookLine") or "").split())
        if calm and not calm_hook_issue(calm, badges):
            hook = calm
        else:
            hook = cut_hook("", title)
            warnings.append("HOOK_SENSITIVE 차분한 한 줄이 규칙에 맞지 않아 제목을 씀")
    else:
        hook, why = pick_better_hook(hook, candidates, title, allow_question)
        if why:
            warnings.append(f"HOOK_REPICK {why} -> 다른 후보로 바꿈")
        issue = hook_style_issue(hook)
        if issue:
            warnings.append(f"HOOK_STYLE {issue}")
    # 아주 짧은 한 줄 (사용자 결정 2026-11-19): 이틀에 한 번 꼴로 알림에 씀. 조심할 기사·금지어·너무 길면 빈 값
    short = " ".join(str(resp.get("shortLine") or "").split())
    if sensitive or len(short) > config.SHORT_LINE_MAX_CHARS or has_banned_word(short):
        short = ""
    # 이해 메모: 한 줄을 만들기 전에 AI가 종합 기사를 어떻게 이해했는지 (확인용, 비어도 통과)
    note = " ".join(str(resp.get("hookNote") or "").split())
    return ({"title": title, "body": body, "conclusion": conclusion, "words": words,
             "hookNote": note, "hookCandidates": candidates, "hookLine": hook, "sensitive": sensitive,
             "badges": badges, "shortLine": short,
             "trendUsed": check_trend(resp.get("trendUsed"), trend_keywords, sensitive)}, warnings)


def check_trend(value, keywords: list[str] | None, sensitive: bool) -> str:
    """FR-03-4: 엮은 화제 키워드. 건넨 목록에 있는 글자만 인정, 조심할 기사면 언제나 빈 값."""
    kw = " ".join(str(value or "").split())
    if sensitive or not kw or kw not in (keywords or []):
        return ""
    return kw


# ---------------- T4 다른 분야 한 줄 ----------------
def calm_hook_issue(hook: str, badges: list[str] | None = None) -> str | None:
    """조심할 기사 차분한 한 줄의 금지 규칙 검사 (코드로 알 수 있는 것만): 금지어, 물음표·느낌표,
    40자 초과, 말줄임·물결·웃음·이모지, 비유(~처럼/~같은), 궁금증 부추김."""
    if has_banned_word(hook):
        return "금지어"
    if any(ch in hook for ch in "?!？！"):
        return "물음표·느낌표"
    # 2026-12-07: 짧고 차분한 한 줄만 (말줄임·물결·웃음·비유·이모지·40자 초과 금지)
    if len(hook) > config.HOOK_MAX_CHARS:
        return f"{len(hook)}자 (40자 초과)"
    if any(ch in hook for ch in "…~ㅋㅎㄷㅠㅜ") or ".." in hook or re.search("[\U0001F300-\U0001FAFF☀-➿]", hook):
        return "말줄임·물결·웃음·이모지"
    if re.search(r"처럼|같은|같이", hook):
        return "비유 표현"
    # 친구 말투 끝맺음 (2026-12-07 실행: "로버 바퀴가 중고 장터에 헐값으로 등장함", "정보 털림")
    if re.search(r"(함|임|음|됨|림|대|래|네|거임)\s*$", hook):
        return "친구 말투 끝맺음"
    # 확인 안 된 일을 사실처럼 (2026-12-07 실행: 위성 무기 의혹을 "킬러 위성이 나타났습니다")
    if "unverified" in (badges or []) and not re.search(r"의혹|혐의|추정|주장|논란|수사|조사|지목", hook):
        return "의혹을 사실처럼"
    # 물음표 없이 궁금증을 부추기는 말 (2026-11-19 시험: "리트 만점자에게 도대체 무슨 일이 있었던 걸까")
    if any(w in hook for w in CALM_BAIT_WORDS) or re.search(r"(까|까요|나요|는지)\s*$", hook):
        return "궁금증 부추김"
    return None


CALM_BAIT_WORDS = ("도대체", "무슨 일", "충격", "알고 보니", "결국", "최후", "정체", "ㅋ", "ㅎ")


def validate_other_lines(resp: dict, candidates: dict[str, list[dict]],
                         trend_keywords: list[str] | None = None) -> list[dict]:
    """{"lines":[{"category","no","hookLine","sensitive","badges"}]}
    -> [{"category","index","hookLine","sensitive","badges","trendUsed"}].
    candidates: 분야 코드 -> 기사 목록(각 기사 dict 에 'title'). lines 가 목록이 아니면 AiError (-> 칸 숨김).

    조심할 기사(sensitive, 또는 crime 뱃지)도 고를 수 있다 (사용자 결정 2026-11-19, 2026-11-17 제외를 되돌림).
    단 한 줄은 AI가 쓴 차분한 한 줄만 쓴다 — 원문 제목에는 피해자 정보·[언론사 꼬리표]가 섞여 있을 수 있어
    원문 제목으로 대신하지 않는다. 차분한 한 줄이 비었거나 금지 규칙(calm_hook_issue)에 걸리면 그 줄은 버린다."""
    raw = resp.get("lines")
    if not isinstance(raw, list):
        raise AiError("lines 가 목록이 아님")
    out: list[dict] = []
    done: set[str] = set()
    for ln in raw:
        if not isinstance(ln, dict):
            continue
        cat = str(ln.get("category") or "").strip()
        nos = _int_list([ln.get("no")])
        if cat not in candidates or cat in done or not nos:
            continue
        idx = nos[0] - 1
        if not (0 <= idx < len(candidates[cat])):
            continue
        done.add(cat)
        src_title = candidates[cat][idx]["title"]
        badges = clean_badges(ln.get("badges"))
        line_sensitive = ln.get("sensitive") is True or "crime" in badges
        if line_sensitive:
            calm = " ".join(str(ln.get("hookLine") or "").split())
            if not calm or calm_hook_issue(calm, badges):
                continue                     # 원문 제목으로 대신하지 않고 그 줄을 버림
            hook = cut_hook(calm, src_title)
        else:
            # 한 줄이 비면 원문 제목으로 대신하되 [단독] 같은 꼬리표·따옴표는 뺀다 (2026-12-07)
            clean = clean_title(src_title)
            hook = drop_banned(cut_hook(ln.get("hookLine"), clean), [], clean)[0]
        out.append({"category": cat, "index": idx,
                    "hookLine": hook,
                    "sensitive": line_sensitive,
                    "badges": badges,
                    "trendUsed": check_trend(ln.get("trendUsed"), trend_keywords, line_sensitive)})
    order = list(config.CATEGORIES.keys())        # 저장 순서 = 큰 분야 코드표 순서 (06 3-7)
    out.sort(key=lambda x: order.index(x["category"]) if x["category"] in order else 99)
    return out


# ---------------- T5 알림용 한 줄 고르기 ----------------
def validate_notify(resp: dict, n: int) -> int:
    """{"picked": 번호} -> 0부터 센 위치. 틀리면 AiError (-> 원문 기사 수 최다, NOTIFY_FALLBACK)."""
    nos = _int_list([resp.get("picked")])
    if not nos or not (1 <= nos[0] <= n):
        raise AiError("picked 가 범위 밖")
    return nos[0] - 1


# ---------------- T6 날씨 정리 (FR-01-10) ----------------
def validate_weather(resp: dict, articles: list[dict]) -> dict:
    """T6 결과 검사 -> 06 3-10 `weather` 모양 {sky, line, title, body, sources}. 틀리면 AiError (-> weather=null).

    articles: AI 에 건넨 기사 [{"press","title","url","text"}]. 출처는 AI가 고른 번호(used)로 여기서 만든다
    (AI가 주소를 직접 쓰지 않게). https 주소만, 같은 주소 중복 없이, 최대 config.WEATHER_SOURCES_MAX 개.
    """
    sky = str(resp.get("sky") or "").strip().lower()
    if sky not in config.WEATHER_SKY:
        sky = config.WEATHER_SKY_DEFAULT
    line = " ".join(str(resp.get("line") or "").split())
    title = " ".join(str(resp.get("title") or "").split())
    paras = [" ".join(p.split()) for p in str(resp.get("body") or "").splitlines()]
    body = "\n".join(p for p in paras if p)
    if not line or not title or not body:
        raise AiError("line/title/body 중 빈 값이 있음")
    if has_banned_word(line) or has_banned_word(title):
        raise AiError("금지어가 들어 있음")
    if len(line) > config.WEATHER_LINE_MAX_CHARS:
        line = line[: config.WEATHER_LINE_MAX_CHARS - 1] + config.HOOK_ELLIPSIS
    if len(body) < config.WEATHER_BODY_MIN_CHARS:
        raise AiError(f"날씨 본문이 너무 짧음 ({len(body)}자)")
    if longest_copied_run(body, [a.get("text", "") for a in articles]):
        raise AiError(f"원문과 {config.COPY_MAX_RUN}자 이상 같은 부분이 있음")
    sources: list[dict] = []
    seen: set[str] = set()
    for no in _int_list(resp.get("used")):
        if not (1 <= no <= len(articles)):
            continue
        a = articles[no - 1]
        url = str(a.get("url") or "").strip()
        if not url.startswith("https://") or url in seen:
            continue
        seen.add(url)
        sources.append({"press": a.get("press") or "", "title": a.get("title") or "", "url": url})
        if len(sources) >= config.WEATHER_SOURCES_MAX:
            break
    if not sources:
        raise AiError("쓸 수 있는 출처(https)가 없음")
    return {"sky": sky, "line": line, "title": title, "body": body, "sources": sources}


# ---------------- 실제 호출 (ai_client 경유) ----------------
class Tasks:
    def __init__(self, client: AiClient) -> None:
        self.client = client
        self.hook_examples = load_hook_examples()
        # 한 회차 안에서 묻는 한 줄은 열 번에 한 번 정도만 (사용자 결정 2026-12-07)
        self.hook_total = 0
        self.hook_questions = 0

    def pick_today(self, candidates: list[dict], politics_ok: bool = True) -> tuple[list[int], set[int]]:
        """candidates: [{"title", "related":[...]}]. politics_ok=False 면 오늘 앞 회차에 이미 정치 기사가 있음.
        돌려주는 값: (고른 위치 목록, AI가 정치 기사로 본 후보 위치 — 뱃지 politics 보장용)."""
        inp = {"politicsAllowed": politics_ok,
               "candidates": [{"no": i + 1, **c} for i, c in enumerate(candidates)]}
        resp = self.client.generate_json(load_prompt("T1"), inp)
        picked = validate_pick(resp, len(candidates), politics_ok=politics_ok)
        return picked, politics_of(resp, len(candidates))[0]

    def group_and_pick(self, field_name: str, items: list[dict]):
        """items: [{"title","summary"}]"""
        inp = {"field": field_name,
               "articles": [{"no": i + 1, **it} for i, it in enumerate(items)]}
        resp = self.client.generate_json(load_prompt("T2"), inp)
        return validate_groups(resp, len(items))

    def write_article(self, articles: list[dict], trends: list[dict] | None = None) -> tuple[dict, list[str]]:
        """articles: [{"press","title","text"}] (text = 본문 3,000자 이하 또는 요약 또는 빈 값)
        trends: [{"keyword","about":[...]}] 요즘 화제 키워드 (FR-03-4, 없으면 빈 목록)"""
        trends = trends or []
        inp = {"articles": articles, "trends": [{"keyword": t["keyword"], "about": t["about"]} for t in trends]}
        keywords = [t["keyword"] for t in trends]
        system = load_prompt("T3", self.hook_examples)
        sources = [a.get("text", "") for a in articles]
        last: AiError | None = None
        # 호출 오류·JSON 아님·형식 검사 실패(복사·빈 값)를 모두 '실패'로 보고,
        # 합쳐서 1번만 다시 시도한다 (FR-02-3 예외). -> 묶음당 최대 2번 호출
        for _ in range(1 + config.AI_RETRY):
            try:
                resp = self.client.generate_json(system, inp, retries=0)
                allow_q = self.hook_questions * 10 < self.hook_total + 1
                out, warns = validate_article(resp, sources, keywords, allow_question=allow_q)
                if not out["sensitive"]:
                    self.hook_total += 1
                    self.hook_questions += is_question(out["hookLine"])
                return out, warns
            except AiKeyMissing:
                raise
            except AiError as e:
                last = e
        raise AiError(str(last))

    def other_lines(self, candidates: dict[str, list[dict]], trends: list[dict] | None = None) -> list[dict]:
        trends = trends or []
        inp = {"trends": [{"keyword": t["keyword"], "about": t["about"]} for t in trends],
               "categories": [
            {"category": cat, "name": config.CATEGORIES[cat]["name"],
             "articles": [{"no": i + 1, "title": a["title"], "summary": a.get("summary", "")}
                          for i, a in enumerate(arts)]}
            for cat, arts in candidates.items()]}
        resp = self.client.generate_json(load_prompt("T4", self.hook_examples), inp)
        return validate_other_lines(resp, candidates, [t["keyword"] for t in trends])

    def weather(self, articles: list[dict], today: dict) -> dict:
        """articles: [{"press","title","url","text"}], today: {"date","slot"}. 실패하면 1번만 다시 시도 (T3 와 같음)."""
        inp = {"today": today,
               "articles": [{"no": i + 1, "press": a.get("press") or "", "title": a["title"],
                             "text": a.get("text", "")} for i, a in enumerate(articles)]}
        system = load_prompt("T6")
        last: AiError | None = None
        for _ in range(1 + config.AI_RETRY):
            try:
                resp = self.client.generate_json(system, inp, retries=0)
                return validate_weather(resp, articles)
            except AiKeyMissing:
                raise
            except AiError as e:
                last = e
        raise AiError(str(last))

    def pick_notify(self, items: list[dict]) -> int:
        """items: [{"hookLine","title","sourceCount"}]"""
        inp = {"articles": [{"no": i + 1, **it} for i, it in enumerate(items)]}
        resp = self.client.generate_json(load_prompt("T5"), inp)
        return validate_notify(resp, len(items))
