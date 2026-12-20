"""v26: passport and visa rules, GTDC records, the welcome email, search engine pages, hosts and upload safety."""
import io
import json
import os
import re
import smtplib
import sys
import unittest
import xml.etree.ElementTree as ET
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_platform_workflows as tpw  # noqa: E402
from test_platform_workflows import Client, _db, _one, _pdf_bytes, application, complete, make_admin, register_student, start, submit  # noqa: E402
from test_v21_global_scholarships import main_part, page  # noqa: E402
from test_v24_travel_check import ME, document, gtdc, pdf  # noqa: E402
import app as app_module  # noqa: E402
import application_documents  # noqa: E402
import email_lib  # noqa: E402
import pathways  # noqa: E402
import travel_check  # noqa: E402
import welcome_email  # noqa: E402
from pypdf import PdfWriter  # noqa: E402
from reportlab.graphics import renderPDF  # noqa: E402
from reportlab.graphics.barcode.qr import QrCodeWidget  # noqa: E402
from reportlab.graphics.shapes import Drawing  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

TODAY = date(2026, 12, 18)
SITE = "https://africascholarbridge.co.ke"
CODE = "VER-T607-N1XW-VDZB-5X4W-2ZRY"  # the one printed by gtdc()


def drop(app_id, *keys):
    conn = _db()
    conn.executemany("DELETE FROM application_documents WHERE application_id=? AND document_key=?", [(app_id, k) for k in keys])
    conn.commit(); conn.close()


def run_sql(sql, args=()):
    conn = _db(); conn.execute("PRAGMA foreign_keys = ON"); conn.execute(sql, args); conn.commit(); conn.close()


def ready(slug):
    client, email, _r = register_student()
    start(client, slug)
    complete(client, slug)
    return client, email, application(email)["id"]


def with_qr(raw, text):
    """The same record with a QR code on it."""
    from pypdf import PdfReader
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(595, 842))
    d = Drawing(140, 140); d.add(QrCodeWidget(text, barWidth=140, barHeight=140)); renderPDF.draw(d, c, 400, 60); c.save()
    reader, writer = PdfReader(io.BytesIO(raw)), PdfWriter()
    reader.pages[0].merge_page(PdfReader(io.BytesIO(buffer.getvalue())).pages[0])
    writer.add_page(reader.pages[0])
    out = io.BytesIO(); writer.write(out)
    return out.getvalue()


def photo(raw, angle=0):
    import pypdfium2
    image = pypdfium2.PdfDocument(raw)[0].render(scale=2).to_pil().convert("RGB").rotate(angle, expand=True, fillcolor=(120, 120, 120))
    out = io.BytesIO(); image.save(out, "JPEG", quality=85)
    return out.getvalue()


