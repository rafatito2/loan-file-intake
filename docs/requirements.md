# Requirements and how each one is checked

Every test class names the requirement IDs it checks. Run `python -m unittest -v` to see them.

**Status:** Pass = built and checked by a passing test. Caveat = built, with the limit stated. Open = not built.

## Functional requirements

| ID | Requirement | Checked by | Status |
|---|---|---|---|
| FR-1 | Every WhatsApp document is registered without forwarding: message ID, chat, sender, time, file hash, pages. | `test_intake` | Caveat: WhatsApp is simulated; email and upload are not built |
| FR-2 | A file already in the case is marked duplicate. A document whose key fields cannot be read gets a retake flag. Neither is deleted. | `test_intake`, `test_extraction` | Pass |
| FR-3 | Each document gets a proposed type that the assistant can correct; both are kept. | `test_extraction` | Pass |
| FR-4 | Each extracted value carries its page and quote. A value whose quote is not on that page is rejected and logged, never shown. | `test_extraction` | Pass |
| FR-5 | A document is filed automatically only when its cédula matches exactly one open case. A name or phone match never files. | `test_filing`, `test_rules`, `test_testset` | Pass |
| FR-6 | Unfiled documents wait in the assistant's queue with the reason and a suggested case. Filing takes one logged action. | `test_filing`, `test_workbench` | Pass |
| FR-7 | Missing and expired documents are listed from the checklist for the loan type. | `test_checks` | Caveat: validity periods are placeholders |
| FR-8 | A different cédula is a conflict. A different name is only a variant. | `test_checks`, `test_rules` | Pass |
| FR-9 | Salaries are compared gross with gross and net with net; a difference above the margin is one conflict listing each value and source. | `test_checks`, `test_rules` | Pass |
| FR-10 | A CSS record with fewer months than required is incomplete, naming the months. | `test_checks`, `test_rules` | Pass |
| FR-11 | Open items produce a Spanish draft. The assistant edits and sends it. No amounts, approval, rejection or credit terms. | `test_followups`, `test_rules` | Caveat: the send goes to a simulator |
| FR-12 | The analyst decides each conflict separately with a reason, and enters capacity and the APC result. | `test_review` | Pass |
| FR-13 | No summary while anything is open; the refusal lists what remains. | `test_review` | Pass |
| FR-14 | One-page summary with a link from every figure to its source, with version, date and analyst. | `test_review` | Caveat: a web page printed from the browser |
| FR-15 | A late document or a manager question reopens the case as a new version; earlier versions do not change. | `test_review` | Pass |
| FR-16 | No action or field for a credit decision, an authenticity judgment, an exception, computed capacity, or sending without a person. | `test_hardening`, `test_base`, `test_workbench` | Pass |

## Non-functional and AI requirements

| ID | Requirement | Checked by | Status |
|---|---|---|---|
| NFR-1 | Registered within 10 s, filed or held within 2 min, summary under 30 s. | Timing printed by `intake.evaluate --cases` and `intake.demo` | Caveat: ten cases in one process, on text files |
| NFR-2 | Every value, flag and summary line points to a document, page and quote. | `test_review` (all 14 figures of the L-0412 summary) | Pass |
| NFR-3 | Privacy: storage only in the lender's workspace, retention deletion, no provider retention. | None | Open: synthetic data only |
| NFR-4 | Access by role and by case; every read is logged. | `test_base` | Caveat: no sign-in |
| NFR-5 | Every document, conflict, follow-up and case has exactly one status, with who set it and when. | `test_review` | Pass |
| NFR-6 | The summary fits one printed page in Spanish. | Printed summaries in `evidence/` | Caveat: not timed with the manager |
| NFR-7 | Name variants are never conflicts; every planted defect is raised and no others. | `test_checks`, `test_normal_path`, `test_testset` | Pass |
| NFR-8 | No filing on a guess, no message without a person, no conflict closed without a named analyst and a reason, no bulk closing. | `test_hardening`, `test_followups`, `test_review` | Pass |
| NFR-9 | Append-only audit log, exportable per case. | `test_base` | Pass |
| NFR-10 | A notification delivered twice creates one document; a failed document can be retried alone; work resumes after a restart. | `test_intake`, `test_filing`, `test_hardening` | Pass |
| AI-1 | One document per extraction call; the drafter receives only the first name and the open items; model and prompt versions recorded. | `test_extraction`, `test_followups` | Pass |
| AI-2 | The model may propose a type, extract values with quotes and draft. It has no tools. | `test_hardening` | Pass |
| AI-3 | Output that does not match the schema, or a draft that fails R-9, is rejected and logged. | `test_extraction`, `test_followups` | Pass |
| AI-4 | Six human points: document type, filing a held document, sending a follow-up, each conflict, capacity and APC, issuing the summary. | `test_review`, `test_filing`, `test_followups` | Pass |
| AI-5 | Each release runs ten or more synthetic cases with planted defects. | `test_testset`; `intake.evaluate --cases` | Caveat: ten cases pass; no sign-off by the manager |
| AI-6 | Prompts, model, checklists, margin and templates are versioned. | `test_base`; footer of every summary | Caveat: no sign-off step |

## Scenarios

| Scenario | Expected | Checked by |
|---|---|---|
| S0 Normal path | Six L-0413 documents filed by the software, nothing held, no flag, no follow-up. | `test_normal_path`, demo part 1 |
| S1 Defects | W3 duplicate; exactly five flags on L-0412. | `test_checks`, demo part 6 |
| S2 Wrong person | W6 held although chat and surname match. | `test_filing`, demo part 2 |
| S3 Unreadable cédula | W1 held with L-0412 suggested; filed in one action. | `test_filing`, demo parts 2 and 6 |
| S4 Follow-up | Draft lists the three items; nothing sent without the assistant. | `test_followups`, demo part 7 |
| S5 Salary conflict | One conflict with every value and source; the analyst records the HR call. | `test_review`, demo part 9 |
| S6 Late document | Version 2 issued; version 1 unchanged. | `test_review`, demo part 10 |
| S7 Model failure | Document marked "extraction failed"; retried alone. | `test_extraction`, demo parts 2 and 4 |
