# Africa ScholarBridge — Centralized Admission & Funding Workflow (v5.0, 2026-11-25)

Built on the v4 project in the existing Flask / Jinja2 / sqlite3 architecture — no React, Node or npm, no new dependencies. Earlier reports: `docs/IMPLEMENTATION_REPORT_2026-11-25_v4_pathways.md`, `docs/IMPLEMENTATION_REPORT_2026-11-25_v3_centralized.md`.

Nothing was pushed to GitHub, deployed to Render or changed on the live site. `seed_data.py` was not run. No database was deleted, reset or recreated; the migration is additive. The ZIP contains no real secrets, databases or uploads.

Companion documents: `docs/V5_ROUTES_AND_WORKFLOWS.md` (routes and workflows), `docs/DATA_PRESERVATION_AND_MIGRATION_SAFETY_V5.md` (migration safety and limitations), `docs/WINDOWS_CMD_INSTALLATION.md` (Windows CMD install/upgrade), `migrations/20261125c_application_cycles.sql` (reference SQL), `TEST_RESULTS.txt`.

## 1. Operating model

- Students browse universities and funding providers but never select a provider or programme. Programme ids or provider fields sent to the application are ignored; old "apply to programme" links redirect to the centralized application.
- One centralized application to Africa ScholarBridge for University Admission, Education Funding or Both; one account, shared personal/academic information, independent admission and funding decisions (unchanged from v4).
- Staff verify before funding approval (new rule), record reasons for approve/decline, allocate only from received contributions (unchanged guard), and record disbursements through maker-checker (unchanged). Approved applicants wait for the scheduled disbursement period, which the dashboard shows.
- Public wording never promises funding: "Applying is free", "funding is never guaranteed", "Approval does not mean immediate payment".

## 2. Funding providers directory

- `/providers` and provider profiles are information only: name, logo, type, region, coverage, funding type, area of support and an accurately labelled status ("Confirmed funding partner" only where a partnership or a received contribution has been recorded — the v3 evidence guard is unchanged; otherwise "Registered provider").
- Removed: provider selection, every provider/programme application link, programme availability lists, "No currently available funding programmes." and "N programmes found" counts. No replacement negative message was added.
- **APPLY FOR EDUCATION FUNDING** sits above the directory (and on Funding Opportunities, the homepage and programme pages) and opens the centralized application at Step 1. The directory needs no account.

## 3. Two annual cycles

- New `cycles.py` and the `application_cycles` table. January cycle: applications must close on 31 December of the previous year (validated). June cycle: must open in June; its closing date and disbursement period are set by administrators and shown as "to be announced" until then.
- The verbatim January notice appears, from one shared partial so dates are always consistent, on the homepage, Funding Opportunities, above the provider directory, on the application entry page (`/apply`), on the applicant dashboard (before submission) and on programme pages. University pages show a note distinguishing university admission deadlines (set by universities), Africa ScholarBridge application dates and funding disbursement dates.
- The active cycle is detected automatically from the dates and the administrator's open/closed switch. Submissions outside an accepting cycle are refused (the draft is kept) unless an Admin/Super Admin has granted a single-use, audit-logged exception. Staff-requested corrections can always be resubmitted. Each submission is associated with its cycle.
- **Admin → Cycles** (`/admin/application-cycles`): create cycles, set opening/closing dates and disbursement period, choose accepted application types, open/close applications with a reason, see applications per cycle, awaiting review, verified, approved awaiting disbursement, pending, disbursed and disbursed totals (each linking to the filtered list), exceptions, and full history. Cycles are never deleted. The earlier `funding_cycles` page is kept under Settings as "Legacy funding cycles".

## 4. Universities

Separate from providers and informational. Admission decisions are recorded only with the university's reference (v4 rule). The cycles' "accepts admission applications" setting aligns ScholarBridge admission processing with the June/December cycles; no university deadlines or approvals are invented.

## 5. Academic background

The current institution is typed freely and never restricted to the university directory: institution name, country (searchable list), campus/location, current course/programme, plus the existing current study level, academic year and institution status. The intended university remains a separate Step 1 answer. The "My institution is not listed" select was removed; earlier answers are kept.

## 6. Documents

- National ID: **optional** for everyone ("Upload a clear copy of your national identity card.").
- KCSE certificate: required only when the qualification is KCSE; other completed qualifications → optional "Secondary School Certificate"; not yet completed → not applicable.
- Admission letter: optional. Passport and photographs: where applicable (unchanged v4 rules).
- Student visa: only for applicants admitted to study outside their country of citizenship. They answer a visa-status question; "Visa issued" makes the upload compulsory, while "Not yet applied" / "Applied — awaiting decision" shows **Awaiting visa** and never blocks submission. "Not required for my study destination" → not applicable. No visa application functionality was added.
- Uploads are retained when requirements change. The academic-record upload stays removed.

## 7. Dashboard and progress

My Dashboard and My Applications show the profile, reference, pathway, funding cycle (or the cycle it will join), submission date, verification status (with the issue text if any), outstanding requirements, admission decision, funding decision, disbursement status, expected disbursement period, notifications and the eight-stage tracker. The tracker follows recorded events only; "Disbursed" appears only after a disbursement is completed and approved.

## 8. Administration

New filters (cycle, university, applicant country, verification, funding decision, disbursement status, awaiting review), a staff verification panel, funding approval gated on verification with a required reason, cycle association for pre-v5 submissions, new permissions `manage_cycles` (Manager/Admin/Super Admin) and `grant_cycle_exceptions` (Admin/Super Admin). Existing role checks, CSRF, maker-checker, bank encryption/masking and audit logging are unchanged.

