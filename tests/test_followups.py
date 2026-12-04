"""Increment 5 (Follow-ups): drafter, R-9, the assistant's edit and send, send simulator.
Done when: S4 passes; bad draft rejected (FR-11, AI-1, AI-3, NFR-8)."""
import json
import sqlite3
import unittest

from intake import audit, followups
from intake.access import AccessDenied
from intake.fake_model import FakeModel
from intake.gateway import Gateway
from tests.test_checks import s1
from tests.test_extraction import Recording, Scripted
from tests.test_filing import l0412
from tests import test_intake
from tests.test_intake import SECRET, TestClient

create_app = getattr(test_intake, "create_app", None)        # absent without the server packages
BAD = "Hola Ana, tu préstamo de B/. 5,000.00 está aprobado. Envía la autorización APC."


def log(conn, action):
    return [dict(r, after=json.loads(r["after"])) for r in conn.execute(
        "SELECT * FROM audit_log WHERE action = ? ORDER BY id", (action,))]


class S4FollowUp(unittest.TestCase):                  # S4, FR-11, NFR-8
    def setUp(self):
        self.conn, self.ids = s1()
        self.addCleanup(self.conn.close)
        self.f = followups.draft(self.conn, "asst-maria", "L-0412", Gateway(FakeModel()))

    def test_draft_lists_the_three_items_and_nothing_else(self):
        self.assertEqual([i["kind"] for i in self.f["items"]], ["missing", "retake", "incomplete"])
        self.assertEqual(self.f["status"], "drafted")
        lines = self.f["draft"].splitlines()
        self.assertEqual(len(lines), 5)                          # greeting, three items, closing
        self.assertIn("1) la autorización APC firmada", lines[1])
        self.assertIn("2) una foto nueva de tu cédula (en la anterior no se lee el número)", lines[2])
        self.assertIn("3) tu ficha de la CSS completa (faltan los meses de marzo y abril)", lines[3])
        self.assertEqual(followups.problems(self.conn, self.f["draft"], self.f["items"]), [])

    def test_unsent_until_the_assistant_sends(self):
        self.assertEqual(followups.outbox(self.conn, "asst-maria", "L-0412"), [])
        self.assertIsNone(self.f["sent_at"])
        sent = followups.send(self.conn, "asst-maria", self.f["id"])
        self.assertEqual((sent["status"], sent["sent_by"]), ("sent", "asst-maria"))
        self.assertTrue(sent["sent_at"])
        [message] = followups.outbox(self.conn, "asst-maria", "L-0412")
        self.assertEqual((message["chat"], message["text"], message["message_id"]),
                         ("chat-50760000412", self.f["draft"], sent["message_id"]))
        [entry] = log(self.conn, "followup.send")
        self.assertEqual((entry["user_id"], entry["after"]["chat"]), ("asst-maria", "chat-50760000412"))
        self.assertTrue(entry["at"])

    def test_assistant_edits_then_sends_the_edited_text(self):
        text = self.f["draft"].replace("Puedes enviarlos", "Cuando puedas, envíalos")
        edited = followups.edit(self.conn, "asst-maria", self.f["id"], text)
        self.assertEqual((edited["status"], edited["edited_by"], edited["draft"]),
                         ("edited", "asst-maria", self.f["draft"]))     # the draft itself is kept
        followups.send(self.conn, "asst-maria", self.f["id"])
        self.assertEqual(followups.outbox(self.conn, "asst-maria", "L-0412")[0]["text"], text)

    def test_edited_text_with_amount_or_blocked_word_refused(self):
        for text in ("Hola Ana, tu crédito de B/. 5,000.00 sigue en trámite.", "Hola Ana, estás aprobada.", " "):
            with self.assertRaises(ValueError):
                followups.edit(self.conn, "asst-maria", self.f["id"], text)
        self.assertEqual(followups.get(self.conn, self.f["id"])["status"], "drafted")
        self.assertEqual(len(log(self.conn, "followup.edit_refused")), 3)

    def test_plain_wording_of_an_amount_and_a_decision_refused(self):    # R-9: no B/., no decimals, a verb form
        text = "Hola Ana, tu préstamo de 5000 balboas ya lo aprobamos. Envía la autorización APC."
        with self.assertRaises(ValueError) as refused:
            followups.edit(self.conn, "asst-maria", self.f["id"], text)
        self.assertEqual(str(refused.exception), "contains an amount; blocked word: aprobamos")
        kept = followups.get(self.conn, self.f["id"])
        self.assertEqual((kept["status"], kept["final_text"]), ("drafted", None))
        self.assertEqual(log(self.conn, "followup.edit_refused")[-1]["after"]["problems"],
                         ["contains an amount", "blocked word: aprobamos"])

    def test_sent_once_only(self):
        followups.send(self.conn, "asst-maria", self.f["id"])
        with self.assertRaises(ValueError):
            followups.send(self.conn, "asst-maria", self.f["id"])
        with self.assertRaises(ValueError):
            followups.edit(self.conn, "asst-maria", self.f["id"], "Hola Ana.")
        self.assertEqual(len(followups.outbox(self.conn, "asst-maria", "L-0412")), 1)

    def test_only_the_case_assistant_sends(self):              # NFR-4, NFR-8
        for outsider in ("asst-pedro", "anl-jorge", "mgr-elena", "system:intake"):
            with self.assertRaises(AccessDenied):
                followups.send(self.conn, outsider, self.f["id"])
        self.assertEqual(followups.outbox(self.conn, "asst-maria", "L-0412"), [])
        self.assertEqual(followups.get(self.conn, self.f["id"])["status"], "drafted")

    def test_failed_send_stays_unsent_and_is_logged(self):     # I-8
        def down(conn, chat, text, followup_id, user_id):
            raise followups.SendFailed("provider unavailable")
        with self.assertRaises(followups.SendFailed):
            followups.send(self.conn, "asst-maria", self.f["id"], sender=down)
        self.assertEqual(followups.get(self.conn, self.f["id"])["status"], "drafted")
        self.assertEqual(log(self.conn, "followup.send_failed")[0]["after"]["reason"], "provider unavailable")

    def test_new_draft_discards_the_unsent_one(self):
        again = followups.draft(self.conn, "asst-maria", "L-0412", Gateway(FakeModel()))
        statuses = {f["id"]: f["status"] for f in followups.for_case(self.conn, "asst-maria", "L-0412")}
        self.assertEqual(statuses, {self.f["id"]: "discarded", again["id"]: "drafted"})

    def test_discard_and_sent_messages_are_read_only(self):
        other = followups.draft(self.conn, "asst-maria", "L-0412", Gateway(FakeModel()))
        self.assertEqual(followups.discard(self.conn, "asst-maria", other["id"])["status"], "discarded")
        with self.assertRaises(ValueError):
            followups.send(self.conn, "asst-maria", other["id"])
        kept = followups.draft(self.conn, "asst-maria", "L-0412", Gateway(FakeModel()))
        followups.send(self.conn, "asst-maria", kept["id"])
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute("UPDATE outbox SET text = 'changed'")


