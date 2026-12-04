"""Evaluate the model behind the gateway on the sample documents and the L-0412 follow-up, or, with
--cases, on the ten synthetic cases end to end (intake/testset.py).

    python -m intake.evaluate                       # fake model
    python -m intake.evaluate --model gemini --delay 6
    python -m intake.evaluate --cases               # ten cases: webhook, pipeline, checker, drafter
    python -m intake.evaluate --cases --model gemini --delay 6

Each document goes through the same gateway, schema check and quote check R-3 as in the pipeline.
What is stored afterwards is compared with samples/expected.json: the proposed type, the values the
rules need, and the values that must not appear (an unreadable number must stay unread). The draft
goes through R-9. Exits 1 if anything fails."""
import argparse
import json
import os
import sys
import time

from intake import db, extraction, followups, pipeline, registry, resolver, seed, simulator, testset
from intake.gateway import Gateway, default_model
from intake.rules import _fold, normalize_cedula

SYSTEM = "system:intake"


class Paced:
    """Waits before each call (free-tier quota) and counts the calls."""
    def __init__(self, base, delay):
        self.base, self.delay, self.calls, self.name = base, delay, 0, base.name

    @property
    def version(self):
        return self.base.version

    def complete(self, prompt, request, timeout):
        self.calls += 1
        time.sleep(self.delay)
        return self.base.complete(prompt, request, timeout)


def _key(field, value):
    if isinstance(value, (int, float)):
        return field, round(float(value), 2)
    return field, normalize_cedula(value) if field == "cedula" else _fold(" ".join(str(value).split()))


def evaluate_document(conn, gateway, name, expected):
    doc, _ = registry.register(conn, SYSTEM, message_id=f"eval-{name}", channel="upload", chat=f"eval-{name}",
                               sender="evaluation", received_at="2026-05-14T12:00:00-05:00",
                               content=simulator.fetch_media(f"sim://{name}"))
    doc = extraction.extract(conn, SYSTEM, doc["id"], gateway)
    stored = {_key(v["field"], v["value"]) for v in extraction.values(conn, doc["id"])}
    want = {_key(*v) for v in expected["values"]}
    calls = [json.loads(r["after"]) for r in conn.execute(
        "SELECT after FROM audit_log WHERE action = 'model.call' AND target = ?", (doc["id"],))]
    rejected = [json.loads(r["after"]) for r in conn.execute(
        "SELECT after FROM audit_log WHERE action = 'value.rejected' AND target = ?", (doc["id"],))]
    wrong = sorted(f for f, _ in stored if f in expected.get("absent", []))
    wrong += sorted(f"{f}={v}" for f, v in stored & {_key(*v) for v in expected.get("absent_values", [])})
    row = {"document": name, "type": doc["proposed_type"] or doc["status"], "type_ok": doc["proposed_type"] == expected["type"],
           "found": len(want & stored), "expected": len(want), "missing": sorted(f"{f}={v}" for f, v in want - stored),
           "extra": len(stored - want), "rejected": rejected, "should_be_absent": wrong,
           "failed_calls": [c["outcome"] for c in calls if c["outcome"] != "ok"]}
    row["pass"] = doc["status"] == "extracted" and row["type_ok"] and not row["missing"] and not wrong
    return row


def l0412_items():
    """The three open items of S1, built with the fake model so the list is always the same."""
    from intake.fake_model import FakeModel
    conn, fake = seed.load(db.connect()), Gateway(FakeModel())
    for n, payload in simulator.notifications("l0412").items():
        doc, _ = registry.register(conn, SYSTEM, message_id=payload["message_id"], channel="whatsapp",
                                   chat=payload["chat"], sender=payload["phone"], received_at=payload["time"],
                                   content=simulator.fetch_media(payload["media_url"]))
        doc = pipeline.process(conn, doc["id"], fake)
        if n in ("W1", "W7"):
            resolver.file_held(conn, "asst-maria", doc["id"], "L-0412")
    return conn, followups.open_items(conn, "L-0412")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", choices=("fake", "gemini"), default=os.environ.get("INTAKE_MODEL", "fake"))
    ap.add_argument("--delay", type=float, default=0, help="seconds to wait before each model call")
    ap.add_argument("--cases", action="store_true", help="run the ten synthetic cases end to end")
    args = ap.parse_args()
    os.environ["INTAKE_MODEL"] = args.model
    model = Paced(default_model(), args.delay)
    gateway = Gateway(model)
    if args.cases:
        print(f"Ten synthetic cases through webhook, pipeline, checker and drafter. Model: {model.name}"
              + (f", {args.delay:g} s pause before each call" if args.delay else "") + "\n")
        sys.exit(0 if testset.report(*testset.run(gateway)) else 1)
    conn = seed.load(db.connect())
    with open(simulator.SAMPLES / "expected.json", encoding="utf-8") as f:
        expected = json.load(f)

    print(f"Extraction through gateway, schema check and quote check R-3. Model: {model.name}\n")
    print(f"{'document':<36} {'proposed type':<18} {'expected values':<16} {'extra':<6} {'rejected':<9} result")
    rows = []
    for name in sorted(expected):
        r = evaluate_document(conn, gateway, name, expected[name])
        rows.append(r)
        print(f"{name:<36} {r['type']:<18} {str(r['found']) + ' of ' + str(r['expected']):<16} {r['extra']:<6} "
              f"{len(r['rejected']):<9} {'pass' if r['pass'] else 'FAIL'}")
        for label, items in (("missing", r["missing"]), ("must not be read", r["should_be_absent"]),
                             ("failed calls", r["failed_calls"])):
            if items:
                print(f"    {label}: {', '.join(items)}")
        for x in r["rejected"]:
            print(f"    rejected by the validator: {x['field']}={x['value']!r} ({x['reason']})")

    case_conn, items = l0412_items()
    setup = case_conn.execute("SELECT MAX(id) FROM audit_log").fetchone()[0]     # calls made to build the items
    text, attempts = followups.write(case_conn, gateway, "L-0412", "Ana", items)
    print(f"\nFollow-up draft for L-0412 ({len(items)} open items), checked by R-9:")
    for n, a in enumerate(attempts, start=1):
        print(f"  attempt {n}: {'passes R-9' if not a['problems'] else 'rejected: ' + '; '.join(a['problems'])}")
    for line in (text or "(no draft passed; it is left to the assistant)").splitlines():
        print(f"  | {line}")

    passed = sum(r["pass"] for r in rows)
    print("\n" + testset.calls_line(conn, (case_conn, setup)))
    print(f"Documents: {passed} of {len(rows)} pass. Expected values found: {sum(r['found'] for r in rows)} of "
          f"{sum(r['expected'] for r in rows)}. Extra validated values: {sum(r['extra'] for r in rows)}. "
          f"Values rejected by the validator: {sum(len(r['rejected']) for r in rows)}. "
          f"Draft: {'pass' if text else 'FAIL'}.")
    sys.exit(0 if passed == len(rows) and text else 1)


if __name__ == "__main__":
    main()