class PathwayRuleTests(unittest.TestCase):
    def test_required_by_pathway(self):
        expected = {"funding": ("passport",), "international": ("passport",), "both": ("passport",)}
        for pathway, keys in expected.items():
            self.assertEqual(pathways.travel_documents_for(pathway), keys)
            found = {k: r for k, _l, _h, r in pathways.document_requirements(pathway, {})}
            self.assertEqual((found["passport"], found["student_visa"]), ("Required", "Not applicable" if pathway == "funding" else "Optional"), pathway)

    def test_each_missing_document_blocks_submission_on_the_server(self):
        for slug, keys in (("funding", ("passport",)), ("admission", ("passport",)), ("both", ("passport",))):
            for key in keys:
                client, email, app_id = ready(slug)
                drop(app_id, key)
                submit(client)  # a direct request: no page, no JavaScript
                self.assertEqual(application(email)["status"], "Draft", (slug, key))
                client.post("/application/submit", {"declaration_accuracy": "yes", "declaration_guarantee": "yes", "declaration_consent": "yes",
                                                    "pathway": "funding", "document_rules": "18", "status": "Submitted", "passport": "yes", "student_visa": "yes"})
                self.assertEqual(application(email)["status"], "Draft", "extra fields change nothing")
                self.assertIn('disabled aria-describedby="travel-blocked"', page("/application/documents-step", client))
                client.upload(key)
                submit(client)
                self.assertEqual((application(email)["status"], application(email)["document_rules"]), ("Submitted", 26), (slug, key))

    def test_funding_never_asks_for_a_visa(self):
        client, email, _a = ready("funding")
        self.assertEqual(client.upload("student_visa").status_code, 400)
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")

    def test_a_visa_is_never_needed_to_apply_or_to_send_the_university_part(self):
        for slug in ("admission", "both"):
            client, email, app_id = ready(slug)
            drop(app_id, "student_visa")
            html = page("/application/documents-step", client)
            self.assertNotIn('data-check="student_visa"', html)
            self.assertRegex(html, r'<strong>Student Visa</strong>\s*<span class="badge[^"]*">Optional</span>')
            self.assertNotIn("data-travel-help", html, "no offer of a paid record once the passport is there")
            self.assertEqual(client.get("/application/review").status_code, 200)
            submit(client)
            self.assertEqual(application(email)["status"], "Submitted")
            self.assertNotIn("student visa", page("/my-dashboard", client).split("data-next-action")[-1][:600].lower())
            admin = make_admin()
            for step in ("Under Review", "Preparing University Application"):
                admin.post(f"/admin/applications/{app_id}", {"action": "admission_status", "component_status": step})
            self.assertEqual(application(email)["admission_status"], "Preparing University Application")
            tpw.record_offer(admin, app_id)
            self.assertIn("Required at this stage", page("/application/documents-step", client), "asked for after the offer")
            self.assertEqual(client.upload("student_visa").status_code, 302)

    def test_a_rejected_visa_does_not_block(self):
        client, email, app_id = ready("admission")
        run_sql("UPDATE application_documents SET status='Rejected', rejection_reason='x' WHERE application_id=? AND document_key='student_visa'", (app_id,))
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")

    def test_no_page_says_that_the_two_companies_share_an_owner(self):
        for url in SearchEngineTests.PUBLIC:
            self.assertNotRegex(page(url), r"(?i)same owner|shared owner")

    def test_changing_the_type_applies_the_new_rules(self):
        client, email, _a = ready("funding")
        client.post("/apply", {"pathway": "both"})
        client.post(f"/universities/{tpw.university_id()}/select", {"pathway": "both"})
        client.post("/application/start")
        complete(client, "both")
        drop(application(email)["id"], "passport")
        self.assertEqual(application(email)["pathway"], "both")
        submit(client)
        self.assertEqual(application(email)["status"], "Draft", "the passport is needed after the change too")

    def test_a_rejected_document_blocks_until_it_is_replaced(self):
        client, email, app_id = ready("admission")
        run_sql("UPDATE application_documents SET status='Rejected', rejection_reason='Blurred' WHERE application_id=? AND document_key='passport'", (app_id,))
        submit(client)
        self.assertEqual(application(email)["status"], "Draft")
        html = page("/application/documents-step", client)
        self.assertRegex(html, r'data-check="passport" data-state="rejected"')
        self.assertIn("What to improve: Blurred", html)
        client.upload("passport")
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")

    def test_checklist_states(self):
        client, _e, app_id = ready("admission")
        drop(app_id, "national_id_back")
        run_sql("UPDATE application_documents SET status='Verified' WHERE application_id=? AND document_key='national_id_front'", (app_id,))
        states = dict(re.findall(r'data-check="(\w+)" data-state="(\w+)"', page("/application/documents-step", client)))
        self.assertEqual((states["national_id_back"], states["passport"], states["national_id_front"]), ("missing", "pending", "accepted"))

    def test_a_document_checked_for_somebody_else_cannot_be_used(self):
        """Upload under one name, then change the name: the document must be checked again."""
        client, email, _a = ready("funding")
        client.post("/application/form?step=personal", {**tpw.PERSONAL, "Full Legal Name": "Brian Otieno"})
        submit(client)
        self.assertEqual(application(email)["status"], "Draft")
        self.assertIn("changed after you uploaded it", page("/application/documents-step", client))
        client.upload("passport")
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")

    def test_a_document_that_expired_after_the_upload_cannot_be_used(self):
        client, email, app_id = ready("funding")
        run_sql("UPDATE application_documents SET record_expires='2020-01-01' WHERE application_id=? AND document_key='passport'", (app_id,))
        submit(client)
        self.assertEqual(application(email)["status"], "Draft")
        self.assertIn("has expired. Upload a current one", page("/application/documents-step", client))

    def test_applications_already_submitted_keep_their_rules_and_status(self):
        for slug in ("funding", "both"):
            client, email, app_id = ready(slug)
            submit(client)
            drop(app_id, "passport", "student_visa")
            run_sql("UPDATE student_applications SET document_rules=25, status='Additional Information Required' WHERE id=?", (app_id,))
            submit(client)
            self.assertEqual((application(email)["status"], application(email)["document_rules"]), ("Submitted", 25), slug)

    def test_the_reason_is_explained(self):
        for slug, words in (("funding", "confirm who you are"), ("admission", "study abroad"), ("both", "study abroad")):
            client, _e, app_id = ready(slug)
            drop(app_id, "passport", "student_visa")
            html = main_part(page("/application/documents-step", client))
            self.assertIn(words, html)
            self.assertIn("https://globaltraveldocumentation.co.ke/", html)


