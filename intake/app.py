"""HTTP layer (FastAPI). Thin: every endpoint calls the core modules, which do the access check.

    uvicorn intake.app:create_app --factory

The caller is named in the X-User header until the workbench has real sign-in.
"""
import json
import os

from fastapi import FastAPI, Header, HTTPException, Request

from intake import cases, db, registry, seed, simulator, webhook
from intake.access import AccessDenied


def create_app(conn=None, secret=None, fetch_media=None):
    conn = conn or db.connect(os.environ.get("INTAKE_DB", "intake.sqlite3"))
    if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
        seed.load(conn)
    secret = secret or os.environ.get("INTAKE_WEBHOOK_SECRET", "dev-secret")
    fetch_media = fetch_media or simulator.fetch_media
    app = FastAPI(title="Loan file intake (prototype)")

    @app.post("/webhook")
    async def receive(request: Request, x_signature: str = Header(default="")):
        body = await request.body()
        try:
            doc, created = webhook.handle(conn, secret, body, x_signature, fetch_media)
        except webhook.BadSignature:
            raise HTTPException(401, "bad signature")
        except (ValueError, json.JSONDecodeError) as e:
            raise HTTPException(422, str(e))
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

    return app

