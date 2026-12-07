"""AI 결과 검사 함수 단위 시험 - 가짜 AI 응답으로 확인한다 (Gemini 키 불필요).

실행 (script 폴더에서): .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import json
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
from ai_client import AiClient, AiError, AiKeyMissing, parse_json_object  # noqa: E402
from ai_tasks import (Tasks, calm_hook_issue, clean_title, cut_hook, hook_style_issue, is_question, load_hook_examples, load_prompt,  # noqa: E402
                      longest_copied_run, validate_article, validate_groups, validate_notify,
                      validate_other_lines, validate_pick, PROMPT_FILES)

BODY_OK = ("서울 지하철 노동조합이 내일부터 파업을 하겠다고 밝혔습니다. " * 20).strip()   # 합쇼체 (2026-11-19)


class FakeClient:
    """미리 정한 답을 차례로 돌려주는 가짜 AI."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0

    def generate_json(self, system, user_input, retries=None):
        self.calls += 1
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return parse_json_object(a if isinstance(a, str) else json.dumps(a, ensure_ascii=False))


class TestJsonParse(unittest.TestCase):
    def test_not_json_is_failure(self):
        with self.assertRaises(AiError):
            parse_json_object("죄송하지만 JSON으로 답할 수 없어요")

    def test_array_is_failure(self):
        with self.assertRaises(AiError):
            parse_json_object("[1, 2]")

    def test_code_fence_is_unwrapped(self):
        self.assertEqual(parse_json_object('```json\n{"picked": [1]}\n```'), {"picked": [1]})


class TestHook(unittest.TestCase):
    def test_cut_40(self):
        h = cut_hook("가" * 45, "제목")
        self.assertEqual(h, "가" * 40 + "…")

    def test_exactly_40_not_cut(self):
        self.assertEqual(cut_hook("나" * 40, "제목"), "나" * 40)

    def test_empty_uses_title(self):
        self.assertEqual(cut_hook("   ", "종합 기사 제목"), "종합 기사 제목")

    def test_spaces_collapsed(self):
        self.assertEqual(cut_hook("내일  지하철\n멈춘다", "t"), "내일 지하철 멈춘다")


class TestCopyCheck(unittest.TestCase):
    SRC = "가나다라마바사아자차카타파하" * 10   # 140자

    def test_50_copy_detected(self):
        body = "새로 쓴 문장입니다. " + self.SRC[10:60] + " 끝."
        self.assertTrue(longest_copied_run(body, [self.SRC]))

    def test_49_copy_allowed(self):
        body = "새로 쓴 문장입니다. " + self.SRC[10:59] + " 끝."
        self.assertFalse(longest_copied_run(body, [self.SRC]))

    def test_whitespace_ignored(self):
        piece = self.SRC[0:60]
        spaced = " ".join(piece[i:i + 5] for i in range(0, 60, 5))
        self.assertTrue(longest_copied_run(spaced, [self.SRC]))

    def test_empty_sources(self):
        self.assertFalse(longest_copied_run(BODY_OK, ["", "짧음"]))


