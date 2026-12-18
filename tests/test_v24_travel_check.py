"""v24: only a passport, a visa or a GTDC temporary record is accepted, and it must belong to the applicant."""
import io
import json
import os
import sys
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_platform_workflows as tpw  # noqa: E402
from test_platform_workflows import Client, _db, _one, _pdf_bytes, application, complete, make_admin, register_student, start, submit  # noqa: E402
from test_v21_global_scholarships import main_part, page  # noqa: E402
import app as app_module  # noqa: E402
import travel_check  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

TODAY = date(2026, 12, 17)
ME = {"name": "Amina Wanjiru", "born": date(2004, 5, 1), "id_number": "12345678"}


def pdf(lines, font="Helvetica", size=11, step=16):
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=(595, 842))
    for n, line in enumerate(lines):
        c.setFont(font if "<" not in line else "Courier-Bold", size if "<" not in line else 19)
        c.drawString(45, 780 - n * step, line)
    c.save()
    return buffer.getvalue()


def gtdc(kind="PASSPORT", name="amina wanjiru", born="1 May 2004", id_number="12345678", expires="15 June 2027", status="Issued - temporary record", code="BB30CFPZ"):
    letter = kind[0]
    return pdf(["Global Travel Documentation Centre", "RECORD NO.", f"AR-{letter}AR-2026-{code}", f"TEMPORARY {kind} ASSISTANCE RECORD",
                f"GTDC {kind} APPLICATION REFERENCE: GTDC{letter}+2542", "Full name", name, "Date of birth", born, "National ID number", id_number,
                "Issuance status", status, "Issue date", "15 December 2026", "Expiry date (6 months after issue)", expires, "VER-T607-N1XW-VDZB-5X4W-2ZRY",
                "It is not a government-issued passport or visa and is not valid for", "travel."])


def mrz(kind="P<", surname="WANJIRU", given="AMINA", born="040501", expires="310101"):
    digit = travel_check.check_digit
    second = "AK0123456" + digit("AK0123456") + "KEN" + born + digit(born) + "F" + expires + digit(expires) + "<" * 14 + "0"
    return [(kind + "KEN" + surname + "<<" + given).ljust(44, "<"), second + digit(second[:10] + second[13:20] + second[21:43])]


def document(title="PASSPORT", **kw):
    lines = mrz(**kw)
    return pdf([f"REPUBLIC OF KENYA  {title}", "Surname", kw.get("surname", "WANJIRU"), "Given names", kw.get("given", "AMINA"), "", *lines], size=14, step=34)


class CheckTests(unittest.TestCase):
    def check(self, key, raw, ext=".pdf", me=ME, today=TODAY):
        return tpw.REAL_TRAVEL_CHECK(key, raw, ext, me, today)

    def refused(self, words, *args, **kw):
        with self.assertRaises(travel_check.Refused) as caught:
            self.check(*args, **kw)
        self.assertIn(words, str(caught.exception))

    def test_temporary_records(self):
        for key, kind, number in (("passport", "PASSPORT", "AR-PAR-2026-BB30CFPZ"), ("student_visa", "VISA", "AR-VAR-2026-BB30CFPZ")):
            found = self.check(key, gtdc(kind))
            self.assertEqual((found["kind"], found["reference"], found["expires"]), (travel_check.TEMPORARY[key], number, "2027-06-15"))
        self.refused("Upload it in the other place", "passport", gtdc("VISA"))
        self.refused("name on this temporary record", "passport", gtdc(name="brian otieno"))
        self.refused("date of birth", "passport", gtdc(born="2 May 2004"))
        self.refused("national ID number", "passport", gtdc(id_number="87654321"))
        self.refused("expired on 15 June 2027", "passport", gtdc(), today=date(2027, 6, 16))
        self.refused("not complete", "passport", gtdc(status="Cancelled"))

    def test_real_documents_and_anything_else(self):
        self.assertEqual(self.check("passport", document())["kind"], "Passport")
        self.assertEqual(self.check("student_visa", document("VISA", kind="V<"))["kind"], "Visa")
        grant = pdf(["Visa grant notice", "Name  AMINA WANJIRU", "Visa class  Student (subclass 500)", "Grant number 0123", "Passport number AK0123456", "Must not arrive after 1 May 2028"], size=16, step=30)
        self.assertEqual(self.check("student_visa", grant)["kind"], "Visa")
        self.refused("could not recognise a visa", "student_visa", document())
        self.refused("could not recognise a passport", "passport", grant)
        self.refused("could not recognise a passport", "passport", pdf(["Kenya Certificate of Secondary Education", "AMINA WANJIRU", "PASSPORT"], size=16, step=30))
        self.refused("could not recognise a visa", "student_visa", pdf(["EXAMPLE BANK", "VISA DEBIT", "4000 1234 5678 9010", "VALID FROM 01/25 VALID THRU 01/30", "AMINA WANJIRU"], size=16, step=30))
        self.refused("name on this passport", "passport", document(surname="OTIENO", given="BRIAN"))
        self.refused("expired on 1 January 2020", "passport", document(expires="200101"))
        self.refused("date of birth", "passport", document(born="040502"))

    def test_reader_not_available(self):
        """Nobody is blocked by a technical fault, and staff are told to look."""
        with mock.patch.object(travel_check.subprocess, "run", side_effect=OSError):
            self.assertEqual(self.check("passport", document())["kind"], travel_check.UNCHECKED)


