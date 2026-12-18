# v5 — Changed routes and workflows

## Applicant journey

1. **Browse** (no account needed): Universities, Funding Opportunities (how centralized funding works, cycle dates, areas of funding), Funding Providers (information only).
2. **Apply** — `/apply` offers University Admission, Education Funding or Both. The **Apply for Education Funding** button (`/apply/education-funding`) skips the choice and opens the centralized application at **Step 1**:
   - visitor → register/log in (selection kept) → `/application/start` → draft created → `/application/form?step=choices`;
   - applicant with a funding draft → straight back to Step 1; applicant with an admission-only draft → `/apply?pathway=both` (a pathway is never switched or downgraded silently).
3. **Steps** — Step 1 (university, optional for funding; centralized-funding notice, no provider/programme selection) → Personal → Academic (current institution typed freely: name, country, campus, course, level, academic year, status) → Funding information → Documents (conditional; visa status question when admitted abroad) → Disbursement details → Review & Submit.
4. **Submit** — accepted only while a cycle accepts submissions (or with an authorized exception). The application is associated with that cycle. Corrections requested by staff can always be resubmitted.
5. **Track** — My Dashboard and My Applications show reference, pathway, funding cycle, submission date, verification status, outstanding requirements, admission decision, funding decision, disbursement status, expected disbursement period, notifications and the tracker
   *Draft → Submitted → Under Review → Verification → Funding Decision → Approved / Declined → Disbursement Pending → Disbursed* (never ahead of recorded events).

## Staff journey

1. **Applications** (`/admin/applications`): filters for cycle (incl. "not yet associated"), application type, university, university country, applicant country, application status (incl. *awaiting review / verification*), verification status, funding decision, disbursement (*approved — awaiting disbursement*, pending, disbursed), bank verification.
2. **Application page**: review information, academic answers and documents; verify/reject documents with reasons; request information/corrections; **Staff verification** (In Progress / Verified / Issues Found — issues need a reason); **funding decision** (Approved or Declined need a recorded reason; *Approved is refused until verification is Verified*); allocation from pools (only received contributions count; never above the available balance); maker-checker disbursement (create → complete with transaction reference & date → second administrator approves; *Disbursed* only once recorded); associate a pre-v5 submission with a cycle (reason required).
3. **Cycles** (`/admin/application-cycles`): view each cycle with counts (applications, awaiting review, verified, approved awaiting disbursement, disbursement pending, disbursed, disbursed totals) linking to the filtered application list; create cycles; edit opening/closing/disbursement dates and accepted application types; open/close applications (reason required); grant/revoke single-use late-submission exceptions; full cycle history. Cycles are never deleted.

## Route changes

| Route | Change |
|---|---|
| `GET /apply/education-funding` | **New.** Opens the centralized funding application at Step 1. |
| `POST /application/visa-status` | **New.** Saves the applicant's student-visa status (drives the conditional visa document). |
| `GET/POST /admin/application-cycles` | **New.** Cycle management, exceptions, history. View: `view_applications`; edit/open/close: `manage_cycles` (Manager, Admin, Super Admin); exceptions: `grant_cycle_exceptions` (Admin, Super Admin). |
| `POST /admin/applications/<id>` | New actions `verification_status` (`review_applications`) and `associate_cycle` (`manage_cycles`). Funding approval now requires verification and a reason. |
| `GET /admin/applications` | New filters: `cycle`, `university`, `applicant_country`, `verification`, `funding`, `disbursement`, `status=awaiting_review`. |
| `GET /opportunities`, `/funding` | Informational: how funding works, cycle notice, areas of funding currently published. No programme filters, counts, per-programme Apply buttons or "nothing available" messages. |
| `GET /opportunities/<id>` | Informational; the only action is **Apply for Education Funding** (centralized). |
| `GET /opportunities/<id>/apply` | Kept for old links; redirects to `/apply/education-funding` (no programme preselected). |
| `GET /providers`, `/providers/<id>` | Information only: name, logo, type, region, accurately labelled status, coverage, funding type/area where recorded. No programme lists, application links or negative availability text. |
| `POST /application/form?step=choices` | `programme_ids` / provider fields are ignored. |
| `POST /application/form?step=academic`, `POST /dashboard/academic` | Current institution saved as typed text (+ country, campus, course); no directory restriction. |
| `POST /application/submit` | Enforces the active cycle (or exception) and records `cycle_id`. |
| `/admin/cycles` | Unchanged legacy page (earlier `funding_cycles` records), now labelled "Legacy funding cycles" under Settings. |

## Navigation (after audit)

Public: Home, Universities, Funding Opportunities, Funding Providers, Apply, Help, Contact, Login/Register. Student: My Dashboard, Universities, Funding Opportunities, Funding Providers, My Applications, Notifications, Help, Logout. Footer: Universities, Funding Opportunities, Funding Providers, Apply, How It Works, FAQ, Application Guidelines, Scam Alerts, About Us, Contact, Privacy Policy, Terms of Use, Admin Login. "About Us" moved from the top bar to the footer; the footer's "Funding Partners" link was renamed "Funding Providers" to match the page. An automated crawl confirms every internal link returns 200 or a redirect.
