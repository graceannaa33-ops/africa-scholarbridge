"""v27: interrupted and uncertain emails, and two-step login for staff."""
import os
import re
import smtplib
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, _db, _one, make_admin, register_student  # noqa: E402
from test_v21_global_scholarships import page  # noqa: E402
from test_v26_production import MAIL, FakeSMTP, run_sql  # noqa: E402
import admin_mfa  # noqa: E402
import app as app_module  # noqa: E402
import email_lib  # noqa: E402
import outbox  # noqa: E402
import test_platform_workflows as tpw  # noqa: E402

ROW = "SELECT d.* FROM email_deliveries d JOIN students s ON s.id=d.student_id JOIN users u ON u.id=s.user_id WHERE u.email=? AND d.kind='welcome'"


class Breaking(FakeSMTP):
    """Breaks at a chosen moment."""
    moment = None

    def send_message(self, message):
        if Breaking.moment == "before answer":
            raise smtplib.SMTPServerDisconnected("gone")
        if Breaking.moment == "refused":
            raise smtplib.SMTPDataError(554, b"no")
        super().send_message(message)
        if Breaking.moment == "timeout":
            raise TimeoutError()

    def __exit__(self, *_a):
        if Breaking.moment == "goodbye":
            raise smtplib.SMTPServerDisconnected("gone")
        return False


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        FakeSMTP.sent, FakeSMTP.fail, Breaking.moment = [], None, None
        for p in (mock.patch.object(email_lib.smtplib, "SMTP", Breaking), mock.patch.dict(os.environ, {**MAIL, "STAFF_NOTIFICATION_EMAIL": "", "ADMIN_EMAIL": ""})):
            p.start(); self.addCleanup(p.stop)
        run_sql("DELETE FROM email_deliveries")

    def row(self, email):
        return _one(ROW, (email,))

    def recover(self):
        conn = _db()
        try:
            return outbox.recover(conn)
        finally:
            conn.close()

    def stuck(self, phase, minutes=30):
        """A message whose process was killed."""
        _c, email, _r = register_student()
        FakeSMTP.sent.clear()
        row = self.row(email)
        run_sql("UPDATE email_deliveries SET status='Sending', phase=?, sent_at=NULL, updated_at=datetime('now',?) WHERE id=?", (phase, f"-{minutes} minutes", row["id"]))
        run_sql("UPDATE email_attempts SET result='started', finished_at=NULL WHERE delivery_id=?", (row["id"],))
        return email, row

    def send(self, email, again=False):
        return app_module._deliver_email("welcome", self.row(email)["student_id"], again)

    def test_stopped_before_sending_is_tried_again(self):
        email, _r = self.stuck(outbox.CONNECTING)
        self.assertEqual(self.recover(), (1, 0))
        self.assertEqual(self.row(email)["status"], "Waiting")
        conn = _db(); conn.execute("UPDATE email_deliveries SET updated_at=datetime('now','-1 hour')"); conn.commit()
        self.assertEqual(outbox.unsent(conn, automatic=True), [("welcome", self.row(email)["student_id"])]); conn.close()
        self.assertTrue(self.send(email))
        self.assertEqual((self.row(email)["status"], self.row(email)["attempts"], len(FakeSMTP.sent)), ("Sent", 2, 1))

    def test_stopped_while_sending_waits_for_a_person(self):
        for phase in (outbox.HANDED_OVER, None):  # None: a row of version 26
            email, row = self.stuck(phase)
            self.assertEqual(self.recover(), (0, 1))
            self.assertEqual((self.row(email)["status"], self.row(email)["error"]), ("Failed", "interrupted"))
            self.assertFalse(self.send(email), "never repeated on its own")
            conn = _db(); self.assertNotIn(("welcome", row["student_id"]), outbox.unsent(conn)); conn.close()
            self.assertEqual(FakeSMTP.sent, [])
            admin = make_admin()
            self.assertIn("Not certain", page("/admin/email", admin))
            admin.post("/admin/email", {"action": "resend"})
            self.assertEqual(FakeSMTP.sent, [])
            admin.post("/admin/email", {"action": "repeat", "delivery_id": str(row["id"])})
            admin.post("/admin/email", {"action": "repeat", "delivery_id": str(row["id"])})
            self.assertEqual((len(FakeSMTP.sent), self.row(email)["status"]), (1, "Sent"))
            FakeSMTP.sent.clear()

    def test_a_running_try_is_left_alone(self):
        email, _r = self.stuck(outbox.CONNECTING, minutes=2)
        self.assertEqual(self.recover(), (0, 0))
        self.assertFalse(self.send(email))
        self.assertEqual((self.row(email)["status"], FakeSMTP.sent), ("Sending", []))

    def test_what_a_broken_connection_means(self):
        for moment, status, error in (("before answer", "Failed", "uncertain"), ("timeout", "Failed", "uncertain"), ("refused", "Failed", "send_failed"), ("goodbye", "Sent", None)):
            Breaking.moment = moment
            _c, email, _r = register_student()
            self.assertEqual((self.row(email)["status"], self.row(email)["error"]), (status, error), moment)

    def test_every_try_is_recorded_and_has_the_same_message_id(self):
        Breaking.moment = "timeout"  # the message was accepted, the answer was lost
        _c, email, _r = register_student()
        Breaking.moment = None
        self.assertFalse(self.send(email))
        self.assertTrue(self.send(email, again=True))
        self.assertEqual(len({m["Message-ID"] for m in FakeSMTP.sent}), 1)
        tries = [tuple(r) for r in _db().execute("SELECT number, result FROM email_attempts WHERE delivery_id=? ORDER BY id", (self.row(email)["id"],))]
        self.assertEqual(tries, [(1, "uncertain"), (2, "Sent")])

    def test_automatic_tries_stop(self):
        FakeSMTP.fail = "connect"
        _c, email, _r = register_student()
        conn = _db(); conn.execute("UPDATE email_deliveries SET updated_at=datetime('now','-1 hour')"); conn.commit()
        self.assertEqual(len(outbox.unsent(conn, automatic=True)), 1)
        conn.execute("UPDATE email_deliveries SET attempts=3"); conn.commit()
        self.assertEqual((outbox.unsent(conn, automatic=True), len(outbox.unsent(conn))), ([], 1)); conn.close()
        self.assertFalse(self.row(email)["sent_at"])

    def test_a_repeated_registration_sends_nothing(self):
        client, email, _r = register_student()
        for _ in range(3):
            client.post("/register", {"first_name": "A", "last_name": "B", "email": email, "phone": "0712345678", "country": "Kenya", "password": "student-pass-1", "confirm_password": "student-pass-1"})
            self.send(email)
        self.assertEqual(len(FakeSMTP.sent), 1)


