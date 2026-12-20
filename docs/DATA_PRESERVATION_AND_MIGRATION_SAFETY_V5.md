# v5 — Data preservation and migration safety report

## What the v5 migration does (`database._application_cycles_migration`)

Runs automatically inside `init_db()` at start-up, or with `python database.py`. It is idempotent (tested by running it twice) and **additive only**:

| Change | Type |
|---|---|
| `application_cycles`, `application_cycle_exceptions`, `application_cycle_history` | new tables (`CREATE TABLE IF NOT EXISTS`) |
| Seed: January 2027 cycle (closes 2026-12-31, disbursement January 2027) and June 2027 cycle (opens 2027-06-01; closing and disbursement left empty) | `INSERT OR IGNORE` — never overwrites later administrator edits |
| `student_applications.cycle_id`, `.verification_status` (default `Not Started`), `.verification_note` | new columns, added only if missing |
| `idx_student_apps_cycle` | new index |
| Backfill `cycle_id` for applications submitted on or after 2026-11-01 into the cycle whose window contains the submission date | `UPDATE … WHERE cycle_id IS NULL` only |

Reference SQL: `migrations/20261125c_application_cycles.sql`.

## What is never touched

- No `DROP`, `DELETE`, table rebuild, reset or recreate anywhere in the migration.
- Applicants, users, applications (including every stored answer in `data_json` — retired answers such as "Institution Not Listed" or earlier programme choices stay in place and remain visible to staff), uploaded documents and files, universities, funding providers, funding programmes, pools, contributions, allocations, bank and mobile-money records (still encrypted), disbursements, disbursement history, audit logs and administrator accounts.
- `application_funding_choices` rows from earlier releases are kept and shown to staff as "Programmes noted before v5 (kept on record)"; applicants simply can no longer add new ones.
- The legacy `funding_cycles` table and the `/admin/cycles` page are unchanged.
- Uploaded documents that are no longer required (for example a national ID, now optional, or a visa when the applicant later answers "not required") remain stored, downloadable by the applicant and visible to staff.

## Decisions taken to avoid inventing data

- Applications submitted **before 1 November 2026** are not assigned to a cycle by guesswork (that date is when the earlier release's own "2027 Cycle 1", funded from January, opened). They appear under the "Not yet associated" filter, and a Manager/Admin can associate each one with a cycle, giving a reason (audit-logged).
- The June cycle's closing date and disbursement period are not invented; the public notice says "closing date to be announced" until an administrator sets them.
- Existing funding decisions are not changed. Applications already approved before v5 keep their status; the new "verification before approval" rule applies to new approvals.

## Verification performed

- Automated upgrade tests from three earlier schemas (v2, v3 and v4 snapshots in `tests/fixtures/`): row counts of users, students, applications and documents are identical before and after; directories only gain additive seeds; stored answers, encrypted bank data, allocations and disbursement references are preserved; the migration is idempotent.
- `python database.py` is run as a subprocess in the test suite (the `__main__` block stays at the end of `database.py`).
- The delivered ZIP was extracted to a new folder, the full test suite was run there, `python database.py` was executed on a fresh database, and the app was started and its pages requested.

## Before upgrading a real installation

1. Stop the app. 2. Back up `database\scholarbridge.db`, `database\.flask_secret_key`, `database\.bank_data_key` (or note your `BANK_DATA_ENCRYPTION_KEY`) and the `uploads` folder. 3. Never run `seed_data.py`. 4. Run `python database.py`, then start the app and check **Admin → Cycles**.

## Known limitations (not hidden)

- (No longer true since v27.4.1: one application for each opportunity.) **One application per applicant.** `student_applications.student_id` is `UNIQUE` (from earlier releases). An applicant whose January-cycle application has been decided cannot start a *separate* June-cycle application. Removing that constraint in SQLite requires rebuilding the table, which conflicts with the "additive migrations only" rule, so it was **not** done. Options for a later release (your decision): an opt-in, backup-first table rebuild script, or a new linked table for subsequent-cycle applications.
- **PostgreSQL.** The project's data layer is `sqlite3` only (no PostgreSQL driver or connection code exists in this codebase). The new SQL uses portable types and constraints, but running the app on PostgreSQL would require a data-access-layer change that was outside this update. It has not been tested on PostgreSQL.
