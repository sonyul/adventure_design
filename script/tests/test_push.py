"""웹 푸시 시험 (push.py) - 진짜 Firestore·웹 푸시 없이 가짜 부품으로.

검사 기준: 08 ADR-013, 07 2-7 (내용·TTL·응답별 처리), 06 3-9 D8 `pushSubs`·5-2 판단 순서·3-2 `runs.push`.
실제 알림은 보내지 않는다 (VAPID 열쇠도 시험 중에 새로 만든 가짜 열쇠).
실행 (script 폴더에서): .\\.venv\\Scripts\\python.exe -m unittest discover -s tests -v
"""
import base64
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main  # noqa: E402
import push  # noqa: E402
import settings_store as ss  # noqa: E402
from push import KST  # noqa: E402

EP_APPLE = "https://web.push.apple.com/QKsecretTokenPart1234567890"
EP_GONE = "https://web.push.apple.com/GONEsecretToken"
EP_ERR = "https://web.push.apple.com/ERRsecretToken"
EP_SLOW = "https://web.push.apple.com/SLOWsecretToken"
P256 = "BPublicKeyOfBrowser_p256dh_value"
AUTH = "authSecretValue"


# ---------------- 가짜 Firestore (컬렉션 읽기·고치기·지우기·정렬) ----------------
class Snap:
    def __init__(self, doc_id, data):
        self.id, self._data = doc_id, data

    def to_dict(self):
        return dict(self._data)


class Ref:
    def __init__(self, db, coll, doc_id):
        self.db, self.coll, self.id = db, coll, doc_id

    def update(self, data):
        if self.db.fail_update:
            raise RuntimeError("update failed")
        self.db.log.append(("update", f"{self.coll}/{self.id}"))
        self.db.data[self.coll][self.id].update(data)

    def delete(self):
        self.db.log.append(("delete", f"{self.coll}/{self.id}"))
        self.db.data[self.coll].pop(self.id, None)


class Query:
    def __init__(self, db, coll, order=None, desc=False, n=None):
        self.db, self.coll, self.order, self.desc, self.n = db, coll, order, desc, n

    def order_by(self, field, direction="ASCENDING"):
        return Query(self.db, self.coll, field, direction == "DESCENDING", self.n)

    def limit(self, n):
        return Query(self.db, self.coll, self.order, self.desc, n)

    def stream(self):
        if self.db.fail_stream:
            raise RuntimeError("stream failed")
        items = list(self.db.data.get(self.coll, {}).items())
        if self.order:
            items.sort(key=lambda kv: kv[1][self.order], reverse=self.desc)
        if self.n is not None:
            items = items[:self.n]
        return [Snap(k, v) for k, v in items]

    def document(self, doc_id):
        return Ref(self.db, self.coll, doc_id)


class FakeDB:
    def __init__(self, subs=None, editions=None):
        self.data = {"pushSubs": subs or {}, "editions": editions or {}}
        self.log, self.fail_stream, self.fail_update = [], False, False

    def collection(self, name):
        self.data.setdefault(name, {})
        return Query(self, name)


def sub(endpoint=EP_APPLE, last=None):
    return {"endpoint": endpoint, "keys": {"p256dh": P256, "auth": AUTH},
            "createdAt": datetime(2026, 11, 10, 20, 0, tzinfo=KST), "updatedAt": datetime(2026, 11, 12, 7, 3, tzinfo=KST),
            "schemaVersion": 1, "lastSentArticleId": last, "lastSentAt": None}


def edition(eid="20261112-0622", notify="20261112-0622_today_2"):
    def art(page, order, carried=None):
        return {"articleId": f"{eid}_{page}_{order}", "page": page, "order": order,
                "hookLine": f"{page}{order} 한 줄", "carriedFrom": carried}
    return {"editionId": eid, "slot": "morning", "createdAt": datetime(2026, 11, 12, 6, 30, tzinfo=KST),
            "notifyArticleId": notify,
            "articles": [art("today", 1), art("today", 2), art("interest", 1)]}