class GtdcRecordTests(unittest.TestCase):
    def check(self, key, raw, ext=".pdf", me=ME, today=TODAY):
        return tpw.REAL_TRAVEL_CHECK(key, raw, ext, me, today)

    def refused(self, words, *args, **kw):
        with self.assertRaises(travel_check.Refused) as caught:
            self.check(*args, **kw)
        self.assertIn(words, str(caught.exception))

    def test_both_records_are_identified_with_their_details_and_never_called_verified(self):
        for key, kind, letter in (("passport", "PASSPORT", "P"), ("student_visa", "VISA", "V")):
            found = self.check(key, with_qr(gtdc(kind), "https://globaltraveldocumentation.co.ke/verify/" + CODE))
            self.assertEqual((found["kind"], found["gtdc_reference"], found["reference"], found["verify"], found["issued"], found["expires"]),
                             (travel_check.TEMPORARY[key], f"GTDC{letter}+2542", f"AR-{letter}AR-2026-BB30CFPZ", CODE, "2026-12-15", "2027-06-15"))
            self.assertIn("Not yet confirmed with GTDC", found["notes"][0])
            self.assertFalse([n for n in found["notes"] if "QR" in n])

    def test_altered_records(self):
        self.refused("do not match", "passport", with_qr(gtdc(), "https://globaltraveldocumentation.co.ke/verify/VER-AAAA-BBBB-CCCC-DDDD-EEEE"))
        self.refused("does not lead to the GTDC verification page", "passport", with_qr(gtdc(), "https://globaltraveldocumentation.co.ke.example.org/verify/" + CODE))
        self.refused("expired on 15 June 2026", "passport", gtdc(expires="15 June 2026"))
        self.assertIn("six months", " ".join(self.check("passport", gtdc(expires="15 June 2029"))["notes"]))
        self.assertIn("may have been edited", " ".join(self.check("passport", gtdc())["notes"]))

    def test_photographs_of_records_go_to_staff(self):
        found = self.check("passport", photo(gtdc()), ".jpg")
        self.assertEqual((found["kind"], found["expires"]), (travel_check.TEMPORARY["passport"], "2027-06-15"))
        self.assertIn("photo or scan", " ".join(found["notes"]))
        self.refused("Upload it in the other place", "student_visa", photo(gtdc()), ".jpg")
        self.refused("expired on 15 June 2027", "passport", photo(gtdc()), ".jpg", today=date(2027, 7, 1))
        self.refused("are not the ones in your Personal Information", "passport", photo(gtdc()), ".jpg",
                     me={"name": "Brian Otieno", "born": date(1999, 9, 9), "id_number": "555"})

    def test_uncertain_files_go_to_staff_and_unrelated_ones_are_refused(self):
        partial = pdf(["REPUBLIC OF KENYA", "PASSPORT", "Surname", "WANJIRU", "Given names", "AMINA", "Nationality KENYAN", "Date of birth 01 MAY 2004"], size=16, step=34)
        found = self.check("passport", partial)
        self.assertEqual(found["kind"], travel_check.UNCHECKED)
        self.assertIn("could not be read completely", found["notes"][0])
        self.assertEqual(self.check("passport", pdf(["x7"], size=30))["kind"], travel_check.UNCHECKED)
        self.refused("could not recognise a passport", "passport", pdf(["ELECTRICITY BILL", "Account 0012345", "Amina Wanjiru", "Amount due KES 2,340", "Pay before 5 January"], size=16, step=30))
        self.refused("is empty", "passport", _pdf_bytes())
        self.refused("could not recognise a passport", "passport", document("VISA", kind="V<"))


