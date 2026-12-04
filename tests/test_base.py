"""Increment 0 (Base): roles, cases, audit log, configuration, access check.
Done when: outside user refused; audit edit refused (NFR-4, NFR-9)."""
import os
import sqlite3
import unittest
from datetime import datetime, timezone
from unittest import mock

from intake import audit, cases, config, db, seed
from intake.access import AccessDenied


def fresh():
    return seed.load(db.connect())


class AccessCheck(unittest.TestCase):                 # NFR-4, Section 4.3
    def setUp(self):
        self.conn = fresh()
        self.addCleanup(self.conn.close)

    def test_outside_user_refused_and_logged(self):
        with self.assertRaises(AccessDenied):
            cases.get_case(self.conn, "asst-pedro", "L-0412")
        refused = [e for e in audit.export(self.conn, "L-0412") if e["action"] == "access.refused"]
        self.assertEqual(len(refused), 1)
        self.assertEqual(refused[0]["user_id"], "asst-pedro")

    def test_users_on_the_case_can_read_it(self):
        for user in ("asst-maria", "anl-jorge", "mgr-elena"):
            self.assertEqual(cases.get_case(self.conn, user, "L-0412")["cedula"], "8-888-4412")

    def test_every_read_is_logged(self):
        cases.get_case(self.conn, "anl-jorge", "L-0412")
        reads = [e for e in audit.export(self.conn, "L-0412") if e["action"] == "case.read"]
        self.assertEqual(reads[-1]["user_id"], "anl-jorge")

    def test_unknown_user_refused(self):
        with self.assertRaises(AccessDenied):
            cases.get_case(self.conn, "nobody", "L-0412")

    def test_role_limits(self):
        with self.assertRaises(AccessDenied):                   # analysts do not create cases
            cases.create_case(self.conn, "anl-jorge", "L-0500", "8-111-2222", "Test", "private_sector")
        with self.assertRaises(AccessDenied):                   # only the manager reassigns
            cases.assign(self.conn, "asst-maria", "L-0412", analyst="anl-jorge")


class AuditLog(unittest.TestCase):                    # NFR-9, I-11
    def setUp(self):
        self.conn = fresh()
        self.addCleanup(self.conn.close)

    def test_edit_and_delete_refused(self):
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("UPDATE audit_log SET user_id = 'someone' WHERE id = 1")
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("DELETE FROM audit_log WHERE id = 1")

    def test_action_fails_when_audit_write_fails(self):         # I-11: same transaction
        with mock.patch.object(audit, "record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                cases.create_case(self.conn, "mgr-elena", "L-0500", "8-111-2222", "Test", "private_sector")
        self.assertIsNone(self.conn.execute("SELECT id FROM cases WHERE id = 'L-0500'").fetchone())

    def test_simulated_date_stamps_every_record(self):          # INTAKE_TODAY: demos dated May 2026
        with mock.patch.dict(os.environ, {"INTAKE_TODAY": "2026-05-14"}):
            stamped = audit.now()
            cases.create_case(self.conn, "mgr-elena", "L-0501", "8-111-3333", "Test", "private_sector")
        self.assertRegex(stamped, r"^2026-05-14T\d\d:\d\d:\d\d\+00:00$")
        self.assertTrue(audit.export(self.conn, "L-0501")[0]["at"].startswith("2026-05-14T"))

    def test_without_a_simulated_date_the_clock_is_the_real_one(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("INTAKE_TODAY", None)
            before = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.assertLessEqual(before, audit.now())
            self.assertLessEqual(audit.now(), datetime.now(timezone.utc).isoformat(timespec="seconds"))

    def test_case_creation_logged_with_values(self):
        entry = audit.export(self.conn, "L-0412")[0]
        self.assertEqual((entry["action"], entry["user_id"]), ("case.create", "asst-maria"))
        self.assertIn("8-888-4412", entry["after"])


class Cases(unittest.TestCase):                       # Section 4.2
    def setUp(self):
        self.conn = fresh()
        self.addCleanup(self.conn.close)

    def test_cedula_normalized_on_create(self):
        c = cases.create_case(self.conn, "mgr-elena", "L-0500", "8 - 111 - 2222", "Test", "private_sector")
        self.assertEqual(c["cedula"], "8-111-2222")

    def test_unreadable_cedula_rejected(self):
        with self.assertRaises(ValueError):
            cases.create_case(self.conn, "mgr-elena", "L-0500", "", "Test", "private_sector")


class Configuration(unittest.TestCase):               # AI-6
    def setUp(self):
        self.conn = fresh()
        self.addCleanup(self.conn.close)

    def test_defaults_are_version_1(self):
        self.assertEqual(config.current(self.conn, "salary_margin"), (1, 0.10))

    def test_change_adds_version_and_keeps_old(self):
        v = config.set_value(self.conn, "mgr-elena", "salary_margin", 0.15)
        self.assertEqual(v, 2)
        self.assertEqual(config.get(self.conn, "salary_margin"), 0.15)
        self.assertEqual(config.get(self.conn, "salary_margin", version=1), 0.10)
        with self.assertRaises(sqlite3.DatabaseError):
            self.conn.execute("UPDATE config SET value = '0.5'")

    def test_only_manager_changes_settings(self):
        with self.assertRaises(AccessDenied):
            config.set_value(self.conn, "anl-jorge", "salary_margin", 0.5)
        self.assertEqual(config.get(self.conn, "salary_margin"), 0.10)


class NoCreditDecision(unittest.TestCase):            # FR-16 (checked again in increment 7)
    def test_schema_has_no_decision_fields(self):
        conn = fresh()
        self.addCleanup(conn.close)
        columns = []
        for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"):
            columns += [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
        for word in ("approv", "reject", "exception", "authentic", "fraud"):
            self.assertFalse([c for c in columns if word in c.lower()], word)


if __name__ == "__main__":
    unittest.main()