class UploadTests(unittest.TestCase):
    def setUp(self):
        for target, value in ((travel_check, "check"), (app_module, "_nairobi_today")):
            patcher = mock.patch.object(target, value, tpw.REAL_TRAVEL_CHECK if value == "check" else lambda: TODAY)
            patcher.start()
            self.addCleanup(patcher.stop)

    def draft(self, slug):
        client, email, _r = register_student()
        start(client, slug)
        with mock.patch.object(travel_check, "check", lambda *_a: {"kind": None, "reference": None, "expires": None, "verify": None}):
            complete(client, slug)
        conn = _db()
        conn.execute("DELETE FROM application_documents WHERE application_id=? AND document_key IN ('passport','student_visa')", (application(email)["id"],))
        conn.commit(); conn.close()
        return client, email, application(email)["id"]

    def test_anything_else_is_not_stored(self):
        client, email, app_id = self.draft("admission")
        client.upload("passport", _pdf_bytes())
        self.assertIn("Not accepted. We could not recognise a passport.", page("/application/documents-step", client))
        self.assertIsNone(_one("SELECT 1 FROM application_documents WHERE application_id=? AND document_key='passport'", (app_id,)))
        submit(client)
        self.assertEqual(application(email)["status"], "Draft")

    def test_temporary_records_let_the_student_continue_and_are_never_shown_as_real(self):
        client, email, app_id = self.draft("both")
        client.post("/travel-documents", {"answer": "need_both", "next": "documents"})
        html = main_part(page("/application/documents-step", client))
        for text in ("After receiving your GTDC assistance record, upload it here for verification.", "https://globaltraveldocumentation.co.ke/"):
            self.assertIn(text, html)
        client.upload("passport", gtdc(code="AAAA1111")); client.upload("student_visa", gtdc("VISA", code="AAAA1111"))
        html = page("/application/documents-step", client)
        self.assertEqual(html.count("data-temporary-record"), 2)
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")
        self.assertIn("Upload your real passport and student visa when ready", page("/my-dashboard", client))
        admin = make_admin()
        html = page(f"/admin/applications/{app_id}", admin)
        self.assertEqual(html.count("data-document-kind"), 2)
        self.assertIn("Do not send it to a university as one.", html)
        self.assertIn("temporary GTDC record only", page(f"/admin/admissions/{app_id}", admin))
        other, _e, other_id = self.draft("both")
        other.upload("passport", gtdc(code="AAAA1111"))
        self.assertIn("already used on another application", page("/application/documents-step", other))
        client.upload("passport", document())
        self.assertEqual(_one("SELECT document_kind FROM application_documents WHERE application_id=? AND document_key='passport'", (app_id,))[0], "Passport")
        self.assertIn("Upload your real student visa when ready", page("/my-dashboard", client))
        client.upload("passport", gtdc(code="CCCC3333"))
        self.assertEqual(_one("SELECT document_kind FROM application_documents WHERE application_id=? AND document_key='passport'", (app_id,))[0], "Passport")


if __name__ == "__main__":
    unittest.main()