def code(secret, shift=0):
    return admin_mfa.code_at(secret, int(time.time() // 30) + shift)


class TwoStepTests(unittest.TestCase):
    def set_up(self, role="Super Admin"):
        admin = make_admin(role)
        secret = re.search(r"data-mfa-secret>([A-Z2-7]+)<", page("/admin/two-step-login", admin)).group(1)
        html = admin.post("/admin/two-step-login", {"action": "confirm", "code": code(secret, -1)}).get_data(as_text=True)
        codes = re.findall(r'<li class="col-6">([a-z0-9]{5}-[a-z0-9]{5})</li>', html)
        with admin.c.session_transaction() as s:
            user = s["user_id"]
        return admin, secret, codes, user, _one("SELECT email FROM users WHERE id=?", (user,))[0]

    def login(self, email):
        c = Client()
        r = c.post("/admin/login", {"email": email, "password": "admin-password-123"})
        c.keep_token()
        return c, r

    def test_known_values(self):
        # RFC 6238, appendix B (SHA-1), last six digits.
        secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
        for when, expected in ((59, "287082"), (1111111109, "081804"), (1234567890, "005924"), (20000000000, "353130")):
            self.assertEqual(admin_mfa.code_at(secret, when // 30), expected)

    def test_the_password_alone_opens_nothing(self):
        _a, secret, codes, user, email = self.set_up()
        self.assertEqual(len(codes), 10)
        c, r = self.login(email)
        self.assertIn("/admin/login/code", r.headers["Location"])
        self.assertEqual(c.get("/admin/dashboard").status_code, 302)
        c, _r = self.login(email)
        c.post("/admin/login/code", {"code": "000000"}); self.assertEqual(c.get("/admin/login/code").status_code, 200)
        self.assertIn("/admin/dashboard", c.post("/admin/login/code", {"code": code(secret)}).headers["Location"])
        c.keep_token()
        self.assertEqual(c.get("/admin/dashboard").status_code, 200)

    def test_a_code_works_once(self):
        _a, secret, _codes, _u, email = self.set_up()
        now = code(secret)
        for expected in ("/admin/dashboard", "/admin/login/code"):
            c, _r = self.login(email)
            self.assertIn(expected, c.post("/admin/login/code", {"code": now}).headers["Location"])

    def test_recovery_codes_work_once(self):
        _a, _s, codes, _u, email = self.set_up()
        for expected in ("/admin/dashboard", "/admin/login/code"):
            c, _r = self.login(email)
            self.assertIn(expected, c.post("/admin/login/code", {"code": codes[0].upper()}).headers["Location"])

    def test_older_sessions_end_when_it_is_switched_on(self):
        admin, _s, _c, user, email = self.set_up()
        older = Client()
        with older.c.session_transaction() as s:
            s.update(user_id=user, role="admin", pw=app_module._password_fingerprint(_one("SELECT password_hash FROM users WHERE id=?", (user,))[0]))
        self.assertEqual((older.get("/admin/dashboard").status_code, admin.get("/admin/dashboard").status_code), (302, 200))

    def test_guessing_is_limited(self):
        _a, _s, _codes, _u, email = self.set_up()
        c, _r = self.login(email)
        answers = [c.post("/admin/login/code", {"code": f"{n:06d}"}).status_code for n in range(12)]
        self.assertIn(429, answers)

    def test_nothing_readable_is_stored(self):
        _a, secret, codes, user, _e = self.set_up()
        stored = " ".join(str(v) for v in tuple(_one("SELECT * FROM admin_mfa WHERE user_id=?", (user,))))
        self.assertNotIn(secret, stored)
        self.assertFalse([c for c in codes if c in stored or c.replace("-", "") in stored])

    def test_compulsory(self):
        with mock.patch.dict(os.environ, {"ADMIN_MFA_REQUIRED": "1"}):
            admin = make_admin()
            for path in ("/admin/dashboard", "/admin/accounts", "/admin/admission-letters", "/admin"):
                self.assertIn("/admin/two-step-login", admin.get(path).headers.get("Location", ""), path)
            admin, _s, _c, user, _e = self.set_up()
            self.assertEqual(admin.get("/admin/dashboard").status_code, 200)
            admin.post("/admin/two-step-login", {"action": "off", "current_password": "admin-password-123"})
            self.assertIsNotNone(_one("SELECT 1 FROM admin_mfa WHERE user_id=?", (user,)))

    def test_switching_off_and_reset(self):
        admin, _s, _c, user, _e = self.set_up()
        admin.post("/admin/two-step-login", {"action": "off", "current_password": "wrong"})
        self.assertIsNotNone(_one("SELECT 1 FROM admin_mfa WHERE user_id=?", (user,)))
        row = _one("SELECT id, admin_role FROM admins WHERE user_id=?", (user,))
        reset = {"action": "reset_two_step", "admin_id": str(row["id"]), "admin_role": row["admin_role"]}
        make_admin("Reviewer").post("/admin/team", reset); admin.post("/admin/team", reset)
        self.assertIsNotNone(_one("SELECT 1 FROM admin_mfa WHERE user_id=?", (user,)), "not by others, and not by oneself this way")
        make_admin().post("/admin/team", reset)
        self.assertIsNone(_one("SELECT 1 FROM admin_mfa WHERE user_id=?", (user,)))
        self.assertIsNotNone(_one("SELECT 1 FROM admin_audit_log WHERE action='two_step_login_reset'"))


if __name__ == "__main__":
    unittest.main()
