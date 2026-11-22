"""I-1, provider to Intake: a signed webhook carrying message ID, chat, phone, media link and time.
Bad signature refused; a repeated message ID is not registered again.

The payload below is this prototype's own shape. The real provider's format is mapped onto it in
an adapter once its webhook documentation is confirmed."""
import hashlib
import hmac
import json

from intake import registry

REQUIRED = ("message_id", "chat", "phone", "media_url", "time")
INTAKE_USER = "system:intake"


class BadSignature(Exception):
    pass


def sign(secret, body):
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def verify(secret, body, signature):
    return bool(signature) and hmac.compare_digest(sign(secret, body), signature)


def parse(body):
    payload = json.loads(body)
    missing = [k for k in REQUIRED if not payload.get(k)]
    if missing:
        raise ValueError(f"missing fields: {', '.join(missing)}")
    return payload


def handle(conn, secret, body, signature, fetch_media):
    """Verify, parse, fetch the file, register it. Returns (document, created)."""
    if not verify(secret, body, signature):
        raise BadSignature("bad signature")
    p = parse(body)
    content = fetch_media(p["media_url"])
    return registry.register(conn, INTAKE_USER, message_id=p["message_id"], channel="whatsapp",
                             chat=p["chat"], sender=p["phone"], received_at=p["time"], content=content)
