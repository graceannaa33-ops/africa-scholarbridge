# Africa ScholarBridge — Centralized Funding Workflow (v3.0, 2026-11-25)

Implemented in the existing Flask / Jinja2 / SQLite project (no rebuild, no new framework).
The previous report is kept at `docs/IMPLEMENTATION_REPORT_2026-11-16_documents.md`.

## Summary of changed workflows

* **One central application.** Students apply to Africa ScholarBridge. University pages, funding-opportunity pages and the dashboard all lead to `/application/start`, which creates or reuses the student's single application. The pathway choice (funding / international / both) is retired for new applications; existing records keep their pathway and all saved answers.
* **University selection.** Database-driven directory for any country (7 African example universities seeded alongside the original 120), search, country filter and browse-by-country, logos and programmes managed by admins. *Apply for Funding at This University* keeps the selection through registration/login and pre-fills Step 1. Copy states that selection is not admission.
* **Funding providers are view-only.** The public page is *Our Funding Partners* with *Apply for Funding* at the top. Only organizations an admin marks visible — allowed only after partnership evidence or a received contribution is recorded — are shown as partners. Other directory entries sit in a collapsed "information only — not partners" list. No provider links, filters or selection fields exist in the student journey.
* **Funding opportunities** are presented as Africa ScholarBridge programmes (no provider names), with filters (country, level, category, field, status, full/partial coverage), sorting and pagination; *Apply for Funding* starts the central application.
* **Student dashboard** shows the three choices (Funding Opportunities, Universities, My Applications) plus status, selected university, completion, notifications and funding status. Student nav: Dashboard, Universities, Funding Opportunities, My Applications, My Profile, Notifications, Help, Logout.
* **Seven-step application** with step indicator and draft saving per step: University Selection, Personal Information, Education Information, Funding Information, Supporting Documents (existing five required uploads; the academic-record upload stays removed), Bank Account Details for Funding Disbursement, Review and Submit (edit links per section, clear list of what is missing).
* **Statuses:** Draft, Submitted, Under Review, Additional Information Required, Documents Required, Approved, Rejected, Withdrawn, Closed. Reasons are required for corrections and rejections; students correct and resubmit; every submission is stored as a revision. Withdraw / reopen supported.
* **Bank details:** dedicated step; searchable country and bank lists (bank list filtered by country, manual entry flagged for review); country rules (SWIFT required outside `DISBURSEMENT_HOME_COUNTRY`, US ABA routing with checksum, UK sort code, etc.); multi-currency; mandatory ownership confirmation; encrypted at rest (Fernet, `enc:v1:`), masked everywhere, audit-logged; editable only while permitted; existing plaintext rows are encrypted on upgrade.
* **Centralized funding:** provider contributions (pledged vs received — pledges never count), funding pools with live balances, allocations (only after approval, never above available received funds, one active per application), disbursements (only after approval + allocation + verified bank + explicit authorization; *Disbursed* requires a transaction reference and date; corrections need a reason and are kept in history). Approval never creates a disbursement.
* **Administration:** role-based access (Reviewer, Support, Manager, Admin, Super Admin) checked on every request; new dashboard statistics and notifications; application filters; bank verification queue; pools; contributions; allocations; disbursements; reports with CSV exports (no full account numbers, CSV-injection safe, exports audit-logged); unified audit log; staff roles page.
* **Accounts:** registration now asks for phone and country (dropdown); password reset by emailed, signed, one-hour, single-use link; My Profile; notifications page. Accounts with funding records cannot be deleted from the moderation screen (financial records are retained).
* **Public copy** (homepage, About, Terms, Privacy, Help/Guidelines, FAQ) updated to the centralized model; "applying is free, we never ask for PINs/passwords/OTPs" is stated throughout.

## Database migration

Additive and idempotent; runs automatically in `database.init_db()` at start-up (or `python database.py`). Reference DDL and rollback notes: `migrations/20261125_centralized_workflow.sql`. New tables: `application_revisions`, `bank_detail_audit`, `admin_notifications`, `funding_pools`, `provider_contributions`, `funding_allocations`, `application_disbursements`, `disbursement_history`. New columns on `universities`, `organizations`, `student_applications`, `student_bank_details`, `admins`. No existing record is deleted; plaintext bank numbers are encrypted in place.

## Automated test results

`python -m unittest discover -s tests -v` → **48 tests, 48 passed, 0 failed** (Python 3.13 in the build environment; the project targets 3.11). 27 new end-to-end tests in `tests/test_centralized_workflow.py` cover: public navigation and pages; university browsing and the Apply button; partner-visibility guard and no provider application links; university and opportunity selection preserved through registration/login; dashboard choices and one application for all entry points; no provider or payment-credential fields; draft merging; academic-record upload still removed; submission blocking and success; withdraw/reopen; password reset; bank validation, country rules, directory filtering, encryption, masking, audit and access control; correction/resubmission with revisions; rejection reasons; approval without disbursement; pledges not usable; full allocation → verification → disbursement → correction flow with audit; role permissions; all admin screens and CSV exports; upgrade of a previous-release database. Four existing university-directory tests were updated because they asserted the directory could only ever contain the original 120 universities; they now check those 120 are intact and add a test for the new seed.

