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
| 1 Intake | Webhook and simulator, registration, duplicates | Done, 19 tests: seven L-0412 records, W3 duplicate, replay gives one document |
| 2 Extraction | Model gateway, extraction, validator, retake flag | Done with the fake model, 22 tests: every quote on its page, bad output rejected and logged, S7 (timeout or no quotes gives "extraction failed"), W1 flagged "number unreadable". The real model is not connected yet |
| 3 Filing | Case resolver and held queue | Done, 17 tests: S2 (W6 held although it came from Ana's chat), S3 (W1 held with L-0412 suggested, filed in one logged action) |
| 4 File checks | Rules R-5 to R-8 | Done, 14 tests: S1 raises exactly five flags (W1 retake, APC missing, W4 missing March and April, 1,400 against 850, W7 name variant); an old letter shows as expired |
| 5 Follow-ups | Drafter, R-9, assistant workbench, send simulator | Next |
| 6 Review and summary | Analyst review, gate, summary, versions | Not started |
| 7 Hardening | Ten synthetic cases, timing, restart test | Not started |

## Run

Python 3.10 or later. The core needs no packages:

```bash
python3 -m unittest -v          # 99 tests; the 4 HTTP tests are skipped without FastAPI
```

With the server packages:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest -v                       # all 99 tests
.venv/bin/uvicorn intake.app:create_app --factory     # server on port 8000, data in intake.sqlite3
.venv/bin/python -m intake.simulator                  # in another terminal: posts W1 to W7
.venv/bin/python -m intake.simulator --only W2        # replay: no new document
curl -H "X-User: asst-pedro" localhost:8000/cases/L-0412   # refused, not on the case
```

Each document is extracted, filed or held, and its case checked as soon as it arrives. Then, as the assistant and the analyst:

```bash
curl -H "X-User: asst-maria" localhost:8000/queue                         # W1, W6, W7 held, with reasons
curl -X POST -H "X-User: asst-maria" "localhost:8000/documents/D-0001/file?case_id=L-0412"   # file W1
curl -X POST -H "X-User: asst-maria" "localhost:8000/documents/D-0007/file?case_id=L-0412"   # file W7
curl -H "X-User: anl-jorge" localhost:8000/cases/L-0412/flags             # the S1 flags
```

The caller is named in the `X-User` header until the workbench has sign-in. Synthetic users are in `intake/seed.py`. A database made by an older build is refused; delete `intake.sqlite3` and start again.

No real model is called. `intake/fake_model.py` reads the synthetic text with fixed patterns and answers in the JSON contract of Section 7.4, so every run gives the same result.

## Layout

- `intake/db.py`: SQLite tables. Triggers make the audit log, configuration history and original files read-only.
- `intake/access.py`: role and case check, called first by every operation. Refusals are logged.
- `intake/audit.py`, `intake/config.py`, `intake/cases.py`: audit log, versioned settings, cases.
- `intake/registry.py`: registers each file (hash, pages, sender, time) and marks duplicates.
- `intake/webhook.py`: signed webhook (I-1). `intake/simulator.py` posts the L-0412 notifications in place of the WhatsApp provider.
- `intake/app.py`: FastAPI endpoints over the core modules.
- `intake/gateway.py`: the only route to the model. One document per call, 60 s, two retries, model and prompt versions logged.
- `intake/fake_model.py`: deterministic stand-in for the model.
- `intake/validator.py`: output schema check and the quote check R-3.
- `intake/extraction.py`: proposed type, values with page and quote, retake flag (R-2), type correction.
- `intake/resolver.py`: files on an exact cédula match (R-4); held queue; filing by the assistant.
- `intake/checker.py`: rules R-5 to R-8 on a case. Recomputes all flags; never reopens one a person decided.
- `intake/pipeline.py`: runs each document through extraction, filing and checks; resumes after a restart.
- `intake/rules.py`: the deterministic rules from the early spike.
- `samples/l0412/`: synthetic documents W1 to W7 (W3 is W2 sent again), plus X1 (an old employment letter) and X2 (the APC authorization) for the tests.
- `tests/`: unittest tests; each class names the requirement IDs it checks.
