"""End-to-end tests: University Admission, Education Funding and combined pathways.

Uses Flask's test client with a temporary SQLite database and upload folder;
production data is never touched. Run with:  python -m unittest discover -s tests

Numbers in brackets refer to the testing checklist in the November 2026 brief.
"""
import io
import json
import os
import re
import sqlite3
import tempfile
import unittest
from datetime import date
from pathlib import Path

from pypdf import PdfWriter

_TMP = tempfile.TemporaryDirectory()
os.environ["DATABASE_PATH"] = str(Path(_TMP.name) / "workflow.sqlite")
os.environ["UPLOAD_ROOT"] = str(Path(_TMP.name) / "uploads")
os.environ.setdefault("APP_ENV", "development")
os.environ.pop("BANK_DATA_ENCRYPTION_KEY", None)

import database  # noqa: E402
database.DB_PATH = os.environ["DATABASE_PATH"]
import app as app_module  # noqa: E402
import pathways  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

APP = app_module.app
APP.config["TESTING"] = True
THIS_YEAR = date.today().year
REMOVED_ACADEMIC_LABEL = "Academic record for your current or most recently completed level"
PAYMENT_CREDENTIAL_FIELD = re.compile(r'name="[^"]*(pin|cvv|otp|password|card_number)[^"]*"', re.I)


def _pdf_bytes():
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _main(html):
    return html[html.index('<main id="main">'):html.index("</main>")]