A seeded copy of the app was also opened in headless Chrome at desktop (1366 px) and mobile (390 px) widths to check the homepage, universities, providers, opportunities, student dashboard, application steps, bank step, My Applications and admin review screens. This found and fixed a pre-existing stray `*/` in `style.css` that had disabled the footer's styling.

## Known limitations

* **Database engine:** the project uses SQLite through `sqlite3` with its own CSRF protection, as before. Flask-SQLAlchemy/Flask-Migrate/Flask-WTF and PostgreSQL were not introduced, to keep the existing architecture working. On Render, SQLite needs the persistent disk configured in `render.yaml`.
* **One application per student:** the existing `student_applications.student_id UNIQUE` constraint was kept. A withdrawn application can be reopened, but a student cannot hold two applications at once (e.g. per cycle).
* **Email verification** at registration is not implemented. Emails (welcome, status updates, password reset) are sent only when `MAIL_*` settings are configured; in development the reset link is written to the server log instead.
* **Excel exports** are CSV files (open directly in Excel); no native `.xlsx` export.
* **Encryption key:** if `BANK_DATA_ENCRYPTION_KEY` (or `database/.bank_data_key` in development) is lost, stored account numbers cannot be recovered. Production start-up fails until the key is set.
* **Required documents** are unchanged (KCSE certificate, university admission letter, passport, passport photographs, student visa) because the brief said to preserve them. Requiring an admission letter and student visa from every applicant may not fit students who are still choosing a university; review this policy.
* **Existing opportunity records** are now shown as Africa ScholarBridge programmes with an *Apply for Funding* button. Any record describing a third party's external scholarship should be edited or archived by an admin so students are not misled.
* **Bank directory:** only Kenyan banks are seeded (no codes or SWIFT values invented). Other countries use manual entry, flagged for admin review.
* **Partner display:** no organization appears as a funding partner until an admin records evidence or a received contribution and ticks the visibility box. Until then the public partners section is empty by design.
* Old uploaded documents are replaced (not versioned) when a student uploads a new file for the same item, as before.

## Windows CMD

```bat
py -3.11 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python -m unittest discover -s tests
set APP_ENV=development
set FLASK_DEBUG=1
python app.py
```

Open http://127.0.0.1:5000. Full upgrade steps: `docs/WINDOWS_CMD_INSTALLATION.md`.

## Files changed

```
modified .env.example
modified IMPLEMENTATION_REPORT.md
modified README.md
modified account_moderation.py
modified app.py
added    bank_security.py
added    banking.py
added    countries_lib.py
modified create_admin.py
modified database.py
added    docs/CENTRALIZED_WORKFLOW.md
added    docs/IMPLEMENTATION_REPORT_2026-11-16_documents.md
modified docs/STUDENT_APPLICATIONS.md
modified docs/WINDOWS_CMD_INSTALLATION.md
added    funding.py
added    migrations/20261125_centralized_workflow.sql
added    permissions.py
modified render.yaml
modified requirements.txt
modified static/css/style.css
modified static/js/app.js
modified templates/about.html
modified templates/admin/_nav.html
added    templates/admin/allocations.html
added    templates/admin/audit_logs.html
added    templates/admin/bank_verification.html
added    templates/admin/contributions.html
modified templates/admin/dashboard.html
modified templates/admin/disbursements.html
added    templates/admin/funding_pools.html
added    templates/admin/legacy_disbursements.html
modified templates/admin/opportunities.html
modified templates/admin/provider_edit.html
added    templates/admin/reports.html
added    templates/admin/team.html
modified templates/admin/universities.html
modified templates/admin/university_edit.html
added    templates/applications/_steps.html
modified templates/applications/admin_detail.html
modified templates/applications/admin_list.html
added    templates/applications/bank.html
deleted  templates/applications/choose.html
modified templates/applications/dashboard.html
added    templates/applications/documents_step.html
deleted  templates/applications/form.html
modified templates/applications/review.html
added    templates/applications/start.html
added    templates/applications/step.html
modified templates/base.html
modified templates/dashboard.html
added    templates/forgot_password.html
modified templates/guides.html
modified templates/index.html
modified templates/login.html
added    templates/notifications.html
modified templates/opportunities.html
modified templates/opportunity_detail.html
modified templates/privacy.html
added    templates/profile.html
modified templates/provider_detail.html
modified templates/providers.html
modified templates/register.html
added    templates/reset_password.html
modified templates/terms.html
modified templates/universities.html
modified templates/university_detail.html
added    tests/fixtures/database_previous_release.py
added    tests/test_centralized_workflow.py
modified tests/test_university_directory.py
added    university_directory_africa_seed.json
```
