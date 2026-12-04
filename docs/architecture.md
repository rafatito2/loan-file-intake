# Architecture

## At a glance

![A photo moves through seven steps. A model is called in two of them. People make every decision.](assets/overview.svg)

- **The model only reads and drafts.** It is called in two places, both through `intake/gateway.py`.
- **Fixed rules file and flag.** Plain Python, unit tested, same answer every time.
- **People decide.** Filing a held document, sending a message, deciding a conflict, entering capacity and the APC result, and issuing the summary each need a named person.

## Modules

Everything runs in one Python process. Each component of the design is one module in `intake/`.

```mermaid
flowchart LR
    WA([WhatsApp notification<br/>simulator]) --> webhook[webhook.py<br/>signature check]
    webhook --> registry[registry.py<br/>register, duplicates]
    registry --> pipeline[pipeline.py<br/>one document at a time]
    pipeline --> extraction[extraction.py<br/>type and values]
    extraction <--> gateway[gateway.py<br/>only route to the model]
    gateway <--> model[(fake_model.py<br/>or gemini_model.py)]
    extraction --> validator[validator.py<br/>schema and quote check]
    validator --> resolver[resolver.py<br/>file or hold]
    resolver --> checker[checker.py + rules.py<br/>flags]
    checker -. open items .-> followups[followups.py<br/>draft, edit, send]
    followups <--> gateway
    checker --> review[review.py<br/>decisions, gate]
    review --> summary[summary.py<br/>one page, versions]
    workbench[workbench.py<br/>pages for people] --> resolver
    workbench --> followups
    workbench --> review
    workbench --> summary
```

| Component | Module | Responsibility | May not |
|---|---|---|---|
| 1 Intake and Quality | `webhook.py`, `registry.py` | Register each file with hash, sender and time; mark duplicates. | Delete a file. |
| 2 Classify and Extract | `extraction.py` | Propose a type; extract values with page and quote. | Call the model except through the gateway. |
| 3 Validator | `validator.py` | Check the schema and that each quote is on its page. | Change a value to make it pass. |
| 4 Case Resolver | `resolver.py` | File on an exact cédula match; otherwise hold with the reason. | File on a name or a phone. |
| 5 File Checker | `checker.py`, `rules.py` | Rules R-5 to R-8. | Reopen a flag a person decided. |
| 6 Follow-up Drafter | `followups.py` | Turn open items into a Spanish message; check it with R-9. | Send, or see documents. |
| 7 Assistant Workbench | `workbench.py` | Held documents, type corrections, follow-ups. | Send without the assistant's action. |
| 8 Analyst Review | `review.py` | Conflict decisions, capacity and APC entry, the gate. | Close conflicts in bulk. |
| 9 Summary Composer | `summary.py` | One-page summary after the gate; versions. | Include unreviewed values. |
| Orchestrator | `pipeline.py` | Run each document through extraction, filing and checks; resume after a restart. | |
| Model Gateway | `gateway.py` | One document or one item list per call; timeout, retries, versions logged. | Give the model tools. |
| Stores and controls | `db.py`, `access.py`, `audit.py`, `config.py`, `cases.py` | SQLite tables; role and case check; append-only audit log; versioned settings. | |

The detailed design diagram, with stores, people and outside systems:

![Solution architecture](assets/solution-architecture.svg)

## Data

SQLite, one file. Tables: `users`, `cases`, `documents`, `blobs` (original files), `extracted_values`, `flags`, `followups`, `outbox`, `analyst_entries`, `questions`, `summaries`, `config`, `audit_log`.

Database triggers refuse any update or delete on `audit_log`, `config`, `blobs`, `outbox` and `summaries`. An original file, a setting version, a sent message and an issued summary can never change.

## Interfaces

Every interface checks the caller's role and case first.

| ID | From, to | Carries | Errors and guarantees |
|---|---|---|---|
| I-1 | WhatsApp provider to Intake | message ID, chat, phone, file, time; signed | Bad signature refused; a repeated message ID is not registered again. |
| I-2 | Intake to Extract | document ID | In process; processing a document twice has no extra effect. |
| I-3 | Extract and Drafter to the model, via the gateway | one document, or first name and item list | 60 s, two retries, then "extraction failed". |
| I-4, I-5 | Extract to Validator to Resolver | raw JSON; valid cédula | Each value passes or is rejected with a reason; the document is filed or held. |
| I-6 | Case store to File Checker | case ID | Recomputes all flags; same result if run twice. |
| I-7 | Assistant to Drafter | first name, item list | A draft failing R-9 is regenerated once, then left to the assistant. |
| I-8 | Assistant to WhatsApp provider | final text | Only to the case's own chat. Simulated: writes to `outbox`. |
| I-9 | Analyst to case store | one flag, decision, reason; capacity; APC | Refused if the case changed meanwhile. |
| I-10 | Analyst to Summary Composer | case ID | Refused with the list of what remains. |
| I-11 | Every component to the audit log | user, action, target, before, after | Same transaction: if the audit write fails, the action fails. |

The model must answer extraction in exactly this shape:

```json
{
  "document_id": "W5",
  "proposed_type": "employment_letter",
  "fields": [
    { "field": "cedula", "value": "8-888-4412", "page": 1,
      "quote": "cédula de identidad personal No. 8-888-4412" },
    { "field": "gross_monthly_salary", "value": 1400.00, "page": 1,
      "quote": "un salario mensual bruto de B/. 1,400.00" }
  ]
}
```

## Rules

| Rule | Logic |
|---|---|
| R-1 Duplicate | Same file hash as a document already received in the same chat, or already filed in the same case: duplicate. |
| R-2 Retake | A key field (cédula number, salary) cannot be read: retake flag, added to the next follow-up. |
| R-3 Quote check | A value passes only if its quote is on the stated page and contains the value. |
| R-4 Filing | Normalized cédula matches exactly one open case: file. Otherwise hold, suggesting the chat's case if it has exactly one. |
| R-5 Documents | Filed types against the checklist for the loan type: missing and expired. |
| R-6 Identity | Different cédula: conflict. Names equal after ignoring case and accents: match; any other difference: variant. |
| R-7 Salary | Gross with gross, net with net; above the margin (10 percent): one conflict listing every value. |
| R-8 CSS months | Fewer months than required: incomplete, naming them. |
| R-9 Draft check | Names every open item; no amounts (currency signs or words, any number of three or more digits); no blocked words (forms of approve, reject, deny; rate, interest, installment; in Spanish and English); under 600 characters. |
| R-10 Gate | No summary while a document is held or unprocessed, an open item has no note, a conflict is undecided, a manager question is unanswered, or capacity or APC is missing. |
| R-11 Versions | A document filed after the summary, or a manager question, creates the next version; the earlier one is read-only. |

## Statuses

Amber statuses can be set only by a named person.

![Status lifecycles for documents, conflicts, follow-ups and cases](assets/status-lifecycles.svg)

The build added three statuses: `extraction_failed` for a document the model could not read, `set_aside` for a held document that belongs to no case, and `draft_failed` for a follow-up whose two drafts both failed R-9.
