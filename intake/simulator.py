"""Stands in for the WhatsApp provider (design report, Section 5.1): posts the synthetic notifications of L-0412
(W1 to W7, with planted defects) or L-0413 (N1 to N6, a clean file). No real message is sent or received.

    python -m intake.simulator                  # post W1 to W7
    python -m intake.simulator --only W2        # replay one notification
    python -m intake.simulator --case l0413     # post N1 to N6
    python -m intake.simulator --case l0412-replies --only X2    # what Ana sends after the follow-up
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
# A second applicant whose six documents are all correct: the normal path.
L0413 = [
    ("N1", "l0413/N1-cedula.txt",            "2026-05-06T08:31:00-05:00"),
    ("N2", "l0413/N2-pay-stub.txt",          "2026-05-06T08:32:00-05:00"),
    ("N3", "l0413/N3-css-record.txt",        "2026-05-06T08:35:00-05:00"),
    ("N4", "l0413/N4-employment-letter.txt", "2026-05-06T12:10:00-05:00"),
    ("N5", "l0413/N5-utility-bill.txt",      "2026-05-07T09:02:00-05:00"),
    ("N6", "l0413/N6-apc-authorization.txt", "2026-05-07T09:03:00-05:00"),
]
# What Ana sends after the follow-up (X2, X3), and the complete CSS record that arrives after the summary (X4).
L0412_REPLIES = [
    ("X2", "l0412/X2-apc-authorization.txt",     "2026-05-14T16:20:00-05:00"),
    ("X3", "l0412/X3-cedula-new-photo.txt",      "2026-05-14T16:21:00-05:00"),
    ("X4", "l0412/X4-css-record-complete.txt",   "2026-05-20T09:00:00-05:00"),
]
CASES = {"l0412": (L0412, seed.ANA_CHAT, seed.ANA_PHONE), "l0413": (L0413, seed.ROSA_CHAT, seed.ROSA_PHONE),
         "l0412-replies": (L0412_REPLIES, seed.ANA_CHAT, seed.ANA_PHONE)}


def notifications(case="l0412"):
    """{number: payload} in arrival order."""
    arrivals, chat, phone = CASES[case]
    return {w: {"message_id": f"sim-{case}-{w}", "chat": chat, "phone": phone,
                "media_url": f"sim://{path}", "time": t}
            for w, path, t in arrivals}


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
    ap.add_argument("--case", default="l0412", choices=sorted(CASES))
    args = ap.parse_args()
    for w, payload in notifications(args.case).items():
        if args.only and w != args.only:
            continue
        status, reply = post(args.url, args.secret, payload)
        doc = reply.get("document", {})
        print(f"{w}: HTTP {status} {doc.get('id', '')} {doc.get('status', reply.get('detail', ''))}"
              f"{'' if reply.get('created', True) else ' (already registered)'}")


if __name__ == "__main__":
    main()
