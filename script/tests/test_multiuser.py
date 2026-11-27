"""다중 사용자 시험 (2026-11-27, 03 FR-01-11, 06 3-1·3-3, 08 ADR-014) - 인터넷·키 없이 가짜 부품으로.

확인하는 것
- 여러 `settings/{uid}` -> 분야 집합(사람 수 순·최근 설정 순), 상한, 다음 회차 순서 돌리기, 옛 `settings/me` 무시
- 회차 문서 v2 칸: 기사 category·deepCategory, 회차 fields, 다른 분야 한 줄(정치 뺀 모든 큰 분야)
- 회차당 AI 호출 수가 상한 계산(config 주석, 03 NFR-05) 안인지
- 사람별 알림 기사 고르기: AI 조합 상한, 넘으면 규칙, 구독 없는 사람은 세지 않음, 설정 없는 구독자는 기본 기사,
  lastSentArticleId 중복 방지는 사람마다
- 설정 0개면 기본 동작(오늘의 화제만)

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
import fields  # noqa: E402
import main  # noqa: E402
import push  # noqa: E402
import settings_store as ss  # noqa: E402
import test_flow  # noqa: E402  (가짜 부품 재사용)
from collect import KST, RawArticle  # noqa: E402
from test_flow import MARK  # noqa: E402
from test_push import ENV, EP_APPLE, EP_ERR, FakeDB, run_send, sub  # noqa: E402
from test_store import NAVER, FakeClient  # noqa: E402


def setting(first, deep, second, day=16):
    return {"firstCategory": first, "deepCategory": deep, "secondCategory": second,
            "updatedAt": datetime(2026, 11, day, 9, 0, tzinfo=KST), "schemaVersion": 1}


# 8명: 깊은 분야 6개(it_ai 3명), 2순위 큰 분야 6개(sports 3명)
MANY = {
    "uA": setting("it", "it_ai", "sports", 20),
    "uB": setting("it", "it_ai", "sports", 21),
    "uC": setting("it", "it_ai", "culture", 22),
    "uD": setting("science", "science_space", "sports", 23),
    "uE": setting("economy", "economy_finance", "life", 24),
    "uF": setting("world", "world_us", "nature", 25),
    "uG": setting("culture", "culture_music", "economy", 26),
    "uH": setting("sports", "sports_soccer", "society", 19),
}


def arts(prefix, n):
    now = datetime.now(KST)
    return [RawArticle(f"{prefix} 기사{j}", f"https://press.example/{prefix}/{j}", "original",
                       press="press.example", published_at=now - timedelta(hours=1),
                       summary=f"{prefix} 요약{j}") for j in range(1, n + 1)]


class FakeAi:
    """T2 는 묶음 3개를 모두 고름(분야마다 종합 기사 최대 3개), T4 는 받은 분야마다 1줄, 나머지는 test_flow."""

    def __init__(self):
        self.t2_fields: list[str] = []
        self.t5_inputs: list[list[str]] = []
        self.t4_cats: list[str] = []

    def __call__(self, client, system, user_input, retries=None):
        if "field" in user_input:
            client.calls += 1
            self.t2_fields.append(user_input["field"])
            n = len(user_input["articles"])
            return {"groups": [{"topic": "묶음1", "items": [1, 2]}, {"topic": "묶음2", "items": [3]},
                               {"topic": "묶음3", "items": list(range(4, n + 1))}], "picked": [1, 2, 3]}
        if "categories" in user_input:
            client.calls += 1
            self.t4_cats = [c["category"] for c in user_input["categories"]]
            return {"lines": [{"category": c["category"], "no": 1, "hookLine": f"{c['name']} 소식 왔어"}
                              for c in user_input["categories"]]}
        if "알림으로 딱" in system:
            self.t5_inputs.append([a["title"] for a in user_input["articles"]])
            client.calls += 1
            return {"picked": 1}
        return test_flow.fake_ai(client, system, user_input, retries)


def run_main(client, argv=(), push_env=None, ai=None):
    """main.main 을 가짜 Firestore·네이버·AI 로 돌린다. push_env 를 주면 웹 푸시 단계를 가짜로 바꿔 인자를 잡는다."""
    ai = ai or FakeAi()
    seen_collect: list[list[str]] = []
    sent: dict = {}

    def fake_collect(kws):
        seen_collect.append(list(kws))
        return arts(kws[0], 20), False

    def fake_send(client_, edition, **kw):
        sent.update(kw, edition=edition)
        return push.new_result(edition.get("notifyArticleId")), []

    env = {ss.ENV_KEY: '{"type": "service_account"}', "VAPID_PRIVATE_KEY": "", "VAPID_SUBJECT": ""}
    env.update(push_env or {})
    tmp = tempfile.mkdtemp()
    with mock.patch.dict(os.environ, env), \
         mock.patch.object(ss, "connect", lambda: client), \
         mock.patch.object(config, "OUTPUT_DIR", Path(tmp)), \
         mock.patch.object(main, "fetch_google_top", test_flow.fake_groups), \
         mock.patch.object(main, "fetch_google_trends", test_flow.fake_trends), \
         mock.patch.object(main, "load_user_trends", lambda: []), \
         mock.patch.object(main, "decode", lambda u: (u.replace("news.google.com/rss/articles", "press.example"), True)), \
         mock.patch.object(main, "extract_text", lambda u: (MARK * 40, "ok")), \
         mock.patch.object(main, "naver_keys", lambda: NAVER), \
         mock.patch.object(main, "collect_naver", fake_collect), \
         mock.patch.object(main, "naver_search", lambda kw, display=None: [] if kw == config.WEATHER_QUERY
                           else arts("other-" + kw, 3)), \
         mock.patch.object(main.AiClient, "has_key", staticmethod(lambda: True)), \
         mock.patch.object(main.AiClient, "generate_json", lambda c, s, u, retries=None: ai(c, s, u, retries)), \
         mock.patch.object(push, "send_edition", fake_send), \
         mock.patch("builtins.print"):
        code = main.main(list(argv))
    doc = json.loads(sorted(Path(tmp).glob("run_*.json"))[-1].read_text(encoding="utf-8"))
    return code, doc, [w["code"] for w in doc["run"]["warnings"]], seen_collect, ai, sent


# ---------------- 분야 고르기 (순수 계산) ----------------
class TestChooseFields(unittest.TestCase):
    def test_collect_users_skips_legacy_and_counts_invalid(self):
        docs = [("me", setting("it", "it_ai", "sports")),                 # 옛 1인용 문서 -> 무시
                ("u1", setting("it", "it_ai", "sports")),
                ("u2", setting("it", "science_space", "sports")),          # 깊은 분야 불일치
                ("u3", "문서 아님")]
        users, invalid, reasons = fields.collect_users(docs)
        self.assertEqual(list(users), ["u1"])
        self.assertEqual(users["u1"]["deep"], "it_ai")
        self.assertGreater(users["u1"]["updatedAt"], 0)
        self.assertEqual(invalid, 2)
        self.assertEqual(sorted(reasons), ["deepCategory 불일치", "문서 모양이 맞지 않음"])

    def test_rank_by_count_then_recent(self):
        users, _, _ = fields.collect_users(MANY.items())
        ch = fields.choose_fields(users, None, max_interest=10, max_recommend=10)
        # it_ai 3명이 먼저, 나머지 1명씩은 최근 설정 순 (uG 26일 > uF 25일 > uE 24일 > uD 23일 > uH 19일)
        self.assertEqual(ch["interest"], ["it_ai", "culture_music", "world_us", "economy_finance",
                                          "science_space", "sports_soccer"])
        self.assertEqual(ch["recommend"][0], "sports")                     # 3명
        self.assertEqual(ch["deferred"], {"interest": [], "recommend": []})

    def test_cap_and_rotation(self):
        users, _, _ = fields.collect_users(MANY.items())
        first = fields.choose_fields(users, {}, max_interest=3, max_recommend=2)
        self.assertEqual(first["interest"], ["it_ai", "culture_music", "world_us"])
        self.assertEqual(first["deferred"]["interest"], ["economy_finance", "science_space", "sports_soccer"])
        self.assertEqual(len(first["recommend"]), 2)
        # 다음 회차: 앞 회차 fields 에 없던 분야가 먼저 (순서 돌리기)
        nxt = fields.choose_fields(users, {"interest": first["interest"], "recommend": first["recommend"]},
                                   max_interest=3, max_recommend=2)
        self.assertEqual(nxt["interest"], ["economy_finance", "science_space", "sports_soccer"])
        self.assertEqual(set(nxt["recommend"]) & set(first["recommend"]), set())
        # 세 번째 회차: 다시 처음 분야들이 돌아온다
        third = fields.choose_fields(users, {"interest": nxt["interest"]}, max_interest=3, max_recommend=2)
        self.assertEqual(third["interest"], ["it_ai", "culture_music", "world_us"])

    def test_last_edition_fields_old_edition(self):
        self.assertEqual(fields.last_edition_fields([]), {})
        self.assertEqual(fields.last_edition_fields([{"editionId": "x"}]), {})       # 옛 v1 회차
        self.assertEqual(fields.last_edition_fields([{"fields": {"interest": ["it_ai"]}}, {"fields": {}}]),
                         {"interest": ["it_ai"]})

    def test_notify_combos_only_subscribed(self):
        users, _, _ = fields.collect_users(MANY.items())
        self.assertEqual(fields.notify_combos(users)[0], ("it_ai", "sports"))        # 2명
        self.assertEqual(fields.notify_combos(users, {"uE", "nobody"}), [("economy_finance", "life")])

    def test_rule_pick_order(self):
        def a(page, order, cat="", deep="", n=1):
            return {"articleId": f"20261127-0630_{page}_{order}", "page": page, "order": order, "category": cat,
                    "deepCategory": deep, "carriedFrom": None, "sources": [{}] * n}
        arts_ = [a("today", 1), a("interest", 1, "it", "it_ai", 1), a("interest", 2, "it", "it_ai", 3),
                 a("recommend", 1, "sports", n=5)]
        self.assertEqual(fields.rule_pick(arts_, "it_ai", "sports", "B"), "20261127-0630_interest_2")  # 관심 먼저, 출처 많은 것
        self.assertEqual(fields.rule_pick(arts_, "it_chip", "sports", "B"), "20261127-0630_recommend_1")
        self.assertEqual(fields.rule_pick(arts_, "it_chip", "life", "B"), "B")         # 기본 알림 기사
        self.assertEqual(fields.rule_pick(arts_, "it_chip", "life", None), "20261127-0630_today_1")


# ---------------- 전체 흐름 ----------------
class TestMainMultiUser(unittest.TestCase):
    def test_many_users_edition_v2(self):
        c = FakeClient(many=MANY)
        c.docs["settings/me"] = setting("science", "science_space", "economy")   # 옛 문서는 무시돼야 함
        code, doc, codes, seen, ai, _ = run_main(c)
        self.assertEqual(code, 0)
        self.assertEqual(doc["run"]["status"], "success")
        ed, rid = doc["edition"], doc["run"]["runId"]
        stored = c.docs[f"editions/{rid}"]
        # 상한 5 + 5 (config): 사람 수 순 -> 최근 설정 순
        self.assertEqual(ed["fields"]["interest"], ["it_ai", "culture_music", "world_us", "economy_finance",
                                                    "science_space"])
        self.assertEqual(len(ed["fields"]["recommend"]), 5)
        self.assertEqual(stored["fields"], ed["fields"])
        self.assertEqual(stored["schemaVersion"], 2)
        self.assertIn("FIELDS_DEFERRED", codes)
        self.assertEqual(doc["run"]["categoriesUsed"]["deferred"]["interest"], ["sports_soccer"])
        self.assertEqual(doc["run"]["categoriesUsed"]["users"], 8)                    # 옛 settings/me 빼고 8명
        # 기사마다 category·deepCategory (06 3-4 v2)
        for a in stored["articles"]:
            if a["page"] == "today":
                self.assertEqual((a["category"], a["deepCategory"]), ("", ""))
            elif a["page"] == "interest":
                self.assertIn(a["deepCategory"], ed["fields"]["interest"])
                self.assertEqual(a["category"], config.category_of_deep(a["deepCategory"]))
            else:
                self.assertIn(a["category"], ed["fields"]["recommend"])
                self.assertEqual(a["deepCategory"], "")
        made = {a["deepCategory"] for a in stored["articles"] if a["page"] == "interest"}
        self.assertEqual(made, set(ed["fields"]["interest"]))
        ids = [a["articleId"] for a in stored["articles"]]
        self.assertEqual(len(ids), len(set(ids)))                                    # 기사 번호는 겹치지 않음
        # 다른 분야 한 줄: 정치를 뺀 모든 큰 분야 (앱이 각자 1·2순위를 숨김)
        self.assertEqual([o["category"] for o in ed["otherLines"]],
                         [k for k in config.CATEGORIES if k not in config.OTHER_LINES_SKIP])
        self.assertNotIn(MARK.strip(), json.dumps(doc, ensure_ascii=False))

    def test_ai_calls_within_budget(self):
        users = {f"u{i}": setting(cat, next(iter(config.CATEGORIES[cat]["deep"])),
                                  list(config.CATEGORIES)[(i + 1) % 10])
                 for i, cat in enumerate(config.CATEGORIES)}                         # 10명, 모두 다른 분야
        c = FakeClient(many=users)
        for uid in users:                                                            # 모두 알림 구독
            c.docs[f"pushSubs/{uid}"] = sub()
        code, doc, _codes, _seen, ai, sent = run_main(c, push_env=ENV)
        self.assertEqual(code, 0)
        calls = doc["run"]["aiCalls"]
        # T1 1 + 오늘의 화제 T3 2(가짜 T1 이 2개 고름) + 관심 5 x (T2 1 + T3 3) + 추천 5 x 4 + T4 1 + T5 (기본 1 + 조합 5)
        self.assertEqual(calls, 1 + 2 + 20 + 20 + 1 + 1 + config.MAX_NOTIFY_AI_PICKS)
        budget = (1 + config.MAX_GROUPS_PER_PAGE + 4 * (config.MAX_INTEREST_FIELDS + config.MAX_RECOMMEND_FIELDS)
                  + 1 + 1 + 1 + config.MAX_NOTIFY_AI_PICKS)
        self.assertEqual(budget, 52)                                                  # config 주석·03 NFR-05 값
        self.assertLessEqual(calls, budget)
        self.assertEqual(len(ai.t5_inputs), 1 + config.MAX_NOTIFY_AI_PICKS)           # AI 고르기는 상한까지만
        # 조합이 상한을 넘으면 나머지는 규칙으로 - 관심·추천 기사가 있는 조합은 모두 사람별 기사를 받음
        picks = sent["picks"]
        self.assertGreater(len(picks), config.MAX_NOTIFY_AI_PICKS)
        self.assertEqual(set(sent["users"]), set(users))
        ids = {a["articleId"] for a in sent["edition"]["articles"]}
        self.assertTrue(set(picks.values()) <= ids)

    def test_personal_pick_only_for_subscribers_and_own_articles(self):
        c = FakeClient(many=MANY)
        c.docs["pushSubs/uE"] = sub()                                                # uE 만 구독
        code, doc, _codes, _seen, ai, sent = run_main(c, push_env=ENV)
        self.assertEqual(code, 0)
        self.assertEqual(list(sent["picks"]), [("economy_finance", "life")])
        aid = sent["picks"][("economy_finance", "life")]
        art = next(a for a in doc["edition"]["articles"] if a["articleId"] == aid)
        mine = (art["page"] == "interest" and art["deepCategory"] == "economy_finance") or \
               (art["page"] == "recommend" and art["category"] == "life") or art["page"] == "today"
        self.assertTrue(mine)
        self.assertEqual(len(ai.t5_inputs), 2)                                        # 기본 1 + 조합 1
        # 기본 알림 기사는 오늘의 화제 중에서 (설정 없는 구독자용)
        base = doc["edition"]["notifyArticleId"]
        self.assertTrue(base.split("_")[1] == "today")

    def test_rotation_uses_previous_edition_fields(self):
        c = FakeClient(many=MANY)
        c.docs["editions/20261126-1830"] = {
            "editionId": "20261126-1830", "createdAt": datetime(2026, 11, 26, 18, 40, tzinfo=KST), "articles": [],
            "fields": {"interest": ["it_ai", "culture_music", "world_us", "economy_finance", "science_space"],
                       "recommend": []}}
        _code, doc, _codes, _seen, _ai, _ = run_main(c)
        self.assertEqual(doc["edition"]["fields"]["interest"][0], "it_ai")          # 처리 순서는 사람 수 순
        self.assertIn("sports_soccer", doc["edition"]["fields"]["interest"])         # 지난번에 못 만든 분야가 들어옴
        self.assertNotIn("sports_soccer", doc["run"]["categoriesUsed"]["deferred"]["interest"])

    def test_zero_settings_keeps_default(self):
        c = FakeClient()
        c.docs["settings/me"] = setting("it", "it_ai", "sports")                     # 옛 문서만 있으면 = 설정 0개
        code, doc, codes, seen, ai, _ = run_main(c)
        self.assertEqual(code, 0)
        self.assertIn("NO_SETTINGS", codes)
        self.assertEqual(seen, [])
        self.assertEqual(doc["edition"]["fields"], {"interest": [], "recommend": []})
        self.assertEqual(doc["edition"]["otherLines"], [])
        self.assertEqual({a["page"] for a in doc["edition"]["articles"]}, {"today"})
        self.assertIsNone(doc["run"]["categoriesUsed"])

    def test_some_invalid_settings_are_skipped(self):
        many = dict(MANY, bad1=setting("it", "science_space", "sports"), bad2=setting("it", "it_ai", "it"))
        code, doc, codes, _seen, _ai, _ = run_main(FakeClient(many=many))
        self.assertEqual(code, 0)
        detail = next(w["detail"] for w in doc["run"]["warnings"] if w["code"] == "SETTINGS_INVALID")
        self.assertTrue(detail.startswith("2개 문서"))
        self.assertNotIn("bad1", detail)                                               # uid 는 남기지 않음
        self.assertEqual(doc["run"]["categoriesUsed"]["users"], 8)


# ---------------- 저장 모양 ----------------
class TestEditionDocV2(unittest.TestCase):
    def test_fields_filtered_and_defaults(self):
        import test_store
        d = test_store.sample_doc()["edition"]
        d["fields"] = {"interest": ["it_ai", "모르는코드"], "recommend": ["sports", "it_ai"]}
        d["articles"][0].update(category="it", deepCategory="it_ai")
        e, _ = ss.edition_doc(d)
        self.assertEqual(e["fields"], {"interest": ["it_ai"], "recommend": ["sports"]})
        self.assertEqual(e["schemaVersion"], 2)
        inter = next(a for a in e["articles"] if a["page"] == "interest")
        self.assertEqual((inter["category"], inter["deepCategory"]), ("it", "it_ai"))
        today = next(a for a in e["articles"] if a["page"] == "today")
        self.assertEqual((today["category"], today["deepCategory"]), ("", ""))       # 옛 결과 파일은 빈 값
        del d["fields"]
        self.assertEqual(ss.edition_doc(d)[0]["fields"], {"interest": [], "recommend": []})


# ---------------- 사람별 웹 푸시 ----------------
def v2_edition(eid="20261112-0622"):
    def art(page, order, cat="", deep=""):
        return {"articleId": f"{eid}_{page}_{order}", "page": page, "order": order, "category": cat,
                "deepCategory": deep, "hookLine": f"{page}{order} 한 줄", "carriedFrom": None,
                "sources": [{}]}
    return {"editionId": eid, "slot": "morning", "createdAt": datetime(2026, 11, 12, 6, 30, tzinfo=KST),
            "notifyArticleId": f"{eid}_today_1",
            "articles": [art("today", 1), art("today", 2), art("interest", 1, "it", "it_ai"),
                         art("interest", 2, "science", "science_space"), art("recommend", 1, "sports")]}


USERS = {"uIT": {"deep": "it_ai", "second": "life"}, "uSCI": {"deep": "science_space", "second": "sports"},
         "uNONE": {"deep": "nature_climate", "second": "life"}}


class TestPersonalPush(unittest.TestCase):
    def payload_by_endpoint(self, wp):
        return {c["subscription_info"]["endpoint"]: json.loads(c["data"])["articleId"] for c in wp.calls}

    def test_each_subscriber_gets_own_article(self):
        eps = {u: f"https://web.push.apple.com/{u}Token" for u in ("uIT", "uSCI", "uNONE", "uNoSettings")}
        db = FakeDB({u: sub(ep) for u, ep in eps.items()})
        picks = {("science_space", "sports"): "20261112-0622_recommend_1"}           # main 의 AI 고르기 결과
        res, warns, wp, _logs, _ = run_send(db, ed=v2_edition(), users=USERS, picks=picks)
        got = self.payload_by_endpoint(wp)
        self.assertEqual(got[eps["uIT"]], "20261112-0622_interest_1")                # 규칙: 자기 관심 분야
        self.assertEqual(got[eps["uSCI"]], "20261112-0622_recommend_1")              # AI 고른 것
        self.assertEqual(got[eps["uNONE"]], "20261112-0622_today_1")                 # 자기 기사 없음 -> 기본
        self.assertEqual(got[eps["uNoSettings"]], "20261112-0622_today_1")           # 설정 없음 -> 기본
        self.assertEqual((res["sent"], res["personalized"], res["articleId"]), (4, 2, "20261112-0622_today_1"))
        self.assertEqual(db.data["pushSubs"]["uIT"]["lastSentArticleId"], "20261112-0622_interest_1")
        self.assertEqual(db.data["pushSubs"]["uNoSettings"]["lastSentArticleId"], "20261112-0622_today_1")
        self.assertEqual(warns, [])

    def test_duplicate_is_per_person(self):
        db = FakeDB({"uIT": sub(EP_APPLE, last="20261112-0622_interest_1"),          # 자기 기사는 이미 받음
                     "uSCI": sub(EP_ERR, last="20261112-0622_today_1")})             # 기본 기사를 받았어도 자기 기사는 새것
        res, _w, wp, _l, _ = run_send(db, ed=v2_edition(), users=USERS)
        self.assertEqual((res["duplicate"], res["sent"]), (1, 1))
        self.assertEqual(self.payload_by_endpoint(wp), {EP_ERR: "20261112-0622_interest_2"})

    def test_unknown_pick_falls_back_to_base(self):
        db = FakeDB({"uSCI": sub()})
        res, _w, wp, _l, _ = run_send(db, ed=v2_edition(), users=USERS,
                                      picks={("science_space", "sports"): "20261112-0622_interest_9"})
        self.assertEqual(self.payload_by_endpoint(wp), {EP_APPLE: "20261112-0622_today_1"})
        self.assertEqual(res["personalized"], 0)

    def test_old_edition_without_categories_sends_base(self):
        import test_push
        db = FakeDB({"uIT": sub()})
        res, _w, wp, _l, _ = run_send(db, ed=test_push.edition(), users=USERS)
        self.assertEqual(json.loads(wp.calls[0]["data"])["articleId"], "20261112-0622_today_2")


if __name__ == "__main__":
    unittest.main()
