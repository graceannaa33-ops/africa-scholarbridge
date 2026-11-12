# Comprehensive Scope Review & Execution Plan: Visa Module Removal

## 1. Architectural Overview & Current State
The project `africa-scholarbridge` previously contained a U.S. Student Visa verification and assistance subsystem alongside the core scholarship and funding application workflow.
In the current working tree (`git branch --show-current`: `ai-work`), 29 files have already been deleted:
- Core modules: `visa.py`, `visa_verification.py`, `visa_ocr_worker.py`
- Test files: `tests/test_visa_verification.py`, `tests/test_visa_bug_repro.py`
- Templates: 13 templates under `templates/student_visa/`, 11 templates under `templates/visa_admin/`

Because [`app.py`](app.py:30) still attempts to import `visa` and `visa_verification`, running Flask currently fails with `ModuleNotFoundError: No module named 'visa'`.

This document specifies the complete scope of remaining code removal and cleanup required, while strictly preserving core education Paystack and M-PESA payment capabilities, existing database records, and migrations.

---

## 2. Scope Analysis by Component

### A. [`app.py`](app.py:1)
1. **Obsolete Imports & Warmup Hooks**:
   - Line 30: `import visa as visa_lib` -> Remove
   - Line 36: `import visa_verification as visa_verify` -> Remove
2. **Global & Decorator Helpers**:
   - `_visa_doc_extension`, `save_verified_visa_document`, `_visa_requirement_passed`, `_visa_upload_incomplete`, `_revoke_unverified_visa_step`, `_send_to_visa_assistance`, `_fail_visa_verification` -> Remove
   - `current_visa_admin()` and `visa_admin_required()` decorator -> Remove
   - In `inject_globals()`: remove `current_visa_admin()` exposure
3. **Application Workflow Sequence**:
   - Line 1335: Update `APPLICATION_STEPS`:
     ```python
     # Old:
     APPLICATION_STEPS = ["personal", "education", "funding_need", "financial", "preferences", "statement", "documents", "bank", "review", "visa"]
     # New:
     APPLICATION_STEPS = ["personal", "education", "funding_need", "financial", "preferences", "statement", "documents", "bank", "review"]
     ```
   - In `application_step(step_name)`:
     - When `review` step completes, redirect directly to `/application/submit` (or mark review complete) instead of `/application/step/visa`.
     - Remove the `step_name == "visa"` branch completely.
   - Remove `/application/visa-document/upload` and `/application/visa-document/view` routes.
4. **Student Visa Routes (`/student-visa/*`)**:
   - Remove `/student-visa`, `/student-visa/start`, `/student-visa/dashboard`, `/student-visa/documents`
   - Remove `/student-visa/application/<int:request_id>/*` step form handlers, upload/remove handlers, and submission
5. **Visa Admin Routes (`/visa-admin/*`)**:
   - Remove `/visa-admin/login`, `/visa-admin/logout`, `/visa-admin/dashboard`, `/visa-admin/requests/*`, `/visa-admin/payments/*`, `/visa-admin/settings/*`, etc.
6. **Main Admin Dashboard & Navigation Support (`/admin/*`)**:
   - Clean `_main_admin_visa_summary` and calls inside `/admin/applications/<int:application_id>` to ensure admin application detail view renders without requiring visa data.
7. **Payment Engine Preservation**:
   - Preserve `paystack_lib.py` and `mpesa_parser.py`.
   - Preserve `/paystack/callback` and `/paystack/webhook` routes for general platform and education payment processing.
   - Retain the database helper functions that verify transaction codes and update payments in `visa_payments` table without dropping any columns or tables.

### B. Shared Templates & Navigation
1. [`templates/base.html`](templates/base.html:32):
   - Remove student visa navigation link (`/student-visa`).
   - Remove student "My Visa Request" dropdown item.
   - Remove Visa Admin navigation items and dropdowns (`/visa-admin/*`).
2. [`templates/index.html`](templates/index.html:132):
   - Remove "U.S. Student Visa Assistance" card and links to `/student-visa`.
3. [`templates/about.html`](templates/about.html:1), [`templates/terms.html`](templates/terms.html:1), [`templates/privacy.html`](templates/privacy.html:1):
   - Remove visa assistance sections and terms.
4. [`templates/funding_matches.html`](templates/funding_matches.html:38):
   - Remove visa assistance promo card.
5. [`templates/dashboard.html`](templates/dashboard.html:63):
   - Remove visa status alert, visa action cards, and visa dashboard links.
