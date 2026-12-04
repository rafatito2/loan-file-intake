"""End-to-end demonstration on synthetic data, in one process, with a temporary database.

    python -m intake.demo                    # fake model, no key, no network
    python -m intake.demo --model gemini --delay 6

Part 1 is the normal path (L-0413: six correct documents). Part 2 is L-0412 with its planted
defects and the exception paths. Each step runs as the named synthetic user through the same
functions the HTTP endpoints call. The summaries are written to out/. Exits 1 if any expected
outcome is not met."""
import argparse
import hashlib
import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path

from intake import (audit, cases, checker, db, extraction, followups, pipeline, resolver, review, seed,
                    simulator, summary, validator, webhook)
from intake.access import AccessDenied
from intake.gateway import Gateway, default_model

SECRET, MARIA, PEDRO, JORGE, ELENA = "demo-secret", "asst-maria", "asst-pedro", "anl-jorge", "mgr-elena"
BAD_DRAFT = "Hola, tu préstamo de B/. 5,000.00 fue aprobado. Envía la autorización APC."


class DemoModel:
    """The chosen model, plus two planted failures: timeouts on one document (S7) and one bad draft (AI-3)."""
    def __init__(self, base, delay):
        self.base, self.delay, self.timeouts, self.bad_drafts, self.calls = base, delay, 0, 0, 0
        self.name = base.name

    @property
    def version(self):
        return self.base.version

    def complete(self, prompt, request, timeout):
        self.calls += 1
        if self.timeouts and "pages" in request:
            self.timeouts -= 1
            raise TimeoutError()
        if self.bad_drafts and "items" in request:
            self.bad_drafts -= 1
            return BAD_DRAFT
        time.sleep(self.delay)
        return self.base.complete(prompt, request, timeout)


