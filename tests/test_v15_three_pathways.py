"""v15 tests: the three application workflows and the pathway-specific applicant dashboard.

University Admission and Both browse and select a university first; Education Funding goes straight to
the funding application. Uses the shared temporary database of test_platform_workflows.
"""
import re
import unittest

import test_platform_workflows as tpw
from test_platform_workflows import (ACADEMIC_SECONDARY, BANK, FUNDING, PERSONAL, Client, _db, _one, application, complete,
                                     make_admin, register_student, submit, university_id)


def stepper(html):
    nav = html[html.index('aria-label="Application steps"'):]
    nav = nav[:nav.index("</nav>")]
    return re.findall(r'class="asb-stepper-label">([^<]+)<', nav)


def select(client, slug, uni="University of Oxford", programme=None):
    client.keep_token()
    data = {"pathway": slug}
    if programme:
        data["programme"] = programme
    return client.post(f"/universities/{university_id(uni)}/select", data)


def programme_university():
    """A directory university with a published programme list (set on the temporary test database only)."""
    name = "University of Toronto" if _one("SELECT 1 FROM universities WHERE name=?", ("University of Toronto",)) else "McGill University"
    conn = _db()
    conn.execute("UPDATE universities SET programmes=? WHERE name=?", ("BSc Physics\nBSc Mathematics", name))
    conn.commit(); conn.close()
    return name, "BSc Mathematics"


class UniversityAdmissionTests(unittest.TestCase):
    def test_browse_select_then_apply_and_track(self):
        client, email, _ = register_student()
        r = client.get("/apply/start/admission")
        self.assertTrue(r.headers["Location"].endswith("/universities?select=admission"), "browse universities first")
        self.assertIsNone(application(email), "no application before a university is selected")
        page = client.get("/universities?select=admission").get_data(as_text=True)
        self.assertIn('data-select-mode="admission"', page)
        self.assertIn("Choose your university first.", page)
        shown = len(re.findall(r'data-select-university="(\d+)"', page))
        self.assertEqual(shown, min(24, _one("SELECT COUNT(*) FROM universities WHERE is_active=1")[0]), "existing records only")
        search = client.get("/universities?q=Oxford").get_data(as_text=True)
        self.assertIn("University of Oxford", search)
        self.assertIn("Select This University", search, "search keeps the selection mode")
        detail = client.get(f"/universities/{university_id()}").get_data(as_text=True)
        self.assertIn("Select This University", detail)
        r = select(client, "admission")
        self.assertTrue(r.headers["Location"].endswith("/application/start"))
        r = client.post("/application/start")
        self.assertTrue(tpw.where(r).endswith("/application/form?step=personal"))
        row = application(email)
        self.assertEqual((row["pathway"], row["university_id"], row["status"]), ("international", university_id(), "Draft"))
        html = client.get("/application/form?step=personal").get_data(as_text=True)
        self.assertIn("Step 1 of 5 — Personal Information", html)
        self.assertEqual(stepper(html), ["Personal Information", "Academic Background", "University and Programme Preferences",
                                         "Supporting Documents", "Review and Submission"])
        choices = client.get("/application/form?step=choices").get_data(as_text=True)
        self.assertIn("data-selected-university", choices)
        self.assertNotIn('name="University Selection"', choices, "the university is not asked again")
        complete(client, "admission")
        self.assertEqual(application(email)["university_id"], university_id(), "kept while completing the steps")
        r = submit(client)
        self.assertTrue(tpw.where(r).endswith("/dashboard"), "after submission: the dashboard")
        dash = client.get("/dashboard").get_data(as_text=True)
        self.assertIn('id="admission"', dash)
        self.assertNotIn('id="funding"', dash, "no funding information for university-only applicants")
        for text in ("University of Oxford", "BSc Computer Science", row["reference"], "Admission status",
                     "Document verification", "Not sent to the university yet", "Not issued yet"):
            self.assertIn(text, dash)

    def test_programme_chosen_on_the_university_page_is_filled_in(self):
        name, programme = programme_university()
        client, email, _ = register_student()
        client.get("/apply/start/admission")
        self.assertIn(f"<option>{programme}</option>", client.get(f"/universities/{university_id(name)}").get_data(as_text=True))
        select(client, "admission", name, programme)
        client.post("/application/start")
        data = __import__("json").loads(application(email)["data_json"])
        self.assertEqual((data["University Selection"], data["Course/Programme"]), (name, programme))

    def test_visitor_browses_selects_then_registers(self):
        client = Client()
        r = client.get("/apply/start/admission")
        self.assertTrue(r.headers["Location"].endswith("/universities?select=admission"), "browsing needs no account")
        self.assertIn("Select This University", client.get("/universities?select=admission").get_data(as_text=True))
        r = select(client, "admission", "McGill University")
        self.assertIn("/register", r.headers["Location"])
        _c, email, r = register_student(client)
        self.assertTrue(r.headers["Location"].endswith("/my-dashboard?welcome=1"), "new accounts open the dashboard")
        dash = client.get("/my-dashboard?welcome=1").get_data(as_text=True)
        self.assertIn("Your account is ready", dash)
        self.assertIn("data-pending-choice", dash)
        self.assertIn("McGill University", dash)
        client.keep_token()
        self.assertIn("step=personal", client.post("/application/start").headers["Location"])
        self.assertEqual(application(email)["university_id"], university_id("McGill University"))

    def test_change_university_from_the_application(self):
        client, email, _ = register_student()
        tpw.start(client, "admission")
        choices = client.get("/application/form?step=choices").get_data(as_text=True)
        self.assertIn('href="/universities?select=admission">Change university', choices)
        client.get("/universities?select=admission")
        select(client, "admission", "McGill University")
        client.post("/application/start")
        row = application(email)
        self.assertEqual((row["university_id"], row["pathway"]), (university_id("McGill University"), "international"))
        self.assertEqual(_one("SELECT COUNT(*) FROM student_applications WHERE student_id=?", (row["student_id"],))[0], 1)


