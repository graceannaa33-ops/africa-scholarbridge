# Africa ScholarBridge — University Admission & Education Funding Pathways (v4.0, 2026-11-25)

Built on the v3 project in the existing Flask / Jinja2 / sqlite3 architecture (no new framework,
no npm). The v3 report is kept at `docs/IMPLEMENTATION_REPORT_2026-11-25_v3_centralized.md`.
Nothing was pushed, deployed or changed on the live site; the v3 ZIP was not modified.

## Stage 0 — baseline
v3 project inspected (routes, `database.py` schema/migrations, templates, tests). Baseline: 48 tests, all passing.
Key findings used in the design: one application per applicant (`student_applications.student_id UNIQUE`);
existing pathway codes `funding` / `international` / `both` (CHECK constraint); `student_bank_details`
already had nullable `branch` and mobile-money columns; 245 provider records but **0 funding
programmes** in the seed data (the cause of "0 programmes found"); `students` already had columns for
date of birth, citizenship, education level, institution, field and year of study.

## What changed
* **Three pathways, one connected application** — `/apply` with selectable cards. Codes are reused
  (`international` = University Admission) so no table rebuild was needed. University and programme
  selections survive registration/login. Pathway can be changed while a draft.
* **Shared profile** — personal and academic answers are written to the applicant's profile
  (`students` columns + `profile_json`) and pre-fill the application; editable from My Dashboard.
* **Universities page** — every university card and detail page has **APPLY TO STUDY HERE**;
  shows description, education levels, programmes and admission information only when an admin has
  entered them (new admin fields); otherwise says "Not yet published here". Nothing invented.
* **Funding Opportunities** — new heading, intro and **APPLY FOR EDUCATION FUNDING** button;
  programmes with provider, country, level, field, coverage, opening date, deadline, eligibility and
  status; filters for search, country, level, category, field, coverage, status and deadline;
  **all 245 registered providers** shown (paginated, searchable) with "No currently available
  funding programmes." where applicable. Provider directory kept separately at `/providers`.
* **Academic Background** — selection-based (radio cards/dropdowns), conditional by level, with
  institution search + manual entry, dynamic year lists and consistency validation.
* **Funding Information** — "Reason for Requesting Funding" and "Personal Motivation Statement"
  removed from templates, validation and completion checks; old answers kept and shown read-only.
* **Supporting documents** — admission letter optional; National Identity Card added; requirements
  conditional on pathway, level, admission status, age and countries; student visa never mandatory;
  existing uploads remain downloadable; status labels as requested.
* **Disbursement** — Bank Branch removed (existing values kept); Bank Account / Mobile Money choice;
  mobile money provider, holder, number (country-validated, encrypted, masked), country, ownership.
* **Maker-checker** — a disbursement initiated by one administrator must be approved by a different
  administrator before it can be recorded as paid.
* **Independent decisions** — separate admission and funding statuses (lists as requested), separate
  admin panels and history entries; admission decisions require the university's decision reference;
  Disbursement Pending/Disbursed are set only by recorded disbursements. Admin list filters by type.
* **My Dashboard** — Dashboard and My Profile merged (Overview, My Applications, Academic Profile,
  Personal Information, Documents, Financial Information, Notifications, Account Settings with
  password change). `/profile` redirects safely; navigation shows **My Dashboard**.

## Database migration
`_admission_and_funding_pathways_migration` in `database.py`, run automatically at start-up or with
`python database.py`. Additive only (new columns/tables, one back-fill of component statuses).
Reference DDL and rollback notes: `migrations/20261125b_admission_funding_pathways.sql`.
Tested by upgrading databases built with the **v2** and **v3** schemas (fixtures in `tests/fixtures/`).

## Automated test results (exact)
`python -m unittest discover -s tests -v` → **Ran 65 tests — OK (65 passed, 0 failed, 0 skipped).**
Full output: `TEST_RESULTS.txt`. The suite was also run again from a fresh extraction of the ZIP.

* `tests/test_platform_workflows.py` (new, 44 tests) covers checklist items 1–46: three pathways,
  selection persistence, shared information, independent decisions, every education level,
  conditional fields, selection validation, academic/graduation-year rules, save & resume,
  removed motivation fields, structured funding questions, programme selection, optional admission
  letter, National ID upload, conditional documents, visa never mandatory, legacy uploads, document
  verification statuses, bank without branch, mobile money + number validation, data protection,
  maker-checker, integrated dashboard and profile, universities and providers display, filters,
  authentication, admin screens/roles, v2 and v3 database upgrades, `python database.py` script run, plus carried-over v3 controls
  (pledges vs received funds, allocation limits, bank country rules, partner badge guard, withdraw/reopen).