class Demo:
    def __init__(self, conn, model, out):
        self.conn, self.model, self.gateway, self.out = conn, model, Gateway(model), Path(out)
        self.failed, self.passed, self.times, self.started = [], 0, [], time.perf_counter()

    def title(self, text):
        print(f"\n== {text} ==")

    def say(self, text=""):
        print(f"  {text}")

    def expect(self, ok, text):
        self.passed += bool(ok)
        if not ok:
            self.failed.append(text)
        print(f"  [{'ok' if ok else 'FAILED'}] {text}")

    def timed(self, label, fn):
        start = time.perf_counter()
        result = fn()
        self.times.append((label, time.perf_counter() - start))
        return result

    def refused(self, error, fn):
        try:
            fn()
        except error as e:
            return e
        return None

    def arrive(self, case, only=None, bad_signature=False):
        """Post the simulator's notifications through the signed webhook, then run the pipeline."""
        docs = {}
        for n, payload in simulator.notifications(case).items():
            if only and n not in only:
                continue
            body = simulator.body_of(payload)
            sign = "wrong" if bad_signature else webhook.sign(SECRET, body)
            start = time.perf_counter()
            doc, created = webhook.handle(self.conn, SECRET, body, sign, simulator.fetch_media)
            if created:
                doc = pipeline.process(self.conn, doc["id"], self.gateway)
            self.times.append((f"{n} registered to filed or held", time.perf_counter() - start))
            docs[n] = doc
            where = {"filed": f"filed in {doc['case_id']}", "held": f"HELD: {doc['hold_reason']}"
                     + (f" (suggested: {doc['suggested_case']})" if doc["suggested_case"] else ""),
                     "duplicate": f"DUPLICATE of {doc['duplicate_of']}, not extracted",
                     "extraction_failed": "EXTRACTION FAILED, waiting in the queue"}[doc["status"]]
            self.say(f"{n} {doc['id']} {extraction.doc_type(doc) or '-':<18} {where}"
                     f"{'' if created else ' (already registered, nothing new)'}")
        return docs

    def write(self, case_id, s):
        """Write one issued summary and the originals its links open."""
        path = self.out / "cases" / case_id / f"summary-v{s['version']}.html"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(s["content"], encoding="utf-8")
        (self.out / "documents").mkdir(exist_ok=True)
        for doc_id in sorted(set(re.findall(r'documents/([\w-]+)\.html', s["content"]))):
            (self.out / "documents" / f"{doc_id}.html").write_text(
                summary.original(self.conn, JORGE, doc_id), encoding="utf-8")
        self.say(f"written: {path}")

    def figures_resolve(self, s):
        return all(validator.check(f, extraction.pages_of(self.conn, extraction.get_document(self.conn, f["document"])))
                   is None for f in s["figures"])

    def enter(self, case_id, capacity, apc):
        for field, value in (("capacity", capacity), ("apc_result", apc)):
            review.enter(self.conn, JORGE, case_id, field, value, review.case_row(self.conn, case_id)["revision"])

    # ---------------------------------------------------------------- part 1
    def normal_path(self):
        c = "L-0413"
        os.environ["INTAKE_TODAY"] = "2026-05-08"
        self.title("1. Normal path: L-0413, Rosa Castillo, six correct documents")
        docs = self.arrive("l0413")
        self.expect({d["status"] for d in docs.values()} == {"filed"} and {d["case_id"] for d in docs.values()} == {c},
                    "all six filed on an exact cédula match, by the pipeline")
        self.expect(resolver.queue(self.conn, MARIA) == [], "nothing waits in the assistant's queue")
        self.expect(not [f for f in checker.flags(self.conn, c) if f["status"] != "cleared"],
                    "no flag raised: no false alarm on a clean file (NFR-7)")
        self.expect(followups.open_items(self.conn, c) == [], "no follow-up needed")
        self.expect(review.case_row(self.conn, c)["stage"] == "ready_for_analyst", "case is ready for the analyst")
        self.say(f"gate before the analyst's entries: {'; '.join(review.gate(self.conn, c))}")
        self.enter(c, "B/. 275.00 al mes", "Sin morosidad")
        s = self.timed("L-0413 summary issued", lambda: summary.issue(self.conn, JORGE, c))
        self.expect(s["version"] == 1 and self.figures_resolve(s),
                    f"summary issued as version 1; its {len(s['figures'])} figures each resolve to a quote on the page")
        self.write(c, s)

    # ---------------------------------------------------------------- part 2
    def exceptions(self):
        c, conn = "L-0412", self.conn
        os.environ["INTAKE_TODAY"] = "2026-05-13"
        self.title("2. Exceptions: L-0412, Ana Rodríguez, W1 to W7 over three days")
        first = self.arrive("l0412", only=("W1", "W2", "W3", "W4"))
        self.model.timeouts = 3                                  # the model times out on W5: call and two retries
        docs = dict(first, **self.arrive("l0412", only=("W5", "W6", "W7")))
        ids = {w: d["id"] for w, d in docs.items()}
        self.expect(docs["W3"]["status"] == "duplicate", "W3 is a duplicate of W2 and is kept, not extracted (R-1)")
        self.expect(docs["W1"]["status"] == "held" and docs["W1"]["suggested_case"] == c,
                    "W1 held: number unreadable, L-0412 only suggested (S3)")
        self.expect(docs["W6"]["status"] == "held" and docs["W6"]["case_id"] is None,
                    "W6 held although it came from Ana's chat and has her surname (S2)")
        self.expect(docs["W5"]["status"] == "extraction_failed", "W5 marked extraction failed after two retries (S7)")
        self.expect(conn.execute("SELECT COUNT(*) FROM documents WHERE case_id = ? AND sha256 IN "
                                 "(SELECT sha256 FROM documents WHERE id = ?)", (c, ids["W6"])).fetchone()[0] == 0,
                    "zero wrong-case filings")

        self.title("3. Intake exceptions")
        self.arrive("l0412", only=("W2",))
        self.expect(conn.execute("SELECT COUNT(*) FROM documents WHERE chat = ?", (seed.ANA_CHAT,)).fetchone()[0] == 7,
                    "W2 notification replayed: still seven documents (NFR-10)")
        self.expect(self.refused(webhook.BadSignature, lambda: self.arrive("l0412", only=("W1",), bad_signature=True)),
                    "notification with a bad signature refused (I-1)")
        self.expect(self.refused(AccessDenied, lambda: cases.get_case(conn, PEDRO, c)),
                    "assistant from another case refused when reading L-0412, and the attempt is logged (NFR-4)")

        self.title("4. The assistant's queue (María)")
        for d in resolver.queue(conn, MARIA):
            self.say(f"{d['id']} {d['status']}: {d['hold_reason'] or 'the model did not answer'}")
        w5 = pipeline.retry(conn, MARIA, ids["W5"], self.gateway)
        self.expect(w5["status"] == "filed", "W5 retried alone and filed (NFR-10)")

        self.title("5. The gate refuses the summary (Jorge)")
        seen = review.view(conn, JORGE, c)["case"]["revision"]   # Jorge opens the case now
        e = self.refused(summary.GateClosed, lambda: summary.issue(conn, JORGE, c))
        for r in (e.remaining if e else []):
            self.say(f"remaining: {r}")
        self.expect(e and any(ids["W1"] in r and "held" in r for r in e.remaining)
                    and any("conflict on gross salary is undecided" in r for r in e.remaining),
                    "summary refused, naming the held documents and the open conflict (FR-13)")

        self.title("6. María files or sets aside what was held")
        w1 = resolver.file_held(conn, MARIA, ids["W1"], c)
        resolver.file_held(conn, MARIA, ids["W7"], c)
        self.expect(w1["filed_by"] == MARIA, "W1 and W7 filed into L-0412, one logged action each (FR-6)")
        w6 = resolver.set_aside(conn, MARIA, ids["W6"], "talonario de otra persona, enviado por error")
        self.expect(w6["status"] == "set_aside" and w6["case_id"] is None, "W6 set aside with a reason, never filed")

        self.say("File checks now (rules R-5 to R-8, no model):")
        flags = [f for f in checker.flags(conn, c) if f["status"] != "cleared"]
        for f in flags:
            what = "name written differently: " + f["detail"]["value"] if f["kind"] == "name_variant" else review.describe(f)
            if f["kind"] == "conflict":
                what += ": " + ", ".join(f"{v['value']:,.2f} [{v['document']} p.{v['page']}]" for v in f["detail"]["values"])
            self.say(f"  {f['kind']:<13} {f['status']:<5} {what}")
        self.expect(sorted(f["kind"] for f in flags) == ["conflict", "incomplete", "missing", "name_variant", "retake"],
                    "exactly the five planted defects, and no other flag (S1, NFR-7)")
        conflict = next(f for f in flags if f["kind"] == "conflict")
        self.expect(sorted(v["value"] for v in conflict["detail"]["values"]) == [850.0, 850.0, 1400.0],
                    "salary conflict lists 1,400 against 850 and 850, each with its source; net 702 left out (FR-9)")
        self.expect(next(f for f in flags if f["kind"] == "name_variant")["status"] == "info",
                    "W7's married name is shown as a variant, not a conflict (FR-8)")

        self.title("7. Follow-up (María)")
        self.model.bad_drafts = 1                                # the first draft breaks R-9
        f = self.timed("follow-up drafted", lambda: followups.draft(conn, MARIA, c, self.gateway))
        rejected = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'draft.rejected'").fetchone()[0]
        self.expect(rejected == 1, "a draft with an amount and 'aprobado' was rejected by R-9, logged and regenerated once (AI-3)")
        for line in (f["draft"] or "(no draft)").splitlines():
            self.say(f"| {line}")
        self.expect(f["status"] == "drafted" and [i["kind"] for i in f["items"]] == ["missing", "retake", "incomplete"],
                    "draft names the three open items and nothing else (S4)")
        self.expect(followups.outbox(conn, MARIA, c) == [], "nothing sent yet")
        self.expect(self.refused(AccessDenied, lambda: followups.send(conn, PEDRO, f["id"])),
                    "another assistant cannot send it")
        self.expect(self.refused(ValueError, lambda: followups.edit(conn, MARIA, f["id"], f["draft"] + " Tu tasa será 5.00")),
                    "an edit adding a rate and a number is refused")
        sent = followups.send(conn, MARIA, f["id"])
        [message] = followups.outbox(conn, MARIA, c)
        self.expect(sent["sent_by"] == MARIA and message["chat"] == seed.ANA_CHAT,
                    f"sent by María's action to Ana's own chat ({message['message_id']}, send simulator)")

        self.title("8. Ana answers: APC authorization and a new cédula photo")
        os.environ["INTAKE_TODAY"] = "2026-05-14"
        late = self.arrive("l0412-replies", only=("X2", "X3"))
        self.expect({d["status"] for d in late.values()} == {"filed"}, "both filed on the cédula, without a person")
        left = followups.open_items(conn, c)
        self.expect([i["kind"] for i in left] == ["incomplete"], "APC and retake items closed; the CSS months still open")
        css = next(f for f in checker.flags(conn, c) if f["kind"] == "incomplete" and f["status"] == "open")
        review.note(conn, MARIA, css["id"], "Ana envía la ficha completa el viernes")

        self.title("9. Analyst review (Jorge)")
        stale = self.refused(review.Stale, lambda: review.decide(conn, JORGE, conflict["id"], "verified", "RRHH", seen))
        self.expect(stale, "decision made on the case as it was before the new documents is refused (I-9)")
        self.expect(self.refused(AccessDenied, lambda: review.decide(conn, MARIA, conflict["id"], "explained", "x", 0)),
                    "the assistant cannot decide a conflict")
        review.decide(conn, JORGE, conflict["id"], "verified",
                      "RRHH confirmó 850.00 por teléfono; la carta tiene un error", review.case_row(conn, c)["revision"])
        self.enter(c, "B/. 212.50 al mes", "Sin morosidad; dos referencias al día")
        case = review.case_row(conn, c)
        self.expect((case["stage"], case["stage_set_by"]) == ("analyst_reviewed", JORGE),
                    "conflict verified by a call, capacity and APC entered by the analyst: analyst reviewed (FR-12)")
        v1 = self.timed("L-0412 summary v1 issued", lambda: summary.issue(conn, JORGE, c))
        self.expect(v1["version"] == 1 and self.figures_resolve(v1),
                    f"summary version 1 issued; its {len(v1['figures'])} figures each resolve to a quote on the page (NFR-2)")
        self.write(c, v1)

        self.title("10. A late document opens version 2")
        os.environ["INTAKE_TODAY"] = "2026-05-20"
        before = hashlib.sha256(v1["content"].encode()).hexdigest()
        self.arrive("l0412-replies", only=("X4",))
        self.expect(review.case_row(conn, c)["version"] == 2, "complete CSS record filed after the summary: case reopened as version 2")
        v2 = self.timed("L-0412 summary v2 issued", lambda: summary.issue(conn, JORGE, c))
        again = summary.get(conn, ELENA, c, 1)
        self.expect(hashlib.sha256(again["content"].encode()).hexdigest() == before and v2["version"] == 2,
                    "version 2 issued; version 1 is byte-identical (S6)")
        self.expect(self.refused(sqlite3.IntegrityError, lambda: conn.execute("UPDATE summaries SET content = ''")),
                    "an issued summary cannot be edited")
        self.write(c, v2)

        self.title("11. Audit and human control")
        self.expect(self.refused(sqlite3.IntegrityError, lambda: conn.execute("DELETE FROM audit_log")),
                    "audit log refuses edits and deletes (NFR-9)")
        people = conn.execute("SELECT COUNT(*) FROM audit_log WHERE case_id = ? AND action IN ('document.file_held', "
                              "'document.set_aside', 'followup.send', 'flag.decide', 'flag.note', 'entry.set', "
                              "'summary.issue') AND user_id LIKE 'system%'", (c,)).fetchone()[0]
        self.expect(people == 0, "no filing by hand, send, decision, entry or summary was made by the pipeline (NFR-8)")
        self.say(f"audit entries for L-0412: {len(audit.export(conn, c))}; model calls: {self.model.calls} "
                 f"({self.model.name} {self.model.version})")

    def report(self):
        self.title("Timing (this run, in one process)")
        docs = [t for label, t in self.times if "registered to" in label]
        self.say(f"registered to filed or held: {len(docs)} notifications, slowest {max(docs):.3f} s (NFR-1 target: 2 min)")
        for label, t in self.times:
            if "registered to" not in label:
                self.say(f"{label}: {t:.3f} s")
        self.say(f"whole demonstration: {time.perf_counter() - self.started:.2f} s")
        print(f"\n{self.passed} expected outcomes met, {len(self.failed)} not met.")
        for text in self.failed:
            print(f"  NOT MET: {text}")
        return 1 if self.failed else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="out", help="folder for the summaries (default: out)")
    ap.add_argument("--model", choices=("fake", "gemini"), default=os.environ.get("INTAKE_MODEL", "fake"))
    ap.add_argument("--delay", type=float, default=0, help="seconds to wait before each model call")
    args = ap.parse_args()
    os.environ["INTAKE_MODEL"] = args.model
    with tempfile.TemporaryDirectory() as tmp:
        conn = seed.load(db.connect(os.path.join(tmp, "demo.sqlite3")))
        demo = Demo(conn, DemoModel(default_model(), args.delay), args.out)
        print(f"Loan file intake demonstration. Synthetic data only; model: {demo.model.name}; no message is really sent.")
        demo.normal_path()
        demo.exceptions()
        code = demo.report()
        conn.close()
    sys.exit(code)


if __name__ == "__main__":
    main()
