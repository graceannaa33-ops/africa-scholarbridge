"""v23: a student can look through the three applications before choosing, and go back at any time."""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, _one, application, complete, register_student, start, submit  # noqa: E402
from test_v21_global_scholarships import main_part, page  # noqa: E402

URL = "/applications/compare"


def needs(html):
    return set(re.findall(r'data-need="(\w+)"', html))


class CompareTests(unittest.TestCase):
    def test_looking_changes_nothing(self):
        client, email, _r = register_student()
        for url in ("/my-dashboard?welcome=1", "/my-dashboard", "/apply"):
            self.assertIn(f'href="{URL}"', page(url, client), url)
        for slug in ("admission", "funding", "both", "funding", "admission"):
            html = page(f"{URL}/{slug}", client)
            self.assertEqual(set(re.findall(rf'href="{URL}/(\w+)"', html)), {"admission", "funding", "both"})
            self.assertIn("Start This Application", html)
        self.assertIsNone(application(email), "no draft is created by looking")
        self.assertEqual(Client().get(URL + "/funding").status_code, 200, "also before an account is created")
        self.assertEqual(Client().get(URL + "/other").status_code, 404)

    def test_requirements_of_each(self):
        ids = {"national_id_front", "national_id_back"}
        found = {s: page(f"{URL}/{s}") for s in ("admission", "funding", "both")}
        for slug, html in found.items():
            self.assertTrue(ids <= needs(html), slug)
            self.assertIn("passport", needs(html), "v26: every application")
            self.assertEqual("student_visa" in needs(html), slug != "funding")
            self.assertEqual("A visa is not needed." in html, slug == "funding")
            self.assertEqual("bank or mobile money" in html, slug != "admission")
            self.assertEqual("KES 100,000" in html or "KES 1,000,000" in html, slug != "admission")

    def test_starting_another_one_leaves_the_first_as_it_was(self):
        client, email, _r = register_student()
        start(client, "both")
        complete(client, "both")
        before = application(email)
        self.assertIn("Compare applications", page("/application/form?step=personal", client))
        html = page(URL + "/both", client)
        self.assertIn("You have started this application.", html)
        self.assertIn("Uploaded", html)
        html = page(URL + "/funding", client)
        self.assertIn("Start This Application", html)
        self.assertNotIn(">Uploaded<", html, "documents belong to one application")
        client.post("/apply", {"pathway": "funding", "keep_university": "yes"})
        client.get("/application/start")
        after = _one("SELECT * FROM student_applications WHERE id=?", (before["id"],))
        self.assertEqual(tuple(after), tuple(before))
        self.assertEqual(_one("SELECT COUNT(*) FROM student_applications WHERE student_id=?", (before["student_id"],))[0], 2)
        self.assertEqual(_one("SELECT COUNT(*) FROM application_documents WHERE application_id=?", (before["id"],))[0], 5)
        client.post(f"/application/submit?application={before['id']}", {k: "yes" for k in ("declaration_accuracy", "declaration_guarantee", "declaration_consent")})
        html = page(URL + "/both", client)
        self.assertIn("You have already applied for this one.", html)
        self.assertIn("View My Application", html)


class NoPassportTests(unittest.TestCase):
    def test_help_appears_only_after_no(self):
        client, _e, _r = register_student()
        start(client, "admission")
        url = "/application/documents-step"
        hidden = lambda: bool(re.search(r"<div[^>]*data-travel-help[^>]*\bhidden\b", page(url, client)))
        hidden = lambda: "data-travel-help" not in page(url, client)
        self.assertFalse(hidden(), "v26.1: shown while the passport is missing")
        html = main_part(page(url, client))
        for text in ("Request Passport or Visa Assistance", "https://globaltraveldocumentation.co.ke/", "Upload your passport to continue."):
            self.assertIn(text, html)
        client.upload("passport")
        self.assertTrue(hidden(), "the visa is not asked for")


if __name__ == "__main__":
    unittest.main()
