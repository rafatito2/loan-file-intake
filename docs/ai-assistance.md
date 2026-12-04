# AI assistance record

Two different uses of AI are recorded here: the model inside the prototype, and the coding assistant used to build it.

## The model inside the prototype

| | |
|---|---|
| What it does | Proposes a document type, extracts values with page and quote, drafts a Spanish follow-up. |
| What it cannot do | File a document, raise or close a flag, compute capacity, judge authenticity, approve, send, or use tools. |
| Where it is called | Only in `intake/gateway.py`: one document or one item list per call, 60 s timeout, two retries, model and prompt versions logged. |
| How its output is checked | Schema check and quote check R-3 (`validator.py`); draft check R-9 (`rules.py`). A failure is rejected and logged, never shown. |
| Models | `fake_model.py`, a deterministic stand-in used by every test; `gemini_model.py`, optional, `gemini-3.5-flash-lite`. |
| Result with the real model | Ten of ten synthetic cases (`evidence/cases-gemini.txt`); 16 of 16 documents, 60 of 60 expected values, 0 values rejected (`evidence/evaluate-gemini.txt`). Single runs on clean synthetic text. |

## The coding assistant

Claude Code (Anthropic) was used to build the prototype in November and December 2026.

**What it did.** Wrote most of the code and the tests for each increment from the interface contracts, the rules and the scenarios in the design report; proposed the changes listed in [design-decisions.md](design-decisions.md) and the workbench pages; ran the tests, the demonstration and the real-model evaluation; reviewed the finished build, which found the draft check R-9 too weak, and tightened it (D-10); drafted the documentation.

**What the author did.** Chose the problem and interviewed the lender's credit team; decided the requirements and the rules from candidates the assistant proposed; set what the assistant could not change (see [CONTRIBUTING.md](../CONTRIBUTING.md)); kept the scope planned in the design (increments 0 to 7) and approved what the assistant proposed to add, a real model behind the gateway and the workbench pages; reviewed the result.

**Rejected or revised.**

- Its first name rule ignored initials and married surnames, which hid the W7 name variant. The rule was changed (D-9).
- Its design filed the utility bill automatically. The build showed the bill has no cédula, so the filing rule stayed strict and the assistant files it (D-1).
- Five defects in its earlier code were found by later tests and a final review, and fixed (see [CHANGELOG.md](../CHANGELOG.md)).

**Limitations.** The assistant wrote both the code and most of the tests, so a shared misunderstanding could pass unnoticed. The scenarios were fixed before the code to limit that. The real model was checked on clean text documents only.