6. [`templates/application_review.html`](templates/application_review.html:15):
   - Remove back to visa link; update submission flow.
7. [`templates/application_confirmation.html`](templates/application_confirmation.html:10):
   - Remove visa status row and visa disclaimers.
8. [`templates/_application_progress.html`](templates/_application_progress.html:1):
   - Remove Step 10 ("Visa") from application step progress indicator.
9. [`templates/admin/_nav.html`](templates/admin/_nav.html:14), [`templates/admin/dashboard.html`](templates/admin/dashboard.html:13), [`templates/admin/applications.html`](templates/admin/applications.html:1), [`templates/admin/application_detail.html`](templates/admin/application_detail.html:1):
   - Remove Visa Payments navigation item and dashboard card.
   - Remove visa status columns and details in application detail template.
10. Remove or archive obsolete [`templates/application_visa_step.html`](templates/application_visa_step.html:1).

### C. Test Fixtures & Test Suites
1. [`tests/conftest.py`](tests/conftest.py:24):
   - Remove `UPLOAD_DIR` pointing to `visa_documents`.
   - In `complete_steps_before_visa(client)`: update or replace with `complete_steps_up_to_review(client)` where review redirects to `/application/submit`.
   - Remove obsolete visa fixtures and helpers: `make_mrz`, `scanner_pdf`, `_visa_fields`, `visa_image`, `valid_case`, `upload`, `choose_yes`, `VISA_FORM_ANSWERS`, `upload_visa_support_doc`, `complete_visa_form`, `finish_visa_form`.
   - Remove `pytest_report_header` OCR runtime check.
2. [`tests/test_application_workflow.py`](tests/test_application_workflow.py:1):
   - Refactor tests to verify 9-step application submission workflow (ending at Review -> Submit -> Confirmation).
   - Remove assertions expecting redirection to `/application/step/visa`.
3. [`tests/test_paystack_payment.py`](tests/test_paystack_payment.py:1) & [`tests/test_mpesa_payment.py`](tests/test_mpesa_payment.py:1):
   - Clean out obsolete dependencies on deleted visa templates (`/visa-admin/payments/...`).
   - Retain full verification of `mpesa_parser` and `paystack_lib` logic and core payment status lifecycle.
4. [`tests/test_capacity_monitor.py`](tests/test_capacity_monitor.py:1) & [`capacity_monitor.py`](capacity_monitor.py:70):
   - Remove `/application/visa-document/upload` tracking hook.
   - Update `test_slow_visa_uploads_do_not_distort_site_response_time` to test general document uploads instead.
5. [`gunicorn.conf.py`](gunicorn.conf.py:33):
   - Remove worker pre-warm import of `visa_verification as vv`.

### D. Database & Migrations
1. Preserve [`database.py`](database.py:1) schema intact:
   - Do not drop tables `visa_requests`, `visa_payments`, `visa_admins`, etc. This preserves all existing historical data and guarantees migration safety.
   - Preserve foreign keys and references in [`account_moderation.py`](account_moderation.py:1).

---

## 3. Execution Plan (Proposed Steps for Code Mode)
1. **Step 1: Clean [`gunicorn.conf.py`](gunicorn.conf.py:33) and [`capacity_monitor.py`](capacity_monitor.py:70)**
   - Remove dead worker pre-warm imports and route hooks.
2. **Step 2: Clean [`app.py`](app.py:1)**
   - Remove visa imports, decorators, helper functions, and routes.
   - Update `APPLICATION_STEPS` to 9 steps.
   - Ensure `python -c "import app; print('Flask application imports successfully')"` passes.
3. **Step 3: Clean Shared Templates and Navigation**
   - Clean `templates/base.html`, `templates/dashboard.html`, `templates/index.html`, `templates/about.html`, `templates/terms.html`, `templates/privacy.html`, `templates/funding_matches.html`, `templates/_application_progress.html`, `templates/application_review.html`, `templates/application_confirmation.html`, and `templates/admin/*`.
   - Remove `templates/application_visa_step.html`.
4. **Step 4: Clean [`tests/conftest.py`](tests/conftest.py:1) and Align Tests**
   - Update test helpers to reflect the 9-step application flow.
   - Adjust `test_application_workflow.py`, `test_capacity_monitor.py`, `test_paystack_payment.py`, and `test_mpesa_payment.py`.
5. **Step 5: Full Terminal Verification**
   - Run Flask import check.
   - Run `pytest -q` to verify the entire test suite passes.
