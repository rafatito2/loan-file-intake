"""Increment 3 (Filing): Case Resolver and held queue.
Done when: S2 and S3 pass (FR-5, FR-6)."""
import os
import tempfile
import unittest

from intake import audit, cases, db, extraction, pipeline, resolver, seed
from intake.access import AccessDenied
from intake.fake_model import FakeModel
from intake.gateway import Gateway
from tests.test_extraction import Scripted
from tests.test_intake import deliver, deliver_all
from intake import simulator


def l0412(before=None):
    """Seeded store with W1 to W7 delivered and processed. before(conn) runs ahead of processing."""
    conn = seed.load(db.connect())
    if before:
        before(conn)
    docs = deliver_all(conn)
    for d in docs.values():
        pipeline.process(conn, d["id"], Gateway(FakeModel()))
    return conn, {w: extraction.get_document(conn, d["id"]) for w, d in docs.items()}


class Filing(unittest.TestCase):                      # R-4, FR-5, S2
    def setUp(self):
        self.conn, self.docs = l0412()
        self.addCleanup(self.conn.close)

    def test_own_documents_filed_on_cedula(self):
        for w in ("W2", "W4", "W5"):
            d = self.docs[w]
            self.assertEqual((d["status"], d["case_id"], d["filed_by"]), ("filed", "L-0412", "system:intake"), w)

    def test_w6_held_although_chat_and_surname_match(self):     # S2
        d = self.docs["W6"]
        self.assertEqual((d["status"], d["case_id"]), ("held", None))
        self.assertEqual(d["hold_reason"], "cedula matches no open case")

    def test_zero_wrong_case_filings(self):
        for d in resolver.case_documents(self.conn, "asst-maria", "L-0412"):
            for v in extraction.values(self.conn, d["id"], "cedula"):
                self.assertEqual(v["value"], "8-888-4412", d["id"])

    def test_name_and_chat_never_file(self):                     # W7: name and chat point to Ana
        d = self.docs["W7"]
        self.assertEqual((d["status"], d["hold_reason"]), ("held", "no cedula on the document"))

    def test_duplicate_not_filed(self):
        self.assertEqual(self.docs["W3"]["status"], "duplicate")

    def test_duplicate_caught_after_the_first_copy_was_filed(self):   # R-1, FR-2
        conn = seed.load(db.connect())
        self.addCleanup(conn.close)
        notes = simulator.notifications()
        w2 = pipeline.process(conn, deliver(conn, notes["W2"])[0]["id"], Gateway(FakeModel()))
        w3 = pipeline.process(conn, deliver(conn, notes["W3"])[0]["id"], Gateway(FakeModel()))
        self.assertEqual((w2["status"], w3["status"], w3["duplicate_of"]), ("filed", "duplicate", w2["id"]))

    def test_file_already_in_the_case_sent_from_another_chat_is_a_duplicate(self):   # FR-2 across chats
        conn = seed.load(db.connect())
        self.addCleanup(conn.close)
        note = simulator.notifications()["W2"]                    # Ana's pay stub, first from another chat
        other = dict(note, message_id="other-chat-W2", chat="chat-50760000999", phone="+507 6000-0999")
        first = pipeline.process(conn, deliver(conn, other)[0]["id"], Gateway(FakeModel()))
        again = pipeline.process(conn, deliver(conn, note)[0]["id"], Gateway(FakeModel()))
        self.assertEqual((first["status"], first["case_id"]), ("filed", "L-0412"))
        self.assertEqual((again["status"], again["duplicate_of"], again["case_id"]), ("duplicate", first["id"], None))
        self.assertEqual(len(resolver.case_documents(conn, "asst-maria", "L-0412")), 1)
        [entry] = audit.export(conn, "L-0412")[-1:]
        self.assertEqual((entry["action"], entry["target"]), ("document.duplicate", again["id"]))

    def test_same_file_for_a_cedula_with_no_case_is_held_each_time(self):            # no case, so no duplicate
        conn = seed.load(db.connect())
        self.addCleanup(conn.close)
        note = simulator.notifications()["W6"]                    # the relative's pay stub
        other = dict(note, message_id="other-chat-W6", chat="chat-50760000999")
        docs = [pipeline.process(conn, deliver(conn, n)[0]["id"], Gateway(FakeModel())) for n in (note, other)]
        self.assertEqual([d["status"] for d in docs], ["held", "held"])

    def test_cedula_on_two_open_cases_is_held(self):
        conn, docs = l0412(lambda c: cases.create_case(c, "mgr-elena", "L-0499", "8-888-4412",
                                                       "Ana Rodríguez", "private_sector"))
        self.addCleanup(conn.close)
        self.assertEqual((docs["W2"]["status"], docs["W2"]["hold_reason"]),
                         ("held", "cedula matches several cases"))

    def test_filing_logged_with_case(self):
        entries = [e for e in audit.export(self.conn, "L-0412") if e["action"] == "document.file"]
        self.assertEqual(sorted(e["target"] for e in entries),
                         sorted(self.docs[w]["id"] for w in ("W2", "W4", "W5")))

    def test_processing_twice_has_no_extra_effect(self):         # I-2
        before = self.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        for d in self.docs.values():
            pipeline.process(self.conn, d["id"], Gateway(FakeModel()))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], before)


