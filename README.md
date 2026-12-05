# Loan File Intake from WhatsApp

[![tests](https://github.com/rafatito2/loan-file-intake/actions/workflows/tests.yml/badge.svg)](https://github.com/rafatito2/loan-file-intake/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)

A payroll-deduction lender in Panama receives loan application documents as WhatsApp photos over several days. Today a credit assistant forwards each photo by hand: documents get forgotten, about one in ten cannot be filed automatically, and one pay stub was filed into the wrong applicant's case.

This prototype receives the documents directly, files a document only when its cédula (national ID) number matches an open case, holds the rest for the assistant with the reason, checks the file with fixed rules, drafts the follow-up message, and produces a one-page summary for the manager.

![The system at a glance: seven steps, a model in two of them, people at every decision](docs/assets/overview.svg)

**The model only reads and drafts. Fixed rules file and flag. People make every decision.**

| What the prototype shows | Evidence |
|---|---|
| The automated tests pass | 206 of 206, `python -m unittest` |
| The end-to-end run does what the scenarios expect | 38 of 38 expected outcomes, `python -m intake.demo` |
| Ten synthetic cases, 62 documents: every planted defect raised and nothing else | 10 of 10 cases, 0 wrong-case filings, `python -m intake.evaluate --cases` |
| No message sent without a person | 0 |
| A real model works behind the same checks | Gemini: the same ten cases pass; 60 of 60 expected values on 16 documents, each with a verified quote |
| Not built | A real WhatsApp connection (it is simulated), reading real photos (the samples are text), email and upload intake, sign-in, retention |

All data is synthetic. No real message is sent. Final Project for CEN 4010, Principles of Software Engineering (FAU, Fall 2026).

## Quick start

Python 3.11 or later, on Linux, macOS or Windows (each push is tested on all three). On Windows type `python` for `python3` and `.venv\Scripts\python` for `.venv/bin/python`. The demonstration needs no packages, no key and no network:

```bash
git clone https://github.com/rafatito2/loan-file-intake.git
cd loan-file-intake
python3 -m intake.demo
```

It runs both sample cases end to end and checks every expected outcome. Part of the real output:

```text
== 2. Exceptions: L-0412, Ana Rodríguez, W1 to W7 over three days ==
  W1 D-0007 cedula             HELD: cedula unreadable (suggested: L-0412)
  W2 D-0008 pay_stub           filed in L-0412
  W3 D-0009 -                  DUPLICATE of D-0008, not extracted
  W6 D-0012 pay_stub           HELD: cedula matches no open case (suggested: L-0412)
  [ok] W6 held although it came from Ana's chat and has her surname (S2)
  [ok] zero wrong-case filings
...
38 expected outcomes met, 0 not met.
```

To click through it in a browser:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m intake.serve
```

Open http://127.0.0.1:8000, pick a person, and follow the five steps the command prints. The database is temporary and both cases are already received.

## What it looks like

The assistant's queue. Each held document says why it waits. The suggested case is only a suggestion.

![Held documents with the reason each one waits](docs/screenshots/02-assistant-queue.png)

The case page after the assistant files the held documents: the five planted problems, each value with its source.

![The five flags of case L-0412 with values and sources](docs/screenshots/03-case-five-flags.png)

The summary the manager reads. Every figure links to the document, page and quote it came from.

![One-page summary in Spanish](docs/screenshots/07-summary-v1.png)

More screens are in [docs/screenshots](docs/screenshots).

## How it works

| Step | What happens | Who or what decides |
|---|---|---|
| 1 Register | Every file is stored with its hash, sender and time. A repeated file is marked duplicate. | Code |
| 2 Read | The model proposes a document type and extracts values, each with the page and the text it came from. | Model, through one gateway |
| 3 Verify | A value is kept only if its quote is on that page. Anything else is rejected and logged. | Rule R-3 |
| 4 File or hold | Filed only when the cédula matches exactly one open case. Never on a name or a phone number. | Rule R-4, then the assistant for held documents |
| 5 Check file | Missing and expired documents, salary conflicts (gross with gross), missing CSS months, name variants. | Rules R-5 to R-8 |
| 6 Draft | A Spanish message asking for what is missing. No amounts, no approval words. | Model, checked by rule R-9; the assistant edits and sends |
| 7 Summary | One page for the manager. Refused while anything is open. A late document opens version 2. | Rule R-10; the analyst decides each conflict and enters capacity and the APC result |

There is no field, status or action for approving or rejecting a credit. A test checks that.

Details: [docs/architecture.md](docs/architecture.md).

## Sample cases

| Case | Documents | What it shows |
|---|---|---|
| L-0413, Rosa Castillo | `samples/l0413/` N1 to N6, all correct | Normal path: all filed by the software, no hold, no flag, no follow-up |
| L-0412, Ana Rodríguez | `samples/l0412/` W1 to W7, with seven planted problems; X2 to X4 arrive later | Exceptions: unreadable cédula, duplicate, another person's pay stub, salary conflict, missing CSS months, name variant, missing APC authorization, model failure, late document |
| L-0414 to L-0421 | `samples/l0414/` to `samples/l0421/`; expected outcomes in `samples/cases.json` | The rest of the ten-case test set: an expired letter, salaries inside the margin, a net-only conflict, a public-sector checklist, a document sent to the wrong chat, a duplicate from another chat, another person's cédula filed by hand, a CSS record with none of the required months |

The samples are text files that stand for what is on each photo. Every name, cédula and phone number is invented.

## Configuration

Nothing needs to be set to run the demonstration or the tests.

| Variable | Default | Purpose |
|---|---|---|
| `INTAKE_MODEL` | `fake` | `fake` is the deterministic stand-in. `gemini` calls `gemini-3.5-flash-lite`, and `gemini-2.5-flash-lite` when the first is busy; the audit log records which one answered. |
| `GEMINI_API_KEY` | none | Only for `INTAKE_MODEL=gemini`. Put it in `.env` (copy `.env.example`). |
| `INTAKE_DB` | `intake.sqlite3` | Database file for the server. |
| `INTAKE_WEBHOOK_SECRET` | `dev-secret` | Signs the webhook notifications. |
| `INTAKE_TODAY` | today | Date used for validity periods, `YYYY-MM-DD`. The samples are dated May 2026. |

To use the real model:

```bash
.venv/bin/pip install -r requirements-model.txt
cp .env.example .env        # then put your key in .env
.venv/bin/python -m intake.demo --model gemini --delay 6
```

Only synthetic text is sent to the model provider.

## Run the server by hand

```bash
INTAKE_TODAY=2026-05-14 .venv/bin/uvicorn intake.app:create_app --factory    # port 8000, data in intake.sqlite3
.venv/bin/python -m intake.simulator                    # in another terminal: posts W1 to W7
.venv/bin/python -m intake.simulator --only W2          # replay: no new document
```

The API names the caller in the `X-User` header. The synthetic users are in `intake/seed.py`.

```bash
curl -H "X-User: asst-maria" localhost:8000/queue                    # W1, W6, W7 held, with reasons
curl -H "X-User: asst-pedro" localhost:8000/cases/L-0412             # refused: not on the case
curl -X POST -H "X-User: asst-maria" "localhost:8000/documents/D-0001/file?case_id=L-0412"
curl -H "X-User: anl-jorge" localhost:8000/cases/L-0412/flags
```

## Test and evaluate

```bash
.venv/bin/python -m unittest                  # 206 tests
python3 -m unittest                           # without FastAPI: the HTTP tests are skipped
python3 -m intake.demo                        # 38 expected outcomes, exits non-zero if one is not met
python3 -m intake.evaluate                    # 16 documents through gateway, schema check and quote check
python3 -m intake.evaluate --cases            # the ten-case test set, end to end
.venv/bin/python -m intake.evaluate --cases --model gemini --delay 6
```

The ten-case test set with the real model (`evidence/cases-gemini.txt`):

```text
Model calls, from the audit log: gemini gemini-3.5-flash-lite: 66 answered
Cases: 10 of 10 pass. Documents: 62. Filed in the right case: 55 of 55. Wrong-case filings: 0. Held or marked duplicate as expected: 7 of 7. Planted defects raised: 10 of 10. Unexpected flags: 0. Drafts passing R-9: 5 of 5.
```

Each test class names the requirement IDs it checks. The table of every requirement, its test and its status is in [docs/requirements.md](docs/requirements.md). Recorded runs and the issued summaries are in [`evidence/`](evidence).

## Known limitations

- **Text, not photos.** Text recognition is not built. Glare is simulated by a document whose number is missing. In production the lender's existing document platform reads the photos and this pipeline starts from its text.
- **Planted defects only.** The ten cases were written by the same person who wrote the rules. They cannot show what real documents will do.
- **No sign-in.** The workbench asks who you are; the API trusts the `X-User` header.
- **No encryption and no retention deletion.** Do not load real documents.
- **WhatsApp is simulated.** A script posts the notifications in the prototype's own format, and sent messages go to an outbox table. The provider's real webhook format is not confirmed.
- **Email and upload intake** are in the design and are not built.
- **The draft check R-9 is a word list.** A paraphrase, or an amount written in words, passes it. The assistant reading every message before sending is the control.
- A new salary value that arrives after the analyst decided the conflict does not reopen it.

## Repository layout

```text
intake/            the application, one module per component (see docs/architecture.md)
tests/             unittest tests; each class names the requirement IDs it checks
samples/           synthetic documents for the ten cases (L-0412 to L-0421) and their expected outcomes
evidence/          recorded test, demonstration and evaluation runs; issued summaries
docs/              architecture, requirements, validation, design decisions, AI record, screenshots
```

## Documentation

- [Architecture](docs/architecture.md): components, data, interfaces, rules, statuses
- [Requirements](docs/requirements.md): every requirement, how it is checked, and its status
- [Validation evidence](docs/validation.md): scenarios, the real-model run, and the limits of the evidence
- [Design decisions](docs/design-decisions.md): what was chosen, what was rejected, what changed while building
- [AI assistance record](docs/ai-assistance.md): the model inside the prototype and the coding assistant used to build it
- [Changelog](CHANGELOG.md), [Contributing](CONTRIBUTING.md), [Security and data](SECURITY.md)

## License

[MIT](LICENSE)
