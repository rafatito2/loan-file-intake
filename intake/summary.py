"""Component 9, Summary Composer (I-10, FR-13 to FR-15, NFR-2, NFR-6).
One printable page in Spanish for the manager. It is issued only when the gate R-10 has nothing
left, every figure on it points to a document, page and quote, and an issued version never changes:
a later document or a manager's question produces the next version (R-11)."""
import json
import re
from html import escape

from intake import access, audit, checker, config, extraction, review

TYPE_ES = {"cedula": "Cédula", "pay_stub": "Talonario de pago", "css_record": "Ficha de la CSS",
           "employment_letter": "Carta de trabajo", "contraloria_statement": "Estado de cuenta de la Contraloría",
           "utility_bill": "Recibo de servicios", "apc_authorization": "Autorización APC", "other": "Otro"}
LOAN_ES = {"private_sector": "Sector privado", "public_sector": "Sector público"}
DECISION_ES = {"explained": "Explicado", "verified": "Verificado por llamada", "needs_manager": "Enviado a gerencia",
               "open": "Sin decidir"}
ITEM_ES = {"missing": "falta", "expired": "vencido", "retake": "se pidió foto nueva", "incomplete": "incompleto"}
ABOUT_ES = {"gross salary": "Salario bruto", "net salary": "Salario neto", "cedula": "Cédula"}
FIELD_ES = {"cedula": "Cédula", "gross_monthly_salary": "Salario bruto mensual", "net_salary": "Salario neto", "issue_date": "Fecha"}
CSS = """@page { size: letter; margin: 12mm; }
body { font: 10pt/1.35 Helvetica, Arial, sans-serif; color: #1c2329; max-width: 190mm; margin: 0 auto; }
h1 { font-size: 15pt; margin: 0 0 2pt; } h2 { font-size: 10.5pt; margin: 9pt 0 3pt; border-bottom: 1px solid #9aa5ad; }
table { border-collapse: collapse; width: 100%; } th, td { text-align: left; padding: 1.5pt 6pt 1.5pt 0; vertical-align: top; }
th { font-weight: 600; color: #47535c; } a { color: #1a5a8a; text-decoration: none; }
.src { font-size: 8pt; } .day { white-space: nowrap; } .who { color: #47535c; } p { margin: 2pt 0; }
footer { margin-top: 10pt; padding-top: 4pt; border-top: 1px solid #9aa5ad; font-size: 8pt; color: #47535c; }"""


def _why_es(why):
    """The reason a case was reopened, as the log keeps it, said in Spanish for the page."""
    late = re.fullmatch(r"document (\S+) filed after version (\d+)", why)
    if late:
        return f"documento {late[1]} recibido después de la versión {late[2]}"
    if why.startswith("manager question: "):
        return "pregunta de la gerencia: " + why[len("manager question: "):]
    return why


class GateClosed(ValueError):
    """R-10: the summary is refused; remaining lists what is left."""
    def __init__(self, remaining):
        super().__init__("the summary cannot be issued yet: " + "; ".join(remaining))
        self.remaining = remaining


def _amount(value):
    return f"{value:,.2f}" if isinstance(value, (int, float)) else str(value)


class _Figures:
    """Collects every figure shown, with its source, and writes the link beside it."""
    def __init__(self):
        self.items = []

    def cite(self, label, source):
        """source: a dict with document, value, page, quote. Returns the value with its link."""
        self.items.append({"label": label, "value": source["value"], "document": source["document"],
                           "page": source["page"], "quote": source["quote"]})
        link = (f'<a class="src" href="../../documents/{escape(source["document"])}.html#page-{source["page"]}" '
                f'title="{escape(source["quote"], quote=True)}">[{escape(source["document"])} p.{source["page"]}]</a>')
        return f"{escape(_amount(source['value']))} {link}"


def _who(conn, user_id, at):
    u = access.user(conn, user_id)
    return f'<span class="who">{escape(u["name"] if u else user_id)}, {escape(at[:10])}</span>'


def _versions(conn, docs):
    """Settings, prompts and models behind this summary (AI-6)."""
    current = config.versions(conn)
    ids = [d["id"] for d in docs]
    models = set()
    for r in conn.execute("SELECT target, case_id, after FROM audit_log WHERE action = 'model.call'"):
        call = json.loads(r["after"])
        if call["outcome"] == "ok" and (r["target"] in ids or r["case_id"] == (docs[0]["case_id"] if docs else None)):
            models.add(f"{call['model']} {call['model_version']}")
    return {"settings": {k: v for k, v in sorted(current.items()) if not k.endswith("_prompt")},
            "prompts": {k: v for k, v in sorted(current.items()) if k.endswith("_prompt")},
            "models": sorted(models)}


