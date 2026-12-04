"""Components 7 and 8 on screen (intake/workbench.py): the assistant's workbench and the analyst's
review as pages. The pages add no rule of their own, so these tests check that each form reaches
the core function, that a refusal comes back as a message, and that no page offers a credit
decision (FR-6, FR-11, FR-12, FR-13, FR-16, NFR-4, NFR-8, AI-4)."""
import html
import os
import re
import unittest
from unittest import mock
from urllib.parse import unquote

from intake import checker, extraction, followups, review
from tests.test_checks import s1
from tests.test_filing import l0412
from tests.test_followups import create_app, log
from tests.test_hardening import CREDIT_WORDS
from tests.test_intake import SECRET, TestClient
from tests.test_review import ANALYST, ASSISTANT, collected, flag

CASE = "/ui/cases/L-0412"


def browser(app, user):
    """A browser signed in as one synthetic person (the prototype's cookie)."""
    client = TestClient(app)
    client.cookies.set("intake_user", user)
    return client


def draft_text(page):
    return html.unescape(re.search(r'<textarea name="text" rows="7">(.*?)</textarea>', page, re.S).group(1))


@unittest.skipIf(TestClient is None, "FastAPI not installed; run with .venv/bin/python")
class AssistantPages(unittest.TestCase):              # component 7: FR-6, FR-11, NFR-8
    def test_queue_lists_w1_w6_w7_with_reasons(self):
        conn, docs = l0412()
        self.addCleanup(conn.close)
        page = browser(create_app(conn, SECRET), ASSISTANT).get("/ui/queue").text
        for w, reason in (("W1", "cedula unreadable"), ("W6", "cedula matches no open case"),
                          ("W7", "no cedula on the document")):
            row = re.search(rf'<tr><td><a href="/documents/{docs[w]["id"]}\.html">.*?</tr>', page, re.S).group(0)
            self.assertIn(reason, row)
            self.assertIn('value="L-0412"', row)                  # the chat's case, only as a suggestion
        self.assertNotIn(docs["W2"]["id"], page)                  # filed on the cédula: never in the queue

    def test_filing_from_the_form_is_one_logged_action(self):     # FR-6, S3
        conn, docs = l0412()
        self.addCleanup(conn.close)
        w1 = docs["W1"]["id"]
        page = browser(create_app(conn, SECRET), ASSISTANT).post(
            f"/ui/documents/{w1}/file", data={"case_id": "L-0412", "back": "queue"})
        self.assertIn(f"{w1} filed into L-0412.", page.text)
        doc = extraction.get_document(conn, w1)
        self.assertEqual((doc["status"], doc["case_id"], doc["filed_by"]), ("filed", "L-0412", ASSISTANT))
        self.assertEqual([(e["user_id"], e["target"]) for e in log(conn, "document.file_held")], [(ASSISTANT, w1)])

    def test_set_aside_needs_a_reason(self):
        conn, docs = l0412()
        self.addCleanup(conn.close)
        maria, w6 = browser(create_app(conn, SECRET), ASSISTANT), docs["W6"]["id"]
        refused = maria.post(f"/ui/documents/{w6}/set-aside", data={"reason": "", "back": "queue"})
        self.assertIn("Refused: setting a document aside needs a reason", refused.text)
        maria.post(f"/ui/documents/{w6}/set-aside", data={"reason": "another person's pay stub", "back": "queue"})
        self.assertEqual(extraction.get_document(conn, w6)["status"], "set_aside")

    def test_only_the_cases_assistant_sends_and_only_on_the_button(self):   # FR-11, I-8, NFR-8
        conn, _ = s1()
        self.addCleanup(conn.close)
        app = create_app(conn, SECRET)
        maria = browser(app, ASSISTANT)
        page = maria.post(f"{CASE}/followup", data={"back": "L-0412"}).text
        self.assertIn("Draft ready. Nothing has been sent.", page)
        text, form = draft_text(page), "/ui/followups/F-0001"
        self.assertEqual(text, followups.get(conn, "F-0001")["draft"])
        for other, why in (("asst-pedro", "not on case L-0412"), (ANALYST, "role analyst may not followup.send")):
            refused = browser(app, other).post(form, data={"do": "send", "text": text, "back": "L-0412"},
                                               follow_redirects=False)
            self.assertIn(f"err=Refused: {why}", unquote(refused.headers["location"]))
        bad = maria.post(form, data={"do": "save", "text": text + " Tu tasa será 5.00", "back": "L-0412"})
        self.assertIn("Refused: contains an amount; blocked word: tasa", bad.text)     # R-9 on the edit
        maria.get(CASE)                                           # reading the page sends nothing
        self.assertEqual(followups.outbox(conn, ASSISTANT, "L-0412"), [])
        sent = maria.post(form, data={"do": "send", "text": text, "back": "L-0412"})
        self.assertIn("Sent to the case&#x27;s own chat as sim-out-0001", sent.text)
        [message] = followups.outbox(conn, ASSISTANT, "L-0412")
        self.assertEqual((message["sent_by"], message["text"]), (ASSISTANT, text))
        self.assertEqual(len(log(conn, "followup.send")), 1)

    def test_assistant_gets_no_form_for_the_analysts_decisions(self):       # AI-4: each point has its person
        conn, _ = collected()
        self.addCleanup(conn.close)
        page = browser(create_app(conn, SECRET), ASSISTANT).get(CASE).text
        for action in ("/decide", "/entries", "/summary"):
            self.assertNotIn(f'{action}"', page)
        self.assertIn('/note"', page)


