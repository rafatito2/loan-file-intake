"""Increment 6 (Review and summary): analyst review, gate, summary, versions.
Done when: S5 and S6 pass; one-page summary (FR-12 to FR-15, NFR-2, NFR-5, AI-4, AI-6)."""
import json
import re
import sqlite3
import unittest

from intake import checker, extraction, pipeline, registry, resolver, review, summary, validator
from intake.access import AccessDenied
from intake.fake_model import FakeModel
from intake.gateway import Gateway
from tests.test_checks import s1, upload
from tests.test_extraction import Scripted
from tests.test_filing import l0412
from tests.test_followups import create_app, log
from tests.test_intake import SECRET, TestClient, deliver, simulator

ANALYST, ASSISTANT = "anl-jorge", "asst-maria"


def flag(conn, kind):
    [found] = [f for f in checker.flags(conn, "L-0412") if f["kind"] == kind and f["status"] == "open"]
    return found


def rev(conn):
    return review.case_row(conn, "L-0412")["revision"]


def collected():
    """S1, then W6 set aside, the APC authorization and a readable cédula received, and a note on
    the incomplete CSS record. What is left is the analyst's: the conflict, capacity and APC."""
    conn, ids = s1()
    resolver.set_aside(conn, ASSISTANT, ids["W6"], "pay stub of another person, sent by mistake")
    upload(conn, "X2-apc-authorization.txt")
    upload(conn, "X3-cedula-new-photo.txt")
    review.note(conn, ASSISTANT, flag(conn, "incomplete")["id"], "Ana sends the full CSS record on Friday")
    return conn, ids


def reviewed():
    conn, ids = collected()
    review.decide(conn, ANALYST, flag(conn, "conflict")["id"], "verified",
                  "HR confirmed 850.00 by phone; the letter has a typing error", rev(conn))
    review.enter(conn, ANALYST, "L-0412", "capacity", "B/. 212.50 al mes", rev(conn))
    review.enter(conn, ANALYST, "L-0412", "apc_result", "Sin morosidad; dos referencias al día", rev(conn))
    return conn, ids


