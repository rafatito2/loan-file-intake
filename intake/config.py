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
        "Propose the document type and extract each field you can read. Return only JSON: "
        "{document_id, proposed_type, fields: [{field, value, page, quote}]}. Every value needs the "
        "page and the exact text it was read from. Leave out anything you cannot read; never guess."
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