## 9. Navigation audit

See `docs/V5_ROUTES_AND_WORKFLOWS.md`. Every required destination is present; "About Us" moved to the footer; "Funding Partners" footer link renamed to match "Funding Providers"; an "Apply" link was added to the public bar. A crawl test requests every internal link reachable from the public pages (and from student and admin pages) and finds no broken link.

## 10. Testing — the 24 checklist items

Full suite: **92 tests, 0 failures, 0 errors** (`python -m unittest discover -s tests`; see `TEST_RESULTS.txt`). New tests are in `tests/test_v5_centralized_workflow.py`; dates are pinned with `mock` so results do not depend on today's date.

| # | Requirement | Test |
|---|---|---|
| 1 | Directory without provider selection | `test_provider_directory_browsable_without_account_and_without_selection` |
| 2 | No application links on provider cards | `test_no_application_links_on_provider_cards` |
| 3 | Funding button opens Step 1 | `test_apply_for_education_funding_button_opens_step_1` (+ `…never_downgrades_or_switches_a_pathway`) |
| 4 | No "No currently available funding programmes" | `test_no_negative_programme_availability_messages` (pages + every template) |
| 5 | No "0 programmes found" | same test, `test_funding_filters` |
| 6 | Cannot select a provider | `test_applicant_cannot_select_a_provider_or_programme`, `test_funding_opportunity_selection` |
| 7 | January cycle closes 31 December | `test_january_cycle_closes_on_31_december` |
| 8 | June cycle opens per admin configuration | `test_june_cycle_opens_per_admin_configuration` |
| 9 | Cycles managed independently | `test_two_cycles_managed_independently` |
| 10 | Applications associated with their cycle | `test_applications_are_associated_with_the_cycle_they_are_submitted_in` |
| 11 | Closed cycles reject unless exception | `test_closed_cycle_rejects_submission_unless_authorized_exception` |
| 12 | Previous-cycle records accessible | `test_previous_cycle_records_remain_accessible`, `test_old_submissions_are_not_guessed_and_can_be_associated_by_staff` |
| 13 | Current institution free text | `test_current_institution_is_free_text_and_not_restricted_to_directory`, `test_save_and_resume_and_manual_institution` |
| 14 | Not restricted to directory | same tests |
| 15 | Intended university separate | `test_intended_university_is_separate_from_current_institution` |
| 16 | National ID optional | `test_national_id_optional_kcse_conditional_admission_letter_optional` (submits without it) |
| 17 | KCSE conditional | same test, `test_conditional_requirements` |
| 18 | Admission letter optional | same test, `test_admission_letter_optional_and_student_can_proceed` |
| 19 | Visa compulsory when applicable, not before issuance | `test_student_visa_compulsory_when_applicable_but_not_before_issuance` |
| 20 | Existing uploads accessible | `test_existing_uploads_remain_accessible_when_requirements_change`, `test_existing_uploads_remain_accessible_and_verification_statuses` |
| 21 | Admin verification and funding approval | `test_verification_required_before_funding_approval`, `test_admin_filters` |
| 22 | Allocation ≤ available funds | `test_allocation_limited_to_received_funds_and_disbursed_only_after_payment`, `test_pledges_not_available_and_allocation_limited_to_received_funds` |
| 23 | Disbursement only after actual payment | same test, `test_full_flow_with_maker_checker` |
| 24 | Existing auth, permissions, security, maker-checker | the whole carried-over suite (authentication, password reset, roles, CSRF, IDOR, bank masking/encryption, maker-checker, migrations from v2/v3/v4) |

Also: navigation crawl (`NavigationAuditTests`), messaging, progress tracker, v4→v5 migration.

### Existing tests changed because the rules changed (disclosed)

- National ID expectations changed from "required for adult Kenyans" to optional (two tests).
- Programme-selection tests rewritten: programmes can no longer be selected and opportunity links redirect to the centralized application.
- Directory tests: the v4 tests asserted the "No currently available funding programmes." text and "N providers" counts that v5 removes; they now assert their absence and that every provider remains reachable.
- Academic tests: the typed institution replaces the directory select; a name not in the directory is now kept (v4 cleared it).
- Visa: "Optional" for admitted-abroad applicants became "Awaiting visa" (and "Required" once issued).
- Funding approvals in tests now verify first and give a reason (`verify_and_approve` helper).
- The shared test module adds a test-only, always-open cycle so the carried-over tests do not depend on the real date.

## 11. Limitations and decisions for you

1. **Second-cycle applications** — one application per applicant is still enforced by the existing `UNIQUE(student_id)`. Lifting it needs a table rebuild, which the additive-only rule forbids, so it was not done. Please decide whether you want an opt-in, backup-first rebuild script or a linked "subsequent cycle" table in a later release.
2. **PostgreSQL** — the codebase has only a `sqlite3` data layer; it was not converted or tested on PostgreSQL.
3. **Seeded cycles** — January 2027 (closes 31 Dec 2026, disbursed January 2027) and June 2027 (opens 1 June 2027). Between 1 January and 31 May 2027 no cycle accepts submissions unless an administrator changes the settings or grants an exception. Adjust in Admin → Cycles.
4. Pre-1 November 2026 submissions are not assigned to a cycle automatically; staff can associate them individually.
5. This build has been verified locally (tests, fresh-extract run, page requests, screenshots). It has **not** been tested on Render or with production data, so it is not claimed to be production-ready.