class AnalystReview(unittest.TestCase):               # FR-12, S5, I-9, AI-4
    def setUp(self):
        self.conn, self.ids = collected()
        self.addCleanup(self.conn.close)
        self.conflict = flag(self.conn, "conflict")

    def test_conflict_recorded_as_verified_by_a_call(self):    # S5
        review.decide(self.conn, ANALYST, self.conflict["id"], "verified", "HR confirmed 850.00 by phone", rev(self.conn))
        [f] = [f for f in checker.flags(self.conn, "L-0412") if f["id"] == self.conflict["id"]]
        self.assertEqual((f["status"], f["decided_by"], f["reason"]), ("verified", ANALYST, "HR confirmed 850.00 by phone"))
        self.assertTrue(f["decided_at"])
        self.assertEqual(log(self.conn, "flag.decide")[0]["user_id"], ANALYST)

    def test_decision_needs_a_reason_and_a_known_decision(self):
        for decision, reason in (("verified", " "), ("closed", "looks fine"), ("cleared", "no issue")):
            with self.assertRaises(ValueError):
                review.decide(self.conn, ANALYST, self.conflict["id"], decision, reason, rev(self.conn))
        self.assertEqual(flag(self.conn, "conflict")["status"], "open")

    def test_one_conflict_at_a_time(self):                      # NFR-8: no bulk closing
        resolver.file_held(self.conn, ASSISTANT, upload_other(self.conn), "L-0412")   # a second conflict
        open_conflicts = [f["id"] for f in checker.flags(self.conn, "L-0412")
                          if f["kind"] == "conflict" and f["status"] == "open"]
        self.assertEqual(len(open_conflicts), 2)
        with self.assertRaises(ValueError):
            review.decide(self.conn, ANALYST, open_conflicts, "explained", "same person", rev(self.conn))
        review.decide(self.conn, ANALYST, open_conflicts[0], "explained", "letter typed wrong", rev(self.conn))
        left = [f["id"] for f in checker.flags(self.conn, "L-0412") if f["kind"] == "conflict" and f["status"] == "open"]
        self.assertEqual(left, open_conflicts[1:])

    def test_only_the_case_analyst_decides(self):               # NFR-4, FR-12
        for other in (ASSISTANT, "mgr-elena", "asst-pedro", "system:intake"):
            with self.assertRaises(AccessDenied):
                review.decide(self.conn, other, self.conflict["id"], "explained", "x", rev(self.conn))

    def test_refused_when_the_case_changed_meanwhile(self):     # I-9
        seen = review.view(self.conn, ANALYST, "L-0412")["case"]["revision"]
        upload(self.conn, "X4-css-record-complete.txt")          # arrives while the analyst is reading
        with self.assertRaises(review.Stale):
            review.decide(self.conn, ANALYST, self.conflict["id"], "verified", "HR call", seen)
        with self.assertRaises(review.Stale):
            review.enter(self.conn, ANALYST, "L-0412", "capacity", "B/. 212.50 al mes", seen)
        self.assertEqual(flag(self.conn, "conflict")["status"], "open")
        review.decide(self.conn, ANALYST, self.conflict["id"], "verified", "HR call", rev(self.conn))

    def test_capacity_and_apc_are_analyst_entered_not_computed(self):
        review.enter(self.conn, ANALYST, "L-0412", "capacity", "B/. 212.50 al mes", rev(self.conn))
        review.enter(self.conn, ANALYST, "L-0412", "apc_result", "Sin morosidad", rev(self.conn))
        entries = review.entries(self.conn, "L-0412")
        self.assertEqual({(f, e["value"], e["origin"], e["entered_by"]) for f, e in entries.items()},
                         {("capacity", "B/. 212.50 al mes", "analyst-entered", ANALYST),
                          ("apc_result", "Sin morosidad", "analyst-entered", ANALYST)})
        with self.assertRaises(AccessDenied):
            review.enter(self.conn, ASSISTANT, "L-0412", "capacity", "B/. 500.00", rev(self.conn))
        with self.assertRaises(ValueError):
            review.enter(self.conn, ANALYST, "L-0412", "score", "700", rev(self.conn))

    def test_note_keeps_the_item_open(self):
        item = flag(self.conn, "incomplete")
        self.assertEqual((item["status"], item["reason"], item["decided_by"]),
                         ("open", "Ana sends the full CSS record on Friday", ASSISTANT))
        with self.assertRaises(ValueError):                     # a conflict needs a decision, not a note
            review.note(self.conn, ANALYST, self.conflict["id"], "later")

    def test_view_shows_values_with_sources_and_what_remains(self):
        v = review.view(self.conn, ANALYST, "L-0412")
        self.assertTrue(all(x["page"] and x["quote"] for d in v["documents"] for x in d["values"]))
        self.assertEqual(len(v["remaining"]), 3)                # conflict, capacity, APC
        with self.assertRaises(AccessDenied):
            review.view(self.conn, "asst-pedro", "L-0412")


def upload_other(conn):
    """Luis's pay stub again, from another message, so that it is held and can be filed by mistake."""
    doc, _ = registry.register(conn, ASSISTANT, message_id="upload-W6-again", channel="email", chat="mail-ana",
                               sender="ana@example.test", received_at="2026-05-14T12:00:00-05:00",
                               content=simulator.fetch_media("sim://l0412/W6-pay-stub-other.txt"))
    return pipeline.process(conn, doc["id"], Gateway(FakeModel()))["id"]


