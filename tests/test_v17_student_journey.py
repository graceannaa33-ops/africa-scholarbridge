"""v17: flexible passport and visa workflow, internal university applications, journey tracker, messages."""
import io
import json
import os
import re
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_platform_workflows as tpw  # noqa: E402
from test_platform_workflows import (Client, PERSONAL, _db, _one, _pdf_bytes, _unique, application, complete, make_admin,  # noqa: E402
                                     record_offer, record_submission, register_student, start, submit, university_id)
import app as app_module  # noqa: E402
import journey  # noqa: E402

URL = "https://globaltraveldocumentation.co.ke/"
PASSPORT = {"yes": journey.PASSPORT_VALID, "progress": journey.PASSPORT_IN_PROGRESS, "no": journey.PASSPORT_NONE}
VISA = {"yes": journey.VISA_ISSUED, "progress": journey.VISA_IN_PROGRESS, "no": journey.VISA_NONE, "none_needed": journey.VISA_NOT_NEEDED}


def text(client, url):
    r = client.get(url)
    assert r.status_code == 200, (url, r.status_code)
    return r.get_data(as_text=True)


def travel(client, passport, visa, **extra):
    return client.post("/travel-documents", {"passport_status": PASSPORT[passport], "visa_status": VISA[visa], **extra})


def stages(client, url="/my-dashboard"):
    return re.findall(r'data-stage="(\w+)" data-state="(\w+)"', text(client, url))


def student(slug="admission", send=True, passport_docs=False):
    client, email, _ = register_student()
    start(client, slug)
    complete(client, slug)
    if send:
        submit(client)
    if not passport_docs:
        conn = _db()
        app_id = application(email)["id"]
        conn.execute("DELETE FROM application_documents WHERE document_key IN ('passport','student_visa') AND application_id=?", (app_id,))
        if send:  # an application submitted before v20 made both documents compulsory
            conn.execute("UPDATE student_applications SET document_rules=18 WHERE id=?", (app_id,))
        conn.commit(); conn.close()
    return client, email, application(email)["id"]


def main_part(html):
    return html.split('<main id="main">')[1].split("</main>")[0]


def shown(html, what):
    """Whether an element with this attribute is in the page and not hidden."""
    tags = re.findall(r"<[a-z]+ [^>]*" + re.escape(what) + r"[^>]*>", html)
    return any(" hidden" not in t for t in tags)


class TravelQuestionTests(unittest.TestCase):
    """v18: one question with five answers; help and upload fields follow the answer."""

    def check(self, answer, help_):
        client, email, app_id = student(send=False)
        r = client.post("/travel-documents", {"answer": answer, "next": "documents"})
        self.assertTrue(r.headers["Location"].endswith("/application/documents-step#travel"))
        for url in ("/travel-documents", "/application/documents-step"):
            html = text(client, url)
            if url == "/travel-documents":  # v26.1: the question is asked there only
                self.assertIn("Do you have a valid passport and a student visa?", html)
                self.assertRegex(html, rf'value="{answer}" checked')
            self.assertEqual((shown(html, 'data-travel-upload="passport"'), shown(html, 'data-travel-upload="visa"'), shown(html, "data-travel-help")),
                             (True, True, help_), url)
            link = re.search(r"<a [^>]*data-travel-link[^>]*>[^<]*", html).group(0)
            for part in (f'href="{URL}"', 'target="_blank"', "noopener", "Request Passport or Visa Assistance"):
                self.assertIn(part, link)
        submit(client)
        self.assertEqual(application(email)["status"], "Draft", "v20: no answer replaces the documents")
        client.upload("passport")
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted", "v26.1: a passport is enough")

    def test_answers(self):
        self.check("both", True)
        for answer in ("passport_only", "visa_only", "need_both"):
            self.check(answer, True)

    def test_message_and_claims(self):
        client, _e, _a = student(send=False)
        client.post("/travel-documents", {"answer": "need_both"})
        html = main_part(text(client, "/travel-documents"))
        self.assertIn("You need a passport to continue. You do not need a visa to apply.", html)
        self.assertNotIn("Your application can continue", html)
        self.assertNotIn("Before you pay GTDC", html, "v26.2: removed at the owner's request; the facts stay in the Terms")
        self.assertIn("GTDC is a private company. It is not a government office and it charges its own fees.", text(client, "/terms"))
        self.assertNotIn("same owner", html, "v26.1: removed, the owner states that it is wrong")

    def test_update_after_submission_keeps_history_and_earlier_files(self):
        client, email, app_id = student()
        client.post("/travel-documents", {"answer": "need_both"})
        travel(client, "yes", "progress", passport_country="Kenya", passport_expiry="2035-05-01")
        sid = application(email)["student_id"]
        row = _one("SELECT * FROM student_travel_status WHERE student_id=?", (sid,))
        self.assertEqual((row["passport_expiry"], row["visa_status"]), ("2035-05-01", VISA["progress"]))
        self.assertEqual(_one("SELECT COUNT(*) FROM student_travel_history WHERE student_id=?", (sid,))[0], 2)
        client.upload("passport", name="old.pdf")
        client.upload("passport", name="renewed.pdf")
        self.assertEqual(_one("SELECT original_name FROM application_documents WHERE application_id=? AND document_key='passport'", (app_id,))[0], "renewed.pdf")
        self.assertEqual(_one("SELECT original_name FROM application_document_history WHERE application_id=?", (app_id,))[0], "old.pdf")
        client.post("/travel-documents", {"answer": "approved"})
        self.assertNotEqual(_one("SELECT answer FROM student_travel_status WHERE student_id=?", (sid,))[0], "approved")

    def test_staff_can_open_the_stage_before_an_offer(self):
        client, email, app_id = student()
        admin = make_admin()
        self.assertNotIn("Your placement has reached this stage", text(client, "/my-dashboard"))
        admin.post(f"/admin/admissions/{app_id}", {"action": "request_travel"})
        self.assertIsNone(application(email)["travel_requested_at"], "a reason is needed")
        admin.post(f"/admin/admissions/{app_id}", {"action": "request_travel", "reason": "The university asks for a passport copy."})
        self.assertIn("Your placement has reached this stage", text(client, "/my-dashboard"))
        self.assertIn("Required at this stage", text(client, "/application/documents-step"))
        self.assertIn("The university asks for a passport copy.", text(client, "/notifications"))


