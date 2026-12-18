# Centralized Funding Workflow (v3.0, November 2026)

> **Updated (v4.0, 2026-11-25):** applicants now choose University Admission, Education Funding or Both, and providers and their programmes are browsable. See [ADMISSION_AND_FUNDING_WORKFLOW.md](ADMISSION_AND_FUNDING_WORKFLOW.md). The funding pools, allocations, bank verification and role descriptions below still apply; disbursements now need a second administrator to approve them.

Students apply to **Africa ScholarBridge**, not to individual funding providers.
Providers support Africa ScholarBridge; Africa ScholarBridge records the money it
actually receives, places it in funding pools, reviews applications, allocates
funding and records disbursements.

```
Student:  Register → Explore Universities → Choose University → Apply for Funding
          → Submit Application → Track Progress → Receive Approved Funding
Provider: Become a Funding Partner → Contribute Funding → Contribution recorded
          → Funds allocated to eligible applicants → Disbursement managed by Africa ScholarBridge
```

## Student workflow

1. **Register** (full name, email, phone, country of residence, password). The
   student lands on a dashboard with three choices: Funding Opportunities,
   Universities and My Applications.
2. **Start an application** from any of three entry points — all lead to the same
   application (`/application/start`):
   * a university page → *Apply for Funding at This University* (university pre-selected);
   * a funding opportunity → *Apply for Funding* (programme pre-selected);
   * My Applications → *Start New Application*.
   Visitors who are not logged in are sent to registration/login and the selection is kept.
3. **Seven steps**, each saved as a draft: University Selection · Personal Information ·
   Education Information · Funding Information · Supporting Documents ·
   Bank Account Details for Funding Disbursement · Review and Submit.
   No step asks the student to choose a funding provider. The removed academic-record
   upload is not part of the document checklist.
4. **Submit** — only when all required fields, the five required documents, the bank
   details and the ownership confirmation are complete. A reference such as
   `ASB-202611-1A2B3C4D` is shown.
5. **Track** — My Applications shows status, correction requests, documents, history,
   approved funding, bank verification and disbursements (amount, currency, date,
   transaction reference, status).
6. **Corrections** — when staff set *Additional Information Required* or *Documents
   Required*, the student sees the reason, edits the application and resubmits.
   Each submission is kept as a revision.
7. **Withdraw / reopen** — a student can withdraw before a decision and later reopen
   the withdrawn application as a draft.

## Administrator setup

1. Create the first staff account: `python create_admin.py` (the first account
   defaults to **Super Admin**). Existing admins keep full access as **Admin**; the
   earliest existing admin is promoted to **Super Admin** automatically.
2. Assign roles at *Admin → Settings → Staff roles*:

| Role | Can do |
|---|---|
| Reviewer | View applications, review documents, change application status |
| Support | View applications (read-only) |
| Manager | Reviewer rights + bank details, verification, pools, contributions, allocations, reports, content |
| Admin | Manager rights + record disbursements, student accounts, settings, audit logs |
| Super Admin | Everything, including staff roles |

3. Set `BANK_DATA_ENCRYPTION_KEY` in production (see `.env.example`) and back it up.

## Funding workflow for staff

1. **Funding Providers** — add/edit providers. Tick *Show on the public Funding
   Partners page* only after recording partnership evidence or a received contribution
   (the app enforces this).
2. **Funding Pools** — create a pool per currency/programme with its allocation criteria.
3. **Contributions** — record pledged or received contributions and assign them to a
   pool. Only *Received* contributions count towards the available balance.
4. **Applications** — review, request corrections, approve or reject (reasons required
   for corrections and rejections). Approval never creates a disbursement.
5. **Allocate** — on an approved application, allocate an amount from a pool
   (cannot exceed the pool's available received funds).
6. **Bank Verification** — check the account holder and bank details, then *Mark verified*
   or *Request correction*. Revealing a full account number is audit-logged.
7. **Disbursement** — once approved + allocated + bank verified, an Admin authorizes the
   disbursement (*Disbursement Pending*), then records the transaction reference and date
   (*Disbursed*). Corrections require a reason and are kept in the disbursement history.
8. **Reports & Audit Logs** — counts by status, country, category and level; totals
   approved/disbursed; CSV exports (no full account numbers).

## Security notes

* Never collected: application/registration fees, PINs, ATM PINs, card numbers/CVVs,
  online-banking passwords, OTPs.
* Account numbers are encrypted at rest (Fernet), masked on ordinary screens, never
  placed in URLs, flash messages or logs; full numbers are visible only to roles with
  `reveal_bank_details`, and every reveal is logged.
* All state-changing forms use the existing CSRF protection; every admin route checks
  the staff member's role on each request.