class Gate(unittest.TestCase):                        # R-10, FR-13
    def test_refused_naming_the_held_document_and_the_open_conflict(self):
        conn, docs = l0412()                                    # W1 held, conflict open
        self.addCleanup(conn.close)
        with self.assertRaises(summary.GateClosed) as refused:
            summary.issue(conn, ANALYST, "L-0412")
        remaining = refused.exception.remaining
        self.assertTrue([r for r in remaining if docs["W1"]["id"] in r and "held" in r])
        self.assertTrue([r for r in remaining if "conflict on gross salary is undecided" in r])
        self.assertEqual(log(conn, "summary.refused")[0]["after"]["remaining"], remaining)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM summaries").fetchone()[0], 0)

    def test_each_condition_blocks_until_handled(self):
        conn, _ = collected()
        self.addCleanup(conn.close)
        self.assertEqual(len(review.gate(conn, "L-0412")), 3)
        review.decide(conn, ANALYST, flag(conn, "conflict")["id"], "needs_manager", "HR does not answer", rev(conn))
        self.assertEqual(review.gate(conn, "L-0412"), ["capacity is not entered", "APC result is not entered"])
        review.enter(conn, ANALYST, "L-0412", "capacity", "B/. 212.50 al mes", rev(conn))
        with self.assertRaises(summary.GateClosed):
            summary.issue(conn, ANALYST, "L-0412")
        review.enter(conn, ANALYST, "L-0412", "apc_result", "Sin morosidad", rev(conn))
        self.assertEqual(summary.issue(conn, ANALYST, "L-0412")["version"], 1)

    def test_missing_document_blocks_without_a_note(self):
        conn, ids = s1()
        self.addCleanup(conn.close)
        resolver.set_aside(conn, ASSISTANT, ids["W6"], "another person")
        self.assertIn("apc_authorization is missing, without a note", review.gate(conn, "L-0412"))
        review.note(conn, ANALYST, flag(conn, "missing")["id"], "signed on paper at the branch")
        self.assertFalse([r for r in review.gate(conn, "L-0412") if "apc_authorization" in r])

    def test_only_the_case_analyst_issues(self):
        conn, _ = reviewed()
        self.addCleanup(conn.close)
        for other in (ASSISTANT, "mgr-elena", "asst-pedro"):
            with self.assertRaises(AccessDenied):
                summary.issue(conn, other, "L-0412")


class Summary(unittest.TestCase):                     # FR-14, NFR-2, NFR-6, AI-6
    def setUp(self):
        self.conn, self.ids = reviewed()
        self.addCleanup(self.conn.close)
        self.s = summary.issue(self.conn, ANALYST, "L-0412")

    def test_every_figure_resolves_to_a_quote_on_its_page(self):   # NFR-2
        self.assertGreaterEqual(len(self.s["figures"]), 10)
        for f in self.s["figures"]:
            doc = extraction.get_document(self.conn, f["document"])
            self.assertEqual(doc["case_id"], "L-0412")
            self.assertIsNone(validator.check(f, extraction.pages_of(self.conn, doc)), f)

    def test_every_link_opens_the_original_at_the_page(self):
        links = re.findall(r'href="\.\./\.\./documents/(D-\d+)\.html#page-(\d+)"', self.s["content"])
        self.assertEqual(len(links), len(self.s["figures"]))
        for doc_id, page in set(links):
            self.assertIn(f'id="page-{page}"', summary.original(self.conn, ANALYST, doc_id))
        reads = self.conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'document.read' "
                                  "AND user_id = ?", (ANALYST,)).fetchone()[0]
        self.assertEqual(reads, len(set(links)))                 # every read of an original is logged

    def test_conflict_shows_every_value_and_the_decision(self):    # S5
        [line] = [x for x in self.s["content"].splitlines() if x.startswith("<p>Salario bruto:")]
        self.assertEqual((line.count("850.00 <a"), line.count("1,400.00 <a")), (2, 1))   # each with its link
        self.assertIn("Verificado por llamada", line)
        self.assertIn("HR confirmed 850.00 by phone", line)
        self.assertNotIn("702.00 <a", line)

    def test_capacity_and_apc_labeled_analyst_entered(self):
        self.assertIn("Capacidad de pago: <b>B/. 212.50 al mes</b> — ingresado por el analista", self.s["content"])
        self.assertIn("Resultado APC: <b>Sin morosidad; dos referencias al día</b> — ingresado por el analista",
                      self.s["content"])

    def test_open_item_shown_with_its_note_and_name_variant_as_information(self):
        self.assertIn("Ficha de la CSS (D-0004): incompleto (marzo, abril). Nota: Ana sends the full CSS record on Friday", self.s["content"])
        self.assertIn("Variante de nombre (informativa, no es conflicto): Ana M. Rodríguez de Pérez", self.s["content"])

    def test_footer_shows_version_date_analyst_and_configuration(self):   # AI-6
        footer = self.s["content"].split("<footer>")[1]
        for part in ("Versión 1", f"Emitido {self.s['issued_at'][:10]}", "Analista: Jorge (analyst)",
                     "salary_margin v1", "checklists v1", "extraction_prompt v1", "fake-model 1"):
            self.assertIn(part, footer)
        self.assertEqual(self.s["config_versions"]["settings"]["salary_margin"], 1)

    def test_other_assistant_cannot_read_it(self):              # NFR-4
        with self.assertRaises(AccessDenied):
            summary.get(self.conn, "asst-pedro", "L-0412")
        self.assertEqual(summary.get(self.conn, "mgr-elena", "L-0412")["version"], 1)


