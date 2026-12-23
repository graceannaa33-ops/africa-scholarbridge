"""v27.6: Brevo first, the MAIL_* server (Gmail) as fallback, and never a second copy when Brevo's result is uncertain."""
import logging
import os
import smtplib
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, _db, _one, complete, make_admin, register_student, start, submit  # noqa: E402
import app as app_module  # noqa: E402
import email_lib  # noqa: E402
import outbox  # noqa: E402

BREVO_HOST = "smtp-relay.brevo.com"
GMAIL_HOST = "smtp.gmail.example"
BREVO_KEY = "xsmtpsib-test-key-never-shown"
GMAIL_PASSWORD = "gmail-app-password-never-shown"
MAIL = {"MAIL_SERVER": GMAIL_HOST, "MAIL_PORT": "587", "MAIL_USERNAME": "team@gmail.example", "MAIL_PASSWORD": GMAIL_PASSWORD,
        "MAIL_DEFAULT_SENDER": "Africa ScholarBridge <team@gmail.example>", "MAIL_USE_TLS": "1"}
BREVO = {"BREVO_SMTP_SERVER": BREVO_HOST, "BREVO_SMTP_PORT": "587", "BREVO_SMTP_LOGIN": "ca2e28001@smtp-brevo.com",
         "BREVO_SMTP_KEY": BREVO_KEY, "BREVO_SENDER": "Africa ScholarBridge <welcome@mail.africascholarbridge.co.ke>"}
NO_BREVO = {name: "" for name in BREVO}


class FakeServer:
    """Records every message with the server it reached. ``fail[host]``: connect, login, refuse, recipient, uncertain."""
    sent, fail, logins, connections = [], {}, [], []

    def __init__(self, host, port, timeout=None, **_k):
        self.host = host
        FakeServer.connections.append((host, port))
        if FakeServer.fail.get(host) == "connect":
            raise ConnectionRefusedError("no route")
        self.tls = False

    def __enter__(self): return self
    def __exit__(self, *_a): return False
    def ehlo(self): pass

    def starttls(self, context=None):
        assert context is not None and context.check_hostname, "the certificate of the mail server is checked"
        self.tls = True

    def login(self, user, password):
        assert self.tls, "never log in without STARTTLS"
        FakeServer.logins.append((self.host, user))
        if FakeServer.fail.get(self.host) == "login":
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 secret server text")

    def send_message(self, message):
        mode = FakeServer.fail.get(self.host)
        if mode == "refuse":
            raise smtplib.SMTPDataError(550, b"rejected by policy")
        if mode == "recipient":
            raise smtplib.SMTPRecipientsRefused({message["To"]: (550, b"no")})
        FakeServer.sent.append((self.host, message))
        if mode == "uncertain":  # the server got the data, then the line went dead before it answered
            raise smtplib.SMTPServerDisconnected("connection lost")


class BrevoCase(unittest.TestCase):
    env = {**MAIL, **BREVO}

    def setUp(self):
        FakeServer.sent, FakeServer.fail, FakeServer.logins, FakeServer.connections = [], {}, [], []
        for p in (mock.patch.object(email_lib.smtplib, "SMTP", FakeServer),
                  mock.patch.dict(os.environ, {**self.env, "STAFF_NOTIFICATION_EMAIL": "", "ADMIN_EMAIL": ""})):
            p.start(); self.addCleanup(p.stop)

    def hosts(self):
        return [host for host, _m in FakeServer.sent]