def compose(conn, case, issued_by, issued_at):
    """Return (html, figures, versions) for the case as it stands."""
    cid, fig = case["id"], _Figures()
    docs = review.filed_documents(conn, cid)
    flags = [f for f in checker.flags(conn, cid) if f["status"] != "cleared"]
    by_doc = {}
    for f in flags:
        by_doc.setdefault(f["document_id"], []).append(f)

    def source(doc, v):
        return {"document": doc["id"], "value": v["value"], "page": v["page"], "quote": v["quote"]}

    cedula = next((source(d, v) for d in docs for v in d["values"] if v["field"] == "cedula"
                   and d["type"] == "cedula"), None) or next(
        (source(d, v) for d in docs for v in d["values"] if v["field"] == "cedula"), None)
    h = [f"<h1>Resumen de expediente {escape(cid)}</h1>",
         f"<p><b>{escape(case['name'])}</b> · Cédula {fig.cite('Cédula', cedula) if cedula else escape(case['cedula'])}"
         f" · {escape(LOAN_ES.get(case['loan_type'], case['loan_type']))} · Versión {case['version']}</p>"]
    reopened = conn.execute("SELECT after FROM audit_log WHERE action = 'case.reopen' AND case_id = ? "
                            "ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
    if reopened and case["version"] > 1:
        h.append(f"<p>Reabierto: {escape(_why_es(json.loads(reopened['after'])['why']))}</p>")

    h.append("<h2>Documentos</h2><table><tr><th>Tipo</th><th>Documento</th><th>Recibido</th>"
             "<th>Datos leídos</th><th>Estado</th></tr>")
    required = config.get(conn, "checklists")[case["loan_type"]]
    for t in required + sorted({d["type"] for d in docs} - set(required)):
        mine = [d for d in docs if d["type"] == t]
        for d in mine:
            read = []
            for v in d["values"]:
                if v["field"] in FIELD_ES:
                    read.append(f"{FIELD_ES[v['field']]}: {fig.cite(FIELD_ES[v['field']], source(d, v))}")
            months = [v for v in d["values"] if v["field"] == "css_month"]
            if months:
                read.append(f"{len(months)} meses: " + ", ".join(escape(m["value"]) for m in months))
            state = [ITEM_ES[f["kind"]] + (f" ({', '.join(f['detail']['missing'])})" if f["kind"] == "incomplete" else "")
                     for f in by_doc.get(d["id"], []) if f["kind"] in ITEM_ES and f["status"] == "open"]
            link = f'<a href="../../documents/{escape(d["id"])}.html">{escape(d["id"])}</a>'
            h.append(f"<tr><td>{TYPE_ES[t]}</td><td>{link}</td><td class='day'>{escape(d['received_at'][:10])}</td>"
                     f"<td>{'; '.join(read) or '—'}</td><td>{escape(', '.join(state) or 'recibido')}</td></tr>")
        if not mine:
            h.append(f"<tr><td>{TYPE_ES[t]}</td><td>—</td><td>—</td><td>—</td><td>falta</td></tr>")
    h.append("</table>")

    h.append("<h2>Conflictos y decisiones</h2>")
    conflicts = [f for f in flags if f["kind"] == "conflict"]
    for f in conflicts:
        values = ", ".join(fig.cite(ABOUT_ES.get(f["detail"]["about"], f["detail"]["about"]), v) if "document" in v
                           else f"{escape(str(v['value']))} (expediente)" for v in f["detail"]["values"])
        decided = (f" — <b>{DECISION_ES[f['status']]}</b>: {escape(f['reason'])} "
                   f"({_who(conn, f['decided_by'], f['decided_at'])})" if f["status"] != "open" else " — Sin decidir")
        h.append(f"<p>{escape(ABOUT_ES.get(f['detail']['about'], f['detail']['about']))}: {values}{decided}</p>")
    if not conflicts:
        h.append("<p>Ninguno.</p>")
    for f in (f for f in flags if f["kind"] == "name_variant"):
        h.append(f"<p>Variante de nombre (informativa, no es conflicto): {fig.cite('Nombre', f['detail'])}; "
                 f"en el expediente: {escape(f['detail']['case_name'])}</p>")

    entries = review.entries(conn, cid)
    h.append("<h2>Capacidad de pago y APC (ingresados por el analista)</h2>")
    for field, label in (("capacity", "Capacidad de pago"), ("apc_result", "Resultado APC")):
        e = entries.get(field)
        h.append(f"<p>{label}: <b>{escape(e['value'])}</b> — ingresado por el analista "
                 f"({_who(conn, e['entered_by'], e['entered_at'])})</p>" if e else f"<p>{label}: sin ingresar</p>")

    h.append("<h2>Pendientes</h2>")
    items = [f for f in flags if f["kind"] in ITEM_ES and f["status"] == "open"]
    for f in items:
        doc = next((d for d in docs if d["id"] == f["document_id"]), None)
        what = TYPE_ES[f["detail"]["document_type"]] if doc is None else f"{TYPE_ES[doc['type']]} ({doc['id']})"
        extra = f" ({', '.join(f['detail']['missing'])})" if f["kind"] == "incomplete" else ""
        h.append(f"<p>{escape(what)}: {ITEM_ES[f['kind']]}{escape(extra)}. Nota: {escape(f['reason'] or '—')} "
                 f"({_who(conn, f['decided_by'], f['decided_at']) if f['reason'] else ''})</p>")
    if not items:
        h.append("<p>Ninguno.</p>")
    asked = review.questions(conn, cid)
    if asked:
        h.append("<h2>Preguntas de gerencia</h2>")
        h += [f"<p>{escape(q['question'])} ({_who(conn, q['asked_by'], q['asked_at'])}) — "
              f"{escape(q['answer'] or 'sin respuesta')}</p>" for q in asked]

    versions = _versions(conn, docs)
    analyst = access.user(conn, issued_by)
    h.append(f"<footer>Versión {case['version']} · Emitido {escape(issued_at[:10])} · Analista: "
             f"{escape(analyst['name'])} · Configuración: "
             + ", ".join(f"{k} v{v}" for k, v in versions["settings"].items())
             + " · Prompts: " + ", ".join(f"{k} v{v}" for k, v in versions["prompts"].items())
             + " · Modelo: " + escape(", ".join(versions["models"]) or "ninguno")
             + " · Cada cifra enlaza a su documento, página y cita.</footer>")
    html = (f'<!DOCTYPE html>\n<html lang="es"><head><meta charset="utf-8">'
            f"<title>Resumen {escape(cid)} v{case['version']}</title><style>{CSS}</style></head>\n<body>\n"
            + "\n".join(h) + "\n</body></html>\n")
    return html, fig.items, versions


def issue(conn, user_id, case_id):
    """I-10: issue the summary of the current version, or refuse with what remains (FR-13)."""
    access.require(conn, user_id, "summary.issue", case_id)
    remaining = review.gate(conn, case_id)
    if remaining:
        with conn:
            audit.record(conn, user_id, "summary.refused", target=case_id, case_id=case_id,
                         after={"remaining": remaining})
        raise GateClosed(remaining)
    case = review.refresh(conn, user_id, case_id)            # nothing remains: analyst reviewed
    if case["stage"] == "summary_issued":
        raise ValueError(f"version {case['version']} of {case_id} is already issued and nothing changed since")
    now = audit.now()
    html, figures, versions = compose(conn, case, user_id, now)
    with conn:
        conn.execute("INSERT INTO summaries (case_id, version, content, figures, config_versions, issued_by, "
                     "issued_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (case_id, case["version"], html, json.dumps(figures, ensure_ascii=False),
                      json.dumps(versions), user_id, now))
        conn.execute("UPDATE cases SET stage = 'summary_issued', stage_set_by = ?, stage_set_at = ? WHERE id = ?",
                     (user_id, now, case_id))
        audit.record(conn, user_id, "summary.issue", target=f"{case_id} v{case['version']}", case_id=case_id,
                     before={"stage": case["stage"]},
                     after={"stage": "summary_issued", "version": case["version"], "figures": len(figures)})
    return get(conn, user_id, case_id, case["version"])