class TestValidateArticle(unittest.TestCase):
    def good(self, **kw):
        r = {"title": "지하철 노조 내일 파업 예고", "body": BODY_OK,
             "conclusion": "출근길을 미리 확인해요.",
             "words": [{"word": "파업", "explanation": "일을 함께 멈추는 거예요."},
                       {"word": "노동조합", "explanation": "일하는 사람들의 모임이에요."},
                       {"word": "없는단어", "explanation": "본문에 없음"},
                       {"word": "파업", "explanation": "중복"}],
             "hookLine": "내일 아침, 지하철이 멈춘다고? 출근길 비상 걸린 이유 총정리 지금 바로 확인하세요"}
        r.update(kw)
        return r

    def test_ok_and_rules(self):
        out, warns = validate_article(self.good(), ["전혀 다른 원문 내용입니다."])
        self.assertEqual([w.split()[0] for w in warns], ["HOOK_STYLE"])   # 시험용 한 줄이 일부러 길어 말투 경고만
        self.assertEqual([w["word"] for w in out["words"]], ["노동조합", "파업"])  # 본문 첫 등장 순서
        self.assertLessEqual(len(out["hookLine"]), 41)
        self.assertTrue(out["hookLine"].endswith("…"))

    def test_words_max_5(self):
        words = [{"word": w, "explanation": "설명"} for w in ["서울", "지하철", "노동조합", "내일", "파업", "밝혔어요"]]
        out, _ = validate_article(self.good(words=words), [])
        self.assertEqual(len(out["words"]), 5)

    def test_missing_field_fails(self):
        with self.assertRaises(AiError):
            validate_article(self.good(conclusion=""), [])

    def test_too_short_fails(self):
        with self.assertRaises(AiError):
            validate_article(self.good(body="짧은 글" * 10), [])

    def test_length_warning(self):
        # 300~399자 -> 경고 (400자 기준, 2026-11-02)
        _, warns = validate_article(self.good(body=BODY_OK[:350]), [])
        body_warns = [w for w in warns if w.startswith("BODY_LENGTH")]
        self.assertEqual(len(body_warns), 1)

    def test_copy_fails(self):
        with self.assertRaises(AiError):
            validate_article(self.good(), [BODY_OK[100:200]])

    def test_empty_hook_uses_title(self):
        out, _ = validate_article(self.good(hookLine=""), [])
        self.assertEqual(out["hookLine"], "지하철 노조 내일 파업 예고")

    def test_hook_note(self):
        out, _ = validate_article(self.good(hookNote="  출근길이  막히는 \n이야기 "), [])
        self.assertEqual(out["hookNote"], "출근길이 막히는 이야기")
        out, _ = validate_article(self.good(), [])
        self.assertEqual(out["hookNote"], "")

    def test_trend_used(self):
        # 건넨 키워드만 인정, 조심할 기사면 언제나 빈 값 (FR-03-4)
        out, _ = validate_article(self.good(trendUsed="가을 단풍"), [], ["가을 단풍"])
        self.assertEqual(out["trendUsed"], "가을 단풍")
        out, _ = validate_article(self.good(trendUsed="지어낸 말"), [], ["가을 단풍"])
        self.assertEqual(out["trendUsed"], "")
        out, _ = validate_article(self.good(trendUsed="가을 단풍", sensitive=True), [], ["가을 단풍"])
        self.assertEqual(out["trendUsed"], "")

    def test_hook_candidates_and_style(self):
        # 후보 3개까지, 빈 값은 버림. 한 줄이 비면 첫 후보로 (FR-03-2)
        out, w = validate_article(self.good(hookLine="", hookCandidates=["", "출근길 지하철 멈춤 주의", "b", "c", "d"]), [])
        self.assertEqual(out["hookCandidates"], ["출근길 지하철 멈춤 주의", "b", "c"])
        self.assertEqual(out["hookLine"], "출근길 지하철 멈춤 주의")
        self.assertFalse(any(x.startswith("HOOK_STYLE") for x in w))
        # 기사체 끝맺음·30자 초과는 경고만 남기고 한 줄은 그대로
        out, w = validate_article(self.good(hookLine="지하철 파업 상황 총정리!"), [])
        self.assertEqual(out["hookLine"], "지하철 파업 상황 총정리!")
        self.assertTrue(any(x.startswith("HOOK_STYLE") and "총정리" in x for x in w))
        self.assertIsNotNone(hook_style_issue("가" * 31))
        self.assertIsNone(hook_style_issue("내일 아침 패딩 꺼내야 함"))

    def test_banned_word(self):
        # 금지어(실화)가 든 한 줄은 금지어 없는 후보로, 후보가 없으면 제목으로 (사용자 결정)
        out, w = validate_article(self.good(hookLine="내일 아침 3도 실화냐", hookCandidates=["내일 아침 3도 실화냐", "내일 출근길 덜덜덜"]), [])
        self.assertEqual(out["hookLine"], "내일 출근길 덜덜덜")
        self.assertTrue(any(x.startswith("HOOK_BANNED") for x in w))
        out, _ = validate_article(self.good(hookLine="이거 실화?", hookCandidates=["이거 실화?"]), [])
        self.assertEqual(out["hookLine"], "지하철 노조 내일 파업 예고")
        cands = {"sports": [{"title": "야구 끝내기"}]}
        out = validate_other_lines({"lines": [{"category": "sports", "no": 1, "hookLine": "끝내기 실화냐"}]}, cands)
        self.assertEqual(out[0]["hookLine"], "야구 끝내기")

    def test_sensitive_uses_title(self):
        # 조심할 기사: 차분한 한 줄이 규칙에 맞으면 그대로, 어기면 제목 (2026-12-07 사용자 결정)
        out, w = validate_article(self.good(hookLine="주택가에 제트기가 미사일처럼 떨어졌대요", sensitive=True), [])
        self.assertEqual(out["hookLine"], "지하철 노조 내일 파업 예고")
        self.assertTrue(any(x.startswith("HOOK_SENSITIVE") for x in w))
        out, w = validate_article(self.good(hookLine="주택가 전투기 추락으로 9명 숨져", sensitive=True), [])
        self.assertEqual(out["hookLine"], "주택가 전투기 추락으로 9명 숨져")
        self.assertFalse(any(x.startswith("HOOK_SENSITIVE") for x in w))
        for bad in ("주택가 추락 사고…", "정보 1만 명 털림 엄...", "추락 사고 ㄷㄷ", "가" * 41, "", "추락 사고, 왜 났을까?"):
            with self.subTest(bad=bad):
                out, _ = validate_article(self.good(hookLine=bad, hookCandidates=[], sensitive=True), [])
                self.assertEqual(out["hookLine"], "지하철 노조 내일 파업 예고")
        # 다른 분야 한 줄: 조심할 기사도 고르되 AI가 쓴 차분한 한 줄만 쓰고, 원문 제목으로 대신하지 않는다 (2026-11-19)
        cands = {"society": [{"title": "[속보] 20대 여성 피해자 흉기 난동 피의자 검거"}]}
        out = validate_other_lines({"lines": [{"category": "society", "no": 1, "hookLine": "", "sensitive": True}]}, cands)
        self.assertEqual(out, [])   # 차분한 한 줄이 비면 그 줄을 버림 (원문 제목 대체 없음)

    def test_repick_overused_and_title_like(self):
        # 자주 쓴 패턴·제목 같은 줄·제목체 끝맺음이면 문제 없는 다른 후보로 (2026-12-07)
        cands = ["지하철 노조 내일 파업 예고", "내일 출근길 걸어가야 할지도", "파업하는 진짜 이유"]
        for bad in ("지하철 노조 내일 파업 예고", "지하철 노조가 파업하는 이유", "지하철 노조 파업 확정",
                    "내 월급은 왜 이럴까", "수출 역대급인데 굶는 중", "노조, 내일 멈춘대", "미친 출근길 예약"):
            with self.subTest(bad=bad):
                out, w = validate_article(self.good(hookLine=bad, hookCandidates=cands), [])
                self.assertEqual(out["hookLine"], "내일 출근길 걸어가야 할지도")
                self.assertTrue(any(x.startswith("HOOK_REPICK") for x in w))
        # 후보가 모두 문제면 그대로 둔다
        out, w = validate_article(self.good(hookLine="파업하는 이유", hookCandidates=["파업하는 사연"]), [])
        self.assertEqual(out["hookLine"], "파업하는 이유")
        # 괜찮은 한 줄은 그대로, '국내 대출'은 '내 대출'이 아님
        out, w = validate_article(self.good(hookLine="국내 대출 막히는 중", hookCandidates=cands), [])
        self.assertEqual(out["hookLine"], "국내 대출 막히는 중")

    def test_question_limit(self):
        cands = ["내일 지하철 멈춘다고?", "내일 출근길 걸어가야 할지도"]
        out, _ = validate_article(self.good(hookLine="내일 지하철 멈춘다고?", hookCandidates=cands), [])
        self.assertEqual(out["hookLine"], "내일 지하철 멈춘다고?")
        out, _ = validate_article(self.good(hookLine="내일 지하철 멈춘다고?", hookCandidates=cands), [],
                                  allow_question=False)
        self.assertEqual(out["hookLine"], "내일 출근길 걸어가야 할지도")
        self.assertTrue(is_question("이거 실화일까"))
        self.assertFalse(is_question("내일 패딩 꺼내야 함ㅋㅋ"))

    def test_tasks_question_tally(self):
        # 한 회차에서 묻는 한 줄은 열 번에 한 번 꼴: 첫 질문은 허용, 바로 다음은 다른 후보로
        good = self.good(hookLine="내일 지하철 멈춘다고?", hookCandidates=["내일 지하철 멈춘다고?", "내일 출근길 걸어가야 할지도"])
        class Fake:
            def generate_json(self, *a, **k):
                return dict(good)
        t = Tasks(Fake())
        a, _ = t.write_article([{"press": "p", "title": "t", "text": ""}])
        b, _ = t.write_article([{"press": "p", "title": "t", "text": ""}])
        self.assertEqual(a["hookLine"], "내일 지하철 멈춘다고?")
        self.assertEqual(b["hookLine"], "내일 출근길 걸어가야 할지도")

    def test_calm_line_rules(self):
        # 2026-12-07 실행에서 나온 차분하지 않은 줄들
        self.assertIsNotNone(calm_hook_issue("NASA 로버 바퀴가 중고 장터에 헐값으로 등장함"))
        self.assertIsNotNone(calm_hook_issue("공무원 정보 1만 명 털림"))
        self.assertIsNotNone(calm_hook_issue("NASA 로버 바퀴를 2,000달러에 올린 사람의 최후"))
        self.assertIsNotNone(calm_hook_issue("킬러 위성이 나타났습니다", ["crime", "unverified"]))
        self.assertIsNone(calm_hook_issue("중국 위성 우주 무기 시험 의혹", ["crime", "unverified"]))
        self.assertIsNone(calm_hook_issue("NASA 로버 바퀴 훔쳐 판 20대 체포"))
        self.assertIsNone(calm_hook_issue("세종 흉기살해 피의자 계획범행 정황 확인"))
        self.assertIsNone(calm_hook_issue("경찰, 화재 원인 수사 중"))

    def test_clean_title_fallback(self):
        self.assertEqual(clean_title("[단독]“역경 속에도 치이카와는 꿋꿋”"), "역경 속에도 치이카와는 꿋꿋")
        self.assertEqual(clean_title("【속보】 '정년 65세' 법안 통과"), "정년 65세 법안 통과")
        cands = {"culture": [{"title": "[단독]“역경 속에도 치이카와는 꿋꿋”"}]}
        out = validate_other_lines({"lines": [{"category": "culture", "no": 1, "hookLine": ""}]}, cands)
        self.assertEqual(out[0]["hookLine"], "역경 속에도 치이카와는 꿋꿋")

    def test_sensitive_flag(self):
        # 조심할 기사 표시: true 일 때만 True, 빠지거나 문자열이면 False
        out, _ = validate_article(self.good(sensitive=True), [])
        self.assertTrue(out["sensitive"])
        out, _ = validate_article(self.good(), [])
        self.assertFalse(out["sensitive"])
        out, _ = validate_article(self.good(sensitive="true"), [])
        self.assertFalse(out["sensitive"])

    def test_words_not_list_ok(self):
        out, _ = validate_article(self.good(words="없음"), [])
        self.assertEqual(out["words"], [])


