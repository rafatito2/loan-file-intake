"""SQLite store (design report, Section 4.2). The audit log, configuration history, original files, issued summaries
and sent messages are append-only (NFR-9, AI-6, FR-15)."""
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id    TEXT PRIMARY KEY,
    name  TEXT NOT NULL,
    role  TEXT NOT NULL CHECK (role IN ('assistant', 'analyst', 'manager', 'system'))
);

CREATE TABLE IF NOT EXISTS cases (
    id         TEXT PRIMARY KEY,
    cedula     TEXT NOT NULL,
    name       TEXT NOT NULL,
    loan_type  TEXT NOT NULL,
    chat       TEXT,
    status     TEXT NOT NULL DEFAULT 'open',
    assistant  TEXT REFERENCES users(id),
    analyst    TEXT REFERENCES users(id),
    stage      TEXT NOT NULL DEFAULT 'collecting' CHECK (stage IN (
                   'collecting', 'ready_for_analyst', 'analyst_reviewed', 'summary_issued')),
    stage_set_by TEXT,
    stage_set_at TEXT,
    version    INTEGER NOT NULL DEFAULT 1,
    revision   INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS config (
    key      TEXT NOT NULL,
    version  INTEGER NOT NULL,
    value    TEXT NOT NULL,
    set_by   TEXT NOT NULL,
    set_at   TEXT NOT NULL,
    PRIMARY KEY (key, version)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    at       TEXT NOT NULL,
    user_id  TEXT NOT NULL,
    action   TEXT NOT NULL,
    target   TEXT,
    case_id  TEXT,
    before   TEXT,
    after    TEXT
);

CREATE TABLE IF NOT EXISTS blobs (
    sha256   TEXT PRIMARY KEY,
    content  BLOB NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
    id           TEXT PRIMARY KEY,
    message_id   TEXT NOT NULL UNIQUE,
    channel      TEXT NOT NULL CHECK (channel IN ('whatsapp', 'email', 'upload')),
    chat         TEXT NOT NULL,
    sender       TEXT NOT NULL,
    received_at  TEXT NOT NULL,
    sha256       TEXT NOT NULL REFERENCES blobs(sha256),
    pages        INTEGER NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('registered', 'duplicate', 'extracted',
                                                 'extraction_failed', 'held', 'filed', 'set_aside')),
    duplicate_of TEXT REFERENCES documents(id),
    case_id      TEXT REFERENCES cases(id),
    proposed_type TEXT,
    chosen_type  TEXT,
    type_set_by  TEXT,
    type_set_at  TEXT,
    hold_reason  TEXT,
    suggested_case TEXT REFERENCES cases(id),
    filed_by     TEXT,
    filed_at     TEXT
);

CREATE TABLE IF NOT EXISTS extracted_values (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id  TEXT NOT NULL REFERENCES documents(id),
    field        TEXT NOT NULL,
    value        TEXT NOT NULL,
    page         INTEGER NOT NULL,
    quote        TEXT NOT NULL,
    origin       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS flags (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    key          TEXT NOT NULL UNIQUE,
    case_id      TEXT REFERENCES cases(id),
    document_id  TEXT REFERENCES documents(id),
    kind         TEXT NOT NULL CHECK (kind IN ('missing', 'expired', 'retake', 'conflict',
                                               'name_variant', 'incomplete')),
    detail       TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('open', 'info', 'cleared', 'explained',
                                                 'verified', 'needs_manager')),
    decided_by   TEXT,
    reason       TEXT,
    decided_at   TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS followups (
    id          TEXT PRIMARY KEY,
    case_id     TEXT NOT NULL REFERENCES cases(id),
    items       TEXT NOT NULL,
    draft       TEXT,
    final_text  TEXT,
    status      TEXT NOT NULL CHECK (status IN ('drafted', 'draft_failed', 'edited', 'sent', 'discarded')),
    created_by  TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    edited_by   TEXT,
    edited_at   TEXT,
    sent_by     TEXT,
    sent_at     TEXT,
    message_id  TEXT
);

CREATE TABLE IF NOT EXISTS outbox (
    message_id   TEXT PRIMARY KEY,
    chat         TEXT NOT NULL,
    text         TEXT NOT NULL,
    followup_id  TEXT NOT NULL REFERENCES followups(id),
    sent_by      TEXT NOT NULL,
    sent_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS analyst_entries (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     TEXT NOT NULL REFERENCES cases(id),
    field       TEXT NOT NULL CHECK (field IN ('capacity', 'apc_result')),
    value       TEXT NOT NULL,
    origin      TEXT NOT NULL DEFAULT 'analyst-entered' CHECK (origin = 'analyst-entered'),
    entered_by  TEXT NOT NULL,
    entered_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS questions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      TEXT NOT NULL REFERENCES cases(id),
    version      INTEGER NOT NULL,
    question     TEXT NOT NULL,
    asked_by     TEXT NOT NULL,
    asked_at     TEXT NOT NULL,
    answer       TEXT,
    answered_by  TEXT,
    answered_at  TEXT
);

CREATE TABLE IF NOT EXISTS summaries (
    case_id          TEXT NOT NULL REFERENCES cases(id),
    version          INTEGER NOT NULL,
    content          TEXT NOT NULL,
    figures          TEXT NOT NULL,
    config_versions  TEXT NOT NULL,
    issued_by        TEXT NOT NULL,
    issued_at        TEXT NOT NULL,
    PRIMARY KEY (case_id, version)
);

CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS config_no_update BEFORE UPDATE ON config
BEGIN SELECT RAISE(ABORT, 'configuration versions are read-only'); END;
CREATE TRIGGER IF NOT EXISTS config_no_delete BEFORE DELETE ON config
BEGIN SELECT RAISE(ABORT, 'configuration versions are read-only'); END;
CREATE TRIGGER IF NOT EXISTS blob_no_update BEFORE UPDATE ON blobs
BEGIN SELECT RAISE(ABORT, 'original files never change'); END;
CREATE TRIGGER IF NOT EXISTS blob_no_delete BEFORE DELETE ON blobs
BEGIN SELECT RAISE(ABORT, 'original files are never deleted'); END;
CREATE TRIGGER IF NOT EXISTS summary_no_update BEFORE UPDATE ON summaries
BEGIN SELECT RAISE(ABORT, 'issued summaries are read-only'); END;
CREATE TRIGGER IF NOT EXISTS summary_no_delete BEFORE DELETE ON summaries
BEGIN SELECT RAISE(ABORT, 'issued summaries are read-only'); END;
CREATE TRIGGER IF NOT EXISTS outbox_no_update BEFORE UPDATE ON outbox
BEGIN SELECT RAISE(ABORT, 'sent messages are read-only'); END;
CREATE TRIGGER IF NOT EXISTS outbox_no_delete BEFORE DELETE ON outbox
BEGIN SELECT RAISE(ABORT, 'sent messages are read-only'); END;
"""


def connect(path=":memory:"):
    """Open the store and create the tables if needed. Reopening a file keeps its data (NFR-10)."""
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(cases)")]
    if cols and "stage" not in cols:
        raise RuntimeError(f"{path} was made by an older build; delete it and start again")
    conn.executescript(SCHEMA)
    return conn
