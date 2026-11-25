"""Increment 4 (File checks): rules R-5 to R-8 on the filed documents of a case.
Done when: S1 flags raised; W7 a variant (FR-7 to FR-10, NFR-7)."""
import unittest
from datetime import date

from intake import checker, extraction, pipeline, registry, resolver, seed, simulator
from intake.access import AccessDenied
from intake.fake_model import FakeModel
from intake.gateway import Gateway
from tests.test_filing import l0412


def s1():
    """W1 to W7 processed, then the assistant files W1 (S3) and W7 from the held queue."""
    conn, docs = l0412()
    for w in ("W1", "W7"):
        resolver.file_held(conn, "asst-maria", docs[w]["id"], "L-0412")
    return conn, {w: d["id"] for w, d in docs.items()}


def active(conn):
    return [f for f in checker.flags(conn, "L-0412") if f["status"] != "cleared"]


def upload(conn, name, received_at="2026-05-14T11:00:00-05:00"):
    doc, _ = registry.register(conn, "asst-maria", message_id=f"upload-{name}", channel="upload",
                               chat=seed.ANA_CHAT, sender="asst-maria", received_at=received_at,
                               content=simulator.fetch_media(f"sim://l0412/{name}"))
    return pipeline.process(conn, doc["id"], Gateway(FakeModel()))


class S1Flags(unittest.TestCase):                     # S1, NFR-7
    def setUp(self):
        self.conn, self.ids = s1()
        self.addCleanup(self.conn.close)
        self.flags = active(self.conn)

    def of(self, kind):
        return [f for f in self.flags if f["kind"] == kind]

    def test_every_planted_defect_and_no_others(self):
        found = sorted((f["kind"], f["document_id"]) for f in self.flags)
        self.assertEqual(found, sorted([
            ("retake", self.ids["W1"]),                 # W1 number unreadable
            ("missing", None),                          # APC authorization
            ("incomplete", self.ids["W4"]),             # March and April
            ("conflict", None),                         # W5 1,400 against 850
            ("name_variant", self.ids["W7"]),           # Ana M. Rodríguez de Pérez
        ]))
        self.assertEqual(extraction.get_document(self.conn, self.ids["W3"])["status"], "duplicate")

    def test_apc_listed_missing(self):                          # FR-7
        self.assertEqual([f["detail"]["document_type"] for f in self.of("missing")], ["apc_authorization"])

    def test_w7_is_a_variant_not_a_conflict(self):              # FR-8
        [variant] = self.of("name_variant")
        self.assertEqual((variant["detail"]["value"], variant["status"]), ("Ana M. Rodríguez de Pérez", "info"))
        self.assertFalse([f for f in self.of("conflict") if "name" in f["detail"]["about"]])

    def test_salary_conflict_lists_three_values_and_sources(self):   # FR-9, S5
        [conflict] = self.of("conflict")
        values = conflict["detail"]["values"]
        self.assertEqual(conflict["detail"]["about"], "gross salary")
        self.assertEqual(sorted(v["value"] for v in values), [850.0, 850.0, 1400.0])
        self.assertEqual({v["document"] for v in values}, {self.ids[w] for w in ("W2", "W4", "W5")})
        self.assertTrue(all(v["quote"] and v["page"] for v in values))
        self.assertNotIn(702.0, [v["value"] for v in values])  # net stays out of the gross comparison

    def test_css_incomplete_names_march_and_april(self):        # FR-10
        [flag] = self.of("incomplete")
        self.assertEqual(flag["detail"]["missing"], ["marzo", "abril"])
        months = [v["value"] for v in extraction.values(self.conn, self.ids["W4"], "css_month")]
        self.assertEqual(months, ["noviembre", "diciembre", "enero", "febrero"])   # nothing estimated

    def test_running_twice_gives_the_same_result(self):         # I-6
        entries = self.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
        again = checker.check_case(self.conn, "system:intake", "L-0412")
        self.assertEqual([f for f in again if f["status"] != "cleared"], self.flags)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], entries)

    def test_decided_flag_is_not_reopened(self):                # component 5 "may not"
        [conflict] = self.of("conflict")
        with self.conn:                                          # stands in for the analyst (increment 6)
            self.conn.execute("UPDATE flags SET status = 'verified', decided_by = 'anl-jorge', "
                              "reason = 'HR confirmed 850 by phone' WHERE id = ?", (conflict["id"],))
        checker.check_case(self.conn, "system:intake", "L-0412")
        self.assertEqual(self.conn.execute("SELECT status FROM flags WHERE id = ?",
                                           (conflict["id"],)).fetchone()[0], "verified")

    def test_flags_readable_only_on_the_case(self):             # NFR-4
        self.assertEqual(len(checker.read_flags(self.conn, "anl-jorge", "L-0412")), len(checker.flags(self.conn, "L-0412")))
        with self.assertRaises(AccessDenied):
            checker.read_flags(self.conn, "asst-pedro", "L-0412")


