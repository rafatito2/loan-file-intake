"""Normal path: synthetic case L-0413, Rosa Castillo, whose six documents are all correct.
Everything is filed on the cédula, nothing is held or flagged, no follow-up is needed, and the
summary is issued as version 1 once the analyst enters capacity and the APC result."""
import os
import unittest
from unittest import mock

from intake import checker, db, extraction, followups, pipeline, resolver, review, seed, simulator, summary, validator
from intake.fake_model import FakeModel
from intake.gateway import Gateway
from tests.test_intake import deliver

CASE, ANALYST, ASSISTANT = "L-0413", "anl-jorge", "asst-maria"


def l0413():
    conn = seed.load(db.connect())
    docs = {}
    for n, payload in simulator.notifications("l0413").items():
        doc, _ = deliver(conn, payload)
        docs[n] = pipeline.process(conn, doc["id"], Gateway(FakeModel()))
    return conn, docs


class NormalPath(unittest.TestCase):                  # FR-1 to FR-14 on a clean file
    def setUp(self):
        clock = mock.patch.dict(os.environ, {"INTAKE_TODAY": "2026-05-08"})   # the documents are dated May 2026
        clock.start()
        self.addCleanup(clock.stop)
        self.conn, self.docs = l0413()
        self.addCleanup(self.conn.close)

    def test_all_six_filed_on_the_cedula_and_nothing_held(self):
        self.assertEqual({d["status"] for d in self.docs.values()}, {"filed"})
        self.assertEqual({d["case_id"] for d in self.docs.values()}, {CASE})
        self.assertEqual({d["filed_by"] for d in self.docs.values()}, {"system:intake"})
        self.assertEqual(resolver.queue(self.conn, ASSISTANT), [])
        self.assertEqual(sorted(extraction.doc_type(d) for d in self.docs.values()),
                         sorted(["cedula", "pay_stub", "css_record", "employment_letter", "utility_bill",
                                 "apc_authorization"]))

    def test_no_flag_of_any_kind(self):                         # NFR-7: no false alarm on a clean file
        self.assertEqual([f for f in checker.flags(self.conn, CASE) if f["status"] != "cleared"], [])
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM flags WHERE status = 'open'").fetchone()[0], 0)

    def test_no_follow_up_needed(self):
        self.assertEqual(followups.open_items(self.conn, CASE), [])
        with self.assertRaises(ValueError):
            followups.draft(self.conn, ASSISTANT, CASE, Gateway(FakeModel()))

    def test_ready_for_the_analyst_without_anyone_touching_it(self):
        self.assertEqual(review.case_row(self.conn, CASE)["stage"], "ready_for_analyst")
        self.assertEqual(review.gate(self.conn, CASE), ["capacity is not entered", "APC result is not entered"])

    def test_summary_issued_as_version_1(self):
        for field, value in (("capacity", "B/. 275.00 al mes"), ("apc_result", "Sin morosidad")):
            review.enter(self.conn, ANALYST, CASE, field, value, review.case_row(self.conn, CASE)["revision"])
        s = summary.issue(self.conn, ANALYST, CASE)
        self.assertEqual((s["version"], review.case_row(self.conn, CASE)["stage"]), (1, "summary_issued"))
        self.assertIn("<h2>Conflictos y decisiones</h2>\n<p>Ninguno.</p>", s["content"])
        self.assertIn("<h2>Pendientes</h2>\n<p>Ninguno.</p>", s["content"])
        self.assertIn("6 meses", s["content"])
        for f in s["figures"]:
            doc = extraction.get_document(self.conn, f["document"])
            self.assertIsNone(validator.check(f, extraction.pages_of(self.conn, doc)), f)

    def test_same_documents_are_expired_when_checked_months_later(self):   # R-5 still applies
        flags = checker.check_case(self.conn, "system:intake", CASE, as_of=checker.date(2026, 12, 1))
        self.assertEqual(sorted(f["kind"] for f in flags if f["status"] == "open"), ["expired"] * 3)

    def test_the_other_case_is_untouched(self):                 # nothing crosses between cases
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM documents WHERE case_id = 'L-0412'").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