def versions(conn, user_id, case_id):
    access.require(conn, user_id, "summary.read", case_id)
    return [dict(r) for r in conn.execute("SELECT version, issued_by, issued_at FROM summaries WHERE case_id = ? "
                                          "ORDER BY version", (case_id,))]


def get(conn, user_id, case_id, version=None):
    """One issued version (the latest by default). The read is logged."""
    access.require(conn, user_id, "summary.read", case_id)
    row = conn.execute("SELECT * FROM summaries WHERE case_id = ? AND (version = ? OR ? IS NULL) "
                       "ORDER BY version DESC LIMIT 1", (case_id, version, version)).fetchone()
    if row is None:
        raise KeyError(case_id)
    with conn:
        audit.record(conn, user_id, "summary.read", target=f"{case_id} v{row['version']}", case_id=case_id)
    return dict(row, figures=json.loads(row["figures"]), config_versions=json.loads(row["config_versions"]))


def original(conn, user_id, doc_id):
    """The original of one document, page by page, as the links in the summary open it.
    A filed document is readable by the people on its case; an unfiled one by the assistants' queue.
    Every read is logged (NFR-4)."""
    doc = extraction.get_document(conn, doc_id)
    if doc["case_id"]:
        access.require(conn, user_id, "document.read", doc["case_id"])
    else:
        access.require(conn, user_id, "queue.read")
    with conn:
        audit.record(conn, user_id, "document.read", target=doc_id, case_id=doc["case_id"])
    pages = extraction.pages_of(conn, doc)
    body = "\n".join(f'<h2 id="page-{n}">Página {n}</h2><pre>{escape(text)}</pre>'
                     for n, text in enumerate(pages, start=1))
    kind = TYPE_ES.get(extraction.doc_type(doc), "Documento")
    return (f'<!DOCTYPE html>\n<html lang="es"><head><meta charset="utf-8"><title>{escape(doc_id)}</title></head>\n'
            f"<body><h1>{escape(doc_id)} · {escape(kind)} · recibido {escape(doc['received_at'])}</h1>\n"
            f"{body}\n</body></html>\n")
