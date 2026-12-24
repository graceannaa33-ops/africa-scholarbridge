"""v27.7: a staff member changes their own sign-in email, only after the new mailbox confirms it."""
import os
import re
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import APP, Client, _db, _one, _unique, make_admin, register_student  # noqa: E402
from test_v276_brevo import BREVO, BREVO_HOST, GMAIL_HOST, MAIL, FakeServer  # noqa: E402
import admin_email_change  # noqa: E402
import email_lib  # noqa: E402

PASSWORD = "admin-password-123"
LINK = re.compile(r"https?://[^\s]+/staff-email-change/([A-Za-z0-9_\-]+)")


class EmailChangeCase(unittest.TestCase):
    env = {**MAIL, **{k: "" for k in BREVO}}

    def setUp(self):
        FakeServer.sent, FakeServer.fail, FakeServer.logins, FakeServer.connections = [], {}, [], []
        for p in (mock.patch.object(email_lib.smtplib, "SMTP", FakeServer),
                  mock.patch.dict(os.environ, {**self.env, "STAFF_NOTIFICATION_EMAIL": "", "ADMIN_EMAIL": ""})):
            p.start(); self.addCleanup(p.stop)
        self.admin = make_admin()
        self.uid = _one("SELECT user_id FROM admins ORDER BY id DESC LIMIT 1")[0]
        self.before = dict(_one("""SELECT u.id, u.email, u.password_hash, u.role, a.admin_role, a.id AS admin_id
                                   FROM users u JOIN admins a ON a.user_id=u.id WHERE u.id=?""", (self.uid,)))
        self.new = _unique("info.africa.scholar.bridge") + "@gmail.example"

    def ask(self, new_email=None, password=PASSWORD, client=None):
        return (client or self.admin).post("/admin/my-account", {"action": "change_email", "new_email": new_email or self.new,
                                                                  "current_password": password})

    def token(self):
        bodies = [m.get_body(("plain",)).get_content() for _h, m in FakeServer.sent if m["To"] == self.new]
        self.assertTrue(bodies, "a confirmation email went to the new address")
        return LINK.findall(bodies[-1])[-1]

    def confirm(self, token, client=None):
        client = client or Client()
        return client.get(f"/staff-email-change/{token}"), client.post(f"/staff-email-change/{token}")

    def email_now(self):
        return _one("SELECT email FROM users WHERE id=?", (self.uid,))[0]

    def flashes(self, client=None):
        return (client or self.admin).get("/admin/my-account").get_data(as_text=True)


