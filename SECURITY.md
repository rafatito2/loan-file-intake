# Security and data

This is a course prototype. It is not ready for real applicant documents.

## Data

- Every document, name, cédula number and phone number in this repository is synthetic.
- Do not add real documents, real people or real phone numbers to an issue, a pull request, a test or a sample folder.
- The database file (`*.sqlite3`), the `out/` folder and `.env` are ignored by git.

## Keys

- The optional real model reads its key from `.env`. Copy `.env.example` and fill it in. Never commit `.env`.
- The webhook secret in the code is a development value. A deployment must set its own.

## What the prototype does not protect yet

- The caller is named by the `X-User` header. There is no sign-in.
- Documents are stored unencrypted in a local SQLite file.
- There is no retention deletion.

These are listed as open requirements (NFR-3 and sign-in) in [docs/requirements.md](docs/requirements.md).

## Reporting a problem

Open a GitHub issue. If the report would expose personal data, describe the problem without the data.
