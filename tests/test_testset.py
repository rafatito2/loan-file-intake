"""The ten synthetic cases (AI-5, NFR-1, NFR-7): eight more applicants beside L-0412 and L-0413, each
with planted defects or clean in its own way. Expected outcomes are in samples/cases.json.
Done when: every planted defect is raised, nothing else is, no document is filed in the wrong case
and every draft passes R-9."""
import copy
import os
import subprocess
import sys
import unittest

from intake import checker, extraction, resolver, simulator, testset
from intake.fake_model import FakeModel
from intake.gateway import Gateway
from tests.test_followups import log


class TestSet(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = testset.load()
        cls.rows, cls.conn = testset.run(Gateway(FakeModel()))
        cls.addClassCleanup(cls.conn.close)
        cls.docs = {r["message_id"][4:]: dict(r) for r in cls.conn.execute("SELECT * FROM documents")}

    def flags(self, case_id):
        return {(f["kind"], f["status"]) for f in checker.flags(self.conn, case_id) if f["status"] != "cleared"}

    def test_ten_cases_all_pass(self):
        self.assertEqual(len(self.rows), 10)
        for r in self.rows:
            self.assertTrue(r["pass"], f"{r['case']}: {r['notes']}")

    def test_zero_wrong_case_filings_and_every_planted_defect_raised(self):         # AI-5
        self.assertEqual(sum(r["wrong_case"] for r in self.rows), 0)
        self.assertEqual(sum(r["defects_raised"] for r in self.rows), sum(r["defects_expected"] for r in self.rows))
        self.assertEqual(sum(r["defects_expected"] for r in self.rows), 10)

    def test_clean_cases_raise_nothing(self):                                       # NFR-7: no false alarm
        for case_id in ("L-0413", "L-0415", "L-0417", "L-0418", "L-0419"):
            self.assertEqual(self.flags(case_id), set(), case_id)

    def test_every_filed_document_carries_its_case_cedula_unless_filed_by_hand(self):
        cedula = {c["id"]: c["cedula"] for c in self.data["cases"]}
        for d in self.docs.values():
            if d["status"] == "filed" and d["filed_by"] == "system:intake":
                self.assertEqual({v["value"] for v in extraction.values(self.conn, d["id"], "cedula")},
                                 {cedula[d["case_id"]]}, d["id"])

    def test_sister_pay_stub_goes_to_the_case_of_its_cedula_not_of_the_chat(self):  # L-0418, L-0419
        f7 = self.docs["F7"]
        self.assertEqual((f7["chat"], f7["status"], f7["case_id"]), ("chat-50760000418", "filed", "L-0419"))
        self.assertNotIn(f7["id"], [d["id"] for d in resolver.case_documents(self.conn, "asst-maria", "L-0418")])

    def test_same_file_from_her_own_chat_is_a_duplicate_of_the_filed_one(self):     # L-0419, FR-2
        g2 = self.docs["G2"]
        self.assertEqual((g2["status"], g2["duplicate_of"], g2["case_id"]), ("duplicate", self.docs["F7"]["id"], None))

    def test_salaries_inside_the_margin_are_no_conflict(self):                      # L-0415, R-7
        gross = sorted(v["value"] for d in resolver.case_documents(self.conn, "asst-maria", "L-0415")
                       for v in extraction.values(self.conn, d["id"], "gross_monthly_salary"))
        self.assertEqual((gross[0], gross[-1]), (1000.0, 1090.0))
        self.assertEqual(self.flags("L-0415"), set())

    def test_only_the_net_salary_conflicts(self):                                   # L-0416, R-7
        about = [f["detail"]["about"] for f in checker.flags(self.conn, "L-0416") if f["kind"] == "conflict"]
        self.assertEqual(about, ["net salary"])

    def test_public_sector_checklist_asks_for_no_css_record_or_letter(self):        # L-0417, R-5
        types = {extraction.doc_type(d) for d in resolver.case_documents(self.conn, "asst-maria", "L-0417")}
        self.assertEqual(types, {"cedula", "pay_stub", "contraloria_statement", "utility_bill", "apc_authorization"})
        self.assertEqual(self.flags("L-0417"), set())

    def test_document_of_no_checklist_type_is_filed_as_other(self):                 # L-0414
        a7 = self.docs["A7"]
        self.assertEqual((a7["proposed_type"], a7["status"], a7["case_id"]), ("other", "filed", "L-0414"))
        self.assertEqual(self.flags("L-0414"), {("expired", "open")})

    def test_hand_filed_document_of_another_person_is_an_identity_conflict(self):   # L-0420, R-6
        h6 = self.docs["H6"]
        self.assertEqual((h6["status"], h6["filed_by"]), ("filed", "asst-maria"))
        [conflict] = [f for f in checker.flags(self.conn, "L-0420") if f["kind"] == "conflict"]
        self.assertEqual((conflict["document_id"], conflict["detail"]["about"], conflict["status"]),
                         (h6["id"], "cedula", "open"))
        self.assertEqual([v["value"] for v in conflict["detail"]["values"]], ["7-333-5120", "7-298-4471"])

    def test_css_record_with_none_of_the_six_months(self):                          # L-0421, R-8
        [flag] = [f for f in checker.flags(self.conn, "L-0421") if f["kind"] == "incomplete"]
        self.assertEqual(flag["detail"]["missing"], flag["detail"]["required"])
        self.assertEqual(len(flag["detail"]["missing"]), 6)

    def test_document_from_a_chat_with_no_case_is_held_without_suggestion(self):    # L-0421, FR-6
        [hold] = [e for e in log(self.conn, "document.hold") if e["target"] == self.docs["J6"]["id"]]
        self.assertEqual(hold["after"], {"reason": "no cedula on the document", "suggestion": None})
        self.assertEqual(self.docs["J6"]["case_id"], "L-0421")                      # filed by the assistant after

    def test_nothing_is_sent(self):                                                 # NFR-8
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)

    def test_every_model_call_is_counted_by_model(self):
        self.assertEqual(testset.model_calls(self.conn), {"fake-model 1": {"ok": 66}})

    def test_a_wrong_expectation_fails_the_run(self):       # the comparison is exact, both ways
        wrong = copy.deepcopy(self.data)
        wrong["cases"][2]["flags"] = []                                   # L-0414: pretend nothing is planted
        wrong["cases"][3]["flags"] = ["salary:gross"]                     # L-0415: expect a conflict that is not one
        rows, conn = testset.run(Gateway(FakeModel()), wrong)
        conn.close()
        failed = {r["case"]: r["notes"] for r in rows if not r["pass"]}
        self.assertEqual(sorted(failed), ["L-0414", "L-0415"])
        self.assertIn("unexpected flag: expired:A4", failed["L-0414"])
        self.assertIn("flag not raised: salary:gross", failed["L-0415"])