class ChangeTests(EmailChangeCase):
    def test_successful_change_after_confirmation_keeps_everything_else(self):
        self.assertEqual(self.ask().status_code, 302)
        self.assertEqual(self.email_now(), self.before["email"], "nothing changes before the new mailbox confirms")
        message = [m for _h, m in FakeServer.sent if m["To"] == self.new][0]
        self.assertEqual(message["Subject"], "Confirm your new Africa ScholarBridge staff email")
        token = self.token()
        stored = _one("SELECT * FROM admin_email_changes WHERE user_id=?", (self.uid,))
        self.assertEqual(stored["token_hash"], admin_email_change.digest(token))
        self.assertNotIn(token, str(dict(stored)), "only the digest is stored")
        self.assertAlmostEqual(stored["expires_at"] - stored["requested_at"], 30 * 60, delta=1)
        phone = Client()  # the link is often opened on another device, without a staff session
        page = phone.get(f"/staff-email-change/{token}")
        self.assertEqual(page.status_code, 200)
        self.assertIn(self.new, page.get_data(as_text=True))
        self.assertEqual(self.email_now(), self.before["email"], "opening the link (mail scanners do) changes nothing")
        done = phone.post(f"/staff-email-change/{token}")
        self.assertEqual(done.status_code, 302)
        self.assertEqual(self.email_now(), self.new)
        after = dict(_one("""SELECT u.id, u.email, u.password_hash, u.role, a.admin_role, a.id AS admin_id
                             FROM users u JOIN admins a ON a.user_id=u.id WHERE u.id=?""", (self.uid,)))
        self.assertEqual({k: v for k, v in after.items() if k != "email"}, {k: v for k, v in self.before.items() if k != "email"},
                         "same user id, admin record, role, Super Admin role and password hash")
        actions = [r[0] for r in _db().execute("SELECT action FROM admin_audit_log WHERE admin_user_id=? ORDER BY id", (self.uid,))]
        self.assertIn("staff_email_change_requested", actions)
        self.assertIn("staff_email_changed", actions)
        self.assertIn(self.new, self.flashes(), "My Account shows the new address and the session still works")
        old_notice = [m for _h, m in FakeServer.sent if m["To"] == self.before["email"]]
        self.assertEqual(old_notice[0]["Subject"], "Your Africa ScholarBridge staff email was changed")
        # the new address signs in; the old one no longer does
        fresh = Client()
        self.assertIn("/admin/dashboard", fresh.post("/admin/login", {"email": self.new, "password": PASSWORD}).headers["Location"])
        self.assertNotIn("/admin/dashboard", Client().post("/admin/login", {"email": self.before["email"], "password": PASSWORD}).headers.get("Location", ""))

    def test_admin_email_test_goes_to_the_new_address(self):
        self.ask()
        self.confirm(self.token())
        FakeServer.sent.clear()
        self.admin.post("/admin/email", {"action": "test"})
        self.assertEqual([m["To"] for _h, m in FakeServer.sent], [self.new])
        self.assertEqual(FakeServer.sent[0][1]["Subject"], "Africa ScholarBridge: test email")

    def test_two_step_login_stays_on(self):
        conn = _db()
        conn.execute("INSERT INTO admin_mfa(user_id, secret, confirmed_at) VALUES(?, 'unchanged', CURRENT_TIMESTAMP)", (self.uid,))
        conn.commit(); conn.close()
        with self.admin.c.session_transaction() as s:
            s["two_step"] = True
        before = tuple(_one("SELECT * FROM admin_mfa WHERE user_id=?", (self.uid,)))
        self.ask()
        self.confirm(self.token())
        self.assertEqual(self.email_now(), self.new)
        self.assertEqual(tuple(_one("SELECT * FROM admin_mfa WHERE user_id=?", (self.uid,))), before)
        self.assertIn("Two-step login", self.flashes())

    def test_link_uses_the_official_https_address_in_production(self):
        import app as app_module
        path = "/staff-email-change/abc"
        with APP.test_request_context("http://evil.example/admin/my-account"):
            with mock.patch("app._production", return_value=True):
                for configured in ("http://africascholarbridge.co.ke", "https://africascholarbridge.co.ke"):
                    with mock.patch("seo.site_url", return_value=configured):
                        self.assertEqual(app_module._verification_link(path), "https://africascholarbridge.co.ke" + path)
        self.ask()  # outside production the link names the server it runs on, so it can be tested locally
        self.assertRegex([m.get_body(("plain",)).get_content() for _h, m in FakeServer.sent if m["To"] == self.new][0],
                         r"/staff-email-change/[A-Za-z0-9_\-]{40,}")


