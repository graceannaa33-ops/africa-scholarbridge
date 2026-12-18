"""v13 tests: National ID front/back, applicant document actions, the admin review queues with automatic
next-item navigation, and the simplified applicant dashboard.

Uses the shared temporary database of test_platform_workflows (production data is never touched).
"""
import os
import re
import unittest

import test_platform_workflows as tpw
from test_platform_workflows import (Client, _db, _one, application, complete, make_admin, register_student, start,
                                     submit)

QUEUE_DOC_KEYS = {"id_front": "national_id_front", "id_back": "national_id_back"}


def submitted(slug="funding"):
    client, email, _ = register_student()
    start(client, slug)
    complete(client, slug)
    submit(client)
    return client, email, application(email)


def doc(app_id, key):
    return _one("SELECT * FROM application_documents WHERE application_id=? AND document_key=?", (app_id, key))


def pending_ids(key):
    rows = _db().execute("""SELECT d.id FROM application_documents d JOIN student_applications a ON a.id=d.application_id
                            WHERE d.status='Pending Review' AND d.document_key=?
                              AND a.status NOT IN ('Draft','Withdrawn','Closed','Rejected')
                            ORDER BY d.uploaded_at, d.id""", (key,)).fetchall()
    return [r[0] for r in rows]


def shown_item(html):
    m = re.search(r'name="item_id" value="(\d+)"', html)
    return int(m.group(1)) if m else None


