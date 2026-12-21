"""v27: admission letters from universities. Upload, matching, issue, notice, student access, visa progress, audit."""
import hashlib
import io
import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, _db, _one, application, make_admin, record_submission, register_student, university_id  # noqa: E402
from test_v17_student_journey import student  # noqa: E402
from test_v21_global_scholarships import page  # noqa: E402
from test_v26_production import MAIL, SITE, FakeSMTP, photo, run_sql  # noqa: E402
import admission_letters as al  # noqa: E402
import app as app_module  # noqa: E402
import email_lib  # noqa: E402
import letter_reader  # noqa: E402
import test_platform_workflows as tpw  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

NAME, BORN = tpw.PERSONAL["Full Legal Name"], tpw.PERSONAL["Date of Birth"]
SUBJECT = "Congratulations! Your University Admission Letter Is Available"


def letter(reference=None, name=NAME, born=BORN, university="University of Oxford", programme="BSc Computer Science", extra=(), email=None, salt=""):
    lines = [university, "Undergraduate Admissions Office", "12 November 2026", "Our reference: OX/ADM/2027/77", "",
             f"Dear {name},", "", "Offer of admission", f"Date of birth: {born}", f"Programme: {programme}", "Programme start date: 4 October 2027"]
    if reference:
        lines.append(f"Your application: {reference}")
    if email:
        lines.append(f"Student email: {email}")
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(595, 842))
    for n, line in enumerate([*lines, *extra, salt]):
        c.setFont("Helvetica", 13)
        c.drawString(60, 780 - n * 26, line)
    c.save()
    return buffer.getvalue()


def upload(admin, app_id, raw, name="offer.pdf", **extra):
    r = admin.post("/admin/admission-letters", {"application_id": str(app_id or ""), "letter": (io.BytesIO(raw), name), **extra}, content_type="multipart/form-data")
    m = re.search(r"/admin/admission-letters/(\d+)$", r.headers.get("Location", ""))
    return int(m.group(1)) if m else None


def issue(admin, upload_id, **extra):
    return admin.post(f"/admin/admission-letters/{upload_id}", {"action": "issue", "university_reference": "OX/ADM/2027/77", "decision_date": "2026-11-12",
                                                                "letter_genuine": "yes", "letter_belongs": "yes", **extra})


def row(upload_id):
    return _one("SELECT * FROM admission_letter_uploads WHERE id=?", (upload_id,))


def results(upload_id):
    return {r["key"]: r["result"] for r in json.loads(row(upload_id)["comparison_json"])}


def stored(upload_id):
    with open(os.path.join(app_module.ADMISSION_EVIDENCE_DIR, row(upload_id)["stored_name"]), "rb") as fh:
        return fh.read()