class TestValidatePickGroupsNotify(unittest.TestCase):
    def test_pick(self):
        self.assertEqual(validate_pick({"picked": [3, "1", 3, 9, 2, 4]}, 5), [2, 0, 1])
        # 정치 기사는 한 회차 최대 1개 (2026-11-19, 전에는 huge 아니면 모두 뺐음)
        self.assertEqual(validate_pick({"picked": [1, 2, 3], "politics": [1, 3]}, 5), [0, 1])
        self.assertEqual(validate_pick({"picked": [1, 2], "politics": [1], "huge": [1]}, 5), [0, 1])
        self.assertEqual(validate_pick({"picked": [1, 2], "politics": [1, 2]}, 5), [0])
        # 오늘 앞 회차에 정치 기사가 있었으면(politics_ok=False) 정치는 0개, 모두 빠지면 정치 아닌 후보 위에서 1개
        self.assertEqual(validate_pick({"picked": [1, 2], "politics": [1, 2]}, 5, politics_ok=False), [2])

    def test_pick_empty_fails(self):
        with self.assertRaises(AiError):
            validate_pick({"picked": []}, 5)
        with self.assertRaises(AiError):
            validate_pick({"picked": [0, 6]}, 5)

    def test_groups(self):
        resp = {"groups": [{"topic": "A", "items": [1, 2, 3, 4, 5, 6, 7]},
                           {"topic": "빈", "items": [99]},
                           {"topic": "B", "items": [2, 8]}],
                "picked": [3, 1, 2]}
        groups, topics, picked = validate_groups(resp, 10)
        self.assertEqual(groups, [[0, 1, 2, 3, 4], [7]])   # 5개 제한, 중복(2) 제거, 빈 묶음 제거
        self.assertEqual(topics, ["A", "B"])
        self.assertEqual(picked, [1, 0])                    # 순번 3 -> 위치 1, 순번 2(빈 묶음)는 버림

    def test_groups_pick_missing(self):
        _, _, picked = validate_groups({"groups": [{"items": [1]}]}, 3)
        self.assertIsNone(picked)

    def test_groups_invalid(self):
        with self.assertRaises(AiError):
            validate_groups({"groups": "x"}, 3)

    def test_notify(self):
        self.assertEqual(validate_notify({"picked": 2}, 3), 1)
        with self.assertRaises(AiError):
            validate_notify({"picked": 4}, 3)
        with self.assertRaises(AiError):
            validate_notify({"picked": True}, 3)

    def test_other_lines(self):
        cands = {"sports": [{"title": "야구 끝내기"}], "life": [{"title": "a"}, {"title": "b"}]}
        resp = {"lines": [{"category": "sports", "no": 1, "hookLine": ""},
                          {"category": "life", "no": 2, "hookLine": "오늘 밤 " + "길게" * 30},
                          {"category": "life", "no": 1, "hookLine": "중복 분야"},
                          {"category": "politics", "no": 1, "hookLine": "입력에 없는 분야"}]}
        out = validate_other_lines(resp, cands)
        self.assertEqual([o["category"] for o in out], ["sports", "life"])   # 큰 분야 코드표 순서
        self.assertEqual(out[0]["hookLine"], "야구 끝내기")
        self.assertTrue(out[1]["hookLine"].endswith("…"))
        self.assertEqual([o["sensitive"] for o in out], [False, False])

    def test_other_lines_sensitive(self):
        # 조심할 기사도 다시 고른다 (2026-11-19): AI가 쓴 차분한 한 줄을 그대로, 뱃지와 함께
        cands = {"society": [{"title": "[단독] 30대 여성 숨진 공장 화재"}]}
        resp = {"lines": [{"category": "society", "no": 1, "hookLine": "공장 화재로 2명 부상", "sensitive": True,
                           "badges": ["crime"], "trendUsed": "가을 단풍"}]}
        out = validate_other_lines(resp, cands, ["가을 단풍"])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["hookLine"], "공장 화재로 2명 부상")   # 원문 제목이 아님
        self.assertTrue(out[0]["sensitive"])
        self.assertEqual(out[0]["badges"], ["crime"])
        self.assertEqual(out[0]["trendUsed"], "")                       # 조심할 기사에는 키워드를 엮지 않음
        # 금지 규칙 위반(물음표·느낌표·금지어)이면 그 줄을 버림 — 원문 제목으로 대신하지 않음
        for bad in ("공장 화재, 왜 났을까?", "공장 화재 2명 부상!", "공장 화재 실화"):
            with self.subTest(bad=bad):
                r = {"lines": [{"category": "society", "no": 1, "hookLine": bad, "sensitive": True}]}
                self.assertEqual(validate_other_lines(r, cands), [])
        # crime 뱃지가 있으면 sensitive 가 false 여도 조심할 기사로 맞춤
        r = {"lines": [{"category": "society", "no": 1, "hookLine": "공장 화재로 2명 부상", "sensitive": False,
                        "badges": ["crime"]}]}
        self.assertTrue(validate_other_lines(r, cands)[0]["sensitive"])


