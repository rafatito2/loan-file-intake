"""Increment 2 (Extraction): gateway with a fake model, extraction, validator, retake flag.
Done when: quotes verified; bad output rejected; S7 passes (FR-2, FR-3, FR-4, AI-1 to AI-3)."""
import json
import unittest

from intake import audit, config, db, extraction, seed, validator
from intake.access import AccessDenied
from intake.fake_model import FakeModel
from intake.gateway import Gateway, MalformedOutput
from tests.test_intake import deliver_all

SYSTEM = "system:intake"


class Recording(FakeModel):
    """The fake model, keeping every request it receives."""
    def __init__(self):
        self.requests = []

    def complete(self, prompt, document, timeout):
        self.requests.append({"prompt": prompt, "document": document, "timeout": timeout})
        return super().complete(prompt, document, timeout)


class Scripted:
    """Answers from a list: a string is returned, an exception is raised."""
    name, version = "scripted", "1"

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = 0

    def complete(self, prompt, document, timeout):
        answer = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
        if isinstance(answer, Exception):
            raise answer
        return answer if isinstance(answer, str) else json.dumps(dict(answer, document_id=document["document_id"]))


def l0412(gateway=None):
    """Seeded store with W1 to W7 delivered; extracted when a gateway is given."""
    conn = seed.load(db.connect())
    docs = deliver_all(conn)
    if gateway:
        for d in docs.values():
            extraction.extract(conn, SYSTEM, d["id"], gateway)
    return conn, {w: d["id"] for w, d in docs.items()}


def calls(conn, doc_id):
    return [json.loads(r["after"]) for r in conn.execute(
        "SELECT after FROM audit_log WHERE action = 'model.call' AND target = ? ORDER BY id", (doc_id,))]


def rejections(conn, doc_id):
    return [json.loads(r["after"]) for r in conn.execute(
        "SELECT after FROM audit_log WHERE action = 'value.rejected' AND target = ? ORDER BY id", (doc_id,))]


W5_GOOD = {"proposed_type": "employment_letter", "fields": [
    {"field": "cedula", "value": "8-888-4412", "page": 1,
     "quote": "cédula de identidad personal No. 8-888-4412"},
    {"field": "gross_monthly_salary", "value": 1400.00, "page": 1,
     "quote": "un salario mensual bruto de B/. 1,400.00"}]}


class Extraction(unittest.TestCase):                  # FR-3, FR-4
    def setUp(self):
        self.conn, self.ids = l0412(Gateway(FakeModel()))
        self.addCleanup(self.conn.close)

    def doc(self, w):
        return extraction.get_document(self.conn, self.ids[w])

    def test_types_proposed(self):
        expected = {"W1": "cedula", "W2": "pay_stub", "W4": "css_record", "W5": "employment_letter",
                    "W6": "pay_stub", "W7": "utility_bill"}
        self.assertEqual({w: self.doc(w)["proposed_type"] for w in expected}, expected)

    def test_every_stored_quote_is_on_its_page(self):
        for w in ("W1", "W2", "W4", "W5", "W6", "W7"):
            pages = extraction.pages_of(self.conn, self.doc(w))
            for v in extraction.values(self.conn, self.ids[w]):
                self.assertIsNone(validator.check(v, pages), f"{w} {v['field']}")
                self.assertEqual(v["origin"], self.ids[w])

    def test_w5_values_carry_page_and_quote(self):
        vals = {v["field"]: v for v in extraction.values(self.conn, self.ids["W5"])}
        self.assertEqual(vals["gross_monthly_salary"]["value"], 1400.0)
        self.assertEqual(vals["gross_monthly_salary"]["page"], 1)
        self.assertIn("B/. 1,400.00", vals["gross_monthly_salary"]["quote"])
        self.assertEqual(vals["cedula"]["value"], "8-888-4412")

    def test_css_months_read_from_both_pages(self):
        months = [(v["value"], v["page"]) for v in extraction.values(self.conn, self.ids["W4"], "css_month")]
        self.assertEqual(months, [("noviembre", 1), ("diciembre", 1), ("enero", 2), ("febrero", 2)])

    def test_type_correction_keeps_both(self):
        d = extraction.correct_type(self.conn, "asst-maria", self.ids["W7"], "other")
        self.assertEqual((d["proposed_type"], d["chosen_type"]), ("utility_bill", "other"))
        self.assertEqual(d["type_set_by"], "asst-maria")
        self.assertTrue(d["type_set_at"])
        entry = self.conn.execute("SELECT * FROM audit_log WHERE action = 'document.type'").fetchone()
        self.assertEqual(entry["user_id"], "asst-maria")

    def test_analyst_cannot_correct_type(self):
        with self.assertRaises(AccessDenied):
            extraction.correct_type(self.conn, "anl-jorge", self.ids["W7"], "other")

    def test_extracting_twice_has_no_extra_effect(self):          # I-2
        before = self.conn.execute("SELECT COUNT(*) FROM extracted_values").fetchone()[0]
        extraction.extract(self.conn, SYSTEM, self.ids["W5"], Gateway(FakeModel()))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM extracted_values").fetchone()[0], before)
        self.assertEqual(len(calls(self.conn, self.ids["W5"])), 1)