class Documents(unittest.TestCase):                   # R-5, FR-7
    def setUp(self):
        self.conn, self.ids = s1()
        self.addCleanup(self.conn.close)

    def test_old_letter_shown_as_expired(self):
        letter = upload(self.conn, "X1-old-employment-letter.txt")
        self.assertEqual(letter["status"], "filed")
        flags = checker.check_case(self.conn, "system:intake", "L-0412", as_of=date(2026, 5, 14))
        [expired] = [f for f in flags if f["kind"] == "expired" and f["status"] == "open"]
        self.assertEqual(expired["document_id"], letter["id"])
        self.assertEqual((expired["detail"]["value"], expired["detail"]["valid_days"]), ("2026-01-05", 90))
        self.assertIn("5 de enero de 2026", expired["detail"]["quote"])

    def test_same_letter_within_validity_is_not_expired(self):
        upload(self.conn, "X1-old-employment-letter.txt")
        flags = checker.check_case(self.conn, "system:intake", "L-0412", as_of=date(2026, 2, 1))
        self.assertFalse([f for f in flags if f["kind"] == "expired" and f["status"] == "open"])

    def test_late_apc_clears_missing(self):
        upload(self.conn, "X2-apc-authorization.txt")
        missing = [f for f in checker.flags(self.conn, "L-0412") if f["kind"] == "missing"
                   and f["detail"]["document_type"] == "apc_authorization"]
        self.assertEqual(missing[0]["status"], "cleared")

    def test_type_correction_changes_the_checklist(self):       # FR-3 with R-5
        extraction.correct_type(self.conn, "asst-maria", self.ids["W7"], "other")
        missing = sorted(f["detail"]["document_type"] for f in active(self.conn) if f["kind"] == "missing")
        self.assertEqual(missing, ["apc_authorization", "utility_bill"])


class Identity(unittest.TestCase):                    # R-6, FR-8
    def test_other_cedula_filed_by_hand_is_a_conflict(self):
        conn, docs = l0412()
        self.addCleanup(conn.close)
        resolver.file_held(conn, "asst-maria", docs["W6"]["id"], "L-0412")     # the assistant's mistake
        w6 = [f for f in active(conn) if f["document_id"] == docs["W6"]["id"]]
        self.assertEqual(sorted(f["kind"] for f in w6), ["conflict", "name_variant"])
        conflict = next(f for f in w6 if f["kind"] == "conflict")
        self.assertEqual([v["value"] for v in conflict["detail"]["values"]], ["8-888-4412", "8-777-1203"])

    def test_required_css_months_follow_arrival(self):
        self.assertEqual(checker.required_css_months("2026-05-12T10:05:00-05:00", 6),
                         ["noviembre", "diciembre", "enero", "febrero", "marzo", "abril"])
        self.assertEqual(checker.required_css_months("2026-02-03T10:00:00-05:00", 3),
                         ["noviembre", "diciembre", "enero"])


if __name__ == "__main__":
    unittest.main()