# ---------------- 가짜 웹 푸시 ----------------
class FakeResp:
    def __init__(self, code):
        self.status_code, self.text, self.headers = code, "server said something", {}


class FakeWebPushException(Exception):
    def __init__(self, code):
        super().__init__(f"Push failed: {code}")
        self.response = FakeResp(code)


class FakeTimeout(Exception):
    pass


class FakeWebPush:
    """endpoint 별로 정해진 답: 201 / 410 / 404 / 500 / 시간 초과."""
    def __init__(self, codes=None):
        self.codes, self.calls = codes or {}, []

    def __call__(self, **kw):
        self.calls.append(kw)
        code = self.codes.get(kw["subscription_info"]["endpoint"], 201)
        if code == "timeout":
            raise FakeTimeout()
        if code >= 300:
            raise FakeWebPushException(code)
        return FakeResp(code)


def make_key():
    """시험 중에만 쓰는 새 VAPID 열쇠 (실제 열쇠와 무관) -> (base64url 원시값, PEM 글자)."""
    from py_vapid import Vapid02
    v = Vapid02()
    v.generate_keys()
    raw = v.private_key.private_numbers().private_value.to_bytes(32, "big")
    return base64.urlsafe_b64encode(raw).decode().rstrip("="), v.private_pem().decode()


RAW_KEY, PEM_KEY = make_key()
ENV = {"VAPID_PRIVATE_KEY": RAW_KEY, "VAPID_SUBJECT": "mailto:test@example.com"}
STARTED = datetime(2026, 11, 12, 6, 22, tzinfo=KST)


def run_send(db, ed=None, env=ENV, wp=None, now=datetime(2026, 11, 12, 7, 5, tzinfo=KST), trigger="schedule",
             **kw):
    wp = wp if wp is not None else FakeWebPush()
    logs, sleeps = [], []
    with mock.patch.dict(os.environ, env):
        res, warns = push.send_edition(db, ed if ed is not None else edition(), slot="morning", started=STARTED,
                                       trigger=trigger, webpush_fn=wp, now_fn=lambda: now,
                                       sleep_fn=sleeps.append, log=logs.append, **kw)
    return res, warns, wp, logs, sleeps


NO_ENV = {"VAPID_PRIVATE_KEY": "", "VAPID_SUBJECT": ""}