class Versions(unittest.TestCase):                    # R-11, FR-15, S6
    def setUp(self):
        self.conn, self.ids = reviewed()
        self.addCleanup(self.conn.close)
        self.v1 = summary.issue(self.conn, ANALYST, "L-0412")

    def test_late_css_record_opens_version_2_and_keeps_version_1(self):   # S6
        late = upload(self.conn, "X4-css-record-complete.txt", "2026-05-20T09:00:00-05:00")
        case = review.case_row(self.conn, "L-0412")
        self.assertEqual((case["version"], case["stage"]), (2, "ready_for_analyst"))
        self.assertIn(late["id"], log(self.conn, "case.reopen")[0]["after"]["why"])
        v2 = summary.issue(self.conn, ANALYST, "L-0412")
        self.assertEqual([v["version"] for v in summary.versions(self.conn, ANALYST, "L-0412")], [1, 2])
        again = summary.get(self.conn, ANALYST, "L-0412", 1)
        self.assertEqual((again["content"], again["issued_at"]), (self.v1["content"], self.v1["issued_at"]))
        self.assertIn("6 meses", v2["content"])
        self.assertIn(f"Reabierto: documento {late['id']} recibido después de la versión 1", v2["content"])
        self.assertNotIn("incompleto", v2["content"])

    def test_issued_summary_cannot_be_changed_or_deleted(self):
        for sql in ("UPDATE summaries SET content = 'x'", "DELETE FROM summaries"):
            with self.assertRaises(sqlite3.IntegrityError):
                self.conn.execute(sql)

    def test_nothing_new_no_new_version(self):
        with self.assertRaises(ValueError):
            summary.issue(self.conn, ANALYST, "L-0412")
        self.assertEqual(len(summary.versions(self.conn, ANALYST, "L-0412")), 1)

    def test_manager_question_opens_version_2(self):            # FR-15
        with self.assertRaises(AccessDenied):
            review.ask(self.conn, ANALYST, "L-0412", "Why 850?")
        review.ask(self.conn, "mgr-elena", "L-0412", "Who at HR confirmed the salary?")
        self.assertEqual(review.case_row(self.conn, "L-0412")["version"], 2)
        with self.assertRaises(summary.GateClosed) as refused:
            summary.issue(self.conn, ANALYST, "L-0412")
        self.assertEqual(refused.exception.remaining, ["manager question 1 is unanswered"])
        review.answer(self.conn, ANALYST, 1, "The payroll supervisor, by phone on May 14")
        v2 = summary.issue(self.conn, ANALYST, "L-0412")
        self.assertIn("Who at HR confirmed the salary?", v2["content"])
        self.assertIn("The payroll supervisor, by phone on May 14", v2["content"])
        self.assertEqual(summary.get(self.conn, ANALYST, "L-0412", 1)["content"], self.v1["content"])


