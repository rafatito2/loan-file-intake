# Validation evidence

Validation is bottom-up: a unit test for every rule and component, scenario tests on two synthetic cases, one end-to-end demonstration that checks its own expected outcomes, a ten-case test set, and the same documents through a real model.

## Reproduce it

```bash
python -m unittest                                     # all tests
python -m intake.demo                                  # both cases end to end, stand-in model
python -m intake.evaluate                              # 16 documents through gateway and validator
python -m intake.evaluate --cases                      # the ten-case test set, end to end
python -m intake.evaluate --cases --model gemini --delay 6     # the same with the real model (needs a key)
```

Recorded output of each command is in [`evidence/`](../evidence).

| File | What it is |
|---|---|
| `unittest.txt` | Full `unittest -v` output. |
| `demo.txt` | The demonstration with the stand-in model: 38 of 38 expected outcomes. |
| `demo-gemini.txt` | The same demonstration with Gemini: 38 of 38. |
| `cases-fake.txt`, `cases-gemini.txt` | The ten-case test set, end to end, with each model. |
| `cases-gemini-retries.txt` | An earlier Gemini run of the same set in which five calls failed and the gateway retried them: 10 of 10, slowest document 58.7 s. |
| `evaluate-fake.txt`, `evaluate-gemini.txt` | Extraction of 16 documents against expected values. |
| `demo-output/` | The three issued summaries as HTML, with the original documents they link to. Each prints on one page from the browser. |

## Scenario results

| Scenario | What happened | Result |
|---|---|---|
| S0 Normal path | Six L-0413 documents filed by the software. Nothing held, no flag, no follow-up. Summary version 1 issued after the analyst entered capacity and APC. | Pass |
| S1 Defects | W3 marked duplicate. Exactly five flags: W1 retake, APC missing, CSS missing March and April, salary 1,400 against 850, W7 name variant. | Pass |
| S2 Wrong person | W6 held although it came from Ana's chat with her surname. Zero wrong-case filings. | Pass |
| S3 Unreadable cédula | W1 held with L-0412 suggested; filed by the assistant in one logged action. | Pass |
| S4 Follow-up | Draft lists the three open items. A planted bad draft (an amount and "aprobado") was rejected and regenerated. Nothing sent until the assistant's action. | Pass |
| S5 Salary conflict | One conflict with three values and sources; net 702 left out. The analyst recorded "verified by a call" with a reason. | Pass |
| S6 Late document | The complete CSS record reopened the case. Version 2 issued; version 1 is byte-identical. | Pass |
| S7 Model failure | A planted failure on W5: marked "extraction failed" after two retries, then retried alone and filed. | Pass |

Requirement by requirement: [requirements.md](requirements.md).

## The ten-case test set

Ten synthetic cases with planted defects, 62 documents, run end to end through the webhook, the pipeline, the checker and the drafter. The expected outcome of every case is in `samples/cases.json`.

| Measure | Stand-in model | Gemini |
|---|---|---|
| Cases that pass | 10 of 10 | 10 of 10 |
| Documents filed in the right case | 55 of 55 | 55 of 55 |
| Wrong-case filings | 0 | 0 |
| Held or marked duplicate as expected | 7 of 7 | 7 of 7 |
| Planted defects raised | 10 of 10 | 10 of 10 |
| Unexpected flags | 0 | 0 |
| Drafts passing R-9 | 5 of 5 | 5 of 5 |
| Slowest document, received to filed or held | under 0.01 s | 21.8 s, including a 6 s pause |

The set exposed two defects, both fixed with a test: a file sent again from a different chat was filed twice, and a draft used the wrong Spanish gender for a document.

## The real model

The stand-in model reads the synthetic text with fixed patterns, so it cannot be wrong in an interesting way. Gemini (`gemini-3.5-flash-lite`) was run behind the same gateway, schema check and quote check.

| Check | Result with Gemini |
|---|---|
| Document type proposed | 16 of 16 correct |
| Expected values found, each with a quote verified on its page | 60 of 60 |
| Values the validator rejected | 0 |
| Values nobody asked for | 2: the name on each APC authorization; both passed the quote check |
| W1, the cédula with the number unreadable | No number invented; the document was held |
| Follow-up draft for L-0412 | Passed R-9 on the first attempt |
| Whole demonstration | 38 of 38 outcomes; 20 model calls |
| Ten-case test set | 10 of 10; 66 model calls, all answered by `gemini-3.5-flash-lite` |

These are a few runs on clean samples. They show that the path and the checks work with a real model, not how often the model is right.

## Limits of this evidence

- **Text, not photos.** The samples are text files that stand for what is on each photo. Text recognition is not built; in production the lender's existing document platform reads the photos.
- **Simulated WhatsApp.** A script posts the notifications in the prototype's own format and sent messages go to an outbox table. The provider's real webhook format is not confirmed.
- **Planted defects only.** The ten cases were written by the same person who wrote the rules.
- **R-9 is a word list.** A paraphrase, or an amount written in words, passes it. The assistant reading every message before sending is the control.
- **No real users.** The lender's staff have not used the queue or read the summary.
- **No sign-in, encryption or retention.** The prototype must not hold real documents.
- **A known gap.** If a new salary value arrives after the analyst decided the conflict, the decided conflict is not reopened.