class TestSend(unittest.TestCase):
    def test_no_keys_skips(self):
        db = FakeDB({"u1": sub()})
        res, warns, wp, logs, _ = run_send(db, env=NO_ENV)
        self.assertEqual(res["result"], "skipped")
        self.assertEqual(warns, [])
        self.assertEqual(wp.calls, [])
        self.assertEqual(db.log, [])
        self.assertIn("알림 건너뜀", logs[0])

    def test_sends_payload_and_records(self):
        db = FakeDB({"u1": sub()})
        res, warns, wp, _, _ = run_send(db)
        self.assertEqual(warns, [])
        self.assertEqual((res["result"], res["sent"], res["subscriptions"]), ("sent", 1, 1))
        call = wp.calls[0]
        self.assertEqual(json.loads(call["data"]), {
            "title": "today2 한 줄", "body": "", "articleId": "20261112-0622_today_2",
            "url": "/#/article/20261112-0622_today_2", "icon": "/icons/icon-192.png"})
        self.assertEqual(call["ttl"], 3600)
        self.assertEqual(call["vapid_claims"], {"sub": "mailto:test@example.com"})
        self.assertEqual(call["subscription_info"], {"endpoint": EP_APPLE, "keys": {"p256dh": P256, "auth": AUTH}})
        d = db.data["pushSubs"]["u1"]
        self.assertEqual(d["lastSentArticleId"], "20261112-0622_today_2")
        self.assertEqual(d["lastSentAt"], datetime(2026, 11, 12, 7, 5, tzinfo=KST))
        self.assertEqual(d["endpoint"], EP_APPLE)                   # 웹앱이 쓴 칸은 그대로

    def test_duplicate_not_sent_but_force_sends(self):
        db = FakeDB({"u1": sub(last="20261112-0622_today_2")})
        res, _, wp, _, sleeps = run_send(db, now=datetime(2026, 11, 12, 6, 40, tzinfo=KST))
        self.assertEqual((res["result"], res["duplicate"], res["sent"]), ("duplicate", 1, 0))
        self.assertEqual(wp.calls, [])
        self.assertEqual(sleeps, [])                                # 보낼 것이 없으면 기다리지도 않음
        res, _, wp, _, _ = run_send(db, force=True)
        self.assertEqual((res["result"], res["sent"]), ("sent", 1))
        self.assertEqual(len(wp.calls), 1)

    def test_new_article_sent_even_if_old_recorded(self):
        db = FakeDB({"u1": sub(last="20261111-1822_today_1")})
        res, _, _, _, _ = run_send(db)
        self.assertEqual(res["sent"], 1)

    def test_410_and_404_delete_subscription(self):
        db = FakeDB({"a": sub(EP_GONE), "b": sub(EP_APPLE), "c": sub(EP_ERR)})
        res, warns, _, _, _ = run_send(db, wp=FakeWebPush({EP_GONE: 410, EP_ERR: 404}))
        self.assertEqual(sorted(db.data["pushSubs"]), ["b"])
        self.assertEqual((res["result"], res["sent"], res["expired"], res["failed"]), ("partial", 1, 2, 0))
        self.assertEqual(sorted(w["detail"] for w in warns if w["code"] == "PUSH_EXPIRED"), ["404", "410"])

    def test_other_failures_only_warn(self):
        db = FakeDB({"a": sub(EP_ERR), "b": sub(EP_SLOW)})
        res, warns, _, _, _ = run_send(db, wp=FakeWebPush({EP_ERR: 500, EP_SLOW: "timeout"}))
        self.assertEqual(sorted(db.data["pushSubs"]), ["a", "b"])  # 지우지 않음
        self.assertIsNone(db.data["pushSubs"]["a"]["lastSentArticleId"])
        self.assertEqual((res["result"], res["failed"]), ("failed", 2))
        self.assertEqual(sorted((w["code"], w["detail"]) for w in warns),
                         [("PUSH_FAILED", "500"), ("PUSH_FAILED", "FakeTimeout")])

    def test_no_subscription(self):
        res, warns, wp, _, _ = run_send(FakeDB())
        self.assertEqual(res["result"], "no_subscription")
        self.assertEqual([w["code"] for w in warns], ["PUSH_NO_SUBSCRIPTION"])
        self.assertEqual(wp.calls, [])

    def test_read_error_and_bad_sub_warn(self):
        db = FakeDB({"u1": sub()})
        db.fail_stream = True
        res, warns, _, _, _ = run_send(db)
        self.assertEqual((res["result"], warns[0]["code"]), ("failed", "PUSH_FAILED"))
        db = FakeDB({"u1": {"endpoint": "http://not-https", "keys": {}}, "u2": sub()})
        res, warns, _, _, _ = run_send(db)
        self.assertEqual((res["sent"], res["failed"], res["result"]), (1, 1, "partial"))

    def test_record_update_error_is_warning(self):
        db = FakeDB({"u1": sub()})
        db.fail_update = True
        res, warns, _, _, _ = run_send(db)
        self.assertEqual(res["sent"], 1)
        self.assertEqual(warns[0]["code"], "PUSH_FAILED")

    def test_logs_hide_endpoint_and_keys(self):
        db = FakeDB({"uid-1234567": sub(EP_APPLE), "uid-2": sub(EP_GONE)})
        res, warns, _, logs, _ = run_send(db, wp=FakeWebPush({EP_GONE: 410}))
        text = "\n".join(logs) + json.dumps(warns, ensure_ascii=False)
        for secret in ("secretToken", P256, AUTH, RAW_KEY, "uid-1234567"):
            self.assertNotIn(secret, text)
        self.assertIn("https://web.push.apple.com/QKse…", text)


