"""HTTP layer (FastAPI). Thin: every endpoint calls the core modules, which do the access check.

    uvicorn intake.app:create_app --factory

The caller is named in the X-User header until the workbench has real sign-in. The pages of
intake/workbench.py (/, /ui/...) call the same core functions for a person in a browser.
"""
import json
import os

from fastapi import Body, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse

from intake import (cases, checker, db, extraction, followups, pipeline, registry, resolver, review, seed,
                    simulator, summary, webhook, workbench)
from intake.access import AccessDenied
from intake.gateway import Gateway, default_model


def create_app(conn=None, secret=None, fetch_media=None, gateway=None, demo=False):
    conn = conn or db.connect(os.environ.get("INTAKE_DB", "intake.sqlite3"))
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        seed.load(conn)
    secret = secret or os.environ.get("INTAKE_WEBHOOK_SECRET", "dev-secret")
    fetch_media = fetch_media or simulator.fetch_media
    gateway = gateway or Gateway(default_model())      # the fake model unless INTAKE_MODEL=gemini
    pipeline.process_pending(conn, gateway)            # resume after a restart (NFR-10)
    app = FastAPI(title="Loan file intake (prototype)")

    def guarded(fn, *args):
        try:
            return fn(conn, *args)
        except AccessDenied as e:
            raise HTTPException(403, str(e))
        except KeyError:
            raise HTTPException(404, "not found")
        except summary.GateClosed as e:                       # R-10: say what remains
            raise HTTPException(409, {"remaining": e.remaining})
        except ValueError as e:
            raise HTTPException(409, str(e))

    browser = workbench.register(app, conn, gateway, secret, fetch_media, demo)   # pages for a person

    @app.post("/webhook")
    async def receive(request: Request, x_signature: str = Header(default="")):
        body = await request.body()
        try:
            doc, created = webhook.handle(conn, secret, body, x_signature, fetch_media)
        except webhook.BadSignature:
            raise HTTPException(401, "bad signature")
        except (ValueError, json.JSONDecodeError) as e:
            raise HTTPException(422, str(e))
        if created:
            doc = pipeline.process(conn, doc["id"], gateway)
        return {"document": doc, "created": created}

    @app.get("/documents")
    def documents(chat: str | None = None, x_user: str = Header(default="")):
        try:
            return registry.list_documents(conn, x_user, chat)
        except AccessDenied as e:
            raise HTTPException(403, str(e))

    @app.get("/cases/{case_id}")
    def case(case_id: str, x_user: str = Header(default="")):
        try:
            return cases.get_case(conn, x_user, case_id)
        except AccessDenied as e:
            raise HTTPException(403, str(e))
        except KeyError:
            raise HTTPException(404, "no such case")

    @app.get("/cases/{case_id}/flags")
    def flags(case_id: str, x_user: str = Header(default="")):
        return guarded(checker.read_flags, x_user, case_id)

    @app.get("/queue")
    def queue(x_user: str = Header(default="")):
        return guarded(resolver.queue, x_user)

    @app.post("/documents/{doc_id}/file")
    def file_held(doc_id: str, case_id: str, x_user: str = Header(default="")):
        return guarded(resolver.file_held, x_user, doc_id, case_id)

    @app.post("/documents/{doc_id}/type")
    def correct_type(doc_id: str, type: str, x_user: str = Header(default="")):
        return guarded(extraction.correct_type, x_user, doc_id, type)

    @app.post("/documents/{doc_id}/retry")
    def retry(doc_id: str, x_user: str = Header(default="")):
        return guarded(pipeline.retry, x_user, doc_id, gateway)

    @app.post("/cases/{case_id}/followups")                  # increment 5: follow-ups (FR-11)
    def draft_followup(case_id: str, x_user: str = Header(default="")):
        return guarded(followups.draft, x_user, case_id, gateway)

    @app.get("/cases/{case_id}/followups")
    def list_followups(case_id: str, x_user: str = Header(default="")):
        return guarded(followups.for_case, x_user, case_id)

    @app.post("/followups/{followup_id}/edit")
    def edit_followup(followup_id: str, text: str = Body(embed=True), x_user: str = Header(default="")):
        return guarded(followups.edit, x_user, followup_id, text)

    @app.post("/followups/{followup_id}/send")
    def send_followup(followup_id: str, x_user: str = Header(default="")):
        return guarded(followups.send, x_user, followup_id)

    @app.post("/followups/{followup_id}/discard")
    def discard_followup(followup_id: str, x_user: str = Header(default="")):
        return guarded(followups.discard, x_user, followup_id)

    @app.get("/cases/{case_id}/outbox")
    def outbox(case_id: str, x_user: str = Header(default="")):
        return guarded(followups.outbox, x_user, case_id)

    @app.post("/documents/{doc_id}/set-aside")              # increment 6: review and summary
    def set_aside(doc_id: str, reason: str = Body(embed=True), x_user: str = Header(default="")):
        return guarded(resolver.set_aside, x_user, doc_id, reason)

    @app.get("/documents/{doc_id}.html", response_class=HTMLResponse)
    def original(doc_id: str, request: Request, x_user: str = Header(default="")):
        if not x_user:                                        # a browser: the workbench's person
            return browser(request, lambda uid: summary.original(conn, uid, doc_id))
        return guarded(summary.original, x_user, doc_id)

    @app.get("/cases/{case_id}/review")
    def review_case(case_id: str, x_user: str = Header(default="")):
        return guarded(review.view, x_user, case_id)

    @app.get("/cases/{case_id}/status")
    def status(case_id: str, x_user: str = Header(default="")):
        return guarded(review.status_export, x_user, case_id)

    @app.post("/flags/{flag_id}/decide")                     # one conflict per call; there is no bulk route
    def decide(flag_id: int, decision: str = Body(), reason: str = Body(), seen_revision: int = Body(),
               x_user: str = Header(default="")):
        return guarded(review.decide, x_user, flag_id, decision, reason, seen_revision)

    @app.post("/flags/{flag_id}/note")
    def note(flag_id: int, text: str = Body(embed=True), x_user: str = Header(default="")):
        return guarded(review.note, x_user, flag_id, text)

    @app.post("/cases/{case_id}/entries")
    def enter(case_id: str, field: str = Body(), value: str = Body(), seen_revision: int = Body(),
              x_user: str = Header(default="")):
        return guarded(review.enter, x_user, case_id, field, value, seen_revision)

    @app.post("/cases/{case_id}/questions")
    def ask(case_id: str, question: str = Body(embed=True), x_user: str = Header(default="")):
        return guarded(review.ask, x_user, case_id, question)

    @app.post("/questions/{question_id}/answer")
    def answer(question_id: int, text: str = Body(embed=True), x_user: str = Header(default="")):
        return guarded(review.answer, x_user, question_id, text)

    @app.post("/cases/{case_id}/summary")
    def issue(case_id: str, x_user: str = Header(default="")):
        s = guarded(summary.issue, x_user, case_id)
        return {k: s[k] for k in ("case_id", "version", "issued_by", "issued_at", "figures", "config_versions")}

    @app.get("/cases/{case_id}/summaries")
    def summaries(case_id: str, x_user: str = Header(default="")):
        return guarded(summary.versions, x_user, case_id)

    @app.get("/cases/{case_id}/summary-v{version}.html", response_class=HTMLResponse)
    def read_summary(case_id: str, version: int, request: Request, x_user: str = Header(default="")):
        if not x_user:
            return browser(request, lambda uid: summary.get(conn, uid, case_id, version)["content"])
        return guarded(summary.get, x_user, case_id, version)["content"]

    return app