class TestTasksRetry(unittest.TestCase):
    def test_write_article_retry_once_then_success(self):
        fake = FakeClient(["JSON 아님", {"title": "t", "body": BODY_OK, "conclusion": "c",
                                         "words": [], "hookLine": "h"}])
        t = Tasks(fake)
        out, _ = t.write_article([{"press": "p", "title": "t", "text": ""}])
        self.assertEqual(fake.calls, 2)
        self.assertEqual(out["hookLine"], "h")

    def test_write_article_two_failures_skip(self):
        fake = FakeClient([AiError("429"), {"title": "", "body": "", "conclusion": ""}])
        with self.assertRaises(AiError):
            Tasks(fake).write_article([{"press": "p", "title": "t", "text": ""}])
        self.assertEqual(fake.calls, 2)


class TestFillMinPicks(unittest.TestCase):
    """관심 분야·추천 뉴스 최소 2개 (03 v1.9)."""

    def test_fill(self):
        from ai_tasks import fill_min_picks
        groups = [[0], [1, 2, 3], [4, 5], [6]]
        self.assertEqual(fill_min_picks(groups, [0]), [0, 1])        # 기사 많은 묶음부터 채움
        self.assertEqual(fill_min_picks(groups, [2, 1]), [2, 1])     # 이미 2개면 그대로
        self.assertEqual(fill_min_picks([[0, 1]], [0]), [0])         # 묶음이 1개뿐이면 있는 만큼


