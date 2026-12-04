"""Audit log (I-11, NFR-9). Callers write the entry inside the same transaction as the action,
so if the entry cannot be written the action is rolled back."""
import json
import os
from datetime import date, datetime, timezone


def now():
    """The time stamped on every record. INTAKE_TODAY (YYYY-MM-DD) sets the date for the synthetic
    cases, as it does for validity periods; the time of day stays the real one."""
    real, fixed = datetime.now(timezone.utc), os.environ.get("INTAKE_TODAY")
    if fixed:
        real = datetime.combine(date.fromisoformat(fixed), real.timetz())
    return real.isoformat(timespec="seconds")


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
