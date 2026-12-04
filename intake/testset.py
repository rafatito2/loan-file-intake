"""The ten synthetic cases with planted defects (AI-5, NFR-1, NFR-7), run end to end.

samples/cases.json holds each case: who the applicant is, what is planted, every arrival and the
outcome the rules require. All ten share one database. Each arrival goes through the signed
webhook and the pipeline in time order; where the file says so, the assistant then files or sets
aside the held document. At the end each case's flags are compared with the expected ones and
the assistant asks for the follow-up, which goes through R-9.

    python -m intake.evaluate --cases
    python -m intake.evaluate --cases --model gemini --delay 6
"""
import json
import os
import time
from collections import Counter

from intake import cases, checker, db, extraction, followups, pipeline, resolver, seed, simulator, webhook

ASSISTANT, ANALYST, SECRET = "asst-maria", "anl-jorge", "test-set-secret"


def load():
    with open(simulator.SAMPLES / "cases.json", encoding="utf-8") as f:
        return json.load(f)


def model_calls(*sources):
    """{'model version': {'ok': n, 'failed': n}} from the audit log: which model answered each call.
    A source is a connection, or (connection, last audit entry to leave out)."""
    out = {}
    for conn, after in (s if isinstance(s, tuple) else (s, 0) for s in sources):
        for r in conn.execute("SELECT after FROM audit_log WHERE action = 'model.call' AND id > ? ORDER BY id",
                              (after,)):
            call = json.loads(r["after"])
            count = out.setdefault(f"{call['model']} {call['model_version']}", Counter())
            count["ok" if call["outcome"] == "ok" else "failed"] += 1
    return out


def failed_calls(*sources):
    """Counter of why calls failed (timeout, model error, malformed output), from the audit log."""
    why = Counter()
    for conn, after in (s if isinstance(s, tuple) else (s, 0) for s in sources):
        for r in conn.execute("SELECT after FROM audit_log WHERE action = 'model.call' AND id > ? ORDER BY id",
                              (after,)):
            outcome = json.loads(r["after"])["outcome"]
            if outcome != "ok":
                why[outcome.split(":")[0]] += 1
    return why


def calls_line(*sources):
    line = "Model calls, from the audit log: " + "; ".join(
        f"{name}: {c['ok']} answered" + (f", {c['failed']} failed and retried" if c["failed"] else "")
        for name, c in model_calls(*sources).items())
    why = failed_calls(*sources)
    return line + (" (" + ", ".join(f"{k}: {n}" for k, n in sorted(why.items())) + ")" if why else "")


def _flag_name(flag, labels):
    """A stored flag in the words of cases.json: 'css:W4=marzo,abril', 'salary:net', 'retake:W1:cedula'."""
    kind, d, doc = flag["kind"], flag["detail"], labels.get(flag["document_id"], flag["document_id"])
    if kind == "missing":
        return f"missing:{d['document_type']}"
    if kind == "retake":
        return f"retake:{doc}:{d['field']}"
    if kind == "incomplete":
        return f"css:{doc}={','.join(d['missing'])}"
    if kind == "conflict":
        return f"cedula:{doc}" if d["about"] == "cedula" else f"salary:{d['about'].split()[0]}"
    return f"{'name' if kind == 'name_variant' else kind}:{doc}"


def _outcome(conn, doc, labels):
    """What happened to one document, shaped like the 'expect' entry of cases.json."""
    if doc["status"] == "filed":
        return {"status": "filed", "case": doc["case_id"]}
    if doc["status"] == "held":
        return {"status": "held", "reason": doc["hold_reason"], "suggestion": doc["suggested_case"]}
    if doc["status"] == "duplicate":
        return {"status": "duplicate", "of": labels.get(doc["duplicate_of"], doc["duplicate_of"])}
    return {"status": doc["status"]}


def run(gateway, data=None):
    """Run every case. Returns (rows, conn); a row passes only when nothing differs from cases.json."""
    data = data or load()
    before = os.environ.get("INTAKE_TODAY")
    os.environ["INTAKE_TODAY"] = data["today"]
    try:
        return _run(gateway, data)
    finally:
        os.environ.pop("INTAKE_TODAY") if before is None else os.environ.update(INTAKE_TODAY=before)


