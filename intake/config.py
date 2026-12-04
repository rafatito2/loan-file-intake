"""Versioned configuration (AI-6). Each change adds a version; earlier versions stay readable.
Only the manager changes settings."""
import json

from intake import access, audit

DEFAULTS = {
    "salary_margin": 0.10,          # R-7
    "draft_max_chars": 600,         # R-9
    "css_months_required": 6,       # R-8
    "checklists": {                 # R-5: required document types per loan type
        "private_sector": ["cedula", "pay_stub", "css_record", "employment_letter",
                           "utility_bill", "apc_authorization"],
        "public_sector": ["cedula", "pay_stub", "contraloria_statement",
                          "utility_bill", "apc_authorization"],
    },
    "validity_days": {              # R-5: a document older than this is expired
        "pay_stub": 60, "employment_letter": 90, "utility_bill": 90, "css_record": 60,
    },
    "retake_key_fields": {          # R-2: fields that must be readable, by document type
        "cedula": ["cedula"],
        "pay_stub": ["cedula", "gross_monthly_salary"],
        "employment_letter": ["cedula", "gross_monthly_salary"],
        "css_record": ["cedula"],
    },
    "extraction_prompt": (          # I-3, AI-1: sent with one document; versioned like any setting
        "You read one document from a loan file in Panama, given as JSON: {document_id, pages}. "
        "pages is a list of page texts; page numbers start at 1. Propose the document type and "
        "extract each field you can read. Return only JSON: "
        "{document_id, proposed_type, fields: [{field, value, page, quote}]}. "
        "proposed_type is one of: cedula, pay_stub, css_record, employment_letter, "
        "contraloria_statement, utility_bill, apc_authorization, other. "
        "field is one of: cedula (the person's ID number, text as written), name (text as written), "
        "gross_monthly_salary (number), net_salary (number), issue_date (text, YYYY-MM-DD), "
        "css_month (one entry per month listed in a CSS record: the Spanish month name in lower "
        "case; quote is that month's line). For a CSS record also give gross_monthly_salary as the "
        "amount of the last month listed, quoting that line. "
        "Every value needs its page and quote: the exact line of the page it was read from, "
        "copied without changes, containing the value as written. "
        "Leave out anything you cannot read or that is not there; never guess."
    ),
    "draft_prompt": (               # I-3, I-7, AI-1: sent with the first name and the open items only
        "Write a short WhatsApp message in Spanish to a loan applicant, given as JSON: "
        "{first_name, items: [{ask, reason}]}. Greet them by first name, thank them for the "
        "documents sent, list every item in a numbered line using the words of ask (add the reason "
        "in parentheses when there is one), and say they can send them in this same chat. "
        "Never mention amounts, money, rates, approval, rejection or credit terms. Under 600 "
        "characters. Return only the message text. If problems is given, it lists what was wrong "
        "with your previous message; fix it."
    ),
}


def seed(conn, user_id="system:setup"):
    """Write version 1 of every setting that has none yet."""
    with conn:
        for key, value in DEFAULTS.items():
            if current(conn, key) is None:
                _insert(conn, key, 1, value, user_id)


def _insert(conn, key, version, value, user_id):
    conn.execute("INSERT INTO config (key, version, value, set_by, set_at) VALUES (?, ?, ?, ?, ?)",
                 (key, version, json.dumps(value), user_id, audit.now()))
    audit.record(conn, user_id, "config.set", target=f"{key} v{version}", after=value)


def current(conn, key):
    """(version, value) of the latest version, or None."""
    row = conn.execute("SELECT version, value FROM config WHERE key = ? ORDER BY version DESC LIMIT 1",
                       (key,)).fetchone()
    return (row["version"], json.loads(row["value"])) if row else None


def get(conn, key, version=None):
    if version is None:
        found = current(conn, key)
        return found[1] if found else None
    row = conn.execute("SELECT value FROM config WHERE key = ? AND version = ?", (key, version)).fetchone()
    return json.loads(row["value"]) if row else None


def set_value(conn, user_id, key, value):
    access.require(conn, user_id, "config.set")
    found = current(conn, key)
    version = 1 if found is None else found[0] + 1
    with conn:
        _insert(conn, key, version, value, user_id)
    return version


def versions(conn):
    """{key: current version}, for the version footer on each summary."""
    rows = conn.execute("SELECT key, MAX(version) AS v FROM config GROUP BY key")
    return {r["key"]: r["v"] for r in rows}
