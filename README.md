# Loan File Intake from WhatsApp

Final Project for CEN 4010 (Principles of Software Engineering, FAU, Fall 2026).

A payroll-deduction lender in Panama receives loan application documents as WhatsApp photos over several days. Today a credit assistant forwards each photo by hand. This system receives the documents directly, files a document only when its cédula (national ID) number matches an open case, holds the rest for the assistant, checks the file against fixed rules, and drafts the follow-up message for the assistant to approve.

The AI model only extracts data and drafts text. Flags come from deterministic rules. No real message is sent and all example data is synthetic.

## Status

Design is complete (Solution Design Report, Assignment 2). The build follows the increments in Section 8 of that report.

| Increment | Builds | Status |
| --- | --- | --- |
| Early spike | Rules R-4, R-6, R-7, R-8, R-9 as plain functions | Done, 13 tests |
| 0 Base | Roles, cases, audit log, configuration, access check | Done, 14 tests: outside user refused and logged, audit edit refused |
| 1 Intake | Webhook and simulator, registration, duplicates | Done, 18 tests: seven L-0412 records, W3 duplicate, replay gives one document. The retake flag (FR-2) needs extraction and moves to increment 2 |
| 2 Extraction | Model gateway, extraction, validator | Next |
| 3 Filing | Case resolver and held queue | Not started |
| 4 File checks | Rules R-5 to R-8 | Not started |
| 5 Follow-ups | Drafter, R-9, assistant workbench, send simulator | Not started |
| 6 Review and summary | Analyst review, gate, summary, versions | Not started |
| 7 Hardening | Ten synthetic cases, timing, restart test | Not started |

## Run

Python 3.10 or later. The core needs no packages:

```bash
python3 -m unittest -v          # 45 tests; the 3 HTTP tests are skipped without FastAPI
```

With the server packages:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest -v                       # all 45 tests
.venv/bin/uvicorn intake.app:create_app --factory     # server on port 8000, data in intake.sqlite3
.venv/bin/python -m intake.simulator                  # in another terminal: posts W1 to W7
.venv/bin/python -m intake.simulator --only W2        # replay: no new document
curl -H "X-User: asst-pedro" localhost:8000/cases/L-0412   # refused, not on the case
```

The caller is named in the `X-User` header until the workbench has sign-in. Synthetic users are in `intake/seed.py`.

## Layout

- `intake/db.py`: SQLite tables. Triggers make the audit log, configuration history and original files read-only.
- `intake/access.py`: role and case check, called first by every operation. Refusals are logged.
- `intake/audit.py`, `intake/config.py`, `intake/cases.py`: audit log, versioned settings, cases.
- `intake/registry.py`: registers each file (hash, pages, sender, time) and marks duplicates.
- `intake/webhook.py`: signed webhook (I-1). `intake/simulator.py` posts the L-0412 notifications in place of the WhatsApp provider.
- `intake/app.py`: FastAPI endpoints over the core modules.
- `intake/rules.py`: the deterministic rules from the early spike.
- `samples/l0412/`: synthetic documents W1 to W7 (W3 is W2 sent again).
- `tests/`: unittest tests; each class names the requirement IDs it checks.
