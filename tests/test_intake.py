"""Increment 1 (Intake): webhook and simulator, registration, duplicates.
Done when: seven L-0412 records; a replayed notification gives one document (FR-1, FR-2, NFR-10)."""
import os
import sqlite3
import tempfile
import unittest

from intake import audit, db, registry, seed, simulator, webhook
from intake.access import AccessDenied

SECRET = "test-secret"


def deliver(conn, payload, secret=SECRET):
    body = simulator.body_of(payload)
    return webhook.handle(conn, secret, body, webhook.sign(secret, body), simulator.fetch_media)


def deliver_all(conn):
    return {w: deliver(conn, p)[0] for w, p in simulator.notifications().items()}


class Registration(unittest.TestCase):                # FR-1
    def setUp(self):
        self.conn = seed.load(db.connect())
        self.addCleanup(self.conn.close)
        self.docs = deliver_all(self.conn)

    def test_seven_complete_records(self):
        self.assertEqual(len(registry.list_documents(self.conn, "asst-maria")), 7)
        for w, d in self.docs.items():
            for field in ("message_id", "chat", "sender", "received_at", "sha256", "pages"):
                self.assertTrue(d[field], f"{w} has no {field}")
            self.assertEqual(d["channel"], "whatsapp")

    def test_times_match_the_notifications(self):
        for w, p in simulator.notifications().items():
            self.assertEqual(self.docs[w]["received_at"], p["time"])

    def test_pages_counted(self):
        self.assertEqual(self.docs["W4"]["pages"], 2)            # CSS record has two pages
        self.assertEqual(self.docs["W2"]["pages"], 1)

    def test_original_kept_unchanged(self):
        d = self.docs["W5"]
        self.assertEqual(registry.original(self.conn, d["sha256"]),
                         simulator.fetch_media("sim://l0412/W5-employment-letter.txt"))
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("UPDATE blobs SET content = x'00'")

    def test_each_registration_logged(self):
        logged = [r["target"] for r in self.conn.execute(
            "SELECT target FROM audit_log WHERE action = 'document.register'")]
        self.assertEqual(sorted(logged), sorted(d["id"] for d in self.docs.values()))

    def test_email_and_upload_give_the_same_record(self):
        content = b"SYNTHETIC TEST DOCUMENT\nAutorizacion APC firmada"
        for channel in ("email", "upload"):
            d, created = registry.register(
                self.conn, "asst-maria", message_id=f"{channel}-1", channel=channel, chat=seed.ANA_CHAT,
                sender="ana@example.com", received_at="2026-11-18T12:00:00-05:00", content=content)
            self.assertTrue(created)
            self.assertEqual(set(d), set(self.docs["W1"]))

    def test_analyst_cannot_register_or_list(self):            # NFR-4
        with self.assertRaises(AccessDenied):
            registry.list_documents(self.conn, "anl-jorge")


class Duplicates(unittest.TestCase):                  # R-1, FR-2
    def setUp(self):
        self.conn = seed.load(db.connect())
        self.addCleanup(self.conn.close)
        self.docs = deliver_all(self.conn)

    def test_w3_is_duplicate_of_w2_and_not_deleted(self):
        self.assertEqual(self.docs["W3"]["status"], "duplicate")
        self.assertEqual(self.docs["W3"]["duplicate_of"], self.docs["W2"]["id"])
        self.assertIsNotNone(registry.original(self.conn, self.docs["W3"]["sha256"]))

    def test_only_w3_is_duplicate(self):
        dups = [w for w, d in self.docs.items() if d["status"] == "duplicate"]
        self.assertEqual(dups, ["W3"])

    def test_same_file_from_another_chat_is_not_duplicate(self):
        d, _ = registry.register(
            self.conn, "system:intake", message_id="other-chat-1", channel="whatsapp",
            chat="chat-50760000398", sender="+507 6000-0398", received_at="2026-11-18T09:00:00-05:00",
            content=simulator.fetch_media("sim://l0412/W2-pay-stub.txt"))
        self.assertEqual(d["status"], "registered")


