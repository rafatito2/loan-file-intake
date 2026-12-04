"""Component 4, Case Resolver (I-5) and the assistant's held queue (FR-5, FR-6).
A document is filed automatically only when its cédula matches exactly one open case (R-4), and
only once: a file already in that case, sent again from another chat, is marked duplicate (R-1).
Everything else waits in the queue with the reason and, when the chat belongs to one open case,
that case as a suggestion. Filing a held document takes one logged action."""
from intake import access, audit, cases, checker, extraction, review, rules

SYSTEM = "system:intake"


def _chat_cases(conn, chat):
    return [r["id"] for r in conn.execute("SELECT id FROM cases WHERE status = 'open' AND chat = ? "
                                          "ORDER BY id", (chat,))]


def _file(conn, user_id, doc_id, case_id, action, before=None):
    conn.execute("UPDATE documents SET status = 'filed', case_id = ?, filed_by = ?, filed_at = ?, "
                 "hold_reason = NULL WHERE id = ?", (case_id, user_id, audit.now(), doc_id))
    conn.execute("UPDATE flags SET case_id = ? WHERE document_id = ?", (case_id, doc_id))
    audit.record(conn, user_id, action, target=doc_id, case_id=case_id, before=before,
                 after={"status": "filed", "case": case_id})


def resolve(conn, user_id, doc_id):
    """File or hold one extracted document. Running it again has no extra effect."""
    access.require(conn, user_id, "document.resolve")
    doc = extraction.get_document(conn, doc_id)
    if doc["status"] != "extracted":
        return doc
    found = extraction.values(conn, doc_id, "cedula")
    cedula = found[0]["value"] if found else None
    result = rules.file_document(cedula, cases.open_cases(conn), _chat_cases(conn, doc["chat"]))
    copy = result["status"] == "filed" and conn.execute(
        "SELECT id FROM documents WHERE sha256 = ? AND case_id = ? AND status = 'filed' ORDER BY id LIMIT 1",
        (doc["sha256"], result["case"])).fetchone()
    with conn:
        if copy:                 # R-1: the same file, sent from another chat, is already in this case
            conn.execute("UPDATE documents SET status = 'duplicate', duplicate_of = ? WHERE id = ?",
                         (copy["id"], doc_id))
            audit.record(conn, user_id, "document.duplicate", target=doc_id, case_id=result["case"],
                         after={"duplicate_of": copy["id"]})
        elif result["status"] == "filed":
            _file(conn, user_id, doc_id, result["case"], "document.file")
        else:
            reason = result["reason"]
            if cedula is None and not extraction.retake_flags(conn, doc_id):
                reason = "no cedula on the document"
            conn.execute("UPDATE documents SET status = 'held', hold_reason = ?, suggested_case = ? "
                         "WHERE id = ?", (reason, result["suggestion"], doc_id))
            audit.record(conn, user_id, "document.hold", target=doc_id,
                         after={"reason": reason, "suggestion": result["suggestion"]})
    return extraction.get_document(conn, doc_id)


def queue(conn, user_id):
    """Held and failed documents. An assistant sees those from the chats of their cases and from
    chats with no case; the manager sees all."""
    u = access.require(conn, user_id, "queue.read")
    rows = [dict(r) for r in conn.execute(
        "SELECT * FROM documents WHERE status IN ('held', 'extraction_failed') ORDER BY id")]
    if u["role"] == "manager":
        return rows
    mine = {r["chat"] for r in conn.execute("SELECT chat FROM cases WHERE assistant = ?", (user_id,))}
    known = {r["chat"] for r in conn.execute("SELECT chat FROM cases WHERE chat IS NOT NULL")}
    return [r for r in rows if r["chat"] in mine or r["chat"] not in known]


def file_held(conn, user_id, doc_id, case_id):
    """FR-6: the assistant files a held document into a case they are on, in one logged action."""
    access.require(conn, user_id, "document.file", case_id)
    doc = extraction.get_document(conn, doc_id)
    if doc["status"] != "held":
        raise ValueError(f"{doc_id} is {doc['status']}, not held")
    case = conn.execute("SELECT status FROM cases WHERE id = ?", (case_id,)).fetchone()
    if case is None or case["status"] != "open":
        raise ValueError(f"{case_id} is not open")
    with conn:
        _file(conn, user_id, doc_id, case_id, "document.file_held",
              before={"status": "held", "reason": doc["hold_reason"], "suggestion": doc["suggested_case"]})
    checker.check_case(conn, SYSTEM, case_id)
    doc = extraction.get_document(conn, doc_id)
    review.after_document(conn, user_id, doc)                # a late document reopens an issued case (R-11)
    return doc


def set_aside(conn, user_id, doc_id, reason):
    """The assistant takes a held document out of the queue without filing it, with a reason
    (W6: someone else's pay stub). The file and its record are kept."""
    doc = extraction.get_document(conn, doc_id)
    access.require(conn, user_id, "document.set_aside", doc["suggested_case"])
    if doc["status"] != "held":
        raise ValueError(f"{doc_id} is {doc['status']}, not held")
    if not (reason or "").strip():
        raise ValueError("setting a document aside needs a reason")
    with conn:
        conn.execute("UPDATE documents SET status = 'set_aside' WHERE id = ?", (doc_id,))
        audit.record(conn, user_id, "document.set_aside", target=doc_id, case_id=doc["suggested_case"],
                     before={"status": "held", "reason": doc["hold_reason"]},
                     after={"status": "set_aside", "reason": reason.strip()})
    doc = extraction.get_document(conn, doc_id)
    review.after_document(conn, user_id, doc)
    return doc


def case_documents(conn, user_id, case_id):
    access.require(conn, user_id, "case.read", case_id)
    return [dict(r) for r in conn.execute("SELECT * FROM documents WHERE case_id = ? ORDER BY id",
                                          (case_id,))]