class UniversityChoiceTests(unittest.TestCase):
    def test_05_select_with_alternatives_and_intake(self):
        client, email, _ = register_student()
        start(client, "admission")
        ug, nb = university_id("Makerere University"), university_id("University of Nairobi")
        form = {"Course/Programme Other": "BSc Nursing", "Intended Study Level": "Undergraduate / Bachelor's Degree", "Intended Intake Month": "October",
                "alternatives_shown": "1", "alt_university_2": str(ug), "alt_programme_2": "Nursing", "alt_university_3": str(nb)}
        client.post("/application/form?step=choices", form)
        app_id = application(email)["id"]
        rows = lambda: [tuple(r) for r in _db().execute("SELECT rank, university_id, programme FROM application_university_preferences WHERE application_id=? ORDER BY rank", (app_id,))]
        self.assertEqual(rows(), [(2, ug, "Nursing"), (3, nb, None)])
        self.assertEqual(json.loads(application(email)["data_json"])["Intended Intake Month"], "October")
        client.post("/application/form?step=choices", {**form, "alt_university_3": str(ug)})
        self.assertEqual(rows(), [(2, ug, "Nursing")], "no duplicate preferences")
        client.post("/application/form?step=choices", {**form, "alt_university_2": str(university_id()), "alt_university_3": ""})
        self.assertEqual(rows(), [], "the first choice is not also an alternative")
        self.assertIn("data-add-alternative", text(client, f"/universities/{nb}"))
        client.post(f"/universities/{nb}/add-alternative")
        self.assertEqual(rows(), [(2, nb, None)])
        client.upload("passport"); client.upload("student_visa")  # v20: needed to open the review page
        self.assertIn("University of Nairobi", text(client, "/application/review"))

    def test_autosave(self):
        client, email, _ = register_student()
        start(client, "admission")
        r = client.post("/application/autosave?step=personal", {**PERSONAL, "Full Legal Name": "Auto Saved"})
        self.assertEqual((r.status_code, r.get_json()["saved"]), (200, True))
        self.assertEqual(json.loads(application(email)["data_json"])["Full Legal Name"], "Auto Saved")
        client.post("/application/form?step=academic", tpw.ACADEMIC_SECONDARY)
        r = client.post("/application/autosave?step=academic", {"Education Level": "Diploma"})
        self.assertFalse(r.get_json()["saved"])
        self.assertEqual(json.loads(application(email)["data_json"])["Education Level"], "Secondary School Completed", "answers are not lost by a slip")
        self.assertEqual(client.post("/application/autosave?step=funding", {}).status_code, 409, "not part of this pathway")
        complete(client, "admission"); submit(client)
        self.assertEqual(client.post("/application/autosave?step=personal", PERSONAL).status_code, 409, "read-only after submission")