class NationalIdTests(unittest.TestCase):
    def test_front_and_back_are_separate_required_documents(self):
        client, email, _ = register_student()
        start(client, "funding")
        page = client.get("/application/documents-step").get_data(as_text=True)
        for key, label in (("national_id_front", "National Identity Card — Front Side"),
                           ("national_id_back", "National Identity Card — Back Side")):
            block = page[page.index(f'data-document="{key}"'):]
            block = block[:block.index("data-document=", 20) if "data-document=" in block[20:] else len(block)]
            self.assertIn(label, block)
            self.assertIn("Required", block)
            self.assertIn("To be added", block)
            self.assertIn('accept=".pdf,.jpg,.jpeg,.png"', block)
        self.assertNotIn("Upload a clear copy of your national identity card.", page)
        complete(client, "funding")
        conn = _db()
        conn.execute("DELETE FROM application_documents WHERE application_id=? AND document_key='national_id_back'",
                     (application(email)["id"],))  # test data only: the back side not uploaded yet
        conn.commit(); conn.close()
        submit(client)
        self.assertEqual(application(email)["status"], "Draft", "both sides are required")
        dash = client.get("/dashboard").get_data(as_text=True)
        self.assertIn("Add your National Identity Card — Back Side", dash)
        self.assertIn("Needed to complete your application.", dash)
        client.upload("national_id_back")
        page = client.get("/application/documents-step").get_data(as_text=True)
        self.assertIn("Uploaded — under review", page)
        self.assertIn("national_id_back.pdf", page)
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")

    def test_preview_replace_and_remove_before_submission(self):
        client, email, _ = register_student()
        start(client, "funding")
        client.upload("national_id_front")
        row = doc(application(email)["id"], "national_id_front")
        r = client.get(f"/application/documents/{row['id']}?view=1")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["Content-Disposition"].startswith("inline"))
        self.assertIn("no-store", r.headers["Cache-Control"])
        other, _e, _r = register_student()
        self.assertEqual(other.get(f"/application/documents/{row['id']}?view=1").status_code, 404, "own documents only")
        self.assertEqual(Client().get(f"/application/documents/{row['id']}?view=1").status_code, 302)
        client.upload("national_id_front", name="front-v2.pdf")
        self.assertEqual(doc(application(email)["id"], "national_id_front")["original_name"], "front-v2.pdf")
        history = _db().execute("SELECT * FROM application_document_history WHERE application_id=?",
                                (application(email)["id"],)).fetchall()
        self.assertEqual([(h["original_name"], h["archived_reason"]) for h in history], [("national_id_front.pdf", "Replaced by applicant")])
        current = doc(application(email)["id"], "national_id_front")
        client.post(f"/application/documents/{current['id']}/remove", {})
        self.assertIsNone(doc(application(email)["id"], "national_id_front"))
        self.assertEqual(_one("SELECT COUNT(*) FROM application_document_history WHERE application_id=?",
                              (application(email)["id"],))[0], 2, "removed files are kept in the private history")
        import app as app_module
        for h in _db().execute("SELECT stored_name FROM application_document_history WHERE application_id=?",
                               (application(email)["id"],)):
            self.assertTrue(os.path.isfile(os.path.join(app_module.APPLICATION_UPLOAD_DIR, h[0])), "files are never deleted")

    def test_remove_not_allowed_after_submission(self):
        client, email, row = submitted()
        front = doc(row["id"], "national_id_front")
        self.assertEqual(client.post(f"/application/documents/{front['id']}/remove", {}).status_code, 403)
        self.assertIsNotNone(doc(row["id"], "national_id_front"))

    def test_only_the_rejected_side_needs_replacing(self):
        client, email, row = submitted()
        admin = make_admin()
        front, back = doc(row["id"], "national_id_front"), doc(row["id"], "national_id_back")
        admin.post(f"/admin/applications/{row['id']}", {"action": "document", "document_id": str(back["id"]), "document_status": "Verified"})
        admin.post(f"/admin/applications/{row['id']}", {"action": "document", "document_id": str(front["id"]),
                                                        "document_status": "Rejected", "reason": "Photo is blurred"})
        self.assertEqual((doc(row["id"], "national_id_front")["status"], doc(row["id"], "national_id_back")["status"]),
                         ("Rejected", "Verified"))
        self.assertTrue(_one("SELECT 1 FROM notifications WHERE student_id=? AND message LIKE ?",
                             (row["student_id"], "%new copy of your%Front Side%Photo is blurred%")))
        dash = client.get("/dashboard").get_data(as_text=True)
        self.assertIn("Additional Information Required", dash)
        self.assertIn("National Identity Card — Front Side: please upload a new copy", dash)
        self.assertNotIn("Back Side: please upload", dash)
        page = client.get("/application/documents-step").get_data(as_text=True)
        back_block = page[page.index('data-document="national_id_back"'):page.index('data-document="kcse_certificate"')]
        self.assertNotIn('type="file"', back_block, "the accepted side cannot be re-uploaded after submission")
        client.upload("national_id_front", name="front-clear.pdf")
        new_front = doc(row["id"], "national_id_front")
        self.assertEqual((new_front["status"], new_front["original_name"]), ("Pending Review", "front-clear.pdf"))
        self.assertEqual(doc(row["id"], "national_id_back")["status"], "Verified", "back side untouched")
        html = admin.get(f"/admin/applications/{row['id']}").get_data(as_text=True)
        self.assertIn("National Identity Card — Front Side", html)
        self.assertIn("National Identity Card — Back Side", html)
        self.assertIn("Earlier uploads (1)", html)
        self.assertIn("Photo is blurred", html)
        hist = _one("SELECT id FROM application_document_history WHERE application_id=?", (row["id"],))[0]
        self.assertEqual(admin.get(f"/admin/applications/{row['id']}/document-history/{hist}?view=1").status_code, 200)

    def test_missing_side_can_be_added_after_submission(self):
        """Applications submitted with the earlier single national ID: the applicant can add the missing sides."""
        client, email, row = submitted()
        conn = _db()
        conn.execute("DELETE FROM application_documents WHERE application_id=? AND document_key='national_id_back'", (row["id"],))
        conn.commit(); conn.close()
        self.assertIn("Add your National Identity Card — Back Side", client.get("/dashboard").get_data(as_text=True))
        self.assertEqual(client.upload("national_id_back").status_code, 302)
        self.assertEqual(doc(row["id"], "national_id_back")["status"], "Pending Review")
        client.upload("kcse_certificate", name="other-copy.pdf")
        self.assertNotEqual(doc(row["id"], "kcse_certificate")["original_name"], "other-copy.pdf",
                            "documents that are not rejected or missing cannot be changed after submission")


