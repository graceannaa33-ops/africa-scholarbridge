# University Admission & Education Funding Workflow (v4.0, November 2026)

**One platform. University admission. Education funding. One connected applicant journey.**

Applying is free. There is no application-fee collection and no visa-application service.
Universities and funding providers are separate directories and separate decisions.

## Applicant journey

Clicking **Apply** (homepage, navigation, a university's **APPLY TO STUDY HERE** button, a
programme's **Apply** button, or **APPLY FOR EDUCATION FUNDING**) opens `/apply`, which offers:

| Option | Steps |
|---|---|
| **Apply for University Admission** | Choose University → Personal Information → Academic Background → Supporting Documents → Review and Submit |
| **Apply for Education Funding** | Funding Programme → Personal Information → Academic Background → Funding Information → Supporting Documents → Disbursement Details → Review and Submit |
| **Apply for Both** | University & Funding → Personal Information → Academic Background → Funding Information → Supporting Documents → Disbursement Details → Review and Submit |

* A university chosen on the Universities page is kept for Admission or Both (and optionally for
  Funding). A programme chosen on Funding Opportunities is kept for Funding or Both.
  Visitors are sent to register/log in and the selection survives.
* Each applicant can have **one application for each of the three opportunities** (v27.4.1). Each has its own reference, documents, status and history;
  answers are kept.
* **Personal and academic answers are stored on the applicant's profile** and pre-fill the
  application, so they are entered once. They can also be edited from My Dashboard.
* Funding applicants can select several open programmes and/or "consider me for any suitable
  programme". Closed programmes cannot be selected.

### Academic Background (selection based)
Current education level, institution status, institution (searchable list of directory
universities or "not listed" + name; school name for High School), secondary qualification,
previous qualification and optional research focus (postgraduate), field of study, year of study,
expected graduation year (this year … +8, "Already graduated", "Not yet known"), intake month/year,
admission status. Only questions relevant to the chosen level are shown and validated; answers for
other levels are not stored. Consistency checks: currently enrolled ≠ "Completed"/"Not yet
started"; not yet admitted ⇒ "Not yet started"; "Completed" cannot have a future graduation year.

### Funding Information
Type of assistance, amount, currency, household situation, main source of support, parent/guardian
occupation, dependants, household income, funding already received, existing scholarships.
**Reason for Requesting Funding** and **Personal Motivation Statement** are removed and never
required; earlier answers stay in the record and are shown read-only.

### Supporting documents (conditional)
| Document | Rule |
|---|---|
| National Identity Card | Required for adults (18+ or age unknown) living in their country of citizenship; optional otherwise |
| KCSE / secondary certificate | Required when a secondary qualification was completed (label follows KCSE / IGCSE / WAEC …); not applicable if not yet completed; optional for postgraduates |
| University Admission Letter | **Always optional** |
| Passport | Admission and Both: required, the application cannot be submitted without it (v20). Funding only: required (v22) |
| Photograph | No longer requested (v19) |
| Student Visa | Admission and Both: required, the application cannot be submitted without it (v20). Funding only: not applicable |
| Other Supporting Document | Optional for funding (for programme-specific requests) |

Statuses shown: Required · Optional · Not applicable · Uploaded · Awaiting verification · Verified · Needs replacement.
Existing uploads stay downloadable even if a document is no longer required.

### Disbursement details (funding pathways)
**Preferred Funding Disbursement Method:** Bank Account or Mobile Money.
* Bank Account: existing fields **without Bank Branch** (country rules for SWIFT/routing/sort code kept).
* Mobile Money: provider (M-PESA, Airtel Money, Other), registered holder name, number, country,
  account ownership (own / parent-guardian / other authorised). Numbers are validated for the
  selected country as mobile numbers; M-PESA and Airtel Money are only accepted in countries where
  those services operate.
* Numbers are encrypted at rest and masked everywhere; ownership confirmation is required.

## Decisions are independent
| Component | Statuses |
|---|---|
| University admission | Draft, Submitted, Under Review, Additional Information Required, Admission Approved, Admission Declined |
| Education funding | Draft, Submitted, Under Review, Eligible, Matched With Funding Opportunity, Referred to Provider, Provider Decision Pending, Approved, Declined, Disbursement Pending, Disbursed |

* Admission decisions must be recorded with the university's decision reference — the platform
  never issues admission itself.
* Disbursement Pending / Disbursed are set only by recorded disbursement events.
* Funding approval never changes admission, and the reverse.
* Whole-application actions (request corrections, close) remain; a correction request moves an
  admission component under review to "Additional Information Required"; resubmission restores it.

## Maker-checker disbursements
1. Funding approved → allocation from a pool of **received** contributions.
2. Disbursement details verified.
3. Administrator A **initiates** the disbursement (Disbursement Pending).
4. Administrator B (must be different) **approves** it.
5. The transaction reference and date are recorded → Disbursed.
Every step is in the disbursement history and audit log.

## My Dashboard
Replaces separate Dashboard / My Profile pages (`/profile` redirects to `/dashboard#personal`):
Overview · My Applications · Academic Profile · Personal Information · Documents · Financial
Information (masked) · Notifications · Account Settings (change password).