class StaffReviewTests(unittest.TestCase):
    def submitted_with_record(self):
        client, email, _r = register_student()
        start(client, "funding")
        complete(client, "funding")
        client.post("/application/form?step=personal", tpw.PERSONAL)
        app_id = application(email)["id"]
        drop(app_id, "passport")  # a record is refused while a real passport is there
        record = {"kind": travel_check.TEMPORARY["passport"], "reference": tpw._unique("AR-PAR-2026-"), "gtdc_reference": "GTDCP+2542", "issued": "2026-12-15",
                  "expires": "2099-06-15", "verify": CODE, "notes": [travel_check.NOT_CONFIRMED, "The QR code could not be read."]}
        with mock.patch.object(travel_check, "check", lambda *_a: dict(record)):
            client.upload("passport")
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")
        doc = _one("SELECT * FROM application_documents WHERE application_id=? AND document_key='passport'", (app_id,))
        return client, app_id, doc

    def test_a_record_is_accepted_only_after_staff_checked_it_with_gtdc(self):
        client, app_id, doc = self.submitted_with_record()
        self.assertEqual(doc["status"], "Pending Review", "nothing is accepted automatically")
        admin = make_admin()
        html = page(f"/admin/applications/{app_id}", admin)
        for text in ("PRIVATE APPLICATION-ASSISTANCE RECORD", "not valid for travel", "GTDCP+2542", CODE, "The QR code could not be read.", "No online check has been made by this system."):
            self.assertIn(text, html)
        accept = {"action": "document", "document_id": str(doc["id"]), "document_status": "Verified"}
        status = lambda: _one("SELECT status, confirmed_with_gtdc_at FROM application_documents WHERE id=?", (doc["id"],))
        admin.post(f"/admin/applications/{app_id}", accept)
        self.assertEqual(status()["status"], "Pending Review")
        r = admin.post("/admin/review/documents", {"item_id": str(doc["id"]), "decision": "accept"})
        self.assertEqual(r.status_code, 400)
        self.assertRegex(r.get_data(as_text=True), r"<h1[^>]*>Passport, academic and other documents</h1>")
        self.assertRegex(r.get_data(as_text=True), r"btn-success[^>]*>Accept</button>")
        self.assertIn("I checked this record with GTDC", r.get_data(as_text=True))
        self.assertEqual(status()["status"], "Pending Review", "the review queue has the same rule")
        admin.post(f"/admin/applications/{app_id}", {**accept, "gtdc_confirmed": "yes"})
        self.assertEqual(status()["status"], "Verified")
        self.assertTrue(status()["confirmed_with_gtdc_at"])
        self.assertIn("It is not a passport or visa and is not valid for travel", page("/notifications", client))

    def test_expired_documents_cannot_be_accepted(self):
        _c, app_id, doc = self.submitted_with_record()
        run_sql("UPDATE application_documents SET record_expires='2020-01-01' WHERE id=?", (doc["id"],))
        make_admin().post(f"/admin/applications/{app_id}", {"action": "document", "document_id": str(doc["id"]), "document_status": "Verified", "gtdc_confirmed": "yes"})
        self.assertEqual(_one("SELECT status FROM application_documents WHERE id=?", (doc["id"],))[0], "Pending Review")

    def test_other_students_and_visitors_cannot_open_documents(self):
        client, app_id, doc = self.submitted_with_record()
        self.assertEqual(client.get(f"/application/documents/{doc['id']}").status_code, 200)
        other, _e, _r = register_student()
        self.assertEqual(other.get(f"/application/documents/{doc['id']}").status_code, 404)
        self.assertNotEqual(other.get(f"/admin/applications/{app_id}/documents/{doc['id']}").status_code, 200)
        self.assertEqual(Client().get(f"/application/documents/{doc['id']}").status_code, 302)
        for path in (f"/static/../uploads/student_applications/{doc['stored_name']}", f"/media/site/{doc['stored_name']}", f"/uploads/{doc['stored_name']}"):
            self.assertIn(Client().get(path).status_code, (301, 302, 308, 400, 404))


class FakeSMTP:
    sent, fail = [], None

    def __init__(self, *_a, **_k):
        if FakeSMTP.fail == "connect":
            raise OSError("no route")

    def __enter__(self): return self
    def __exit__(self, *_a): return False
    def ehlo(self): pass

    def starttls(self, context=None):
        assert context is not None and context.check_hostname, "the certificate of the mail server is checked"

    def login(self, _user, _password):
        if FakeSMTP.fail == "login":
            raise smtplib.SMTPAuthenticationError(535, b"secret server text")

    def send_message(self, message): FakeSMTP.sent.append(message)


MAIL = {"MAIL_SERVER": "smtp.example.org", "MAIL_PORT": "587", "MAIL_USERNAME": "robot", "MAIL_PASSWORD": "hunter2-password", "MAIL_DEFAULT_SENDER": "hello@example.org", "MAIL_USE_TLS": "1"}


