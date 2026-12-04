"""Component 8, Analyst Review (I-9, FR-12), the gate R-10 (FR-13) and the case stage of Figure 3.

The analyst decides each conflict separately, with a reason, and enters capacity and the APC
result, which are stored as analyst-entered and never computed. An open item (missing, expired,
retake, incomplete) can carry a note instead of blocking the file. A document filed after the
summary, or a manager's question, reopens the case as the next version (R-11, FR-15)."""
import json

from intake import access, audit, checker, extraction

ITEM_KINDS = ("missing", "expired", "retake", "incomplete")
DECISIONS = ("explained", "verified", "needs_manager")
ENTRIES = ("capacity", "apc_result")
WAITING = ("registered", "extracted", "held", "extraction_failed")


class Stale(ValueError):
    """I-9: the case changed after the analyst read it."""


def case_row(conn, case_id):
    row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
    if row is None:
        raise KeyError(case_id)
    return dict(row)


def _bump(conn, case_id):
    conn.execute("UPDATE cases SET revision = revision + 1 WHERE id = ?", (case_id,))


def _fresh(conn, case_id, seen_revision):
    now = case_row(conn, case_id)["revision"]
    if seen_revision != now:
        raise Stale(f"{case_id} changed since you read it (revision {seen_revision}, now {now}); read it again")


def _flag(conn, flag_id):
    if not isinstance(flag_id, int) or isinstance(flag_id, bool):
        raise ValueError("one flag at a time")                  # NFR-8: no bulk closing
    row = conn.execute("SELECT * FROM flags WHERE id = ?", (flag_id,)).fetchone()
    if row is None or row["case_id"] is None:
        raise KeyError(flag_id)
    return dict(row, detail=json.loads(row["detail"]))


def describe(flag):
    d = flag["detail"]
    if flag["kind"] == "missing":
        return f"{d['document_type']} is missing"
    if flag["kind"] == "incomplete":
        return f"{flag['document_id']} is incomplete (missing {', '.join(d['missing'])})"
    if flag["kind"] == "retake":
        return f"{flag['document_id']} needs a new photo ({d['reason']})"
    if flag["kind"] == "expired":
        return f"{flag['document_id']} is expired"
    return f"conflict on {d['about']}"


def entries(conn, case_id):
    """{field: latest entry}. Earlier entries stay in the table."""
    rows = conn.execute("SELECT * FROM analyst_entries WHERE case_id = ? ORDER BY id", (case_id,))
    return {r["field"]: dict(r) for r in rows}


def questions(conn, case_id):
    return [dict(r) for r in conn.execute("SELECT * FROM questions WHERE case_id = ? ORDER BY id", (case_id,))]


def _remaining(conn, case):
    """(what keeps the case collecting, what the analyst still has to do)."""
    cid, collecting, analyst = case["id"], [], []
    for d in conn.execute(f"SELECT * FROM documents WHERE chat = ? AND status IN {WAITING} ORDER BY id",
                          (case["chat"],)):
        why = f": {d['hold_reason']}" if d["hold_reason"] else ""
        collecting.append(f"document {d['id']} from the chat is {d['status'].replace('_', ' ')}{why}")
    for f in checker.flags(conn, cid):
        if f["status"] == "open" and f["kind"] in ITEM_KINDS and not f["reason"]:
            collecting.append(f"{describe(f)}, without a note")
        elif f["status"] == "open" and f["kind"] == "conflict":
            analyst.append(f"{describe(f)} is undecided (flag {f['id']})")
    have = entries(conn, cid)
    analyst += [f"{name} is not entered" for field, name in (("capacity", "capacity"), ("apc_result", "APC result"))
                if field not in have]
    analyst += [f"manager question {q['id']} is unanswered" for q in questions(conn, cid) if not q["answer"]]
    return collecting, analyst


def gate(conn, case_id):
    """R-10: everything that still blocks the summary. Empty means it can be issued."""
    collecting, analyst = _remaining(conn, case_row(conn, case_id))
    return collecting + analyst


def _set_stage(conn, user_id, case, stage):
    if stage != case["stage"]:
        conn.execute("UPDATE cases SET stage = ?, stage_set_by = ?, stage_set_at = ? WHERE id = ?",
                     (stage, user_id, audit.now(), case["id"]))
        audit.record(conn, user_id, "case.stage", target=case["id"], case_id=case["id"],
                     before={"stage": case["stage"]}, after={"stage": stage})