class AdmissionWorkflowTests(unittest.TestCase):
    def test_06_to_10_from_submission_to_letter(self):
        client, email, app_id = student()
        dash = text(client, "/dashboard")
        self.assertIn("data-submitted", dash)
        draft, _e, _a = student(send=False)
        self.assertIn("data-journey-now>Submit your application<", text(draft, "/my-dashboard"), "a draft never sounds submitted")
        self.assertIn(application(email)["reference"], dash)
        self.assertIn("It has not been sent to the university yet", dash)
        self.assertNotIn("data-submitted", text(client, "/dashboard"), "shown once")
        self.assertEqual(dict(stages(client))["submitted"], "done")
        self.assertEqual(dict(stages(client))["processing"], "next")

        admin = make_admin()
        act = lambda **d: admin.post(f"/admin/admissions/{app_id}", d)
        act(action="assessment", qualifications="Yes", requirements="Needs attention", documents="Yes", suitability="Yes", materials="Not checked", note="SECRET-NOTE")
        act(action="communication", happened_on="2026-10-02", direction="Sent", channel="Email", summary="Asked about SECRET-INTAKE")
        self.assertEqual(json.loads(_one("SELECT items_json FROM admission_assessments WHERE application_id=?", (app_id,))[0])["requirements"], "Needs attention")
        self.assertNotIn("SECRET", text(client, "/my-dashboard") + text(client, "/dashboard") + text(client, "/application/dashboard"))

        # A decision or an offer cannot be recorded before the application was really sent.
        act(action="decision", decision="Accepted by University", university_reference="X", decision_date="2026-11-01", letter_checked="yes")
        act(action="processing_status", component_status="University Decision Pending")
        self.assertEqual(application(email)["admission_status"], "Submitted")
        act(action="processing_status", component_status="Preparing University Application")
        self.assertEqual(dict(stages(client))["processing"], "now")
        self.assertIn("It has not been sent yet", text(client, "/my-dashboard"))
        record_submission(admin, app_id, confirm_sent="")
        self.assertEqual(application(email)["admission_status"], "Preparing University Application", "needs confirmation")
        record_submission(admin, app_id, university_reference="OX-77")
        self.assertEqual(application(email)["admission_status"], "Submitted to University")
        self.assertIn("has been sent to the university", text(client, "/my-dashboard"))

        # No letter, or an unchecked letter: no offer.
        base = dict(action="decision", decision="Accepted by University", university_reference="OX/1", decision_date="2026-11-01")
        act(**base, letter_checked="yes")
        act(**base, evidence=(io.BytesIO(_pdf_bytes()), "offer.pdf"))
        act(**base, letter_checked="yes", evidence=(io.BytesIO(b"MZ fake"), "offer.pdf"))
        self.assertEqual(application(email)["admission_status"], "Submitted to University")
        self.assertEqual(_one("SELECT COUNT(*) FROM university_admission_decisions WHERE application_id=?", (app_id,))[0], 0, "nothing half-saved")
        self.assertNotIn("Congratulations", text(client, "/my-dashboard"))

        record_offer(admin, app_id)
        dash = text(client, "/my-dashboard")
        self.assertIn("Congratulations on your university admission!", dash)
        self.assertIn("Your placement has reached this stage", dash)
        self.assertIn("Congratulations!", text(client, "/notifications"))
        state = dict(stages(client))
        self.assertEqual((state["offer"], state["travel"], state["final"]), ("done", "now", "next"))
        letter = _one("SELECT id FROM university_admission_letters WHERE application_id=? AND status='Active'", (app_id,))[0]
        r = client.get(f"/my-admission/letters/{letter}")
        self.assertTrue(r.data.startswith(b"%PDF") and "attachment" in r.headers["Content-Disposition"] and "no-store" in r.headers["Cache-Control"])
        self.assertIn("inline", client.get(f"/my-admission/letters/{letter}?view=1").headers["Content-Disposition"])
        other, _e, _r = register_student()
        self.assertEqual(other.get(f"/my-admission/letters/{letter}").status_code, 404)
        self.assertEqual(other.get(f"/admin/university-letters/{letter}").status_code, 302)
        self.assertEqual(Client().get(f"/my-admission/letters/{letter}").status_code, 302)

        # Travel stage: the student's own answer is not an approval; accepted copies are.
        travel(client, "yes", "yes")
        client.upload("passport"); client.upload("student_visa")
        self.assertEqual(dict(stages(client))["travel"], "now")
        for doc in _db().execute("SELECT id FROM application_documents WHERE application_id=? AND document_key IN ('passport','student_visa')", (app_id,)).fetchall():
            admin.post(f"/admin/applications/{app_id}", {"action": "document", "document_id": str(doc["id"]), "document_status": "Verified"})
        self.assertEqual(dict(stages(client))["travel"], "done")
        act(action="final_stage", final_stage="Preparation for International Study")
        self.assertEqual(dict(stages(client))["final"], "now")
        act(action="final_stage", final_stage="Application Completed")
        self.assertEqual(dict(stages(client))["final"], "done")

        logged = {r[0] for r in _db().execute("SELECT action FROM application_audit_log WHERE application_id=?", (app_id,))}
        self.assertTrue({"admission_assessment", "university_communication", "university_submission_recorded", "university_letter_uploaded", "final_stage"} <= logged)

        # A corrected decision withdraws the letter.
        act(action="decision", decision="Rejected by University", university_reference="OX/2", decision_date="2026-11-03")
        self.assertEqual(client.get(f"/my-admission/letters/{letter}").status_code, 404)
        self.assertNotIn("Congratulations on", text(client, "/my-dashboard"))

    def test_alternative_used_after_a_refusal(self):
        client, email, app_id = student(send=False, passport_docs=True)
        nb = university_id("University of Nairobi")
        client.post(f"/universities/{nb}/add-alternative")
        submit(client)
        admin = make_admin()
        use = lambda: admin.post(f"/admin/admissions/{app_id}", {"action": "use_preference", "rank": "2", "reason": "Second choice suits the programme"})
        record_submission(admin, app_id)
        use()
        self.assertEqual(application(email)["university_id"], university_id(), "not while the first university is deciding")
        admin.post(f"/admin/admissions/{app_id}", {"action": "decision", "decision": "Rejected by University", "university_reference": "R", "decision_date": "2026-11-01"})
        self.assertEqual(dict(stages(client))["offer"], "ended")
        self.assertNotIn("travel", dict(stages(client)), "no irrelevant stages")
        use()
        row = application(email)
        self.assertEqual((row["university_id"], row["admission_status"]), (nb, "Under Review"))
        self.assertEqual(dict(stages(client))["offer"], "next", "the earlier refusal belongs to the other university")
        admin.post(f"/admin/admissions/{app_id}", {"action": "decision", "decision": "Rejected by University", "university_reference": "R", "decision_date": "2026-11-01"})
        self.assertEqual(application(email)["admission_status"], "Under Review", "the new university needs its own submission")
        self.assertIn("Second choice suits the programme", text(client, "/notifications"))

    def test_choices_locked_once_sent(self):
        client, email, app_id = student()
        admin = make_admin()
        record_submission(admin, app_id)
        admin.post(f"/admin/applications/{app_id}", {"action": "status", "status": "Documents Required", "note": "Upload transcript"})
        client.post("/application/form?step=choices", {"Country of Institution": "Kenya", "University Selection": "University of Nairobi"})
        self.assertEqual(application(email)["university_id"], university_id())

    def test_permissions(self):
        _c, _e, app_id = student()
        support = make_admin("Support")
        for action in ("assessment", "communication", "university_submission", "letter", "travel_status", "final_stage", "use_preference"):
            self.assertEqual(support.post(f"/admin/admissions/{app_id}", {"action": action}).status_code, 403, action)


