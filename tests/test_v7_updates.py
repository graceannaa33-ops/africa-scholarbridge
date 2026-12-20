"""v7 tests: homepage options go register -> Step 1, banner, providers listed on the Funding page,
separate My Profile and My Dashboard. Shares the temporary database of test_platform_workflows."""
import re
import unittest
from pathlib import Path

import test_platform_workflows as tpw
from test_platform_workflows import Client, application, register_student, start
from test_v5_centralized_workflow import V5Base

PROJECT = Path(__file__).resolve().parents[1]


class DirectStartTests(V5Base):
    def test_homepage_options_register_then_open_step_1(self):
        home = Client().get("/").get_data(as_text=True)
        for href in ("/apply/start/admission", "/apply/education-funding", "/apply/start/both"):
            self.assertIn(f'href="{href}"', home)
        for slug, code in (("admission", "international"), ("funding", "funding"), ("both", "both")):
            client = Client()
            r = client.get(f"/apply/start/{slug}")
            if slug != "funding":
                # v15: University Admission and Both browse and select a university first.
                self.assertTrue(r.headers["Location"].endswith(f"/universities?select={slug}"), slug)
                client.keep_token()
                r = client.post(f"/universities/{tpw.university_id()}/select", {"pathway": slug})
            self.assertTrue(r.headers["Location"].endswith("/register"), slug)
            _c, email, r = register_student(client)
            self.assertTrue(r.headers["Location"].endswith("/my-dashboard?welcome=1"), slug)
            self.assertIn("data-pending-choice", client.get("/dashboard").get_data(as_text=True), "Start Application button")
            r = client.get("/application/start")
            self.assertIn("/application/form?step=personal", r.headers["Location"], "no extra confirmation page")
            self.assertEqual((application(email)["pathway"], application(email)["status"]), (code, "Draft"))
            self.assertIn("Step 1 of", client.get("/application/form?step=personal").get_data(as_text=True))
            if slug != "funding":
                self.assertEqual(application(email)["university_id"], tpw.university_id(), "selected university saved")

    def test_apply_page_choice_also_goes_straight_to_step_1(self):
        client = Client()
        r = client.post("/apply", {"pathway": "both"})
        self.assertTrue(r.headers["Location"].endswith("/universities?select=both"))
        client.keep_token()
        client.post(f"/universities/{tpw.university_id()}/select", {"pathway": "both"})
        _c, email, _r = register_student(client)
        self.assertIn("/application/form?step=personal", client.get("/application/start").headers["Location"])
        self.assertEqual(application(email)["pathway"], "both")

    def test_existing_application_is_never_switched_silently(self):
        client, email, _ = register_student()
        start(client, "funding")
        r = client.get("/apply/start/admission")
        self.assertIn("/universities?select=admission", r.headers["Location"], "v27.4.1: the other opportunity is open")
        self.assertEqual(application(email)["pathway"], "funding")
        self.assertIn("step=personal", client.get("/apply/start/funding").headers["Location"])
        self.assertEqual(Client().get("/apply/start/unknown").status_code, 404)


class BannerAndPagesTests(V5Base):
    def test_homepage_picture(self):  # v25: the same students, without the text that was inside the picture
        html = Client().get("/").get_data(as_text=True)
        self.assertRegex(html, r'<img src="/static/images/students-campus\.webp"[^>]*alt="A graduate and four students')
        for name in ("students-campus.webp", "students-campus-640.webp"):
            self.assertEqual(Client().get(f"/static/images/{name}").status_code, 200)

    def test_funding_page_lists_providers_without_directory_link(self):
        html = tpw._main(Client().get("/opportunities").get_data(as_text=True))
        self.assertIn('id="providers"', html)
        self.assertGreaterEqual(html.count("data-provider-card"), 50)
        self.assertNotIn("funding provider directory", html)
        self.assertNotRegex(html, r'href="/providers[/"?]')
        self.assertIn("/opportunities#providers", Client().get("/providers").headers["Location"])

    def test_profile_and_dashboard_are_separate(self):
        client, _email, _ = register_student()
        dash = client.get("/dashboard").get_data(as_text=True)
        prof = client.get("/profile").get_data(as_text=True)
        self.assertIn("<h1 class=\"h3 fw-bold mb-0\">Welcome, ", dash)  # v13 dashboard heading
        self.assertIn("<h1 class=\"h2 fw-bold mb-1\">My Profile</h1>", prof)
        for section in ('id="personal"', 'id="academic"', 'id="settings"'):
            self.assertIn(section, prof)
            self.assertNotIn(section, dash)
        for section in ('id="start"', 'What would you like to apply for?'):  # v15: no application yet
            self.assertIn(section, dash)
        nav = dash[dash.index('<nav class="navbar'):dash.index('</nav>')]
        self.assertIn('class="dropdown-item" href="/dashboard">My Applications<', nav)  # v25: under "My account"
        self.assertIn('class="dropdown-item" href="/profile">My Profile<', nav)
        self.assertIn("/profile#academic", client.post("/dashboard/academic", {"Education Level": "Diploma"}).headers["Location"])


if __name__ == "__main__":
    unittest.main()
