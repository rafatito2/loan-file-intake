"""Components 6 and 7, Follow-up Drafter and the assistant's send (I-7, I-8, FR-11).
The open missing, expired, retake and incomplete items of a case become a Spanish draft. The model
gets only the first name and the item list (AI-1). A draft failing R-9 is regenerated once, then
left to the assistant. Nothing is sent without the case's assistant asking for it (NFR-8), and only
to the case's own chat. The send simulator writes to the outbox table; no real message leaves."""
import json

from intake import access, audit, config, rules
from intake.gateway import ExtractionFailed

PENDING = ("drafted", "draft_failed", "edited")
ASK = {                               # how each document is asked for, and the word R-9 looks for
    "cedula":                ("una foto de tu cédula", "cédula"),
    "pay_stub":              ("tu talonario de pago más reciente", "talonario"),
    "css_record":            ("tu ficha de la CSS", "CSS"),
    "employment_letter":     ("tu carta de trabajo", "carta de trabajo"),
    "contraloria_statement": ("tu estado de cuenta de la Contraloría", "Contraloría"),
    "utility_bill":          ("un recibo de luz o agua", "recibo"),
    "apc_authorization":     ("la autorización APC firmada", "APC"),
}
RETAKE = {"cedula": "en la anterior no se lee el número",
          "gross_monthly_salary": "en la anterior no se lee el salario"}
FEMININE = {"cedula", "css_record", "employment_letter", "apc_authorization"}    # "la que enviaste"
ORDER = ["missing", "expired", "retake", "incomplete"]


class SendFailed(Exception):
    pass


def _item(flag, doc_type):
    ask, word = ASK.get(doc_type, ("el documento que falta", "documento"))
    d = flag["detail"]
    if flag["kind"] == "missing":
        return {"ask": ask, "reason": None, "must": [word]}
    if flag["kind"] == "expired":
        return {"ask": ask, "must": [word], "reason": ("la que enviaste ya está vencida" if doc_type in FEMININE
                                                       else "el que enviaste ya está vencido")}
    if flag["kind"] == "retake":
        return {"ask": f"una foto nueva de tu {word}" if doc_type == "cedula" else f"una foto nueva de {ask}",
                "reason": RETAKE.get(d["field"], "la anterior no se puede leer"), "must": [word]}
    months = d["missing"]
    listed = months[0] if len(months) == 1 else ", ".join(months[:-1]) + " y " + months[-1]
    return {"ask": "tu ficha de la CSS completa", "must": ["CSS"] + months,
            "reason": ("falta el mes de " if len(months) == 1 else "faltan los meses de ") + listed}


def open_items(conn, case_id):
    """What the applicant still has to send: the case's open document flags, plus the retake flags
    of documents held in the queue with this case suggested (S3: a new photo is requested)."""
    rows = conn.execute(
        "SELECT f.*, d.proposed_type, d.chosen_type FROM flags f LEFT JOIN documents d ON d.id = f.document_id "
        "WHERE f.status = 'open' AND f.kind IN ('missing', 'expired', 'retake', 'incomplete') AND "
        "(f.case_id = ? OR (f.kind = 'retake' AND d.status = 'held' AND d.suggested_case = ?)) "
        "ORDER BY f.id", (case_id, case_id))
    items = []
    for r in rows:
        flag = dict(r, detail=json.loads(r["detail"]))
        doc_type = flag["detail"].get("document_type") or r["chosen_type"] or r["proposed_type"]
        items.append(dict(_item(flag, doc_type), flag=flag["key"], kind=flag["kind"]))
    return sorted(items, key=lambda i: ORDER.index(i["kind"]))


def problems(conn, text, items=()):
    """R-9 on a draft (every item named) or on the assistant's text (items empty)."""
    return rules.draft_problems(text, [w for i in items for w in i["must"]],
                                config.get(conn, "draft_max_chars"))


def write(conn, gateway, case_id, first_name, items):
    """(text or None, attempts): one draft, and one regeneration when R-9 rejects it (I-7).
    A rejected draft is logged and never shown."""
    request, found, attempts = [{"ask": i["ask"], "reason": i["reason"]} for i in items], None, []
    for _ in range(2):
        try:
            text = gateway.draft(conn, case_id, first_name, request, found)
        except ExtractionFailed as e:
            attempts.append({"problems": e.reasons})
            break
        found = problems(conn, text, items)
        attempts.append({"problems": found})
        if not found:
            return text, attempts
        with conn:
            audit.record(conn, "system:intake", "draft.rejected", target=case_id, case_id=case_id,
                         after={"problems": found, "text": text})
    return None, attempts


def get(conn, followup_id):
    row = conn.execute("SELECT * FROM followups WHERE id = ?", (followup_id,)).fetchone()
    if row is None:
        raise KeyError(followup_id)
    return dict(row, items=json.loads(row["items"]))


