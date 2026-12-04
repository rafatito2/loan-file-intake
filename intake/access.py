"""Access check by role and by case (design report, Section 4.3, NFR-4). Every interface calls require() first."""
from intake import audit

# Which roles may perform each action. Case actions also need the user to be on the case.
PERMISSIONS = {
    "case.create":       {"assistant", "manager"},
    "case.read":         {"assistant", "analyst", "manager"},
    "case.assign":       {"manager"},
    "config.set":        {"manager"},
    "document.register": {"system", "assistant"},
    "document.list":     {"assistant", "manager"},
    "document.extract":  {"system"},
    "document.retry":    {"assistant", "manager"},
    "document.type":     {"assistant", "manager"},
    "document.resolve":  {"system"},
    "document.file":     {"assistant", "manager"},
    "queue.read":        {"assistant", "manager"},
    "case.check":        {"system"},
    "flags.read":        {"assistant", "analyst", "manager"},
    "document.read":     {"assistant", "analyst", "manager"},
    "document.set_aside": {"assistant", "manager"},
    "followup.draft":    {"assistant"},
    "followup.read":     {"assistant", "manager"},
    "followup.edit":     {"assistant"},
    "followup.send":     {"assistant"},          # I-8: only the case's assistant, on a click
    "followup.discard":  {"assistant"},
    "flag.note":         {"assistant", "analyst"},
    "flag.decide":       {"analyst"},            # FR-12: only the analyst moves a conflict
    "entry.set":         {"analyst"},
    "review.read":       {"analyst", "manager"},
    "summary.issue":     {"analyst"},
    "summary.read":      {"assistant", "analyst", "manager"},
    "question.ask":      {"manager"},
    "question.answer":   {"analyst"},
}


class AccessDenied(Exception):
    pass


def user(conn, user_id):
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def on_case(conn, user_id, case_id):
    row = conn.execute("SELECT assistant, analyst FROM cases WHERE id = ?", (case_id,)).fetchone()
    return row is not None and user_id in (row["assistant"], row["analyst"])


def require(conn, user_id, action, case_id=None):
    """Return the user, or log the refused attempt and raise AccessDenied.
    The manager may see every case; assistants and analysts only the cases they are on."""
    u = user(conn, user_id)
    reason = None
    if u is None:
        reason = "unknown user"
    elif u["role"] not in PERMISSIONS.get(action, set()):
        reason = f"role {u['role']} may not {action}"
    elif case_id is not None and u["role"] != "manager" and not on_case(conn, user_id, case_id):
        reason = f"not on case {case_id}"
    if reason:
        with conn:  # the refusal is logged even though the action does not happen
            audit.record(conn, user_id, "access.refused", target=action, case_id=case_id,
                         after={"reason": reason})
        raise AccessDenied(reason)
    return u
