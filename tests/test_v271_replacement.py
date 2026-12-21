"""v27.1: the earlier website (M-PESA and Paystack visa payments, Visa Admin, its application forms) is gone, not hidden."""
import os
import re
import sys
import unittest

from werkzeug.security import generate_password_hash

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, _db, _unique, make_admin, register_student  # noqa: E402
from test_v21_global_scholarships import page  # noqa: E402
from test_v26_production import run_sql  # noqa: E402

# Every address of the website that was online until December 2026 and has no page in this version.
RETIRED = """
/academic-documents/1/file
/admin/applications/1/documents/1/verify
/admin/applications/1/matches/1/remove
/admin/applications/1/matches/add
/admin/applications/1/resend-email
/admin/decisions
/admin/legacy-disbursements
/admin/legacy-funding-records/1
/admin/legacy-funding-records/1/authorize-disbursement
/admin/matches
/admin/providers
/admin/providers/1/status
/admin/students
/application/bank-details/remove
/application/confirmation/1
/application/step/personal
/application/visa-document/upload
/application/visa-document/view
/documents
/matches
/matches/1/refer
/paystack/callback
/paystack/webhook
/student-visa
/student-visa/application/1
/student-visa/application/1/documents/1/remove
/student-visa/application/1/documents/upload
/student-visa/application/1/step/personal
/student-visa/application/1/submit
/student-visa/dashboard
/student-visa/documents
/student-visa/documents/file/1
/student-visa/interview
/student-visa/payment/1
/student-visa/payment/1/parse
/student-visa/payment/1/paystack/check
/student-visa/payment/1/paystack/start
/student-visa/payment/1/submit
/student-visa/resources
/student-visa/start
/student/applications
/tracker
/visa-admin
/visa-admin/dashboard
/visa-admin/documents
/visa-admin/fee-coverage
/visa-admin/interview
/visa-admin/login
/visa-admin/logout
/visa-admin/notifications
/visa-admin/payment-proof/1/file
/visa-admin/payment-proof/1/review
/visa-admin/payments
/visa-admin/payments/1
/visa-admin/payments/1/paystack-recheck
/visa-admin/processing
/visa-admin/reports
/visa-admin/requests
/visa-admin/requests/1
/visa-admin/settings
/visa-admin/settings/pricing/1/toggle
/visa-admin/submissions
/visa-admin/visa-application-documents/1
/visa-admin/visa-document/1
""".split()


class ReplacementTests(unittest.TestCase):
    def test_no_retired_address_answers_anybody(self):
        self.assertGreater(len(RETIRED), 60)
        student, _e, _r = register_student()
        for who, client in (("visitor", Client()), ("student", student), ("super admin", make_admin())):
            for path in RETIRED:
                self.assertEqual(client.get(path).status_code, 404, (who, path))
                self.assertEqual(client.post(path, {"x": "1"}).status_code, 404, (who, path))

    def test_the_code_of_the_payment_service_is_gone(self):
        for folder, dirs, names in os.walk(PROJECT):
            dirs[:] = [d for d in dirs if d not in (".git", "tests", "docs", "data", "uploads", "backups", "fonts") and not d.startswith((".", "venv"))]
            for name in names:
                if not name.endswith((".py", ".html", ".js", ".yaml", ".txt")) or name in ("earlier_records.py", "TEST_RESULTS.txt"):
                    continue  # earlier_records.py only reads the old tables
                with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
                self.assertIsNone(re.search(r"api\.paystack|PAYSTACK_|MPESA_PHONE|VISA_APPLICATION_FEE|/visa-admin|student-visa/payment", text), name)
        for name in ("paystack_lib.py", "mpesa_parser.py", "visa.py", "visa_verification.py", "matching.py"):
            self.assertFalse(os.path.exists(os.path.join(PROJECT, name)), name)

    def test_the_earlier_records_page_only_reads(self):
        with open(os.path.join(PROJECT, "earlier_records.py"), encoding="utf-8") as fh:
            self.assertIsNone(re.search(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER)\b", fh.read()))
        admin = make_admin()
        self.assertEqual(admin.post("/admin/earlier-records", {}).status_code, 405)
        self.assertNotIn('method="post"', page("/admin/earlier-records", admin).split("<main")[1])

    def test_an_old_visa_admin_account_opens_nothing(self):
        email = _unique("visa") + "@example.org"
        conn = _db(); conn.execute("PRAGMA ignore_check_constraints = ON")  # the upgraded live database allows this role
        conn.execute("INSERT INTO users(email,password_hash,role) VALUES(?,?,'visa_admin')", (email, generate_password_hash("visa-admin-pass-1"))); conn.commit(); conn.close()
        self.addCleanup(run_sql, "DELETE FROM users WHERE email=?", (email,))
        for login in ("/login", "/admin/login"):
            client = Client()
            client.post(login, {"email": email, "password": "visa-admin-pass-1"})
            for path in ("/my-dashboard", "/admin/dashboard", "/admin/earlier-records"):
                self.assertEqual(client.get(path).status_code, 302, (login, path))

    def test_no_public_page_offers_a_visa_payment(self):
        student, _e, _r = register_student()
        for client, paths in ((Client(), ("/", "/apply", "/how-it-works", "/guides", "/about", "/terms")), (student, ("/my-dashboard", "/apply", "/travel-documents"))):
            for path in paths:
                html = client.get(path, follow_redirects=True).get_data(as_text=True)
                self.assertNotRegex(html, r"(?i)paystack|till number|visa fee|KES 1,500|student-visa", path)


if __name__ == "__main__":
    unittest.main()
