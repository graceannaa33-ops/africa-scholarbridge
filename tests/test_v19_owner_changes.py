"""v19 and v20: footer, phone check, photograph and amount limit; passport and visa required for placement."""
import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_platform_workflows as tpw  # noqa: E402
from test_platform_workflows import Client, _db, _one, _unique, application, complete, make_admin, register_student, start, submit  # noqa: E402
import app as app_module  # noqa: E402


class OwnerChangeTests(unittest.TestCase):
    def test_footer_lines_removed(self):
        for html in (Client().get("/").get_data(as_text=True), make_admin().get("/admin/dashboard").get_data(as_text=True)):
            self.assertNotIn("We never ask for application fees", html)
            self.assertNotIn(app_module.APP_VERSION, html)
        self.assertIn(app_module.APP_VERSION, Client().get("/version").get_data(as_text=True))

    def test_any_complete_phone_number_is_accepted(self):
        for typed, saved in (("0712 345 678", "+254712345678"), ("0199999999", "+254199999999"), ("712345", "+254712345"), ("+44 20 7946 0958", "+442079460958")):
            email = _unique("phone") + "@example.org"
            c = Client()
            r = c.post("/register", {"first_name": "Amina", "last_name": "Wanjiru", "email": email, "phone": typed, "country": "Kenya",
                                     "password": "student-pass-1", "confirm_password": "student-pass-1"})
            self.assertIn("/my-dashboard", r.headers.get("Location", ""), typed)
            self.assertEqual(_one("SELECT s.phone FROM students s JOIN users u ON u.id=s.user_id WHERE u.email=?", (email,))[0], saved)
            c.keep_token()
            start(c, "funding")
            c.post("/application/form?step=personal", {**tpw.PERSONAL, "Phone Number with Country Code": saved})
            self.assertEqual(json.loads(application(email)["data_json"])["Phone Number with Country Code"], saved, "the same number works in the application")

    def test_address_example(self):
        client, _e, _r = register_student()
        start(client, "funding")
        for url in ("/application/form?step=personal", "/profile"):
            self.assertIn("For example: House 12", client.get(url).get_data(as_text=True))

    def test_amount_limit_in_every_currency(self):
        self.assertEqual(tpw.OWNER_MAX_AMOUNT, 100_000)
        with mock.patch.object(app_module, "MAX_AMOUNT_REQUESTED", tpw.OWNER_MAX_AMOUNT):
            client, email, _r = register_student()
            start(client, "funding")
            html = client.get("/application/form?step=funding").get_data(as_text=True)
            self.assertRegex(html, r"<option selected>KES</option>")
            self.assertIn('"UGX": 3330000', html)
            for amount, currency, kept in (("100000", "KES", "100000"), ("100,001", "KES", ""), ("100000.01", "KES", ""), ("767", "USD", "767"), ("768", "USD", ""), ("100000", "USD", ""), ("3330000", "UGX", "3330000"), ("3340000", "UGX", ""), ("50000", "", "")):
                client.post("/application/form?step=funding", {**tpw.FUNDING, "Amount Requested": amount, "Currency": currency})
                self.assertEqual(json.loads(application(email)["data_json"])["Amount Requested"], kept, (amount, currency))
            # A draft saved earlier with a larger amount cannot be submitted until it is corrected.
            complete(client, "funding", )
            conn = _db()
            data = json.loads(application(email)["data_json"]); data.update({"Amount Requested": "250000", "Currency": "KES"})
            conn.execute("UPDATE student_applications SET data_json=? WHERE id=?", (json.dumps(data), application(email)["id"]))
            conn.commit(); conn.close()
            submit(client)
            self.assertEqual(application(email)["status"], "Draft")
            self.assertIn("The most you can request is KES 100,000.", client.get("/application/review").get_data(as_text=True))

    def test_photograph_is_gone_and_earlier_copies_are_kept(self):
        client, email, _r = register_student()
        start(client, "both")
        self.assertNotIn("Photograph", client.get("/application/documents-step").get_data(as_text=True))
        self.assertEqual(client.upload("photograph").status_code, 400)
        app_id = application(email)["id"]
        conn = _db()
        client.upload("national_id_front")
        conn.execute("UPDATE application_documents SET document_key='photograph' WHERE application_id=?", (app_id,))
        conn.commit(); conn.close()
        self.assertIn("Kept on record", client.get("/application/documents-step").get_data(as_text=True))

    def test_no_currency_is_worth_more_than_the_limit(self):
        import countries_lib
        import currency_limits
        limits = currency_limits.limits(100_000, currency_limits.DEFAULT_RATES)
        for code in countries_lib.currency_codes():
            if code == "KPW":  # no published rate: not offered and not accepted
                self.assertNotIn(code, limits)
                continue
            worth = limits[code] / currency_limits.DEFAULT_RATES[code]
            self.assertTrue(98_000 < worth <= 100_000, (code, worth))

    def test_administrator_updates_a_rate(self):
        url = "/admin/settings/currency-limits"
        self.assertEqual(make_admin("Application Officer").get(url).status_code, 403)
        admin = make_admin()
        self.assertIn(url, admin.get("/admin/settings").get_data(as_text=True))
        with mock.patch.object(app_module, "MAX_AMOUNT_REQUESTED", tpw.OWNER_MAX_AMOUNT):
            for bad in ("0", "-1", "abc", "nan", "inf", ""):
                admin.post(url, {"rate_GHS": bad})
                self.assertIn("GHS 9,170", admin.get(url).get_data(as_text=True), bad)
            admin.post(url, {"rate_GHS": "0.05", "rate_KES": "5"})
            html = admin.get(url).get_data(as_text=True)
            self.assertIn("GHS 5,000", html)
            client, email, _r = register_student()
            start(client, "funding")
            for amount, currency, kept in (("5000", "GHS", "5000"), ("5001", "GHS", ""), ("100001", "KES", "")):
                client.post("/application/form?step=funding", {**tpw.FUNDING, "Amount Requested": amount, "Currency": currency})
                self.assertEqual(json.loads(application(email)["data_json"])["Amount Requested"], kept)
        conn = _db(); conn.execute("DELETE FROM app_settings WHERE key='currency_rates'"); conn.commit(); conn.close()

    def test_v20_cannot_continue_without_passport(self):
        for slug in ("admission",):  # v25: Both is tested in test_v25_upgrade.py
            client, email, _r = register_student()
            start(client, slug)
            complete(client, slug)
            app_id = application(email)["id"]
            conn = _db()
            conn.execute("DELETE FROM application_documents WHERE application_id=? AND document_key IN ('passport','student_visa')", (app_id,))
            conn.commit(); conn.close()
            for answer in ("need_both", "later", "passport_only"):
                client.post("/travel-documents", {"answer": answer})
                r = client.get("/application/review")
                self.assertIn("/application/documents-step", r.headers.get("Location", ""), "the review page is closed")
                submit(client)
                self.assertEqual(application(email)["status"], "Draft", (slug, answer))
            client.post("/travel-documents", {"passport_status": "I have a valid passport", "visa_status": "I do not need a visa for my study destination"})
            submit(client)
            self.assertEqual(application(email)["status"], "Draft")
            page = client.get("/application/documents-step").get_data(as_text=True)
            self.assertIn("Upload your passport to continue.", page)
            self.assertIn("https://globaltraveldocumentation.co.ke/", page)
            self.assertNotIn("/application/form?step=review\">Continue", page)
            self.assertEqual(len(re.findall(r"<strong>(?:Passport|Student Visa)</strong>\s*<span class=\"badge[^\"]*\">Required</span>", page)), 1, "v26.1: the visa is optional")
            client.upload("passport")
            self.assertEqual(client.get("/application/review").status_code, 200)
            submit(client)
            self.assertEqual(application(email)["status"], "Submitted")

    def test_applications_submitted_before_v20_can_still_be_corrected(self):
        client, email, _r = register_student()
        start(client, "admission"); complete(client, "admission"); submit(client)
        app_id = application(email)["id"]
        conn = _db()
        conn.execute("DELETE FROM application_documents WHERE application_id=? AND document_key IN ('passport','student_visa')", (app_id,))
        conn.execute("UPDATE student_applications SET document_rules=18, status='Additional Information Required' WHERE id=?", (app_id,))
        conn.commit(); conn.close()
        self.assertEqual(client.get("/application/review").status_code, 200)
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")
        self.assertIn("Upload your passport", client.get("/my-dashboard").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