def _run(gateway, data):
    conn = seed.load(db.connect())
    existing = cases.open_cases(conn)
    for c in data["cases"]:
        if c["id"] not in existing:
            cases.create_case(conn, ASSISTANT, c["id"], c["cedula"], c["applicant"], c["loan_type"],
                              chat=c["chat"], assistant=ASSISTANT, analyst=ANALYST)
    rows = {c["id"]: {"case": c["id"], "planted": c["planted"], "documents": len(c["arrivals"]),
                      "filed_right": 0, "filed_expected": 0, "wrong_case": 0, "kept_right": 0, "kept_expected": 0,
                      "slowest": 0.0, "notes": []} for c in data["cases"]}
    labels = {}                                              # document ID -> arrival label

    arrivals = sorted(((a["time"], c, a) for c in data["cases"] for a in c["arrivals"]), key=lambda x: x[0])
    for _, c, a in arrivals:
        row, want = rows[c["id"]], a["expect"]
        body = simulator.body_of({"message_id": f"set-{a['label']}", "chat": a.get("chat", c["chat"]),
                                  "phone": a.get("phone", c["phone"]), "media_url": f"sim://{a['file']}",
                                  "time": a["time"]})
        start = time.perf_counter()
        doc, _ = webhook.handle(conn, SECRET, body, webhook.sign(SECRET, body), simulator.fetch_media)
        if doc["status"] == "registered":
            doc = pipeline.process(conn, doc["id"], gateway)
        row["slowest"] = max(row["slowest"], time.perf_counter() - start)
        labels[doc["id"]] = a["label"]
        got = _outcome(conn, doc, labels)
        if got["status"] == "filed" and want["status"] != "duplicate" and got != want:
            row["wrong_case"] += 1                           # filed where the cédula does not put it
        key = "filed" if want["status"] == "filed" else "kept"
        row[f"{key}_expected"] += 1
        if got == want:
            row[f"{key}_right"] += 1
        else:
            row["notes"].append(f"{a['label']}: expected {want}, got {got}")
        if a.get("type") and doc["proposed_type"] != a["type"]:
            row["notes"].append(f"{a['label']}: expected type {a['type']}, got {doc['proposed_type']}")
        then = a.get("then", {})
        if doc["status"] == "held" and "file" in then:       # the assistant's one logged action
            resolver.file_held(conn, ASSISTANT, doc["id"], then["file"])
        elif doc["status"] == "held" and "set_aside" in then:
            resolver.set_aside(conn, ASSISTANT, doc["id"], then["set_aside"])

    for c in data["cases"]:
        row, cid = rows[c["id"]], c["id"]
        raised = {_flag_name(f, labels) for f in checker.flags(conn, cid) if f["status"] != "cleared"}
        expected = set(c["flags"])
        defects = {f for f in expected if not f.startswith("name:")}      # a name variant is not a defect
        row.update(defects_raised=len(defects & raised), defects_expected=len(defects),
                   unexpected=sorted(raised - expected))
        row["notes"] += [f"flag not raised: {f}" for f in sorted(expected - raised)]
        row["notes"] += [f"unexpected flag: {f}" for f in row["unexpected"]]

        items = followups.open_items(conn, cid)
        asked = sorted(i["ask"] + (f" ({i['reason']})" if i["reason"] else "") for i in items)
        if asked != sorted(c["draft"]):
            row["notes"].append(f"follow-up items: expected {sorted(c['draft'])}, got {asked}")
        row["draft_needed"], row["draft_ok"], row["draft_text"] = bool(items), not items, None
        if items:
            f = followups.draft(conn, ASSISTANT, cid, gateway)
            row["draft_text"] = f["draft"]
            row["draft_ok"] = f["status"] == "drafted" and not followups.problems(conn, f["draft"], items)
            if not row["draft_ok"]:
                row["notes"].append("no draft passed R-9; it is left to the assistant")
        row["pass"] = not row["notes"] and row["wrong_case"] == 0 and row["draft_ok"]
    return list(rows.values()), conn


def report(rows, conn, out=print):
    """Print one row per case and the totals. Returns True when every case passes."""
    out(f"{'case':<7} {'docs':<5} {'filed right':<12} {'wrong case':<11} {'held or dup':<12} {'defects raised':<15} "
        f"{'unexpected':<11} {'draft':<12} {'slowest':<9} result")
    for r in rows:
        draft = "none needed" if not r["draft_needed"] else "passes R-9" if r["draft_ok"] else "FAILS R-9"
        out(f"{r['case']:<7} {r['documents']:<5} {_of(r, 'filed'):<12} {r['wrong_case']:<11} {_of(r, 'kept'):<12} "
            f"{_of(r, 'defects', 'raised'):<15} {len(r['unexpected']):<11} {draft:<12} "
            f"{format(r['slowest'], '.3f') + ' s':<9} {'pass' if r['pass'] else 'FAIL'}")
        out(f"    planted: {r['planted']}")
        for note in r["notes"]:
            out(f"    MISS: {note}")
    total = lambda key: sum(r[key] for r in rows)
    drafts = [r for r in rows if r["draft_needed"]]
    out("\nFollow-up drafts as the assistant sees them (nothing is sent):")
    for r in drafts:
        out(f"  {r['case']}:")
        for line in (r["draft_text"] or "(no draft passed R-9; left to the assistant)").splitlines():
            out(f"  | {line}")
    rejected = conn.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'draft.rejected'").fetchone()[0]
    out(f"Drafts refused by R-9 before one passed: {rejected}.\n")
    out(calls_line(conn))
    out(f"Cases: {sum(r['pass'] for r in rows)} of {len(rows)} pass. Documents: {total('documents')}. "
        f"Filed in the right case: {total('filed_right')} of {total('filed_expected')}. "
        f"Wrong-case filings: {total('wrong_case')}. "
        f"Held or marked duplicate as expected: {total('kept_right')} of {total('kept_expected')}. "
        f"Planted defects raised: {total('defects_raised')} of {total('defects_expected')}. "
        f"Unexpected flags: {sum(len(r['unexpected']) for r in rows)}. "
        f"Drafts passing R-9: {sum(r['draft_ok'] for r in drafts)} of {len(drafts)}. "
        f"Slowest document, received to filed or held: {max(r['slowest'] for r in rows):.3f} s.")
    return all(r["pass"] for r in rows)


def _of(row, key, done="right"):
    return f"{row[f'{key}_{done}']} of {row[f'{key}_expected']}"