class WelcomeEmailTests(unittest.TestCase):
    def setUp(self):
        FakeSMTP.sent, FakeSMTP.fail = [], None
        for p in (mock.patch.object(email_lib.smtplib, "SMTP", FakeSMTP), mock.patch.dict(os.environ, {**MAIL, "STAFF_NOTIFICATION_EMAIL": "", "ADMIN_EMAIL": ""})):
            p.start(); self.addCleanup(p.stop)

    def row(self, email):
        return _one("""SELECT d.* FROM email_deliveries d JOIN students s ON s.id=d.student_id JOIN users u ON u.id=s.user_id WHERE u.email=?""", (email,))

    def test_sent_once_to_the_right_person_with_both_versions(self):
        client, email, r = register_student()
        self.assertEqual((r.status_code, len(FakeSMTP.sent)), (302, 1))
        message = FakeSMTP.sent[0]
        self.assertEqual((message["To"], message["Subject"]), (email, "Welcome to Africa ScholarBridge — Your Educational Journey Starts Here"))
        self.assertIn("Africa ScholarBridge", message["From"])
        plain, html = message.get_body(("plain",)).get_content(), message.get_body(("html",)).get_content()
        for text in (plain, html):
            for words in ("Dear Amina Wanjiru,", "Your account has been successfully created.", "Track application progress through your dashboard.",
                          "university admission decisions are made by the respective universities", "Africa ScholarBridge Team", SITE + "/"):
                self.assertIn(words, text)
        self.assertIn("width=device-width", html)
        self.assertEqual((self.row(email)["status"], self.row(email)["attempts"]), ("Sent", 1))
        client.get("/my-dashboard?welcome=1"); client.get("/my-dashboard?welcome=1"); client.get("/register")
        sid = self.row(email)["student_id"]
        self.assertFalse(welcome_email.deliver(app_module.get_db, app_module.app.jinja_env, SITE, sid), "a second attempt does nothing")
        self.assertEqual(len(FakeSMTP.sent), 1)

    def test_opening_or_failing_the_form_sends_nothing(self):
        Client().get("/register")
        Client().post("/register", {"first_name": "Amina", "email": "bad"})
        self.assertEqual(FakeSMTP.sent, [])

    def test_the_same_address_again_creates_nothing_and_sends_nothing(self):
        _c, email, _r = register_student()
        form = {"first_name": "Amina", "last_name": "Wanjiru", "email": email.upper(), "phone": "0712 345 678", "country": "Kenya", "password": "student-pass-1", "confirm_password": "student-pass-1"}
        self.assertEqual(Client().post("/register", form).status_code, 400)
        self.assertEqual((_one("SELECT COUNT(*) FROM users WHERE lower(email)=?", (email,))[0], len(FakeSMTP.sent)), (1, 1))

    def test_names_are_escaped_in_the_html_version(self):
        template = app_module.app.jinja_env.get_template("email/welcome.html").render(name="<b>x</b>", site_url=SITE)
        self.assertNotIn("<b>x</b>", template)

    def test_failure_keeps_the_account_claims_nothing_and_can_be_repeated(self):
        for problem, error in (("login", "login_failed"), ("connect", "connection_failed")):
            FakeSMTP.sent, FakeSMTP.fail = [], problem
            with self.assertLogs("email_lib", "WARNING") as logs:
                client, email, r = register_student()
            self.assertEqual(r.status_code, 302)
            self.assertEqual(_one("SELECT COUNT(*) FROM users WHERE email=?", (email,))[0], 1)
            self.assertEqual((self.row(email)["status"], self.row(email)["error"]), ("Failed", error))
            html = page("/my-dashboard?welcome=1", client).lower()
            self.assertNotRegex(html, r"email (?:has been|was) sent|sent you (?:an|a welcome) email|check your (?:email|inbox)")
            for secret in ("hunter2", "secret server text", email):
                self.assertNotIn(secret, " ".join(logs.output))
            FakeSMTP.fail = None
            admin = make_admin()
            html = page("/admin/email", admin)
            self.assertIn('data-email-configured="yes"', html)
            self.assertNotIn("hunter2", html)
            admin.post("/admin/email", {"action": "resend"})
            self.assertEqual(self.row(email)["status"], "Sent")
            self.assertEqual([m["To"] for m in FakeSMTP.sent].count(email), 1)

    def test_not_configured(self):
        with mock.patch.dict(os.environ, {"MAIL_SERVER": "", "MAIL_DEFAULT_SENDER": "", "MAIL_USERNAME": ""}):
            _c, email, r = register_student()
            self.assertEqual((r.status_code, self.row(email)["error"]), (302, "not_configured"))
            admin = make_admin()
            self.assertIn('data-email-configured="no"', page("/admin/email", admin))
            admin.post("/admin/email", {"action": "test"})
            self.assertIn("The test email was NOT sent.", page("/admin/email", admin))

    def test_only_senior_staff_open_the_email_page(self):
        self.assertEqual(make_admin("Reviewer").get("/admin/email").status_code, 403)
        self.assertEqual(register_student()[0].get("/admin/email").status_code, 302)

    def test_accounts_from_earlier_versions_get_nothing(self):
        _c, email, _r = register_student()
        run_sql("DELETE FROM email_deliveries")
        conn = app_module.get_db()
        self.assertEqual(welcome_email.unsent(conn), []); conn.close()

    def test_recipients_cannot_be_added(self):
        for address in ("a@example.org\r\nBcc: b@example.org", "a@example.org,b@example.org", "Name <a@example.org>", ""):
            self.assertEqual(email_lib.send_email(address, "s", "b"), (False, "invalid_recipient"))
        self.assertTrue(email_lib.send_email("a@example.org", "one\r\nBcc: x@example.org", "b")[0])
        self.assertIsNone(FakeSMTP.sent[-1]["Bcc"])


