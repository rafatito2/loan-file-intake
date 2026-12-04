"""Start the workbench on a fresh temporary database with both synthetic cases already received.

    python -m intake.serve                   # fake model, no key, no network
    python -m intake.serve --port 8010 --model gemini

The date is set to 2026-05-14, the day after the last L-0412 document arrives. The documents of
L-0413 (N1 to N6) and L-0412 (W1 to W7) are posted through the signed webhook in this process, so
the pages open on the state a credit assistant would find that morning. The Simulator page posts
what the applicant sends next and moves the date to the day it arrives. Nothing is kept after Ctrl-C."""
import argparse
import os
import tempfile

from intake import db, pipeline, seed, simulator, webhook
from intake.gateway import Gateway, default_model

SECRET = "dev-secret"                    # the simulator's default, so python -m intake.simulator also works
CLICK_PATH = """Suggested path (sign in at the first page, switch person with the link at the top right):
  1. María (assistant): Queue. File D-0007 and D-0013 into L-0412; set D-0012 aside with a reason.
  2. María: Cases, L-0412. Draft the follow-up, edit it if you like, send it. Add a note on the CSS item.
  3. Simulator: "Ana sends the APC authorization and a new cédula photo". Both file themselves.
  4. Jorge (analyst): L-0412. Try "Issue summary" (refused, with the list). Decide the salary conflict
     with a reason, enter capacity and the APC result, issue version 1. Open it and follow a source link.
  5. Simulator: "Ana sends the complete CSS record" (the date moves to 2026-05-20, the day it arrives).
     The case reopens as version 2; Jorge issues it.
     Elena (manager) reads both versions. L-0413 is the clean file: Jorge enters capacity and APC, issues."""


def load(conn, gateway):
    """Post both cases' notifications through the webhook and run the pipeline on each new document."""
    docs = []
    for case in ("l0413", "l0412"):
        for payload in simulator.notifications(case).values():
            body = simulator.body_of(payload)
            doc, created = webhook.handle(conn, SECRET, body, webhook.sign(SECRET, body), simulator.fetch_media)
            docs.append(pipeline.process(conn, doc["id"], gateway) if created else doc)
    return docs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--model", choices=("fake", "gemini"), default=os.environ.get("INTAKE_MODEL", "fake"))
    args = ap.parse_args()
    try:
        import uvicorn
        from intake.app import create_app
    except ImportError:
        raise SystemExit("The workbench needs the server packages: .venv/bin/pip install -r requirements.txt")
    os.environ["INTAKE_MODEL"] = args.model
    os.environ["INTAKE_TODAY"] = "2026-05-14"
    with tempfile.TemporaryDirectory() as tmp:
        conn = seed.load(db.connect(os.path.join(tmp, "workbench.sqlite3")))
        gateway = Gateway(default_model())
        docs = load(conn, gateway)
        count = {s: sum(d["status"] == s for d in docs) for s in ("filed", "held", "duplicate")}
        users = [dict(r) for r in conn.execute("SELECT * FROM users WHERE role != 'system' ORDER BY role, id")]
        print(f"Loan file intake workbench. Synthetic data only; model: {gateway.model.name}; no message is really sent.")
        print(f"Received {len(docs)} documents for L-0413 and L-0412: {count['filed']} filed on the cédula, "
              f"{count['held']} held for the assistant, {count['duplicate']} duplicate. Date set to 2026-05-14.")
        print(f"\nOpen http://127.0.0.1:{args.port}/ and pick a person (this replaces sign-in in the prototype):")
        for u in users:
            print(f"  {u['id']:<11} {u['name']}")
        print(f"\n{CLICK_PATH}\n\nCtrl-C to stop. The database is temporary.\n")
        app = create_app(conn, SECRET, gateway=gateway, demo=True)
        try:
            uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
        finally:
            conn.close()


if __name__ == "__main__":
    main()
