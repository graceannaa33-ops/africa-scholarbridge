# Guide for staff

Log in at `/admin/login`. You see only what your role allows. Change the first password under **My account**.

| Role | For |
|---|---|
| Support | Read applications, answer messages and support requests |
| Reviewer | Also review documents and applications, prepare university applications |
| Manager | Also bank details, funding, universities, scholarships, reports |
| Admin | Also payments, students' accounts, settings, admission documents |
| Super Admin | Also staff accounts |

## A student with several applications

A student can apply once for each opportunity. Use **Opportunity** and **Status** above the application list. Each application has its own page, documents, decisions and history; nothing done on one changes another. The page names the student's other applications, so you can see when somebody asks for funding in two of them.

## Every day

The **Dashboard** lists what is waiting. Open the items under **To do** from top to bottom.

1. **Document Verification**: accept, or reject with a reason the student can act on.
2. **Support Requests** and **Messages**. Anyone can send a support request, so never share account details there. Use Messages for a student's own application.

## Funding

1. **Provider Contributions**: record money that has really arrived. A second person verifies it.
2. Verify the application, then approve an amount with a reason.
3. The system allocates verified money in the order of submission.
4. Verify the bank or mobile money details.
5. **Disbursements**: one person prepares the payment, another approves it. Record it as paid only after the bank confirms it.

Only money received and verified can be allocated. These controls cannot be skipped.

## University placement

1. Review the application and set **Preparing University Application**.
2. Send it to the university outside the website, then **record the submission** with date and channel. Only this makes it "Submitted to University".
3. Record the university's decision with its reference and date, then upload the official letter after checking it.

The university part cannot be prepared or sent while the passport is missing or rejected. The student visa never holds it up: ask for it after the offer.

## Passports, visas and GTDC records

| Application | Needed before it can be submitted |
|---|---|
| Education Funding | Passport |
| University Admission | Passport (student visa optional) |
| Both | Passport (student visa optional) |

Applications submitted before v26 keep their earlier rules. The system refuses what is clearly unrelated, expired or somebody else's. **Nothing is accepted automatically.** Under **Document Verification → Passport, academic and other documents** you see one of these:

- **Recognised as Passport or Visa**: still check that it is genuine.
- **Needs a manual check**: the reader was not sure. The note says why.
- **PRIVATE APPLICATION-ASSISTANCE RECORD**: a GTDC record.

For a GTDC record:

1. Open the GTDC verification page from the notice and enter the verification reference.
2. Compare the name, date of birth, ID number, record number, issue date and expiry date with the document and the application.
3. Read the notes, for example "The file was changed after it was created".
4. Everything matches: tick **I checked this record with GTDC** and accept. Your name and the time are recorded.
5. Not found, or a detail differs: reject it with a reason the student can act on.

A GTDC record is not a government-issued passport or visa and is not valid for travel. Never send it to a university as one. Ask the student for the real document as soon as it exists.

## Scholarships

- **Once a month** open **Scholarships → Check again** and compare each record with the provider's own page.
- Students see only OPEN scholarships, without dates. The others stay in the staff list and appear to students on the day they open.
- With both dates the status changes by itself. OPEN without dates lasts 45 days and then needs a new check.
- Add one by hand or import a CSV file. Nothing reaches students before you verify it. The source address is for staff only.
- **Student Interest** shows who follows which scholarship. It is not an application.

## Website

- **Website Content**: founding year, introduction, photographs. Use pictures you may publish, with the permission of the people in them.
- The figure of 500,000 students stays hidden until you record which documents support it and confirm it.
- **Application Cycles**: the dates students see everywhere.

## Email

**Settings → Email delivery** shows whether email is set up, sends a test to you, and lists welcome emails that failed, with a button to try them again.

## Staff accounts

**Staff and Roles** (Super Admin): add a person, change a role, switch access off when someone leaves. Give everyone their own account. At least two people with a finance role are needed for payments.

Everything important is in **Audit Logs**. Read it every month.


## Admission letters from universities (v27)

Who: Reviewer and above can upload and issue. Admin and above can withdraw a letter.

1. Record first that the application was sent: University Admissions > the student > Submission to the university.
2. **Admission Letters > Upload University Admission Letter.** Choose the student, or let the site find the student from the letter. PDF, JPG or PNG, up to 8 MB.
3. **Compare.** The page shows the original beside a table: name, date of birth, email, reference, university and programme. Reference and dates read from the letter are filled in; correct them if needed. The student's own details are never changed.
4. Red means different. Wrong student? Open "This letter belongs to another student" and move it. Right student? Write why. A letter that names another application can only be moved.
5. Tick both confirmations and press **Issue to the student**. The student sees the original letter, gets one email and one notification, and the status becomes Admission Letter Received.

The same page shows whether the email left, whether the student opened, downloaded and confirmed the letter, and the full history. **Send the notice again** sends another email. To correct a wrong letter, upload the right one and give the reason; the earlier one stays in the record.

**Visa progress** is on the admission record. Students report their own steps. Staff choose a step and write how they know. Never record an approval from hearsay: only the immigration authority decides.

## Records from the earlier website (v27.1)

Settings > **Earlier records** shows funding applications, documents, visa requests and visa payments from the website before the present one. Finance roles only, read only. Students who paid a visa fee are listed first, so open requests can be finished or refunded outside the site. Opening a file is written in the audit log.

## Two-step login, emails and backups (v27)

- My account > Two-step login: set it up, keep the recovery codes.
- Settings > Email delivery: "Not certain" needs a decision by a person. [What each status means](PRODUCTION_CONFIGURATION.md#email).
- Settings > Backups (Super Admin): download one every week.


## The dashboard (v27.2)

- **Needs attention**: your work, overdue first. Overdue means waiting more than 3 days (`OVERDUE_DAYS` in `work_steps.py`).
- **Applications that need action**: the ones that wait longest. The button opens the right place.
- **Where all applications stand**: needs action, waiting for others, completed. Press a line to see the list.
- **Your completed work**: what you recorded in the last 7 days. Others do not see it.
- **What you can do**: the work of your role, and what other staff do.
- **Totals and weekly figures** are folded at the bottom. Money appears only for finance roles.

The page updates itself every minute. It never extends your login and never approves anything. "Mark all read" clears only the notifications that your role can see. In **Applications**, use the tabs, search, filters and "Sort by".
