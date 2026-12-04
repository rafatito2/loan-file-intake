"""Component 3, Validator (I-4). Schema check of the model output (AI-3) and the quote check R-3
(FR-4): a value passes only if its quote is on the stated page and contains the value.
The validator never changes a value to make it pass."""
import json
import re
from datetime import date

from intake.gateway import MalformedOutput
from intake.rules import MONTHS, _fold

TYPES = ("cedula", "pay_stub", "css_record", "employment_letter", "contraloria_statement",
         "utility_bill", "apc_authorization", "other")
FIELDS = {"cedula": str, "name": str, "gross_monthly_salary": float, "net_salary": float,
          "css_month": str, "issue_date": str}


def _space(text):
    return " ".join(text.split())


def _is_date(value):
    try:
        return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)) and bool(date.fromisoformat(value))
    except ValueError:
        return False


def parse(text, document_id, page_count):
    """Return the output as a dict, or raise MalformedOutput. Any break rejects the whole output."""
    try:
        out = json.loads(text)
    except (TypeError, ValueError):
        raise MalformedOutput("not JSON")
    if not isinstance(out, dict) or set(out) != {"document_id", "proposed_type", "fields"}:
        raise MalformedOutput("keys must be document_id, proposed_type, fields")
    if out["document_id"] != document_id:
        raise MalformedOutput(f"answer is for {out['document_id']}, not {document_id}")
    if out["proposed_type"] not in TYPES:
        raise MalformedOutput(f"unknown type {out['proposed_type']}")
    if not isinstance(out["fields"], list):
        raise MalformedOutput("fields must be a list")
    for i, f in enumerate(out["fields"]):
        if not isinstance(f, dict) or set(f) != {"field", "value", "page", "quote"}:
            raise MalformedOutput(f"field {i} needs field, value, page, quote")
        if f["field"] not in FIELDS:
            raise MalformedOutput(f"unknown field {f['field']}")
        want = FIELDS[f["field"]]
        if isinstance(f["value"], bool) or not (
                isinstance(f["value"], str) if want is str else isinstance(f["value"], (int, float))):
            raise MalformedOutput(f"field {i} ({f['field']}) has a value of the wrong kind")
        if f["field"] == "issue_date" and not _is_date(f["value"]):
            raise MalformedOutput(f"field {i} (issue_date) is not a date written YYYY-MM-DD")
        if want is float and f["value"] <= 0:
            raise MalformedOutput(f"field {i} ({f['field']}) is not a positive amount")
        if not isinstance(f["page"], int) or isinstance(f["page"], bool):
            raise MalformedOutput(f"field {i} has no page number")
        if not isinstance(f["quote"], str) or not f["quote"].strip():
            raise MalformedOutput(f"field {i} ({f['field']}) has no quote")
    return out


def _value_forms(value):
    """The ways a value may be written in the quote."""
    if isinstance(value, (int, float)):
        return {f"{value:,.2f}", f"{value:.2f}"} | ({f"{value:,.0f}", f"{value:.0f}"}
                                                     if float(value).is_integer() else set())
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value)
    if m:
        y, mo, d = (int(x) for x in m.groups())
        return {f"{d} de {MONTHS[mo - 1]} de {y}", f"{d:02d}/{mo:02d}/{y}", f"{d}/{mo}/{y}"}
    return {value}


def check(field, pages):
    """R-3 for one value. Returns None when it passes, else the reason."""
    page = field["page"]
    if not 1 <= page <= len(pages):
        return f"page {page} does not exist"
    quote = _fold(_space(field["quote"]))
    if quote not in _fold(_space(pages[page - 1])):
        return f"quote not on page {page}"
    if not any(_fold(form) in quote for form in _value_forms(field["value"])):
        return "value not in quote"
    return None


def check_values(out, pages):
    """Split the fields into (valid, rejected); each rejected one carries its reason."""
    valid, rejected = [], []
    for f in out["fields"]:
        reason = check(f, pages)
        (rejected if reason else valid).append(dict(f, reason=reason) if reason else f)
    return valid, rejected
