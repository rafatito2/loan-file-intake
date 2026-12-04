# Design decisions

## Decisions that shape the system

| Decision | Reason |
|---|---|
| A document is filed only on an exact cédula match (R-4). Never on a name, a surname or the chat it came from. | The lender once had a pay stub filed into the wrong applicant's case because the surname matched. |
| The model only reads and drafts. Flags come from fixed rules in plain code. | Rules can be unit tested and give the same answer every time. |
| Every extracted value must quote text that is on the page (R-3), or it is dropped. | The credit team said the most useful thing is that each value takes them to where it came from. |
| A name written differently is shown as a variant, never raised as a conflict (R-6). | False alarms on names once made staff approve everything without looking. |
| No message leaves without the assistant's action. | A system that talks to applicants on its own could suggest an approval. |
| No field or action for a credit decision (FR-16). | The lender's condition for using it at all. |
| One process, layered modules, SQLite. No microservices. | One lender does not need nine separately deployed services. |

## Alternatives rejected

| Alternative | Why not |
|---|---|
| WhatsApp bot that talks to applicants | Unsupervised messages; could suggest approval. |
| Upload portal for applicants | Applicants already use WhatsApp. |
| Keep forwarding by hand and train staff | The forgotten step and the held documents remain. |
| Automated credit scoring | Out of bounds for the lender. |

## What changed while building

| Change | What the build showed | Decision and effect |
|---|---|---|
| D-1 | The utility bill (W7) has no cédula on it. The design expected it to be filed automatically. | Kept R-4 strict. W7 is held with the case suggested and the assistant files it in one action. |
| D-2 | W6 belongs to no case, so it stayed held and the gate could never open. | New action "set aside, with a reason". The document is kept, never filed. |
| D-3 | "Six required CSS months" did not say which six. | The six months before the document arrived. |
| D-4 | The samples are text, so glare and cropping cannot be measured on an image. | The retake flag is raised when a key field cannot be read. |
| D-5 | Drafting after every check would call the model on each arrival and leave stale drafts. | The follow-up is drafted when the assistant asks. A new draft replaces the unsent one. |
| D-6 | The assistant could type an amount into a draft that had passed R-9. | The edited text is checked again before it is saved or sent. |
| D-7 | A document still being processed, or an unanswered manager question, also makes a summary wrong. | The gate blocks on those too. An open missing or incomplete item needs a note. |
| D-8 | A generated PDF needs a rendering library. | The summary is a web page that prints on one sheet. |
| D-9 | Ignoring initials and married surnames made W7 an exact match. | Any name difference beyond case and accents is a variant. |
| D-10 | A review found that R-9 let "tu préstamo de 5000 balboas ya lo aprobamos" through: it caught amounts only with a currency sign or two decimals, and only eight exact words. | R-9 now refuses currency words and any number of three or more digits, and matches word stems. A year such as 2026 is refused too. |
| D-11 | In the ten-case set, the same file sent from two chats was filed twice. | A file already filed in the case its cédula points to is marked duplicate. |

## Rules that need a recorded decision before they change

R-4 (filing), R-6 (names), R-7 (salary), the statuses, and the blocked words of R-9. Add a row to the table above.