class Stage(unittest.TestCase):                       # NFR-5, Figure 4
    def test_stage_follows_the_figure_with_who_set_it(self):
        conn, ids = s1()
        self.addCleanup(conn.close)
        self.assertEqual(review.case_row(conn, "L-0412")["stage"], "collecting")
        resolver.set_aside(conn, ASSISTANT, ids["W6"], "another person")
        upload(conn, "X2-apc-authorization.txt")
        upload(conn, "X3-cedula-new-photo.txt")
        upload(conn, "X4-css-record-complete.txt")
        self.assertEqual(review.case_row(conn, "L-0412")["stage"], "ready_for_analyst")
        review.decide(conn, ANALYST, flag(conn, "conflict")["id"], "explained", "typing error in the letter", rev(conn))
        review.enter(conn, ANALYST, "L-0412", "capacity", "B/. 212.50 al mes", rev(conn))
        self.assertEqual(review.case_row(conn, "L-0412")["stage"], "ready_for_analyst")
        review.enter(conn, ANALYST, "L-0412", "apc_result", "Sin morosidad", rev(conn))
        case = review.case_row(conn, "L-0412")
        self.assertEqual((case["stage"], case["stage_set_by"]), ("analyst_reviewed", ANALYST))
        summary.issue(conn, ANALYST, "L-0412")
        self.assertEqual(review.case_row(conn, "L-0412")["stage"], "summary_issued")
        stages = [e["after"]["stage"] for e in log(conn, "case.stage")]
        self.assertEqual(stages, ["ready_for_analyst", "analyst_reviewed"])

    def test_new_held_document_sends_the_case_back_to_collecting(self):
        conn, _ = reviewed()
        self.addCleanup(conn.close)
        self.assertEqual(review.case_row(conn, "L-0412")["stage"], "analyst_reviewed")
        doc, _ = deliver(conn, dict(simulator.notifications()["W6"], message_id="sim-l0412-W6-again",
                                    media_url="sim://l0413/N2-pay-stub.txt"))
        with conn:                                              # make it a person with no open case
            conn.execute("UPDATE cases SET status = 'closed' WHERE id = 'L-0413'")
        pipeline.process(conn, doc["id"], Gateway(FakeModel()))
        self.assertEqual(review.case_row(conn, "L-0412")["stage"], "collecting")

    def test_status_export_has_one_status_per_record_with_who_and_when(self):
        conn, _ = reviewed()
        self.addCleanup(conn.close)
        rows = review.status_export(conn, ANALYST, "L-0412")
        self.assertEqual(len({(r["record"], r["id"]) for r in rows}), len(rows))
        self.assertTrue(all(r["status"] and r["set_by"] for r in rows))
        self.assertIn(("case", "analyst_reviewed", ANALYST), [(r["record"], r["status"], r["set_by"]) for r in rows])
        self.assertIn(("conflict", "verified", ANALYST), [(r["record"], r["status"], r["set_by"]) for r in rows])