def draft(conn, user_id, case_id, gateway):
    """The assistant asks for the follow-up of a case. An earlier unsent one is discarded."""
    access.require(conn, user_id, "followup.draft", case_id)
    case = conn.execute("SELECT name FROM cases WHERE id = ?", (case_id,)).fetchone()
    items = open_items(conn, case_id)
    if not items:
        raise ValueError(f"{case_id} has no open item to ask for")
    text, attempts = write(conn, gateway, case_id, case["name"].split()[0], items)
    status = "drafted" if text else "draft_failed"
    with conn:
        for old in conn.execute(f"SELECT id, status FROM followups WHERE case_id = ? AND status IN {PENDING}",
                                (case_id,)).fetchall():
            conn.execute("UPDATE followups SET status = 'discarded' WHERE id = ?", (old["id"],))
            audit.record(conn, user_id, "followup.discard", target=old["id"], case_id=case_id,
                         before={"status": old["status"]}, after={"status": "discarded", "why": "new draft"})
        fid = f"F-{conn.execute('SELECT COUNT(*) FROM followups').fetchone()[0] + 1:04d}"
        conn.execute("INSERT INTO followups (id, case_id, items, draft, status, created_by, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (fid, case_id, json.dumps(items, ensure_ascii=False), text, status, user_id, audit.now()))
        audit.record(conn, user_id, "followup.draft", target=fid, case_id=case_id,
                     after={"status": status, "items": [i["flag"] for i in items], "attempts": attempts})
    return get(conn, fid)


def for_case(conn, user_id, case_id):
    access.require(conn, user_id, "followup.read", case_id)
    return [get(conn, r["id"]) for r in conn.execute("SELECT id FROM followups WHERE case_id = ? ORDER BY id",
                                                     (case_id,))]


def _pending(conn, user_id, followup_id, action):
    f = get(conn, followup_id)
    access.require(conn, user_id, action, f["case_id"])
    if f["status"] not in PENDING:
        raise ValueError(f"{followup_id} is {f['status']}")
    return f


def _refuse_text(conn, user_id, f, text, action):
    """The assistant's text may drop items, but never carries amounts or blocked words (R-9)."""
    found = problems(conn, text) if text.strip() else ["empty text"]
    if found:
        with conn:
            audit.record(conn, user_id, action, target=f["id"], case_id=f["case_id"], after={"problems": found})
        raise ValueError("; ".join(found))


def edit(conn, user_id, followup_id, text):
    f = _pending(conn, user_id, followup_id, "followup.edit")
    _refuse_text(conn, user_id, f, text, "followup.edit_refused")
    with conn:
        conn.execute("UPDATE followups SET final_text = ?, status = 'edited', edited_by = ?, edited_at = ? "
                     "WHERE id = ?", (text, user_id, audit.now(), followup_id))
        audit.record(conn, user_id, "followup.edit", target=followup_id, case_id=f["case_id"],
                     before={"status": f["status"], "text": f["final_text"] or f["draft"]},
                     after={"status": "edited", "text": text})
    return get(conn, followup_id)


def discard(conn, user_id, followup_id):
    f = _pending(conn, user_id, followup_id, "followup.discard")
    with conn:
        conn.execute("UPDATE followups SET status = 'discarded' WHERE id = ?", (followup_id,))
        audit.record(conn, user_id, "followup.discard", target=followup_id, case_id=f["case_id"],
                     before={"status": f["status"]}, after={"status": "discarded"})
    return get(conn, followup_id)


def outbox_sender(conn, chat, text, followup_id, user_id):
    """Send simulator: stands in for the WhatsApp provider. Returns the message ID."""
    message_id = f"sim-out-{conn.execute('SELECT COUNT(*) FROM outbox').fetchone()[0] + 1:04d}"
    conn.execute("INSERT INTO outbox (message_id, chat, text, followup_id, sent_by, sent_at) "
                 "VALUES (?, ?, ?, ?, ?, ?)", (message_id, chat, text, followup_id, user_id, audit.now()))
    return message_id


def send(conn, user_id, followup_id, sender=outbox_sender):
    """I-8: the case's assistant sends the text to the case's own chat. There is no parameter for
    another chat. A failed send leaves the follow-up unsent and is shown to the assistant."""
    f = _pending(conn, user_id, followup_id, "followup.send")
    text = f["final_text"] or f["draft"]
    if not text:
        raise ValueError(f"{followup_id} has no text; write it first")
    _refuse_text(conn, user_id, f, text, "followup.send_refused")
    chat = conn.execute("SELECT chat FROM cases WHERE id = ?", (f["case_id"],)).fetchone()["chat"]
    if not chat:
        raise ValueError(f"{f['case_id']} has no chat")
    try:
        with conn:
            message_id = sender(conn, chat, text, followup_id, user_id)
            now = audit.now()
            conn.execute("UPDATE followups SET final_text = ?, status = 'sent', sent_by = ?, sent_at = ?, "
                         "message_id = ? WHERE id = ?", (text, user_id, now, message_id, followup_id))
            audit.record(conn, user_id, "followup.send", target=followup_id, case_id=f["case_id"],
                         before={"status": f["status"]},
                         after={"status": "sent", "chat": chat, "message_id": message_id, "text": text})
    except SendFailed as e:
        with conn:
            audit.record(conn, user_id, "followup.send_failed", target=followup_id, case_id=f["case_id"],
                         after={"reason": str(e)})
        raise
    return get(conn, followup_id)


def outbox(conn, user_id, case_id):
    access.require(conn, user_id, "followup.read", case_id)
    return [dict(r) for r in conn.execute(
        "SELECT o.* FROM outbox o JOIN followups f ON f.id = o.followup_id WHERE f.case_id = ? "
        "ORDER BY o.sent_at, o.message_id", (case_id,))]
