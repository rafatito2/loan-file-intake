"""Components 7 and 8 on screen: the assistant's workbench and the analyst's review, as plain
server-rendered pages. Each page and form calls the same core functions as the JSON endpoints, so
the access check, the gate (R-10), the draft check (R-9) and the stale check (I-9) are the core's;
a refusal comes back as a message on the page.

The prototype has no sign-in. The person is picked from a list and kept in a cookie; `?as=<user>`
on any page does the same. This replaces the X-User header for a browser and nothing more."""
import os
import re
from html import escape as e
from urllib.parse import parse_qs, quote

from fastapi import Request
from fastapi.responses import HTMLResponse, RedirectResponse

from intake import (access, cases, checker, extraction, followups, pipeline, registry, resolver, review,
                    simulator, summary, validator, webhook)
from intake.access import AccessDenied

COOKIE = "intake_user"
ITEM_KINDS = review.ITEM_KINDS
STAGE = {"collecting": "collecting documents", "ready_for_analyst": "ready for the analyst",
         "analyst_reviewed": "analyst reviewed", "summary_issued": "summary issued"}
DECISION = {"explained": "explained", "verified": "verified by a call", "needs_manager": "sent to the manager"}
KIND = {"missing": "missing", "expired": "expired", "retake": "retake", "incomplete": "incomplete",
        "conflict": "conflict", "name_variant": "name variant"}
# Demo only: what Ana sends next, and the day it arrives. Posting moves the demo's date to that day.
REPLIES = [("x2x3", ("X2", "X3"), "2026-05-14", "Ana sends the APC authorization and a new cédula photo (X2, X3)"),
           ("x4", ("X4",), "2026-05-20", "Ana sends the complete CSS record, after the summary (X4)")]
CSS = """body { font: 14px/1.45 Helvetica, Arial, sans-serif; color: #1c2329; max-width: 1080px; margin: 0 auto;
  padding: 0 24px 48px; }
nav { display: flex; gap: 18px; align-items: baseline; padding: 12px 0; border-bottom: 1px solid #9aa5ad; }
nav b { margin-right: 8px; } nav .who { margin-left: auto; color: #47535c; }
a { color: #1a5a8a; text-decoration: none; } a:hover { text-decoration: underline; }
h1 { font-size: 21px; margin: 20px 0 2px; } h2 { font-size: 15px; margin: 24px 0 6px; padding-bottom: 3px;
  border-bottom: 1px solid #9aa5ad; }
p { margin: 4px 0; } .dim { color: #47535c; } .small { font-size: 12px; }
table { border-collapse: collapse; width: 100%; } th, td { text-align: left; padding: 5px 12px 5px 0;
  vertical-align: top; border-bottom: 1px solid #e3e8eb; }
th { font-size: 12px; font-weight: 600; color: #47535c; }
form { margin: 0; } form.row { display: flex; gap: 6px; margin: 3px 0; }
input[type=text], select, textarea { font: inherit; padding: 3px 6px; border: 1px solid #9aa5ad; border-radius: 3px; }
input[type=text] { flex: 1; min-width: 90px; } textarea { width: 100%; box-sizing: border-box; }
button { font: inherit; padding: 3px 11px; border: 1px solid #5b6770; border-radius: 3px; background: #f5f7f9;
  cursor: pointer; white-space: nowrap; } button.go { background: #fdf6e9; border-color: #b88a3e; }
.tag { display: inline-block; padding: 0 7px; border-radius: 9px; font-size: 12px; border: 1px solid #9aa5ad;
  white-space: nowrap; }
table.checks { table-layout: fixed; } table.checks form.row { flex-wrap: wrap; }
col.kind { width: 11%; } col.what { width: 21%; } col.values { width: 32%; } col.status { width: 17%; }
summary { cursor: pointer; } details form { margin-top: 4px; }
.tag.open, .tag.held, .tag.extraction_failed, .tag.collecting, .tag.draft_failed { background: #fbeeee; border-color: #c98a8a; }
.tag.verified, .tag.explained, .tag.needs_manager, .tag.sent, .tag.edited, .tag.analyst_reviewed { background: #fdf6e9; border-color: #b88a3e; }
.flash { margin: 14px 0 0; padding: 8px 12px; border-radius: 4px; border: 1px solid #7fa58a; background: #eef6f0; }
.flash.err { border-color: #c98a8a; background: #fbeeee; } .flash ul { margin: 4px 0 0; padding-left: 20px; }
pre.msg { font: inherit; white-space: pre-wrap; margin: 4px 0; padding: 8px 12px; background: #f5f7f9;
  border-left: 3px solid #9aa5ad; }
.human { border: 1px solid #b88a3e; background: #fffaf0; border-radius: 4px; padding: 4px 14px 12px; margin-top: 18px; }
.human h2 { border-bottom-color: #b88a3e; margin-top: 12px; } ul.plain { margin: 4px 0; padding-left: 20px; }
footer { margin-top: 32px; font-size: 12px; color: #47535c; }"""