class FundingAndCombinedTests(unittest.TestCase):
    def test_13_funding_needs_a_passport_and_never_a_visa(self):
        """v26 (owner's decision, 18 Dec 2026) replaces the v25 rule that funding asked for neither."""
        client, email, app_id = student("funding", send=False)
        page = main_part(text(client, "/application/documents-step"))
        for word in ('data-document="passport"', "data-travel-help", URL, "confirm who you are"):
            self.assertIn(word, page)
        self.assertNotIn('data-document="student_visa"', page)
        self.assertEqual(client.upload("student_visa").status_code, 400)
        self.assertEqual(client.get("/travel-documents").status_code, 200)
        submit(client)
        self.assertEqual(application(email)["status"], "Draft")
        client.upload("passport")
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")
        self.assertEqual([k for k, _s in stages(client)], ["account", "profile", "submitted", "review", "assessment", "funded", "payment"])

    def test_14_combined_shows_two_separate_tracks(self):
        client, email, app_id = student("both")
        html = text(client, "/my-dashboard")
        placement, fund = html.split("data-funding-journey")
        keys = lambda h: re.findall(r'data-stage="(\w+)"', h)
        self.assertEqual(keys(placement), ["account", "profile", "university", "submitted", "review", "processing", "offer", "travel", "final"])
        self.assertEqual(keys(fund), ["assessment", "funded", "payment"])
        admin = make_admin()
        # Funding is assessed and approved without any travel document, before any admission decision.
        tpw.verify_and_approve(admin, app_id)
        row = application(email)
        self.assertEqual((row["admission_status"], row["funding_status"]), ("Submitted", "Approved"))
        self.assertEqual((dict(stages(client))["funded"], dict(stages(client))["payment"], dict(stages(client))["offer"]), ("done", "now", "next"))
        record_offer(admin, app_id)
        self.assertIn("Your funding request is decided separately.", text(client, "/my-dashboard"))
        admin.post(f"/admin/admissions/{app_id}", {"action": "final_stage", "final_stage": "Application Completed"})
        self.assertIsNone(application(email)["final_stage"], "funding is still open")