class OpenItems(unittest.TestCase):                   # FR-11, S3
    def test_held_cedula_asks_for_a_new_photo_without_filing(self):
        conn, docs = l0412()                                    # W1 still held, L-0412 suggested
        self.addCleanup(conn.close)
        items = followups.open_items(conn, "L-0412")
        self.assertIn(("retake", f"retake:{docs['W1']['id']}:cedula"), [(i["kind"], i["flag"]) for i in items])
        self.assertIn("un recibo de luz o agua", [i["ask"] for i in items])    # W7 is held too

    def test_expired_document_is_asked_for_in_its_own_gender(self):
        flag = {"kind": "expired", "detail": {}}
        self.assertEqual(followups._item(flag, "employment_letter")["reason"], "la que enviaste ya está vencida")
        self.assertEqual(followups._item(flag, "pay_stub")["reason"], "el que enviaste ya está vencido")

    def test_no_open_item_no_draft(self):
        conn, _ = s1()
        self.addCleanup(conn.close)
        with conn:
            conn.execute("UPDATE flags SET status = 'cleared'")
        with self.assertRaises(ValueError):
            followups.draft(conn, "asst-maria", "L-0412", Gateway(FakeModel()))


class DraftCheck(unittest.TestCase):                  # R-9, I-7, AI-3
    def setUp(self):
        self.conn, _ = s1()
        self.addCleanup(self.conn.close)

    def test_bad_draft_rejected_logged_and_regenerated_once(self):
        good = FakeModel().draft({"first_name": "Ana", "items": [
            {"ask": i["ask"], "reason": i["reason"]} for i in followups.open_items(self.conn, "L-0412")]})
        model = Scripted(BAD, good)
        f = followups.draft(self.conn, "asst-maria", "L-0412", Gateway(model))
        self.assertEqual((f["status"], f["draft"], model.calls), ("drafted", good, 2))
        [rejected] = log(self.conn, "draft.rejected")
        self.assertIn("contains an amount", rejected["after"]["problems"])
        self.assertIn("blocked word: aprobado", rejected["after"]["problems"])
        self.assertIn("missing item: CSS", rejected["after"]["problems"])

    def test_two_bad_drafts_are_left_to_the_assistant(self):
        model = Scripted(BAD)
        f = followups.draft(self.conn, "asst-maria", "L-0412", Gateway(model))
        self.assertEqual((f["status"], f["draft"], model.calls), ("draft_failed", None, 2))
        self.assertEqual(len(log(self.conn, "draft.rejected")), 2)
        with self.assertRaises(ValueError):                     # nothing to send yet
            followups.send(self.conn, "asst-maria", f["id"])
        followups.edit(self.conn, "asst-maria", f["id"], "Hola Ana, nos falta la autorización APC firmada.")
        self.assertEqual(followups.send(self.conn, "asst-maria", f["id"])["status"], "sent")

    def test_model_down_leaves_it_to_the_assistant(self):       # I-3: two retries, then failure
        model = Scripted(TimeoutError())
        f = followups.draft(self.conn, "asst-maria", "L-0412", Gateway(model))
        self.assertEqual((f["status"], model.calls), ("draft_failed", 3))