class HeldQueue(unittest.TestCase):                   # FR-6, S3
    def setUp(self):
        self.conn, self.docs = l0412()
        self.addCleanup(self.conn.close)

    def test_w1_held_with_l0412_suggested(self):
        held = {d["id"]: d for d in resolver.queue(self.conn, "asst-maria")}
        w1 = held[self.docs["W1"]["id"]]
        self.assertEqual((w1["hold_reason"], w1["suggested_case"]), ("cedula unreadable", "L-0412"))
        self.assertEqual(set(held), {self.docs[w]["id"] for w in ("W1", "W6", "W7")})

    def test_w1_filed_in_one_logged_action(self):               # S3
        w1 = self.docs["W1"]["id"]
        d = resolver.file_held(self.conn, "asst-maria", w1, "L-0412")
        self.assertEqual((d["status"], d["case_id"], d["filed_by"]), ("filed", "L-0412", "asst-maria"))
        entry = [e for e in audit.export(self.conn, "L-0412") if e["action"] == "document.file_held"][-1]
        self.assertEqual((entry["user_id"], entry["target"]), ("asst-maria", w1))
        self.assertTrue(entry["at"])
        self.assertNotIn(w1, [q["id"] for q in resolver.queue(self.conn, "asst-maria")])

    def test_retake_flag_follows_the_document_into_the_case(self):
        w1 = self.docs["W1"]["id"]
        resolver.file_held(self.conn, "asst-maria", w1, "L-0412")
        self.assertEqual([f["case_id"] for f in extraction.retake_flags(self.conn, w1)], ["L-0412"])

    def test_other_assistant_cannot_see_or_file(self):          # NFR-4
        self.assertEqual(resolver.queue(self.conn, "asst-pedro"), [])
        with self.assertRaises(AccessDenied):
            resolver.file_held(self.conn, "asst-pedro", self.docs["W1"]["id"], "L-0412")
        with self.assertRaises(AccessDenied):
            resolver.file_held(self.conn, "anl-jorge", self.docs["W1"]["id"], "L-0412")

    def test_manager_sees_every_held_document(self):
        self.assertEqual(len(resolver.queue(self.conn, "mgr-elena")), 3)

    def test_only_held_documents_can_be_filed_by_hand(self):
        with self.assertRaises(ValueError):
            resolver.file_held(self.conn, "asst-maria", self.docs["W2"]["id"], "L-0412")

    def test_failed_extraction_shows_in_queue(self):            # S7
        conn = seed.load(db.connect())
        self.addCleanup(conn.close)
        doc, _ = deliver(conn, simulator.notifications()["W5"])
        pipeline.process(conn, doc["id"], Gateway(Scripted(TimeoutError())))
        self.assertEqual([(q["id"], q["status"]) for q in resolver.queue(conn, "asst-maria")],
                         [(doc["id"], "extraction_failed")])


class Restart(unittest.TestCase):                     # NFR-10
    def test_documents_left_half_way_are_picked_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "intake.sqlite3")
            conn = seed.load(db.connect(path))
            docs = deliver_all(conn)
            pipeline.process(conn, docs["W2"]["id"], Gateway(FakeModel()))
            conn.close()                                         # restart before W4 to W7 are processed
            conn = db.connect(path)
            pipeline.process_pending(conn, Gateway(FakeModel()))
            statuses = {w: extraction.get_document(conn, d["id"])["status"] for w, d in docs.items()}
            conn.close()
        self.assertEqual(statuses, {"W1": "held", "W2": "filed", "W3": "duplicate", "W4": "filed",
                                    "W5": "filed", "W6": "held", "W7": "held"})


if __name__ == "__main__":
    unittest.main()