class MessageTests(unittest.TestCase):
    def test_conversation_is_private_and_escaped(self):
        client, email, app_id = student()
        client.post("/messages", {"body": "Hello <script>alert(1)</script>"})
        admin = make_admin("Support")
        sid = application(email)["student_id"]
        self.assertIn("students with unread messages", text(admin, "/admin/dashboard"))
        thread = text(admin, f"/admin/messages/{sid}")
        self.assertIn("&lt;script&gt;", thread)
        admin.post(f"/admin/messages/{sid}", {"body": "Thank you, REPLY-17"})
        self.assertIn("1 new", text(client, "/my-dashboard"))
        self.assertIn("REPLY-17", text(client, "/messages"))
        self.assertNotIn("1 new", text(client, "/my-dashboard"))
        other, _e, _r = register_student()
        self.assertNotIn("REPLY-17", text(other, "/messages"))
        self.assertEqual(other.get(f"/admin/messages/{sid}").status_code, 302)
        client.post("/messages", {"body": "x" * 3001})
        self.assertEqual(_one("SELECT COUNT(*) FROM student_messages WHERE student_id=?", (sid,))[0], 2)


class PrivacyAndMigrationTests(unittest.TestCase):
    def delete(self, email):
        uid = _one("SELECT id FROM users WHERE email=?", (email,))[0]
        html = make_admin().post(f"/admin/accounts/{uid}/delete", {"reason": "Requested by the applicant", "confirm_email": email,
                                                                   "confirm_permanent": "yes"}, follow_redirects=True).get_data(as_text=True)
        return html, _one("SELECT 1 FROM users WHERE id=?", (uid,)) is None

    def test_deleting_an_account_removes_identity_files(self):
        client, email, app_id = student(passport_docs=True)
        travel(client, "yes", "no")
        client.post("/messages", {"body": "Delete me"})
        client.upload("passport", name="second-copy.pdf")  # leaves an earlier copy in the history
        names = [r[0] for r in _db().execute("""SELECT stored_name FROM application_documents WHERE application_id=? UNION
                                                SELECT stored_name FROM application_document_history WHERE application_id=?""", (app_id, app_id))]
        paths = [os.path.join(app_module.APPLICATION_UPLOAD_DIR, n) for n in names]
        self.assertTrue(len(paths) >= 6 and all(os.path.isfile(p) for p in paths))
        _html, gone = self.delete(email)
        self.assertTrue(gone, "a student with an application can be deleted")
        self.assertFalse([p for p in paths if os.path.exists(p)], "no identity document stays on disk")

    def test_accounts_with_university_decisions_are_kept_with_a_reason(self):
        _c, email, app_id = student()
        record_offer(make_admin(), app_id)
        html, gone = self.delete(email)
        self.assertFalse(gone)
        self.assertIn("recorded university decisions", html)

    def test_migration_is_additive_and_repeatable(self):
        conn = sqlite3.connect(":memory:")
        conn.executescript("""CREATE TABLE users(id INTEGER PRIMARY KEY); CREATE TABLE students(id INTEGER PRIMARY KEY); CREATE TABLE universities(id INTEGER PRIMARY KEY);
            CREATE TABLE student_applications(id INTEGER PRIMARY KEY, status TEXT); CREATE TABLE university_admission_decisions(id INTEGER PRIMARY KEY);
            INSERT INTO student_applications VALUES(1,'Submitted');""")
        journey.migrate(conn.cursor()); journey.migrate(conn.cursor())
        self.assertEqual(conn.execute("SELECT * FROM student_applications").fetchall(), [(1, "Submitted", None, None, None, None)])


if __name__ == "__main__":
    unittest.main()