def _db():
    conn = sqlite3.connect(database.DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _one(sql, args=()):
    conn = _db()
    try:
        return conn.execute(sql, args).fetchone()
    finally:
        conn.close()


def _ensure_always_open_test_cycle():
    """Keep this suite independent of the real calendar: one test-only cycle with no dates is always
    accepting submissions. Cycle-date behaviour itself is tested in test_v5_centralized_workflow.py."""
    conn = _db()
    conn.execute("""INSERT OR IGNORE INTO application_cycles(code, name, cycle_type, year, notes)
                    VALUES('TEST-OPEN', 'Test cycle (always open)', 'June', 2099, 'tests only')""")
    conn.commit()
    conn.close()


_ensure_always_open_test_cycle()
# Most workflow tests use a request of KES 150,000, made before the v19 limit existed. The limit itself is
# tested with its real value in tests/test_v19_owner_changes.py.
REAL_TRAVEL_CHECK = app_module.travel_check.check  # v24: the sample files of the other tests are not passports
app_module.travel_check.check = lambda key, *_a: {"kind": "Passport" if key == "passport" else "Visa", "reference": None, "expires": None, "verify": None}
OWNER_MAX_AMOUNT = app_module.MAX_AMOUNT_REQUESTED
app_module.MAX_AMOUNT_REQUESTED = 1_000_000
_counter = {"n": 0}


def _unique(prefix):
    _counter["n"] += 1
    return f"{prefix}{_counter['n']}"


def where(response):
    """The address of a redirect without the application it names (v27.4.1)."""
    return re.sub(r"\?application=\d+&", "?", re.sub(r"[?&]application=\d+(?=#|$)", "", response.headers["Location"]))


class Client:
    """Test client that adds the CSRF token to every POST."""

    def __init__(self):
        self.c = APP.test_client()
        self.keep_token()

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def post(self, url, data=None, **kw):
        data = dict(data or {})
        data["csrf_token"] = "test-token"
        return self.c.post(url, data=data, **kw)

    def upload(self, key, content=None, name=None):
        return self.c.post("/application/documents", data={
            "csrf_token": "test-token", "document_key": key,
            "document": (io.BytesIO(content or _pdf_bytes()), name or key + ".pdf")},
            content_type="multipart/form-data")

    def keep_token(self):
        with self.c.session_transaction() as s:
            s["_csrf_token"] = "test-token"


def make_admin(role="Super Admin"):
    email = _unique("admin") + "@example.org"
    conn = _db()
    uid = conn.execute("INSERT INTO users(email,password_hash,role) VALUES(?,?, 'admin')",
                       (email, generate_password_hash("admin-password-123"))).lastrowid
    conn.execute("INSERT INTO admins(user_id,full_name,admin_role) VALUES(?,?,?)", (uid, "Staff " + role, role))
    conn.commit()
    conn.close()
    client = Client()
    r = client.post("/admin/login", {"email": email, "password": "admin-password-123"})
    assert r.status_code == 302 and "/admin/dashboard" in r.headers["Location"], r.status_code
    client.keep_token()
    return client


def register_student(client=None):
    client = client or Client()
    email = _unique("student") + "@example.org"
    r = client.post("/register", {"first_name": "Amina", "last_name": "Wanjiru", "email": email, "phone": "0712 345 678",
                                  "country": "Kenya", "password": "student-pass-1",
                                  "confirm_password": "student-pass-1"})
    client.keep_token()
    return client, email, r


def start(client, slug, university="University of Oxford"):
    """v15 workflows: University Admission and Both select a university in the directory first;
    Education Funding goes straight to the application."""
    client.post("/apply", {"pathway": slug})
    if slug in ("admission", "both"):
        client.post(f"/universities/{university_id(university)}/select", {"pathway": slug})
    client.keep_token()
    return client.post("/application/start")


def university_id(name="University of Oxford"):
    conn = _db()
    row = conn.execute("SELECT id FROM universities WHERE name=?", (name,)).fetchone()
    conn.close()
    return row["id"]


def application(email):
    conn = _db()
    row = conn.execute("""SELECT a.* FROM student_applications a JOIN students s ON s.id=a.student_id
                          JOIN users u ON u.id=s.user_id WHERE u.email=?""", (email,)).fetchone()
    conn.close()
    return row


def make_programme(title=None, open_=True, org_name=None):
    conn = _db()
    if org_name:
        org = conn.execute("SELECT id FROM organizations WHERE name=?", (org_name,)).fetchone()[0]
    else:
        org = conn.execute("SELECT id FROM organizations WHERE COALESCE(is_platform,0)=0 ORDER BY id LIMIT 1").fetchone()[0]
    program = conn.execute("SELECT id FROM funding_programs WHERE organization_id=?", (org,)).fetchone()
    program_id = program[0] if program else conn.execute(
        "INSERT INTO funding_programs(organization_id,name) VALUES(?, 'Test programme group')", (org,)).lastrowid
    close = f"{THIS_YEAR + 1}-12-31" if open_ else f"{THIS_YEAR - 1}-01-31"
    opp = conn.execute("""INSERT INTO funding_opportunities(program_id,title,funding_type,education_levels,fields,
                              eligible_countries,coverage,close_date,is_open,is_demo,verification_status)
                          VALUES(?,?,?,?,?,?,?,?,?,0,'Pending')""",
                       (program_id, title or _unique("Programme "), "Scholarship", "Undergraduate",
                        "Computer Science", "Kenya", "Tuition", close, 1 if open_ else 0)).lastrowid
    conn.commit()
    conn.close()
    return opp


PERSONAL = {"Full Legal Name": "Amina Wanjiru", "National ID Number": "12345678", "Date of Birth": "2004-05-01", "Citizenship": "Kenya",
            "Country of Residence": "Kenya", "Phone Number with Country Code": "+254712345678",
            "Email Address": "amina@example.org", "Residential Address": "P.O. Box 1, Nairobi"}
_SEC = "secondary-school-completed__"
ACADEMIC_SECONDARY = {"Education Level": "Secondary School Completed",
                      _SEC + "Current or Previous Institution": "Alliance Girls High School",
                      _SEC + "Current Institution Country": "Kenya", _SEC + "Secondary School Qualifications": "KCSE",
                      _SEC + "Year Completed": str(THIS_YEAR - 1), _SEC + "Overall Grade": "B+",
                      _SEC + "Certificate Available": "Yes", _SEC + "Results Available": "Yes"}
FUNDING = {"Type of Financial Assistance Requested": "University Tuition Support", "Amount Requested": "150000",
           "Currency": "KES", "Household Financial Situation": "Low income",
           "Main Source of Financial Support": "Parent(s)/Guardian(s)"}
BANK = {"disbursement_method": "Bank Account", "account_holder_name": "Amina Wanjiru", "bank_country": "Kenya",
        "bank_id": "manual", "bank_name_manual": "Example Bank Kenya", "account_number": "0123 4567 8901",
        "account_type": "Savings", "currency": "KES", "ownership_confirmed": "yes"}


def complete(client, slug, opportunity_id=None):
    """Complete every step of the given pathway (does not submit)."""
    choices = {}
    if slug in ("admission", "both"):
        choices.update({"Country of Institution": "United Kingdom", "University Selection": "University of Oxford",
                        "Course/Programme Other": "BSc Computer Science",
                        "Intended Study Level": "Undergraduate / Bachelor's Degree", "Mode of Study": "Full-time"})
    if slug in ("funding", "both"):
        choices["consider_any"] = "yes"
        if opportunity_id:
            choices["programme_ids"] = str(opportunity_id)
    client.post("/application/form?step=choices", choices)
    client.post("/application/form?step=personal", PERSONAL)
    client.post("/application/form?step=academic", ACADEMIC_SECONDARY)
    if slug in ("funding", "both"):
        client.post("/application/form?step=funding", FUNDING)
    # v8: the same documents for every pathway; KCSE and admission letter are optional.
    # v13: the national ID is uploaded as two documents (front and back).
    # v26 (owner's decision, 18 Dec 2026): a passport for every application; a student visa for University Admission and Both.
    travel = ("passport", "student_visa") if slug != "funding" else ("passport",)
    for key in ("national_id_front", "national_id_back", "kcse_certificate") + travel:
        assert client.upload(key).status_code == 302
    if slug in ("funding", "both"):
        assert client.post("/application/bank-details", BANK).status_code == 302


def record_submission(admin, app_id, **extra):
    """v17: the application was really sent to the university (date and channel recorded)."""
    return admin.post(f"/admin/admissions/{app_id}", {"action": "university_submission", "submitted_on": "2026-10-01",
                                                      "channel": "Email to the admissions office", "confirm_sent": "yes", **extra})


def record_offer(admin, app_id, reference="OX/OFFER/1", day="2026-11-10", **extra):
    """v17: an offer needs the submission, the university's reference and date, and the official letter."""
    record_submission(admin, app_id)
    return admin.post(f"/admin/admissions/{app_id}", {"action": "decision", "decision": "Accepted by University", "letter_checked": "yes",
                                                      "university_reference": reference, "decision_date": day,
                                                      "evidence": (io.BytesIO(_pdf_bytes()), "official-offer.pdf"), **extra})


def verify_and_approve(admin, app_id, amount="150000", currency="KES"):
    """v5: staff verify the application, then record an approval with a reason.
    v11: the approval records the approved amount (not more than requested)."""
    admin.post(f"/admin/applications/{app_id}", {"action": "verification_status", "component_status": "Verified"})
    return admin.post(f"/admin/applications/{app_id}", {"action": "funding_status", "component_status": "Approved",
                                                        "note": "Eligible; funds received in pool",
                                                        "approved_amount": amount, "approved_currency": currency})


# ---- v11 funding helpers ---------------------------------------------------------------
def isolated_cycle(app_ids):
    """Test isolation only: move the given applications into their own cycle so that a pool restricted
    to that cycle serves only them (the shared test database holds many approved applications)."""
    conn = _db()
    try:
        code = _unique("ISO-")
        year = 3000 + _counter["n"]  # (cycle_type, year) is unique
        # Closed, so it never affects which cycle accepts submissions in other tests.
        cid = conn.execute("""INSERT INTO application_cycles(code, name, cycle_type, year, notes, is_open)
                              VALUES(?, ?, 'June', ?, 'tests only', 0)""", (code, "Isolated " + code, year)).lastrowid
        for app_id in app_ids:
            conn.execute("UPDATE student_applications SET cycle_id=? WHERE id=?", (cid, app_id))
        conn.commit()
    finally:
        conn.close()
    return cid


def make_pool(admin, currency="KES", cycle_id=None, allow_partial=True):
    name = _unique("Pool ")
    admin.post("/admin/funding-pools", {"action": "create", "name": name, "currency": currency,
                                        "cycle_id": str(cycle_id or ""), "allow_partial": "1" if allow_partial else "0"})
    return _one("SELECT id FROM funding_pools WHERE name=?", (name,))[0]


def provider_id():
    return _one("SELECT id FROM organizations WHERE COALESCE(is_platform,0)=0 ORDER BY id LIMIT 1")[0]


def contribute(maker, pool_id, amount, checker=None, received=True, reference=None, currency="KES"):
    """Record a provider contribution; when a checker is given, a second administrator verifies it."""
    reference = reference or _unique("CONTRIB-")
    data = {"action": "create", "organization_id": str(provider_id()), "contribution_reference": reference,
            "amount": amount, "currency": currency, "status": "Received" if received else "Pledged",
            "pool_id": str(pool_id)}
    if received:
        data.update(received_date="2026-01-15", receipt_reference="TRF-" + reference)
    response = maker.post("/admin/contributions", data)
    row = _one("SELECT id FROM provider_contributions WHERE contribution_reference=?", (reference,))
    if row and checker:
        checker.post("/admin/contributions", {"action": "verify", "contribution_id": str(row[0])})
    return (row[0] if row else None), response


def allocate(maker, checker, pool_id):
    """v14: allocation is automatic once verified money arrives or funding is approved. This asks the
    system to run it again ("Allocate now") and returns the new automatic batch for the pool, if any."""
    before = _one("SELECT COALESCE(MAX(id),0) FROM allocation_batches WHERE pool_id=?", (pool_id,))[0]
    maker.post("/admin/funding/allocate", {"action": "run", "pool_id": str(pool_id)})
    batch = _one("SELECT id FROM allocation_batches WHERE pool_id=? AND id>? ORDER BY id DESC", (pool_id, before))
    return batch[0] if batch else None


def confirm_payment(admin, app_id, disbursement_id, reference, amount, when="2026-11-20", evidence=True):
    data = {"action": "disburse_complete", "disbursement_id": str(disbursement_id), "transaction_reference": reference,
            "disbursement_date": when, "amount_paid": amount}
    if evidence:
        data["evidence"] = (io.BytesIO(_pdf_bytes()), "bank-confirmation.pdf")
    return admin.post(f"/admin/applications/{app_id}", data)


def submit(client):
    return client.post("/application/submit", {"declaration_accuracy": "yes", "declaration_guarantee": "yes",
                                               "declaration_consent": "yes"})


# ---------------------------------------------------------------------------
class PathwayTests(unittest.TestCase):
    def test_apply_page_offers_three_pathways(self):
        # v15: the Apply page keeps the three options; each starts its own workflow.
        for client in (Client(), register_student()[0]):
            html = client.get("/apply").get_data(as_text=True)
            self.assertIn("What would you like to apply for?", html)
            for title in ("Apply for University Admission", "Apply for Education Funding", "Apply for Both"):
                self.assertIn(title, html)
            self.assertEqual(html.count("data-type-option="), 3)
    def test_university_only_application(self):  # [1]
        client, email, _ = register_student()
        start(client, "admission")
        complete(client, "admission")
        review = client.get("/application/review").get_data(as_text=True)
        self.assertIn("Everything required is complete", review)
        self.assertNotIn("Disbursement Details", _main(review).split("Declarations")[0])
        submit(client)
        row = application(email)
        self.assertEqual((row["pathway"], row["status"], row["admission_status"], row["funding_status"]),
                         ("international", "Submitted", "Submitted", None))
        steps = [k for k, _t in pathways.steps_for("international")]
        self.assertNotIn("funding", steps)
        self.assertNotIn("disbursement", steps)

    def test_funding_only_application(self):  # [2]
        opp = make_programme()
        client, email, _ = register_student()
        start(client, "funding")
        complete(client, "funding", opp)
        submit(client)
        row = application(email)
        self.assertEqual((row["pathway"], row["status"], row["admission_status"], row["funding_status"]),
                         ("funding", "Submitted", None, "Submitted"))
        self.assertIsNone(row["university_id"], "university is optional for funding only")

    def test_combined_application_with_shared_information_entered_once(self):  # [3] [6] [7]
        opp = make_programme()
        client, email, _ = register_student()
        start(client, "both")
        complete(client, "both", opp)
        submit(client)
        row = application(email)
        self.assertEqual((row["admission_status"], row["funding_status"]), ("Submitted", "Submitted"))
        self.assertIsNone(row["opportunity_id"], "v5: applicants never select a programme or provider")
        self.assertEqual(row["university_id"], university_id())
        conn = _db()
        student = conn.execute("SELECT s.* FROM students s JOIN users u ON u.id=s.user_id WHERE u.email=?", (email,)).fetchone()
        conn.close()
        self.assertEqual(student["date_of_birth"], "2004-05-01")
        self.assertEqual(student["education_level"], "Secondary School Completed")
        self.assertEqual(json.loads(student["profile_json"])["Secondary School Qualifications"], "KCSE")
        # A different applicant's later application is prefilled from their profile, not re-typed.
        client2, email2, _ = register_student()
        start(client2, "admission")
        client2.post("/application/form?step=personal", PERSONAL)
        client2.post("/application/withdraw", {"confirm": "yes"})
        client2.post("/application/restart")
        self.assertIn('value="2004-05-01"', client2.get("/application/form?step=personal").get_data(as_text=True))

    def test_university_selection_persists_through_pathway_choice_and_registration(self):  # [4] [40]
        client = Client()
        uid = university_id("McGill University")
        r = client.get(f"/universities/{uid}/apply")
        self.assertTrue(r.headers["Location"].endswith("/apply"))
        self.assertIn("Selected university: <strong>McGill University</strong>", client.get("/apply").get_data(as_text=True))
        client.keep_token()
        r = client.post("/apply", {"pathway": "both"})
        self.assertIn("/register", r.headers["Location"])
        _c, email, r = register_student(client)
        self.assertTrue(r.headers["Location"].endswith("/my-dashboard?welcome=1"), "v15.1: new accounts open the dashboard")
        self.assertIn("McGill University", client.get("/dashboard").get_data(as_text=True))
        client.post("/application/start")
        row = application(email)
        self.assertEqual((row["pathway"], row["university_id"]), ("both", uid))
        choices = client.get("/application/form?step=choices").get_data(as_text=True)
        self.assertIn("McGill University", choices)
        self.assertIn("data-selected-university", choices, "v15: shown as selected, never asked again")

    def test_funding_only_drops_university_unless_kept(self):  # [4]
        client, email, _ = register_student()
        client.get(f"/universities/{university_id()}/apply")
        client.post("/apply", {"pathway": "funding"})
        client.post("/application/start")
        self.assertIsNone(application(email)["university_id"])
        client2, email2, _ = register_student()
        client2.get(f"/universities/{university_id()}/apply")
        client2.post("/apply", {"pathway": "funding", "keep_university": "yes"})
        client2.post("/application/start")
        self.assertEqual(application(email2)["university_id"], university_id())

    def test_funding_opportunity_selection(self):  # v5: programmes are informational only
        opp = make_programme()
        client, email, _ = register_student()
        r = client.get(f"/opportunities/{opp}/apply")
        self.assertTrue(r.headers["Location"].endswith("/apply/education-funding"))
        self.assertTrue(client.get("/apply/education-funding").headers["Location"].endswith("/application/start"))
        client.get("/application/start")
        app_id = application(email)["id"]
        client.post("/application/form?step=choices", {"programme_ids": [str(opp)], "consider_any": "yes"})
        conn = _db()
        chosen = conn.execute("SELECT COUNT(*) FROM application_funding_choices WHERE application_id=?", (app_id,)).fetchone()[0]
        conn.close()
        self.assertEqual(chosen, 0, "submitted programme ids are ignored; no programme or provider can be selected")

    def test_independent_admission_and_funding_decisions(self):  # [8]
        client, email, _ = register_student()
        start(client, "both")
        complete(client, "both")
        submit(client)
        app_id = application(email)["id"]
        admin = make_admin()
        verify_and_approve(admin, app_id)
        row = application(email)
        self.assertEqual((row["admission_status"], row["funding_status"]), ("Submitted", "Approved"),
                         "funding approval must not imply admission")
        # v11: a university decision can no longer be typed in as a status; it is recorded with its reference.
        admin.post(f"/admin/applications/{app_id}", {"action": "admission_status", "component_status": "Accepted by University"})
        self.assertEqual(application(email)["admission_status"], "Submitted", "university decision needs the decision record")
        record_submission(admin, app_id)
        admin.post(f"/admin/admissions/{app_id}", {"action": "decision", "decision": "Rejected by University",
                                                   "university_reference": "UON/2027/123", "decision_date": "2026-11-01"})
        row = application(email)
        self.assertEqual((row["admission_status"], row["funding_status"]), ("Rejected by University", "Approved"))
        r = admin.post(f"/admin/applications/{app_id}", {"action": "funding_status", "component_status": "Disbursed"})
        self.assertEqual(application(email)["funding_status"], "Approved", "disbursement statuses are event-driven only")
        dash = client.get("/dashboard").get_data(as_text=True)
        self.assertIn("Not offered a place by the university", dash)  # v16 wording; the stored status is unchanged
        self.assertIn(">Funding Approved<", dash)

    def test_each_pathway_has_its_own_application_without_duplicates(self):
        client, email, _ = register_student()
        start(client, "admission")
        first = application(email)["id"]
        start(client, "both")
        start(client, "both")
        conn = _db()
        rows = conn.execute("SELECT id, pathway, funding_status FROM student_applications WHERE student_id=(SELECT student_id FROM student_applications WHERE id=?) ORDER BY id", (first,)).fetchall()
        conn.close()
        self.assertEqual([tuple(r)[1:] for r in rows], [("international", None), ("both", "Draft")])
        self.assertEqual(rows[0]["id"], first)


# v8: the academic-form tests for the eight new education levels are in test_v8_academic_and_documents.py.


class FundingFormTests(unittest.TestCase):
    def setUp(self):
        self.client, self.email, _ = register_student()
        start(self.client, "funding")

    def test_motivation_fields_removed_and_not_required(self):  # [15] [16]
        html = self.client.get("/application/form?step=funding").get_data(as_text=True)
        self.assertNotIn("Reason for Requesting Funding", html)
        self.assertNotIn("Personal Motivation Statement", html)
        self.assertNotIn("Personal Statement", html)
        complete(self.client, "funding")
        r = submit(self.client)
        self.assertEqual(application(self.email)["status"], "Submitted")
        for field in pathways.RETIRED_FUNDING_FIELDS:
            self.assertNotIn(field, pathways.FUNDING_REQUIRED)
            self.assertNotIn(field, pathways.FUNDING_FIELDS)

    def test_structured_financial_questions(self):  # [17]
        self.client.post("/application/form?step=funding", {"Type of Financial Assistance Requested": "Bursary Support",
                                                            "Household Financial Situation": "Middle income",
                                                            "Number of Household Dependants": "4",
                                                            "Amount Requested": "abc"})
        data = json.loads(application(self.email)["data_json"])
        self.assertEqual(data["Type of Financial Assistance Requested"], "Other", "v18: six purposes; earlier names are converted")
        self.assertEqual(data["Number of Household Dependants"], "4")
        self.client.post("/application/form?step=funding", {"Household Financial Situation": "Billionaire"})
        self.assertEqual(json.loads(application(self.email)["data_json"])["Household Financial Situation"], "")

    def test_historical_essay_answers_are_preserved(self):
        conn = _db()
        row = application(self.email)
        data = json.loads(row["data_json"])
        data["Reason for Requesting Funding"] = "Earlier essay answer"
        conn.execute("UPDATE student_applications SET data_json=? WHERE id=?", (json.dumps(data), row["id"]))
        conn.commit()
        conn.close()
        self.client.post("/application/form?step=funding", FUNDING)
        self.assertEqual(json.loads(application(self.email)["data_json"])["Reason for Requesting Funding"], "Earlier essay answer")
        self.client.upload("passport")
        self.assertIn("Earlier essay answer", self.client.get("/application/review").get_data(as_text=True))


class DocumentTests(unittest.TestCase):
    def reqs(self, pathway, **data):
        return {k: r for k, _l, _h, r in pathways.document_requirements(pathway, data, data.pop("_uni", None))}

    def test_admission_letter_optional_and_student_can_proceed(self):  # [19] v9: upload removed
        for p in pathways.PATHWAYS:
            self.assertEqual(self.reqs(p)["admission_letter"], "Not applicable")
        client, email, _ = register_student()
        start(client, "admission")
        complete(client, "admission")
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")
        html = client.get("/application/documents-step").get_data(as_text=True)
        self.assertNotIn("Upload University Admission Letter", html, "v9: admission-letter upload removed")
        self.assertNotIn("Current University Admission Letter", html)

    def test_national_id_upload(self):  # [20]
        client, email, _ = register_student()
        start(client, "admission")
        client.post("/application/form?step=personal", PERSONAL)
        self.assertIn("National Identity Card — Front Side", client.get("/application/documents-step").get_data(as_text=True))
        client.upload("national_id_front")
        conn = _db()
        doc = conn.execute("SELECT * FROM application_documents WHERE application_id=? AND document_key='national_id_front'",
                           (application(email)["id"],)).fetchone()
        conn.close()
        self.assertEqual(doc["status"], "Pending Review")
        self.assertEqual(client.upload("national_id_front", b"not a pdf").status_code, 302)
        bad = client.upload("national_id_front", b"MZ\x90\x00", "id.exe")
        self.assertEqual(bad.status_code, 302)

    # v8: document requirements are the same for every pathway; see test_v8_academic_and_documents.py.

    def test_existing_uploads_remain_accessible_and_verification_statuses(self):  # [23] [24]
        client, email, _ = register_student()
        start(client, "both")
        complete(client, "both")
        submit(client)
        app_id = application(email)["id"]
        conn = _db()
        # An upload stored under a key that is no longer requested (the academic record removed in an earlier release).
        conn.execute("""INSERT INTO application_documents(application_id,document_key,original_name,stored_name,mime_type,size_bytes)
                        SELECT application_id,'academic_record','old-visa.pdf',stored_name,mime_type,size_bytes
                        FROM application_documents WHERE application_id=? AND document_key='national_id_front'""", (app_id,))
        doc_id = conn.execute("SELECT id FROM application_documents WHERE application_id=? AND document_key='kcse_certificate'", (app_id,)).fetchone()[0]
        visa_id = conn.execute("SELECT id FROM application_documents WHERE application_id=? AND document_key='academic_record'", (app_id,)).fetchone()[0]
        conn.commit()
        conn.close()
        self.assertEqual(client.get(f"/application/documents/{visa_id}").status_code, 200)
        self.assertIn("old-visa.pdf", client.get("/application/documents-step").get_data(as_text=True))  # v14: documents page
        admin = make_admin()
        admin.post(f"/admin/applications/{app_id}", {"action": "document", "document_id": str(doc_id),
                                                     "document_status": "Rejected", "reason": "Blurry copy"})
        page = client.get("/application/documents-step").get_data(as_text=True)
        self.assertIn("New copy requested", page)  # v16 wording
        self.assertIn("Blurry copy", page)
        client.upload("kcse_certificate")
        self.assertIn("Uploaded — under review", client.get("/application/dashboard").get_data(as_text=True))
        admin.post(f"/admin/applications/{app_id}", {"action": "document", "document_id": str(doc_id), "document_status": "Verified"})
        self.assertIn(">Accepted<", client.get("/application/dashboard").get_data(as_text=True))
        other, _e, _ = register_student()
        self.assertEqual(other.get(f"/application/documents/{doc_id}").status_code, 404)


class DisbursementTests(unittest.TestCase):
    def setUp(self):
        self.client, self.email, _ = register_student()
        start(self.client, "funding")

    def row(self):
        conn = _db()
        r = conn.execute("SELECT * FROM student_bank_details WHERE student_application_id=?",
                         (application(self.email)["id"],)).fetchone()
        conn.close()
        return r

    def test_bank_account_without_branch(self):  # [25] [28]
        html = self.client.get("/application/bank-details").get_data(as_text=True)
        self.assertNotIn('name="branch"', html)
        self.assertIn("Preferred funding disbursement method", html)
        self.client.post("/application/bank-details", BANK)
        r = self.row()
        self.assertEqual((r["disbursement_method"], r["branch"]), ("Bank Account", None))
        self.assertTrue(r["account_number"].startswith("enc:v1:"))
        self.assertEqual(r["account_last4"], "8901")

    def test_mobile_money_selection_and_validation(self):  # [26] [27]
        base = {"disbursement_method": "Mobile Money", "mobile_provider": "M-PESA", "mobile_holder_name": "Amina Wanjiru",
                "mobile_country": "Kenya", "account_ownership": "My own account", "ownership_confirmed": "yes"}
        for bad in ("12345", "020 1234567", "+256 772 123456"):
            self.client.post("/application/bank-details", dict(base, mobile_number=bad))
            self.assertIsNone(self.row(), bad)
        self.client.post("/application/bank-details", dict(base, mobile_country="Uganda", mobile_number="0772123456"))
        self.assertIsNone(self.row(), "M-PESA is not offered in Uganda")
        self.client.post("/application/bank-details", dict(base, mobile_number="0712 345 678", account_ownership=""))
        self.assertIsNone(self.row(), "ownership is required")
        self.client.post("/application/bank-details", dict(base, mobile_number="0712 345 678"))
        r = self.row()
        self.assertEqual((r["disbursement_method"], r["bank_name"], r["account_ownership"], r["currency"]),
                         ("Mobile Money", "M-PESA", "My own account", "KES"))
        self.assertNotIn("712345678", r["account_number"])
        import bank_security
        self.assertEqual(bank_security.decrypt_account_number(r["account_number"]), "+254712345678")
        self.client.post("/application/bank-details", dict(base, mobile_provider="Other", mobile_provider_other="T-Kash",
                                                           mobile_number="0712345678", account_ownership="Parent/Guardian account"))
        self.assertEqual((self.row()["bank_name"], self.row()["account_ownership"]), ("T-Kash", "Parent/Guardian account"))

    def test_sensitive_information_protected(self):  # [29]
        self.client.post("/application/bank-details", BANK)
        for url in ("/dashboard", "/application/dashboard", "/application/review", "/application/bank-details"):
            self.assertNotIn("012345678901", self.client.get(url).get_data(as_text=True), url)
            self.assertIsNone(PAYMENT_CREDENTIAL_FIELD.search(_main(self.client.get("/application/bank-details").get_data(as_text=True))))
        self.assertIn("/login", Client().get("/application/bank-details").headers["Location"])
        reviewer = make_admin("Reviewer")
        app_id = application(self.email)["id"]
        self.assertEqual(reviewer.post(f"/admin/applications/{app_id}", {"action": "bank_reveal"}).status_code, 403)
        conn = _db()
        audit = conn.execute("SELECT details FROM bank_detail_audit WHERE student_application_id=?", (app_id,)).fetchall()
        conn.close()
        self.assertFalse(any("012345678901" in (a[0] or "") for a in audit))

    def test_disbursement_details_only_for_funding(self):
        client, email, _ = register_student()
        start(client, "admission")
        r = client.get("/application/bank-details")
        self.assertIn("/application/review", r.headers["Location"])


class MakerCheckerTests(unittest.TestCase):
    def test_full_flow_with_maker_checker(self):  # [30] [45]
        client, email, _ = register_student()
        start(client, "funding")
        complete(client, "funding")
        submit(client)
        app_id = application(email)["id"]
        maker = make_admin("Admin")
        checker = make_admin("Admin")
        detail = lambda who, data: who.post(f"/admin/applications/{app_id}", data)
        verify_and_approve(maker, app_id, amount="100000")
        pool = make_pool(maker, cycle_id=isolated_cycle([app_id]))
        contribute(maker, pool, "500000", checker=checker)
        allocate(maker, checker, pool)
        detail(maker, {"action": "bank_verify", "holder_checked": "yes"})
        detail(maker, {"action": "disburse_create", "amount": "100000", "currency": "KES", "authorized": "yes"})
        conn = _db()
        d = conn.execute("SELECT * FROM application_disbursements WHERE application_id=?", (app_id,)).fetchone()
        conn.close()
        self.assertEqual(application(email)["funding_status"], "Disbursement Pending")
        confirm_payment(maker, app_id, d["id"], "TX-1", "100000")
        detail(maker, {"action": "disburse_approve", "disbursement_id": str(d["id"])})
        conn = _db()
        d = conn.execute("SELECT * FROM application_disbursements WHERE id=?", (d["id"],)).fetchone()
        conn.close()
        self.assertEqual(d["status"], "Disbursement Pending", "cannot be paid before approval")
        self.assertIsNone(d["approved_by_user_id"], "the maker cannot approve their own disbursement")
        detail(checker, {"action": "disburse_approve", "disbursement_id": str(d["id"])})
        confirm_payment(maker, app_id, d["id"], "TX-1", "100000", evidence=False)
        self.assertEqual(_one("SELECT status FROM application_disbursements WHERE id=?", (d["id"],))[0], "Disbursement Pending",
                         "v11: payment evidence is required")
        confirm_payment(maker, app_id, d["id"], "TX-1", "90000")
        self.assertEqual(_one("SELECT status FROM application_disbursements WHERE id=?", (d["id"],))[0], "Disbursement Pending",
                         "v11: the amount paid must equal the authorized amount")
        confirm_payment(maker, app_id, d["id"], "TX-1", "100000")
        conn = _db()
        d = conn.execute("SELECT * FROM application_disbursements WHERE id=?", (d["id"],)).fetchone()
        hist = [r[0] for r in conn.execute("SELECT action FROM disbursement_history WHERE disbursement_id=? ORDER BY id", (d["id"],))]
        audit = [r[0] for r in conn.execute("SELECT action FROM admin_audit_log")]
        conn.close()
        self.assertEqual(d["status"], "Disbursed")
        self.assertEqual(hist, ["created", "approved", "completed"])
        self.assertIn("approve_disbursement", audit)
        self.assertEqual(application(email)["funding_status"], "Disbursed")
        dash = client.get("/application/dashboard").get_data(as_text=True)
        self.assertIn("TX-1", dash)
        self.assertIn("KES 100,000.00", dash)


class DashboardTests(unittest.TestCase):
    def test_integrated_dashboard_sections_and_profile(self):  # [31] [32] [33] [34] [35]
        client, email, _ = register_student()
        html = client.get("/dashboard").get_data(as_text=True)
        # v15: before applying, the dashboard offers the three application options.
        for section in ("My Applications", "What would you like to apply for?", "Apply for University Admission",
                        "Apply for Education Funding", "Apply for Both"):
            self.assertIn(section, html)
        nav = html[:html.index('<main id="main">')]
        self.assertIn("My Applications", nav)
        self.assertIn('href="/profile">My Profile<', nav, "v7: My Profile is a separate page")
        self.assertIn("Welcome to Africa ScholarBridge", client.get("/notifications").get_data(as_text=True))
        self.assertNotIn('id="personal"', html, "v7: personal details moved to My Profile")
        profile = client.get("/profile")
        self.assertEqual(profile.status_code, 200)
        profile = profile.get_data(as_text=True)
        for section in ("Personal Information", "Academic Profile", "Account Settings"):
            self.assertIn(section, profile)
        self.assertIn('value="+254 712 345678"', profile, "existing profile data remains accessible")
        self.assertIn("/profile#personal", client.post("/dashboard/personal", PERSONAL).headers["Location"])
        client.post("/dashboard/personal", dict(PERSONAL, **{"Full Legal Name": "Amina W. Njeri"}))
        conn = _db()
        s = conn.execute("SELECT s.* FROM students s JOIN users u ON u.id=s.user_id WHERE u.email=?", (email,)).fetchone()
        conn.close()
        self.assertEqual((s["full_name"], s["citizenship"]), ("Amina W. Njeri", "Kenya"))
        client.post("/dashboard/academic", {"Education Level": "Diploma", "diploma__Study Status": "Currently studying",
                                            "diploma__Current Course or Programme": "Diploma in Law",
                                            "diploma__Current Year of Study": "Year 2"})
        self.assertIn('value="Diploma in Law"', client.get("/profile").get_data(as_text=True))
        start(client, "both")
        form = client.get("/application/form?step=academic").get_data(as_text=True)
        self.assertIn('value="Diploma in Law"', form, "profile answers prefill the application")
        self.assertIn("selected>Year 2<", form)
        complete(client, "both")
        submit(client)
        html = client.get("/dashboard").get_data(as_text=True)
        self.assertIn("University Admission", html)  # v15: two sections for Both
        self.assertIn("Education Funding", html)
        self.assertIn(application(email)["reference"], html)
        self.assertIn("•••• •••• 8901", html)
        # v14: documents and notifications have their own pages; the dashboard stays short.
        self.assertIn("national_id_front.pdf", client.get("/application/documents-step").get_data(as_text=True))
        self.assertIn("has been received", client.get("/notifications").get_data(as_text=True))

    def test_change_password(self):  # [41]
        client, email, _ = register_student()
        client.post("/account/password", {"current_password": "wrong", "new_password": "newpass-123", "confirm_password": "newpass-123"})
        client.post("/account/password", {"current_password": "student-pass-1", "new_password": "newpass-123", "confirm_password": "newpass-123"})
        client.post("/logout")
        client.keep_token()
        self.assertIn("/my-dashboard", client.post("/login", {"email": email, "password": "newpass-123"}).headers["Location"])


class DirectoryTests(unittest.TestCase):
    def test_existing_universities_display_with_apply_button(self):  # [36] [40]
        html = Client().get("/universities?country=United+Kingdom").get_data(as_text=True)
        self.assertIn("University of Oxford", html)
        self.assertIn("Apply to study here", html)
        detail = Client().get(f"/universities/{university_id()}").get_data(as_text=True)
        self.assertIn("Apply to study here", detail)
        self.assertIn("Not confirmed yet", detail, "no invented admission requirements")

    def test_existing_providers_display_including_those_without_programmes(self):  # [37] [38] v6
        conn = _db()
        total = conn.execute("SELECT COUNT(*) FROM organizations WHERE COALESCE(is_platform,0)=0").fetchone()[0]
        first = conn.execute("SELECT name FROM organizations WHERE COALESCE(is_platform,0)=0 ORDER BY name COLLATE NOCASE LIMIT 1").fetchone()[0]
        conn.close()
        self.assertGreater(total, 200)
        html = Client().get("/opportunities").get_data(as_text=True)
        self.assertIn("Education Funding", html)
        self.assertIn("Apply for Education Funding", html)
        self.assertNotIn("No currently available funding programmes", html)
        self.assertIn("/opportunities#providers", Client().get("/providers").headers["Location"])
        directory = Client().get("/opportunities").get_data(as_text=True)
        self.assertIn(first.replace("&", "&amp;"), directory)
        pages = (total + 59) // 60
        self.assertIn(f'ppage={pages}#providers"', directory, "every registered provider stays reachable through pagination")

    def test_funding_filters(self):  # [39] v6: programmes are not advertised; no availability negatives
        a = make_programme(title="Filter Alpha Scholarship")
        b = make_programme(title="Filter Beta Closed", open_=False)
        html = Client().get("/opportunities").get_data(as_text=True)
        self.assertNotIn("Filter Beta Closed", html)
        self.assertNotIn(f'/opportunities/{a}/apply', html, "no per-programme application links")
        self.assertNotIn("0 programmes found", Client().get("/opportunities?q=zzzz-no-match").get_data(as_text=True))
        detail = Client().get(f"/opportunities/{a}").get_data(as_text=True)
        self.assertIn('href="/apply/education-funding"', detail, "old programme pages point to the central application")
        self.assertNotIn("not accepting applications right now", Client().get(f"/opportunities/{b}").get_data(as_text=True))


class RegressionTests(unittest.TestCase):
    def test_authentication_and_password_reset(self):  # [41]
        client, email, r = register_student()
        self.assertIn("/my-dashboard", r.headers["Location"])
        conn = _db()
        user = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        conn.close()
        with APP.test_request_context():
            token = app_module.make_password_reset_token(user)
        other = Client()
        other.post(f"/reset-password/{token}", {"password": "brand-new-pass-7", "confirm_password": "brand-new-pass-7"})
        other.keep_token()
        self.assertIn("/my-dashboard", other.post("/login", {"email": email, "password": "brand-new-pass-7"}).headers["Location"])
        self.assertEqual(Client().get("/admin/applications").status_code, 302)

    def test_admin_screens_and_role_permissions(self):  # [42]
        client, email, _ = register_student()
        start(client, "both")
        complete(client, "both")
        submit(client)
        app_id = application(email)["id"]
        admin = make_admin()
        for url in ("/admin/dashboard", "/admin/applications", "/admin/applications?pathway=both",
                    f"/admin/applications/{app_id}", "/admin/bank-verification", "/admin/funding-pools",
                    "/admin/contributions", "/admin/allocations", "/admin/disbursements", "/admin/reports",
                    "/admin/audit-logs", "/admin/team", "/admin/universities", "/admin/opportunities",
                    "/admin/organizations", "/admin/banks", "/admin/accounts", "/admin/cycles",
                    "/admin/earlier-records", "/admin/capacity", "/admin/reports/applications.csv"):
            self.assertEqual(admin.get(url).status_code, 200, url)
        listing = admin.get("/admin/applications?pathway=both").get_data(as_text=True)
        self.assertIn("Admission + Funding", listing.replace("University Admission + Education Funding", "Admission + Funding"))
        support = make_admin("Support")
        self.assertEqual(support.post(f"/admin/applications/{app_id}", {"action": "admission_status",
                                                                        "component_status": "Under Review"}).status_code, 403)
        reviewer = make_admin("Reviewer")
        reviewer.post(f"/admin/applications/{app_id}", {"action": "admission_status", "component_status": "Under Review"})
        self.assertEqual(application(email)["admission_status"], "Under Review")
        self.assertEqual(reviewer.get("/admin/funding-pools").status_code, 403)
        # Correction request reopens editing and returns admission to "Additional Information Required".
        admin.post(f"/admin/applications/{app_id}", {"action": "status", "status": "Additional Information Required",
                                                     "note": "Upload a clearer ID"})
        row = application(email)
        self.assertEqual((row["status"], row["admission_status"]), ("Additional Information Required", "Additional Information Required"))
        submit(client)
        row = application(email)
        self.assertEqual((row["status"], row["admission_status"], row["revision"]), ("Submitted", "Submitted", 2))

    def test_public_pages_still_load(self):
        client = Client()
        for url in ("/", "/about", "/contact", "/privacy", "/terms", "/guides", "/scam-alerts", "/opportunities",
                    "/funding", "/login", "/register", "/forgot-password", "/version"):
            r = client.get(url)
            self.assertEqual(r.status_code, 200, url)
            if url != "/version":
                html = r.get_data(as_text=True)
                # Rendered inside the shared layout exactly once and of sane size (guards against
                # a template being corrupted, as happened to about.html in the v3 delivery).
                self.assertEqual(html.count('<main id="main">'), 1, url)
                self.assertLess(len(html), 250_000, url)

    def test_database_script_runs_migration(self):
        """`python database.py` (documented upgrade command) must work on a fresh database."""
        import subprocess
        import sys
        target = Path(_TMP.name) / "script_run.sqlite"
        env = dict(os.environ, DATABASE_PATH=str(target))
        result = subprocess.run([sys.executable, "database.py"], cwd=Path(__file__).resolve().parents[1],
                                env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        conn = sqlite3.connect(target)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(student_applications)")}
        conn.close()
        self.assertTrue({"admission_status", "funding_status"} <= cols)

    def test_academic_record_upload_remains_removed(self):
        for p in pathways.PATHWAYS:
            keys = {k for k, _l, _h, _r in pathways.document_requirements(p, {})}
            self.assertFalse({"academic_record", "academic_records"} & keys)
        client, _e, _ = register_student()
        start(client, "both")
        self.assertNotIn(REMOVED_ACADEMIC_LABEL, client.get("/application/documents-step").get_data(as_text=True))


class CarriedOverV3Tests(unittest.TestCase):
    """Controls from the v3 release that must keep working."""

    def _approved_funding_application(self):
        client, email, _ = register_student()
        start(client, "funding")
        complete(client, "funding")
        submit(client)
        admin = make_admin()
        app_id = application(email)["id"]
        verify_and_approve(admin, app_id)
        return client, email, admin, app_id

    def test_pledges_not_available_and_allocation_limited_to_received_funds(self):
        client, email, admin, app_id = self._approved_funding_application()
        checker = make_admin()
        cycle = isolated_cycle([app_id])
        allocations = lambda: _one("SELECT COUNT(*) FROM funding_allocations WHERE application_id=?", (app_id,))[0]
        pledged_pool = make_pool(admin, cycle_id=cycle)
        contribute(admin, pledged_pool, "1000000", checker=checker, received=False)
        allocate(admin, checker, pledged_pool)
        self.assertEqual(allocations(), 0, "pledges are never available")
        pool = make_pool(admin, cycle_id=cycle)
        contribute(admin, pool, "200000")  # received but not yet verified by a second administrator
        allocate(admin, checker, pool)
        self.assertEqual(allocations(), 0, "unverified money is never available")
        contribute(admin, pool, "200000", checker=checker)
        allocate(admin, checker, pool)
        self.assertEqual(allocations(), 1)
        self.assertEqual(_one("SELECT SUM(amount_cents) FROM funding_allocations WHERE application_id=?", (app_id,))[0], 15000000,
                         "never more than the approved amount")
        self.assertEqual(_one("SELECT COUNT(*) FROM application_disbursements WHERE application_id=?", (app_id,))[0], 0,
                         "approval and allocation never create a disbursement")
        admin.post(f"/admin/applications/{app_id}", {"action": "funding_status", "component_status": "Declined", "note": "x"})
        self.assertEqual(application(email)["funding_status"], "Approved", "allocation must be cancelled first")
        csv_text = admin.get("/admin/reports/disbursements.csv").get_data(as_text=True)
        self.assertNotIn("012345678901", csv_text)

    def test_bank_country_rules_directory_filter_and_number_kept_on_edit(self):
        client, email, _ = register_student()
        start(client, "funding")
        row = lambda: _one("SELECT * FROM student_bank_details WHERE student_application_id=?", (application(email)["id"],))
        client.post("/application/bank-details", dict(BANK, bank_country="Germany", currency="EUR"))
        self.assertIsNone(row(), "SWIFT required outside the home country")
        client.post("/application/bank-details", dict(BANK, bank_country="United States of America", currency="USD",
                                                      swift_bic="CHASUS33", routing_number="123456789"))
        self.assertIsNone(row(), "invalid ABA routing number")
        conn = _db()
        kenya_bank = conn.execute("SELECT id, bank_name FROM banks WHERE country='Kenya' LIMIT 1").fetchone()
        conn.close()
        self.assertEqual(client.get("/api/banks?country=Ghana").get_json()["banks"], [])
        client.post("/application/bank-details", dict(BANK, bank_country="Uganda", bank_id=str(kenya_bank["id"]), swift_bic="DFCUUGKA", currency="UGX"))
        self.assertIsNone(row(), "a Kenyan directory bank cannot be used for a Ugandan account")
        client.post("/application/bank-details", dict(BANK, bank_id=str(kenya_bank["id"])))
        first = row()
        self.assertEqual(first["bank_name"], kenya_bank["bank_name"])
        client.post("/application/bank-details", dict(BANK, bank_id=str(kenya_bank["id"]), account_number="", account_type="Current"))
        self.assertEqual((row()["account_number"], row()["account_type"]), (first["account_number"], "Current"))

    def test_partner_badge_requires_evidence_or_received_funds(self):
        admin = make_admin()
        conn = _db()
        org_id = conn.execute("INSERT INTO organizations(name, org_type, verification_status, is_demo) VALUES(?, 'Foundation', 'Pending', 0)",
                              (_unique("Badge Foundation "),)).lastrowid
        conn.commit()
        conn.close()
        form = {"name": f"Badge Foundation X{org_id}", "org_type": "Foundation", "relationship_category": "Funding Provider",
                "verification_status": "Pending", "partner_visible": "on"}
        admin.post(f"/admin/organizations/{org_id}/edit", form)
        self.assertEqual(_one("SELECT partner_visible FROM organizations WHERE id=?", (org_id,))[0], 0)
        conn = _db()
        conn.execute("INSERT INTO provider_contributions(organization_id, amount_cents, currency, status, received_date) VALUES(?, 100000, 'KES', 'Received', '2026-01-01')", (org_id,))
        conn.commit()
        conn.close()
        admin.post(f"/admin/organizations/{org_id}/edit", form)
        self.assertEqual(_one("SELECT partner_visible FROM organizations WHERE id=?", (org_id,))[0], 1)

    def test_withdraw_and_reopen(self):
        client, email, _ = register_student()
        start(client, "both")
        client.post("/application/withdraw", {"confirm": "yes"})
        self.assertEqual(application(email)["status"], "Withdrawn")
        client.post("/application/restart")
        row = application(email)
        self.assertEqual((row["status"], row["admission_status"], row["funding_status"]), ("Draft", "Draft", "Draft"))


def _build_previous_release_db(fixture, path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(fixture.stem, fixture)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.DB_PATH = str(path)
    saved = database.DB_PATH
    try:
        database.DB_PATH = str(path)  # the v3 fixture's bank_security looks up the key next to this DB
        module.init_db()
    finally:
        database.DB_PATH = saved


class MigrationTests(unittest.TestCase):  # [43] [44] [45]
    def _upgrade(self, path):
        saved = database.DB_PATH
        try:
            database.DB_PATH = str(path)
            database.init_db()
            database.init_db()  # idempotent
        finally:
            database.DB_PATH = saved

    def test_upgrade_from_v2_release(self):
        path = Path(_TMP.name) / "legacy_v2.sqlite"
        _build_previous_release_db(Path(__file__).parent / "fixtures" / "database_previous_release.py", path)
        conn = sqlite3.connect(path)
        uid = conn.execute("INSERT INTO users(email,password_hash,role) VALUES('old@example.org','h','student')").lastrowid
        sid = conn.execute("INSERT INTO students(user_id,full_name) VALUES(?, 'Old Student')", (uid,)).lastrowid
        conn.execute("INSERT INTO student_applications(student_id,reference,pathway,status,data_json) VALUES(?, 'ASB-OLD-1', 'international', 'Eligible', '{\"Intended Course\": \"Law\"}')", (sid,))
        conn.execute("INSERT INTO student_bank_details(student_id,country,bank_name,account_holder_name,account_number,branch) VALUES(?, 'Kenya', 'Old Bank', 'Old Student', '5555444433', 'Moi Avenue')", (sid,))
        conn.commit()
        conn.close()
        self._upgrade(path)
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM student_applications WHERE reference='ASB-OLD-1'").fetchone()
        self.assertEqual((row["status"], row["admission_status"], row["funding_status"]), ("Eligible", "Submitted", None),
                         "no admission decision is invented for old records")
        self.assertIn("Law", row["data_json"])
        bank = conn.execute("SELECT * FROM student_bank_details").fetchone()
        self.assertTrue(bank["account_number"].startswith("enc:v1:"))
        self.assertEqual((bank["branch"], bank["disbursement_method"]), ("Moi Avenue", "Bank Account"))
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM universities WHERE source_number IS NOT NULL").fetchone()[0], 120)
        conn.close()

    def test_upgrade_from_v3_release_keeps_funding_and_disbursements(self):
        path = Path(_TMP.name) / "legacy_v3.sqlite"
        _build_previous_release_db(Path(__file__).parent / "fixtures" / "database_v3_release.py", path)
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA foreign_keys=ON")
        uid = conn.execute("INSERT INTO users(email,password_hash,role) VALUES('v3@example.org','h','student')").lastrowid
        sid = conn.execute("INSERT INTO students(user_id,full_name,phone,country) VALUES(?, 'V3 Student', '+254700000000', 'Kenya')", (uid,)).lastrowid
        aid = conn.execute("""INSERT INTO student_applications(student_id,reference,pathway,status,data_json,opportunity_id)
                              VALUES(?, 'ASB-V3-1', 'funding', 'Approved', '{"Reason for Requesting Funding": "fees"}', NULL)""", (sid,)).lastrowid
        org = conn.execute("SELECT id FROM organizations WHERE is_platform=1").fetchone()[0]
        pool = conn.execute("INSERT INTO funding_pools(name,currency) VALUES('P','KES')").lastrowid
        conn.execute("INSERT INTO provider_contributions(organization_id,pool_id,amount_cents,currency,status,received_date) VALUES(?,?,100000,'KES','Received','2026-01-01')", (org, pool))
        alloc = conn.execute("INSERT INTO funding_allocations(application_id,pool_id,amount_cents,currency) VALUES(?,?,50000,'KES')", (aid, pool)).lastrowid
        conn.execute("""INSERT INTO application_disbursements(application_id,allocation_id,amount_cents,currency,status,transaction_reference,disbursement_date)
                        VALUES(?,?,50000,'KES','Disbursed','TX-V3','2026-11-01')""", (aid, alloc))
        conn.commit()
        conn.close()
        self._upgrade(path)
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM student_applications WHERE reference='ASB-V3-1'").fetchone()
        self.assertEqual((row["admission_status"], row["funding_status"]), (None, "Disbursed"))
        self.assertIn("Reason for Requesting Funding", row["data_json"])
        self.assertEqual(conn.execute("SELECT transaction_reference FROM application_disbursements").fetchone()[0], "TX-V3")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM funding_allocations").fetchone()[0], 1)
        conn.close()


if __name__ == "__main__":
    unittest.main()