class TestPromptsAndKey(unittest.TestCase):
    def test_examples_loaded(self):
        # 사용자가 쓴 예시 제목 (FR-03-1, 15개 목표 - 작성 중). '#' 근거 줄은 읽지 않는다
        ex = load_hook_examples()
        self.assertTrue(1 <= len(ex) <= 20)
        self.assertFalse(any(e.startswith("#") for e in ex))
        self.assertFalse(any("http" in e for e in ex))

    def test_placeholder_filled(self):
        for task in PROMPT_FILES:
            p = load_prompt(task)
            self.assertNotIn("{{", p)
        self.assertIn("- 소리 안 나는 방귀 뀌는 방법(진짜로)", load_prompt("T3"))
        # 사용자 말투 규칙 파일이 T3·T4에 들어가고, 자리 표시가 남지 않는다
        for task in ("T3", "T4"):
            p = load_prompt(task)
            self.assertIn("큰따옴표", p)
            self.assertNotIn("{{HOOK_RULES}}", p)

    def test_busy_detect(self):
        # 503·429 이면 다음 호출 전 AI_BUSY_WAIT_SEC 만큼 쉰다
        from ai_client import _is_busy
        self.assertTrue(_is_busy(Exception("ServerError: 503 UNAVAILABLE.")))
        self.assertTrue(_is_busy(Exception("429 RESOURCE_EXHAUSTED")))
        self.assertFalse(_is_busy(Exception("400 INVALID_ARGUMENT")))

    def test_no_key_message(self):
        import os
        saved = os.environ.pop("GEMINI_API_KEY", None)
        try:
            self.assertFalse(AiClient.has_key())
            with self.assertRaises(AiKeyMissing) as cm:
                AiClient().generate_json("s", {})
            self.assertIn("aistudio.google.com/apikey", str(cm.exception))
        finally:
            if saved is not None:
                os.environ["GEMINI_API_KEY"] = saved


