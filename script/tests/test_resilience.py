"""일시 오류 버티기 시험 (2026-11-29) - RSS 다시 받기 + AI 혼잡 늦은 재시도.

근거: 11-26·11-29 11:30 회차 RSS HTTPError 로 오늘의 화제 0개, 11-24 06:30 회차 Gemini 503 으로 페이지 0개.
인터넷·키 없이, 기다리지 않고 (requests.get·time.sleep 을 가짜로 바꿈).
실행 (script 폴더에서): .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import collect  # noqa: E402
import config  # noqa: E402
import main  # noqa: E402
import test_flow  # noqa: E402
from ai_client import AiError  # noqa: E402
from collect import Group, RawArticle  # noqa: E402

RSS_OK = ("<?xml version='1.0' encoding='UTF-8'?><rss version='2.0'><channel>"
          "<item><title>사건1 - 언론1</title><link>https://news.google.com/rss/articles/a1</link>"
          "<source url='https://p.example'>언론1</source><description>요약</description></item>"
          "</channel></rss>").encode("utf-8")


def http_resp(status: int, content: bytes = b""):
    r = mock.Mock(status_code=status, content=content)
    if status >= 400:
        r.raise_for_status.side_effect = requests.HTTPError(f"{status} Error", response=r)
    else:
        r.raise_for_status.return_value = None
    return r


class TestRssRetry(unittest.TestCase):
    def test_retry_succeeds_on_second_try(self):
        with mock.patch.object(collect.requests, "get", side_effect=[http_resp(503), http_resp(200, RSS_OK)]) as get, \
             mock.patch.object(collect.time, "sleep") as sleep, mock.patch("builtins.print"):
            groups = collect.fetch_google_top()
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once_with(config.RSS_RETRY_WAITS_SEC[0])
        self.assertEqual([g.topic for g in groups], ["사건1"])

    def test_empty_feed_is_retried(self):
        empty = b"<?xml version='1.0'?><rss version='2.0'><channel></channel></rss>"
        with mock.patch.object(collect.requests, "get", side_effect=[http_resp(200, empty), http_resp(200, RSS_OK)]), \
             mock.patch.object(collect.time, "sleep"), mock.patch("builtins.print"):
            self.assertEqual(len(collect.fetch_google_top()), 1)

    def test_gives_up_after_three_with_status(self):
        with mock.patch.object(collect.requests, "get", side_effect=[http_resp(503), requests.ConnectionError("x"),
                                                                   http_resp(503)]) as get, \
             mock.patch.object(collect.time, "sleep") as sleep, mock.patch("builtins.print"):
            with self.assertRaises(collect.FetchError) as cm:
                collect.fetch_google_top()
        self.assertEqual(get.call_count, 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], list(config.RSS_RETRY_WAITS_SEC))
        self.assertEqual(str(cm.exception), "HTTPError 503 (3번 시도)")

    def test_main_warning_has_status(self):
        def broken(limit=5):
            raise collect.FetchError("HTTPError 503 (3번 시도)")
        doc, _ = run_main(test_flow.fake_ai, top=broken)
        self.assertIn({"code": "PAGE_SKIPPED", "detail": "today: RSS 오류 HTTPError 503 (3번 시도)"},
                      doc["run"]["warnings"])


def run_main(fake_ai, top=test_flow.fake_groups):
    """test_flow 와 같은 가짜 부품으로 main 실행. 늦은 재시도의 쉬기는 가짜 sleep 으로 (기다리지 않음)."""
    tmp = tempfile.mkdtemp()
    with mock.patch.object(config, "OUTPUT_DIR", Path(tmp)), \
         mock.patch.object(main, "fetch_google_top", top), \
         mock.patch.object(main, "fetch_google_trends", test_flow.fake_trends), \
         mock.patch.object(main, "load_user_trends", lambda: []), \
         mock.patch.object(main, "decode", lambda u: (u.replace("news.google.com/rss/articles", "press.example"), True)), \
         mock.patch.object(main, "extract_text", lambda u: (test_flow.MARK * 40, "ok")), \
         mock.patch.object(main, "naver_keys", lambda: None), \
         mock.patch.object(main.AiClient, "has_key", staticmethod(lambda: True)), \
         mock.patch.object(main.AiClient, "generate_json", fake_ai), \
         mock.patch.object(main.time, "sleep") as sleep, \
         mock.patch("builtins.print"):
        main.main(["--no-firestore"])
    files = sorted(Path(tmp).glob("run_*.json"))
    return json.loads(files[-1].read_text(encoding="utf-8")), sleep


def t3_fails(first_n: int, err: str = "ServerError: 503 UNAVAILABLE. high demand"):
    """T3(종합 기사) 호출 중 앞 first_n 번은 err 로 실패하는 가짜 AI. 나머지는 test_flow.fake_ai 그대로."""
    state = {"n": 0}

    def fake(self, system, user_input, retries=None):
        if "기자다" in system and "날씨 담당" not in system:
            state["n"] += 1
            if state["n"] <= first_n:
                self.calls += 1
                raise AiError(err)
        return test_flow.fake_ai(self, system, user_input, retries)
    return fake


def codes(doc):
    return [w["code"] for w in doc["run"]["warnings"]]


class TestLateAiRetry(unittest.TestCase):
    def test_late_retry_fills_empty_page(self):
        # 고른 묶음 2개 x 2번 = 처음 4번 모두 503 -> 오늘의 화제 0개 -> 90초 쉬고 다시 -> 2개 채움
        doc, sleep = run_main(t3_fails(4))
        sleep.assert_any_call(config.AI_LATE_RETRY_WAIT_SEC)
        ed = doc["edition"]
        self.assertEqual([a["order"] for a in ed["articles"]], [1, 2])
        self.assertEqual([a["title"] for a in ed["articles"]], ["정리: 사건2 기사1", "정리: 사건1 기사1"])  # T1 순서 그대로
        self.assertEqual(doc["run"]["pageResults"]["today"], {"result": "new", "count": 2})
        late = [w["detail"] for w in doc["run"]["warnings"] if w["code"] == "AI_LATE_RETRY"]
        self.assertEqual(late[0], f"2묶음 (today) - {config.AI_LATE_RETRY_WAIT_SEC}초 쉬고 다시 시도")
        self.assertEqual(late[1:], ["today #1: 성공", "today #2: 성공"])
        self.assertNotIn("AI_GROUP_SKIPPED", codes(doc))
        self.assertEqual(doc["run"]["status"], "success")

    def test_no_late_retry_when_page_has_article(self):
        # 첫 묶음만 2번 503, 둘째 묶음은 성공 -> 페이지에 기사 1개 있으므로 늦은 재시도 안 함
        doc, sleep = run_main(t3_fails(2))
        self.assertNotIn("AI_LATE_RETRY", codes(doc))
        self.assertNotIn(mock.call(config.AI_LATE_RETRY_WAIT_SEC), sleep.call_args_list)
        self.assertEqual(len(doc["edition"]["articles"]), 1)
        self.assertIn("AI_GROUP_SKIPPED", codes(doc))
        self.assertEqual(doc["run"]["status"], "partial")

    def test_non_busy_error_not_retried_late(self):
        doc, sleep = run_main(t3_fails(99, "JSON 아님: Expecting value"))
        self.assertNotIn("AI_LATE_RETRY", codes(doc))
        self.assertNotIn(mock.call(config.AI_LATE_RETRY_WAIT_SEC), sleep.call_args_list)
        self.assertEqual(codes(doc).count("AI_GROUP_SKIPPED"), 2)
        self.assertIsNone(doc["edition"])

    def test_late_retry_gives_up_while_still_busy(self):
        # 혼잡이 안 끝나면: 늦은 재시도 묶음 2개 모두 실패 -> 기사 없음, 묶음당 2번 x 2묶음만 더 부름
        doc, _ = run_main(t3_fails(99))
        self.assertIsNone(doc["edition"])
        self.assertEqual(codes(doc).count("AI_LATE_RETRY"), 1)
        self.assertEqual(codes(doc).count("AI_GROUP_SKIPPED"), 2)
        self.assertEqual(doc["run"]["aiCalls"], 1 + 4 + 4)   # T1 + T3 처음 4번 + 늦은 재시도 4번

    def test_pick_late_retry_spreads_fields_and_caps(self):
        def g(page, deep):
            return Group(page=page, topic=deep, articles=[RawArticle("t", "u", "naver")], deep=deep)
        d = [(g("interest", "a"), "e1"), (g("interest", "a"), "e2"), (g("interest", "a"), "e3"),
             (g("interest", "b"), "e4"), (g("recommend", "c"), "e5"), (g("today", ""), "e6")]
        retry, left = main.pick_late_retry(d, {"today": 1, "interest": 0, "recommend": 0})
        self.assertEqual([e for _, e in retry], ["e1", "e4", "e2", "e5"])   # 분야마다 돌아가며, 페이지당 3개
        self.assertEqual([e for _, e in left], ["e3", "e6"])                # 상한 밖 + 기사 있는 페이지


if __name__ == "__main__":
    unittest.main()
