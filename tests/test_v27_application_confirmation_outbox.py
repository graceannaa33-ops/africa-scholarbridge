"""Application submission confirmations use the persistent, staff-visible email outbox."""
import os
import smtplib
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, _db, _one, complete, make_admin, register_student, start, submit  # noqa: E402
from test_v26_production import FakeSMTP, MAIL  # noqa: E402
import app as app_module  # noqa: E402
import email_lib  # noqa: E402
import outbox  # noqa: E402


class UncertainSMTP(FakeSMTP):
    uncertain = False

    def send_message(self, message):
        if self.uncertain:
            FakeSMTP.sent.append(message)
            raise TimeoutError("connection ended after handover")
        super().send_message(message)


class ApplicationConfirmationOutboxTests(unittest.TestCase):
    def setUp(self):
        FakeSMTP.sent, FakeSMTP.fail = [], None
        UncertainSMTP.uncertain = False
        self.smtp_patch = mock.patch.object(email_lib.smtplib, "SMTP", UncertainSMTP)
        self.env_patch = mock.patch.dict(os.environ, {**MAIL, "STAFF_NOTIFICATION_EMAIL": "", "ADMIN_EMAIL": ""})
        self.smtp_patch.start(); self.env_patch.start()
        self.addCleanup(self.smtp_patch.stop)
        self.addCleanup(self.env_patch.stop)

    def make_submission(self):
        client, email, _response = register_student()
        FakeSMTP.sent.clear()  # ignore the separately preserved welcome email
        start(client, "admission")
        complete(client, "admission")
        response = submit(client)
        app = _one("SELECT a.* FROM student_applications a JOIN students s ON s.id=a.student_id JOIN users u ON u.id=s.user_id WHERE u.email=?", (email,))
        delivery = _one("SELECT * FROM email_deliveries WHERE kind LIKE 'application_confirmation:%' AND student_id=?", (app["student_id"],))
        return client, email, app, delivery, response

    def test_submission_is_recorded_and_confirmation_is_sent_once(self):
        client, email, application, delivery, response = self.make_submission()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(application["status"], "Submitted")
        self.assertIsNotNone(delivery)
        self.assertEqual((delivery["status"], delivery["attempts"], delivery["error"]), (outbox.SENT, 1, None))
        self.assertEqual(len(FakeSMTP.sent), 1)
        message = FakeSMTP.sent[0]
        self.assertEqual((message["To"], message["Subject"]),
                         (email, "Africa ScholarBridge application received"))
        self.assertIn("Your application has been received", message.get_body(preferencelist=("plain",)).get_content())
        self.assertEqual(_one("SELECT COUNT(*) FROM email_attempts WHERE delivery_id=?", (delivery["id"],))[0], 1)
        submit(client)  # a repeated click on an already-submitted application sends nothing
        self.assertEqual(_one("SELECT COUNT(*) FROM email_deliveries WHERE kind LIKE 'application_confirmation:%' AND student_id=?",
                              (application["student_id"],))[0], 1)
        self.assertEqual(len(FakeSMTP.sent), 1)

    def test_smtp_authentication_failure_is_visible_and_does_not_undo_submission(self):
        FakeSMTP.fail = "login"
        _client, _email, application, delivery, _response = self.make_submission()
        self.assertEqual(application["status"], "Submitted")
        self.assertEqual((delivery["status"], delivery["error"]), (outbox.FAILED, "login_failed"))
        self.assertEqual(FakeSMTP.sent, [])
        admin = make_admin()
        page = admin.get("/admin/email").get_data(as_text=True)
        self.assertIn("Application confirmation", page)
        self.assertIn("The mail server refused MAIL_USERNAME or MAIL_PASSWORD.", page)
        FakeSMTP.fail = None
        admin.post("/admin/email", {"action": "resend"})
        retried = _one("SELECT * FROM email_deliveries WHERE id=?", (delivery["id"],))
        self.assertEqual((retried["status"], retried["attempts"]), (outbox.SENT, 2))

    def test_uncertain_delivery_is_not_automatically_repeated_but_staff_can_retry(self):
        UncertainSMTP.uncertain = True
        _client, _email, _application, delivery, _response = self.make_submission()
        self.assertEqual((delivery["status"], delivery["error"]), (outbox.FAILED, "uncertain"))
        self.assertEqual(len(FakeSMTP.sent), 1)
        conn = _db()
        try:
            self.assertNotIn((delivery["kind"], delivery["student_id"]), outbox.unsent(conn, automatic=True))
        finally:
            conn.close()

        admin = make_admin()
        page = admin.get("/admin/email").get_data(as_text=True)
        self.assertIn("Application confirmation", page)
        self.assertIn("Not certain", page)
        UncertainSMTP.uncertain = False
        admin.post("/admin/email", {"action": "repeat", "delivery_id": str(delivery["id"])})
        refreshed = _one("SELECT * FROM email_deliveries WHERE id=?", (delivery["id"],))
        self.assertEqual((refreshed["status"], refreshed["attempts"]), (outbox.SENT, 2))
        self.assertEqual(len(FakeSMTP.sent), 2)
        self.assertEqual(len({m["Message-ID"] for m in FakeSMTP.sent}), 1)

    def test_resubmission_gets_a_separate_confirmation_identity(self):
        client, _email, application, first, _response = self.make_submission()
        admin = make_admin()
        admin.post(f"/admin/applications/{application['id']}", {
            "action": "status", "status": "Additional Information Required",
            "note": "Please provide the requested clarification.",
        })
        FakeSMTP.sent.clear()
        submit(client)
        rows = _db().execute("SELECT kind, status FROM email_deliveries WHERE student_id=? AND kind LIKE 'application_confirmation:%' ORDER BY id",
                             (application["student_id"],)).fetchall()
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]["kind"], rows[1]["kind"])
        self.assertTrue(all(row["status"] == outbox.SENT for row in rows))
        self.assertEqual(len(FakeSMTP.sent), 1)


if __name__ == "__main__":
    unittest.main()