class SearchEngineTests(unittest.TestCase):
    head = staticmethod(lambda url: page(url).split("</head>")[0])
    PUBLIC = ("/", "/universities", "/scholarships", "/scholarships/providers", "/opportunities", "/how-it-works", "/about", "/guides", "/contact",
              "/scam-alerts", "/privacy", "/terms", "/apply", "/applications/compare/admission", "/applications/compare/funding")

    def test_homepage(self):
        html = page("/")
        self.assertIn("<title>Africa ScholarBridge | Scholarships, Education Funding &amp; Global University Opportunities</title>", html)
        self.assertIn('<meta name="description" content="Explore international universities, scholarships and education funding opportunities for African students', html)
        self.assertEqual(len(re.findall(r"<h1\b", html)), 1)

    def test_every_public_page_has_its_own_metadata(self):
        seen = {}
        for url in self.PUBLIC + (f"/universities/{tpw.university_id()}",):
            html = page(url); head = html.split("</head>")[0]
            title, text = re.search(r"<title>(.+?)</title>", head).group(1), re.search(r'name="description" content="([^"]+)"', head).group(1)
            self.assertEqual(re.search(r'rel="canonical" href="([^"]+)"', head).group(1), SITE + url)
            for tag in ('property="og:title"', 'property="og:description"', 'property="og:image"', 'property="og:url"', 'name="twitter:card"', 'name="twitter:image"'):
                self.assertEqual(head.count(tag), 1, (url, tag))
            self.assertNotIn("noindex", head, url)
            self.assertEqual(len(re.findall(r"<h1\b", html)), 1, url)
            self.assertEqual([i for i in re.findall(r"<img\b[^>]*>", html) if " alt=" not in i], [], url)
            seen.setdefault(title, []).append(url); seen.setdefault(text, []).append(url)
        shared = {k: v for k, v in seen.items() if len(v) > 1}
        self.assertEqual(list(shared.values()), [["/applications/compare/admission", "/applications/compare/funding"]] * 2 if shared else [])

    def test_canonical_addresses(self):
        canonical = lambda url: re.search(r'rel="canonical" href="([^"]+)"', self.head(url)).group(1)
        self.assertEqual(canonical("/funding"), SITE + "/opportunities")
        self.assertEqual(canonical("/scholarships/all"), SITE + "/scholarships")
        self.assertEqual(canonical("/universities?country=Kenya&q=x"), SITE + "/universities")
        self.assertEqual(canonical("/universities?page=2"), SITE + "/universities?page=2")
        self.assertEqual(canonical("/applications/compare"), SITE + "/applications/compare/admission")

    def test_private_pages_are_marked(self):
        client, _e, _r = register_student()
        for c, url in ((Client(), "/login"), (Client(), "/register"), (Client(), "/admin/login"), (Client(), "/forgot-password"), (client, "/my-dashboard"), (client, "/profile")):
            r = c.get(url)
            self.assertEqual((r.status_code, r.headers.get("X-Robots-Tag")), (200, "noindex"), url)
            self.assertIn('name="robots" content="noindex"', r.get_data(as_text=True))
            self.assertNotIn("canonical", r.get_data(as_text=True).split("</head>")[0])
        self.assertEqual(client.get("/my-dashboard").headers["Cache-Control"], "private, no-store")

    def test_robots(self):
        r = Client().get("/robots.txt")
        text = r.get_data(as_text=True)
        self.assertEqual((r.status_code, r.mimetype), (200, "text/plain"))
        self.assertIn(f"Sitemap: {SITE}/sitemap.xml", text)
        self.assertNotIn("Disallow: /\n", text)
        rules = [re.compile(re.escape(x).replace(r"\*", ".*").replace(r"\$", "$")) for x in re.findall(r"Disallow: (\S+)", text)]
        blocked = lambda p: any(x.match(p) for x in rules)
        for url in self.PUBLIC + ("/universities/5", "/scholarships/5", "/scholarships/providers/5", "/static/css/style.css", "/media/site/a.webp"):
            self.assertFalse(blocked(url), url)
        for url in ("/admin/login", "/admin/applications/1", "/my-dashboard", "/application/documents-step", "/application", "/documents", "/profile", "/travel-documents", "/messages"):
            self.assertTrue(blocked(url), url)

    def test_sitemap(self):
        r = Client().get("/sitemap.xml")
        self.assertEqual((r.status_code, r.mimetype), (200, "application/xml"))
        ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        root = ET.fromstring(r.data)
        self.assertEqual(root.tag, ns + "urlset")
        urls = [u.find(ns + "loc").text for u in root]
        self.assertEqual(len(urls), len(set(urls)))
        self.assertTrue(all(u.startswith(SITE + "/") for u in urls))
        for url in self.PUBLIC:
            self.assertIn(SITE + url, urls)
        private = re.compile(r"/(login|register|admin|my-|dashboard|application/|documents|profile|travel-documents|messages|notifications|reset|forgot|account)")
        self.assertEqual([u for u in urls if private.search(u[len(SITE):])], [])
        for url in urls[::max(1, len(urls) // 25)]:  # every listed page opens and names itself as the canonical one
            self.assertIn(f'rel="canonical" href="{url}"', page(url[len(SITE):]), url)

    def test_structured_data(self):
        for url in ("/", "/about", f"/universities/{tpw.university_id()}"):
            data = json.loads(re.search(r'<script type="application/ld\+json"[^>]*>(.+?)</script>', page(url)).group(1))
            types = [x["@type"] for x in data["@graph"]]
            self.assertEqual(types[:3], ["Organization", "WebSite", "WebPage"])
            self.assertEqual("BreadcrumbList" in types, url != "/")
            self.assertFalse({"EducationalOrganization", "CollegeOrUniversity", "GovernmentOrganization"} & set(types))

    def test_verification_marks_only_when_configured(self):
        self.assertNotIn("google-site-verification", page("/"))
        with mock.patch.dict(os.environ, {"GOOGLE_SITE_VERIFICATION": "abc"}):
            self.assertIn('<meta name="google-site-verification" content="abc">', page("/"))

    def test_footer_sentence_is_gone_and_notices_stay(self):
        html = page("/")
        self.assertNotIn("Universities make their own admission decisions. Funding depends on eligibility and available funds.", html)
        self.assertNotIn("©", html)
        self.assertIn("Universities make their own admission decisions", page("/about"))
        self.assertIn("does not guarantee admission or funding", page("/terms"))


class HostAndUploadSafetyTests(unittest.TestCase):
    def test_only_known_hosts_in_production(self):
        with mock.patch.dict(os.environ, {"APP_ENV": "production", "RENDER_EXTERNAL_HOSTNAME": "asb.onrender.com"}):
            get = lambda host, path="/about": Client().get(path, base_url=f"https://{host}")
            for host in ("africascholarbridge.co.ke", "www.africascholarbridge.co.ke", "asb.onrender.com"):
                self.assertEqual(get(host).status_code, 200, host)
            for host in ("evil.example.org", "africascholarbridge.co.ke.example.org", "notafricascholarbridge.co.ke"):
                self.assertEqual(get(host).status_code, 400, host)
            self.assertEqual(get("10.0.0.1", "/healthz").status_code, 200, "the health check of the hosting platform")
            self.assertEqual(get("asb.onrender.com").headers["X-Robots-Tag"], "noindex")
            self.assertNotIn("X-Robots-Tag", get("africascholarbridge.co.ke").headers)

    def test_reset_links_use_the_public_address(self):
        _c, email, _r = register_student()
        sent = []
        with mock.patch.dict(os.environ, {"APP_ENV": "production"}), mock.patch.object(email_lib, "send_email", side_effect=lambda to, s, b, html=None, **kw: (sent.append(b), (True, None))[1]):
            with app_module.app.test_request_context("/forgot-password", base_url="https://attacker.example.org", method="POST", data={"email": email}):
                from flask import g
                g.db = app_module.get_db()
                app_module.forgot_password()
                g.db.close()
        self.assertIn(SITE + "/reset-password/", sent[0])
        self.assertNotIn("attacker", sent[0])

    def test_files_that_are_not_what_they_seem(self):
        check = application_documents.validate_application_upload
        writer = PdfWriter(); writer.add_blank_page(72, 72); writer.add_js("app.alert(1)")
        out = io.BytesIO(); writer.write(out)
        self.assertIn("scripts or attached files", check("a.pdf", out.getvalue()))
        writer = PdfWriter(); writer.add_blank_page(72, 72); writer.add_attachment("x.exe", b"MZ")
        out = io.BytesIO(); writer.write(out)
        self.assertIn("scripts or attached files", check("a.pdf", out.getvalue()))
        writer = PdfWriter(); writer.add_blank_page(72, 72); writer.encrypt("secret", algorithm="RC4-128")
        out = io.BytesIO(); writer.write(out)
        self.assertIsNotNone(check("a.pdf", out.getvalue()))
        whole = photo(_pdf_bytes())
        self.assertIsNone(check("a.jpg", whole))
        self.assertIn("damaged", check("a.jpg", whole[:len(whole) // 2]))
        self.assertIsNotNone(check("a.pdf", b"MZ\x90\x00" + b"x" * 100))
        self.assertIn("Invalid file type", check("../../a.php", b"<?php"))

    def test_the_upload_bar_gets_an_address_instead_of_a_redirect(self):
        client, _e, _a = ready("funding")
        r = client.c.post("/application/documents", data={"csrf_token": "test-token", "document_key": "other_supporting", "document": (io.BytesIO(_pdf_bytes()), "a.pdf")},
                          content_type="multipart/form-data", headers={"X-Upload": "1"})
        self.assertEqual((r.status_code, re.sub(r"\?application=\d+", "", r.get_json()["next"])), (200, "/application/documents-step"))
        self.assertIn("a.pdf uploaded.", page("/application/documents-step", client))
        self.assertEqual(client.c.post("/application/documents", data={"document_key": "passport"}, headers={"X-Upload": "1"}).status_code, 400, "the security token is still needed")


class MigrationTests(unittest.TestCase):
    def test_upgrade_adds_columns_and_keeps_everything(self):
        import sqlite3
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "site.db")
            env = {**os.environ, "DATABASE_PATH": path, "UPLOAD_ROOT": os.path.join(tmp, "up")}
            run = lambda: subprocess.run([sys.executable, "-c", "import database; database.init_db()"], cwd=os.path.dirname(app_module.__file__), env=env, capture_output=True, text=True)
            self.assertEqual(run().returncode, 0)
            conn = sqlite3.connect(path)
            for column in ("record_gtdc_reference", "record_issued", "check_notes", "checked_holder", "file_digest", "confirmed_with_gtdc_at", "confirmed_with_gtdc_by"):
                conn.execute(f"ALTER TABLE application_documents DROP COLUMN {column}")  # back to the v25 table
            conn.execute("DROP TABLE email_deliveries")
            conn.execute("UPDATE app_settings SET value='v25.4' WHERE key='schema_release'")
            uid = conn.execute("INSERT INTO users(email,password_hash,role) VALUES('old@example.org','h','student')").lastrowid
            sid = conn.execute("INSERT INTO students(user_id,full_name) VALUES(?, 'Old Student')", (uid,)).lastrowid
            aid = conn.execute("INSERT INTO student_applications(student_id,reference,pathway,data_json,status,document_rules,submitted_at) VALUES(?,'ASB-OLD','funding','{}','Under Review',25,'2026-12-01')", (sid,)).lastrowid
            conn.execute("INSERT INTO application_documents(application_id,document_key,original_name,stored_name,mime_type,size_bytes,status) VALUES(?,'national_id_front','a.pdf','b.pdf','application/pdf',1,'Verified')", (aid,))
            conn.commit()
            tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            before = {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}
            conn.close()
            for _ in range(2):
                self.assertEqual(run().returncode, 0)
            conn = sqlite3.connect(path)
            self.assertEqual({t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}, before)
            self.assertEqual(conn.execute("SELECT status, document_rules FROM student_applications WHERE reference='ASB-OLD'").fetchone(), ("Under Review", 25))
            self.assertEqual(conn.execute("SELECT status, check_notes FROM application_documents").fetchone(), ("Verified", None))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM email_deliveries").fetchone()[0], 0)
            conn.close()
            self.assertTrue(os.path.isfile(os.path.join(tmp, "before-upgrade", f"scholarbridge-before-{tpw.database.SCHEMA_RELEASE}.db")), "a copy is made before the upgrade")


if __name__ == "__main__":
    unittest.main()
