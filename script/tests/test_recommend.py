"""추천 뉴스(FR-01-6) + 다른 분야 한 줄(FR-01-9, 기본으로 켜짐) 시험 - 인터넷·키 없이 가짜 부품으로.

실행 (script 폴더에서): .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402
import main  # noqa: E402
import settings_store as ss  # noqa: E402
import test_flow  # noqa: E402  (가짜 부품 재사용)
from ai_client import AiError  # noqa: E402
from collect import KST, RawArticle  # noqa: E402
from test_flow import MARK  # noqa: E402
from test_store import NAVER, VALID, FakeClient  # noqa: E402

# VALID = 1순위 it / 깊은 분야 it_ai / 2순위 sports
SPORTS_KWS = [kws[0] for _n, kws in config.CATEGORIES["sports"]["deep"].values()]   # 축구·프로야구·농구·올림픽
# 다중 사용자 (2026-11-27): 큰 분야 모두 1줄씩 만들고 앱이 각자 1·2순위 줄을 숨김 -> 정치만 뺌 (03 FR-01-9 v2.1)
OTHER_CATS = [c for c in config.CATEGORIES if c not in config.OTHER_LINES_SKIP]


def arts(prefix: str, n: int, hours: int = 1) -> list[RawArticle]:
    now = datetime.now(KST)
    return [RawArticle(f"{prefix} 기사{j}", f"https://press.example/{prefix}/{j}", "original",
                       press="press.example", published_at=now - timedelta(hours=hours),
                       summary=f"{prefix} 요약{j}") for j in range(1, n + 1)]


class FakeAi:
    """작업별 가짜 답. fail 에 작업 이름(T2-interest/T2-recommend/T4)을 넣으면 그 호출이 실패한다."""

    def __init__(self, fail=(), t4_crash=False):
        self.fail = set(fail)
        self.t4_crash = t4_crash
        self.t2_inputs: dict[str, dict] = {}
        self.t4_input = None

    def __call__(self, client, system, user_input, retries=None):
        if "field" in user_input:                       # T2 묶기 + 고르기
            client.calls += 1
            page = "interest" if user_input["field"] == "IT·컴퓨터" else "recommend"
            self.t2_inputs[page] = user_input
            if f"T2-{page}" in self.fail:
                raise AiError("가짜 실패")
            n = len(user_input["articles"])
            return {"groups": [{"topic": f"{page} 묶음1", "items": [1, 2]},
                               {"topic": f"{page} 묶음2", "items": [3]},
                               {"topic": f"{page} 묶음3", "items": list(range(4, n + 1))}],
                    "picked": [1, 2]}
        if "categories" in user_input:                  # T4 다른 분야 한 줄
            client.calls += 1
            self.t4_input = user_input
            if self.t4_crash:
                raise RuntimeError("예상 못 한 오류")
            if "T4" in self.fail:
                return {"lines": "목록 아님"}
            return {"lines": [{"category": c["category"], "no": 1, "hookLine": f"{c['name']} 소식 왔어"}
                              for c in user_input["categories"]]}
        return test_flow.fake_ai(client, system, user_input, retries)   # T1·T3·T5


class TestRecommendFlow(unittest.TestCase):
    def run_main(self, argv=(), settings=VALID, ai=None, collect=None, search=None):
        ai = ai or FakeAi()
        seen_collect: list[list[str]] = []
        seen_search: list[str] = []

        def default_collect(kws):
            return arts(kws[0], 20), False

        def fake_collect(kws):
            seen_collect.append(list(kws))
            return (collect or default_collect)(kws)

        def fake_search(kw, display=None):
            seen_search.append(kw)
            return search(kw) if search else arts("other-" + kw, 3)

        def gen(client, system, user_input, retries=None):
            return ai(client, system, user_input, retries)

        tmp = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {ss.ENV_KEY: '{"type": "service_account"}',
                                          "VAPID_PRIVATE_KEY": "", "VAPID_SUBJECT": ""}), \
             mock.patch.object(ss, "connect", lambda: FakeClient(settings=settings)), \
             mock.patch.object(config, "OUTPUT_DIR", Path(tmp)), \
             mock.patch.object(main, "fetch_google_top", test_flow.fake_groups), \
             mock.patch.object(main, "fetch_google_trends", test_flow.fake_trends), \
             mock.patch.object(main, "load_user_trends", lambda: []), \
             mock.patch.object(main, "decode", lambda u: (u.replace("news.google.com/rss/articles", "press.example"), True)), \
             mock.patch.object(main, "extract_text", lambda u: (MARK * 40, "ok")), \
             mock.patch.object(main, "naver_keys", lambda: NAVER), \
             mock.patch.object(main, "collect_naver", fake_collect), \
             mock.patch.object(main, "naver_search", fake_search), \
             mock.patch.object(main.AiClient, "has_key", staticmethod(lambda: True)), \
             mock.patch.object(main.AiClient, "generate_json", gen), \
             mock.patch("builtins.print"):
            code = main.main(list(argv))
        files = sorted(Path(tmp).glob("run_*.json"))
        doc = json.loads(files[-1].read_text(encoding="utf-8"))
        codes = [w["code"] for w in doc["run"]["warnings"]]
        return code, doc, codes, seen_collect, seen_search, ai

    def test_recommend_page_produced(self):
        code, doc, codes, seen_collect, _s, ai = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(doc["run"]["status"], "success")
        rid = doc["run"]["runId"]
        rec = [a for a in doc["edition"]["articles"] if a["page"] == "recommend"]
        self.assertEqual([a["articleId"] for a in rec], [f"{rid}_recommend_1", f"{rid}_recommend_2"])
        self.assertEqual(doc["run"]["pageResults"]["recommend"], {"result": "new", "count": 2})
        self.assertEqual(doc["run"]["pageResults"]["interest"], {"result": "new", "count": 2})
        # 페이지 순서: 오늘의 화제 -> 관심 분야 -> 추천 뉴스
        pages = [a["page"] for a in doc["edition"]["articles"]]
        self.assertEqual(pages, sorted(pages, key=["today", "interest", "recommend"].index))
        # 추천 뉴스는 2순위 큰 분야 이름으로 묶기(T2)
        self.assertEqual(ai.t2_inputs["recommend"]["field"], "스포츠")
        self.assertNotIn(MARK.strip(), json.dumps(doc, ensure_ascii=False))

    def test_recommend_balanced_per_deep_keyword(self):
        _c, _d, _codes, seen_collect, _s, ai = self.run_main()
        self.assertEqual(seen_collect[1:], [[k] for k in SPORTS_KWS])   # 깊은 분야마다 대표 키워드 1개씩
        titles = [a["title"] for a in ai.t2_inputs["recommend"]["articles"]]
        per = main.NAVER_AI_ITEMS_MAX // len(SPORTS_KWS)
        for kw in SPORTS_KWS:                                             # 깊은 분야마다 같은 수
            self.assertEqual(sum(t.startswith(kw + " ") for t in titles), per)
        self.assertEqual([t.split(" ")[0] for t in titles[:4]], SPORTS_KWS)   # 번갈아 섞임

    def test_no_categories_skips_recommend_and_other_lines(self):
        code, doc, codes, seen_collect, seen_search, ai = self.run_main(settings=None)
        self.assertEqual(code, 0)
        self.assertIn("NO_SETTINGS", codes)
        self.assertEqual((seen_collect, seen_search), ([], [config.WEATHER_QUERY]))   # 날씨는 분야와 상관없이 (FR-01-10)
        self.assertEqual(doc["run"]["pageResults"]["recommend"]["result"], "empty")
        self.assertEqual(doc["edition"]["otherLines"], [])
        self.assertEqual(ai.t2_inputs, {})
        self.assertIsNone(ai.t4_input)

    def test_other_lines_on_by_default(self):
        code, doc, codes, _c, seen_search, ai = self.run_main()
        self.assertEqual(code, 0)
        self.assertEqual(seen_search, [config.first_keyword_of_category(c) for c in OTHER_CATS]
                         + [config.WEATHER_QUERY])                         # 마지막은 날씨 검색 (FR-01-10)
        lines = doc["edition"]["otherLines"]
        self.assertEqual([o["category"] for o in lines], OTHER_CATS)    # 정치만 빠짐
        self.assertEqual(doc["run"]["otherLinesCount"], len(OTHER_CATS))
        self.assertNotIn("OTHER_LINES_HIDDEN", codes)

    def test_old_other_lines_flag_still_accepted(self):
        code, doc, _codes, _c, _s, _ai = self.run_main(argv=["--other-lines"])
        self.assertEqual(code, 0)
        self.assertEqual(len(doc["edition"]["otherLines"]), len(OTHER_CATS))

    def test_no_other_lines_flag(self):
        code, doc, codes, _c, seen_search, ai = self.run_main(argv=["--no-other-lines"])
        self.assertEqual(code, 0)
        self.assertEqual(seen_search, [config.WEATHER_QUERY])               # 날씨 검색만
        self.assertIsNone(ai.t4_input)
        self.assertEqual(doc["edition"]["otherLines"], [])
        self.assertEqual(doc["run"]["status"], "success")

    def test_recommend_ai_failure_falls_back(self):
        code, doc, codes, _c, _s, _ai = self.run_main(ai=FakeAi(fail={"T2-recommend"}))
        self.assertEqual(code, 0)
        self.assertIn("GROUP_FALLBACK", codes)
        self.assertIn("PICK_FALLBACK", codes)
        rec = [a for a in doc["edition"]["articles"] if a["page"] == "recommend"]
        self.assertEqual(len(rec), 3)                                    # 최신순 1개씩 위에서 3개
        self.assertEqual(doc["run"]["status"], "success")

    def test_recommend_search_failure_skips_page_only(self):
        def collect(kws):
            if kws[0] in SPORTS_KWS:
                raise RuntimeError("네이버 API 오류 HTTP 500")
            return arts(kws[0], 20), False
        code, doc, codes, _c, _s, _ai = self.run_main(collect=collect)
        self.assertEqual(code, 0)
        self.assertIn("PAGE_SKIPPED", codes)
        self.assertEqual(doc["run"]["status"], "partial")
        self.assertEqual(doc["run"]["pageResults"]["recommend"]["result"], "empty")
        self.assertEqual(doc["run"]["pageResults"]["interest"]["count"], 2)

    def test_recommend_widened_warns(self):
        def collect(kws):
            return arts(kws[0], 20, hours=30), kws[0] in SPORTS_KWS
        _code, doc, codes, _c, _s, _ai = self.run_main(collect=collect)
        details = [w["detail"] for w in doc["run"]["warnings"] if w["code"] == "WINDOW_48H"]
        self.assertEqual(details, ["recommend"])

    def test_other_lines_failures_hide_but_succeed(self):
        for name, kw in (("bad_shape", {"ai": FakeAi(fail={"T4"})}),
                         ("crash", {"ai": FakeAi(t4_crash=True)})):
            with self.subTest(name):
                code, doc, codes, _c, _s, _ai = self.run_main(**kw)
                self.assertEqual(code, 0)
                self.assertIn("OTHER_LINES_HIDDEN", codes)
                self.assertEqual(doc["edition"]["otherLines"], [])
                self.assertEqual(doc["run"]["status"], "success")

    def test_other_lines_search_all_fail_no_ai_call(self):
        def search(kw):
            raise RuntimeError("네이버 API 오류 HTTP 429")
        code, doc, codes, _c, _s, ai = self.run_main(search=search)
        self.assertEqual(code, 0)
        self.assertIn("OTHER_LINES_HIDDEN", codes)
        self.assertIsNone(ai.t4_input)                                   # 기사가 없으면 AI 호출 안 함
        self.assertEqual(doc["edition"]["otherLines"], [])


class TestCollectRecommend(unittest.TestCase):
    def test_equal_count_exclude_and_interleave(self):
        def collect(kws):
            n = 3 if kws[0] == "농구" else 20          # 한 깊은 분야는 기사가 적음
            return arts(kws[0], n), kws[0] == "올림픽"
        with mock.patch.object(main, "collect_naver", collect):
            items, widened = main.collect_recommend("sports", {"https://press.example/축구/1"})
        self.assertTrue(widened)
        urls = [a.url for a in items]
        self.assertNotIn("https://press.example/축구/1", urls)            # 이미 고른 기사 뺌
        self.assertEqual(len(urls), len(set(urls)))
        per = main.NAVER_AI_ITEMS_MAX // 4
        counts = {k: sum(a.title.startswith(k + " ") for a in items) for k in SPORTS_KWS}
        self.assertEqual(counts, {"축구": per, "프로야구": per, "농구": 3, "올림픽": per})
        self.assertEqual([a.title.split(" ")[0] for a in items[:4]], SPORTS_KWS)


if __name__ == "__main__":
    unittest.main()