class Samples(unittest.TestCase):
    def test_every_sample_file_is_marked_synthetic(self):
        files = sorted(simulator.SAMPLES.rglob("*.txt"))
        self.assertEqual(len(files), 64)
        for path in files:
            self.assertTrue(path.read_text(encoding="utf-8").startswith("SYNTHETIC TEST DOCUMENT - NOT A REAL PERSON"),
                            path.name)

    def test_first_two_cases_are_the_simulator_arrivals(self):
        data = {c["id"]: c for c in testset.load()["cases"]}
        for case_id, arrivals in (("L-0412", simulator.L0412), ("L-0413", simulator.L0413)):
            self.assertEqual([(a["label"], a["file"], a["time"]) for a in data[case_id]["arrivals"]], arrivals)

    def test_cedulas_and_chats_are_all_different(self):
        cases = testset.load()["cases"]
        self.assertEqual(len({c["cedula"] for c in cases}), 10)
        self.assertEqual(len({c["chat"] for c in cases}), 10)


class Command(unittest.TestCase):
    def test_evaluate_cases_exits_zero_and_prints_the_totals(self):
        env = dict(os.environ, INTAKE_MODEL="fake", PYTHONIOENCODING="utf-8")
        run = subprocess.run([sys.executable, "-m", "intake.evaluate", "--cases"], env=env,
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stdout[-2000:] + run.stderr[-2000:])
        self.assertIn("Cases: 10 of 10 pass. Documents: 62. Filed in the right case: 55 of 55. "
                      "Wrong-case filings: 0.", run.stdout)
        self.assertNotIn("MISS", run.stdout)


if __name__ == "__main__":
    unittest.main()