class DrafterPayload(unittest.TestCase):              # AI-1, AI-2, NFR-3
    def setUp(self):
        self.conn, _ = s1()
        self.addCleanup(self.conn.close)
        self.model = Recording()
        followups.draft(self.conn, "asst-maria", "L-0412", Gateway(self.model))

    def test_only_first_name_and_items_leave(self):
        [call] = self.model.requests
        self.assertEqual(set(call["document"]), {"first_name", "items"})
        self.assertEqual(call["document"]["first_name"], "Ana")
        self.assertTrue(all(set(i) == {"ask", "reason"} for i in call["document"]["items"]))
        sent = json.dumps(call["document"], ensure_ascii=False)
        for private in ("Rodríguez", "8-888-4412", "850", "1400", "1,400", "chat-", "+507"):
            self.assertNotIn(private, sent)

    def test_call_logged_with_versions_and_payload(self):
        [entry] = [e for e in log(self.conn, "model.call") if e["after"]["prompt"] == "draft_prompt"]
        self.assertEqual((entry["case_id"], entry["after"]["model"], entry["after"]["prompt_version"]),
                         ("L-0412", "fake-model", 1))
        self.assertEqual(entry["after"]["request"], self.model.requests[0]["document"])


@unittest.skipIf(TestClient is None, "FastAPI not installed; run with .venv/bin/python")
class FollowUpEndpoints(unittest.TestCase):           # I-8 over HTTP
    def test_draft_edit_send(self):
        conn, _ = s1()
        self.addCleanup(conn.close)
        client, maria = TestClient(create_app(conn, SECRET)), {"X-User": "asst-maria"}
        f = client.post("/cases/L-0412/followups", headers=maria).json()
        self.assertEqual(f["status"], "drafted")
        self.assertEqual(client.post(f"/followups/{f['id']}/send", headers={"X-User": "asst-pedro"}).status_code, 403)
        bad = client.post(f"/followups/{f['id']}/edit", json={"text": "Tu tasa es 5.00"}, headers=maria)
        self.assertEqual(bad.status_code, 409)
        self.assertEqual(client.post(f"/followups/{f['id']}/send", headers=maria).json()["status"], "sent")
        self.assertEqual(len(client.get("/cases/L-0412/outbox", headers=maria).json()), 1)
        self.assertIn("followup.send", [e["action"] for e in audit.export(conn, "L-0412")])


if __name__ == "__main__":
    unittest.main()
