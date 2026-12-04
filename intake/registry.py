"""Component 1, Intake: register every incoming file (FR-1) and mark duplicates (R-1, FR-2).
Nothing is deleted. A repeated message ID never creates a second document (NFR-10).
The same file from another chat is not known to be a copy until its cédula is read; the Case
Resolver marks it then."""
import hashlib
import re

from intake import access, audit

CHANNELS = ("whatsapp", "email", "upload")


def count_pages(content):
    """PDF: page objects. Text: pages split by form feed. Anything else (a photo): one page."""
    if content.startswith(b"%PDF"):
        return max(1, len(re.findall(rb"/Type\s*/Page(?!s)", content)))
    try:
        return content.decode("utf-8").count("\f") + 1
    except UnicodeDecodeError:
        return 1


def _by_message(conn, message_id):
    row = conn.execute("SELECT * FROM documents WHERE message_id = ?", (message_id,)).fetchone()
    return dict(row) if row else None


def register(conn, user_id, *, message_id, channel, chat, sender, received_at, content):
    """Return (document, created). created is False when the message ID was already registered."""
    access.require(conn, user_id, "document.register")
    if channel not in CHANNELS:
        raise ValueError(f"unknown channel {channel}")
    existing = _by_message(conn, message_id)
    if existing:
        with conn:
            audit.record(conn, user_id, "document.replay_ignored", target=existing["id"],
                         after={"message_id": message_id})
        return existing, False

    sha = hashlib.sha256(content).hexdigest()
    first = conn.execute("SELECT id FROM documents WHERE sha256 = ? AND chat = ? AND status != 'duplicate' "
                         "ORDER BY id LIMIT 1", (sha, chat)).fetchone()
    status, duplicate_of = ("duplicate", first["id"]) if first else ("registered", None)
    with conn:
        n = conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0] + 1
        doc_id = f"D-{n:04d}"
        conn.execute("INSERT OR IGNORE INTO blobs (sha256, content) VALUES (?, ?)", (sha, content))
        conn.execute("INSERT INTO documents (id, message_id, channel, chat, sender, received_at, sha256, "
                     "pages, status, duplicate_of) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (doc_id, message_id, channel, chat, sender, received_at, sha,
                      count_pages(content), status, duplicate_of))
        doc = _by_message(conn, message_id)
        audit.record(conn, user_id, "document.register", target=doc_id, after=doc)
    return doc, True


def list_documents(conn, user_id, chat=None):
    access.require(conn, user_id, "document.list")
    sql, args = "SELECT * FROM documents", ()
    if chat:
        sql, args = sql + " WHERE chat = ?", (chat,)
    return [dict(r) for r in conn.execute(sql + " ORDER BY id", args)]


def original(conn, sha256):
    row = conn.execute("SELECT content FROM blobs WHERE sha256 = ?", (sha256,)).fetchone()
    return row["content"] if row else None
