"""Increment 7, in part (Hardening): what the system has no way to do (FR-16, AI-2), a case left
alone does not change (NFR-8), and the work survives a restart (NFR-10).
The ten synthetic cases of AI-5 and the timings of NFR-1 are in test_testset.py."""
import inspect
import os
import tempfile
import unittest
from unittest import mock

from intake import access, checker, db, followups, pipeline, review, summary
from intake.fake_model import FakeModel
from intake.gateway import Gateway
from tests.test_followups import create_app, log
from tests.test_intake import TestClient
from tests.test_review import ANALYST, ASSISTANT, collected, flag, rev, reviewed

CREDIT_WORDS = ("approv", "aprob", "reject", "rechaz", "exception", "excepc", "authentic", "autentic",
                "fraud", "fake", "false", "score", "computed", "calculat")
HUMAN_ONLY = ("document.file", "document.set_aside", "document.type", "followup.send", "followup.edit",
              "flag.decide", "flag.note", "entry.set", "summary.issue", "question.ask", "question.answer")


class NoCreditDecision(unittest.TestCase):            # FR-16, AI-2
    def test_no_table_column_or_status_for_a_credit_decision(self):
        conn = db.connect()
        self.addCleanup(conn.close)
        schema = " ".join(r[0] for r in conn.execute("SELECT sql FROM sqlite_master WHERE sql IS NOT NULL")).lower()
        for word in CREDIT_WORDS:
            self.assertNotIn(word, schema, word)
        columns = [r["name"] for (t,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()
                   for r in conn.execute(f"PRAGMA table_info({t})")]
        self.assertFalse([c for c in columns if "capacity" in c or "apc" in c])   # only typed-in entries

    @unittest.skipIf(TestClient is None, "FastAPI not installed; run with .venv/bin/python")
    def test_no_endpoint_for_a_credit_decision_or_a_bulk_action(self):
        conn = db.connect()
        self.addCleanup(conn.close)
        paths = sorted({r.path for r in create_app(conn).routes})
        for word in CREDIT_WORDS + ("bulk", "all"):
            self.assertFalse([p for p in paths if word in p.lower()], word)
        self.assertEqual([p for p in paths if "send" in p], ["/followups/{followup_id}/send"])
        self.assertEqual([p for p in paths if "decide" in p],                   # one flag per call, API and page
                         ["/flags/{flag_id}/decide", "/ui/flags/{flag_id}/decide"])

    def test_the_model_gets_no_tools_and_no_way_to_act(self):
        self.assertEqual(list(inspect.signature(FakeModel.complete).parameters),
                         ["self", "prompt", "document", "timeout"])       # text in, text out
        self.assertEqual([n for n, _ in inspect.getmembers(Gateway, inspect.isfunction) if not n.startswith("_")],
                         ["draft", "extract"])
        for name in ("gateway.py", "gemini_model.py", "fake_model.py"):
            path = os.path.join(os.path.dirname(access.__file__), name)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    self.assertNotIn("tools=", f.read().replace(" ", ""), name)

    def test_the_pipeline_user_cannot_do_what_people_do(self):
        for action in HUMAN_ONLY:
            self.assertNotIn("system", access.PERMISSIONS[action], action)
        self.assertEqual(access.PERMISSIONS["followup.send"], {"assistant"})
        self.assertEqual(access.PERMISSIONS["flag.decide"], {"analyst"})
        self.assertEqual(access.PERMISSIONS["summary.issue"], {"analyst"})


class ModelChoice(unittest.TestCase):                 # Section 5.1: the fake model unless asked otherwise
    def test_fake_model_by_default_and_gemini_only_when_asked(self):
        from intake import gateway
        with mock.patch.dict(os.environ):
            os.environ.pop("INTAKE_MODEL", None)
            self.assertIsInstance(gateway.default_model(), FakeModel)
        with mock.patch.dict(os.environ, {"INTAKE_MODEL": "gemini"}), \
                mock.patch.dict("sys.modules", {"intake.gemini_model": mock.Mock(GeminiModel=lambda: "real")}):
            self.assertEqual(gateway.default_model(), "real")


def snapshot(conn):
    tables = ("cases", "documents", "flags", "followups", "outbox", "analyst_entries", "summaries", "questions")
    return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in tables}


class LeftAlone(unittest.TestCase):                   # NFR-8
    def test_a_case_left_untouched_for_a_day_does_not_change(self):
        conn, _ = collected()                                   # conflict open, capacity and APC missing
        self.addCleanup(conn.close)
        followups.draft(conn, ASSISTANT, "L-0412", Gateway(FakeModel()))
        before, entries = snapshot(conn), conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        tomorrow = (checker.today() + checker.date.resolution).isoformat()
        with mock.patch.dict(os.environ, {"INTAKE_TODAY": tomorrow}):
            for _ in range(3):                                  # the pipeline runs again and again
                checker.check_case(conn, "system:intake", "L-0412")
                pipeline.process_pending(conn, Gateway(FakeModel()))
                review.refresh(conn, "system:intake", "L-0412")
        self.assertEqual(snapshot(conn), before)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], entries)
        self.assertEqual(flag(conn, "conflict")["status"], "open")            # not closed by anyone
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)   # nothing sent

    def test_what_people_decided_stays_decided(self):
        conn, _ = reviewed()
        self.addCleanup(conn.close)
        before = snapshot(conn)
        for _ in range(3):
            checker.check_case(conn, "system:intake", "L-0412")
            review.refresh(conn, "system:intake", "L-0412")
        self.assertEqual(snapshot(conn), before)
        self.assertEqual(review.case_row(conn, "L-0412")["stage"], "analyst_reviewed")


class Restart(unittest.TestCase):                     # NFR-10
    def test_review_and_follow_up_survive_a_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "intake.sqlite3")
            memory, _ = collected()
            disk = db.connect(path)
            memory.backup(disk)                                  # the same state, now in a file
            memory.close()
            f = followups.draft(disk, ASSISTANT, "L-0412", Gateway(FakeModel()))
            review.decide(disk, ANALYST, flag(disk, "conflict")["id"], "verified", "HR call", rev(disk))
            before = snapshot(disk)
            disk.close()                                         # restart

            conn = db.connect(path)
            try:
                self.assertEqual(pipeline.process_pending(conn, Gateway(FakeModel())), [])
                self.assertEqual(snapshot(conn), before)
                self.assertEqual(followups.get(conn, f["id"])["status"], "drafted")   # still waiting for a person
                for field, value in (("capacity", "B/. 212.50 al mes"), ("apc_result", "Sin morosidad")):
                    review.enter(conn, ANALYST, "L-0412", field, value, rev(conn))
                self.assertEqual(summary.issue(conn, ANALYST, "L-0412")["version"], 1)
                self.assertEqual(len(log(conn, "summary.issue")), 1)
            finally:
                conn.close()                                     # Windows cannot delete an open file


if __name__ == "__main__":
    unittest.main()
