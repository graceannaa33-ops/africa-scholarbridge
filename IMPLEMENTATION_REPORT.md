# Africa ScholarBridge — v27.4.1 (2026-12-20): students can apply for all three opportunities

A student can have one application for each opportunity: University Admission, Education Funding, and both together. Each has its own
reference, dates, status, documents, bank details, history and review. No status of one ever blocks another.

**What stopped it before:** the rule `student_id UNIQUE` on `student_applications`; one "the student's application" used by every page;
buttons that led back to the first application; "Change application type" instead of a new application.

- `database.py`: the table is rebuilt once without that rule (all rows and ids kept, in one transaction, after a copy in `before-upgrade`);
  a new unique index allows one application per student **and opportunity**. Late-submission permissions now belong to one application.
- `app.py`: addresses of application pages name the application (`?application=<id>`, only the student's own). A change without it is
  refused when the student has several, so an old browser tab can never change the wrong one.
- Dashboard, Apply and comparison pages show all three with status, reference, date and a button. After submitting, the rest is offered.
- Staff: the list filters by opportunity and status; each application links to the student's others; accounts show one line per student.
- A student's own passport file or GTDC record can be used in each of their own applications. For anybody else it is refused or
  reported to staff as before. The reading and the rules in `travel_check.py` and `pathways.py` did not change.

**For the team:** a student who applies for Education Funding and for Both asks for funding twice. Staff see both and decide.

---

# Africa ScholarBridge — v27.4 (2026-12-19): runs in 512 MB

The passport, visa and letter reader needs about a third less memory, so the site fits the lowest paid server.

- `small_memory.py` (new): loads each recognition model only for its own step, returns freed memory, and limits one reader
  program to 400 MB, so that a file can never stop the website.
- `travel_ocr.py`, `letter_reader.py`: use it, and avoid extra copies of large photos. Models, picture sizes, number of tries
  and the rules in `travel_check.py` are unchanged. 40 test files gave the same text in both programs, except one:
  a 59-megapixel PNG as a passport is no longer read and goes to staff to check.
- `reading_queue.py`: one scan at a time (`SCANS_AT_ONCE=2` for a larger server), at most five in line, 75 seconds of waiting.
  Uploaded pictures are opened one by one; those above 16 megapixels take the place of a scan.
- The letter reader may take 150 instead of 80 seconds, for a full page of small print on half a processor.

Measured in a box of 512 MB and half a processor: 8 minutes with 11 people uploading without a pause, 6 browsing and a backup of
300 MB: highest 372 MB, nothing stopped. v27.3 was stopped for lack of memory within the first minute of the same test.

---

# Africa ScholarBridge — v27.3 (2026-12-19): uploads that wait no longer block the site

Found in the review before deployment. Each upload that waits for the passport, visa or letter reader kept one of the
site's 8 request threads busy. With 8 uploads at once, every other page and the health check waited 10 to 16 seconds.

- `gunicorn.conf.py`: 12 request threads instead of 8.
- `reading_queue.py`: at most 8 uploads are being read or waiting. A later one gets the existing "please wait a minute"
  message at once and nothing is saved. Still at most two scans at the same time.
- `tests/test_v273_scan_capacity.py`: two tests.

Nothing else changed: the reader, the passport and visa rules, permissions, the database and `render.yaml` are the same as in v27.2.
Measured afterwards in a 2 GB box: 12 uploads at once peaked at about 1.5 GB, and the health check answered within 0.3 seconds.

**Memory:** in a 512 MB box a single upload was stopped for lack of memory, and two uploads together stopped the whole site. Use 2 GB.

---

# Africa ScholarBridge — v27.2 (2026-12-19): simpler staff dashboard

The dashboard starts with what needs attention, overdue work first, and lists the applications that need a step from the signed-in role. It updates itself every minute. One rule (`work_steps.py`) gives the next step on the dashboard, in the list and on the application page. Money figures and notifications follow the role. No database change, no automatic approval, and no change to passport and visa rules, roles or audit logging.

# Africa ScholarBridge — v27.1 (2026-12-18): safe upgrade of the live website

Found while rehearsing the deployment with the code that is online now: v27.0 stopped at the first start when a student had chosen mobile money, because the bank account number is then empty. Corrected. Also new: v27.1 replaces the earlier website completely. Its Paystack and M-PESA visa payments, Visa Admin, application forms, document workspace and old payout actions are removed, not hidden: 64 old addresses answer "not found" to everybody. Staff can read the applications, documents, visa requests and payments of the earlier website under Earlier records, and deleting an account removes those files too. Passport and visa rules are unchanged.

# Africa ScholarBridge — v27.0 (2026-12-18): admission letters, two-step login, encrypted backups, audits

Letters from universities are uploaded, compared, issued and announced; students follow their visa progress. Interrupted emails are recovered safely. Seven new tables and one new column, added automatically. Passport and visa rules are unchanged. Full report: [docs/IMPLEMENTATION_REPORT_V27.md](docs/IMPLEMENTATION_REPORT_V27.md).

# Africa ScholarBridge — v26.2 (2026-12-18): notice removed from the GTDC help box

The list "Before you pay GTDC" is removed at the owner's request. Changed: `templates/_travel_assistance.html`, version number, two tests. No database change.

# Africa ScholarBridge — v26.1 (2026-12-18): passport is enough to apply, GTDC wording corrected

A student visa is no longer needed to submit any application or to send the university part; it is optional and asked for after the offer. The statement that GTDC and Africa ScholarBridge share an owner is removed, because the owner states that it is wrong. No database change.

# Africa ScholarBridge — v26.0 (2026-12-18): passport and visa rules, GTDC verification, welcome email, search engines, new design

Full report: [docs/IMPLEMENTATION_REPORT_V26.md](docs/IMPLEMENTATION_REPORT_V26.md). Database changes are additive. 363 tests pass. Nothing was deployed.

# Africa ScholarBridge — v25.5 (2026-12-18): one layout for every provider card

Every provider card has a badge in the same place, the name, type, country, and the study levels and funding level where recorded. The badge says OPEN where applications are accepted, otherwise VIEW PROFILE. OPEN was requested on every card and was not applied, because students would read it as "accepting applications". Tests check that every provider appears once and links to its own profile. No database change.

# Africa ScholarBridge — v25.4 (2026-12-18): staff set each provider as open

New page Admin → Open Providers lists every provider; staff mark one as open with its study levels after checking the provider's page. The mark goes off after the closing date, or 45 days after the check, and every change is in the audit log. Provider cards show study levels whenever they are recorded. Database: five new columns on `organizations` (`staff_open`, `staff_open_on`, `staff_open_until`, `staff_open_levels`, `staff_open_source`); nothing existing is changed.

# Africa ScholarBridge — v25.3 (2026-12-18): providers that fund Africa ScholarBridge

A provider whose money was received and verified (Admin → Provider Contributions) now shows "Funds Africa ScholarBridge" on its card, and OPEN while Education Funding accepts applications. Promised or unverified money shows nothing. No database change.

# Africa ScholarBridge — v25.2 (2026-12-17): all providers in the scholarship design

The Providers page shows every provider on one page, in the same cards as the open scholarships. OPEN appears only on a provider with a scholarship that accepts applications today; those come first. The Scholarships page links to the full list. No database change.

# Africa ScholarBridge — v25.1 (2026-12-17): only open scholarships, simpler pages

- Students see only scholarships that really accept applications (15 of 69 today), everywhere: list, homepage, providers, universities, suggestions. A scholarship appears on the day it opens and leaves the list when it closes.
- Closing dates, opening dates and the status, sort and "more filters" controls are removed from student pages. One search box and three filters remain.
- Closed or unannounced scholarships are hidden, not renamed "open", because students would prepare applications nobody accepts. One that a student saved earlier says "Not open now".
- Staff still see every record with its dates. No database change. 319 tests pass; 438 page views at six sizes without a problem.

# Africa ScholarBridge — v25.0 (2026-12-17): full upgrade, redesign and production preparation

Built on v24.3. Nothing was pushed or deployed. Database changes are additive ([list](docs/DATABASE_PRESERVATION_GUIDE.md)). File list: [docs/CHANGED_FILES_V25.md](docs/CHANGED_FILES_V25.md).

## Audit of v24.3: what was found

| Found | Done |
|---|---|
| Education Funding demanded a passport; Both could not be submitted without passport and visa | New rules, below |
| Contact messages and scam reports were stored but no page showed them | Support Requests |
| Staff pictures were saved in the code folder and lost at each deploy | Kept with the uploads on the disk |
| Other devices stayed logged in after a password change; staff could not change theirs | Fixed |
| Packages with published weaknesses, two of them in the code that opens uploads | Updated |
| No health check, no restore tool, no check of the live settings, no daily backup | Added |
| Scholarship dates and search were hidden from students (an earlier decision) | Shown again, as now requested |
| Ten layers of styles from v5 to v24 | One stylesheet |

## Rules

- **Education Funding** never asks for a passport or visa. A passport uploaded earlier is kept on record.
- **University Placement** needs both before it is submitted, as before.
- **Both** can be submitted and its funding approved without them. Staff cannot prepare or send the university part until both are uploaded.
- University statuses use your eight names. Each needs a recorded event.

## Design

Your colours, Manrope and Inter (stored with the site, nothing loads from other companies), new homepage, How It Works, About, directories, application steps, student dashboard, staff dashboard and menu. The yearly calendar is drawn from the cycle dates staff set.

## New for staff

Support Requests · Student Interest · scholarship CSV import and export · staff accounts and access · My account · photographs for the website · live totals and the last eight weeks on the dashboard.

## Checks

- 292 earlier tests passed before the work. 319 tests pass now, in the project and in the extracted ZIP. Tests that described replaced rules or layouts were updated, not removed to hide a failure.
- 73 pages opened in a browser at 1440, 1366, 1024, 768, 390 and 360 pixels (438 views): no sideways scrolling, missing picture, server error or console error.
- Started with Gunicorn in production mode: health check, secure cookies and HTTPS rule confirmed.
- Databases from v15 to v24.3 upgraded without losing a row.
- Two GTDC sample files accepted by the updated packages.

## Not done, and why

- **Deployment**: needs your Render account, keys and email password.
- **Real photographs**: picture sites could not be reached from the workspace. The homepage uses the students from your own banner, which looks computer-made. Four places are ready for your photographs in Website Content.
- **University logos and campus pictures**: none could be verified, so initials are shown until staff upload them.
- **Scholarships**: the 69 records checked on 16 December 2026 were kept; no new ones were added. They cover all eight regions. The other 18 wait for staff.
- **Second step at staff login** and other remaining risks: [docs/SECURITY_AUDIT.md](docs/SECURITY_AUDIT.md).
- **The 500,000 figure** stays hidden until an administrator records its evidence.
- The website does not say that it and GTDC have the same owner (removed on request in v24.2). Stating it in the Terms is recommended.

# Africa ScholarBridge — v24.3 (2026-12-17): two statements removed from the GTDC request box

Removed at the owner's request: the step about uploading the real passport or visa later, and the paragraph about applying to the government's passport office or embassy and using the same details everywhere. Real passports and visas are still accepted. Changed: `templates/_travel_assistance.html`, version number. No database change.

# Africa ScholarBridge — v24.2 (2026-12-17): GTDC notice removed

The notice under the Request button is removed at the owner's request. The compare page still says GTDC is a paid private service, and an uploaded temporary record is still labelled as not a passport or visa. The shared ownership is no longer stated on the site. Changed: `templates/_travel_assistance.html`, version number, three tests. No database change.

# Africa ScholarBridge — v24.0 (2026-12-17): automatic passport and visa check, GTDC temporary records

Nothing was pushed or deployed. Four columns are added to `application_documents`; existing files are not changed or rechecked. File list: [docs/CHANGED_FILES_V24.md](docs/CHANGED_FILES_V24.md).

- **Accepted as passport**: a passport, or the GTDC Temporary Passport Assistance Record (original PDF). **As student visa**: a visa, or the GTDC Temporary Visa Assistance Record. Anything else is refused and not stored.
- The name must match Personal Information, and the date of birth and expiry date where they can be read. GTDC records are also checked for national ID number, record numbers, issue status, and use on another application.
- **No passport or visa**: the page explains how to request one, get the temporary record and upload it to continue.
- A temporary record only lets the student continue. Students and staff see that it is not a passport or visa, staff are told not to send it to a university as one, and the dashboard asks for the real document.
- Reading is done on the server by `travel_ocr.py` (RapidOCR); no document is sent to another service. If the reader cannot run, the upload is kept and marked "Not checked automatically" for staff.

## Limits
- The check recognises documents; it cannot prove that they are genuine. Staff review every copy and check GTDC records at its verify page.
- Visas look different in every country. Some genuine ones may be refused.
- New packages: `rapidocr-onnxruntime`, `pypdfium2`. One check uses about 350 MB of memory for a few seconds, so a 512 MB server is tight. Tested with made-up sample passports, not real ones.

---

# Africa ScholarBridge — v23.0 (2026-12-17): compare the three applications, clearer passport step

Nothing was pushed or deployed. No database change. File list: [docs/CHANGED_FILES_V23.md](docs/CHANGED_FILES_V23.md).

- **What each application needs** (`/applications/compare`): University Admission, Education Funding and Both, each with its documents, stages and passport/visa rule. Students move between them freely; nothing starts or changes until they press the button. A student with a draft sees what is already uploaded and can change the type, keeping answers and files.
- Linked from the dashboard, the Apply page and every application step ("Compare applications").
- **No passport or visa**: the help appears only after the student says so. It says what to request, and that the application cannot continue until it is uploaded.

---

# Africa ScholarBridge — v22.0 (2026-12-17): provider pages, national ID number, passport for every pathway

Nothing was pushed or deployed. No database change. File list: [docs/CHANGED_FILES_V22.md](docs/CHANGED_FILES_V22.md).

- **Scholarships** opens the list of providers. Each provider page shows required documents and how to apply. The earlier scholarship search is kept at `/scholarships/all` and is not linked.
- **Dates** are not shown to students on scholarship pages. Staff still keep them, because they decide the status.
- "Not confirmed" and "No confirmed scholarship" texts are removed from student pages.
- **Funding through Africa ScholarBridge** is stated on a provider's page only when a contribution from it is recorded as Received and Verified (Admin > Provider Contributions). Other pages say that the student applies to the provider directly.
- **National ID number** is compulsory in Personal Information.
- **Passport** is compulsory in every pathway; the **student visa** in University Admission and Both. Applications submitted earlier are not blocked.
- **Bank or mobile money details** were already a compulsory step for Education Funding and Both, and still are.
- The passport and visa help text now says that Global Travel Documentation Centre has the same owner, charges its own fees and is optional.

---

# Africa ScholarBridge — v21.0 (2026-12-16): global scholarship directory without outside links

Nothing was pushed or deployed. File list: [docs/CHANGED_FILES_V21.md](docs/CHANGED_FILES_V21.md).

## For students
- **Scholarships**: 69 scholarships checked on the providers' own websites (19 before), covering every region. Cards show provider, country, degree, funding, eligible applicants, dates and status.
- **No outside links**: no provider address, link or button on any scholarship page. Addresses typed by staff into public text are removed when the page is shown.
- **Status**: OPEN, OPENING SOON, CLOSED or DATES NOT ANNOUNCED. OPEN needs a running application period, or a confirmation by staff; without both dates a confirmation lasts 45 days.
- **Filters**: name, provider, study country, region, degree, funding, status, nationality and field; sorting by closing date, opening date or name.
- **Providers**: 274 names with type, country and their scholarships. Only providers with a scholarship have been checked; the page says a listing is not a partnership.
- **Express Interest** and **My Scholarships**: the student reviews the rules, confirms that it is not an application, and keeps a private note and progress. Nothing is sent to the provider.

## For staff
- Admin > Scholarships: search, status filters, "Awaiting verification", "Check again", "Archived", restore, and the number of interested students.
- "Dates and status" on each record updates the dates without removing it from the site. A source page is required and is visible to staff only.
- The same programme from the same provider cannot be added twice. Providers have a type and a country.
- 18 more programmes are recorded as Pending drafts for staff to check. Students do not see them.

## What is not confirmed
- Facts that could not be confirmed are shown as "Not confirmed". The funding level is unconfirmed for 34 scholarships, and document lists for most.
- Dates do not update by themselves.

## Database
One new table (`scholarship_interests`) and new columns on `funding_opportunities` and `organizations`. Existing records are kept; one corrupted provider name (Marie Skłodowska-Curie Actions) is corrected.

---

# Africa ScholarBridge — v20.0 (2026-12-16): passport and visa compulsory, limit worth KES 100,000

Nothing was pushed or deployed. No database change is needed. File list: [docs/CHANGED_FILES_V20.md](docs/CHANGED_FILES_V20.md).

- **University Admission and Both**: without an uploaded passport and student visa the applicant cannot open Review and Submission or submit. The draft stays saved and the assistance link is shown. The "I will provide the documents later" answer is no longer offered on drafts. This replaces the v19.0 rule below.
- There is no exception for students who need no visa, for example those studying in their own country.
- Applications submitted before v20 are not blocked. Education Funding is unchanged: passport optional, no visa.
- **Amount requested**: at most KES 100,000, or what that is worth in the chosen currency, rounded down to three figures (`currency_limits.py`). Enforced while typing, when the currency changes, when saving and at submission. KPW has no published rate and is not offered.
- **Admin > Settings > Amount limit and exchange rates**: starting rates are from open.er-api.com, 16 December 2026. They do not update by themselves.

---

# Africa ScholarBridge — v19.0 (2026-12-16): passport, amount limit and form clean-up

Nothing was pushed or deployed. No database change is needed. File list: [docs/CHANGED_FILES_V19.md](docs/CHANGED_FILES_V19.md).

- **Footer**: the copyright/fees line and the version line are removed. The version is still shown at `/version`.
- **Phone number**: the "not a valid phone number" check is removed. A number is refused only when it is empty or has fewer than 5 or more than 15 digits, so a mistyped number can be saved.
- **Residential address**: an example is shown in the field.
- **Amount requested**: 100,000 at most in the chosen currency (`MAX_AMOUNT_REQUESTED` in `app.py`). Enforced while typing, when saving and at submission. The currency starts as that of the student's registered country. The limit is the same number in every currency; it is not converted.
- **Photograph**: no longer requested or accepted. Photographs uploaded earlier stay on record.
- **Education Funding**: a passport can be added (optional), with a yes/no question and the assistance link.
- **Apply for Admission / Apply for Both**: passport and student visa are marked Required. To submit, the student uploads each one or answers that it is not available yet; the answer keeps the assistance link and the upload reminder on the dashboard. A student who says they have a document must upload it.
- Applications already submitted are not affected.

---

# Africa ScholarBridge — v18.0 (2026-12-16): registration, pathway documents, new cycles

Nothing was pushed or deployed. File list: [docs/CHANGED_FILES_V18.md](docs/CHANGED_FILES_V18.md).

## Registration
- First, middle (optional) and last name, African country, phone, email, password. The account opens immediately.
- 54 African states and 4 territories (Mayotte, Réunion, Saint Helena, Western Sahara), searchable by name or code, with flag and calling code. Numbers are checked against the chosen country and saved in international form.
- Separate Show / Hide for each password field, strength guidance, match check, a message at each field. Passwords: 8 characters or more, with a letter and a number; common ones are refused.
- Email verification is removed completely. Password recovery by email link stays.
- **Admin → Settings → Countries for registration**: choose which countries are open. Existing accounts are not affected.

## Pathways and documents
- Education Funding: no passport or visa field, question, stage or link, in the pages and in the server checks.
- University Placement and Both: passport and visa never block submission. They become "Required at this stage" after an admission offer, or earlier when staff use **Request now**.
- One question with five answers; only the matching upload fields and the assistance link appear.
- Academic Certificate and Academic Transcript are required when the student's own answers show they exist. Applications submitted before v18 are not asked again.
- Both: two separate progress tracks. Funding is assessed and approved without any travel document.

## Forms
- Funding purpose as tick boxes, shorter study levels, current education status, study destination (funding only). Income bands in Kenyan shillings are shown only to students registered in Kenya.

## Application cycles
- First: 1 November – 31 January, disbursement February–April. Second: 1 June – 31 August, disbursement September–October.
- Current and future cycles that still had the earlier standard dates were moved once. Dates edited by an administrator are kept and named on the cycles page. Finished cycles and submitted applications are unchanged.
- All pages read the dates from the database. Expected admission letters use the same months as disbursement; change them in **Admin → Settings → Application cycles**.

## Website and administration
- Founding year, introduction and beneficiary figure: **Admin → Settings → Homepage and About**. The 500,000 figure is **not shown** until an administrator describes the supporting records and confirms them.
- Applicants: search by name, country, email, phone or application number; filter by pathway and country.

## Database
[migrations/20261216_registration_and_cycles.sql](migrations/20261216_registration_and_cycles.sql), applied on start-up.

## Tests (actually run)
- 252 tests, 0 failures, Python 3.11. New: `tests/test_v18_registration_and_cycles.py`. Earlier expectations were changed only where this brief changed the rule.
- Databases from v15.2, v16 and v17 were upgraded twice: no account or application changed.
- 28 pages in a browser at 1366 px and 390 px, and the registration form filled in as a student: no errors, no sideways scrolling.

## Not completed or not tested
- Email delivery: no mail account was available. Without `MAIL_*` settings, students cannot recover a forgotten password by themselves.
- The word "independent" is not used for the travel service; it is described as an external private service. See the note to the owner.
- Phone numbers are checked for format, not for ownership (no SMS).

---

# Africa ScholarBridge — v17.0 (2026-12-16): student journey, passport and visa, internal university applications

Nothing was pushed or deployed. The migration adds tables and columns only; no existing record is changed.

## Passport and visa
- Students are asked about their passport and visa when registering (optional) and in the application. Neither ever blocks starting, saving or submitting.
- Guidance and links (`Request Passport Assistance`, `Request Visa Assistance`, `Travel Documentation Assistance`) open https://globaltraveldocumentation.co.ke/ in a new tab. The address is set once, in `journey.py`.
- **My account → Passport and Visa**: update status and expiry dates, upload or renew copies at any time, also after submission. Every change is kept in a history.
- Funding-only applicants are not asked for a visa; a passport is optional.

## University selection and processing
- No links to university websites in the directory. Addresses stay in the admin records.
- One first choice and up to two alternatives. Intakes for every month.
- "Submitted to University" can be set only by recording the real submission: date, how it was sent, optional proof. Accepting an application in the review queue now means "Preparing University Application".
- An offer can be recorded only after a submission, with the university's reference, date and official letter, checked by staff. The student then sees and downloads the letter.
- If a university does not offer a place, staff can move the application to an alternative, with a reason the student sees.

## Student dashboard
- Journey tracker with only the stages that apply: Both 10, University Admission 9, Education Funding 5.
- Requirements list, alternative choices, decisions, letter, messages, next steps. Confirmation with reference number after submitting.
- Automatic saving on the form pages (not on bank details).

## Administration (University Admissions → Open)
- Review checklist and internal notes, submission record, communication log, decision and letter, preferences, passport and visa status, final stage.
- Messages with students, from the menu or from an application.
- All actions carry the time and the administrator, in the application log and the audit log. Admission and funding stay separate.

## Corrected along the way
- Permanent deletion failed for every student who had started an application, and application documents were not removed from disk. Both work now. Accounts with university decisions, issued admission documents or payments are still kept, with a clear message.

## Database
[migrations/20261216_student_journey.sql](migrations/20261216_student_journey.sql), applied on start-up.

## Tests (actually run)
- 241 tests, 0 failures, Python 3.11: 221 existing and 20 new (`tests/test_v17_student_journey.py`). Existing expectations were changed only where this brief changed the rule.
- Databases from the original v15.2 and from v16, each with three submitted applications, were upgraded twice: no account or application changed.
- 23 pages in a browser at 1366 px and 390 px: no errors, no sideways scrolling. Automatic saving, live guidance and new-tab links were checked there.

## Remaining
- Real email delivery is untested: no mail account was available.
- The travel service states that its passport help is for Kenyan passports. The site says so; add services for other countries if you have them.
- Many universities accept applications only from the student, a national system or an authorised agent. Agree the channel with each university before promising a submission.
- Earlier accepted applications have no official letter on file. Upload it in University Admissions.

---

# Africa ScholarBridge — v16.0 (2026-12-16): worldwide directory, scholarships, six-stage application

Nothing was pushed or deployed. No account, application, document or funding record was deleted or changed.

## Directory
- 7,370 universities in 193 countries and territories (7,251 new; 119 of the original 120 completed with registry details). Sources and limits: [docs/UNIVERSITY_DATA_SOURCES.md](docs/UNIVERSITY_DATA_SOURCES.md).
- Search; continent, country, degree, subject-area and programme filters; sorting; compact page links; new profile pages with official links, programmes, sources and related scholarships.
- When a degree or subject filter is used, the page also says how many more universities fit but are not confirmed yet.

## Scholarships (new: `/scholarships`)
- 19 scholarship programmes checked on the providers' official websites on 16 December 2026, each with its official link, coverage, countries, levels, requirements, dates and source.
- A scholarship shows "Open" only when a closing date is recorded and has not passed. Closed rounds say so.
- Filters, saving, and up to three suggestions on My Dashboard.

## Application
- Stages: Personal Information, Academic Background, University and Programme Preferences, Funding Requirements, Supporting Documents, Review and Submission. Both shows 6, University Admission 5, Education Funding 5.
- Payment details are now part 2 of Funding Requirements (before documents). Existing drafts continue normally.
- New assistance types: accommodation, books and learning materials, partial sponsorship, full sponsorship.

## Email verification
- New accounts receive a confirmation link. Submission requires it only when email sending is configured (`MAIL_*`), so nobody is locked out. Earlier accounts are not asked.

## Wording
- Students see constructive wording (`wording.py`), for example "Funding not awarded in this round", with next steps. Stored statuses and staff screens are unchanged.

## Administration
- Universities: all new fields, campus picture, duplicate protection, "details to add" filters, CSV download and import (all or nothing; blank cells never erase).
- Scholarships: own menu entry, official link, full/partial funding, how students apply, note about dates. An edit returns the record to Pending until it is verified again.
- Settings → Send notification: one student or a group.
- Admission Document Templates shows universities in use, with a search for any other.
- New audit-log entries for all of the above.

## Backups
- `python backup_data.py` makes a checked ZIP of the database, keys and uploads while the site is running and keeps the newest 14. Schedule it, and keep copies away from the server.

## Database
- Additive migration, applied on start-up: [migrations/20261216_worldwide_directory.sql](migrations/20261216_worldwide_directory.sql). Staff text, hidden universities and edited scholarships are never overwritten. The seven African universities that the v6 migration had hidden are listed again.

## Tests (actually run)
- 221 tests, 0 failures, on Python 3.11 and 3.13 (189 existing + 32 new in `tests/test_v16_worldwide.py`). Expectations were updated where this brief changed wording, stages, the menu or the size of the directory.
- A database created by the original v15.2 code, with all three kinds of submitted application, was upgraded twice: every account and application was identical.
- Production mode with Gunicorn: pages answered in under 0.1 seconds.
- 24 pages checked in a browser at 1366 px and 390 px: no console errors, no sideways scrolling.

## Remaining
- Admission and scholarship page links for about 6,500 universities outside the USA.
- No logos or campus pictures are included (rights).
- Real email delivery was not tested: no mail account was available.
- The student visa is still a required document for every application (owner's decision of 26 November 2026). Applicants who have not been admitted yet normally do not have one, so they cannot submit. See `DOCUMENT_POLICY` in `pathways.py`.
- Household income bands are in Kenyan shillings for every country.
- One application per applicant; SQLite only; no administrator two-factor authentication (all unchanged).

---

# Africa ScholarBridge — v15.2 (2026-11-28): My Dashboard page

No database changes. Nothing was pushed or deployed, and no data was deleted.

- **New page: My Dashboard** (`/my-dashboard`). It is the applicant's home page and opens after registering (with the "Your account is ready" welcome) and after logging in. If a university was chosen before signing in, login still continues straight into that application.
  - **Summary tiles:** application status, application progress, documents accepted (with missing or to-replace counts), and profile completion.
  - **No application yet:** "Start your application" with the three options.
  - **With an application:** "Action required" (or "Nothing to do right now") and "My application at a glance": type, reference, cycle, plus university, programme and admission status for admission, and funding status, requested, approved and disbursed for funding. Only the rows that apply are shown, and issued admission documents can be downloaded.
  - **Quick links:** My Applications, Upload documents (for drafts), Bank or mobile money details (funding), My Profile, Browse universities, Help, Contact.
  - **Notifications:** the latest 5, with an unread count.
  - **Buttons:** Continue Application (drafts) or View My Application.
- **Menu:** "My Dashboard" sits next to "My Applications", in the My account menu, and on the logo. **My Applications** (`/dashboard`) keeps the full admission and funding details.
- **Security:** login is required, and each applicant sees only their own data.
- **Tests:** 189 run, 0 failures. New `MyDashboardTests` cover the landing after sign-up and login, Both, funding-only and draft views, login-required and data separation. Tests that expected the old landing page were updated.
- **Screenshots:** `docs/screenshots/v15_*mydash*`.

---

# Africa ScholarBridge — v15.1 fix (2026-11-28): "Apply for Both" always starts with the university; welcome dashboard

No database changes. Nothing was pushed or deployed, and no data was deleted.

- **Apply for Both: university first, every time.** v15.0 already did this for new applicants. But someone who had an earlier Funding-only or University-only draft was sent straight back into that old draft. Now "Apply for Both" upgrades that draft to the combined application, opens the directory to choose the university first, and then continues with the combined admission and funding application (7 steps). Answers are kept, and it is still one application. A Both draft that already has a university simply continues.
- **Buttons only upgrade, never downgrade.** "Apply for Education Funding" never turns a Both draft into Funding-only. Changing to a smaller type is still done only with "Change application type". Submitted applications are never changed.
- **Welcome dashboard after creating an account.** Registration now always opens the dashboard. It shows:
  - "Your account is ready", with a short how-it-works
  - status Not Started
  - the three options
  - "Continue where you left off" with a **Start Application** button, if the person chose a university before registering

  No application is created just by registering. Logging in works as before.
- **Tests:** 184 run, 0 failures. New tests cover Both with an earlier Funding or Admission draft, no downgrade, and the welcome dashboard. Five older tests were updated for the new registration redirect.
- **Screenshots:** `docs/screenshots/v15_*welcome*`.

---

# Africa ScholarBridge — v15.0 update (2026-11-28): three application pathways and the applicant dashboard

Work on the existing project. Nothing was pushed or deployed. `seed_data.py` was not run, and no data, table, university, funding provider or file was deleted.

**Database migration: none.** v15 adds no tables or columns. Existing applications, references, university choices and statuses are used as they are. `python database.py` stays safe to run.

## The three workflows

**Apply for University Admission**
1. **Browse the university directory.** The existing directory opens in selection mode ("Step 1: choose your university"). Search, country filters and the university pages work as before.
2. **Select This University.** A button on every card and on the university page. On the university page the applicant can also pick a listed programme. The choice is saved and the application opens straight away. Visitors can browse and select before they have an account. After registering, they continue with the university already saved.
3. **Application.** Personal Information → Academic Background → University and Programme → Supporting Documents → Review and Submit (5 steps). The university is filled in and shown read-only, with a "Change university" link back to the directory. The applicant is never asked to pick it again.
4. **Submit.** The applicant goes to the dashboard.

**Apply for Education Funding**
- Goes straight to Step 1, with no directory: Personal Information → Academic Background → Education and Funding Details → Supporting Documents → Bank or Mobile Money Details → Review and Submit (6 steps).
- Saved account details are reused.
- After submission, the applicant goes to the dashboard.

**Apply for Both**
- The applicant browses and selects a university (and optionally a programme) first.
- Then one combined application: Personal Information → Academic Background → University and Programme → Education and Funding Details → Supporting Documents → Bank or Mobile Money Details → Review and Submit (7 steps). The university is already filled in.
- It is one connected record, with separate admission and funding statuses that are decided independently.
- After submission, the applicant goes to the dashboard.

**The "Apply" page**
- The **Apply** menu item shows the three options and nothing else. There is no extra selection or confirmation screen.
- The dashboard and homepage cards go straight into the chosen workflow.

**No duplicate applications**
- Each applicant has one application, as before (enforced by the database).
- Clicking any Apply button again opens the existing application instead: the first incomplete step for a draft, or the dashboard after submission.
- A draft's type can be changed only deliberately, from "Change application type" (`/apply?change=1`). Answers are kept.
- A submitted application is never changed.

## Applicant dashboard
- **Top:**
  - one status: Not Started, In Progress, Submitted, Under Review, Action Required, Approved, Rejected or Completed
  - the reference, cycle and progress
  - **Continue Application** for drafts
  - "Action required" (missing or rejected documents, requested information, missing payment details) or "Nothing to do right now"
- **University Admission section** (admission and Both only): university, programme, admission status, document verification (for example "Under Review (3 of 5 accepted)"), the latest admission decision recorded from the university, the admission letter (Issued / Being prepared / Not issued yet), and download buttons once documents are issued.
- **Education Funding section** (funding and Both only): reference, requested, approved, allocated, disbursed and remaining amounts, with a status badge and the masked payment account. Allocated money is never shown as paid.
- Only the sections that apply are shown. A combined application shows both sections with their own statuses. For example, "Accepted by University" can sit next to funding "Under Review". The overall status stays "Under Review" until funding is decided too. It is not "Approved" just because the university accepted.
- Applicants who have not started see "Not Started" and the three options.

## Compatibility
- **Older drafts** that have no university saved still show the university dropdowns in the University and Programme step, with a link to the directory.
- **Existing submitted applications** open on the dashboard as before.
- **Unchanged:** login, CSRF, ownership checks on documents and bank details, maker-checker for money, audit logs and admin permissions.
- **No new dependencies:** no React, Node or npm.

## Tests (actually run)
- `python -m unittest discover -s tests`: **181 tests, 0 failures, 0 errors, 0 skipped.**
- `tests/test_v15_three_pathways.py` covers:
  - admission browse/search/select before the application, with the university read-only and not asked again
  - programme pre-selection
  - a visitor selecting a university, then registering
  - changing the university from the application
  - funding going straight to Step 1 of 6 with saved details reused
  - Both: select first, then one combined record with separate statuses
  - each pathway submitting and redirecting to the dashboard
  - the correct dashboard sections for each pathway
  - Apply again resuming the existing application (no duplicates)
  - changing a draft's type
  - older drafts still working

## Screenshots
`docs/screenshots/v15_*`, desktop (d_) and mobile (m_):
- the Apply page
- the directory in selection mode
- a university page
- the three dashboards

## Honest limitations
- One application per applicant (unchanged). Applying for a second university needs a new cycle.
- Admin two-factor authentication does not exist and was not added.
- SQLite only.
- Programme pre-selection works only for universities whose directory record lists programmes. Otherwise the programme is typed in the application.

---

# Africa ScholarBridge — v14.0 update (2026-11-28): direct Apply, automatic funding allocation, one-click admission letters

Work on the existing project. Nothing was pushed or deployed. `seed_data.py` was not run, and no data, table or file was deleted.

**Database migration: none needed.** v14 adds no tables or columns. One runtime behaviour adds rows: when funding is added without choosing a pool, a "General pool (<currency>)" is created the first time it is needed. Running `python database.py` stays safe (it applies the earlier additive v11/v13 changes if they are missing).

## Applying
- **One entry point:** every main Apply button (menu, homepage "Apply Now", dashboard) opens **Step 1 — Application Type**, "What would you like to apply for?", with three options: University Admission; Education Funding; Both University Admission and Education Funding.
- **Choosing continues straight to the next step:** one click creates the single application and opens Step 2. The separate selection page and the confirmation page are gone; the old `/apply` URL now resumes the application or opens Step 1.
- **Homepage cards:** "Apply for University Admission / Education Funding / Both" already carry the choice, so they open Step 2 directly. The type is never asked twice.
- **Only relevant steps:**

| Application type | Steps |
|---|---|
| University Admission | Type → Personal → Academic → University and Programme → Documents → Review |
| Education Funding | Type → Personal → Academic → Funding Information → Documents → Payment Details → Review |
| Both | All of the above |

  Funding questions never appear for university-only applicants, and university questions never appear for funding-only applicants. A step that does not apply falls back to Step 1.
- **Saving:** every step has **Save and Continue**, which saves and opens the next relevant step, and **Save and exit**. Answers are reused from the profile.
- **Changing the type:** possible while the application is a draft, and nothing entered is lost. It is fixed after submission. There is still only one application per applicant (enforced by the database).
- **Payment Details:** kept as its own step for funding applications, because payment needs the verified bank or mobile money account.

## Applicant dashboard
- A welcome message and one main button: **Start Application**, **Continue Application** (opens the first step still missing something), or, after submission, the status.
- One status, progress, university admission status, education funding status, and "What to do next": missing or rejected documents and other required actions.
- **Admission documents** with download, once issued.
- **My Education Funding:**
  - requested, approved, allocated, paid to you, remaining, and the masked payment account
  - statuses: Under Review, Approved — Awaiting Funding, Partially Allocated, Fully Allocated, Awaiting Disbursement, Partially Disbursed, Fully Disbursed, Not Approved
  - allocation is never shown as payment
- **Moved off the dashboard:** the pathway cards, the duplicate applications table, the full documents table and the notification list. Documents are on the Supporting Documents page, including earlier uploads; notifications are under My account.

## Funding Management (automatic allocation)
- **Add Available Funding** sits on the Funding Management page.
  - Required: total amount received, currency, funding date, provider or source.
  - Optional: payment reference, pool, receipt, notes.
  - The contribution reference is generated automatically, and the money goes to the general pool of its currency unless a cycle pool is chosen.
- **Money counts only once verified:** a second administrator confirms it is in the account (maker-checker, unchanged). Several contributions are shown as one verified total.
- **Automatic allocation** runs as soon as money is verified, when funding is approved while money is waiting, and when the partial-allocation rule changes. It also runs from "Allocate now" on the waiting-list page.
  1. Only verified and approved applicants take part.
  2. They are taken in order of their original submission time.
  3. Each receives at most their approved amount.
  4. Allocation stops at zero balance.
  5. The others wait — nobody is rejected because money ran out.
  6. New money continues from the next applicant.
  7. Earlier allocations are never changed.
  8. With partial allocation turned off for a pool, the applicant who cannot be paid in full waits, and nobody behind them is funded first.
- **Records:** every run is recorded as an allocation batch with its lines, the allocations, applicant notifications and an `allocation_automatic` audit entry. Runs are serialized, so the same money can never be allocated twice.
- **Dashboard figures:** total received, total allocated, total disbursed, remaining available, and approved applicants awaiting allocation.
- **Table:** Applicant, Application date, Approved, Allocated, Disbursed, Status, plus place in the waiting list.
- **Payments are unchanged:** an administrator prepares the payment, a second administrator approves it, and the payment is recorded with its reference, amount and proof. Only then is it shown as disbursed.

## University Admissions (one-click letter)
- **List:** verified applicants by default ("All applicants" tab available). Columns: Applicant Name, Application Reference, University, Programme, Verification Status, Admission Status.
- **Issue Admission Letter:** one button fills the template from the verified record — name, reference, university, programme, qualification, intake, the university's decision details and the signatory. It shows the PDF on the same page.
- **Issuance:** a second senior administrator confirms issuance (maker-checker, unchanged). The applicant is notified and can download the letter from the dashboard.
- **Official letter vs status notice:**
  - The system chooses the **Authorized University Admission Letter** only when the university's written authorization is recorded **and** its acceptance is recorded.
  - Otherwise it issues the clearly labelled **Admission Status Notice**, which says it is not a university letter.
  - A letter cannot be prepared for an applicant who is not verified.
- **Sidebar:** Funding shows Funding Management, Provider Contributions and Disbursements. University Admissions shows University Admissions, Admission Decisions and Admission Documents.
- **Review queues:** these now show "Reviewing 4 of 20".

## Fixed while testing
Document and letter previews could not be shown inside the review pages, because the site forbids being framed. Previews now allow framing by this site only (`X-Frame-Options: SAMEORIGIN`, `frame-ancestors 'self'`); other sites still cannot frame them.

## Known limitations
- **There is no administrator two-factor authentication in this project.** It has never existed, so it could not be kept. It was not added; recommended as a separate change.
- **Two-person allocation is now automatic.** The old "prepare, then a second administrator approves" allocation step is replaced by automatic allocation, as requested. The second-administrator controls remain where the money and payments are decided: verifying received money, contribution corrections, payment approval and letter issuance. Batches prepared before v14 still need a different administrator, and automatic runs for that pool wait until they are decided.
- **SQLite only;** one application per applicant.

## Tests
`python -m unittest discover -s tests -v` → **177 tests, 0 failures, 0 errors**.
- New: `tests/test_v14_direct_apply_and_auto_funding.py` (11 tests). They cover:
  - Apply → Step 1, the choice continuing to Step 2, and only the relevant steps and questions per type
  - Save and Continue / Save and exit, changing the type keeping answers, the type fixed after submission, and no duplicate application
  - earlier links and applications still working
  - the owner's KES 300,000 example with partial allowed (100k / 80k / 100k / 20k / 0, balance 0, then more funding continuing to 90k / 70k with earlier allocations unchanged) and with partial not allowed (D waits)
  - approval allocating when money is waiting, payment shown only after it is recorded
  - minimal Add Available Funding with an automatic general pool
  - one-click letter with PDF contents, second-administrator issue, applicant download and notification
  - the official letter only with authorization and acceptance
- Updated for the requested behaviour changes: platform, v5, v7, v8, v9, v11, v12 and v13 tests.

Screens were checked at 1366 px and 390 px.

---

# Africa ScholarBridge — v13.0 update (2026-11-28): national ID front/back, review queues, simpler applicant pages

Work on the existing project. Nothing was pushed or deployed. `seed_data.py` was not run, and no data, table or file was deleted. The database change is additive (`migrations/20261128_document_review.sql`, applied automatically by `python database.py`). No new dependencies.

## National ID front and back
- The single "National Identity Card" upload is replaced by two required documents: **Front Side** and **Back Side**.
  - Each accepts JPG, JPEG, PNG or PDF.
  - Each shows its own status: Not uploaded, Uploaded — under review, Accepted, or Rejected — please replace.
  - Each has its own Preview, Replace and Remove actions. Remove only works before submission, and never on an accepted document.
- **Submission:** an application cannot be submitted until both sides are uploaded.
- **Rejections:** each side is accepted or rejected separately, and a rejection needs a reason. The applicant is notified and replaces only the rejected side; after submission, an accepted side cannot be changed.
- **History:** replaced or removed files are **no longer deleted** (earlier versions did delete the old file). The earlier version is kept in a private history, and administrators see "Earlier uploads" for each document.
- **Earlier applications:** applications with the earlier single ID upload keep it, labelled "earlier single upload". Those applicants are asked to add the missing sides, and the upload stays open for a missing required document even after submission.
- **Privacy:** previews are served only to the owner or to permitted staff. Files are never under a public URL, and previews are marked `no-store`.

## Review queues — how automatic next-item works
Settings and staff permissions decide which queues each administrator can open from **Documents → Document Verification**:

| Queue | What is reviewed |
|---|---|
| Personal information | Submitted applications not yet verified |
| National ID — front side | Pending front sides |
| National ID — back side | Pending back sides |
| Passport, academic and other documents | All other pending documents, including earlier single ID uploads |
| Funding applications | Verified applications awaiting a funding decision |
| University admission | Admission applications awaiting ScholarBridge processing |

1. **Start review** opens the **oldest pending item**; ties go to the lower record number. The top of the page shows **"Reviewing item X of Y"**, the applicant, reference, type, submission date and status.
2. The page shows the document with zoom (−, Fit, +) or an inline PDF, its earlier uploads, the applicant's details and their other documents.
3. The administrator chooses **Accept**, or **Reject…**, which opens a required reason box with **Confirm**. For funding, Accept means **Approve funding** with an approved amount (pre-filled with the requested amount, never more) and a reason. For admission, the buttons are **Ready for university** or **Request more information**; ScholarBridge never decides admission.
4. The decision is saved in the database first, with the administrator, time, application log, audit log and an applicant notification on rejection. **Only then** does the next pending item open.
5. When nothing is left, the page shows **"All items in this review queue have been processed."** with a button back to the dashboard.

**Safety:**
- Nothing is decided automatically.
- A failed save, such as a missing reason or an amount above the request, shows the same item again with what was typed, and nothing is saved.
- An item already decided by someone else, or by a double click, is never decided twice; the next item opens with a note.
- **Leave for later** moves on without deciding; that item stays pending and comes back at the end. No pending item is skipped.
- Permissions are enforced per queue (Support cannot review).
- Existing rules still apply: for example, funding approval still needs verification, and university decisions are recorded only in Admission Decisions.

## Applicant pages
- **Menu:** Home, Universities, Funding, Apply, My Applications, Contact, and Login / Register. When signed in, "My account" holds Notifications, My Profile and Logout.
- **My Applications** (dashboard):
  - Welcome message.
  - One simple status: Not Started, In Progress, Submitted, Under Review, Action Required, Approved, Rejected or Completed.
  - Progress bar.
  - University admission and funding status.
  - **What to do next**: for example "National Identity Card — Back Side missing: Upload the missing document", with a button to the exact document.
  - The longer sections (applications, funding, admission, documents, payment details, the latest three notifications) follow below.
- **Application form:**
  - Heading "Step X of N — Title".
  - **Previous** / **Continue** buttons.
  - Shorter documents page.
- **Homepage:** shorter text, plus a short "Who can apply" next to "How it works".

## Administrator pages
- **Sidebar:**
  - **Main:** Dashboard, Applications, Applicants.
  - **Documents:** Document Verification.
  - **Funding:** Funding Applications, Provider Contributions, Funding Allocation, Disbursements.
  - **University Admissions:** University Applications, Admission Decisions (new), Admission Documents.
  - **Management:** Universities, Funding Providers, Reports, Settings.
- **Dashboard cards:** Total Applications, Applications Awaiting Review, Documents Awaiting Review, Funding Available, Funding Awaiting Disbursement, University Admissions Awaiting Review.
- **To-do list:** a "Start review" button for each queue with pending items.
- **Application page:** front and back are listed separately, each with View, Download, **Accept** and **Reject** (with reason), Reopen review, and Earlier uploads.
- **Admission Decisions:** applicants waiting for the university's decision, each with a **Record decision** button, plus recently recorded decisions.

## Known limitations
- **There is still no administrator two-factor authentication in this project.** It has never existed, so it could not be "preserved". It was not added; recommended as a separate change.
- **Review position is per browser session:** "Reviewing item X of Y" counts this session's decisions plus what is still pending. If another administrator works the same queue at the same time, Y can change, but no item is ever decided twice.
- **"Personal information" acceptance does not require every document to be accepted first.** The review page shows the document statuses beside it.
- **Previews:** PDF preview relies on the browser's built-in PDF viewer; "Open full size" always works.
- **Unchanged infrastructure:** SQLite only; one application per applicant.

## Tests
`python -m unittest discover -s tests -v` → **166 tests, 0 failures, 0 errors**.
- New: `tests/test_v13_review_queue.py` (15 tests). They cover:
  - both ID sides separate and required, and submission blocked until both are uploaded
  - preview (inline, owner only), replace with history, remove before submission (file kept), remove refused after submission
  - only the rejected side to replace, and a missing side added after submission
  - a full queue run in order to "All items … processed"
  - reason required (input kept, nothing saved), stale or duplicate decisions ignored, leave for later
  - zoom and PDF preview
  - personal, funding (amount limit), decline, and admission queues
  - permissions, queue counts, applicant simple status and next action, and the admin dashboard queue tasks
- Updated for the new names and the front/back split: platform, v5, v7, v8, v10, v12 and the document-requirements tests.

Upgrade checked on a database created by v12 (with a single national ID): records unchanged, migration safe to run twice. Screens were checked at 1366 px and 390 px.

---

# Africa ScholarBridge — v12.0 update (2026-11-27): simplified administrator dashboard

v12 changes the admin interface only. There are no database changes, no new tables, no migrations and no new dependencies. Nothing was pushed or deployed. `seed_data.py` was not run, and no feature or record was removed.

## What changed
- **Sidebar navigation** on every admin page. It replaces the row of dropdown menus. Each function has exactly one entry, and entries you have no permission for are hidden.
  - **Main:** Dashboard, Applications, Students
  - **Funding:** Funding Applications, Provider Contributions, Funding Allocation, Disbursements
  - **Universities:** University Applications, Admission Documents, Universities
  - **Management:** Funding Providers, Reports, Administrator Settings
  - On phones the sidebar folds behind a **Menu** button.
- **Where less-used pages now live** (each still highlights the section it belongs to):
  - Funding pools and all allocation records → **Funding Allocation**.
  - Bank / mobile money verification and all disbursement records → **Disbursements**.
  - Document templates → **Admission Documents**.
  - Funding opportunities → **Funding Providers**.
  - Staff and roles, application cycles, funding pools, admission templates, bank directory, audit log, system capacity and earlier records → new **Administrator Settings** page.
- **Dashboard:**
  - Six cards, each linking to the matching list: Total Applications, Awaiting Review, Approved Funding, Available Funding, Awaiting Disbursement, Admissions Awaiting Review.
  - A **To do** list that shows only work that is actually waiting, each with one button: applications to review, funding decisions, contributions to verify, allocations to confirm, students waiting while money is available, bank details to verify, payments to approve, payments to record, university decisions pending, documents to issue.
  - The latest unread notifications.
  - All figures come from the database.
- **Funding Applications** (was Funding Management):
  - Five figures: received from providers, available, allocated, disbursed, students waiting.
  - Table columns: Applicant · Reference · Requested · Approved · Status (with queue position) · Review.
- **Provider Contributions:**
  - Totals first, then a short table with Approve / Reject buttons. Less common actions sit under "More".
  - The record form shows required fields first (marked *). Status, evidence, agreement reference and notes are under "Optional details".
  - Totals by provider and by cycle are folded away.
- **Funding Allocation** and **Disbursements:**
  - Short instructions, one clear status per student and clear buttons: *Prepare allocation*, *Allocate Funds*, *Record Payment*.
  - History sections are folded away.
- **University Applications:**
  - Counts for awaiting review, decision pending, accepted, documents ready to issue and documents issued. Each count is a filter.
  - A short table, with the rarer filters under "More filters".
- **Admission Documents** (new list): every generated document, drafts first, with PDF and Review links.
- **Applications** and **Students** tables: Applicant · Reference · Type · Status · Review, and Name · Email · Applications · Registered · View.
- **Application cycles:** a shorter introduction and fewer figures per cycle. Editing, creating a cycle, exceptions and history are folded away.
- **Confirmation and duplicate protection:**
  - A confirmation prompt appears before allocating funds, approving contributions or corrections, recording or approving payments, issuing or revoking documents, and cancelling an allocation.
  - POST forms cannot be submitted twice by double-clicking. The server's own duplicate checks are unchanged.

## Unchanged (preserved)
- All routes, permissions and maker-checker rules.
- Audit logs, encryption and masking, application cycles, reports, and the admission-document authorization rule.
- Student pages, except a smaller footer on admin pages only.

## Known limitations
- **There is still no administrator two-factor authentication in this project.** The request asked to preserve it, but it never existed. It was not added; recommended as a separate change.
- Pages that were not part of the main workflows keep their v11 layout inside the new sidebar: Reports, Audit log, Universities, Funding Providers, Bank directory and Capacity.
- SQLite only; one application per applicant (unchanged).

## Tests
`python -m unittest discover -s tests -v` → **151 tests, 0 failures, 0 errors**.
- New: `tests/test_v12_admin_dashboard.py` (13 tests). They cover:
  - sidebar sections and order, no duplicate entries, and every entry opening for Super Admin and Reviewer
  - correct section highlighting
  - Settings page links
  - dashboard figures matching independent SQL
  - the to-do list
  - simpler table columns
  - admission documents
  - required/optional form layout
  - confirmations and the double-submit guard
  - no sidebar for students or public pages
- Updated for renamed labels: `test_v10_admin_simplified.py`, `test_v11_funding_and_admissions.py`.
- The full admin journey (review, contribution, allocation, payment, admission decision, PDF issue and download) is still exercised by the v11 tests.

Screens were checked in a browser at 1366 px and 390 px wide.

---

# Africa ScholarBridge — v11.0 update (2026-11-26): fund allocation, provider contributions, university admissions

Follow-up to v10. Nothing was pushed to GitHub or deployed to Render. `seed_data.py` was not run. No table was dropped or recreated, and no user, application, university, provider, document, bank record or disbursement record is deleted. The database upgrade is additive and runs automatically on start-up (reference SQL: `migrations/20261126_funding_and_admissions.sql`). New dependency: `reportlab` (PDF generation), in `requirements.txt`.

## Part 1 — Funding

**Funding records per application.** Each application now stores the amount requested (taken from the applicant's own answer) and the amount approved, both in integer cents. Allocated, disbursed and outstanding amounts are calculated from the allocation and payment records. Nothing is recalculated without a record.

**Approving funding needs an amount.** When staff set funding to *Approved*, they enter the approved amount and currency. It cannot be more than the amount requested. Applications approved before v11 have no amount: their page shows a "Set approved amount" form, and they join the queue only after an amount is entered.

**Funding & payments → Funding Management** (`/admin/funding`)
- Totals per currency: requested, approved, contributed (verified), available, allocated, disbursed, remaining, and approved-but-not-allocated.
- Counts: applied, approved, allocated, and waiting for funds.
- A table of every funding application with its queue position, applicant, reference, date applied, requested, approved, allocated, disbursed, remaining, status and View.
- Filters: cycle, and the "waiting for funds" queue.

**Provider Contributions** (`/admin/contributions`)
- The **Record New Provider Contribution** form takes: provider, unique contribution reference, amount, currency, funding pool (a cycle pool or the general pool), received or pledged, date received, transfer reference, agreement reference, receipt/evidence file and notes. The recording administrator is saved automatically.
- Duplicate references are refused (not case-sensitive).
- Received money counts as available **only after a second administrator verifies it**. The person who recorded it cannot verify it. Pledged or unverified money never counts.
- Records are append-only. A verified contribution cannot be edited, moved or cancelled. Corrections are separate increase/decrease adjustments, and a second administrator must approve each one. A reduction can never make a pool's balance negative.
- The page shows totals received, received-but-awaiting-verification, available per pool, totals by provider and totals by cycle.
- Evidence files are stored privately and downloaded only through an admin route.

**Allocate Funding to Students** (`/admin/funding/allocate`)
- Money is allocated per pool, to approved applicants only, in order of **original submission time** (same time → lower record number first).
- A cycle pool serves only that cycle's applicants. The general pool serves any cycle. Currencies are never mixed.
- Nobody receives more than their approved amount, and the total never exceeds the verified available balance.
- The partial-allocation policy is set per pool (senior staff):
  - **Allowed** — the next applicant receives what is left.
  - **Not allowed** — that applicant waits, and nobody behind them is funded first.
- The preview shows each applicant's queue position, approved, already allocated, still needed, proposed amount and result (Full / Partial / Waiting), plus a "funds run out" message.
- **Prepare** stores a batch. A **different administrator** confirms it. On confirmation every figure is re-checked inside one serialized transaction (`BEGIN IMMEDIATE`). If the balance or queue changed, the batch is marked *Out of date* and nothing is allocated.
- Only one batch per pool can wait for approval.
- When new money arrives, the next batch continues the queue. Applicants who were partly funded get top-ups, and nobody is funded twice.
- Each allocation is a permanent record. Applicants are notified, and every step is audit-logged.

**Funding Disbursements** (`/admin/funding/disbursements`)
- A list of applicants with allocated funds: allocated, paid, awaiting payment, masked destination (method, bank or provider, last four digits only), detail verification status and payment status.
- The system does **not** send money and does not pretend to.
- Payment steps on the application page:
  1. One administrator prepares the payment.
  2. A second administrator approves it.
  3. Staff confirm the payment by recording the payment reference, the amount actually paid (it must equal the authorized amount), the date and **evidence (required)**.
- Failed payments (never paid) and reversed payments (paid, then returned) are recorded with a reason and optional evidence. The record is kept, and the money becomes payable again.
- Only one payment can be in progress per applicant. A payment can never exceed what is awaiting payment. A payment reference can be used only once.
- Encryption and masking of bank numbers are unchanged.

**Applicant dashboard → My Funding:** requested, approved, allocated (with date), disbursed (with date), remaining, and one status. The status is one of: Submitted, Under Review, Approved, Not Approved, Awaiting Funding, Partially Allocated, Fully Allocated, Ready for Disbursement, Partially Disbursed or Fully Disbursed. Applicants see only their own figures.

## Part 2 — University Admissions

**Admissions → University Admissions** (`/admin/admissions`)
- Lists applicants who chose University Admission or Both, with: reference, university, programme, qualification, date, academic background, admission status and document status.
- Filters: university, programme, cycle, status, and name or reference.

**The review page** shows personal, academic, university and programme details, plus the uploaded documents. It separates three things:
1. **ScholarBridge processing:** Under Review, Additional Information Required, Submitted to University, University Decision Pending, Applicant Withdrawn.
2. **The university's own decision:** Accepted by University or Rejected by University. It can only be recorded with the university's reference and decision date (not in the future), plus optional conditions, start date and evidence. It can no longer be typed in as a plain status.
3. **Admission documents.**

**Authorization rule.** Africa ScholarBridge never impersonates a university.
- An **Authorized University Admission Letter** can only be prepared and issued when both conditions are met:
  - the university's **written authorization** is recorded (reference, date and signed evidence uploaded), and
  - the university's **acceptance** is recorded.
- In every other case, only an **Admission Status Notice** can be produced. It is issued by Africa ScholarBridge without university branding and states on the page that it is NOT an admission letter from the university.
- A university's logo, signature or stamp can only be stored after authorization is recorded.
- If the authorization is withdrawn, a draft official letter can no longer be issued.

**Templates** (`/admin/admission-templates`, senior staff) are set per university: authorization status, reference, date and evidence, letterhead, address, contact, signatory name and title, wording with placeholders, logo, and signature/stamp.

**Document workflow:** prepare a draft (generated from stored data) → a **different senior administrator** reviews the PDF and confirms → issue → the applicant is notified → the applicant downloads it.
- Each document has a unique reference, issue date, issuer, status, version and verification code with a QR code.
- Drafts, rejected, revoked and superseded PDFs carry a "NOT VALID" watermark.
- Applicants can never download or see drafts.
- Revocation needs a reason.
- A correction creates a new version. The original is kept and marked *Superseded*.
- Every step is kept in the document history and the audit log.

**Public verification page** (`/verify-document?code=…`): shows whether a document is valid, revoked or replaced, with minimal details (initial of surname, no email or other personal data).

**My University Admission** (`/my-admission`, also linked from the dashboard): admission status, the university's decision and conditions, and downloads of the applicant's own issued documents only.

## Part 3 — Cycles
- Each funding pool can be tied to one cycle or to the general pool. Contributions go into a pool, so restricted (cycle) money is never used for another cycle.
- Totals are shown by cycle on Provider Contributions and Funding Management.

## Part 4 — Security
- Role-based access:
  - Funding pages need `manage_funding`.
  - The partial-allocation policy, issuing admission documents and admission templates need senior roles (Manager/Admin/Super Admin, per `permissions.py`).
  - Reviewer and Support roles get 403 on funding pages.
- Maker-checker controls cover:
  - contribution verification
  - contribution adjustments
  - allocation batches
  - disbursement approval
  - admission document issue
- Database transactions and serialization (`BEGIN IMMEDIATE`) protect allocation and payment preparation.
- The same CSRF protection is used on every new form.
- Private storage (`uploads/finance_evidence`, `uploads/admission_documents`, `uploads/admission_evidence`, `uploads/admission_templates`) is never under `/static`.
- Server-side validation; integer cents; no negative balances; no over-allocation; no duplicate payments.

## Known limitations (stated honestly)
- **The project has no administrator two-factor authentication.** It did not exist before v11 and was not added. Recommended next step.
- **Contributions recorded as "Received" before v11** were the system's available money. To keep existing balances unchanged they were marked *Verified* once, with the note "Recorded as received before v11; treated as verified. Review if needed." Please review them.
- **Approved amounts for earlier approvals.** Applications approved before v11 have no approved amount. Staff must enter it ("Set approved amount") before they join the queue. Existing allocations are kept.
- **Old one-allocation rule removed.** The old rule "one active allocation per application" (a database index) was replaced by a plain index so top-ups are possible. Only the index was removed, no data.
- **Manual allocation on the application page was removed.** All new allocations go through the queue. "Cancel latest allocation" is still available while nothing has been paid.
- **Failed/reversed payments** are stored as status *Cancelled* plus a *Failed*/*Reversed* outcome. The existing status list could not be extended without rebuilding the table.
- **Partial allocation off** stops the queue at the first applicant who cannot be paid in full, so nobody jumps the queue. Applicants behind them wait even if a smaller amount would fit.
- **Admission Status Notices** show the university's name as text only, never its branding.
- **Infrastructure:** SQLite only. One application per applicant (unchanged).

## Tests
`python -m unittest discover -s tests -v` → **138 tests, 0 failures, 0 errors**.
- New: `tests/test_v11_funding_and_admissions.py` (21 tests).
- Updated for the new rules: `test_platform_workflows.py`, `test_v5_centralized_workflow.py`, `test_v6_simplified_site.py`, `test_v10_admin_simplified.py`. These now use an approved amount, a second-admin verification, queue allocation, and payment evidence.

See `TEST_RESULTS.txt`.

---

# Africa ScholarBridge — v10.0 update (2026-11-26): simpler admin area

Follow-up to v9. Only admin screens changed; no database change; nothing pushed or deployed; `seed_data.py` not run. Nothing important was removed — less-used items moved into menus or collapsible sections, and every permission check is unchanged.

1. **Admin Dashboard**
   - The page now opens with **Needs your attention**: six clickable boxes that each open the matching list of applications. They are: To review & verify, Waiting for student, Funding decision needed, Approved — to be paid, Bank details to verify, and Payments in progress. Boxes a staff member's role cannot use are hidden.
   - The 17-number grid was replaced by a short **At a glance** panel. It shows students, submitted applications, admission / funding / both, funding approved/declined, admissions approved, amount allocated and amount paid.
   - The six most recent notifications are shown.
   - The open application cycle is shown under the title.
   - The funding steps and the system-capacity panel are now collapsible.
2. **Admin menu** — 14 links became 7. The top level is Dashboard, Applications and Cycles, followed by four dropdowns:
   - **Funding & payments:** contributions received, funding pools, allocations, bank & mobile-money verification, disbursements.
   - **Directory:** students, universities, funding providers, funding opportunities.
   - **Reports:** reports & exports, audit logs.
   - **Settings:** bank directory, system capacity, legacy records, staff roles.
3. **Applications list**
   - Quick tabs: All, To review & verify, Waiting for student, Funding decision needed, Approved — to be paid.
   - Main filters: search, application type, cycle and status. Seven less-used filters are under **More filters**.
   - The table is simpler: student (with reference and university), type, status, admission, verification, funding, cycle, and an Open button.
4. **Application page**
   - A **Next step** line tells staff what to do now. It follows the recorded state: verify → record the funding decision → allocate → verify bank details → start the payment → second approval and transaction reference.
   - Answers are grouped in collapsible sections, and answers from earlier form versions are in one collapsed section.
   - History is collapsed. "Whole application" was renamed "Request corrections or change status".

Tests: `python -m unittest discover -s tests -v` → **117 tests, 0 failures, 0 errors** (new: `tests/test_v10_admin_simplified.py`). See `TEST_RESULTS.txt`.

---

# Africa ScholarBridge — v9.0 update (2026-11-26)

Small follow-up to v8. Nothing pushed or deployed; `seed_data.py` not run; no database change.

1. **My Dashboard → start an application directly.** The three cards under the overview are now *Apply for University Admission*, *Apply for Education Funding* and *Apply for Both*. Clicking one starts that application straight away (Step 1; for funding-only, Personal Information). *Apply for Both* creates one application covering admission and funding together. If the applicant already has an application, they continue it; an existing application is never switched to another type without confirmation.
2. **Admission-letter upload removed.** "Upload University Admission Letter" no longer appears for any pathway and new uploads of it are refused. Letters uploaded earlier stay stored, downloadable and visible to staff ("kept on record"). The empty "Documents not needed" list was removed. Document list now: National Identity Card (Required), Upload KCSE Certificate (Optional), Passport (Required), Passport Photographs (Required), Student Visa (Required), Other Supporting Document (Optional).

Tests: `python -m unittest discover -s tests -v` → **113 tests, 0 failures, 0 errors** (new: `tests/test_v9_dashboard_and_documents.py`; four earlier tests updated for the removed letter). See `TEST_RESULTS.txt`.

---

# Africa ScholarBridge — v8.0 update (2026-11-26): Academic Background, funding steps, documents

Built on v7. Nothing pushed or deployed; `seed_data.py` not run; **no database migration was needed** (answers are stored in the existing application/profile records; nothing is deleted).

## 1. Academic Background (new form)
- **Current level of education** now offers exactly, in this order: Secondary School Completed, Certificate, Diploma, Undergraduate Degree, Postgraduate Diploma, Master's Degree, Doctorate (PhD), Other. Primary School / Secondary School / High School are not offered.
- Selecting a level immediately shows only that level's questions (as specified in the brief: text fields for names/programmes, country dropdowns, year dropdowns, select lists for the fixed answers). Required questions carry a red asterisk; the one optional question (overall grade/result) is labelled **(Optional)**.
- Each input is named after its level, and hidden levels' inputs are disabled, so only the selected level is read, validated and saved — even without JavaScript. When an applicant changes level, the previous level's answers are cleared from their current academic details.
- Incomplete answers can be saved; required questions and dropdown/year/country values are checked again before submission (also: completion year not before start year; completed years not in the future).
- Institution names stay typed by the applicant (never chosen from the university directory). A hint explains to choose the level reached *now* (e.g. *Secondary School Completed* to apply for a Bachelor's).
- Answers appear by their level's labels on the Review page, the admin application page and My Profile; they are shared with the profile so they are entered once.
- **Existing records:** unambiguous older values are renamed (*Undergraduate / Bachelor's Degree* → *Undergraduate Degree*, *PhD / Doctorate* → *Doctorate (PhD)*). *High School* and *Vocational / Technical* are not guessed: the applicant sees "Your earlier answer was …" and picks the right level. Earlier answers (field of study, institution status, admission status, etc.) are kept on record and shown to staff under earlier answers.
- *Intended intake* (month/year) — previously asked in the academic step — moved to Step 1 for admission applications, because it describes the study the applicant intends, not their current education.

## 2. Education Funding: no Step 1
Funding-only applications now have six steps: Personal Information → Academic Background → Funding Information → Supporting Documents → Disbursement Details → Review and Submit. The "you do not choose a funding provider" notice moved to the Funding Information step. Admission and Both still start with the university choice.

## 3. Supporting documents — one list for all three pathways
| Document | Requirement |
|---|---|
| National Identity Card | Required |
| Upload KCSE Certificate | Optional |
| Upload University Admission Letter | Optional |
| Passport | Required |
| Passport Photographs | Required |
| Student Visa | **Required** (new) |
| Other Supporting Document | Optional |

The visa-status question was removed (the visa is now simply a required upload). Existing uploads stay stored and accessible.

## Tests
`python -m unittest discover -s tests -v` → **110 tests, 0 failures, 0 errors** (see `TEST_RESULTS.txt`). New: `tests/test_v8_academic_and_documents.py` — all eight levels individually (correct questions shown, others hidden and disabled, required validation, dropdown/year/country validation, save and reload, navigating away and back, switching level, hidden answers ignored, display in review/admin/profile, earlier records), funding-only steps, and the document list for each pathway. Earlier tests that used the old academic fields or document rules were updated or replaced (listed in the test files).

---

# Africa ScholarBridge — v7.0 update (2026-11-26)

Small follow-up to v6 (details of v6 below). Nothing pushed or deployed; `seed_data.py` not run; no database change at all in v7 (no migration).

1. **Homepage options go straight to the application.** *Apply for University Admission*, *Apply for Education Funding* and *Apply for Both* now link to `/apply/start/admission`, `/apply/education-funding` and `/apply/start/both`. A visitor is taken to registration (or can log in), and right after registering lands on **Step 1** of that application — no extra choice or confirmation page. Choosing an option on `/apply` behaves the same. A signed-in applicant continues their application at Step 1. An existing application is never switched to another pathway silently: if it lacks the chosen part, the applicant is sent to `/apply?pathway=both` to confirm.
2. **Banner added** at the top of the homepage (`static/images/africa-scholarbridge-banner.webp`, plus a smaller 1040 px version for phones; converted from your PNG for faster loading), with descriptive alt text.
3. **Funding page lists the providers.** The "funding provider directory" link was removed; the provider list (name + "Registered provider", search by name, pagination) is now shown directly on the Funding page under *Funding providers*. Old `/providers` and `/providers/<id>` links redirect to that section.
4. **My Profile is separate from My Dashboard.** *My Profile* (`/profile`, new menu item) holds Personal Information, Academic Profile and Account Settings (password). *My Dashboard* keeps the overview, applications, documents, financial information and notifications. Saving personal or academic details or changing the password returns to My Profile.

Tests: `python -m unittest discover -s tests -v` → **108 tests, 0 failures, 0 errors** (new: `tests/test_v7_updates.py`; tests that read `/providers` or expected profile sections on the dashboard were updated). See `TEST_RESULTS.txt`.

---

# Africa ScholarBridge — v6.0: Simplified site, two-cycle calendar, original 120 universities (2026-11-25)

Built on v5 in the existing Flask / Jinja2 / sqlite3 architecture (no React, Node, npm or new JavaScript). Earlier reports are in `docs/`. Nothing was pushed to GitHub or deployed; `seed_data.py` was not run; no database was deleted, reset or recreated; migrations are additive; the ZIP contains no secrets, databases or uploads.

## Summary of changes

1. **Funding Providers** (`/providers`): a plain list. Each entry shows only the provider name and "Registered provider" — no descriptions, categories, regions, logos, badges, profile links or programme information. The page keeps a short line ("You do not apply to providers. All applications go through Africa ScholarBridge."), the *Apply for Education Funding* button, search by name and pagination. Old provider-profile links (`/providers/<id>`) now redirect to the list.
2. **Homepage** reduced to: navigation, headline, three options (University Admission / Education Funding / Both), a four-line "How it works", the current cycle dates, one *Apply Now* button and the footer. Removed: featured universities, partner logos, programme cards, step grid, FAQ and the repeated call-to-action.
3. **Exactly two annual cycles**, shared by admission and funding:
   - First cycle: applications **1 October – 31 December**; funding disbursement and admission letters **January–March** (following year).
   - Second cycle: applications **1 April – 30 June**; funding disbursement and admission letters **July–August**.
   The years are worked out from today's date: the current and next standard cycles are created automatically (never past cycles, at most one first and one second cycle per year). The active cycle is detected from the configured dates; when nothing is open, every page shows the next opening date. Administrators can change every date — including the new admission-letter period — on **Admin → Cycles** without code changes; changes are logged.
4. **University pages** (list and each university) explain that applications are submitted through Africa ScholarBridge, the October–December / January–March and April–June / July–August periods, that these are Africa ScholarBridge processing periods (not university deadlines) and that each university keeps full authority over admission. No deadlines or admissions are promised.
5. **Funding page** (`/opportunities`, nav label "Funding") shows both cycles with their disbursement periods and explains: review and verification, allocation only from funds received and available, no guarantee, payment directly to the applicant's own verified bank or mobile-money account, and that each payment is recorded with date, amount, payment method and transaction reference. Programme listings were removed from this page.
6. **Payment records**: each new disbursement now stores its **payment method** (e.g. "Mobile Money — M-PESA", "Bank Account — Equity Bank"). The applicant's *Payment history* shows amount, date, method, transaction reference and status ("Being processed" → "Paid" only after the payment is completed and approved by a second administrator). Existing controls are unchanged: allocation only from received funds, maker-checker approval, encrypted and masked account numbers.
7. **Original 120 universities restored** — see below.
8. **Navigation**: Home, Universities, Funding, Apply, Contact, Login (+ Register). Signed-in students: My Dashboard, Universities, Funding, My Application, Notifications, Contact, Logout. Footer: Contact, Help, Privacy Policy, Terms of Use, Security & Scam Alerts, Staff Login. All existing routes still work (About, Help, provider directory and old programme links remain reachable).
9. Applicant dashboard now also shows the expected **admission-letter period** for admission applications, next to the expected disbursement period.

## The original 120 universities

- **How they were identified:** `university_directory_seed.json` holds the original directory — exactly 120 records, numbered 1–120 (`source_number`), 24 each in Australia, Canada, Germany, the United Kingdom and the United States. The v3 release (my earlier update) added seven example African universities from `university_directory_africa_seed.json` without source numbers: University of Nairobi, Kenyatta University, Strathmore University, Makerere University, Uganda Christian University, University of Ghana, Kwame Nkrumah University of Science and Technology. These were also the universities featured first on the homepage.
- **What the update does:** the seven are no longer seeded (the extra seed file was removed). On existing databases they are **hidden (`is_active = 0`), not deleted**, and only if the record is unchanged since v3 (no description, website, logo or programmes) and no application references it. A referenced or edited one stays visible and is listed in `app_settings['v6_university_directory']` for you to review. An administrator can re-activate any of them in Admin → Universities. IDs, relationships and application references are untouched. Any university an administrator added manually is not touched.
- Result on a fresh database and in the tests: **exactly the original 120 are active**; search and pagination work; no universities appear on the homepage.

## Database migration (`_v6_two_cycles_and_directory_migration`, reference `migrations/20261125d_two_cycles_and_directory.sql`)

Additive and idempotent: two new columns on `application_cycles` (admission-letter period), one on `application_disbursements` (payment method); the two v5 seed cycles are moved to the v6 calendar only if they still hold the exact v5 values (an administrator's edit is never overwritten); the university step above runs once. No row is deleted.

## Testing (run in this build)

`python -m unittest discover -s tests -v` → **102 tests, 0 failures, 0 errors** (see `TEST_RESULTS.txt`). The ZIP was also extracted to a new folder, where the suite was run again, `python database.py` was run on a new database, and the app was started and its pages requested.

| v6 test item | Tests (`tests/test_v6_simplified_site.py` unless noted) |
|---|---|
| 1 Homepage simple | `test_homepage_is_simple` (test_v5 file) |
| 2 Provider entries: name + "Registered provider" only | `test_provider_entries_show_only_name_and_registered_provider` |
| 3 No provider selection or provider application links | same; `test_applicant_cannot_select_a_provider_or_programme`, `test_no_application_links_on_provider_cards` |
| 4 First cycle 1 Oct – 31 Dec | `test_first_cycle_opens_october_and_closes_31_december` |
| 5 Second cycle 1 Apr – 30 Jun | `test_second_cycle_opens_april_and_closes_30_june` |
| 6 Disbursement periods displayed | the two tests above; `test_funding_page_explains_cycles_and_direct_payment` |
| 7 Admission-letter periods displayed | `test_university_pages_explain_cycles_and_letters`, `test_dashboard_progress_tracker_and_cycle_notice` |
| 8 All three pathways | `test_all_three_pathways_submit` |
| 9–10 Original 120, no added universities | `test_directory_retains_the_original_120_and_nothing_else`, `test_migration_hides_only_untouched_unreferenced_v3_additions`, `test_directory_is_exactly_the_original_120` |
| 11 Dashboards and admin workflows | full carried-over suite incl. link crawls |
| 12 Bank / mobile-money disbursement records | `test_payment_history_records_method_and_is_paid_only_after_confirmation`, maker-checker tests |
| 13 Data and uploads preserved | v6 migration test (row counts, documents, application references) and the v2/v3/v4 upgrade tests |

Also: next opening date when closed, year roll-over with never a third cycle, admin-configurable dates.

**Existing tests changed** because the rules changed: tests that used the seven v3 universities now use universities from the original 120 (and, as Kenyan applicants studying abroad, also upload a passport); the v5 January/June cycle tests were replaced by the v6 calendar tests; the v5 January notice text, provider-count and programme-listing assertions were replaced; the navigation test now expects the simplified menu.

## Notes and limitations

- The v5 "January Funding Cycle" notice wording was replaced by the two-cycle table, because its dates (single January disbursement, June opening) conflict with the new calendar.
- Internally the cycle type column still stores `January` (first cycle) and `June` (second cycle); changing the stored values would need a table rebuild. Everything users and staff see says "First cycle"/"Second cycle".
- Unchanged from v5 (still for your decision): one application per applicant (the database's `UNIQUE(student_id)`), so a student cannot file a separate application in a later cycle; the data layer is SQLite only and has not been tested on PostgreSQL.
- Verified locally only; not tested on Render or with your production data, so not claimed production-ready.
