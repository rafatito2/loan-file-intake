# Changelog

The prototype was built in increments. Each one had to pass its tests, and all earlier tests, before the next started.

## Increment 7, December 2026
- Normal-path case L-0413: six correct documents, no hold, no flag.
- Tests that no credit decision exists anywhere, that an untouched case does not change, and that review state survives a restart.
- `python -m intake.demo`: both cases end to end, checking 38 expected outcomes.
- Optional real model (Gemini) behind the gateway, and `python -m intake.evaluate`.
- Workbench pages for the assistant, the analyst and the manager; `python -m intake.serve`.
- Ten-case test set: eight more synthetic cases with planted defects and `python -m intake.evaluate --cases`.
- Draft check R-9 tightened after a review: currency words, any number of three or more digits, word stems.
- Fixed: the same file sent from two chats was filed twice; a draft used the wrong Spanish gender for a document.
- Fixed after a final review: a quoted issue date that was not a date passed the validator and stopped the file checks of its case. The validator now rejects it, and any amount that is not positive.
- The demonstration writes every document its summaries link to; the summary keeps each date on one line.
- The tests, the demonstration and the ten-case set also run on Windows and macOS at every push. Two tests that failed only on Windows were fixed.

## Increment 6, review and summary, December 2026
- The analyst decides each conflict with a reason and enters capacity and the APC result.
- Gate R-10: no summary while anything is open; the refusal lists what remains.
- One-page summary in Spanish with a source for every figure; versions (R-11).
- Fixed: a retried document stayed at "extracted" instead of continuing to filing.

## Increment 5, follow-ups, December 2026
- Spanish follow-up drafted from the open items; draft check R-9; edit, send and discard by the case's assistant; send simulator.

## Increment 4, file checks, November 2026
- Rules R-5 to R-8: missing and expired documents, identity, salary, CSS months.
- Fixed: a duplicate was not recognized once the first copy had moved past "registered".

## Increment 3, filing, November 2026
- Case resolver (R-4): file only on an exact cédula match; held queue with reasons and a suggested case.

## Increment 2, extraction, November 2026
- Model gateway, stand-in model, extraction with page and quote, validator (R-3), retake flag (R-2).

## Increment 1, intake, November 2026
- Signed webhook, simulator, registration with SHA-256 hash, duplicates (R-1).

## Increment 0, base, November 2026
- Roles and case access, append-only audit log, versioned settings, SQLite schema.

## Early spike, October 2026
- Rules R-4, R-6, R-7, R-8, R-9 as plain functions with 13 tests. Written for the design report and committed here on November 14.
