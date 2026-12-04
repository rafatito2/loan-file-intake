"""Component 5, File Checker (I-6): rules R-5 to R-8 over the filed documents of one case
(FR-7 to FR-10, NFR-7). Recomputes every flag; running it twice gives the same result.
It never reopens a flag a person decided, and names never raise a conflict."""
import json
import os
from datetime import date

from intake import access, audit, config, extraction, rules

SYSTEM = "system:intake"
DECIDED = ("explained", "verified", "needs_manager")
SALARY_FIELDS = {"gross_monthly_salary": "gross", "net_salary": "net"}


def today():
    """The date used for validity periods. INTAKE_TODAY (YYYY-MM-DD) sets it for the synthetic
    cases, whose documents are dated May 2026."""
    fixed = os.environ.get("INTAKE_TODAY")
    return date.fromisoformat(fixed) if fixed else date.today()


def _source(doc, v):
    return {"document": doc["id"], "type": extraction.doc_type(doc), "value": v["value"],
            "page": v["page"], "quote": v["quote"]}


def required_css_months(received_at, count):
    """R-8: the `count` months before the month the record arrived, oldest first."""
    month = int(received_at[5:7])
    return [rules.MONTHS[(month - 1 - i) % 12] for i in range(count, 0, -1)]


def compute(conn, case, docs, as_of):
    """{key: (kind, document, detail)} for every flag the rules raise now."""
    out = {}
    cid = case["id"]
    vals = {d["id"]: extraction.values(conn, d["id"]) for d in docs}
    types = {extraction.doc_type(d) for d in docs}

    for t in config.get(conn, "checklists")[case["loan_type"]]:                  # R-5 missing
        if t not in types:
            out[f"{cid}:missing:{t}"] = ("missing", None, {"document_type": t})
    validity = config.get(conn, "validity_days")
    for d in docs:                                                                 # R-5 expired
        days = validity.get(extraction.doc_type(d))
        for v in (x for x in vals[d["id"]] if x["field"] == "issue_date"):
            age = (as_of - date.fromisoformat(v["value"])).days
            if days is not None and age > days:
                out[f"{cid}:expired:{d['id']}"] = ("expired", d["id"], dict(
                    _source(d, v), valid_days=days, age_days=age))

    for d in docs:                                                                 # R-6 identity
        for v in (x for x in vals[d["id"]] if x["field"] == "cedula"):
            if rules.normalize_cedula(v["value"]) != case["cedula"]:
                out[f"{cid}:cedula:{d['id']}"] = ("conflict", d["id"], {
                    "about": "cedula", "values": [{"source": "case", "value": case["cedula"]},
                                                  _source(d, v)]})
        for v in (x for x in vals[d["id"]] if x["field"] == "name"):
            if rules.compare_names(case["name"], v["value"]) == "variant":
                out[f"{cid}:name:{d['id']}"] = ("name_variant", d["id"], {
                    "case_name": case["name"], **_source(d, v)})

    salaries, sources = [], {}                                                     # R-7 salary
    for d in docs:
        for v in vals[d["id"]]:
            kind = SALARY_FIELDS.get(v["field"])
            if kind:
                salaries.append((d["id"], kind, float(v["value"])))
                sources[(d["id"], kind)] = _source(d, v)
    for c in rules.salary_conflicts(salaries, config.get(conn, "salary_margin")):
        out[f"{cid}:salary:{c['kind']}"] = ("conflict", None, {
            "about": f"{c['kind']} salary", "values": [sources[(doc, c["kind"])] for doc, _, _ in c["values"]]})

    css = [d for d in docs if extraction.doc_type(d) == "css_record"]              # R-8 CSS months
    if css:
        latest = max(css, key=lambda d: d["received_at"])
        required = required_css_months(latest["received_at"], config.get(conn, "css_months_required"))
        present = [v["value"] for v in vals[latest["id"]] if v["field"] == "css_month"]
        missing = rules.css_missing_months(present, required)
        if missing:
            out[f"{cid}:css:{latest['id']}"] = ("incomplete", latest["id"], {
                "document": latest["id"], "required": required, "missing": missing})
    return out


def check_case(conn, user_id, case_id, as_of=None):
    """Raise new flags, refresh open ones, clear the ones no longer true. Returns the case's flags."""
    access.require(conn, user_id, "case.check")
    case = dict(conn.execute("SELECT * FROM cases WHERE id = ?", (case_id,)).fetchone())
    docs = [dict(r) for r in conn.execute("SELECT * FROM documents WHERE case_id = ? AND status = 'filed' "
                                          "ORDER BY id", (case_id,))]
    as_of = as_of or today()
    found = compute(conn, case, docs, as_of)
    existing = {r["key"]: dict(r) for r in conn.execute(
        "SELECT * FROM flags WHERE case_id = ? AND kind != 'retake'", (case_id,))}
    retakes = [dict(r, detail=json.loads(r["detail"])) for r in conn.execute(
        "SELECT * FROM flags WHERE case_id = ? AND kind = 'retake' AND status = 'open'", (case_id,))]
    now, changed = audit.now(), False
    with conn:
        for key, (kind, doc_id, detail) in found.items():
            status = "info" if kind == "name_variant" else "open"
            text = json.dumps(detail, ensure_ascii=False)
            old = existing.get(key)
            if old is None:
                conn.execute("INSERT INTO flags (key, case_id, document_id, kind, detail, status, created_at, "
                             "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                             (key, case_id, doc_id, kind, text, status, now, now))
                audit.record(conn, user_id, "flag.raise", target=key, case_id=case_id, after=detail)
            elif old["status"] not in DECIDED and (old["status"], old["detail"]) != (status, text):
                conn.execute("UPDATE flags SET detail = ?, status = ?, updated_at = ? WHERE key = ?",
                             (text, status, now, key))
                audit.record(conn, user_id, "flag.update", target=key, case_id=case_id,
                             before={"status": old["status"]}, after=detail)
            else:
                continue
            changed = True
        for key, old in existing.items():
            if key not in found and old["status"] in ("open", "info"):
                conn.execute("UPDATE flags SET status = 'cleared', updated_at = ? WHERE key = ?", (now, key))
                audit.record(conn, user_id, "flag.clear", target=key, case_id=case_id)
                changed = True
        for r in retakes:                       # R-2: a readable document of the same type answers a retake
            asked = next(d for d in docs if d["id"] == r["document_id"])
            newer = [d["id"] for d in docs if d["id"] != asked["id"]
                     and extraction.doc_type(d) == extraction.doc_type(asked)
                     and extraction.values(conn, d["id"], r["detail"]["field"])]
            if newer:
                conn.execute("UPDATE flags SET status = 'cleared', updated_at = ? WHERE id = ?", (now, r["id"]))
                audit.record(conn, user_id, "flag.clear", target=r["key"], case_id=case_id,
                             after={"answered_by": newer[0]})
                changed = True
        if changed:                             # I-9: the analyst's next write must have seen this
            conn.execute("UPDATE cases SET revision = revision + 1 WHERE id = ?", (case_id,))
    return flags(conn, case_id)


def flags(conn, case_id):
    rows = conn.execute("SELECT * FROM flags WHERE case_id = ? ORDER BY id", (case_id,))
    return [dict(r, detail=json.loads(r["detail"])) for r in rows]


def read_flags(conn, user_id, case_id):
    access.require(conn, user_id, "flags.read", case_id)
    return flags(conn, case_id)
