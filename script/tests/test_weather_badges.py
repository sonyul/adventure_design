"""날씨(FR-01-10)·주의 뱃지(FR-02-9)·오늘의 화제 정치 하루 1개(FR-01-4) 시험 - 인터넷·키 없이 가짜 부품으로.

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
from ai_tasks import Tasks, add_badge, clean_badges, validate_article, validate_weather  # noqa: E402
from collect import KST, RawArticle  # noqa: E402
from test_ai_tasks import BODY_OK, FakeClient as FakeAiClient  # noqa: E402
from test_flow import MARK, WEATHER_BODY  # noqa: E402
from test_store import NAVER, FakeClient  # noqa: E402

WEATHER_OK = {"sky": "rain", "line": "오후부터 전국에 비", "title": "오늘 날씨: 오후부터 비 소식",
              "body": WEATHER_BODY, "used": [1, 2]}


def weather_arts(n: int, scheme: str = "https") -> list[dict]:
    return [{"press": f"언론{i}", "title": f"날씨 기사 {i}", "url": f"{scheme}://press.example/w/{i}",
             "text": "전혀 다른 원문 내용이에요."} for i in range(1, n + 1)]


class TestBadges(unittest.TestCase):
    def test_clean_badges(self):
        # 허용값만, 중복 없이, 정해진 순서(crime·politics·sensational·unverified), 목록이 아니면 []
        self.assertEqual(clean_badges(["unverified", "POLITICS", "편향", "crime", "crime", 3, None]),
                         ["crime", "politics", "unverified"])
        self.assertEqual(clean_badges("crime"), [])
        self.assertEqual(clean_badges(None), [])
        self.assertEqual(add_badge(["unverified"], "politics"), ["politics", "unverified"])
        self.assertEqual(add_badge(["politics"], "politics"), ["politics"])

    def test_article_badges_and_crime_sensitive(self):
        base = {"title": "지하철 노조 내일 파업 예고", "body": BODY_OK, "conclusion": "출근길을 미리 확인해요.",
                "hookLine": "내일 지하철 멈춤 주의"}
        out, _ = validate_article(dict(base, badges=["sensational", "x", "politics"]), [])
        self.assertEqual(out["badges"], ["politics", "sensational"])
        self.assertFalse(out["sensitive"])
        out, _ = validate_article(dict(base), [])
        self.assertEqual(out["badges"], [])                                # 없으면 빈 목록
        # crime 뱃지면 sensitive=true 로 맞추고 조심할 기사 규칙을 따른다:
        # 차분한 한 줄이 규칙에 맞으면 그대로, 어기면 제목 (2026-12-07)
        out, w = validate_article(dict(base, badges=["crime"], sensitive=False), [])
        self.assertTrue(out["sensitive"])
        self.assertEqual(out["hookLine"], base["hookLine"])
        out, w = validate_article(dict(base, hookLine="내일 지하철 멈춤 주의!", badges=["crime"]), [])
        self.assertEqual(out["hookLine"], base["title"])
        self.assertTrue(any(x.startswith("HOOK_SENSITIVE") for x in w))


class TestValidateWeather(unittest.TestCase):
    def test_ok_shape(self):
        w = validate_weather(WEATHER_OK, weather_arts(3))
        self.assertEqual(set(w), {"sky", "line", "title", "body", "sources"})
        self.assertEqual(w["sky"], "rain")
        self.assertEqual([s["url"] for s in w["sources"]],
                         ["https://press.example/w/1", "https://press.example/w/2"])
        self.assertEqual(set(w["sources"][0]), {"press", "title", "url"})
        self.assertEqual(w["body"].count("\n"), 2)                        # 문단 3개

    def test_sky_unknown_is_cloud(self):
        for sky in ("storm", "", None, "SUN "):
            with self.subTest(sky=sky):
                w = validate_weather(dict(WEATHER_OK, sky=sky), weather_arts(2))
                self.assertEqual(w["sky"], "sun" if sky == "SUN " else "cloud")

    def test_line_max_30(self):
        w = validate_weather(dict(WEATHER_OK, line="가" * 40), weather_arts(2))
        self.assertEqual(len(w["line"]), 30)
        self.assertTrue(w["line"].endswith("…"))
        w = validate_weather(dict(WEATHER_OK, line="  아침  영하권,\n낮엔 풀림 "), weather_arts(2))
        self.assertEqual(w["line"], "아침 영하권, 낮엔 풀림")

    def test_sources_https_dedupe_max5(self):
        arts = weather_arts(7)
        arts[0]["url"] = "http://press.example/w/1"                       # https 아님 -> 버림
        w = validate_weather(dict(WEATHER_OK, used=[1, 2, 2, 3, 9, 4, 5, 6, 7]), arts)
        self.assertEqual([s["title"] for s in w["sources"]],
                         ["날씨 기사 2", "날씨 기사 3", "날씨 기사 4", "날씨 기사 5", "날씨 기사 6"])

    def test_failures(self):
        arts = weather_arts(2)
        bad = {"빈 한 줄": dict(WEATHER_OK, line=""), "빈 제목": dict(WEATHER_OK, title=" "),
               "짧은 본문": dict(WEATHER_OK, body="춥대요"), "출처 없음": dict(WEATHER_OK, used=[]),
               "범위 밖 출처": dict(WEATHER_OK, used=[5]), "금지어": dict(WEATHER_OK, line="오늘 추위 실화")}
        for name, resp in bad.items():
            with self.subTest(name):
                with self.assertRaises(AiError):
                    validate_weather(resp, arts)
        with self.assertRaises(AiError):                                  # http 출처뿐
            validate_weather(WEATHER_OK, weather_arts(2, scheme="http"))
        with self.assertRaises(AiError):                                  # 원문 50자 이상 복사
            validate_weather(WEATHER_OK, [dict(a, text=WEATHER_BODY[:80]) for a in arts])

    def test_task_retry_once(self):
        fake = FakeAiClient([dict(WEATHER_OK, line=""), WEATHER_OK])
        w = Tasks(fake).weather(weather_arts(2), {"date": "2026-11-19", "slot": "morning"})
        self.assertEqual(fake.calls, 2)
        self.assertEqual(w["line"], "오후부터 전국에 비")
        fake = FakeAiClient(["JSON 아님", dict(WEATHER_OK, used=[])])
        with self.assertRaises(AiError):
            Tasks(fake).weather(weather_arts(2), {"date": "2026-11-19", "slot": "morning"})
        self.assertEqual(fake.calls, 2)                                   # 최대 2번 (FR-02-3 과 같은 규칙)


class TestPoliticsToday(unittest.TestCase):
    DAY = datetime(2026, 11, 19, 12, 0, tzinfo=KST)

    def ed(self, eid, created, page="today", badges=("politics",)):
        art = {"page": page, "articleId": f"{eid}_{page}_1"}
        if badges is not None:
            art["badges"] = list(badges)
        return {"editionId": eid, "createdAt": created, "articles": [art]}

    def test_today_had_politics(self):
        f = main.today_had_politics
        day = self.DAY.date()
        self.assertTrue(f([self.ed("a", self.DAY.replace(hour=7))], day))
        # 한국 날짜 기준: UTC 로 저장돼 있어도 한국 시간으로 바꿔 비교 (11-18 23:00 UTC = 11-19 08:00 KST)
        from datetime import timezone
        self.assertTrue(f([self.ed("a", datetime(2026, 11, 18, 23, 0, tzinfo=timezone.utc))], day))
        self.assertFalse(f([self.ed("a", datetime(2026, 11, 18, 22, 0, tzinfo=KST))], day))   # 어제
        self.assertFalse(f([self.ed("a", self.DAY, badges=None)], day))     # 옛 회차(badges 없음) -> 판단 불가, 무시
        self.assertFalse(f([self.ed("a", self.DAY, badges=())], day))
        self.assertFalse(f([self.ed("a", self.DAY, page="interest")], day))  # 오늘의 화제만 센다
        self.assertFalse(f([self.ed("me", self.DAY)], day, "me"))           # 이번 회차 자신은 빼고
        self.assertTrue(f([self.ed("a", "2026-11-19T07:00:00+09:00")], day))  # 시험 결과 파일의 글자 시간도

    def test_pick_today_sends_flag_and_returns_politics(self):
        fake = FakeAiClient([{"picked": [1, 2, 3], "politics": [1, 3], "huge": []}])
        picked, pol = Tasks(fake).pick_today([{"title": "a"}, {"title": "b"}, {"title": "c"}], politics_ok=True)
        self.assertEqual(picked, [0, 1])                                  # 정치 최대 1개
        self.assertEqual(pol, {0, 2})


# ---------------- 전체 흐름 (가짜 Firestore + 가짜 AI) ----------------
def recent_arts(prefix: str, n: int, hours: int = 1) -> list[RawArticle]:
    now = datetime.now(KST)
    return [RawArticle(f"{prefix} 기사{j}", f"https://press.example/{prefix}/{j}", "original",
                       press="press.example", published_at=now - timedelta(hours=hours),
                       summary=f"{prefix} 요약{j}") for j in range(1, n + 1)]


class TestWeatherTitleFilter(unittest.TestCase):
    def test_drops_non_weather_titles(self):
        arts = recent_arts("날씨", 2) + recent_arts("[공주소식] 시장 수상", 2)
        with mock.patch.object(main, "naver_search", lambda kw, n: arts):
            got = main.collect_weather()
        self.assertEqual([a.title for a in got], ["날씨 기사1", "날씨 기사2"])   # 엉뚱한 기사는 뺌 (2026-11-19 시험)


def run_flow(argv=(), client=None, t1=None, t6=None, search=None):
    """분야 설정 없음(오늘의 화제만) + 네이버 키 있음 -> 날씨 단계가 돈다."""
    client = client or FakeClient()
    seen = {"t1": None, "search": []}

    def gen(ai_client, system, user_input, retries=None):
        if "주요 뉴스" in system:
            ai_client.calls += 1
            seen["t1"] = user_input
            return t1 or {"picked": [2, 1], "reason": "시험"}
        if "날씨 담당" in system and t6 is not None:
            ai_client.calls += 1
            return t6
        return test_flow.fake_ai(ai_client, system, user_input, retries)

    def fake_search(kw, display=None):
        seen["search"].append(kw)
        return search(kw) if search else recent_arts("날씨", 10)

    tmp = tempfile.mkdtemp()
    with mock.patch.dict(os.environ, {ss.ENV_KEY: '{"type": "service_account"}',
                                      "VAPID_PRIVATE_KEY": "", "VAPID_SUBJECT": ""}), \
         mock.patch.object(ss, "connect", lambda: client), \
         mock.patch.object(config, "OUTPUT_DIR", Path(tmp)), \
         mock.patch.object(main, "fetch_google_top", test_flow.fake_groups), \
         mock.patch.object(main, "fetch_google_trends", test_flow.fake_trends), \
         mock.patch.object(main, "load_user_trends", lambda: []), \
         mock.patch.object(main, "decode", lambda u: (u.replace("news.google.com/rss/articles", "press.example"), True)), \
         mock.patch.object(main, "extract_text", lambda u: (MARK * 40, "ok")), \
         mock.patch.object(main, "naver_keys", lambda: NAVER), \
         mock.patch.object(main, "collect_naver", lambda kws: ([], False)), \
         mock.patch.object(main, "naver_search", fake_search), \
         mock.patch.object(main.AiClient, "has_key", staticmethod(lambda: True)), \
         mock.patch.object(main.AiClient, "generate_json", gen), \
         mock.patch("builtins.print"):
        code = main.main(list(argv))
    files = sorted(Path(tmp).glob("run_*.json"))
    doc = json.loads(files[-1].read_text(encoding="utf-8"))
    codes = [w["code"] for w in doc["run"]["warnings"]]
    return code, doc, codes, seen, client


def prev_edition(badges):
    """오늘(한국 날짜) 0시 직후에 저장된 앞 회차 (Firestore 에 저장된 모양: createdAt 은 타임스탬프)."""
    created = datetime.now(KST).replace(hour=0, minute=0, second=1, microsecond=0)
    return {"editionId": "앞회차", "createdAt": created,
            "articles": [{"page": "today", "articleId": "앞회차_today_1", "badges": badges}]}


class TestFlowWeather(unittest.TestCase):
    def test_weather_saved(self):
        code, doc, codes, seen, client = run_flow()
        self.assertEqual(code, 0)
        self.assertEqual(doc["run"]["status"], "success")
        self.assertNotIn("WEATHER_SKIPPED", codes)
        self.assertEqual(seen["search"], [config.WEATHER_QUERY])
        w = doc["edition"]["weather"]
        self.assertEqual((w["sky"], w["line"]), ("snow", "아침 영하권, 낮엔 풀림"))
        self.assertEqual([s["url"] for s in w["sources"]],                # used [2,1,2] -> 중복 없이 고른 순서
                         ["https://press.example/날씨/2", "https://press.example/날씨/1"])
        self.assertEqual(doc["run"]["aiCalls"], 5)                        # T1 1 + T3 2 + T6 1 + T5 1
        stored = client.docs[f"editions/{doc['run']['runId']}"]["weather"]
        self.assertEqual(set(stored), {"sky", "line", "title", "body", "sources"})
        self.assertEqual(set(stored["sources"][0]), {"press", "title", "url"})
        self.assertNotIn(MARK.strip(), json.dumps(doc, ensure_ascii=False))   # 날씨 원문 본문도 저장 안 함 (NFR-08)
        self.assertNotIn(MARK.strip(), json.dumps(client.docs, ensure_ascii=False, default=str))

    def test_weather_failures_null_but_success(self):
        cases = {"AI 결과 틀림": dict(t6={"sky": "sun", "line": "", "title": "", "body": ""}),
                 "검색 오류": dict(search=lambda kw: (_ for _ in ()).throw(RuntimeError("네이버 API 오류 HTTP 500"))),
                 "날씨 기사 없음": dict(search=lambda kw: []),
                 "--no-weather": dict(argv=["--no-weather"]),
                 "--no-naver": dict(argv=["--no-naver"])}
        for name, kw in cases.items():
            with self.subTest(name):
                code, doc, codes, seen, client = run_flow(**kw)
                self.assertEqual(code, 0)
                self.assertEqual(doc["run"]["status"], "success")         # 날씨 실패는 실행 실패가 아님
                self.assertIn("WEATHER_SKIPPED", codes)
                self.assertIsNone(doc["edition"]["weather"])
                self.assertIsNone(client.docs[f"editions/{doc['run']['runId']}"]["weather"])
                if name.startswith("--no"):
                    self.assertEqual(seen["search"], [])

    def test_no_firestore_still_makes_weather(self):
        code, doc, codes, _seen, client = run_flow(argv=["--no-firestore"])
        self.assertEqual(code, 0)
        self.assertEqual(client.docs, {})
        self.assertIsNotNone(doc["edition"]["weather"])                   # 파일 결과에는 날씨가 들어감


class TestFlowPolitics(unittest.TestCase):
    T1 = {"picked": [1, 2], "politics": [1], "huge": [], "reason": "시험"}

    def today_titles(self, doc):
        return [a["title"] for a in doc["edition"]["articles"] if a["page"] == "today"]

    def test_politics_badge_guaranteed(self):
        code, doc, codes, seen, _c = run_flow(t1=self.T1)
        self.assertEqual(code, 0)
        self.assertIs(seen["t1"]["politicsAllowed"], True)
        arts = [a for a in doc["edition"]["articles"] if a["page"] == "today"]
        self.assertEqual([a["title"] for a in arts], ["정리: 사건1 기사1", "정리: 사건2 기사1"])
        self.assertEqual(arts[0]["badges"], ["politics"])               # T3 가 뱃지를 안 줘도 T1 판정으로 보장
        self.assertEqual(arts[1]["badges"], [])
        self.assertNotIn("POLITICS_CHECK_FAILED", codes)

    def test_earlier_edition_today_had_politics(self):
        c = FakeClient()
        c.docs["editions/앞회차"] = prev_edition(["politics"])
        code, doc, codes, seen, _c = run_flow(client=c, t1=self.T1)
        self.assertEqual(code, 0)
        self.assertIs(seen["t1"]["politicsAllowed"], False)
        self.assertEqual(self.today_titles(doc), ["정리: 사건2 기사1"])  # 정치 기사는 빠짐

    def test_huge_allowed_even_if_earlier_politics(self):
        c = FakeClient()
        c.docs["editions/앞회차"] = prev_edition(["politics"])
        code, doc, _codes, _s, _c = run_flow(client=c, t1=dict(self.T1, huge=[1]))
        self.assertEqual(self.today_titles(doc), ["정리: 사건1 기사1", "정리: 사건2 기사1"])

    def test_old_edition_without_badges_ignored(self):
        c = FakeClient()
        prev = prev_edition(None)
        del prev["articles"][0]["badges"]
        c.docs["editions/앞회차"] = prev
        _code, doc, _codes, seen, _c = run_flow(client=c, t1=self.T1)
        self.assertIs(seen["t1"]["politicsAllowed"], True)
        self.assertEqual(len(self.today_titles(doc)), 2)

    def test_read_failure_max_one(self):
        c = FakeClient(fail_read=True)                                     # 설정 읽기·앞 회차 읽기 모두 실패
        code, doc, codes, seen, _c = run_flow(client=c, t1={"picked": [1, 2, 3], "politics": [1, 3], "huge": []})
        self.assertEqual(code, 0)
        self.assertIn("POLITICS_CHECK_FAILED", codes)
        self.assertIs(seen["t1"]["politicsAllowed"], True)
        self.assertEqual(self.today_titles(doc), ["정리: 사건1 기사1", "정리: 사건2 기사1"])   # 정치 최대 1개
        detail = next(w["detail"] for w in doc["run"]["warnings"] if w["code"] == "POLITICS_CHECK_FAILED")
        self.assertNotIn("secret", detail)


if __name__ == "__main__":
    unittest.main()


class TestCalmHookIssue(unittest.TestCase):
    def test_bait_without_question_mark(self):
        from ai_tasks import calm_hook_issue
        self.assertEqual(calm_hook_issue("리트 만점자에게 도대체 무슨 일이 있었던 걸까"), "궁금증 부추김")   # 2026-11-19 시험
        self.assertEqual(calm_hook_issue("사고 원인은 무엇일까요"), "궁금증 부추김")
        self.assertIsNone(calm_hook_issue("법학적성시험 만점자 사망, 경찰 수사 종결 예정"))


class TestBodyStyle(unittest.TestCase):
    def test_off_style(self):
        from ai_tasks import off_style_sentences
        ok = "정부가 새 제도를 발표했습니다. 내년부터 시행됩니다.\n그렇다면 무엇이 달라질까요? 아니요, 달라지는 것이 많습니까?"
        self.assertEqual(off_style_sentences("정부가 발표했습니다. 내년부터 시행돼요. 업계는 반발했다."),
                         ["내년부터 시행돼요.", "업계는 반발했다."])
        self.assertEqual(off_style_sentences("관계자는 \"곧 결정하겠다\"고 말했습니다."), [])
        self.assertEqual(len(off_style_sentences(ok)), 1)   # ~까요? 는 해요체, ~습니까? 는 통과


class TestShortLine(unittest.TestCase):
    def test_once_per_six_runs(self):
        from datetime import date
        slots = ("morning", "noon", "evening")
        start = date(2026, 11, 20).toordinal()
        hits = [(d, s) for d in range(start, start + 60) for s in slots
                if main.is_short_line_run(datetime.fromordinal(d).replace(hour=12, tzinfo=KST), s)]
        self.assertEqual(len(hits), 30)                      # 회차 180번 중 30번 = 이틀에 한 번
        blocks = [d // 2 for d, _ in hits]
        self.assertEqual(len(set(blocks)), 30)               # 이틀 묶음마다 정확히 1번
        self.assertGreater(len({s for _, s in hits}), 1)     # 늘 같은 시각만 걸리지 않음

    def test_validate_short_line(self):
        from ai_tasks import validate_article
        base = {"title": "순천에서 소형 로켓 발사 성공", "body": ("순천에서 로켓을 쏘아 올렸습니다. " * 30).strip(),
                "conclusion": "새로운 시도입니다.", "words": [], "hookLine": "순천에서 로켓을 쐈대",
                "shortLine": "순천 로켓 발사"}
        out, _ = validate_article(base, ["다른 원문"])
        self.assertEqual(out["shortLine"], "순천 로켓 발사")
        out, _ = validate_article(dict(base, shortLine="이건 너무 길어서 알림용 짧은 한 줄이 아님"), ["다른 원문"])
        self.assertEqual(out["shortLine"], "")
        out, _ = validate_article(dict(base, sensitive=True), ["다른 원문"])
        self.assertEqual(out["shortLine"], "")              # 조심할 기사는 쓰지 않음
