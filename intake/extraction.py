"""Component 2, Classify and Extract (I-2 to I-4): propose a type and extract values with page and
quote (FR-3, FR-4). The retake rule R-2 (FR-2) runs on the validated values: a document whose key
fields cannot be read gets a retake flag with the reason. Duplicates are never extracted."""
import json

from intake import access, audit, config, registry, validator
from intake.gateway import ExtractionFailed

SYSTEM = "system:intake"
REASONS = {"cedula": "number unreadable", "gross_monthly_salary": "salary unreadable"}


def get_document(conn, doc_id):
    row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
    if row is None:
        raise KeyError(doc_id)
    return dict(row)


def pages_of(conn, doc):
    """Text of each page. Photos have no text until a text-recognition step is added."""
    content = registry.original(conn, doc["sha256"])
    try:
        return content.decode("utf-8").split("\f")
    except UnicodeDecodeError:
        return [""] * doc["pages"]


def doc_type(doc):
    return doc["chosen_type"] or doc["proposed_type"]


def values(conn, doc_id, field=None):
    sql, args = "SELECT * FROM extracted_values WHERE document_id = ?", [doc_id]
    if field:
        sql, args = sql + " AND field = ?", args + [field]
    out = []
    for r in conn.execute(sql + " ORDER BY id", args):
        d = dict(r)
        d["value"] = json.loads(d["value"])
        out.append(d)
    return out


def extract(conn, user_id, doc_id, gateway):
    """Run once per document; calling it again has no extra effect (I-2)."""
    access.require(conn, user_id, "document.extract")
    doc = get_document(conn, doc_id)
    if doc["status"] != "registered":
        return doc
    pages = pages_of(conn, doc)
    try:
        out = gateway.extract(conn, doc_id, pages,
                              lambda text: validator.parse(text, doc_id, len(pages)))
    except ExtractionFailed as e:
        with conn:
            conn.execute("UPDATE documents SET status = 'extraction_failed' WHERE id = ?", (doc_id,))
            audit.record(conn, user_id, "document.extraction_failed", target=doc_id,
                         after={"reasons": e.reasons})
        return get_document(conn, doc_id)

    valid, rejected = validator.check_values(out, pages)
    key_fields = config.get(conn, "retake_key_fields").get(out["proposed_type"], [])
    returned = {f["field"] for f in out["fields"]}
    unreadable = [f for f in key_fields if f not in returned]
    with conn:
        for f in valid:
            conn.execute("INSERT INTO extracted_values (document_id, field, value, page, quote, origin) "
                         "VALUES (?, ?, ?, ?, ?, ?)", (doc_id, f["field"], json.dumps(f["value"]),
                                                       f["page"], f["quote"], doc_id))
        for f in rejected:                      # logged, never stored as a value, never shown
            audit.record(conn, user_id, "value.rejected", target=doc_id, after=f)
        for field in unreadable:
            reason = REASONS.get(field, f"{field} unreadable")
            conn.execute("INSERT INTO flags (key, document_id, kind, detail, status, created_at, "
                         "updated_at) VALUES (?, ?, 'retake', ?, 'open', ?, ?)",
                         (f"retake:{doc_id}:{field}", doc_id,
                          json.dumps({"field": field, "reason": reason}, ensure_ascii=False),
                          audit.now(), audit.now()))
            audit.record(conn, user_id, "flag.raise", target=doc_id,
                         after={"kind": "retake", "reason": reason})
        conn.execute("UPDATE documents SET status = 'extracted', proposed_type = ? WHERE id = ?",
                     (out["proposed_type"], doc_id))
        audit.record(conn, user_id, "document.extract", target=doc_id,
                     after={"proposed_type": out["proposed_type"], "values": len(valid),
                            "rejected": len(rejected)})
    return get_document(conn, doc_id)


def retry(conn, user_id, doc_id, gateway):
    """Retry one failed document alone (NFR-10)."""
    access.require(conn, user_id, "document.retry")
    if get_document(conn, doc_id)["status"] != "extraction_failed":
        raise ValueError("only a failed document can be retried")
    with conn:
        conn.execute("UPDATE documents SET status = 'registered' WHERE id = ?", (doc_id,))
        audit.record(conn, user_id, "document.retry", target=doc_id)
    return extract(conn, SYSTEM, doc_id, gateway)


def retake_flags(conn, doc_id):
    rows = conn.execute("SELECT * FROM flags WHERE document_id = ? AND kind = 'retake' ORDER BY id",
                        (doc_id,))
    return [dict(r, detail=json.loads(r["detail"])) for r in rows]


def correct_type(conn, user_id, doc_id, new_type):
    """FR-3: the assistant corrects the proposed type. Both are kept; the change is logged."""
    doc = get_document(conn, doc_id)
    access.require(conn, user_id, "document.type", doc["case_id"])
    if new_type not in validator.TYPES:
        raise ValueError(f"unknown type {new_type}")
    before = {"proposed_type": doc["proposed_type"], "chosen_type": doc["chosen_type"]}
    with conn:
        conn.execute("UPDATE documents SET chosen_type = ?, type_set_by = ?, type_set_at = ? WHERE id = ?",
                     (new_type, user_id, audit.now(), doc_id))
        audit.record(conn, user_id, "document.type", target=doc_id, case_id=doc["case_id"],
                     before=before, after={"proposed_type": doc["proposed_type"], "chosen_type": new_type})
    if doc["status"] == "filed":
        from intake import checker, review    # the checklist depends on the type (R-5)
        checker.check_case(conn, SYSTEM, doc["case_id"])
        review.refresh(conn, user_id, doc["case_id"])
    return get_document(conn, doc_id)
