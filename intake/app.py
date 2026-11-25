"""HTTP layer (FastAPI). Thin: every endpoint calls the core modules, which do the access check.

    uvicorn intake.app:create_app --factory

The caller is named in the X-User header until the workbench has real sign-in.
"""
import json
import os

from fastapi import FastAPI, Header, HTTPException, Request

from intake import cases, checker, db, extraction, pipeline, registry, resolver, seed, simulator, webhook
from intake.access import AccessDenied
from intake.fake_model import FakeModel
from intake.gateway import Gateway


def create_app(conn=None, secret=None, fetch_media=None, gateway=None):
    conn = conn or db.connect(os.environ.get("INTAKE_DB", "intake.sqlite3"))
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        seed.load(conn)
    secret = secret or os.environ.get("INTAKE_WEBHOOK_SECRET", "dev-secret")
    fetch_media = fetch_media or simulator.fetch_media
    gateway = gateway or Gateway(FakeModel())          # no real model call in the prototype
    pipeline.process_pending(conn, gateway)            # resume after a restart (NFR-10)
    app = FastAPI(title="Loan file intake (prototype)")

    def guarded(fn, *args):
        try:
            return fn(conn, *args)
        except AccessDenied as e:
            raise HTTPException(403, str(e))
        except KeyError:
            raise HTTPException(404, "not found")
        except ValueError as e:
            raise HTTPException(409, str(e))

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
        return guarded(extraction.retry, x_user, doc_id, gateway)

    return app