def refresh(conn, user_id, case_id):
    """Move the case between collecting, ready for analyst and analyst reviewed (Figure 3).
    Only an analyst's own action reaches "analyst reviewed"; "summary issued" is left only by reopening."""
    case = case_row(conn, case_id)
    if case["stage"] == "summary_issued":
        return case
    collecting, analyst = _remaining(conn, case)
    by_analyst = (access.user(conn, user_id) or {}).get("role") == "analyst"
    stage = ("collecting" if collecting else "ready_for_analyst" if analyst
             else "analyst_reviewed" if by_analyst or case["stage"] == "analyst_reviewed" else "ready_for_analyst")
    with conn:
        _set_stage(conn, user_id, case, stage)
    return case_row(conn, case_id)


def reopen(conn, user_id, case_id, why):
    """R-11: an issued case becomes the next version. Issued summaries are never touched."""
    case = case_row(conn, case_id)
    if case["stage"] != "summary_issued":
        return case
    with conn:
        conn.execute("UPDATE cases SET version = version + 1 WHERE id = ?", (case_id,))
        _bump(conn, case_id)
        audit.record(conn, user_id, "case.reopen", target=case_id, case_id=case_id,
                     before={"version": case["version"]}, after={"version": case["version"] + 1, "why": why})
        _set_stage(conn, user_id, case, "collecting")
    return refresh(conn, user_id, case_id)


def after_document(conn, user_id, doc):
    """Called by the pipeline and the workbench once a document was filed, held, failed or set aside."""
    if doc["status"] == "filed":
        version = case_row(conn, doc["case_id"])["version"]
        reopen(conn, user_id, doc["case_id"], f"document {doc['id']} filed after version {version}")
        return refresh(conn, user_id, doc["case_id"])
    for r in conn.execute("SELECT id FROM cases WHERE status = 'open' AND chat = ?", (doc["chat"],)).fetchall():
        refresh(conn, user_id, r["id"])


def decide(conn, user_id, flag_id, decision, reason, seen_revision):
    """FR-12: one conflict, one decision, one reason, by the case's analyst."""
    flag = _flag(conn, flag_id)
    cid = flag["case_id"]
    access.require(conn, user_id, "flag.decide", cid)
    if flag["kind"] != "conflict" or flag["status"] != "open":
        raise ValueError(f"flag {flag_id} is not an open conflict")
    if decision not in DECISIONS:
        raise ValueError(f"decision must be one of: {', '.join(DECISIONS)}")
    if not (reason or "").strip():
        raise ValueError("a decision needs a reason")
    _fresh(conn, cid, seen_revision)
    with conn:
        now = audit.now()
        conn.execute("UPDATE flags SET status = ?, decided_by = ?, reason = ?, decided_at = ?, updated_at = ? "
                     "WHERE id = ?", (decision, user_id, reason.strip(), now, now, flag_id))
        _bump(conn, cid)
        audit.record(conn, user_id, "flag.decide", target=flag["key"], case_id=cid,
                     before={"status": "open"}, after={"status": decision, "reason": reason.strip()})
    return refresh(conn, user_id, cid)


def note(conn, user_id, flag_id, text):
    """A note on an open item, for example "she brings the original on Friday". The item stays open."""
    flag = _flag(conn, flag_id)
    cid = flag["case_id"]
    access.require(conn, user_id, "flag.note", cid)
    if flag["kind"] not in ITEM_KINDS or flag["status"] != "open":
        raise ValueError(f"flag {flag_id} is not an open item")
    if not (text or "").strip():
        raise ValueError("the note is empty")
    with conn:
        now = audit.now()
        conn.execute("UPDATE flags SET decided_by = ?, reason = ?, decided_at = ?, updated_at = ? WHERE id = ?",
                     (user_id, text.strip(), now, now, flag_id))
        _bump(conn, cid)
        audit.record(conn, user_id, "flag.note", target=flag["key"], case_id=cid,
                     before={"note": flag["reason"]}, after={"note": text.strip()})
    return refresh(conn, user_id, cid)