@unittest.skipIf(TestClient is None, "FastAPI not installed; run with .venv/bin/python")
class AnalystPages(unittest.TestCase):                # component 8: FR-12, FR-13, I-9
    def setUp(self):
        self.conn, self.ids = collected()
        self.addCleanup(self.conn.close)
        self.app = create_app(self.conn, SECRET)
        self.jorge = browser(self.app, ANALYST)
        self.conflict = flag(self.conn, "conflict")["id"]

    def seen(self):
        return re.search(r'name="seen_revision" value="(\d+)"', self.jorge.get(CASE).text).group(1)

    def test_conflict_shows_every_value_with_its_source(self):   # FR-9, NFR-2
        page = self.jorge.get(CASE).text
        for w, amount in (("W2", "850.00"), ("W4", "850.00"), ("W5", "1,400.00")):
            self.assertRegex(page, rf'{amount} <a class="small" href="/documents/{self.ids[w]}\.html#page-\d"')
        self.assertIn("name written differently (shown, never a conflict)", page)

    def test_decision_form_records_the_reason(self):             # FR-12, S5
        page = self.jorge.post(f"/ui/flags/{self.conflict}/decide", data={
            "decision": "verified", "reason": "HR confirmed 850.00 by phone", "seen_revision": self.seen(),
            "back": "L-0412"}).text
        self.assertIn("Decision recorded with your name and reason.", page)
        self.assertIn("reason: HR confirmed 850.00 by phone", page)
        [f] = [f for f in checker.flags(self.conn, "L-0412") if f["id"] == self.conflict]
        self.assertEqual((f["status"], f["decided_by"], f["reason"]), ("verified", ANALYST, "HR confirmed 850.00 by phone"))

    def test_decision_without_reason_or_on_a_stale_page_is_refused(self):   # I-9
        no_reason = self.jorge.post(f"/ui/flags/{self.conflict}/decide", data={
            "decision": "verified", "reason": "", "seen_revision": self.seen(), "back": "L-0412"})
        self.assertIn("Refused: a decision needs a reason", no_reason.text)
        stale = self.jorge.post(f"/ui/flags/{self.conflict}/decide", data={
            "decision": "verified", "reason": "HR call", "seen_revision": "0", "back": "L-0412"})
        self.assertIn("changed since you read it", stale.text)
        self.assertEqual(flag(self.conn, "conflict")["status"], "open")

    def test_gate_refusal_lists_what_remains_then_the_summary_is_issued(self):   # FR-13, R-10
        refused = self.jorge.post(f"{CASE}/summary", data={"back": "L-0412"}).text
        self.assertIn("Summary refused by the gate (R-10). What remains:", refused)
        for item in ("conflict on gross salary is undecided", "capacity is not entered", "APC result is not entered"):
            self.assertIn(f"<li>{item}", refused)
        self.assertEqual(len(log(self.conn, "summary.refused")), 1)
        self.jorge.post(f"/ui/flags/{self.conflict}/decide", data={
            "decision": "verified", "reason": "HR call", "seen_revision": self.seen(), "back": "L-0412"})
        for field, value in (("capacity", "B/. 212.50 al mes"), ("apc_result", "Sin morosidad")):
            self.jorge.post(f"{CASE}/entries", data={"field": field, "value": value, "seen_revision": self.seen(),
                                                     "back": "L-0412"})
        self.assertIn("analyst-entered", self.jorge.get(CASE).text)
        issued = self.jorge.post(f"{CASE}/summary", data={"back": "L-0412"}).text
        self.assertIn("Summary version 1 issued.", issued)
        self.assertEqual(review.case_row(self.conn, "L-0412")["stage"], "summary_issued")
        summary = browser(self.app, "mgr-elena").get("/cases/L-0412/summary-v1.html")   # the manager, in a browser
        self.assertIn("Resumen de expediente L-0412", summary.text)
        source = re.search(r'href="\.\./\.\./(documents/D-\d+\.html)#page-1"', summary.text).group(1)
        self.assertIn("SYNTHETIC TEST DOCUMENT", self.jorge.get(f"/{source}").text)

    def test_manager_question_on_an_issued_summary_opens_version_2(self):   # FR-15
        self.jorge.post(f"/ui/flags/{self.conflict}/decide", data={
            "decision": "explained", "reason": "typing error", "seen_revision": self.seen(), "back": "L-0412"})
        for field in ("capacity", "apc_result"):
            self.jorge.post(f"{CASE}/entries", data={"field": field, "value": "ok", "seen_revision": self.seen(),
                                                     "back": "L-0412"})
        self.jorge.post(f"{CASE}/summary", data={"back": "L-0412"})
        elena = browser(self.app, "mgr-elena")
        self.assertIn("Question recorded.", elena.post(f"{CASE}/questions", data={
            "question": "Who confirmed the salary?", "back": "L-0412"}).text)
        page = self.jorge.get(CASE).text
        self.assertIn("version 2", page)
        self.assertIn("Summary version 1</b>", page)             # still listed, read-only


