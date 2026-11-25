"""Stands in for the WhatsApp provider (Section 8.1): posts the synthetic L-0412 notifications W1 to W7.
No real message is sent or received.

    python -m intake.simulator                  # post W1 to W7
    python -m intake.simulator --only W2        # replay one notification
"""
import argparse
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from intake import seed, webhook

SAMPLES = Path(__file__).resolve().parent.parent / "samples"

# (W-number, file, time). W3 is the same pay stub as W2 sent again. Arrivals are in May 2026, so
# the six CSS months asked for are November to April (R-8).
L0412 = [
    ("W1", "l0412/W1-cedula.txt",            "2026-05-11T09:12:00-05:00"),
    ("W2", "l0412/W2-pay-stub.txt",          "2026-05-11T09:14:00-05:00"),
    ("W3", "l0412/W2-pay-stub.txt",          "2026-05-11T15:40:00-05:00"),
    ("W4", "l0412/W4-css-record.txt",        "2026-05-12T10:05:00-05:00"),
    ("W5", "l0412/W5-employment-letter.txt", "2026-05-12T10:07:00-05:00"),
    ("W6", "l0412/W6-pay-stub-other.txt",    "2026-05-12T18:30:00-05:00"),
    ("W7", "l0412/W7-utility-bill.txt",      "2026-05-13T08:50:00-05:00"),
]


def notifications():
    """{W-number: payload} in arrival order."""
    return {w: {"message_id": f"sim-l0412-{w}", "chat": seed.ANA_CHAT, "phone": seed.ANA_PHONE,
                "media_url": f"sim://{path}", "time": t}
            for w, path, t in L0412}


def fetch_media(url):
    """Resolve sim:// links to files under samples/ only."""
    if not url.startswith("sim://"):
        raise ValueError("the simulator only serves sim:// links")
    path = (SAMPLES / url[len("sim://"):]).resolve()
    if SAMPLES not in path.parents:
        raise ValueError("path outside samples")
    return path.read_bytes()


def body_of(payload):
    return json.dumps(payload, ensure_ascii=False).encode()


def post(url, secret, payload):
    body = body_of(payload)
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "X-Signature": webhook.sign(secret, body)})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, {"detail": "not the intake server"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://127.0.0.1:8000/webhook")
    ap.add_argument("--secret", default=os.environ.get("INTAKE_WEBHOOK_SECRET", "dev-secret"))
    ap.add_argument("--only", help="post one notification, e.g. W2")
    args = ap.parse_args()
    for w, payload in notifications().items():
        if args.only and w != args.only:
            continue
        status, reply = post(args.url, args.secret, payload)
        doc = reply.get("document", {})
        print(f"{w}: HTTP {status} {doc.get('id', '')} {doc.get('status', reply.get('detail', ''))}"
              f"{'' if reply.get('created', True) else ' (already registered)'}")


if __name__ == "__main__":
    main()