class Workbench(unittest.TestCase):                   # FR-2, FR-6, NFR-10
    def test_w6_set_aside_with_a_reason_and_kept(self):
        conn, docs = l0412()
        self.addCleanup(conn.close)
        w6 = docs["W6"]["id"]
        with self.assertRaises(ValueError):
            resolver.set_aside(conn, ASSISTANT, w6, "")
        with self.assertRaises(AccessDenied):
            resolver.set_aside(conn, "asst-pedro", w6, "not ours")
        self.assertEqual(resolver.set_aside(conn, ASSISTANT, w6, "another person")["status"], "set_aside")
        self.assertIsNone(extraction.get_document(conn, w6)["case_id"])
        self.assertTrue(registry.original(conn, docs["W6"]["sha256"]))
        self.assertNotIn(w6, [d["id"] for d in resolver.queue(conn, ASSISTANT)])

    def test_readable_cedula_answers_the_retake(self):          # R-2
        conn, ids = s1()
        self.addCleanup(conn.close)
        upload(conn, "X3-cedula-new-photo.txt")
        retake = extraction.retake_flags(conn, ids["W1"])[0]
        self.assertEqual(retake["status"], "cleared")
        self.assertFalse([f for f in checker.flags(conn, "L-0412") if f["kind"] == "conflict"
                          and f["detail"]["about"] == "cedula"])

    def test_retried_document_goes_on_to_filing(self):          # S7, NFR-10
        conn, docs = l0412()
        self.addCleanup(conn.close)
        doc, _ = deliver(conn, dict(simulator.notifications()["W5"], message_id="sim-l0412-X2",
                                    media_url="sim://l0412/X2-apc-authorization.txt"))
        failed = pipeline.process(conn, doc["id"], Gateway(Scripted(TimeoutError())))
        self.assertEqual(failed["status"], "extraction_failed")
        self.assertTrue([r for r in review.gate(conn, "L-0412") if "extraction failed" in r])
        self.assertEqual(pipeline.retry(conn, ASSISTANT, doc["id"], Gateway(FakeModel()))["status"], "filed")


@unittest.skipIf(TestClient is None, "FastAPI not installed; run with .venv/bin/python")
class ReviewEndpoints(unittest.TestCase):             # I-9, I-10 over HTTP
    def test_review_gate_summary_and_version_2(self):
        conn, ids = collected()
        self.addCleanup(conn.close)
        client, jorge = TestClient(create_app(conn, SECRET)), {"X-User": ANALYST}
        view = client.get("/cases/L-0412/review", headers=jorge).json()
        refused = client.post("/cases/L-0412/summary", headers=jorge)
        self.assertEqual((refused.status_code, len(refused.json()["detail"]["remaining"])), (409, 3))
        conflict = next(f for f in view["flags"] if f["kind"] == "conflict")
        body = {"decision": "verified", "reason": "HR call", "seen_revision": view["case"]["revision"]}
        self.assertEqual(client.post(f"/flags/{conflict['id']}/decide", json=body,
                                     headers={"X-User": ASSISTANT}).status_code, 403)
        r = client.post(f"/flags/{conflict['id']}/decide", json=body, headers=jorge).json()
        self.assertEqual(client.post("/cases/L-0412/entries", headers=jorge, json={
            "field": "capacity", "value": "B/. 212.50 al mes", "seen_revision": 0}).status_code, 409)   # stale
        for field, value in (("capacity", "B/. 212.50 al mes"), ("apc_result", "Sin morosidad")):
            r = client.post("/cases/L-0412/entries", headers=jorge,
                            json={"field": field, "value": value, "seen_revision": r["revision"]}).json()
        self.assertEqual(client.post("/cases/L-0412/summary", headers=jorge).json()["version"], 1)
        page = client.get("/cases/L-0412/summary-v1.html", headers={"X-User": "mgr-elena"})
        self.assertIn("Resumen de expediente L-0412", page.text)
        self.assertEqual(client.get("/cases/L-0412/summary-v1.html", headers={"X-User": "asst-pedro"}).status_code, 403)
        link = re.search(r'href="\.\./\.\./(documents/D-\d+\.html)#page-1"', page.text).group(1)
        self.assertIn("SYNTHETIC TEST DOCUMENT", client.get(f"/{link}", headers=jorge).text)
        client.post("/cases/L-0412/questions", json={"question": "Who confirmed?"}, headers={"X-User": "mgr-elena"})
        self.assertEqual(client.get("/cases/L-0412/review", headers=jorge).json()["case"]["version"], 2)
        self.assertTrue(all(r["status"] for r in client.get("/cases/L-0412/status", headers=jorge).json()))
        self.assertEqual(json.loads(json.dumps(client.get("/cases/L-0412/summaries", headers=jorge).json()))[0]["version"], 1)


if __name__ == "__main__":
    unittest.main()