class SendTests(BrevoCase):
    def test_brevo_is_preferred_and_gmail_is_not_contacted(self):
        ok, error, provider = email_lib.send_email_detailed("amina@example.org", "Hello", "Body", html="<p>Body</p>")
        self.assertEqual((ok, error, provider), (True, None, "brevo"))
        self.assertEqual(self.hosts(), [BREVO_HOST])
        self.assertEqual(FakeServer.connections, [(BREVO_HOST, 587)])
        self.assertEqual(FakeServer.logins, [(BREVO_HOST, "ca2e28001@smtp-brevo.com")])
        message = FakeServer.sent[0][1]
        self.assertEqual(message["From"], "Africa ScholarBridge <welcome@mail.africascholarbridge.co.ke>")
        self.assertEqual(message["Reply-To"], "Africa ScholarBridge <team@gmail.example>")
        self.assertEqual(message["To"], "amina@example.org")
        self.assertTrue(message["Message-ID"].endswith("@mail.africascholarbridge.co.ke>"))

    def test_defaults_need_only_login_and_key(self):
        with mock.patch.dict(os.environ, {"BREVO_SMTP_SERVER": "", "BREVO_SMTP_PORT": "", "BREVO_SENDER": ""}):
            self.assertTrue(email_lib.send_email("amina@example.org", "Hello", "Body")[0])
        self.assertEqual(FakeServer.connections, [(BREVO_HOST, 587)])
        self.assertEqual(FakeServer.sent[0][1]["From"], email_lib.BREVO_SENDER)

    def test_brevo_login_refused_falls_back_to_gmail(self):
        FakeServer.fail = {BREVO_HOST: "login"}
        with self.assertLogs("email_lib", "WARNING") as logs:
            ok, error, provider = email_lib.send_email_detailed("amina@example.org", "Hello", "Body", message_key="k1")
        self.assertEqual((ok, error, provider), (True, None, "mail"))
        self.assertEqual(self.hosts(), [GMAIL_HOST])
        message = FakeServer.sent[0][1]
        self.assertEqual(message["From"], "Africa ScholarBridge <team@gmail.example>")
        self.assertIsNone(message["Reply-To"])
        self.assertEqual(message["Message-ID"], "<asb-k1@mail.africascholarbridge.co.ke>", "the same message keeps one Message-ID")
        text = " ".join(logs.output)
        self.assertIn("login_failed", text)
        for secret in (BREVO_KEY, GMAIL_PASSWORD, "secret server text", "amina@example.org", "ca2e28001"):
            self.assertNotIn(secret, text)

    def test_brevo_unreachable_falls_back_to_gmail(self):
        FakeServer.fail = {BREVO_HOST: "connect"}
        with self.assertLogs("email_lib", "WARNING"):
            self.assertEqual(email_lib.send_email_detailed("amina@example.org", "Hello", "Body"), (True, None, "mail"))
        self.assertEqual(self.hosts(), [GMAIL_HOST])

    def test_clear_refusals_fall_back_to_gmail(self):
        for mode in ("refuse", "recipient"):
            FakeServer.sent, FakeServer.fail = [], {BREVO_HOST: mode}
            with self.assertLogs("email_lib", "WARNING"):
                self.assertEqual(email_lib.send_email_detailed("amina@example.org", "Hello", "Body"), (True, None, "mail"), mode)
            self.assertEqual(self.hosts(), [GMAIL_HOST], mode)

    def test_uncertain_brevo_result_is_never_sent_through_gmail(self):
        FakeServer.fail = {BREVO_HOST: "uncertain"}
        handovers = []
        with self.assertLogs("email_lib", "WARNING"):
            result = email_lib.send_email_detailed("amina@example.org", "Hello", "Body", on_handover=lambda: handovers.append(1))
        self.assertEqual(result, (False, "uncertain", None))
        self.assertEqual(self.hosts(), [BREVO_HOST], "exactly one copy may exist: the one Brevo may have kept")
        self.assertNotIn(GMAIL_HOST, [h for h, _p in FakeServer.connections], "Gmail is not even contacted")
        self.assertEqual(handovers, [1])

    def test_both_failing_reports_failure(self):
        FakeServer.fail = {BREVO_HOST: "login", GMAIL_HOST: "connect"}
        with self.assertLogs("email_lib", "WARNING"):
            self.assertEqual(email_lib.send_email_detailed("amina@example.org", "Hello", "Body"), (False, "connection_failed", None))
        self.assertEqual(FakeServer.sent, [])

    def test_invalid_recipient_contacts_nobody(self):
        with self.assertLogs("email_lib", "WARNING"):
            self.assertEqual(email_lib.send_email("a@example.org\r\nBcc: b@example.org", "s", "b"), (False, "invalid_recipient"))
        self.assertEqual(FakeServer.connections, [])


