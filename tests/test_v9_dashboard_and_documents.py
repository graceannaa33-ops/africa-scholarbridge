"""v9 tests: dashboard application options and removal of the admission-letter upload."""
import unittest

import test_platform_workflows as tpw
from test_platform_workflows import Client, _db, application, register_student, start
from test_v5_centralized_workflow import V5Base


class DashboardApplyTests(V5Base):
    """v15: the dashboard keeps the three options; each follows its own workflow."""

    def test_dashboard_offers_three_ways_to_start(self):
        client, email, _ = register_student()
        html = tpw._main(client.get("/dashboard").get_data(as_text=True))
        for href, title in (("/apply/start/admission", "Apply for University Admission"),
                            ("/apply/education-funding", "Apply for Education Funding"),
                            ("/apply/start/both", "Apply for Both")):
            self.assertIn(f'href="{href}" data-dashboard-apply', html)
            self.assertIn(title, html)
        self.assertTrue(client.get("/apply/start/admission").headers["Location"].endswith("/universities?select=admission"))
        self.assertTrue(client.get("/apply/start/both").headers["Location"].endswith("/universities?select=both"))
        self.assertTrue(client.get("/apply/education-funding").headers["Location"].endswith("/application/start"))

    def test_each_dashboard_option_starts_the_right_application(self):
        for slug, code in (("admission", "international"), ("funding", "funding"), ("both", "both")):
            client, email, _ = register_student()
            start(client, slug)
            self.assertEqual(application(email)["pathway"], code)


class AdmissionLetterRemovedTests(V5Base):
    def test_admission_letter_not_requested_but_earlier_uploads_kept(self):
        client, email, _ = register_student()
        start(client, "both")
        page = client.get("/application/documents-step").get_data(as_text=True)
        self.assertNotIn("Upload University Admission Letter", page)
        self.assertNotIn("Documents not needed", page)
        self.assertEqual(client.upload("admission_letter").status_code, 400, "new uploads are refused")
        app_id = application(email)["id"]
        conn = _db()
        conn.execute("""INSERT INTO application_documents(application_id,document_key,original_name,stored_name,mime_type,size_bytes)
                        VALUES(?, 'admission_letter', 'letter.pdf', 'missing.pdf', 'application/pdf', 10)""", (app_id,))
        conn.commit(); conn.close()
        page = client.get("/application/documents-step").get_data(as_text=True)
        self.assertIn("letter.pdf", page)
        self.assertIn("Kept on record", page)
        self.assertIn("kept on record", client.get("/application/dashboard").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