* Tests changed because the brief changed the rules: `test_centralized_workflow.py` (v3 behaviour:
  apply-to-ScholarBridge-only, required Bank Branch, single status) was replaced by the file above;
  `test_application_document_requirements.py` no longer expects five mandatory documents.

## Fix to the previous (v3) delivery
`templates/about.html` in the v3 ZIP was corrupted by a faulty text replacement (≈24,600 lines,
missing its layout) — the About page did not display properly. It has been rewritten, and a test
now checks every public page renders inside the layout exactly once.

## Known limitations
* **PostgreSQL:** the application uses Python's `sqlite3` directly (as before). It runs on SQLite
  locally and on your Render SQLite disk; it is **not** PostgreSQL-ready without a data-access rewrite.
* **One application per applicant** (existing unique constraint), not one per annual cycle. Within
  it, an applicant can be considered for several programmes and "any suitable programme".
* **No funding programmes exist in the seed data.** The page now shows all providers, but an admin
  must add programmes (Admin → Funding Opportunities) before programme-specific applications are
  possible. The "Programme information" shown on provider cards comes from the existing seed text and
  is labelled as not currently open through Africa ScholarBridge.
* **Provider wording:** the intro says "registered funding providers" rather than "registered funding
  partners", because most directory organizations have no recorded partnership; the "Confirmed
  funding partner" badge appears only with recorded evidence or a received contribution.
* **Admission applications** are recorded and tracked here; how they reach each university (and any
  university fees or portals) is outside this system. Admission decisions are only recorded by staff.
* Mobile-money provider availability uses a fixed country list (M-PESA: KE, TZ, CD, MZ, LS, EG;
  Airtel Money: KE, UG, TZ, RW, ZM, MW, CD, CG, NG, NE, TD, MG, GA, SC) — review it for your markets.
  When editing saved mobile-money details, the number must be re-entered.
* Programme-specific document requirements are free text; applicants see them and can upload an
  "Other Supporting Document", but they are not enforced automatically.
* Email verification at registration is still not implemented; emails send only when `MAIL_*` is set.

## Windows CMD
See README → "Windows CMD — install, test and run locally" and "Upgrading an existing local copy".

## Files changed
```
modified README.md
modified app.py
modified application_documents.py
modified banking.py
modified database.py
added    docs/ADMISSION_AND_FUNDING_WORKFLOW.md
modified docs/CENTRALIZED_WORKFLOW.md
renamed  IMPLEMENTATION_REPORT.md -> docs/IMPLEMENTATION_REPORT_2026-11-25_v3_centralized.md
modified funding.py
added    migrations/20261125b_admission_funding_pathways.sql
added    mobile_money.py
added    pathways.py
modified requirements.txt
modified static/css/style.css
added    templates/_provider_card.html
modified templates/about.html
modified templates/admin/dashboard.html
modified templates/admin/reports.html
modified templates/admin/universities.html
modified templates/admin/university_edit.html
added    templates/applications/_academic_fields.html
added    templates/applications/_academic_script.html
added    templates/applications/_component_status.html
added    templates/applications/_header.html
modified templates/applications/_steps.html
modified templates/applications/admin_detail.html
modified templates/applications/admin_list.html
added    templates/applications/apply.html
modified templates/applications/bank.html
modified templates/applications/dashboard.html
modified templates/applications/documents_step.html
modified templates/applications/review.html
modified templates/applications/start.html
modified templates/applications/step.html
modified templates/base.html
modified templates/dashboard.html
modified templates/guides.html
modified templates/index.html
modified templates/opportunities.html
modified templates/opportunity_detail.html
modified templates/privacy.html
modified templates/provider_detail.html
modified templates/providers.html
modified templates/terms.html
modified templates/universities.html
modified templates/university_detail.html
added    tests/fixtures/database_v3_release.py
modified tests/test_application_document_requirements.py
deleted  tests/test_centralized_workflow.py
added    tests/test_platform_workflows.py
?? IMPLEMENTATION_REPORT.md
```
