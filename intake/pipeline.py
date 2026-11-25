"""Run Orchestrator (I-2): takes one registered document through extraction and filing.
Each step checks the document's status first, so delivering the same event twice changes nothing."""
from intake import extraction, resolver

SYSTEM = "system:intake"


def process(conn, doc_id, gateway):
    extraction.extract(conn, SYSTEM, doc_id, gateway)
    return resolver.resolve(conn, SYSTEM, doc_id)


def process_pending(conn, gateway):
    """Pick up every document left half-way, for example after a restart (NFR-10)."""
    pending = [r["id"] for r in conn.execute(
        "SELECT id FROM documents WHERE status IN ('registered', 'extracted') ORDER BY id")]
    return [process(conn, doc_id, gateway) for doc_id in pending]