class EducationFundingTests(unittest.TestCase):
    def test_straight_to_the_funding_application_and_track(self):
        client, email, _ = register_student()
        r = client.get("/apply/education-funding")
        self.assertNotIn("/universities", r.headers["Location"], "no university directory")
        r = client.get(r.headers["Location"])
        self.assertTrue(tpw.where(r).endswith("/application/form?step=personal"))
        html = client.get("/application/form?step=personal").get_data(as_text=True)
        self.assertEqual(stepper(html), ["Personal Information", "Academic Background", "Funding Requirements", "Supporting Documents", "Review and Submission"])
        self.assertIn("Step 1 of 5 — Personal Information", html)
        self.assertIn('value="Amina Wanjiru"', html, "saved account information is reused")
        complete(client, "funding")
        r = submit(client)
        self.assertTrue(tpw.where(r).endswith("/dashboard"))
        dash = client.get("/dashboard").get_data(as_text=True)
        self.assertIn('id="funding"', dash)
        self.assertNotIn('id="admission"', dash, "no university admission information for funding-only applicants")
        for text in (application(email)["reference"], "Amount requested", "KES 150,000.00", "Amount approved",
                     "Amount allocated", "Amount disbursed", "Remaining approved", ">Funding Assessment<"):
            self.assertIn(text, dash)


class BothTests(unittest.TestCase):
    def test_select_university_then_one_combined_application(self):
        client, email, _ = register_student()
        r = client.get("/apply/start/both")
        self.assertTrue(r.headers["Location"].endswith("/universities?select=both"))
        self.assertIn("one combined admission and funding application", client.get("/universities?select=both").get_data(as_text=True))
        select(client, "both")
        client.post("/application/start")
        row = application(email)
        self.assertEqual((row["pathway"], row["university_id"]), ("both", university_id()))
        html = client.get("/application/form?step=personal").get_data(as_text=True)
        self.assertEqual(stepper(html), ["Personal Information", "Academic Background", "University and Programme Preferences",
                                         "Funding Requirements", "Supporting Documents", "Review and Submission"])
        self.assertEqual(stepper(html).count("Personal Information"), 1, "personal information entered once")
        complete(client, "both")
        r = submit(client)
        self.assertTrue(tpw.where(r).endswith("/dashboard"))
        row = application(email)
        self.assertEqual((row["status"], row["admission_status"], row["funding_status"]), ("Submitted", "Submitted", "Submitted"))
        self.assertEqual(_one("SELECT COUNT(*) FROM student_applications WHERE student_id=?", (row["student_id"],))[0], 1,
                         "one connected application record")
        # Independent decisions: accepted by the university while funding is still under review.
        admin = make_admin()
        tpw.record_offer(admin, row["id"], "OX/V15/9", "2026-11-20")
        dash = client.get("/dashboard").get_data(as_text=True)
        self.assertIn('id="admission"', dash)
        self.assertIn('id="funding"', dash)
        admission = dash[dash.index('id="admission"'):dash.index('id="funding"')]
        funding_part = dash[dash.index('id="funding"'):]
        self.assertIn("Admission Offer Received", admission)
        self.assertIn(">Funding Assessment<", funding_part)
        self.assertNotIn("Admission Offer Received", funding_part)
        overall = re.search(r'data-simple-status>([^<]+)<', dash).group(1)
        self.assertEqual(overall, "Under Review", "not Approved while the funding part is still under review")