class RefusalTests(EmailChangeCase):
    def assert_unchanged(self):
        self.assertEqual(self.email_now(), self.before["email"])

    def test_wrong_password(self):
        self.ask(password="not-the-password")
        self.assertIn("Your current password is incorrect", self.flashes())
        self.assertEqual(FakeServer.sent, [])
        self.assertIsNone(_one("SELECT 1 FROM admin_email_changes WHERE user_id=?", (self.uid,)))
        self.assert_unchanged()

    def test_repeated_wrong_passwords_are_limited(self):
        for _ in range(5):
            self.ask(password="not-the-password")
        self.ask()  # even the right password waits now
        self.assertIn("Too many attempts", self.flashes())
        self.assertEqual(FakeServer.sent, [])

    def test_invalid_addresses(self):
        for bad in ("not-an-email", "a@b", "two@@example.org", "x@example..org", "a b@example.org", "x" * 250 + "@example.org"):
            self.ask(new_email=bad)
            self.assertIn("Enter a valid email address", self.flashes(), bad)
        self.assertEqual(FakeServer.sent, [])
        self.assert_unchanged()

    def test_address_of_another_account_is_refused_without_saying_whose(self):
        _c, student_email, _r = register_student()
        FakeServer.sent.clear()
        other = make_admin()
        other_email = _one("SELECT u.email FROM users u JOIN admins a ON a.user_id=u.id ORDER BY a.id DESC LIMIT 1")[0]
        for taken in (student_email, other_email.upper()):
            self.ask(new_email=taken)
            page = self.flashes()
            self.assertIn("cannot be used for this account", page)
            self.assertNotIn("student", page.split("cannot be used")[0][-200:].lower())
        self.assertEqual(FakeServer.sent, [])
        self.assert_unchanged()
        self.assertIsNotNone(other)

    def test_expired_link(self):
        self.ask()
        token = self.token()
        later = time.time() + 30 * 60 + 5
        with mock.patch("admin_email_change.time.time", return_value=later):
            page, done = self.confirm(token)
        self.assertEqual(page.status_code, 410)
        self.assertIn("This link no longer works", page.get_data(as_text=True))
        self.assert_unchanged()

    def test_invalid_token(self):
        self.ask()
        for token in ("nope", "A" * 43, self.token()[:-1] + ("x" if self.token()[-1] != "x" else "y")):
            page, done = self.confirm(token)
            self.assertEqual(page.status_code, 410, token)
        self.assert_unchanged()

    def test_link_works_once(self):
        self.ask()
        token = self.token()
        self.confirm(token)
        self.assertEqual(self.email_now(), self.new)
        conn = _db()
        conn.execute("UPDATE users SET email=? WHERE id=?", (self.before["email"], self.uid))  # pretend someone changed it back
        conn.commit(); conn.close()
        page, _done = self.confirm(token)
        self.assertEqual(page.status_code, 410)
        self.assert_unchanged()

    def test_a_new_request_replaces_the_old_link_and_cancel_works(self):
        self.ask()
        first = self.token()
        newer = _unique("second") + "@gmail.example"
        self.ask(new_email=newer)
        self.assertEqual(self.confirm(first)[0].status_code, 410, "the older link stopped working")
        self.admin.post("/admin/my-account", {"action": "cancel_email_change"})
        self.assertIsNone(admin_email_change.pending(_db(), self.uid))
        self.assert_unchanged()

    def test_too_many_links_in_an_hour(self):
        for n in range(4):
            self.ask(new_email=f"{_unique('n')}{n}@gmail.example")
        self.assertIn("several confirmation links", self.flashes())
        self.assertEqual(_one("SELECT COUNT(*) FROM admin_email_changes WHERE user_id=?", (self.uid,))[0], 3)

    def test_unsent_confirmation_changes_nothing(self):
        FakeServer.fail = {GMAIL_HOST: "login"}
        with self.assertLogs("email_lib", "WARNING"):
            self.ask()
        self.assertIn("could not be sent", self.flashes())
        self.assertIsNone(admin_email_change.pending(_db(), self.uid))
        self.assert_unchanged()

    def test_address_taken_after_the_request(self):
        self.ask()
        token = self.token()
        conn = _db()
        conn.execute("INSERT INTO users(email,password_hash,role) VALUES(?, 'x', 'student')", (self.new,))
        conn.commit(); conn.close()
        self.confirm(token, client=self.admin)
        self.assert_unchanged()
        self.assertIn("now used by another account", self.flashes())

    def test_students_cannot_use_the_staff_page(self):
        student, _e, _r = register_student()
        r = self.ask(client=student)
        self.assertEqual(r.status_code, 302)
        self.assertIn("/admin/login", r.headers["Location"])

    def test_no_pending_change_leaves_the_page_working(self):
        page = self.flashes()
        self.assertIn("Change administrator email", page)
        self.assertNotIn("data-email-change-pending", page)


class DeliveryTests(EmailChangeCase):
    env = {**MAIL, **BREVO}

    def test_confirmation_goes_through_brevo_and_falls_back_to_gmail(self):
        self.ask()
        self.assertEqual([h for h, m in FakeServer.sent if m["To"] == self.new], [BREVO_HOST])
        self.assertEqual([m for _h, m in FakeServer.sent if m["To"] == self.new][0]["From"],
                         "Africa ScholarBridge <welcome@mail.africascholarbridge.co.ke>")
        FakeServer.sent.clear()
        FakeServer.fail = {BREVO_HOST: "login"}
        with self.assertLogs("email_lib", "WARNING") as logs:
            self.ask()
        self.assertEqual([h for h, m in FakeServer.sent if m["To"] == self.new], [GMAIL_HOST])
        token = self.token()
        self.assertNotIn(token, " ".join(logs.output), "the link never reaches the logs")


if __name__ == "__main__":
    unittest.main()