class Retake(unittest.TestCase):                      # R-2, FR-2
    def setUp(self):
        self.conn, self.ids = l0412(Gateway(FakeModel()))
        self.addCleanup(self.conn.close)

    def test_w1_flagged_number_unreadable(self):
        flags = extraction.retake_flags(self.conn, self.ids["W1"])
        self.assertEqual([f["detail"]["reason"] for f in flags], ["number unreadable"])
        self.assertEqual(flags[0]["status"], "open")
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM blobs b JOIN documents d ON d.sha256 = b.sha256 "
                                               "WHERE d.id = ?", (self.ids["W1"],)).fetchone())

    def test_readable_documents_not_flagged(self):
        for w in ("W2", "W4", "W5", "W6", "W7"):
            self.assertEqual(extraction.retake_flags(self.conn, self.ids[w]), [], w)

    def test_w3_duplicate_not_extracted(self):
        self.assertEqual(extraction.get_document(self.conn, self.ids["W3"])["status"], "duplicate")
        self.assertEqual(calls(self.conn, self.ids["W3"]), [])
        self.assertEqual(extraction.values(self.conn, self.ids["W3"]), [])


class Validator(unittest.TestCase):                   # R-3, FR-4, AI-3
    def setUp(self):
        self.conn, self.ids = l0412()
        self.addCleanup(self.conn.close)
        self.w5 = self.ids["W5"]

    def run_with(self, *answers):
        return extraction.extract(self.conn, SYSTEM, self.w5, Gateway(Scripted(*answers)))

    def test_quote_not_on_page_rejected_and_logged(self):
        bad = json.loads(json.dumps(W5_GOOD))
        bad["fields"][1].update(value=1200.0, quote="un salario mensual bruto de B/. 1,200.00")
        self.assertEqual(self.run_with(bad)["status"], "extracted")
        self.assertEqual([v["field"] for v in extraction.values(self.conn, self.w5)], ["cedula"])
        self.assertEqual([r["reason"] for r in rejections(self.conn, self.w5)], ["quote not on page 1"])

    def test_value_not_in_quote_rejected(self):
        bad = json.loads(json.dumps(W5_GOOD))
        bad["fields"][1]["value"] = 1500.0
        self.run_with(bad)
        self.assertEqual([r["reason"] for r in rejections(self.conn, self.w5)], ["value not in quote"])
        self.assertEqual(extraction.values(self.conn, self.w5, "gross_monthly_salary"), [])

    def test_wrong_page_rejected(self):
        bad = json.loads(json.dumps(W5_GOOD))
        bad["fields"][0]["page"] = 2
        self.run_with(bad)
        self.assertEqual([r["reason"] for r in rejections(self.conn, self.w5)], ["page 2 does not exist"])

    def test_good_output_passes_whole(self):
        self.run_with(W5_GOOD)
        self.assertEqual(len(extraction.values(self.conn, self.w5)), 2)
        self.assertEqual(rejections(self.conn, self.w5), [])

    def test_malformed_outputs_rejected(self):                  # AI-3: schema of Section 4.3
        good = dict(W5_GOOD, document_id="D-0005")
        no_quote = json.loads(json.dumps(good))
        del no_quote["fields"][0]["quote"]
        empty_quote = json.loads(json.dumps(good))
        empty_quote["fields"][0]["quote"] = " "
        cases = {
            "not json": "Sure! The salary is 1,400.",
            "no quote": json.dumps(no_quote),
            "empty quote": json.dumps(empty_quote),
            "other document": json.dumps(dict(good, document_id="D-0002")),
            "unknown type": json.dumps(dict(good, proposed_type="bank_statement")),
            "extra key": json.dumps(dict(good, approved=True)),
            "unknown field": json.dumps(dict(good, fields=[{"field": "credit_score", "value": "A",
                                                            "page": 1, "quote": "x"}])),
            "amount as text": json.dumps(dict(good, fields=[dict(good["fields"][1], value="1,400.00")])),
            "zero amount": json.dumps(dict(good, fields=[dict(good["fields"][1], value=0.0)])),
            "date that is not a date": json.dumps(dict(good, fields=[
                {"field": "issue_date", "value": "A QUIEN CONCIERNE", "page": 1, "quote": "A QUIEN CONCIERNE"}])),
            "date that does not exist": json.dumps(dict(good, fields=[
                {"field": "issue_date", "value": "2026-02-31", "page": 1, "quote": "31/02/2026"}])),
        }
        for label, text in cases.items():
            with self.subTest(label), self.assertRaises(MalformedOutput):
                validator.parse(text, "D-0005", 1)
        self.assertEqual(validator.parse(json.dumps(good), "D-0005", 1)["proposed_type"], "employment_letter")