class ReviewQueueTests(unittest.TestCase):
    def setUp(self):
        self.admin = make_admin("Admin")

    def test_queue_opens_next_item_after_each_decision_until_empty(self):
        submitted(); submitted(); submitted()
        expected = pending_ids("national_id_back")
        self.assertGreaterEqual(len(expected), 3)
        html = self.admin.get("/admin/review/id_back?start=1").get_data(as_text=True)
        self.assertIn(f"Reviewing 1 of {len(expected)}", html)
        seen = []
        for n, doc_id in enumerate(expected, start=1):
            self.assertEqual(shown_item(html), doc_id, "oldest pending item first, none skipped")
            row = _one("SELECT * FROM application_documents WHERE id=?", (doc_id,))
            app_row = _one("SELECT reference FROM student_applications WHERE id=?", (row["application_id"],))
            self.assertIn(app_row["reference"], html)
            self.assertIn("National Identity Card — Back Side", html)
            self.assertIn(f"Reviewing {n} of {len(expected)}", html)
            r = self.admin.post("/admin/review/id_back", {"item_id": str(doc_id), "decision": "accept"})
            self.assertEqual(r.status_code, 302, "saved, then the next item opens")
            self.assertEqual(_one("SELECT status FROM application_documents WHERE id=?", (doc_id,))[0], "Verified")
            seen.append(doc_id)
            html = self.admin.get(r.headers["Location"]).get_data(as_text=True)
        self.assertEqual(seen, expected)
        self.assertIn("All items in this review queue have been processed.", html)
        self.assertIn('href="/admin/dashboard"', html)
        reviewed = _one("SELECT reviewed_by_user_id, reviewed_at FROM application_documents WHERE id=?", (expected[0],))
        self.assertTrue(reviewed[0] and reviewed[1], "administrator and time recorded")
        self.assertTrue(_one("SELECT 1 FROM admin_audit_log WHERE action='document_reviewed'"))

    def test_reject_requires_reason_keeps_input_and_notifies(self):
        client, email, row = submitted()
        front = doc(row["id"], "national_id_front")
        r = self.admin.post("/admin/review/id_front", {"item_id": str(front["id"]), "decision": "reject", "reason": ""})
        self.assertEqual(r.status_code, 400)
        self.assertIn("Enter the reason for rejecting this document.", r.get_data(as_text=True))
        self.assertEqual(doc(row["id"], "national_id_front")["status"], "Pending Review", "nothing saved without a reason")
        r = self.admin.post("/admin/review/id_front", {"item_id": str(front["id"]), "decision": "reject",
                                                      "reason": "Edges cut off"})
        self.assertEqual(r.status_code, 302)
        saved = doc(row["id"], "national_id_front")
        self.assertEqual((saved["status"], saved["rejection_reason"]), ("Rejected", "Edges cut off"))
        self.assertIn("Edges cut off", client.get("/dashboard").get_data(as_text=True))

    def test_duplicate_or_stale_decisions_are_ignored(self):
        _c, _e, row = submitted()
        front = doc(row["id"], "national_id_front")
        other = make_admin("Admin")
        other.post("/admin/review/id_front", {"item_id": str(front["id"]), "decision": "reject", "reason": "Blurred"})
        r = self.admin.post("/admin/review/id_front", {"item_id": str(front["id"]), "decision": "accept"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(doc(row["id"], "national_id_front")["status"], "Rejected", "a decided item is never decided again")
        follow = self.admin.get(r.headers["Location"])
        self.assertIn("already reviewed", follow.get_data(as_text=True))

    def test_leave_for_later_moves_on_without_a_decision(self):
        submitted(); submitted()
        expected = pending_ids("national_id_front")
        html = self.admin.get("/admin/review/id_front?start=1").get_data(as_text=True)
        first = shown_item(html)
        self.admin.post("/admin/review/id_front", {"item_id": str(first), "decision": "later"})
        html = self.admin.get("/admin/review/id_front").get_data(as_text=True)
        self.assertNotEqual(shown_item(html), first)
        self.assertEqual(_one("SELECT status FROM application_documents WHERE id=?", (first,))[0], "Pending Review")
        self.assertIn(first, pending_ids("national_id_front"), "left items stay pending")
        self.assertEqual(len(expected), len(pending_ids("national_id_front")))

    def test_document_preview_and_zoom_controls(self):
        _c, _e, row = submitted()
        front = doc(row["id"], "national_id_front")
        html = self.admin.get(f"/admin/review/id_front?item={front['id']}").get_data(as_text=True)
        self.assertIn(f"/admin/applications/{row['id']}/documents/{front['id']}?view=1", html)
        self.assertIn("<iframe", html)  # PDF preview
        r = self.admin.get(f"/admin/applications/{row['id']}/documents/{front['id']}?view=1")
        self.assertTrue(r.headers["Content-Disposition"].startswith("inline"))
        conn = _db()
        conn.execute("UPDATE application_documents SET mime_type='image/png' WHERE id=?", (front["id"],))
        conn.commit(); conn.close()
        html = self.admin.get(f"/admin/review/id_front?item={front['id']}").get_data(as_text=True)
        self.assertIn('id="docImage"', html)
        self.assertIn('data-zoom="1"', html)

    def test_personal_funding_and_admission_queues(self):
        client, email, row = submitted("both")
        a = self.admin
        r = a.post("/admin/review/personal", {"item_id": str(row["id"]), "decision": "reject", "reason": "Date of birth differs from ID"})
        self.assertEqual(application(email)["verification_status"], "Issues Found")
        self.assertIn("Date of birth differs from ID", client.get("/dashboard").get_data(as_text=True))
        conn = _db(); conn.execute("UPDATE student_applications SET verification_status='In Progress' WHERE id=?", (row["id"],)); conn.commit(); conn.close()
        a.post("/admin/review/personal", {"item_id": str(row["id"]), "decision": "accept"})
        self.assertEqual(application(email)["verification_status"], "Verified")
        html = a.get(f"/admin/review/funding?item={row['id']}").get_data(as_text=True)
        self.assertIn('value="150000.00"', html, "requested amount pre-filled")
        r = a.post("/admin/review/funding", {"item_id": str(row["id"]), "decision": "accept", "approved_amount": "200000",
                                             "approved_currency": "KES", "note": "Meets criteria"})
        self.assertEqual(r.status_code, 400)
        self.assertNotEqual(application(email)["funding_status"], "Approved", "never more than requested")
        a.post("/admin/review/funding", {"item_id": str(row["id"]), "decision": "accept", "approved_amount": "120000",
                                         "approved_currency": "KES", "note": "Meets criteria"})
        rec = application(email)
        self.assertEqual((rec["funding_status"], rec["funding_approved_cents"]), ("Approved", 12000000))
        a.post("/admin/review/admission", {"item_id": str(row["id"]), "decision": "accept"})
        self.assertEqual(application(email)["admission_status"], "Preparing University Application",
                         "v17: accepting for processing does not mean it was sent")
        tpw.record_submission(a, row["id"])
        decisions = a.get("/admin/admission-decisions").get_data(as_text=True)
        self.assertIn(row["reference"], decisions)
        self.assertIn("Record decision", decisions)

    def test_decline_funding_and_request_admission_information(self):
        client, email, row = submitted("both")
        a = self.admin
        a.post("/admin/review/personal", {"item_id": str(row["id"]), "decision": "accept"})
        a.post("/admin/review/funding", {"item_id": str(row["id"]), "decision": "reject", "reason": "Outside eligibility"})
        self.assertEqual(application(email)["funding_status"], "Declined")
        a.post("/admin/review/admission", {"item_id": str(row["id"]), "decision": "reject", "reason": "Upload transcript"})
        rec = application(email)
        self.assertEqual((rec["admission_status"], rec["status"]), ("Additional Information Required", "Additional Information Required"))

    def test_queue_permissions_and_chooser(self):
        self.assertEqual(make_admin("Support").get("/admin/review/id_front").status_code, 403)
        self.assertEqual(make_admin("Support").post("/admin/review/id_front", {"item_id": "1", "decision": "accept"}).status_code, 403)
        self.assertEqual(Client().get("/admin/review/id_front").status_code, 302)
        self.assertEqual(self.admin.get("/admin/review/unknown").status_code, 404)
        submitted()
        html = self.admin.get("/admin/review").get_data(as_text=True)
        for key in ("personal", "id_front", "id_back", "documents", "funding", "admission"):
            self.assertIn(f'data-queue="{key}"', html)
        count = len(pending_ids("national_id_front"))
        block = html[html.index('data-queue="id_front"'):html.index('data-queue="id_back"')]
        self.assertIn(f"{count} pending", block)


class ApplicantDashboardTests(unittest.TestCase):
    def test_simple_status_and_next_action(self):
        client, _e, _r = register_student()
        html = client.get("/dashboard").get_data(as_text=True)
        self.assertIn(">Account Created<", html)
        self.assertIn("What would you like to apply for?", html)  # v15: the three options
        start(client, "funding")
        self.assertIn(">Application In Progress<", client.get("/dashboard").get_data(as_text=True))
        client, email, row = submitted()
        html = client.get("/dashboard").get_data(as_text=True)
        self.assertIn(">Application Submitted<", html)
        self.assertIn("Education Funding", html)
        self.assertIn("Nothing to do right now", html)

    def test_admin_dashboard_has_documents_card_and_queue_tasks(self):
        submitted()
        admin = make_admin("Super Admin")
        html = admin.get("/admin/dashboard").get_data(as_text=True)
        self.assertIn("Documents Awaiting Review", html)
        self.assertIn('href="/admin/review/id_front?start=1"', html)
        self.assertIn("National ID front sides to review", html)


if __name__ == "__main__":
    unittest.main()