@unittest.skipIf(TestClient is None, "FastAPI not installed; run with .venv/bin/python")
class AccessAndLimits(unittest.TestCase):             # NFR-4, FR-16
    def setUp(self):
        self.conn, self.ids = collected()
        self.addCleanup(self.conn.close)
        self.app = create_app(self.conn, SECRET)

    def test_outside_user_gets_a_refusal_page_and_the_attempt_is_logged(self):
        pedro = browser(self.app, "asst-pedro")
        for path in (CASE, f"/documents/{self.ids['W2']}.html", "/cases/L-0412/summary-v1.html"):
            page = pedro.get(path)
            self.assertEqual(page.status_code, 403, path)
            self.assertIn("Refused: not on case L-0412. The attempt was logged.", page.text)
            self.assertNotIn("Traceback", page.text)
        self.assertEqual({e["user_id"] for e in log(self.conn, "access.refused")}, {"asst-pedro"})
        self.assertNotIn("L-0412", pedro.get("/ui/cases").text)
        self.assertEqual(browser(self.app, ANALYST).get("/ui/queue").status_code, 403)   # the queue is the assistant's

    def test_nobody_signed_in_is_sent_to_the_list_of_people(self):
        nobody = TestClient(self.app)
        for path in ("/ui/queue", "/ui/cases", CASE):
            self.assertEqual(nobody.get(path, follow_redirects=False).headers["location"], "/")
        self.assertIn("This list replaces sign-in in the prototype.", nobody.get("/").text)
        self.assertEqual(nobody.get("/?as=system:intake", follow_redirects=False).status_code, 200)   # not a person
        chosen = nobody.get("/?as=asst-maria", follow_redirects=False)
        self.assertEqual(chosen.headers["location"], "/ui/queue")
        self.assertEqual(nobody.get(f"{CASE}?as=anl-jorge").status_code, 200)   # ?as= on any page

    def test_no_page_offers_a_credit_decision(self):             # FR-16
        controls = []
        for user in (ASSISTANT, ANALYST, "mgr-elena"):
            client = browser(self.app, user)
            for path in ("/", "/ui/queue", "/ui/cases", CASE, "/ui/cases/L-0413"):
                page = client.get(path).text
                controls += re.findall(r"<button[^>]*>(.*?)</button>", page, re.S)
                controls += re.findall(r'<option value="[^"]*"[^>]*>(.*?)</option>', page)
                controls += re.findall(r'<form[^>]* action="([^"]*)"', page)
                controls += re.findall(r'<(?:input|select|textarea)[^>]* name="([^"]*)"', page)
        self.assertGreater(len(controls), 30)
        for word in CREDIT_WORDS:
            self.assertFalse([c for c in controls if word in c.lower()], word)

    def test_the_simulator_page_exists_only_in_the_demo_server(self):
        self.assertEqual(browser(self.app, ASSISTANT).get("/ui/simulator").status_code, 404)
        demo = browser(create_app(self.conn, SECRET, demo=True), ASSISTANT)
        with mock.patch.dict(os.environ, {"INTAKE_TODAY": "2026-05-14"}):
            self.assertIn("is now <b>2026-05-14</b>", demo.get("/ui/simulator").text)
            posted = demo.post("/ui/simulator/x4", data={"back": "simulator"}).text
            self.assertRegex(posted, r"Posted on 2026-05-20\. X4 is D-\d+, filed in L-0412")
            self.assertEqual(os.environ["INTAKE_TODAY"], "2026-05-20")      # the late record's own day
            reopened = log(self.conn, "document.file")[-1]
            self.assertTrue(reopened["at"].startswith("2026-05-20T"))       # and its records carry that day


if __name__ == "__main__":
    unittest.main()