class TestPickArticle(unittest.TestCase):
    def test_notify_then_today_first_then_front(self):
        self.assertEqual(push.pick_article(edition())["articleId"], "20261112-0622_today_2")
        self.assertEqual(push.pick_article(edition(notify=None))["articleId"], "20261112-0622_today_1")
        ed = edition(notify="no-such-id")
        ed["articles"] = [a for a in ed["articles"] if a["page"] != "today"]
        self.assertEqual(push.pick_article(ed)["articleId"], "20261112-0622_interest_1")
        ed["articles"][0]["carriedFrom"] = "20261111-1822"      # 복사해 온 기사는 후보 아님
        self.assertIsNone(push.pick_article(ed))
        self.assertIsNone(push.pick_article(None))

    def test_no_article_result(self):
        res, warns, wp, _, _ = run_send(FakeDB({"u1": sub()}), ed={"articles": []})
        self.assertEqual((res["result"], warns, wp.calls), ("no_article", [], []))

    def test_bad_article_id_refused(self):
        with self.assertRaises(push.PushError):
            push.build_payload({"articleId": "javascript:alert(1)", "hookLine": "x"})


class TestWaitTime(unittest.TestCase):
    def w(self, slot, hh, mm, trigger="schedule", start=STARTED):
        return push.wait_seconds(slot, start, datetime(2026, 11, 12, hh, mm, tzinfo=KST), trigger)

    def test_rules(self):
        self.assertEqual(self.w("morning", 6, 31), 29 * 60)       # 정각 전 -> 정각까지
        self.assertEqual(self.w("morning", 7, 0), 0)
        self.assertEqual(self.w("morning", 9, 20), 0)             # 예약이 늦어 이미 지남 -> 바로
        self.assertEqual(self.w("morning", 5, 0), 45 * 60)        # 최대 45분
        self.assertEqual(self.w("morning", 6, 31, trigger="manual"), 0)   # 수동 실행은 안 기다림
        self.assertEqual(self.w("evening", 18, 50), 10 * 60)
        self.assertEqual(self.w("noon", 11, 59, start=datetime(2026, 11, 12, 11, 22, tzinfo=KST)), 60)
        self.assertEqual(self.w("", 6, 31), 0)

    def test_waits_before_sending(self):
        db = FakeDB({"u1": sub()})
        res, _, wp, _, sleeps = run_send(db, now=datetime(2026, 11, 12, 6, 40, tzinfo=KST))
        self.assertEqual(sleeps, [20 * 60])
        self.assertEqual((res["waitedSec"], len(wp.calls)), (1200, 1))
        _, _, _, _, sleeps = run_send(FakeDB({"u1": sub()}), now=datetime(2026, 11, 12, 6, 40, tzinfo=KST),
                                      trigger="manual")
        self.assertEqual(sleeps, [])

    def test_quiet_hours_rule(self):
        q = lambda hh, mm=0, t="schedule": push.in_quiet_hours(datetime(2026, 11, 12, hh, mm, tzinfo=KST), t)
        self.assertTrue(q(3, 40))
        self.assertTrue(q(6, 59))
        self.assertTrue(q(22))
        self.assertFalse(q(7))
        self.assertFalse(q(21, 59))
        self.assertFalse(q(3, 40, "manual"))                      # 수동 실행은 늘 보냄

    def test_late_run_at_night_skips(self):
        db = FakeDB({"u1": sub()})
        res, _, wp, logs, sleeps = run_send(db, now=datetime(2026, 11, 12, 3, 40, tzinfo=KST))
        self.assertEqual((res["result"], wp.calls, sleeps, db.log), ("quiet_hours", [], [], []))
        self.assertTrue(any("밤·새벽" in m for m in logs))
        res, _, wp, _, _ = run_send(FakeDB({"u1": sub()}), now=datetime(2026, 11, 12, 3, 40, tzinfo=KST),
                                    trigger="manual")
        self.assertEqual((res["result"], len(wp.calls)), ("sent", 1))


