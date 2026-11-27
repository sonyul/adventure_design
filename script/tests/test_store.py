"""Firestore 저장 시험 (settings_store.py) - 진짜 Firebase 없이 가짜 클라이언트로 저장 모양을 검사한다.

검사 기준: docs/design/06_데이터모델_ERD.md 3-2(runs) · 3-3(editions) · 3-4~3-7 · 5장(createdAt 타임스탬프) · 8-2.
실행 (script 폴더에서): .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import settings_store as ss  # noqa: E402
import test_flow  # noqa: E402  (가짜 부품 재사용)
from test_flow import MARK  # noqa: E402

RUN_KEYS = set(ss.RUN_FIELDS)
EDITION_KEYS = {"editionId", "slot", "createdAt", "notifyArticleId", "articles", "otherLines", "weather",
                "fields", "schemaVersion"}
ARTICLE_KEYS = {"articleId", "page", "category", "deepCategory", "order", "hookLine", "hookCandidates", "hookNote", "trendUsed", "sensitive",
                "badges", "shortLine", "title", "body", "conclusion", "isNotify", "createdAt", "carriedFrom", "words", "sources"}
SOURCE_KEYS = {"press", "title", "url", "linkType", "publishedAt", "extractResult"}
OTHER_KEYS = {"category", "hookLine", "sensitive", "badges", "trendUsed", "articleTitle", "url", "linkType", "press",
              "publishedAt"}


# ---------------- 가짜 Firestore ----------------
class FakeDoc:
    def __init__(self, db, path):
        self.db, self.path = db, path

    def set(self, data, merge=False):
        self.db.writes.append(("set", self.path))
        self.db.docs[self.path] = data

    def update(self, data):
        self.db.writes.append(("update", self.path))
        self.db.docs[self.path] = dict(self.db.docs[self.path], **data)

    def get(self):
        if self.db.fail_read:
            raise ConnectionError("secret-ish detail that must not leak")
        return FakeSnap(self.db.docs.get(self.path))


class FakeSnap:
    def __init__(self, data, doc_id=None):
        self.exists, self._data, self.id = data is not None, data, doc_id

    def to_dict(self):
        return dict(self._data) if self._data is not None else None


class FakeCollection:
    def __init__(self, db, name):
        self.db, self.name = db, name

    def document(self, doc_id):
        return FakeDoc(self.db, f"{self.name}/{doc_id}")

    def order_by(self, field, direction=None):
        return FakeQuery(self.db, self.name, field, direction)

    def stream(self):
        """컬렉션 전체 읽기 (settings 전체·pushSubs 문서 번호, 다중 사용자 2026-11-27)."""
        if self.db.fail_read:
            raise ConnectionError("secret-ish detail that must not leak")
        pre = self.name + "/"
        return [FakeSnap(d, p[len(pre):]) for p, d in self.db.docs.items() if p.startswith(pre)]


class FakeQuery:
    """order_by(...).limit(n).stream() 만 흉내 (최근 회차 읽기, 정치 하루 1개 확인용)."""

    def __init__(self, db, name, field, direction):
        self.db, self.name, self.field, self.direction, self.n = db, name, field, direction, None

    def limit(self, n):
        self.n = n
        return self

    def stream(self):
        if self.db.fail_read:
            raise ConnectionError("secret-ish detail that must not leak")
        rows = [d for p, d in self.db.docs.items() if p.startswith(self.name + "/")]
        rows.sort(key=lambda d: d[self.field].timestamp(), reverse=self.direction == "DESCENDING")
        return [FakeSnap(d) for d in rows[: self.n]]


class FakeBatch:
    def __init__(self, db):
        self.db, self.ops = db, []

    def set(self, ref, data, merge=False):
        self.ops.append((ref, data))

    def commit(self):
        if self.db.fail_commit:
            raise RuntimeError("secret-ish detail that must not leak")
        self.db.commits += 1
        for ref, data in self.ops:
            ref.set(data)


UID = "uidTEST0001"   # 가짜 익명 로그인 사용자 번호 (settings/{uid}, 다중 사용자 2026-11-27)


class FakeClient:
    def __init__(self, fail_commit=False, settings=None, fail_read=False, many=None):
        self.docs, self.writes, self.commits, self.fail_commit = {}, [], 0, fail_commit
        self.fail_read = fail_read
        if settings is not None:
            self.docs[f"settings/{UID}"] = settings
        for uid, data in (many or {}).items():   # 여러 사용자 {uid: 설정}
            self.docs[f"settings/{uid}"] = data

    def collection(self, name):
        return FakeCollection(self, name)

    def batch(self):
        return FakeBatch(self)


# ---------------- 시험 자료 (시험 실행 JSON 모양) ----------------
def sample_doc():
    def art(page, order, notify=False, carried=None):
        aid = f"20261102-0622_{page}_{order}" if not carried else f"{carried}_{page}_{order}"
        return {"articleId": aid, "page": page, "order": order, "hookLine": "별똥별이 쏟아진다고?",
                "hookNote": "메모", "hookCandidates": ["a", "b", "c"], "sensitive": False, "trendUsed": "",
                "title": "유성우 관측", "body": "새로 쓴 본문", "conclusion": "결론", "isNotify": notify,
                "createdAt": "2026-11-02T06:25:00+09:00", "carriedFrom": carried,
                "words": [{"word": "유성우", "explanation": "별똥별 비", "extra": "x"}],
                "sources": [{"press": "한빛일보", "title": "원문 제목", "url": "https://press.example/1",
                             "linkType": "original", "publishedAt": "2026-11-02T05:00:00+09:00",
                             "extractResult": "ok", "extractedChars": 2400, "text": MARK * 10}]}
    return {
        "trial": {"about": "x", "model": "m", "geminiKey": True, "naverKey": False, "notes": []},
        "run": {"runId": "20261102-0622", "slot": "morning", "trigger": "manual",
                "startedAt": "2026-11-02T06:22:00+09:00", "finishedAt": "2026-11-02T06:26:00+09:00",
                "durationSec": 240.5, "status": "success", "editionId": "20261102-0622",
                "categoriesUsed": None,
                "pageResults": {"today": {"result": "new", "count": 2},
                                "interest": {"result": "empty", "count": 0},
                                "recommend": {"result": "empty", "count": 0}},
                "otherLinesCount": 1, "aiCalls": 4, "googleDecode": {"tried": 4, "succeeded": 4},
                "extract": {"tried": 4, "succeeded": 4}, "warnings": [{"code": "HOOK_STYLE", "detail": "d"}],
                "errorMessage": None, "schemaVersion": 1, "stepTimingsSec": {"1": 1.0}},
        "edition": {"editionId": "20261102-0622", "slot": "morning", "createdAt": "2026-11-02T06:26:00+09:00",
                    "notifyArticleId": "20261102-0622_today_2", "schemaVersion": 1,
                    "articles": [art("interest", 1), art("today", 2, notify=True), art("today", 1)],
                    "otherLines": [{"category": "sports", "hookLine": "야구장이 뒤집혔다", "sensitive": False,
                                    "trendUsed": "", "articleTitle": "끝내기", "url": "https://press.example/2",
                                    "linkType": "original", "press": None,
                                    "publishedAt": "2026-11-02T05:30:00+09:00"}]},
        "collected": [{"page": "today", "topic": "t", "chosen": True, "sources": []}],
        "trends": [],
    }


class TestStoreShape(unittest.TestCase):
    def save(self, doc, client=None):
        client = client or FakeClient()
        notes = ss.FirestoreStore(client).save_result(doc["run"], doc["edition"])
        return client, notes

    def test_run_and_edition_paths_and_fields(self):
        c, notes = self.save(sample_doc())
        self.assertEqual(notes, [])
        self.assertEqual(c.commits, 1)                                     # 한 번에 묶어 쓰기
        self.assertEqual(sorted(c.docs), ["editions/20261102-0622", "runs/20261102-0622"])
        run, ed = c.docs["runs/20261102-0622"], c.docs["editions/20261102-0622"]
        self.assertEqual(set(run), RUN_KEYS)                               # stepTimingsSec 등 시험용 칸 없음
        self.assertEqual(set(ed), EDITION_KEYS)                            # collected·trial 없음
        self.assertEqual(run["editionId"], "20261102-0622")
        self.assertEqual(run["schemaVersion"], 2)
        for a in ed["articles"]:
            self.assertEqual(set(a), ARTICLE_KEYS)
            self.assertEqual(set(a["words"][0]), {"word", "explanation"})
            self.assertEqual(set(a["sources"][0]), SOURCE_KEYS)            # text·extractedChars 없음
        self.assertEqual(set(ed["otherLines"][0]), OTHER_KEYS)

    def test_timestamps_are_datetimes(self):
        """앱은 editions 를 createdAt 늦은 순 1개로 찾는다(06 5-1) -> 글자가 아닌 타임스탬프여야 한다."""
        c, _ = self.save(sample_doc())
        run, ed = c.docs["runs/20261102-0622"], c.docs["editions/20261102-0622"]
        for v in (run["startedAt"], run["finishedAt"], ed["createdAt"], ed["articles"][0]["createdAt"],
                  ed["articles"][0]["sources"][0]["publishedAt"], ed["otherLines"][0]["publishedAt"]):
            self.assertIsInstance(v, datetime)
            self.assertIsNotNone(v.tzinfo)
        self.assertEqual(ed["createdAt"].isoformat(), "2026-11-02T06:26:00+09:00")

    def test_no_original_text_saved(self):
        c, _ = self.save(sample_doc())
        dumped = json.dumps(c.docs, ensure_ascii=False, default=str)
        self.assertNotIn(MARK.strip(), dumped)                             # NFR-08
        self.assertNotIn("extractedChars", dumped)

    def test_article_order_and_notify(self):
        c, _ = self.save(sample_doc())
        ed = c.docs["editions/20261102-0622"]
        self.assertEqual([(a["page"], a["order"]) for a in ed["articles"]],
                         [("today", 1), ("today", 2), ("interest", 1)])   # 06 3-3 정렬
        self.assertEqual(ed["notifyArticleId"], "20261102-0622_today_2")
        self.assertEqual([a["isNotify"] for a in ed["articles"]], [False, True, False])   # R2

    def test_bad_notify_and_no_source_fixed(self):
        doc = sample_doc()
        doc["edition"]["notifyArticleId"] = "없는_번호"
        doc["edition"]["articles"][0]["sources"] = []
        c, notes = self.save(doc)
        ed = c.docs["editions/20261102-0622"]
        self.assertIsNone(ed["notifyArticleId"])
        self.assertFalse(any(a["isNotify"] for a in ed["articles"]))
        self.assertEqual(len(ed["articles"]), 2)
        self.assertEqual(len(notes), 2)

    def test_no_edition_writes_run_only(self):
        doc = sample_doc()
        doc["edition"] = None
        doc["run"]["status"] = "no_result"
        c, _ = self.save(doc)
        self.assertEqual(list(c.docs), ["runs/20261102-0622"])
        self.assertIsNone(c.docs["runs/20261102-0622"]["editionId"])

    def test_run_started_running(self):
        c = FakeClient()
        run = dict(sample_doc()["run"], status="running", finishedAt=None, durationSec=None)
        ss.FirestoreStore(c).save_run_started(run)
        d = c.docs["runs/20261102-0622"]
        self.assertEqual((d["status"], d["finishedAt"], d["durationSec"]), ("running", None, None))

    def test_commit_error_is_short(self):
        with self.assertRaises(ss.StoreError) as cm:
            self.save(sample_doc(), FakeClient(fail_commit=True))
        self.assertEqual(str(cm.exception), "Firestore 저장 오류 (RuntimeError)")
        self.assertNotIn("secret", str(cm.exception))                      # 09 L5


class TestKeyLoading(unittest.TestCase):
    def test_missing(self):
        with mock.patch.dict(os.environ, {ss.ENV_KEY: ""}):
            self.assertFalse(ss.has_key())
            self.assertRaises(ss.StoreError, ss.load_credentials_info)

    def test_json_text_and_file_path(self):
        info = {"type": "service_account", "project_id": "p", "private_key": "SECRETVALUE"}
        with mock.patch.dict(os.environ, {ss.ENV_KEY: json.dumps(info)}):
            self.assertEqual(ss.load_credentials_info()["project_id"], "p")
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "key.json"
            f.write_text(json.dumps(info), encoding="utf-8")
            with mock.patch.dict(os.environ, {ss.ENV_KEY: str(f)}):
                self.assertEqual(ss.load_credentials_info()["project_id"], "p")

    def test_bad_key_message_has_no_secret(self):
        for val in ('{"type": "user", "private_key": "SECRETVALUE"}', '{SECRETVALUE', "C:/no/SECRETVALUE.json"):
            with mock.patch.dict(os.environ, {ss.ENV_KEY: val}):
                with self.assertRaises(ss.StoreError) as cm:
                    ss.load_credentials_info()
                self.assertNotIn("SECRETVALUE", str(cm.exception))


class TestUploadCommand(unittest.TestCase):
    def test_upload_trial_json(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "run_20261102-0622.json"
            f.write_text(json.dumps(sample_doc(), ensure_ascii=False), encoding="utf-8")
            c = FakeClient()
            with mock.patch("builtins.print"):
                code = ss.main([str(f)], client=c)
        self.assertEqual(code, 0)
        self.assertEqual(sorted(c.docs), ["editions/20261102-0622", "runs/20261102-0622"])

    def test_upload_without_key_refuses(self):
        with mock.patch.dict(os.environ, {ss.ENV_KEY: ""}), mock.patch("builtins.print"):
            self.assertEqual(ss.main(["x.json"]), 1)


class TestMainWithFirestore(unittest.TestCase):
    """main.py 전체 흐름 + 가짜 Firestore (test_flow 의 가짜 모으기·AI 부품 재사용)."""

    def run_main(self, client, key='{"type": "service_account"}', argv=(), naver=None, collect=None, search=None):
        tf = test_flow
        collect = collect or (lambda kws: ([], False))
        search = search or (lambda kw, display=None: [])   # 다른 분야 한 줄 검색 - 진짜 네이버에 가지 않게
        tmp = tempfile.mkdtemp()
        import config
        import main
        with mock.patch.dict(os.environ, {ss.ENV_KEY: key, "VAPID_PRIVATE_KEY": "", "VAPID_SUBJECT": ""}),              mock.patch.object(ss, "connect", lambda: client),              mock.patch.object(config, "OUTPUT_DIR", Path(tmp)),              mock.patch.object(main, "fetch_google_top", tf.fake_groups),              mock.patch.object(main, "fetch_google_trends", tf.fake_trends),              mock.patch.object(main, "load_user_trends", lambda: []),              mock.patch.object(main, "decode", lambda u: (u.replace("news.google.com/rss/articles", "press.example"), True)),              mock.patch.object(main, "extract_text", lambda u: (MARK * 40, "ok")),              mock.patch.object(main, "naver_keys", lambda: naver), mock.patch.object(main, "collect_naver", collect),              mock.patch.object(main, "naver_search", search),              mock.patch.object(main.AiClient, "has_key", staticmethod(lambda: True)),              mock.patch.object(main.AiClient, "generate_json", tf.fake_ai),              mock.patch("builtins.print"):
            code = main.main(list(argv))
        files = sorted(Path(tmp).glob("run_*.json"))
        return code, json.loads(files[-1].read_text(encoding="utf-8")), sorted(Path(tmp).glob("run_*.md"))

    def test_no_firestore_option(self):
        c = FakeClient()
        code, doc, _ = self.run_main(c, argv=["--no-firestore"])
        self.assertEqual(code, 0)
        self.assertEqual(c.docs, {})
        self.assertEqual(doc["trial"]["firestore"], "skipped")

    def test_saved_to_firestore_and_file(self):
        c = FakeClient()
        code, doc, mds = self.run_main(c)
        self.assertEqual(code, 0)
        rid = doc["run"]["runId"]
        self.assertEqual(sorted(c.docs), [f"editions/{rid}", f"runs/{rid}"])
        self.assertEqual(c.writes[0], ("set", f"runs/{rid}"))                # 시작할 때 running 1번
        self.assertEqual(c.docs[f"runs/{rid}"]["status"], "success")         # 끝날 때 고쳐 씀
        self.assertEqual(c.docs[f"runs/{rid}"]["push"]["result"], "skipped")  # VAPID 열쇠 없음 -> 알림 건너뜀
        self.assertEqual(doc["run"]["push"], None)                           # 파일은 알림 단계 전 모양
        self.assertEqual(doc["trial"]["firestore"], "saved")
        self.assertEqual(len(mds), 1)                                         # 파일 저장도 그대로
        self.assertNotIn(MARK.strip(), json.dumps(c.docs, ensure_ascii=False, default=str))

    def test_firestore_failure_keeps_file_and_warns(self):
        code, doc, mds = self.run_main(FakeClient(fail_commit=True))
        self.assertEqual(code, 1)
        self.assertEqual(len(mds), 1)
        self.assertIn("FIRESTORE_SAVE_FAILED", [w["code"] for w in doc["run"]["warnings"]])
        self.assertEqual(doc["run"]["errorMessage"], "Firestore 저장 오류 (RuntimeError)")
        self.assertEqual(doc["trial"]["firestore"], "failed")

    def test_no_key_skips(self):
        c = FakeClient()
        code, doc, _ = self.run_main(c, key="")
        self.assertEqual(code, 0)
        self.assertEqual(c.docs, {})
        self.assertEqual(doc["trial"]["firestore"], "skipped")


VALID = {"firstCategory": "it", "deepCategory": "it_ai", "secondCategory": "sports",
         "updatedAt": datetime(2026, 11, 16), "schemaVersion": 1}
NAVER = ("id", "secret")


class TestSettingsCheck(unittest.TestCase):
    """06 3-1 값 검사 · 8-2 R9 (check_settings 단독)."""

    def test_valid(self):
        self.assertEqual(ss.check_settings(VALID), ({"first": "it", "deep": "it_ai", "second": "sports"}, ""))

    def test_each_rule(self):
        cases = {
            "firstCategory 없는 코드": dict(VALID, firstCategory="games"),
            "secondCategory 없는 코드": dict(VALID, secondCategory="it_ai"),        # 깊은 분야 코드는 큰 분야가 아님
            "deepCategory 불일치": dict(VALID, deepCategory="science_space"),     # 다른 큰 분야 소속
            "secondCategory 가 firstCategory 와 같음": dict(VALID, secondCategory="it"),
        }
        for why, data in cases.items():
            with self.subTest(why):
                self.assertEqual(ss.check_settings(data), (None, why))

    def test_missing_field_or_bad_shape(self):
        self.assertEqual(ss.check_settings({k: v for k, v in VALID.items() if k != "deepCategory"}),
                         (None, "deepCategory 불일치"))
        self.assertEqual(ss.check_settings(dict(VALID, firstCategory=None)), (None, "firstCategory 없는 코드"))
        self.assertEqual(ss.check_settings("it"), (None, "문서 모양이 맞지 않음"))

    def test_read_settings(self):
        self.assertEqual(ss.FirestoreStore(FakeClient(settings=VALID)).read_all_settings(), [(UID, VALID)])
        self.assertEqual(ss.FirestoreStore(FakeClient()).read_all_settings(), [])
        with self.assertRaises(ss.StoreError) as cm:
            ss.FirestoreStore(FakeClient(fail_read=True)).read_all_settings()
        self.assertEqual(str(cm.exception), "Firestore 읽기 오류 (ConnectionError)")


class TestMainReadsSettings(unittest.TestCase):
    """main.py 가 settings/{uid} 들을 읽어 그 분야만 처리하는지 (FR-01-2, 06 3-1·3-2 categoriesUsed·4-6)."""

    run_main = TestMainWithFirestore.run_main   # 같은 가짜 부품 (상속하면 위 시험이 두 번 돌아서 빌려 씀)

    def run_with(self, client, **kw):
        seen: list = []

        def collect(kws):
            seen.append(list(kws))
            return [], False
        code, doc, _ = self.run_main(client, naver=NAVER, collect=collect, **kw)
        codes = [w["code"] for w in doc["run"]["warnings"]]
        return code, doc, seen, codes

    def assert_today_only(self, doc, seen, client):
        self.assertEqual(seen, [])                                             # 네이버 검색 안 함
        self.assertIsNone(doc["run"]["categoriesUsed"])                        # 분야 없음 -> null (06 3-2)
        self.assertEqual(doc["run"]["pageResults"]["interest"]["result"], "empty")
        self.assertEqual(doc["run"]["pageResults"]["recommend"]["result"], "empty")
        self.assertEqual({a["page"] for a in doc["edition"]["articles"]}, {"today"})
        rid = doc["run"]["runId"]
        self.assertIsNone(client.docs[f"runs/{rid}"]["categoriesUsed"])

    def test_valid_settings_used(self):
        c = FakeClient(settings=VALID)
        code, doc, seen, codes = self.run_with(c)
        self.assertEqual(code, 0)
        self.assertEqual(seen[0], ["인공지능", "AI", "생성형 AI"])                # 관심 분야: it_ai 키워드로 검색
        self.assertEqual(seen[1:], [["축구"], ["프로야구"], ["농구"], ["올림픽"]])  # 추천 뉴스: sports 깊은 분야마다 대표 키워드 1개
        used = {"interest": ["it_ai"], "recommend": ["sports"], "deferred": {"interest": [], "recommend": []},
                "users": 1}                                                    # 06 3-2 다중 사용자 모양 (2026-11-27)
        self.assertEqual(doc["run"]["categoriesUsed"], used)
        rid = doc["run"]["runId"]
        self.assertEqual(c.docs[f"runs/{rid}"]["categoriesUsed"], used)
        self.assertEqual(c.writes[0], ("set", f"runs/{rid}"))                # running 기록에도 이미 들어감
        self.assertFalse({"NO_SETTINGS", "SETTINGS_INVALID", "PAGE_SKIPPED"} & set(codes))
        self.assertEqual(c.docs[f"settings/{UID}"], VALID)                     # 설정 문서는 읽기만

    def test_missing_settings_today_only(self):
        c = FakeClient()
        code, doc, seen, codes = self.run_with(c)
        self.assertEqual(code, 0)
        self.assertIn("NO_SETTINGS", codes)
        self.assertEqual(doc["run"]["status"], "success")                     # 고장 아님 -> 성공
        self.assert_today_only(doc, seen, c)

    def test_invalid_settings_like_missing(self):
        for bad in (dict(VALID, firstCategory="games"), dict(VALID, deepCategory="science_space"),
                    dict(VALID, secondCategory="it")):
            with self.subTest(bad=bad):
                c = FakeClient(settings=bad)
                code, doc, seen, codes = self.run_with(c)
                self.assertEqual(code, 0)
                self.assertIn("SETTINGS_INVALID", codes)
                self.assertNotIn("NO_SETTINGS", codes)
                self.assertEqual(doc["run"]["status"], "success")
                self.assert_today_only(doc, seen, c)

    def test_read_error_today_only_partial(self):
        c = FakeClient(settings=VALID, fail_read=True)
        code, doc, seen, codes = self.run_with(c)
        self.assertEqual(code, 0)                                              # 저장은 됐으므로 실행 실패 아님
        self.assertIn("PAGE_SKIPPED", codes)
        self.assertEqual(doc["run"]["status"], "partial")                     # 시험 기본 분야로 대신하지 않음
        self.assert_today_only(doc, seen, c)
        detail = next(w["detail"] for w in doc["run"]["warnings"] if w["code"] == "PAGE_SKIPPED")
        self.assertNotIn("secret", detail)

    def test_no_firestore_uses_trial_defaults(self):
        import config
        c = FakeClient()
        code, doc, seen, codes = self.run_with(c, argv=["--no-firestore"])
        self.assertEqual(code, 0)
        self.assertEqual(c.docs, {})
        self.assertEqual(doc["run"]["categoriesUsed"],
                         {"interest": [config.TRIAL_DEEP], "recommend": [config.TRIAL_SECOND],
                          "deferred": {"interest": [], "recommend": []}, "users": 1})
        self.assertEqual(seen[0], config.deep_keywords(config.TRIAL_DEEP))
        self.assertEqual(seen[1:], [[kws[0]] for _n, kws in config.CATEGORIES[config.TRIAL_SECOND]["deep"].values()])
        self.assertNotIn("NO_SETTINGS", codes)


if __name__ == "__main__":
    unittest.main()
