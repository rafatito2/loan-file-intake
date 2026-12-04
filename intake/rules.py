"""The deterministic rules of the design report, Section 4.4 (R-4, R-6, R-7, R-8, R-9).

No model, no network: plain functions over values that extraction would produce.
"""
import re
import unicodedata

# R-9: what a follow-up may never say. Stems catch every form of a word ("aprobado", "aprobamos").
BLOCKED_STEMS = ("aprob", "rechaz", "deneg", "approv", "reject")
BLOCKED_WORDS = {"tasa", "tasas", "interes", "intereses", "cuota", "cuotas", "rate", "rates"}
CURRENCY = {"balboa", "balboas", "dolar", "dolares", "usd"}
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio",
          "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def _fold(text):
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


def normalize_cedula(raw):
    """'8 - 888 - 4412' -> '8-888-4412'; None when unreadable."""
    if not raw:
        return None
    parts = re.findall(r"[0-9A-Za-z]+", raw.upper())
    return "-".join(parts) if len(parts) >= 3 else None


def file_document(cedula, open_cases, chat_cases):
    """R-4. open_cases: {case_id: cedula}. chat_cases: open case IDs for the sender's chat."""
    ced = normalize_cedula(cedula)
    suggestion = chat_cases[0] if len(chat_cases) == 1 else None
    if ced is None:
        return {"status": "held", "reason": "cedula unreadable", "suggestion": suggestion}
    matches = [cid for cid, c in open_cases.items() if normalize_cedula(c) == ced]
    if len(matches) == 1:
        return {"status": "filed", "case": matches[0]}
    reason = "cedula matches no open case" if not matches else "cedula matches several cases"
    return {"status": "held", "reason": reason, "suggestion": suggestion}


def compare_names(a, b):
    """R-6. Names never raise a conflict: 'match' or 'variant'."""
    if _fold(a).split() == _fold(b).split():
        return "match"
    return "variant"


def salary_conflicts(values, margin=0.10):
    """R-7. values: list of (document, 'gross'|'net', amount). Gross is never compared with net."""
    conflicts = []
    for kind in ("gross", "net"):
        group = [v for v in values if v[1] == kind]
        if len(group) < 2:
            continue
        low, high = min(v[2] for v in group), max(v[2] for v in group)
        if (high - low) / low > margin:
            conflicts.append({"kind": kind, "values": group})
    return conflicts


def css_missing_months(present, required):
    """R-8. Returns the required months that are absent, in calendar order. Nothing is estimated."""
    have = {_fold(m) for m in present}
    return [m for m in required if _fold(m) not in have]


def has_amount(folded):
    """R-9: a currency sign or word, a number with two decimals, or any number of three or more
    digits (5000, 1,400). A day or a list number ("15", "2)") is not an amount."""
    if re.search(r"b/\.|\$|\d+[.,]\d{2}(?!\d)", folded):
        return True
    if any(sum(c.isdigit() for c in n) >= 3 for n in re.findall(r"\d+(?:[.,]\d+)*", folded)):
        return True
    return bool(set(re.findall(r"[a-z]+", folded)) & CURRENCY)


def blocked_words(folded):
    words = set(re.findall(r"[a-z]+", folded))
    return sorted(w for w in words if w in BLOCKED_WORDS or w.startswith(BLOCKED_STEMS))


def draft_problems(text, open_items, max_chars=600):
    """R-9. Empty list means the draft may be shown to the assistant."""
    problems = []
    folded = _fold(text)
    for item in open_items:
        if _fold(item) not in folded:
            problems.append(f"missing item: {item}")
    if has_amount(folded):
        problems.append("contains an amount")
    for w in blocked_words(folded):
        problems.append(f"blocked word: {w}")
    if len(text) > max_chars:
        problems.append("too long")
    return problems
