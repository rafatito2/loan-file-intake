"""Deterministic stand-in for the language model (design report, Section 5.1). No network, no key.

It reads the page text with fixed patterns and answers in the I-3 JSON contract, quoting the line
each value came from. For a follow-up it writes the fixed message of Section 4.3 from the items. It cannot read what the patterns do not cover, so a glare-covered number
comes back missing, as a real model is told to do."""
import json
import re

from intake.rules import MONTHS

TYPE_MARKERS = [                      # first marker found decides the proposed type
    ("CEDULA DE IDENTIDAD PERSONAL", "cedula"),
    ("COMPROBANTE DE PAGO", "pay_stub"),
    ("CAJA DE SEGURO SOCIAL", "css_record"),
    ("A QUIEN CONCIERNE", "employment_letter"),
    ("AUTORIZACION APC", "apc_authorization"),
    ("CONTRALORIA", "contraloria_statement"),
    ("FACTURA DE", "utility_bill"),
]
MONTH = "|".join(MONTHS)
PATTERNS = [                          # (field, regex with one group for the value, kind)
    ("cedula", r"c[eé]dula[^\n]*?(\d{1,2}-\d{1,4}-\d{1,6})", "text"),
    ("name", r"(?:Nombre|Empleada|Empleado|Asegurada|Asegurado|Cliente|Solicitante):\s*"
             r"([^\n]+?)(?:\s{2,}|\n|$)", "text"),
    ("name", r"(?:señora|señor)\s+([^,\n]+),", "text"),
    ("gross_monthly_salary", r"bruto[^\n]*?B/\.\s*([\d,]+\.\d{2})", "amount"),
    ("net_salary", r"neto[^\n]*?B/\.\s*([\d,]+\.\d{2})", "amount"),
    ("issue_date", rf"(\d{{1,2}} de (?:{MONTH}) de \d{{4}})", "date"),
]
CSS_LINE = re.compile(rf"^({MONTH})\s+([\d,]+\.\d{{2}})\s*$", re.M | re.I)


def _line(text, pos):
    start = text.rfind("\n", 0, pos) + 1
    end = text.find("\n", pos)
    return text[start:end if end != -1 else len(text)].strip()


def _date(text):
    d, m, y = re.match(rf"(\d{{1,2}}) de ({MONTH}) de (\d{{4}})", text, re.I).groups()
    return f"{y}-{MONTHS.index(m.lower()) + 1:02d}-{int(d):02d}"


class FakeModel:
    name = "fake-model"
    version = "1"

    def complete(self, prompt, document, timeout):
        if "items" in document:
            return self.draft(document)
        pages = document["pages"]
        text = "\n".join(pages).upper()
        proposed = next((t for marker, t in TYPE_MARKERS if marker in text), "other")
        fields, seen, last = [], set(), None
        for n, page in enumerate(pages, start=1):
            for field, pattern, kind in PATTERNS:
                for m in re.finditer(pattern, page, re.I):
                    raw = m.group(1).strip()
                    value = (float(raw.replace(",", "")) if kind == "amount"
                             else _date(raw) if kind == "date" else raw)
                    if (field, str(value)) in seen:
                        continue
                    seen.add((field, str(value)))
                    fields.append({"field": field, "value": value, "page": n,
                                   "quote": _line(page, m.start(1))})
            if proposed == "css_record":
                for m in CSS_LINE.finditer(page):
                    fields.append({"field": "css_month", "value": m.group(1).lower(), "page": n,
                                   "quote": m.group(0).strip()})
                    last = (float(m.group(2).replace(",", "")), n, m.group(0).strip())
        if last:
            amount, n, quote = last          # the latest month stands for the record's gross salary
            fields.append({"field": "gross_monthly_salary", "value": amount, "page": n, "quote": quote})
        return json.dumps({"document_id": document["document_id"], "proposed_type": proposed,
                           "fields": fields}, ensure_ascii=False)

    def draft(self, request):
        """The follow-up of Section 4.3: greeting, one numbered line per open item, closing."""
        lines = [f"{n}) {i['ask']}" + (f" ({i['reason']})" if i.get("reason") else "")
                 for n, i in enumerate(request["items"], start=1)]
        return (f"Hola {request['first_name']}, gracias por enviar tus documentos. "
                "Para completar tu expediente nos falta:\n" + ";\n".join(lines) + ".\n"
                "Puedes enviarlos por este mismo chat.")
