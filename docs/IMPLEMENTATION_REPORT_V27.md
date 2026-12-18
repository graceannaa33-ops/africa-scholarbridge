# Africa ScholarBridge v27.0: implementation report (18 December 2026)

Built on v26.2. **Nothing was deployed**, and no live account, email service or GTDC system was used.

## 1. Finished and tested

**Admission letters** ([how staff use it](ADMINISTRATOR_GUIDE.md))
- Upload, reading (text PDFs and scans), comparison with the application, moving to the right student, issue, replacement with history, notice by email and on the dashboard, repeat notice, confirmation by the student.
- The original is stored byte for byte; its fingerprint is checked again before it is issued.
- The email leaves only after the letter is saved, and once. The letter is not attached.
- Student page: university, programme, status, date, letter, next step, visa progress, notifications.
- Visa Application Guidance with the official immigration websites of ten countries (each address was opened and checked; students going elsewhere are told how to find theirs) and the existing GTDC link. Eight visa steps, each marked as reported by the student or by staff.

**Welcome email**: every try is recorded, interrupted messages are sorted out after a restart, and uncertain ones wait for a person. Tested by killing the running site in the middle of a delivery: the message was marked as not certain and no second copy was sent.

**Staff login**: two-step login with an authenticator app, recovery codes, reset by a Super Admin.

**Backups**: encrypted, separate key, checked after writing, trial restore, page for Super Admins.

**Audits**: [security](SECURITY_AUDIT.md) · [search engines](SEO_GUIDE.md) · [phones and accessibility](RESPONSIVE_DESIGN_REPORT_V27.md) · [Render](DEPLOYMENT.md)

## 2. Waiting for you

| What | Needs |
|---|---|
| Real email | `MAIL_*` in Render, then the test button |
| Live site | Your Render account, keys and domain; you start the deploy |
| Two-step login | Each staff member's phone |
| Copy of the backups elsewhere | Someone who downloads one every week, or a storage account for an automatic copy |
| Google and Bing | Proof that you own the domain |

## 3. Decisions made for you

- An admission letter can be issued only after the submission to the university is recorded. This rule existed before.
- A student can report visa steps. Staff see them marked as the student's own report.
- Opening the guidance page records "Visa application guidance provided".
- Two-step login is compulsory on the live site (`ADMIN_MFA_REQUIRED=1` in `render.yaml`) and optional on your computer.
- Old ZIP backups are kept. They are not encrypted.

## 4. Passport and visa rules

Unchanged. The files with the requirements, GTDC handling, document checks and upload pages are identical to v26.2. Visa progress is stored separately and does not affect any document.

## 5. Your data

A v26.2 database with test students was upgraded: 72 tables, 8,081 records compared. No table, record or upload was lost. Seven tables and one column (`email_deliveries.phase`) were added. Two things in existing records differ: the release number, and the requested amount of a draft, which the site (also in v26.2) copies from the student's answers into its own column. The same upgrade from v25.7 also kept every record count and status. The database is copied to `before-upgrade` first.

## 6. Tests

| Version | Result |
|---|---|
| v26.2 | 366 tests, all passed |
| v27.0 | **434 tests, all passed**, also from the unpacked ZIP |

68 tests are new. Six existing test files were adjusted where this version changes something on purpose (new wording, encrypted backups, a new menu item, column names); no check was removed. Full list: [TEST_RESULTS.txt](../TEST_RESULTS.txt). Changed files: [CHANGED_FILES_V27.md](CHANGED_FILES_V27.md).