class TestDocMatchesPromptFiles(unittest.TestCase):
    """07_API명세서.md 에 실린 지시문 전문이 prompts/ 파일과 글자 하나까지 같은지 확인."""

    def test_doc_blocks_equal_files(self):
        doc = (config.BASE_DIR.parent / "docs" / "design" / "07_API명세서.md").read_text(encoding="utf-8")
        names = list(PROMPT_FILES.values()) + ["hook_examples.txt", "hook_rules.txt", "trends.txt"]
        for name in names:
            m = re.search(r"<!-- prompt-file: " + re.escape(name) + r" -->\n```text\n(.*?)```\n", doc, re.S)
            self.assertIsNotNone(m, f"문서에 {name} 전문 블록이 없음")
            file_text = (config.PROMPTS_DIR / name).read_text(encoding="utf-8")
            self.assertEqual(m.group(1), file_text, f"{name} 내용이 문서와 다름")


if __name__ == "__main__":
    unittest.main()


class TestTrends(unittest.TestCase):
    """요즘 화제 키워드 (FR-03-4): 구글 트렌드 RSS 읽기, 직접 적은 파일, 합치기."""

    RSS = ("<?xml version='1.0' encoding='UTF-8'?>"
           "<rss xmlns:ht='https://trends.google.com/trending/rss' version='2.0'><channel>"
           "<item><title>가을 단풍</title><ht:news_item><ht:news_item_title>단풍 절정</ht:news_item_title>"
           "</ht:news_item><ht:news_item><ht:news_item_title>등산객 몰려</ht:news_item_title></ht:news_item>"
           "<ht:news_item><ht:news_item_title>세 번째</ht:news_item_title></ht:news_item></item>"
           "<item><title> </title></item>"
           "</channel></rss>").encode("utf-8")

    def test_fetch_google_trends(self):
        import trends
        from unittest import mock
        resp = mock.Mock(content=self.RSS, raise_for_status=lambda: None)
        with mock.patch("collect.requests.get", return_value=resp):   # 받기는 collect.get_with_retry 가 맡음
            out = trends.fetch_google_trends()
        self.assertEqual(out, [{"keyword": "가을 단풍", "about": ["단풍 절정", "등산객 몰려"], "from": "google"}])

    def test_user_file_and_merge(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        import trends
        d = Path(tempfile.mkdtemp())
        (d / config.TRENDS_FILE).write_text("# 메모\n\n한정선 | 요즘 화제인 사람\n밈만 적음\n", encoding="utf-8")
        with mock.patch.object(config, "PROMPTS_DIR", d):
            user = trends.load_user_trends()
        self.assertEqual(user, [{"keyword": "한정선", "about": ["요즘 화제인 사람"], "from": "user"},
                                {"keyword": "밈만 적음", "about": [], "from": "user"}])
        merged = trends.merge_trends(user, [{"keyword": "한정선", "about": [], "from": "google"},
                                            {"keyword": "가을", "about": [], "from": "google"}])
        self.assertEqual([(t["keyword"], t["from"]) for t in merged],
                         [("한정선", "user"), ("밈만 적음", "user"), ("가을", "google")])