class ApplyAgainTests(unittest.TestCase):
    def test_no_duplicate_applications(self):
        """v27.4.1: one application for each opportunity; another opportunity is always open."""
        client, email, _ = register_student()
        tpw.start(client, "funding")
        first = application(email)["id"]
        count = lambda: _one("SELECT COUNT(*) FROM student_applications WHERE student_id=?", (application(email)["student_id"],))[0]
        for _ in range(2):
            self.assertIn("/application/form?step=", client.get("/apply/education-funding").headers["Location"], "continue the same one")
        self.assertIn("Continue Application", client.get("/dashboard").get_data(as_text=True))
        complete(client, "funding")
        submit(client)
        for r in (client.get("/apply/education-funding"), client.post("/apply", {"pathway": "funding"})):
            self.assertTrue(tpw.where(r).endswith("/dashboard"))
        self.assertEqual((count(), application(email)["id"]), (1, first), "never the same opportunity twice")
        self.assertEqual(client.get("/apply").status_code, 200, "the other opportunities stay open")
        self.assertTrue(client.get("/apply/start/both").headers["Location"].endswith("/universities?select=both"))
        select(client, "both")
        client.post("/application/start")
        self.assertEqual(count(), 2)
        self.assertEqual(tuple(_one("SELECT pathway, status FROM student_applications WHERE id=?", (first,))), ("funding", "Submitted"), "a submitted application is never changed")

    def test_apply_for_both_with_an_existing_draft_picks_the_university_first(self):
        for earlier in ("funding", "admission"):
            client, email, _ = register_student()
            tpw.start(client, earlier)
            client.post("/application/form?step=personal", PERSONAL)
            before = application(email)
            r = client.get("/apply/start/both")
            self.assertTrue(r.headers["Location"].endswith("/universities?select=both"), f"{earlier}: choose the university first")
            self.assertIn("Select This University", client.get("/universities?select=both").get_data(as_text=True))
            select(client, "both", "McGill University")
            r = client.post("/application/start")
            self.assertIn("step=", r.headers["Location"])
            row = _one("SELECT * FROM student_applications WHERE student_id=? AND pathway='both'", (before["student_id"],))
            self.assertEqual(row["university_id"], university_id("McGill University"), earlier)
            kept = _one("SELECT * FROM student_applications WHERE id=?", (before["id"],))
            self.assertEqual(tuple(kept), tuple(_one("SELECT * FROM student_applications WHERE reference=?", (before["reference"],))))
            self.assertEqual((kept["pathway"], kept["university_id"], kept["data_json"]), (before["pathway"], before["university_id"], before["data_json"]), "the earlier draft is untouched")
            html = client.get(r.headers["Location"]).get_data(as_text=True)
            self.assertIn('value="2004-05-01"', html, "personal details are entered once")
            self.assertIn("Step 1 of 6", html, "the combined admission + funding application")

    def test_both_draft_with_university_just_continues(self):
        client, email, _ = register_student()
        tpw.start(client, "both")
        self.assertIn("/application/form?step=", client.get("/apply/start/both").headers["Location"])
        self.assertIn("/application/start", client.get("/apply/education-funding").headers["Location"], "a separate funding application")
        self.assertEqual(application(email)["pathway"], "both", "the first draft is never changed")

    def test_new_account_sees_the_welcome_dashboard(self):
        client = Client()
        _c, email, r = register_student(client)
        self.assertTrue(r.headers["Location"].endswith("/my-dashboard?welcome=1"))
        dash = client.get(r.headers["Location"]).get_data(as_text=True)
        for text in ("Your account is ready", "Account Created", "Apply for University Admission", "Apply for Education Funding",
                     "Apply for Both", 'href="/apply/start/both"'):
            self.assertIn(text, dash)
        self.assertNotIn("data-pending-choice", dash)
        self.assertIsNone(application(email), "no application is created just by registering")

    def test_draft_type_can_be_changed_on_the_apply_page(self):
        client, email, _ = register_student()
        tpw.start(client, "funding")
        client.post("/application/form?step=personal", PERSONAL)
        html = client.get("/apply?change=1").get_data(as_text=True)
        self.assertIn("What would you like to apply for?", html)
        client.keep_token()
        r = client.post("/apply", {"pathway": "both"})
        self.assertTrue(r.headers["Location"].endswith("/universities?select=both"))
        select(client, "both")
        client.post("/application/start")
        row = application(email)
        self.assertEqual((row["pathway"], row["university_id"]), ("both", university_id()))
        self.assertIn('value="2004-05-01"', client.get("/application/form?step=personal").get_data(as_text=True), "answers kept")

    def test_existing_applications_remain_accessible(self):
        client, email, _ = register_student()
        tpw.start(client, "admission")
        conn = _db()
        conn.execute("UPDATE student_applications SET university_id=NULL WHERE id=?", (application(email)["id"],))  # older draft
        conn.commit(); conn.close()
        choices = client.get("/application/form?step=choices").get_data(as_text=True)
        self.assertIn('name="University Selection"', choices, "older drafts without a university can still choose one")
        self.assertIn("Browse the university directory", choices)
        self.assertEqual(client.get("/dashboard").status_code, 200)
        self.assertEqual(client.get("/application/dashboard").status_code, 200)


