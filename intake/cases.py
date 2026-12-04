"""Users and cases (design report, Section 4.2). One cédula per case; every change and every read is logged."""
from intake import access, audit
from intake.rules import normalize_cedula


def add_user(conn, user_id, name, role):
    with conn:
        conn.execute("INSERT INTO users (id, name, role) VALUES (?, ?, ?)", (user_id, name, role))
        audit.record(conn, "system:setup", "user.add", target=user_id, after={"name": name, "role": role})


def create_case(conn, user_id, case_id, cedula, name, loan_type, chat=None,
                assistant=None, analyst=None):
    access.require(conn, user_id, "case.create")
    ced = normalize_cedula(cedula)
    if ced is None:
        raise ValueError("a case needs a readable cédula")
    after = {"cedula": ced, "name": name, "loan_type": loan_type, "chat": chat,
             "assistant": assistant, "analyst": analyst}
    with conn:
        conn.execute("INSERT INTO cases (id, cedula, name, loan_type, chat, assistant, analyst) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (case_id, ced, name, loan_type, chat, assistant, analyst))
        audit.record(conn, user_id, "case.create", target=case_id, case_id=case_id, after=after)
    return get_case(conn, user_id, case_id)


def assign(conn, user_id, case_id, assistant=None, analyst=None):
    access.require(conn, user_id, "case.assign", case_id)
    before = dict(conn.execute("SELECT assistant, analyst FROM cases WHERE id = ?", (case_id,)).fetchone())
    after = {"assistant": assistant or before["assistant"], "analyst": analyst or before["analyst"]}
    with conn:
        conn.execute("UPDATE cases SET assistant = ?, analyst = ? WHERE id = ?",
                     (after["assistant"], after["analyst"], case_id))
        audit.record(conn, user_id, "case.assign", target=case_id, case_id=case_id,
                     before=before, after=after)


def get_case(conn, user_id, case_id):
    access.require(conn, user_id, "case.read", case_id)
    row = conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone()
    if row is None:
        raise KeyError(case_id)
    with conn:
        audit.record(conn, user_id, "case.read", target=case_id, case_id=case_id)
    return dict(row)


def open_cases(conn):
    """{case_id: cedula} for the Case Resolver (R-4). Internal; not exposed to users."""
    rows = conn.execute("SELECT id, cedula FROM cases WHERE status = 'open'")
    return {r["id"]: r["cedula"] for r in rows}


def for_user(conn, user_id):
    """The open cases a person is on, for the workbench. The manager sees every case."""
    u = access.require(conn, user_id, "case.read")
    rows = conn.execute("SELECT * FROM cases WHERE status = 'open' ORDER BY id")
    return [dict(r) for r in rows if u["role"] == "manager" or user_id in (r["assistant"], r["analyst"])]