class Reliability(unittest.TestCase):                 # NFR-10, I-1
    def test_replayed_notification_gives_one_document(self):
        conn = seed.load(db.connect())
        self.addCleanup(conn.close)
        deliver_all(conn)
        doc, created = deliver(conn, simulator.notifications()["W2"])
        self.assertFalse(created)
        self.assertEqual(len(registry.list_documents(conn, "asst-maria")), 7)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM audit_log "
                                      "WHERE action = 'document.replay_ignored'").fetchone()[0], 1)

    def test_resume_after_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "intake.sqlite3")
            conn = seed.load(db.connect(path))
            notes = simulator.notifications()
            for w in ("W1", "W2", "W3", "W4"):
                deliver(conn, notes[w])
            conn.close()                                         # restart before W5
            conn = db.connect(path)
            for p in notes.values():
                deliver(conn, p)
            self.assertEqual(len(registry.list_documents(conn, "asst-maria")), 7)
            conn.close()

    def test_bad_signature_refused_and_nothing_registered(self):
        conn = seed.load(db.connect())
        self.addCleanup(conn.close)
        body = simulator.body_of(simulator.notifications()["W1"])
        for sig in ("", "0" * 64, webhook.sign("wrong-secret", body)):
            with self.assertRaises(webhook.BadSignature):
                webhook.handle(conn, SECRET, body, sig, simulator.fetch_media)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0], 0)

    def test_missing_fields_rejected(self):
        conn = seed.load(db.connect())
        self.addCleanup(conn.close)
        p = dict(simulator.notifications()["W1"], message_id="")
        with self.assertRaises(ValueError):
            deliver(conn, p)

    def test_simulator_serves_only_samples(self):
        with self.assertRaises(ValueError):
            simulator.fetch_media("sim://../README.md")
        with self.assertRaises(ValueError):
            simulator.fetch_media("https://example.com/file.jpg")


try:
    from fastapi.testclient import TestClient
    from intake.app import create_app
except ImportError:                                   # core tests still run without the server packages
    TestClient = None


@unittest.skipIf(TestClient is None, "FastAPI not installed; run with .venv/bin/python")
class WebhookEndpoint(unittest.TestCase):             # I-1 over HTTP
    def setUp(self):
        self.conn = db.connect()
        self.addCleanup(self.conn.close)
        self.client = TestClient(create_app(self.conn, SECRET))

    def post(self, payload, secret=SECRET):
        body = simulator.body_of(payload)
        return self.client.post("/webhook", content=body,
                                headers={"X-Signature": webhook.sign(secret, body)})

    def test_signed_notification_registered_once(self):
        p = simulator.notifications()["W2"]
        first, again = self.post(p), self.post(p)
        self.assertEqual((first.status_code, first.json()["created"]), (200, True))
        self.assertEqual((again.status_code, again.json()["created"]), (200, False))
        self.assertEqual(first.json()["document"]["id"], again.json()["document"]["id"])

    def test_bad_signature_is_401(self):
        self.assertEqual(self.post(simulator.notifications()["W1"], secret="wrong").status_code, 401)

    def test_outside_user_gets_403_and_is_logged(self):             # NFR-4
        self.assertEqual(self.client.get("/cases/L-0412", headers={"X-User": "asst-pedro"}).status_code, 403)
        self.assertEqual(self.client.get("/cases/L-0412", headers={"X-User": "anl-jorge"}).status_code, 200)
        refused = [e for e in audit.export(self.conn, "L-0412") if e["action"] == "access.refused"]
        self.assertEqual(refused[-1]["user_id"], "asst-pedro")

    def test_l0412_through_queue_and_flags(self):                   # increments 2 to 4 over HTTP
        replies = {w: self.post(p).json()["document"] for w, p in simulator.notifications().items()}
        self.assertEqual((replies["W2"]["status"], replies["W3"]["status"]), ("filed", "duplicate"))
        maria = {"X-User": "asst-maria"}
        queue = self.client.get("/queue", headers=maria).json()
        self.assertEqual([d["id"] for d in queue], [replies[w]["id"] for w in ("W1", "W6", "W7")])
        for w in ("W1", "W7"):
            r = self.client.post(f"/documents/{replies[w]['id']}/file", params={"case_id": "L-0412"},
                                 headers=maria)
            self.assertEqual(r.json()["status"], "filed")
        self.assertEqual(self.client.post(f"/documents/{replies['W6']['id']}/file",
                                          params={"case_id": "L-0412"},
                                          headers={"X-User": "asst-pedro"}).status_code, 403)
        flags = self.client.get("/cases/L-0412/flags", headers={"X-User": "anl-jorge"}).json()
        kinds = sorted(f["kind"] for f in flags if f["status"] != "cleared")
        self.assertEqual(kinds, ["conflict", "incomplete", "missing", "name_variant", "retake"])


if __name__ == "__main__":
    unittest.main()