class TestKeys(unittest.TestCase):
    def test_raw_pem_and_file_path(self):
        from py_vapid import Vapid02
        with mock.patch.dict(os.environ, ENV):
            self.assertIsInstance(push.load_vapid()[0], Vapid02)
        with mock.patch.dict(os.environ, dict(ENV, VAPID_PRIVATE_KEY=PEM_KEY)):
            self.assertIsInstance(push.load_vapid()[0], Vapid02)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "vapid_private.txt"
            f.write_text(RAW_KEY + "\n", encoding="utf-8")
            with mock.patch.dict(os.environ, dict(ENV, VAPID_PRIVATE_KEY=str(f))):
                key, subject = push.load_vapid()
            self.assertEqual(subject, "mailto:test@example.com")

    def test_missing_and_bad(self):
        with mock.patch.dict(os.environ, NO_ENV):
            self.assertIsNone(push.load_vapid())
        with mock.patch.dict(os.environ, dict(ENV, VAPID_SUBJECT="")):
            self.assertIsNone(push.load_vapid())
        bad = "NotAValidKeyButLooksSecret_xyz"
        with mock.patch.dict(os.environ, dict(ENV, VAPID_PRIVATE_KEY=bad)):
            with self.assertRaises(push.PushError) as cm:
                push.load_vapid()
        self.assertNotIn(bad, str(cm.exception))
        res, warns, wp, _, _ = run_send(FakeDB({"u1": sub()}), env=dict(ENV, VAPID_PRIVATE_KEY=bad))
        self.assertEqual((res["result"], warns[0]["code"], wp.calls), ("failed", "PUSH_FAILED", []))
        with mock.patch.dict(os.environ, dict(ENV, VAPID_SUBJECT="me@example.com")):
            with self.assertRaises(push.PushError):
                push.load_vapid()

    def test_real_pywebpush_signs_with_our_key(self):
        """진짜 pywebpush 로 암호화·서명까지 하고, 네트워크 대신 가짜 세션이 받는다 (실제 발송 없음)."""
        import pywebpush
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives import serialization
        recv = ec.generate_private_key(ec.SECP256R1())
        pub = recv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")   # noqa: E731
        s = {"endpoint": EP_APPLE, "keys": {"p256dh": b64(pub), "auth": b64(os.urandom(16))}}

        class Session:
            def __init__(self):
                self.posts = []

            def post(self, url, **kw):
                self.posts.append((url, kw))
                return FakeResp(201)
        sess = Session()

        def wp(**kw):
            return pywebpush.webpush(requests_session=sess, **kw)
        res, warns, _, _, _ = run_send(FakeDB({"u1": s}), wp=wp)
        self.assertEqual((res["result"], warns), ("sent", []))
        url, kw = sess.posts[0]
        self.assertEqual(url, EP_APPLE)
        self.assertEqual(kw["headers"]["ttl"], "3600")
        self.assertTrue(kw["headers"]["authorization"].startswith("vapid t="))