def query_rows(sql, params=()):
    conn = _db()
    try:
        return [tuple(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


def history(app_id):
    conn = _db()
    try:
        return [r[0] for r in conn.execute("SELECT action FROM admission_letter_history WHERE application_id=? ORDER BY id", (app_id,))]
    finally:
        conn.close()


class LetterCase(unittest.TestCase):
    def setUp(self):
        FakeSMTP.sent, FakeSMTP.fail = [], None
        for p in (mock.patch.object(email_lib.smtplib, "SMTP", FakeSMTP), mock.patch.dict(os.environ, {**MAIL, "STAFF_NOTIFICATION_EMAIL": "", "ADMIN_EMAIL": ""})):
            p.start(); self.addCleanup(p.stop)
        self.admin = make_admin("Reviewer")
        self.client, self.email, self.app_id = student()
        self.ref = application(self.email)["reference"]
        FakeSMTP.sent.clear()

    def notices(self, to=None):
        return [m for m in FakeSMTP.sent if m["Subject"] == SUBJECT and m["To"] == (to or self.email)]

    def ready(self, **kw):
        record_submission(self.admin, self.app_id)
        return upload(self.admin, self.app_id, letter(self.ref, salt=os.urandom(4).hex(), **kw))


class UploadAndCompareTests(LetterCase):
    def test_upload_reads_compares_and_shows_the_student_nothing(self):
        raw = letter(self.ref, email=tpw.PERSONAL["Email Address"])
        uid = upload(self.admin, self.app_id, raw, received_on="2026-11-13", note="By email")
        self.assertEqual(row(uid)["status"], al.CHECKED)
        self.assertEqual({k: v for k, v in results(uid).items() if k != "sent_reference"},
                         {k: "Match" for k in ("name", "born", "email", "reference", "university", "programme")})
        html = page(f"/admin/admission-letters/{uid}", self.admin)
        for value in ('value="OX/ADM/2027/77"', 'value="2026-11-12"', 'value="2027-10-04"', self.ref, "Upload"):
            self.assertIn(value, html)
        self.assertNotIn("data-differences", html)
        self.assertEqual(FakeSMTP.sent, [], "nothing is announced before it is issued")
        self.assertNotIn("data-university-letter", page("/my-admission", self.client))
        self.assertEqual(application(self.email)["admission_status"], "Submitted")

    def test_the_original_is_kept_byte_for_byte(self):
        raw = letter(self.ref)
        record_submission(self.admin, self.app_id)
        uid = upload(self.admin, self.app_id, raw)
        self.assertEqual((stored(uid), row(uid)["sha256"]), (raw, hashlib.sha256(raw).hexdigest()))
        issue(self.admin, uid)
        self.assertEqual(stored(uid), raw)
        lid = row(uid)["letter_id"]
        self.assertEqual(self.client.get(f"/my-admission/letters/{lid}").data, raw)
        self.assertEqual(self.admin.get(f"/admin/admission-letters/{uid}/file").data, raw)

    def test_a_damaged_file_is_not_issued(self):
        uid = self.ready()
        with open(os.path.join(app_module.ADMISSION_EVIDENCE_DIR, row(uid)["stored_name"]), "ab") as fh:
            fh.write(b"x")
        issue(self.admin, uid)
        self.assertEqual((row(uid)["status"], self.notices()), (al.CHECKED, []))

    def test_files_that_are_not_letters(self):
        for raw, name in ((b"MZ not a pdf", "offer.pdf"), (letter(), "offer.exe"), (b"", "offer.pdf")):
            self.assertIsNone(upload(self.admin, self.app_id, raw, name))
        self.assertIsNone(upload(self.admin, self.app_id, letter(), received_on="2099-01-01"))

    def test_a_photograph_is_read(self):
        record_submission(self.admin, self.app_id)
        uid = upload(self.admin, self.app_id, photo(letter(self.ref)), "offer.jpg")
        self.assertEqual((row(uid)["read_how"], results(uid)["name"], results(uid)["university"]), ("scan", "Match", "Match"))

    def test_an_unreadable_letter_says_so(self):
        uid = upload(self.admin, self.app_id, tpw._pdf_bytes() + b"\n% another file")
        self.assertIsNone(row(uid)["read_how"])
        self.assertIn("data-unreadable", page(f"/admin/admission-letters/{uid}", self.admin))

    def test_the_applicant_is_found_from_the_letter(self):
        self.assertEqual(row(upload(self.admin, None, letter(self.ref)))["application_id"], self.app_id)
        self.assertIsNone(upload(self.admin, None, letter(name="Nobody Atall")))

    def test_the_students_details_never_change(self):
        before = tuple(application(self.email))[:3], _one("SELECT data_json FROM student_applications WHERE id=?", (self.app_id,))[0]
        uid = self.ready(name="Amina W. Njeri", born="1 January 1999")
        issue(self.admin, uid, difference_explained="The university confirmed by telephone that this is her.")
        self.assertEqual((tuple(application(self.email))[:3], _one("SELECT data_json FROM student_applications WHERE id=?", (self.app_id,))[0]), before)


class MatchingTests(LetterCase):
    def test_a_different_person_needs_an_explanation(self):
        uid = self.ready(name="Peter Otieno", born="1 January 1999")
        self.assertIn("data-differences", page(f"/admin/admission-letters/{uid}", self.admin))
        for text in ("", "ok"):
            issue(self.admin, uid, difference_explained=text)
            self.assertEqual(row(uid)["status"], al.CHECKED)
        self.assertEqual(self.notices(), [])
        issue(self.admin, uid, difference_explained="Married name; the registry confirmed it on 14 November.")
        self.assertEqual(row(uid)["status"], al.ISSUED)
        self.assertIn("Married name", row(uid)["difference_explained"])

    def test_a_letter_naming_another_application_cannot_be_issued_here(self):
        other, other_email, other_id = student()
        other_ref = application(other_email)["reference"]
        record_submission(self.admin, self.app_id); record_submission(self.admin, other_id)
        uid = upload(self.admin, self.app_id, letter(other_ref))
        issue(self.admin, uid, difference_explained="I am quite sure that this is fine.")
        self.assertEqual(row(uid)["status"], al.CHECKED)
        self.admin.post(f"/admin/admission-letters/{uid}", {"action": "move", "application_id": str(other_id)})
        self.assertEqual((row(uid)["application_id"], results(uid)["reference"]), (other_id, "Match"))
        self.assertIn("Letter moved to another application", history(self.app_id))
        issue(self.admin, uid)
        self.assertEqual((len(self.notices(other_email)), self.notices()), (1, []))
        self.assertEqual(self.client.get(f"/my-admission/letters/{row(uid)['letter_id']}").status_code, 404)

    def test_the_same_file_cannot_go_to_two_students(self):
        raw = letter()
        self.assertTrue(upload(self.admin, self.app_id, raw))
        _c, _e, other_id = student()
        self.assertIsNone(upload(self.admin, other_id, raw))

    def test_another_university_is_noticed(self):
        uid = self.ready(university="University of Nairobi")
        self.assertEqual(results(uid)["university"], "Different")
        issue(self.admin, uid)
        self.assertEqual(row(uid)["status"], al.CHECKED)

    def test_a_readable_letter_without_the_name_is_not_taken_for_granted(self):
        rows = al.compare("University of Oxford\nOffer of admission for the applicant", {"name": NAME, "university": "University of Oxford"})
        self.assertEqual(al.differences(rows), ["Full name"])
        self.assertEqual(al.differences(al.compare("", {"name": NAME, "university": "University of Oxford"})), [])

    def test_names_in_another_order_and_dates(self):
        expected = {"name": "Amina Wanjiru Njoroge", "born": "2004-05-01", "university": "Côte d’Azur University"}
        found = {r["key"]: r["result"] for r in al.compare("Cote d'Azur University\nNAME: NJOROGE, Amina Wanjiru\nDate of birth\n1st May 2004", expected)}
        self.assertEqual((found["name"], found["born"], found["university"]), ("Match", "Match", "Match"))
        found = {r["key"]: r["result"] for r in al.compare("Name: Amina Otieno\nDOB: 05/01/2004", expected)}
        self.assertEqual((found["name"], found["born"]), ("Different", "Match"), "05/01/2004 can be read in two ways")

    def test_admission_details_are_never_guessed(self):
        self.assertEqual(al.suggestions("Dear student,\nDate of birth: 1 May 2004\nCourse start date: 4 October 2027"), {"programme_start_date": "2027-10-04"})
        self.assertNotIn("decision_date", al.suggestions("Date: 03/04/2026"))
        self.assertEqual(al.suggestions("Date: 3 April 2026")["decision_date"], "2026-04-03")


class IssueTests(LetterCase):
    def test_issue_needs_the_submission_and_both_confirmations(self):
        uid = upload(self.admin, self.app_id, letter(self.ref))
        issue(self.admin, uid)
        self.assertEqual(row(uid)["status"], al.CHECKED, "never sent to the university")
        record_submission(self.admin, self.app_id)
        for missing in ({"letter_genuine": ""}, {"letter_belongs": ""}, {"university_reference": ""}, {"decision_date": "2099-01-01"}):
            issue(self.admin, uid, **missing)
            self.assertEqual((row(uid)["status"], self.notices()), (al.CHECKED, []), missing)
        self.assertEqual(application(self.email)["admission_status"], "Submitted to University")

    def test_the_whole_way_to_the_student(self):
        uid = self.ready()
        issue(self.admin, uid)
        self.assertEqual((row(uid)["status"], application(self.email)["admission_status"]), (al.ISSUED, "Accepted by University"))
        [message] = self.notices()
        for body in (message.get_body(("plain",)).get_content(), message.get_body(("html",)).get_content()):
            body = re.sub(r"<[^>]+>", "", body)
            for words in ("Dear ", "Congratulations!", "an admission letter has been received from University of Oxford regarding your application.",
                          "Your admission letter is now available in your student dashboard.", "programme information and any instructions provided by the university.",
                          "review the applicable student visa requirements and begin the visa application process.", "Africa ScholarBridge Team", SITE + "/"):
                self.assertIn(words, " ".join(body.split()))
        self.assertEqual([p for p in message.walk() if p.get_filename()], [], "the letter is not attached")
        html = page("/my-admission", self.client)
        for words in ("Admission Letter Received", "University of Oxford", "BSc Computer Science", "2026-11-12", "data-university-letter", "Proceed to Visa Application Guidance",
                      "Congratulations on your university admission! Your next step is to prepare for your student visa application.", "Student visa progress", "Latest notifications"):
            self.assertIn(words, html)
        self.assertIn("Admission Letter Received", page("/my-dashboard", self.client))
        self.assertIn("immigration authority", page("/notifications", self.client))
        self.assertEqual(_one("SELECT status FROM student_visa_progress WHERE application_id=?", (self.app_id,))[0], al.VISA_LETTER_ISSUED)

    def test_no_second_issue_and_no_second_notice(self):
        uid = self.ready()
        for _ in range(3):
            issue(self.admin, uid)
        self.assertEqual(len(self.notices()), 1)
        self.assertEqual(_one("SELECT COUNT(*) FROM university_admission_letters WHERE application_id=?", (self.app_id,))[0], 1)
        page("/my-admission", self.client); page(f"/admin/admission-letters/{uid}", self.admin)
        self.assertEqual(len(self.notices()), 1)

    def test_nothing_leaves_when_saving_fails(self):
        uid = self.ready()
        with mock.patch.object(app_module, "_record_history", side_effect=RuntimeError("disk full")):
            try:
                issue(self.admin, uid)
            except RuntimeError:
                pass
        self.assertEqual((row(uid)["status"], self.notices()), (al.CHECKED, []))
        self.assertEqual(_one("SELECT COUNT(*) FROM email_deliveries WHERE kind LIKE 'admission_letter:%' AND student_id=(SELECT student_id FROM student_applications WHERE id=?)", (self.app_id,))[0], 0)

    def test_email_failure_keeps_the_letter_and_can_be_repeated(self):
        uid = self.ready()
        FakeSMTP.fail = "login"
        issue(self.admin, uid)
        self.assertEqual((row(uid)["status"], self.notices()), (al.ISSUED, []))
        self.assertIn("Failed", page(f"/admin/admission-letters/{uid}", self.admin))
        FakeSMTP.fail = None
        self.admin.post(f"/admin/admission-letters/{uid}", {"action": "resend"})
        self.assertEqual(len(self.notices()), 1)
        self.admin.post(f"/admin/admission-letters/{uid}", {"action": "resend"})
        self.assertEqual(len(self.notices()), 2, "staff asked for it")
        self.assertEqual(history(self.app_id).count("Notice sent again"), 2)

    def test_replacement_keeps_the_history(self):
        first = self.ready()
        issue(self.admin, first)
        self.client.post("/my-admission/visa-progress", {"visa_progress": al.VISA_IN_PROGRESS})
        second = upload(self.admin, self.app_id, letter(self.ref, salt="corrected"))
        issue(self.admin, second)
        self.assertEqual(row(second)["status"], al.CHECKED, "a reason is needed")
        issue(self.admin, second, replace_reason="The start date was wrong.")
        self.assertEqual((row(first)["status"], row(first)["status_reason"], row(second)["status"]), (al.REPLACED, "The start date was wrong.", al.ISSUED))
        self.assertEqual(self.client.get(f"/my-admission/letters/{row(first)['letter_id']}").status_code, 404)
        self.assertEqual(self.client.get(f"/my-admission/letters/{row(second)['letter_id']}").status_code, 200)
        self.assertEqual(self.admin.get(f"/admin/admission-letters/{first}/file").status_code, 200, "the earlier original stays")
        self.assertEqual(len(self.notices()), 2)
        self.assertEqual(_one("SELECT status FROM student_visa_progress WHERE application_id=?", (self.app_id,))[0], al.VISA_IN_PROGRESS, "not set back")
        self.assertIn("Letter replaced", history(self.app_id))

    def test_the_older_form_cannot_go_around_the_comparison(self):
        record_submission(self.admin, self.app_id)
        self.admin.post(f"/admin/admissions/{self.app_id}", {"action": "decision", "decision": "Accepted by University", "letter_checked": "yes", "university_reference": "X1",
                                                             "decision_date": "2026-11-10", "evidence": (io.BytesIO(letter(name="Peter Otieno")), "o.pdf")})
        self.assertEqual((application(self.email)["admission_status"], self.notices()), ("Submitted to University", []))
        self.assertEqual(_one("SELECT COUNT(*) FROM admission_letter_uploads WHERE application_id=?", (self.app_id,))[0], 0)

    def test_discard_and_withdraw(self):
        uid = self.ready()
        self.admin.post(f"/admin/admission-letters/{uid}", {"action": "discard", "reason": "Sent twice by the university"})
        issue(self.admin, uid)
        self.assertEqual(row(uid)["status"], al.DISCARDED)
        uid = self.ready()
        issue(self.admin, uid)
        self.admin.post(f"/admin/admissions/{self.app_id}", {"action": "withdraw_letter", "letter_id": str(row(uid)["letter_id"]), "reason": "Issued in error"})
        self.assertEqual(_one("SELECT status FROM university_admission_letters WHERE id=?", (row(uid)["letter_id"],))[0], "Active", "a Reviewer cannot")
        make_admin("Admin").post(f"/admin/admissions/{self.app_id}", {"action": "withdraw_letter", "letter_id": str(row(uid)["letter_id"]), "reason": "Issued in error"})
        self.assertEqual(self.client.get(f"/my-admission/letters/{row(uid)['letter_id']}").status_code, 404)
        self.assertNotIn("data-visa-progress", page("/my-admission", self.client))

    def test_audit_names_the_people(self):
        uid = self.ready()
        issue(self.admin, uid)
        self.assertEqual(row(uid)["uploaded_by_user_id"], row(uid)["issued_by_user_id"])
        self.assertIsNotNone(row(uid)["issued_by_user_id"])
        actions = {r[0] for r in query_rows("SELECT action FROM admin_audit_log WHERE target_label=?", (f"Application {self.ref}",))}
        self.assertLessEqual({"university_letter_uploaded", "university_decision_recorded", "university_letter_issued"}, actions)
        self.assertEqual(history(self.app_id)[:2], ["Letter uploaded", "Letter issued to the student"])


class AccessTests(LetterCase):
    def test_only_the_student_and_authorised_staff(self):
        uid = self.ready()
        issue(self.admin, uid)
        lid = row(uid)["letter_id"]
        other, _e, _r = register_student()
        for path in (f"/my-admission/letters/{lid}", "/my-admission/visa-guidance"):
            self.assertEqual((self.client.get(path).status_code, other.get(path).status_code, Client().get(path).status_code), (200, 404, 302), path)
        self.assertIn("no-store", self.client.get(f"/my-admission/letters/{lid}").headers["Cache-Control"])
        for path in (f"/admin/admission-letters/{uid}/file", f"/admin/admission-letters/{uid}", "/admin/admission-letters"):
            self.assertEqual((self.client.get(path).status_code, Client().get(path).status_code), (302, 302), path)
        name = row(uid)["stored_name"]
        for path in (f"/static/{name}", f"/uploads/{name}", f"/static/uploads/{name}"):
            self.assertIn(self.client.get(path).status_code, (302, 404))

    def test_staff_without_the_permission_cannot_upload_or_issue(self):
        uid = self.ready()
        support = make_admin("Support")
        self.assertEqual(issue(support, uid).status_code, 403)
        self.assertEqual(support.post("/admin/admission-letters", {"application_id": str(self.app_id)}).status_code, 403)
        self.assertEqual(support.post(f"/admin/admissions/{self.app_id}", {"action": "visa_progress", "visa_progress": al.VISA_APPROVED, "note": "seen it"}).status_code, 403)
        self.assertEqual(row(uid)["status"], al.CHECKED)

    def test_forms_need_the_token(self):
        uid = self.ready()
        self.assertEqual(self.admin.c.post(f"/admin/admission-letters/{uid}", data={"action": "discard", "reason": "no token"}).status_code, 400)
        self.assertEqual(self.client.c.post("/my-admission/acknowledge").status_code, 400)

    def test_receipt(self):
        uid = self.ready()
        issue(self.admin, uid)
        lid = row(uid)["letter_id"]
        self.client.get(f"/my-admission/letters/{lid}?view=1"); self.client.get(f"/my-admission/letters/{lid}")
        self.assertIn("Confirm that I have my letter", page("/my-admission", self.client))
        self.client.post("/my-admission/acknowledge"); self.client.post("/my-admission/acknowledge")
        receipt = _one("SELECT * FROM admission_letter_receipts WHERE letter_id=?", (lid,))
        self.assertTrue(receipt["opened_at"] and receipt["downloaded_at"] and receipt["acknowledged_at"])
        self.assertEqual(history(self.app_id).count("Student confirmed that the letter was received"), 1)
        self.assertIn("data-acknowledged", page("/my-admission", self.client))
        self.assertEqual(_one("SELECT COUNT(*) FROM admission_letter_receipts WHERE letter_id=?", (lid,))[0], 1)


class VisaTests(LetterCase):
    def setUp(self):
        super().setUp()
        self.uid = self.ready()
        issue(self.admin, self.uid)

    def status(self):
        return tuple(_one("SELECT status, reported_by FROM student_visa_progress WHERE application_id=?", (self.app_id,)))

    def test_guidance_explains_the_official_procedure_and_keeps_the_gtdc_link(self):
        html = page("/my-admission/visa-guidance", self.client)
        for words in ("official procedure", "https://www.gov.uk/student-visa", "https://globaltraveldocumentation.co.ke/", "Only that authority can approve or refuse a visa."):
            self.assertIn(words, html)
        self.assertEqual(self.status(), (al.VISA_GUIDANCE, "Student"))
        self.client.post("/my-admission/visa-progress", {"visa_progress": al.VISA_SUBMITTED})
        page("/my-admission/visa-guidance", self.client)
        self.assertEqual(self.status()[0], al.VISA_SUBMITTED, "reading the page again changes nothing")

    def test_student_and_staff_reports_are_kept_apart(self):
        self.client.post("/my-admission/visa-progress", {"visa_progress": al.VISA_IN_PROGRESS})
        self.assertEqual(self.status(), (al.VISA_IN_PROGRESS, "Student"))
        self.assertIn("As you told us", page("/my-admission", self.client))
        for wrong in (al.VISA_RECEIVED, "Visa issued by Africa ScholarBridge", ""):
            self.client.post("/my-admission/visa-progress", {"visa_progress": wrong})
            self.assertEqual(self.status()[0], al.VISA_IN_PROGRESS)
        act = lambda **d: self.admin.post(f"/admin/admissions/{self.app_id}", {"action": "visa_progress", **d})
        act(visa_progress=al.VISA_APPROVED)
        self.assertEqual(self.status()[0], al.VISA_IN_PROGRESS, "staff must say how they know")
        act(visa_progress=al.VISA_APPROVED, note="Saw the visa in the student's passport")
        self.assertEqual(self.status(), (al.VISA_APPROVED, "Staff"))
        self.assertIn("Visa approved", page("/notifications", self.client))
        rows = query_rows("SELECT status, reported_by FROM student_visa_progress_history WHERE application_id=? ORDER BY id", (self.app_id,))
        self.assertEqual(rows, [(al.VISA_RECEIVED, "Staff"), (al.VISA_LETTER_ISSUED, "Staff"), (al.VISA_IN_PROGRESS, "Student"), (al.VISA_APPROVED, "Staff")])

    def test_every_stage_shows_and_nobody_claims_to_issue_visas(self):
        for stage in al.VISA_BY_STUDENT:
            self.client.post("/my-admission/visa-progress", {"visa_progress": stage})
            html = page("/my-admission", self.client)
            self.assertIn(f'data-visa-progress="{stage}"', html)
            self.assertIn("Africa ScholarBridge does not issue visas.", html)
            self.assertIn(stage, page(f"/admin/admissions/{self.app_id}", self.admin))
        self.assertEqual(sum(1 for s in al.VISA_STAGES), 8)

    def test_progress_does_not_touch_the_passport_and_visa_rules(self):
        before = query_rows("SELECT document_key, status FROM application_documents WHERE application_id=?", (self.app_id,))
        self.client.post("/my-admission/visa-progress", {"visa_progress": al.VISA_APPROVED})
        self.assertEqual(query_rows("SELECT document_key, status FROM application_documents WHERE application_id=?", (self.app_id,)), before)

    def test_a_student_without_a_letter_has_no_visa_section(self):
        other, _e, _a = student()
        self.assertNotIn("data-visa-progress", page("/my-admission", other))
        self.assertEqual(other.post("/my-admission/visa-progress", {"visa_progress": al.VISA_APPROVED}).status_code, 404)

    def test_a_letter_issued_before_this_version(self):
        run_sql("DELETE FROM student_visa_progress WHERE application_id=?", (self.app_id,))
        run_sql("DELETE FROM admission_letter_uploads WHERE id=?", (self.uid,))
        self.assertIn(f'data-visa-progress="{al.VISA_LETTER_ISSUED}"', page("/my-admission", self.client))
        page("/my-admission/visa-guidance", self.client)
        self.assertEqual(self.status(), (al.VISA_GUIDANCE, "Student"))


if __name__ == "__main__":
    unittest.main()
