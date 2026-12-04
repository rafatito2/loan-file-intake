"""Run Orchestrator (I-2, I-6): takes one registered document through extraction and filing, then
rechecks its case and its stage.
Each step checks the document's status first, so delivering the same event twice changes nothing."""
from intake import checker, extraction, resolver, review

SYSTEM = "system:intake"


def process(conn, doc_id, gateway):
    extraction.extract(conn, SYSTEM, doc_id, gateway)
    doc = resolver.resolve(conn, SYSTEM, doc_id)
    if doc["status"] == "filed":
        checker.check_case(conn, SYSTEM, doc["case_id"])
    review.after_document(conn, SYSTEM, doc)      # case stage; a late document reopens an issued case
    return doc


def retry(conn, user_id, doc_id, gateway):
    """The assistant retries one failed document; it then goes on to filing and checks (NFR-10)."""
    extraction.retry(conn, user_id, doc_id, gateway)
    return process(conn, doc_id, gateway)


def process_pending(conn, gateway):
    """Pick up every document left half-way, for example after a restart (NFR-10)."""
    pending = [r["id"] for r in conn.execute(
        "SELECT id FROM documents WHERE status IN ('registered', 'extracted') ORDER BY id")]
    return [process(conn, doc_id, gateway) for doc_id in pending]