class TestCli(unittest.TestCase):
    def db(self, last=None):
        old = edition("20261111-1822")
        old["createdAt"] = datetime(2026, 11, 11, 18, 30, tzinfo=KST)
        return FakeDB({"u1": sub(last=last)}, {"20261111-1822": old, "20261112-0622": edition()})

    def cli(self, argv, db, env=ENV, wp=None):
        wp = wp if wp is not None else FakeWebPush()
        with mock.patch.dict(os.environ, env), mock.patch("builtins.print"):
            code = push.main(argv, client=db, webpush_fn=wp)
        return code, wp

    def test_test_sends_latest_now(self):
        db = self.db()
        code, wp = self.cli(["--test"], db)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(wp.calls[0]["data"])["articleId"], "20261112-0622_today_2")
        self.assertEqual(db.data["pushSubs"]["u1"]["lastSentArticleId"], "20261112-0622_today_2")

    def test_duplicate_then_force(self):
        db = self.db(last="20261112-0622_today_2")
        code, wp = self.cli(["--test"], db)
        self.assertEqual((code, wp.calls), (0, []))
        code, wp = self.cli(["--test", "--force"], db)
        self.assertEqual((code, len(wp.calls)), (0, 1))

    def test_dry_run_sends_nothing_without_vapid(self):
        db = self.db()
        code, wp = self.cli(["--test", "--dry-run"], db, env=NO_ENV)
        self.assertEqual((code, wp.calls, db.log), (0, [], []))

    def test_needs_vapid_and_test_flag(self):
        code, wp = self.cli(["--test"], self.db(), env=NO_ENV)
        self.assertEqual((code, wp.calls), (1, []))
        code, _ = self.cli([], self.db())
        self.assertEqual(code, 1)


class TestMainPushStep(unittest.TestCase):
    """main.py 의 웹 푸시 단계: 실행 기록(runs.push·warnings) 기록, 실패해도 계속."""

    class RunsDB(FakeDB):
        def __init__(self, subs):
            super().__init__(subs)
            self.data["runs"] = {}

    def make_run(self, db):
        run = main.Run()
        run.store = ss.FirestoreStore(db)
        db.data["runs"][run.run_id] = {"runId": run.run_id, "status": "success", "push": None, "warnings": []}
        return run

    def ed_for(self, run):
        e = edition(run.run_id, notify=f"{run.run_id}_today_1")
        for a in e["articles"]:
            a.update(sources=[{"press": "p", "title": "t", "url": "https://press.example/1", "linkType": "original",
                               "publishedAt": None, "extractResult": "ok"}], createdAt=None, words=[])
        return e

    def test_records_push_result(self):
        db = self.RunsDB({"u1": sub(), "u2": sub(EP_GONE)})
        run = self.make_run(db)
        wp = FakeWebPush({EP_GONE: 410})
        real = push.send_edition
        with mock.patch.dict(os.environ, dict(ENV, RUN_TRIGGER="manual")), mock.patch("builtins.print"), \
             mock.patch.object(push, "send_edition", lambda *a, **k: real(*a, webpush_fn=wp, **k)):
            main.push_step(run, self.ed_for(run), disabled=False)
        doc = db.data["runs"][run.run_id]
        self.assertEqual(doc["status"], "success")
        self.assertEqual((doc["push"]["result"], doc["push"]["sent"], doc["push"]["expired"]), ("partial", 1, 1))
        self.assertEqual(set(doc["push"]), set(ss.PUSH_FIELDS))
        self.assertIn("PUSH_EXPIRED", [w["code"] for w in doc["warnings"]])
        self.assertEqual(json.loads(wp.calls[0]["data"])["articleId"], f"{run.run_id}_today_1")

    def test_unexpected_error_is_only_warning(self):
        db = self.RunsDB({"u1": sub()})
        run = self.make_run(db)

        def boom(*a, **k):
            raise ValueError("x")
        with mock.patch.object(push, "send_edition", boom), mock.patch("builtins.print"):
            main.push_step(run, self.ed_for(run), disabled=False)
        self.assertEqual(run.push["result"], "failed")
        self.assertEqual(db.data["runs"][run.run_id]["warnings"][0]["code"], "PUSH_FAILED")

    def test_skipped_without_store_or_disabled(self):
        run = main.Run()
        with mock.patch("builtins.print"):
            main.push_step(run, {"articles": []}, disabled=False)
            main.push_step(run, {"articles": []}, disabled=True)
        self.assertIsNone(run.push)


if __name__ == "__main__":
    unittest.main()