def current_user(request, header=""):
    """The X-User header for API callers; the cookie or ?as= for a browser."""
    return header or request.query_params.get("as") or request.cookies.get(COOKIE) or ""


def _when(text):
    return e((text or "")[:16].replace("T", " "))


def _tag(status, label=None):
    return f'<span class="tag {e(status)}">{e(label or status.replace("_", " "))}</span>'


def _hidden(**fields):
    return "".join(f'<input type="hidden" name="{k}" value="{e(str(v), quote=True)}">' for k, v in fields.items())


def _source(v):
    """A value with the link to its document, page and quote."""
    amount = f"{v['value']:,.2f}" if isinstance(v["value"], (int, float)) else str(v["value"])
    if "document" not in v:
        return f"{e(amount)} <span class='dim small'>(case record)</span>"
    return (f'{e(amount)} <a class="small" href="/documents/{e(v["document"])}.html#page-{v["page"]}" '
            f'title="{e(v["quote"], quote=True)}">[{e(v["document"])} p.{v["page"]}]</a> '
            f'<span class="dim small">“{e(v["quote"])}”</span>')


def register(app, conn, gateway, secret, fetch_media, demo=False):
    """Add the pages to the app. Returns the function the app's own HTML routes use for a browser."""

    def name(user_id):
        """First name only: "María (assistant)" is "María" next to a label that already says the role."""
        u = access.user(conn, user_id)
        return u["name"].split(" (")[0] if u else (user_id or "")

    def shell(request, user, title, body):
        links = ""
        if user:
            links = ('<a href="/ui/queue">Queue</a>' if user["role"] in ("assistant", "manager") else "") + \
                    '<a href="/ui/cases">Cases</a>' + ('<a href="/ui/simulator">Simulator</a>' if demo else "") + \
                    f'<span class="who">{e(user["name"])} · <a href="/">switch person</a></span>'
        flash = ""
        for kind in ("ok", "err"):
            text = request.query_params.get(kind)
            if text:
                first, *rest = text.split("\n")
                items = "<ul>" + "".join(f"<li>{e(r)}</li>" for r in rest) + "</ul>" if rest else ""
                flash += f'<div class="flash {kind}">{e(first)}{items}</div>'
        return (f'<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>{e(title)}</title>'
                f"<style>{CSS}</style></head>\n<body><nav><b>Loan file intake</b>{links}</nav>{flash}\n{body}\n"
                "<footer>Prototype on synthetic data. No real message is sent. The credit decision is made "
                "outside this system.</footer></body></html>\n")

    def respond(request, html, status=200):
        resp = HTMLResponse(html, status)
        if request.query_params.get("as"):
            resp.set_cookie(COOKIE, request.query_params["as"], httponly=True, samesite="lax")
        return resp

    def refusal(request, user, error):
        if isinstance(error, AccessDenied):
            return respond(request, shell(request, user, "Refused", f'<div class="flash err">Refused: {e(str(error))}. '
                                          "The attempt was logged.</div>"), 403)
        return respond(request, shell(request, user, "Not found", '<div class="flash err">Not found.</div>'), 404)

    def page(request, build):
        """A GET page for the signed-in person. An access refusal is a page, not a stack trace."""
        user = access.user(conn, current_user(request))
        if user is None or user["role"] == "system":
            return RedirectResponse("/", 303)
        try:
            title, body = build(user)
        except (AccessDenied, KeyError) as error:
            return refusal(request, user, error)
        return respond(request, shell(request, user, title, body))

    def browser(request, fn):
        """For the app's HTML routes (originals, summaries) when no X-User header came."""
        uid = current_user(request)
        try:
            return respond(request, fn(uid))
        except (AccessDenied, KeyError) as error:
            return refusal(request, access.user(conn, uid), error)

    async def act(request, fn, done):
        """A form post: run one core function as the signed-in person, then go back with the result."""
        raw = parse_qs((await request.body()).decode("utf-8"), keep_blank_values=True)
        form = {k: v[0] for k, v in raw.items()}
        back = form.get("back", "")
        back = "/ui/queue" if back == "queue" else "/ui/simulator" if back == "simulator" else \
            f"/ui/cases/{back}" if re.fullmatch(r"[A-Za-z0-9-]+", back) else "/ui/cases"
        kind = "ok"
        try:
            text = fn(current_user(request), form) or done
        except AccessDenied as error:
            kind, text = "err", f"Refused: {error}. The attempt was logged."
        except summary.GateClosed as error:                       # R-10: say what remains
            kind, text = "err", ("Summary refused by the gate (R-10). What remains:\n"
                                 + "\n".join(error.remaining).replace("_", " "))
        except KeyError:
            kind, text = "err", "Not found."
        except ValueError as error:                               # R-9, stale revision, wrong status
            kind, text = "err", f"Refused: {error}"
        return RedirectResponse(f"{back}?{kind}={quote(text)}", 303)

    def revision(form):
        return int(form["seen_revision"]) if form.get("seen_revision", "").isdigit() else -1

    # ------------------------------------------------------------------ sign-in
    @app.get("/", response_class=HTMLResponse)
    def sign_in(request: Request):
        chosen = access.user(conn, request.query_params.get("as", ""))
        if chosen and chosen["role"] != "system":
            resp = RedirectResponse("/ui/queue" if chosen["role"] == "assistant" else "/ui/cases", 303)
            resp.set_cookie(COOKIE, chosen["id"], httponly=True, samesite="lax")
            return resp
        does = {"assistant": "files held documents, edits and sends follow-ups",
                "analyst": "decides each conflict, enters capacity and APC, issues the summary",
                "manager": "reads the summary, asks questions"}
        rows = "".join(
            f'<tr><td><a href="/?as={e(u["id"])}"><b>{e(u["name"])}</b></a></td><td>{e(u["role"])}</td>'
            f'<td>{does[u["role"]]}</td><td class="dim">{e(", ".join(c["id"] for c in cases.for_user(conn, u["id"])))}'
            "</td></tr>"
            for u in map(dict, conn.execute("SELECT * FROM users WHERE role != 'system' ORDER BY role, id")))
        body = ("<h1>Who is working?</h1><p class='dim'>This list replaces sign-in in the prototype. Every person "
                "here is synthetic. What each one may see and do is still checked by role and by case on every "
                "request, and every refusal is logged.</p>"
                f"<table><tr><th>Person</th><th>Role</th><th>Does</th><th>Cases</th></tr>{rows}</table>")
        return HTMLResponse(shell(request, None, "Loan file intake", body))

    # ------------------------------------------------------------------ assistant: held queue
    @app.get("/ui/queue", response_class=HTMLResponse)
    def queue(request: Request):
        def build(user):
            rows = []
            for d in resolver.queue(conn, user["id"]):
                back = _hidden(back="queue")
                if d["status"] == "held":
                    forms = (f'<form class="row" method="post" action="/ui/documents/{e(d["id"])}/file">{back}'
                             f'<input type="text" name="case_id" value="{e(d["suggested_case"] or "")}" '
                             'placeholder="case" size="8"><button class="go">File into case</button></form>'
                             f'<form class="row" method="post" action="/ui/documents/{e(d["id"])}/set-aside">{back}'
                             '<input type="text" name="reason" placeholder="reason"><button>Set aside</button></form>')
                else:
                    forms = (f'<form class="row" method="post" action="/ui/documents/{e(d["id"])}/retry">{back}'
                             "<button>Retry extraction</button></form>")
                why = d["hold_reason"] or "the model did not answer after two retries"
                rows.append(
                    f'<tr><td><a href="/documents/{e(d["id"])}.html">{e(d["id"])}</a></td><td>{_when(d["received_at"])}'
                    f'</td><td>{e((extraction.doc_type(d) or "—").replace("_", " "))}</td>'
                    f'<td>{_tag(d["status"])} {e(why)}</td><td>{e(d["suggested_case"] or "—")}</td><td>{forms}</td></tr>')
            table = ("<table><tr><th>Document</th><th>Received</th><th>Proposed type</th><th>Why it waits</th>"
                     f"<th>Suggested case</th><th>Your action</th></tr>{''.join(rows)}</table>"
                     if rows else "<p>Nothing is waiting.</p>")
            return "Held documents", (
                "<h1>Held documents</h1><p class='dim'>A document is filed by the system only when its cédula "
                "matches exactly one open case (R-4). Everything else waits here with the reason. The suggested "
                f"case comes from the chat and is only a suggestion.</p>{table}")
        return page(request, build)

    @app.post("/ui/documents/{doc_id}/file")
    async def file_held(doc_id: str, request: Request):
        return await act(request, lambda uid, f: resolver.file_held(conn, uid, doc_id, f.get("case_id", "").strip())
                         and f"{doc_id} filed into {f['case_id'].strip()}.", "Filed.")

    @app.post("/ui/documents/{doc_id}/set-aside")
    async def set_aside(doc_id: str, request: Request):
        return await act(request, lambda uid, f: resolver.set_aside(conn, uid, doc_id, f.get("reason", "")) and None,
                         f"{doc_id} set aside. The file and its record are kept.")

    @app.post("/ui/documents/{doc_id}/retry")
    async def retry(doc_id: str, request: Request):
        return await act(request, lambda uid, f: f"{doc_id} is now "
                         f"{pipeline.retry(conn, uid, doc_id, gateway)['status'].replace('_', ' ')}.", "")

    @app.post("/ui/documents/{doc_id}/type")
    async def set_type(doc_id: str, request: Request):
        return await act(request, lambda uid, f: extraction.correct_type(conn, uid, doc_id, f.get("type", "")) and None,
                         f"Type of {doc_id} corrected. The proposed type is kept.")

    # ------------------------------------------------------------------ cases
    @app.get("/ui/cases", response_class=HTMLResponse)
    def case_list(request: Request):
        def build(user):
            rows = "".join(
                f'<tr><td><a href="/ui/cases/{e(c["id"])}"><b>{e(c["id"])}</b></a></td><td>{e(c["name"])}</td>'
                f'<td>{e(c["cedula"])}</td><td>{_tag(c["stage"], STAGE[c["stage"]])}</td><td>{c["version"]}</td>'
                f'<td>{e(name(c["assistant"]))}</td><td>{e(name(c["analyst"]))}</td></tr>'
                for c in cases.for_user(conn, user["id"]))
            return "Cases", ("<h1>Your cases</h1><table><tr><th>Case</th><th>Applicant</th><th>Cédula</th><th>Stage</th>"
                             f"<th>Version</th><th>Assistant</th><th>Analyst</th></tr>{rows}</table>")
        return page(request, build)

    def documents_section(user, case, docs):
        assistant = user["role"] == "assistant"
        rows = []
        for d in docs:
            kind = extraction.doc_type(d) or "—"
            shown = e(kind.replace("_", " "))
            if d["chosen_type"] and d["chosen_type"] != d["proposed_type"]:
                shown += f' <span class="dim small">(proposed: {e((d["proposed_type"] or "").replace("_", " "))})</span>'
            if assistant and d["status"] == "filed":
                options = "".join(f'<option value="{t}"{" selected" if t == kind else ""}>{t.replace("_", " ")}</option>'
                                  for t in validator.TYPES)
                shown = (f'<details><summary>{shown} <span class="dim small">correct</span></summary>'
                         f'<form class="row" method="post" action="/ui/documents/{e(d["id"])}/type">'
                         f'{_hidden(back=case["id"])}<select name="type">{options}</select>'
                         "<button>Correct type</button></form></details>")
            how = (f'filed by {e(name(d["filed_by"]))}' if d["status"] == "filed" else
                   f'duplicate of {e(d["duplicate_of"])}, kept, {"not filed twice" if d["proposed_type"] else "not extracted"}'
                   if d["status"] == "duplicate" else
                   e(d["hold_reason"] or ""))
            rows.append(f'<tr><td><a href="/documents/{e(d["id"])}.html">{e(d["id"])}</a></td><td>{shown}</td>'
                        f'<td>{_when(d["received_at"])}</td><td>{_tag(d["status"])} <span class="dim">{how}</span></td></tr>')
        return ("<h2>Documents from the applicant's chat</h2><table><tr><th>Document</th><th>Type</th><th>Received</th>"
                f"<th>Status</th></tr>{''.join(rows)}</table>")

    def flag_row(user, case, f):
        d, role = f["detail"], user["role"]
        if f["kind"] == "conflict":
            what, values = review.describe(f), "<br>".join(_source(v) for v in d["values"])
        elif f["kind"] == "name_variant":
            what, values = "name written differently (shown, never a conflict)", \
                f"{_source(d)}<br><span class='dim small'>on the case: {e(d['case_name'])}</span>"
        else:
            what = review.describe(f).replace("_", " ")
            values = _source(d) if f["kind"] == "expired" else (
                f'<a class="small" href="/documents/{e(f["document_id"])}.html">[{e(f["document_id"])}]</a>'
                if f["document_id"] else "—")
        status = _tag(f["status"], DECISION.get(f["status"]))
        if f["reason"]:
            label = "note" if f["status"] == "open" else "reason"
            status += (f'<br><span class="small">{label}: {e(f["reason"])}</span><br><span class="dim small">'
                       f'{e(name(f["decided_by"]))}, {_when(f["decided_at"])}</span>')
        action = ""
        if f["kind"] == "conflict" and f["status"] == "open" and role == "analyst":
            options = "".join(f'<option value="{k}">{v}</option>' for k, v in DECISION.items())
            action = (f'<form class="row" method="post" action="/ui/flags/{f["id"]}/decide">'
                      f'{_hidden(back=case["id"], seen_revision=case["revision"])}<select name="decision">{options}'
                      '</select><input type="text" name="reason" placeholder="reason">'
                      '<button class="go">Record decision</button></form>')
        elif f["kind"] in ITEM_KINDS and f["status"] == "open" and f["case_id"] and role in ("assistant", "analyst"):
            action = (f'<form class="row" method="post" action="/ui/flags/{f["id"]}/note">{_hidden(back=case["id"])}'
                      '<input type="text" name="text" placeholder="note (item stays open)">'
                      "<button>Add note</button></form>")
        return (f"<tr><td>{_tag(f['kind'], KIND[f['kind']])}</td><td>{e(what)}</td><td>{values}</td>"
                f"<td>{status}</td><td>{action}</td></tr>")

    def followup_section(user, case):
        assistant, out = user["role"] == "assistant", []
        sent = {m["followup_id"]: m for m in followups.outbox(conn, user["id"], case["id"])}
        pending = None
        for f in followups.for_case(conn, user["id"], case["id"]):
            if f["status"] in followups.PENDING:
                pending = f
            elif f["status"] == "sent":
                m = sent[f["id"]]
                out.append(f'<p>{e(f["id"])} {_tag("sent")} by {e(name(m["sent_by"]))}, {_when(m["sent_at"])}, to the '
                           f'case\'s own chat {e(m["chat"])} as {e(m["message_id"])} <span class="dim">(send simulator)'
                           f'</span></p><pre class="msg">{e(m["text"])}</pre>')
        items = followups.open_items(conn, case["id"])
        if pending:
            asks = "".join(f"<li>{e(i['ask'])}{' (' + e(i['reason']) + ')' if i['reason'] else ''}</li>"
                           for i in pending["items"])
            text = pending["final_text"] or pending["draft"] or ""
            note = ("Both drafts failed the check R-9, so the text is yours to write." if pending["status"] == "draft_failed"
                    else "Drafted by the model from the first name and these items only; it passed the check R-9.")
            out.append(f'<p>{e(pending["id"])} {_tag(pending["status"])} <span class="dim">{note} Nothing has been '
                       f"sent.</span></p><ul class='plain'>{asks}</ul>")
            if assistant:
                out.append(f'<form method="post" action="/ui/followups/{e(pending["id"])}">{_hidden(back=case["id"])}'
                           f'<textarea name="text" rows="7">{e(text)}</textarea><p><button name="do" value="save">'
                           'Save edit</button> <button class="go" name="do" value="send">Send to the applicant\'s chat'
                           '</button> <button name="do" value="discard">Discard</button></p></form>')
            else:
                out.append(f'<pre class="msg">{e(text)}</pre>')
        elif items and assistant:
            out.append(f'<form method="post" action="/ui/cases/{e(case["id"])}/followup">{_hidden(back=case["id"])}'
                       f"<p>{len(items)} open item{'s' if len(items) != 1 else ''} to ask for. "
                       "<button>Draft the follow-up</button></p></form>")
        elif not out:
            out.append("<p class='dim'>Nothing to ask the applicant for.</p>")
        return "<h2>Follow-up to the applicant (sent only by the assistant)</h2>" + "".join(out)

    def review_section(user, case, remaining):
        analyst, cid = user["role"] == "analyst", case["id"]
        seen = _hidden(back=cid, seen_revision=case["revision"])
        out = ["<h2>Capacity and APC result (typed by the analyst, never computed)</h2><table>"]
        have = review.entries(conn, cid)
        for field, label in (("capacity", "Repayment capacity"), ("apc_result", "APC result")):
            entry = have.get(field)
            shown = (f"<b>{e(entry['value'])}</b> <span class='dim small'>analyst-entered, {e(name(entry['entered_by']))}, "
                     f"{_when(entry['entered_at'])}</span>" if entry else "<span class='dim'>not entered</span>")
            form = (f'<form class="row" method="post" action="/ui/cases/{e(cid)}/entries">{seen}'
                    f'{_hidden(field=field)}<input type="text" name="value" placeholder="{label.lower()}">'
                    "<button>Enter</button></form>" if analyst else "")
            out.append(f"<tr><td>{label}</td><td>{shown}</td><td>{form}</td></tr>")
        out.append("</table>")
        asked = review.questions(conn, cid)
        if asked or user["role"] == "manager":
            out.append("<h2>Manager's questions</h2>")
        for q in asked:
            out.append(f"<p>{e(q['question'])} <span class='dim small'>{e(name(q['asked_by']))}, {_when(q['asked_at'])}"
                       "</span></p>")
            if q["answer"]:
                out.append(f'<pre class="msg">{e(q["answer"])}</pre>')
            elif analyst:
                out.append(f'<form class="row" method="post" action="/ui/questions/{q["id"]}/answer">{_hidden(back=cid)}'
                           '<input type="text" name="text" placeholder="answer"><button>Answer</button></form>')
        if user["role"] == "manager":
            out.append(f'<form class="row" method="post" action="/ui/cases/{e(cid)}/questions">{_hidden(back=cid)}'
                       '<input type="text" name="question" placeholder="a question on an issued summary opens the '
                       'next version"><button>Ask the analyst</button></form>')
        out.append("<h2>Summary for the manager</h2>")
        if remaining:
            out.append("<p>The gate (R-10) still asks for:</p><ul class='plain'>"
                       + "".join(f"<li>{e(r.replace('_', ' '))}</li>" for r in remaining) + "</ul>")
        elif case["stage"] != "summary_issued":
            out.append(f"<p>Nothing remains. Version {case['version']} can be issued.</p>")
        if analyst and case["stage"] != "summary_issued":
            out.append(f'<form method="post" action="/ui/cases/{e(cid)}/summary">{_hidden(back=cid)}'
                       f'<p><button class="go">Issue summary, version {case["version"]}</button></p></form>')
        issued = summary.versions(conn, user["id"], cid)
        for s in issued:
            out.append(f'<p><a href="/cases/{e(cid)}/summary-v{s["version"]}.html"><b>Summary version {s["version"]}</b>'
                       f'</a> <span class="dim">issued by {e(name(s["issued_by"]))}, {_when(s["issued_at"])}; '
                       "read-only</span></p>")
        if not issued:
            out.append("<p class='dim'>No summary issued yet.</p>")
        return "".join(out)

    @app.get("/ui/cases/{case_id}", response_class=HTMLResponse)
    def case_page(case_id: str, request: Request):
        def build(user):
            uid, role = user["id"], user["role"]
            case = cases.get_case(conn, uid, case_id)                 # access check; the read is logged
            if role == "analyst":
                docs = resolver.case_documents(conn, uid, case_id)
            else:                                                     # the assistant also sees what is not filed
                docs = [d for d in registry.list_documents(conn, uid, case["chat"])
                        if d["case_id"] in (None, case_id)]
            flags = [f for f in checker.read_flags(conn, uid, case_id) if f["status"] != "cleared"]
            if role != "analyst":                                     # a held photo's retake flag has no case yet
                held = {d["id"] for d in docs if d["status"] == "held"}
                flags += [f for d in sorted(held) for f in extraction.retake_flags(conn, d) if f["status"] == "open"]
            remaining = review.gate(conn, case_id)
            head = (f"<h1>{e(case['id'])} · {e(case['name'])}</h1><p>Cédula {e(case['cedula'])} · "
                    f"{e(case['loan_type'].replace('_', ' '))} · {_tag(case['stage'], STAGE[case['stage']])} "
                    f"<span class='dim small'>set by {e(name(case['stage_set_by']) or 'the system')}</span> · version "
                    f"{case['version']} · assistant {e(name(case['assistant']))} · analyst {e(name(case['analyst']))}</p>")
            rows = "".join(flag_row(user, case, f) for f in flags)
            checks = ("<h2>File checks (fixed rules R-5 to R-8, no model)</h2>" + (
                '<table class="checks"><col class="kind"><col class="what"><col class="values"><col class="status"><col>'
                "<tr><th>Kind</th><th>What</th><th>Values and sources</th><th>Status</th><th>Your action</th></tr>"
                f"{rows}</table>" if rows else "<p class='dim'>No flag on this file.</p>"))
            human = (followup_section(user, case) if role != "analyst" else "") + review_section(user, case, remaining)
            return f"{case['id']} {case['name']}", (head + documents_section(user, case, docs) + checks
                                                    + f'<div class="human">{human}</div>')
        return page(request, build)

    @app.post("/ui/cases/{case_id}/followup")
    async def draft_followup(case_id: str, request: Request):
        def run(uid, form):
            f = followups.draft(conn, uid, case_id, gateway)
            return ("Draft ready. Nothing has been sent." if f["status"] == "drafted"
                    else "Both drafts failed the check R-9. Write the text yourself.")
        return await act(request, run, "")

    @app.post("/ui/followups/{followup_id}")
    async def followup(followup_id: str, request: Request):
        def run(uid, form):
            do, text = form.get("do"), form.get("text", "").replace("\r\n", "\n").strip()
            if do == "discard":
                followups.discard(conn, uid, followup_id)
                return "Follow-up discarded. Nothing was sent."
            current = followups.get(conn, followup_id)
            if text != (current["final_text"] or current["draft"] or ""):
                followups.edit(conn, uid, followup_id, text)          # R-9 on the assistant's text
            if do == "send":
                sent = followups.send(conn, uid, followup_id)
                return f"Sent to the case's own chat as {sent['message_id']} (send simulator; no real message)."
            return "Edit saved. Nothing has been sent."
        return await act(request, run, "")

    @app.post("/ui/flags/{flag_id}/decide")
    async def decide(flag_id: int, request: Request):
        return await act(request, lambda uid, f: review.decide(
            conn, uid, flag_id, f.get("decision", ""), f.get("reason", ""), revision(f)) and None,
            "Decision recorded with your name and reason.")

    @app.post("/ui/flags/{flag_id}/note")
    async def note(flag_id: int, request: Request):
        return await act(request, lambda uid, f: review.note(conn, uid, flag_id, f.get("text", "")) and None,
                         "Note added. The item stays open.")

    @app.post("/ui/cases/{case_id}/entries")
    async def enter(case_id: str, request: Request):
        return await act(request, lambda uid, f: review.enter(
            conn, uid, case_id, f.get("field", ""), f.get("value", ""), revision(f)) and None,
            "Entered, labeled analyst-entered.")

    @app.post("/ui/cases/{case_id}/summary")
    async def issue(case_id: str, request: Request):
        return await act(request, lambda uid, f: f"Summary version {summary.issue(conn, uid, case_id)['version']} "
                         "issued. It cannot be changed; a later document opens the next version.", "")

    @app.post("/ui/cases/{case_id}/questions")
    async def ask(case_id: str, request: Request):
        return await act(request, lambda uid, f: review.ask(conn, uid, case_id, f.get("question", "")) and None,
                         "Question recorded.")

    @app.post("/ui/questions/{question_id}/answer")
    async def answer(question_id: int, request: Request):
        return await act(request, lambda uid, f: review.answer(conn, uid, question_id, f.get("text", "")) and None,
                         "Answer recorded.")

    # ------------------------------------------------------------------ demo only: the applicant's side
    if demo:
        @app.get("/ui/simulator", response_class=HTMLResponse)
        def simulator_page(request: Request):
            buttons = "".join(f'<form method="post" action="/ui/simulator/{key}">{_hidden(back="simulator")}'
                              f'<p><button>{e(label)}</button> <span class="dim">arrives on {day}; the date moves '
                              "to that day</span></p></form>" for key, _, day, label in REPLIES)
            today = os.environ.get("INTAKE_TODAY", "the real date")
            return page(request, lambda user: ("Simulator", (
                "<h1>Simulator</h1><p class='dim'>Not part of the workbench. It stands in for the applicant and the "
                "WhatsApp provider: each button posts signed notifications to the same webhook, and the pipeline "
                "takes it from there without a person.</p>"
                f"<p>The date in this demonstration is now <b>{e(today)}</b>. Validity periods and the time on "
                f"every record use it.</p>{buttons}")))

        @app.post("/ui/simulator/{key}")
        async def simulate(key: str, request: Request):
            def run(uid, form):
                wanted, day = next(((numbers, day) for k, numbers, day, _ in REPLIES if k == key), (None, None))
                if wanted is None:
                    raise KeyError(key)
                out = []                                 # nobody acts on a document before the day it arrives
                os.environ["INTAKE_TODAY"] = max(day, os.environ.get("INTAKE_TODAY", day))   # never backwards
                for n, payload in simulator.notifications("l0412-replies").items():
                    if n in wanted:
                        body = simulator.body_of(payload)
                        doc, created = webhook.handle(conn, secret, body, webhook.sign(secret, body), fetch_media)
                        if created:
                            doc = pipeline.process(conn, doc["id"], gateway)
                        where = f" in {doc['case_id']}" if doc["status"] == "filed" else ""
                        out.append(f"{n} is {doc['id']}, {doc['status'].replace('_', ' ')}{where}"
                                   f"{'' if created else ' (already received)'}")
                return f"Posted on {os.environ['INTAKE_TODAY']}. " + "; ".join(out) + "."
            return await act(request, run, "")

    return browser
