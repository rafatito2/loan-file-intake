# Contributing

This is a course prototype, but it is built so another developer can pick it up. Read [docs/architecture.md](docs/architecture.md) first.

## Set up

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest          # every test must pass before you change anything
.venv/bin/python -m intake.demo       # 38 expected outcomes met
```

## Rules for a change

1. **One requirement, one test.** Every test class names the requirement IDs it checks (see [docs/requirements.md](docs/requirements.md)). A change to behavior comes with a test that fails before it and passes after it.
2. **Do not weaken a test to make it pass.** If a test is wrong, say why in the commit message.
3. **The model never decides.** It proposes a type, extracts values with quotes, and drafts a message. Filing, flags, the gate and every status a person sets stay in plain code. Do not give the model tools.
4. **One route to the model.** All model calls go through `intake/gateway.py`. No other module may make a network call, except the simulator.
5. **No credit decision.** No field, status, endpoint or action for approving, rejecting, judging authenticity, granting an exception or computing capacity. `tests/test_hardening.py` checks this.
6. **Access check first, audit in the same transaction.** Every operation calls `access.require` before it reads or writes, and writes its audit entry in the same transaction as the change.
7. **Synthetic data only.** See [SECURITY.md](SECURITY.md).

These rules need a recorded decision in [docs/design-decisions.md](docs/design-decisions.md) before they change: R-4 (filing), R-6 (names), R-7 (salary), the statuses, and the blocked words of R-9.

## Style

- The core uses only the Python standard library. New dependencies go in `requirements.txt` only if the server needs them.
- Small modules, one responsibility each, matching the components in the architecture.
- Commit messages say what was added and which requirement it serves, for example `Add file checker for rules R-5 to R-8 with 14 tests (Increment 4, FR-7 to FR-10, NFR-7)`.

## Using an AI coding assistant

Allowed, with the same rules as above. Review what it writes, run the tests, and record material help in [docs/ai-assistance.md](docs/ai-assistance.md).