class ModelFailure(unittest.TestCase):                # S7, I-3, NFR-10
    def setUp(self):
        self.conn, self.ids = l0412()
        self.addCleanup(self.conn.close)
        self.w5 = self.ids["W5"]

    def test_timeout_after_two_retries_marks_extraction_failed(self):
        d = extraction.extract(self.conn, SYSTEM, self.w5, Gateway(Scripted(TimeoutError())))
        self.assertEqual(d["status"], "extraction_failed")
        self.assertEqual([c["outcome"] for c in calls(self.conn, self.w5)], ["timeout"] * 3)
        self.assertEqual(extraction.values(self.conn, self.w5), [])

    def test_values_without_quotes_never_stored(self):
        no_quotes = {"proposed_type": "employment_letter",
                     "fields": [{"field": "gross_monthly_salary", "value": 1400.0, "page": 1}]}
        d = extraction.extract(self.conn, SYSTEM, self.w5, Gateway(Scripted(no_quotes)))
        self.assertEqual(d["status"], "extraction_failed")
        self.assertTrue(all(c["outcome"].startswith("malformed") for c in calls(self.conn, self.w5)))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM extracted_values").fetchone()[0], 0)

    def test_retry_inside_the_call_recovers(self):
        d = extraction.extract(self.conn, SYSTEM, self.w5, Gateway(Scripted(TimeoutError(), W5_GOOD)))
        self.assertEqual(d["status"], "extracted")
        self.assertEqual([c["outcome"] for c in calls(self.conn, self.w5)], ["timeout", "ok"])

    def test_failed_document_retried_alone(self):
        extraction.extract(self.conn, SYSTEM, self.w5, Gateway(Scripted(TimeoutError())))
        model = Recording()
        d = extraction.retry(self.conn, "asst-maria", self.w5, Gateway(model))
        self.assertEqual(d["status"], "extracted")
        self.assertEqual([r["document"]["document_id"] for r in model.requests], [self.w5])
        with self.assertRaises(ValueError):                     # only failed documents
            extraction.retry(self.conn, "asst-maria", self.w5, Gateway(model))


class GatewayContract(unittest.TestCase):             # AI-1, AI-2, NFR-3
    def setUp(self):
        self.model = Recording()
        self.conn, self.ids = l0412(Gateway(self.model))
        self.addCleanup(self.conn.close)

    def test_one_document_per_call_and_nothing_else(self):
        w5 = next(r for r in self.model.requests if r["document"]["document_id"] == self.ids["W5"])
        self.assertEqual(set(w5["document"]), {"document_id", "pages"})
        self.assertEqual(len(w5["document"]["pages"]), 1)
        self.assertIn("1,400.00", w5["document"]["pages"][0])
        self.assertNotIn("850.00", w5["document"]["pages"][0])   # no other document travels with it
        self.assertEqual(w5["timeout"], 60)

    def test_each_call_logs_model_and_prompt_versions(self):
        version, prompt = config.current(self.conn, "extraction_prompt")
        self.assertTrue(all(r["prompt"] == prompt for r in self.model.requests))
        c = calls(self.conn, self.ids["W5"])[0]
        self.assertEqual((c["model"], c["model_version"], c["prompt_version"]), ("fake-model", "1", version))

    def test_six_calls_for_seven_documents(self):               # W3 is a duplicate
        self.assertEqual(len(self.model.requests), 6)


if __name__ == "__main__":
    unittest.main()