class MyDashboardTests(unittest.TestCase):
    """v15.2: the applicant's My Dashboard home page."""

    def test_new_account_lands_on_my_dashboard(self):
        client = Client()
        _c, email, r = register_student(client)
        self.assertTrue(r.headers["Location"].endswith("/my-dashboard?welcome=1"))
        html = client.get("/my-dashboard?welcome=1").get_data(as_text=True)
        for text in ("data-my-dashboard", "Your account is ready", ">Account Created<", "Start your application",
                     'href="/apply/start/both"', 'href="/apply/education-funding"', "Quick links", "Notifications",
                     "Welcome to Africa ScholarBridge!", "data-nav-my-dashboard"):
            self.assertIn(text, html)
        self.assertNotIn('id="at-a-glance"', html)
        self.assertIn("Your account is ready", html)
        self.assertNotIn("Your account is ready", client.get("/my-dashboard").get_data(as_text=True), "only right after sign-up")

    def test_login_opens_my_dashboard(self):
        client, email, _ = register_student()
        r = Client().post("/login", {"email": email, "password": "student-pass-1"})
        self.assertTrue(r.headers["Location"].endswith("/my-dashboard"))

    def test_both_application_summary(self):
        client, email, _ = register_student()
        tpw.start(client, "both"); complete(client, "both"); submit(client)
        html = client.get("/my-dashboard").get_data(as_text=True)
        row = application(email)
        for text in (row["reference"], "Apply for Both", "University of Oxford", "data-glance-admission",
                     "data-glance-funding", "KES 150,000.00", "View My Application", 'data-tile="documents"',
                     "0 <span", "Bank or mobile money details"):
            self.assertIn(text, html)
        self.assertNotIn("Start your application", html)

    def test_funding_only_and_draft(self):
        client, email, _ = register_student()
        tpw.start(client, "funding")
        html = client.get("/my-dashboard").get_data(as_text=True)
        self.assertIn("Continue Application", html)
        self.assertIn(">Application In Progress<", html)
        self.assertIn("data-glance-funding", html)
        self.assertNotIn("data-glance-admission", html, "no admission rows for funding-only")
        self.assertIn("Upload documents", html)

    def test_requires_login_and_shows_only_own_data(self):
        r = Client().get("/my-dashboard")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login", r.headers["Location"])
        a, email_a, _ = register_student(); tpw.start(a, "funding")
        b, _e, _ = register_student()
        self.assertNotIn(application(email_a)["reference"], b.get("/my-dashboard").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