def enter(conn, user_id, case_id, field, value, seen_revision):
    """FR-12: capacity and the APC result are typed by the analyst and stored as analyst-entered."""
    access.require(conn, user_id, "entry.set", case_id)
    if field not in ENTRIES:
        raise ValueError(f"field must be one of: {', '.join(ENTRIES)}")
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is empty")
    _fresh(conn, case_id, seen_revision)
    before = entries(conn, case_id).get(field)
    with conn:
        conn.execute("INSERT INTO analyst_entries (case_id, field, value, entered_by, entered_at) "
                     "VALUES (?, ?, ?, ?, ?)", (case_id, field, value.strip(), user_id, audit.now()))
        _bump(conn, case_id)
        audit.record(conn, user_id, "entry.set", target=field, case_id=case_id,
                     before=before and {"value": before["value"]},
                     after={"value": value.strip(), "origin": "analyst-entered"})
    return refresh(conn, user_id, case_id)


def ask(conn, user_id, case_id, question):
    """The manager's question on a case. On an issued case it opens the next version (FR-15)."""
    access.require(conn, user_id, "question.ask", case_id)
    if not (question or "").strip():
        raise ValueError("the question is empty")
    case = reopen(conn, user_id, case_id, f"manager question: {question.strip()}")
    with conn:
        conn.execute("INSERT INTO questions (case_id, version, question, asked_by, asked_at) VALUES (?, ?, ?, ?, ?)",
                     (case_id, case["version"], question.strip(), user_id, audit.now()))
        _bump(conn, case_id)
        audit.record(conn, user_id, "question.ask", target=case_id, case_id=case_id,
                     after={"question": question.strip()})
    return refresh(conn, user_id, case_id)


def answer(conn, user_id, question_id, text):
    q = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
    if q is None:
        raise KeyError(question_id)
    access.require(conn, user_id, "question.answer", q["case_id"])
    if q["answer"] or not (text or "").strip():
        raise ValueError("the question is already answered" if q["answer"] else "the answer is empty")
    with conn:
        conn.execute("UPDATE questions SET answer = ?, answered_by = ?, answered_at = ? WHERE id = ?",
                     (text.strip(), user_id, audit.now(), question_id))
        _bump(conn, q["case_id"])
        audit.record(conn, user_id, "question.answer", target=str(question_id), case_id=q["case_id"],
                     after={"answer": text.strip()})
    return refresh(conn, user_id, q["case_id"])


def filed_documents(conn, case_id):
    """Filed documents of a case, each with its extracted values (page and quote)."""
    docs = [dict(r) for r in conn.execute("SELECT * FROM documents WHERE case_id = ? AND status = 'filed' "
                                          "ORDER BY id", (case_id,))]
    return [dict(d, type=extraction.doc_type(d), values=extraction.values(conn, d["id"])) for d in docs]


def view(conn, user_id, case_id):
    """What the analyst sees: values beside their sources, flags, entries and what the gate still asks.
    The read is logged (NFR-4)."""
    access.require(conn, user_id, "review.read", case_id)
    with conn:
        audit.record(conn, user_id, "case.review", target=case_id, case_id=case_id)
    return {"case": case_row(conn, case_id), "documents": filed_documents(conn, case_id),
            "flags": [f for f in checker.flags(conn, case_id) if f["status"] != "cleared"],
            "entries": entries(conn, case_id), "questions": questions(conn, case_id),
            "remaining": gate(conn, case_id)}


def status_export(conn, user_id, case_id):
    """NFR-5: one status per document, flag, follow-up and case, with who set it and when."""
    access.require(conn, user_id, "review.read", case_id)
    case, out = case_row(conn, case_id), []
    out.append(("case", case_id, case["stage"], case["stage_set_by"] or "system:setup", case["stage_set_at"]))
    for d in conn.execute("SELECT * FROM documents WHERE case_id = ? OR chat = ? ORDER BY id", (case_id, case["chat"])):
        out.append(("document", d["id"], d["status"], d["filed_by"] or "system:intake", d["filed_at"] or d["received_at"]))
    for f in checker.flags(conn, case_id):
        decided = f["status"] in DECISIONS
        out.append((f["kind"], f["key"], f["status"], f["decided_by"] if decided else "system:intake",
                    f["decided_at"] if decided else f["updated_at"]))
    for f in conn.execute("SELECT * FROM followups WHERE case_id = ? ORDER BY id", (case_id,)):
        out.append(("follow-up", f["id"], f["status"], f["sent_by"] or f["edited_by"] or f["created_by"],
                    f["sent_at"] or f["edited_at"] or f["created_at"]))
    return [dict(zip(("record", "id", "status", "set_by", "set_at"), row)) for row in out]