class WithoutBrevoTests(BrevoCase):
    env = {**MAIL, **NO_BREVO}

    def test_gmail_alone_works_exactly_as_before(self):
        self.assertFalse(email_lib.brevo_configured())
        self.assertEqual(email_lib.send_email_detailed("amina@example.org", "Hello", "Body", message_key="k2"), (True, None, "mail"))
        self.assertEqual(FakeServer.connections, [(GMAIL_HOST, 587)])
        message = FakeServer.sent[0][1]
        self.assertEqual((message["From"], message["Message-ID"], message["Reply-To"]),
                         ("Africa ScholarBridge <team@gmail.example>", "<asb-k2@gmail.example>", None))

    def test_a_key_without_a_login_is_not_brevo(self):
        with mock.patch.dict(os.environ, {"BREVO_SMTP_KEY": BREVO_KEY}):
            self.assertFalse(email_lib.brevo_configured())
            self.assertEqual(email_lib.send_email_detailed("amina@example.org", "Hello", "Body")[2], "mail")


class BrevoOnlyTests(BrevoCase):
    env = {**{name: "" for name in MAIL}, **BREVO}

    def test_brevo_alone_counts_as_set_up(self):
        self.assertTrue(email_lib.is_configured())
        self.assertEqual(email_lib.send_email_detailed("amina@example.org", "Hello", "Body"), (True, None, "brevo"))
        self.assertIsNone(FakeServer.sent[0][1]["Reply-To"])

    def test_brevo_refusal_without_gmail_is_a_failure(self):
        FakeServer.fail = {BREVO_HOST: "login"}
        with self.assertLogs("email_lib", "WARNING"):
            self.assertEqual(email_lib.send_email_detailed("amina@example.org", "Hello", "Body"), (False, "login_failed", None))


