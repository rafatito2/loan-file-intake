"""Audit log (I-11, NFR-9). Callers write the entry inside the same transaction as the action,
so if the entry cannot be written the action is rolled back."""
import json
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def record(conn, user_id, action, target=None, case_id=None, before=None, after=None):
    conn.execute(
        "INSERT INTO audit_log (at, user_id, action, target, case_id, before, after) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (now(), user_id, action, target, case_id,
         None if before is None else json.dumps(before, ensure_ascii=False),
         None if after is None else json.dumps(after, ensure_ascii=False)),
    )


def export(conn, case_id):
    """All entries for one case, oldest first, for compliance."""
    rows = conn.execute("SELECT * FROM audit_log WHERE case_id = ? ORDER BY id", (case_id,))
    return [dict(r) for r in rows]
