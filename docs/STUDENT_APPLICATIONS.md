# Student Application System

> **Superseded (2026-11-25):** the pathway choice described below has been replaced by one centralized seven-step application. See [CENTRALIZED_WORKFLOW.md](CENTRALIZED_WORKFLOW.md). Existing records with the `international` or `both` pathway are kept and still display all their saved answers.

## What changed

The new student application system is integrated into the existing Flask/Jinja2/SQLite application. It adds three pathways: Education Funding, International Studies, and Both. A student has one application record, so returning to choose a pathway updates the existing draft rather than creating a duplicate.

The schema upgrade is additive. It creates `student_applications`, `application_documents`, `application_status_history`, and `application_admin_notes`; it does not drop or recreate student accounts, administrators, scholarship providers, opportunities, or historical records. `database.init_db()` applies the schema automatically at startup. The equivalent SQL is in `migrations/20261116_student_applications.sql`.

## Student workflow

1. Sign in to the existing student account.
2. Open **My Dashboard** and choose **Start application**.
3. Select Education Funding, International Studies, or Both.
4. Complete the applicable sections and save progress.
5. Upload documents individually (PDF/JPG/JPEG/PNG, maximum 8 MB each).
6. Review the dashboard, replace documents if needed, and submit the declarations.

The Both pathway shares one personal-information section and one combined academic-background section. Funding and international study questions/statements remain separate. The application dashboard displays its reference, status, completion estimate, checklist, document statuses, and status history.

## Administrator workflow

Sign in through the existing administrator account and open **Student Applications** in the admin navigation. Administrators can filter/search applications, inspect submitted information, securely download files, verify/reject documents with a reason, update application status, and add internal notes. Status/document changes are recorded and student dashboard notifications are created. Email notices use the existing `MAIL_*` environment configuration and contain no application or document contents.

## Security and storage

- Uploads are stored under `UPLOAD_ROOT/student_applications`, outside the public `static` directory.
- Each stored filename is generated randomly; the original filename is retained only as display metadata.
- Extension and file-signature checks are performed; each file is capped at 8 MB.
- Student document downloads are scoped to the signed-in student's own application; admin downloads require the existing admin role.
- Existing global CSRF protection is used for every state-changing form.
- Student application access uses the existing `login_required` guard; administrative access uses `admin_required`.
- No payment, visa-processing or application-fee workflow is introduced.

For production, set `UPLOAD_ROOT` to durable private storage with restrictive filesystem permissions and back it up separately from the SQLite database. Do not expose this directory through a static web server. Keep `SECRET_KEY` and mail credentials in environment variables.

## Local installation (Windows)

From the project directory:

```bat
py -m venv .venv
.venv\Scripts\activate
py -m pip install -r requirements.txt
py app.py
```

Open `http://127.0.0.1:5000` in your browser. The existing SQLite database is retained; the new tables are created automatically on startup. For a fresh local installation, the existing registration flow can create a student account. Do not delete `database\scholarbridge.db` if it contains accounts or records you need to preserve.

## Tests

Run:

```bat
py -m unittest discover -s tests -v
```

The application schema tests use a temporary SQLite database and check the three pathway values, one-application-per-student constraint, invalid pathway rejection, and supporting document/audit tables. The existing university-directory regression tests remain included.

## Education and financial form updates

The education background form no longer includes Academic Performance/GPA, Grading System, University Education History, or Additional Academic Information. Country of Institution is selected from the active university directory's country list. After saving the selected country, the University Selection dropdown lists only universities associated with that country; native dropdown keyboard search can be used to find a country or university. The financial form uses selection fields for the existing financial questions and no longer includes Explanation of Financial Need. Parent/Guardian Occupation and Annual Household Income remain optional.

## Mandatory document policy update

See [MANDATORY_APPLICATION_DOCUMENTS.md](MANDATORY_APPLICATION_DOCUMENTS.md) for the precise checklist. All pathways require five uploads: KCSE Certificate, Current University Admission Letter, Passport, Passport Photographs, and Student Visa. The generic “Academic record for your current or most recently completed level” upload has been removed and is not required for submission. Final submission is blocked only when one of the five required documents is missing or its private stored file is unavailable.

The upload endpoint validates PDF/JPG/JPEG/PNG extensions, file size (8 MB maximum), and file contents server-side. Rejections require an administrator reason and notify the student so the relevant document can be replaced. No database migration is required.