class OutboxTests(BrevoCase):
    def delivery(self, email, kind="welcome"):
        return _one("""SELECT d.* FROM email_deliveries d JOIN students s ON s.id=d.student_id JOIN users u ON u.id=s.user_id
                       WHERE u.email=? AND d.kind LIKE ?""", (email, kind + "%"))

    def test_welcome_email_goes_through_brevo_with_the_student_name(self):
        _client, email, response = register_student()
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.hosts(), [BREVO_HOST])
        message = FakeServer.sent[0][1]
        self.assertEqual(message["To"], email)
        self.assertEqual(message["Subject"], app_module.welcome_email.SUBJECT)
        self.assertIn("Dear Amina Wanjiru,", message.get_body(("plain",)).get_content())
        self.assertIn("Dear Amina Wanjiru,", message.get_body(("html",)).get_content())
        self.assertEqual((self.delivery(email)["status"], self.delivery(email)["attempts"]), (outbox.SENT, 1))

    def test_welcome_email_falls_back_to_gmail_and_is_recorded_once(self):
        FakeServer.fail = {BREVO_HOST: "login"}
        with self.assertLogs("email_lib", "WARNING"):
            _client, email, _response = register_student()
        self.assertEqual(self.hosts(), [GMAIL_HOST])
        row = self.delivery(email)
        self.assertEqual((row["status"], row["attempts"], row["error"]), (outbox.SENT, 1, None))
        self.assertEqual(_one("SELECT COUNT(*) FROM email_attempts WHERE delivery_id=?", (row["id"],))[0], 1)

    def test_uncertain_welcome_email_is_not_repeated_until_staff_decide(self):
        FakeServer.fail = {BREVO_HOST: "uncertain"}
        with self.assertLogs("email_lib", "WARNING"):
            _client, email, _response = register_student()
        row = self.delivery(email)
        self.assertEqual((row["status"], row["error"]), (outbox.FAILED, "uncertain"))
        self.assertEqual(self.hosts(), [BREVO_HOST])
        conn = _db()
        try:
            self.assertNotIn(("welcome", row["student_id"]), outbox.unsent(conn, automatic=True))
            self.assertNotIn(("welcome", row["student_id"]), outbox.unsent(conn))
        finally:
            conn.close()
        mine = lambda: [(h, m) for h, m in FakeServer.sent if m["To"] == email]  # other tests may leave unsent emails
        admin = make_admin()
        FakeServer.fail = {}
        admin.post("/admin/email", {"action": "resend"})  # "try unsent again" leaves uncertain messages alone
        self.assertEqual([h for h, _m in mine()], [BREVO_HOST])
        admin.post("/admin/email", {"action": "repeat", "delivery_id": str(row["id"])})  # a person decided
        self.assertEqual([h for h, _m in mine()], [BREVO_HOST, BREVO_HOST])
        self.assertEqual(len({m["Message-ID"] for _h, m in mine()}), 1, "the repeat carries the same Message-ID")
        self.assertEqual(self.delivery(email)["status"], outbox.SENT)

    def application(self):
        client, email, _response = register_student()
        FakeServer.sent.clear()
        start(client, "admission")
        complete(client, "admission")
        self.assertEqual(submit(client).status_code, 302)
        return email

    def test_application_confirmation_goes_through_brevo(self):
        email = self.application()
        self.assertEqual(self.hosts(), [BREVO_HOST])
        self.assertEqual(FakeServer.sent[0][1]["Subject"], "Africa ScholarBridge application received")
        self.assertEqual(self.delivery(email, "application_confirmation:")["status"], outbox.SENT)

    def test_application_confirmation_falls_back_to_gmail(self):
        client, email, _response = register_student()
        FakeServer.sent.clear()
        FakeServer.fail = {BREVO_HOST: "connect"}
        start(client, "admission")
        complete(client, "admission")
        with self.assertLogs("email_lib", "WARNING"):
            submit(client)
        self.assertEqual(self.hosts(), [GMAIL_HOST])
        self.assertEqual(self.delivery(email, "application_confirmation:")["status"], outbox.SENT)


class StaffPageTests(BrevoCase):
    def test_settings_show_presence_only_and_the_test_names_the_provider(self):
        admin = make_admin()
        html = admin.get("/admin/email").get_data(as_text=True)
        for name in email_lib.VARIABLES + email_lib.BREVO_VARIABLES:
            self.assertIn(f"<code>{name}</code>", html)
        for secret in (BREVO_KEY, GMAIL_PASSWORD, "ca2e28001"):
            self.assertNotIn(secret, html)
        admin.post("/admin/email", {"action": "test"})
        self.assertIn("sent through Brevo", admin.get("/admin/email").get_data(as_text=True))
        FakeServer.fail = {BREVO_HOST: "login"}
        with self.assertLogs("email_lib", "WARNING"):
            admin.post("/admin/email", {"action": "test"})
        page = admin.get("/admin/email").get_data(as_text=True)
        self.assertIn("sent through the MAIL_* server", page)
        self.assertIn("Brevo did not take it", page)


class NoSecretsInSourceTests(unittest.TestCase):
    def test_no_brevo_key_in_the_code(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for name in ("email_lib.py", "app.py", ".env.example", "render.yaml"):
            with open(os.path.join(root, name), encoding="utf-8") as fh:
                self.assertNotRegex(fh.read(), r"xsmtpsib-[A-Za-z0-9]{20,}", name)


if __name__ == "__main__":
    logging.disable(logging.NOTSET)
    unittest.main()
