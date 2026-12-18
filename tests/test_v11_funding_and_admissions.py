"""v11 tests: provider contributions, chronological fund allocation, disbursements, and University
Admissions with admission documents.

Shares the temporary database and helpers of test_platform_workflows (production data is never
touched). Applications in allocation tests are moved into their own closed test cycle so that a
cycle-restricted pool serves only them, because the shared database holds many approved applications.
"""
import io
import re
import unittest

from pypdf import PdfReader

import test_platform_workflows as tpw
from test_platform_workflows import (Client, _db, _one, _pdf_bytes, allocate, application, complete, confirm_payment,
                                     contribute, isolated_cycle, make_admin, make_pool, register_student, start, submit,
                                     verify_and_approve)
import allocation as allocation_lib
import funding


def funding_app(slug="funding"):
    client, email, _ = register_student()
    start(client, slug)
    complete(client, slug)
    submit(client)
    return client, email, application(email)["id"]


def allocated(app_id):
    return _one("SELECT COALESCE(SUM(amount_cents),0) FROM funding_allocations WHERE application_id=? AND status='Allocated'",
                (app_id,))[0]


def set_submitted(app_id, when):
    conn = _db()
    conn.execute("UPDATE student_applications SET submitted_at=? WHERE id=?", (when, app_id))
    conn.commit()
    conn.close()


def pdf_text(data):
    return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)


class ContributionTests(unittest.TestCase):
    def setUp(self):
        self.maker, self.checker = make_admin("Admin"), make_admin("Admin")
        # v14: verified money is allocated automatically, so balance tests use a cycle pool with no applicants.
        self.pool = make_pool(self.maker, cycle_id=isolated_cycle([]))

    def test_record_contribution_with_evidence_and_details(self):
        ref = tpw._unique("PROV-REF-")
        r = self.maker.post("/admin/contributions", {
            "action": "create", "organization_id": str(tpw.provider_id()), "contribution_reference": ref,
            "amount": "125000.50", "currency": "KES", "status": "Received", "received_date": "2026-11-01",
            "receipt_reference": "BANK-TRF-1", "pool_id": str(self.pool), "notes": "First tranche",
            "evidence": (io.BytesIO(_pdf_bytes()), "receipt.pdf")})
        self.assertEqual(r.status_code, 302)
        c = _one("SELECT * FROM provider_contributions WHERE contribution_reference=?", (ref,))
        self.assertEqual((c["amount_cents"], c["currency"], c["receipt_reference"], c["verification_status"]),
                         (12500050, "KES", "BANK-TRF-1", "Unverified"))
        self.assertTrue(c["evidence_stored_name"] and c["recorded_by_user_id"])
        page = self.maker.get("/admin/contributions").get_data(as_text=True)
        self.assertIn("Record Contribution", page)  # v12 name
        self.assertIn(ref, page)
        self.assertEqual(self.maker.get(f"/admin/finance-evidence/contribution/{c['id']}").status_code, 200)
        self.assertNotIn("/static/", page.split(ref)[1][:400], "evidence is private")

    def test_duplicate_reference_rejected(self):
        ref = tpw._unique("DUP-")
        first, _ = contribute(self.maker, self.pool, "1000", reference=ref)
        contribute(self.maker, self.pool, "2000", reference=ref.lower())
        self.assertEqual(_one("SELECT COUNT(*) FROM provider_contributions WHERE lower(contribution_reference)=lower(?)", (ref,))[0], 1)

    def test_unverified_money_excluded_and_maker_cannot_verify(self):
        cid, _ = contribute(self.maker, self.pool, "50000")
        balance = lambda: funding.pool_balance(_db(), self.pool)["available"]
        self.assertEqual(balance(), 0, "received but unverified money is not available")
        self.maker.post("/admin/contributions", {"action": "verify", "contribution_id": str(cid)})
        self.assertEqual(balance(), 0, "the administrator who recorded it cannot verify it")
        self.checker.post("/admin/contributions", {"action": "verify", "contribution_id": str(cid)})
        self.assertEqual(balance(), 5000000)
        pledged, _ = contribute(self.maker, self.pool, "90000", checker=self.checker, received=False)
        self.assertEqual(balance(), 5000000, "pledges never count")
        self.checker.post("/admin/contributions", {"action": "cancel", "contribution_id": str(cid), "reason": "x"})
        self.assertEqual(_one("SELECT status FROM provider_contributions WHERE id=?", (cid,))[0], "Received",
                         "verified contributions are never cancelled or edited")

    def test_adjustments_need_second_admin_and_never_make_balance_negative(self):
        cid, _ = contribute(self.maker, self.pool, "10000", checker=self.checker)
        self.maker.post("/admin/contributions", {"action": "adjust", "contribution_id": str(cid), "direction": "decrease",
                                                 "amount": "20000", "reason": "Bank returned part"})
        adj = _one("SELECT * FROM contribution_adjustments WHERE contribution_id=?", (cid,))
        self.maker.post("/admin/contributions", {"action": "adjust_approve", "adjustment_id": str(adj["id"])})
        self.assertEqual(_one("SELECT status FROM contribution_adjustments WHERE id=?", (adj["id"],))[0], "Pending")
        self.checker.post("/admin/contributions", {"action": "adjust_approve", "adjustment_id": str(adj["id"])})
        self.assertEqual(_one("SELECT status FROM contribution_adjustments WHERE id=?", (adj["id"],))[0], "Pending",
                         "a reduction larger than the balance is refused")
        self.assertEqual(funding.pool_balance(_db(), self.pool)["available"], 1000000)
        self.maker.post("/admin/contributions", {"action": "adjust", "contribution_id": str(cid), "direction": "decrease",
                                                 "amount": "2500", "reason": "Bank charge"})
        adj2 = _one("SELECT id FROM contribution_adjustments WHERE contribution_id=? ORDER BY id DESC", (cid,))[0]
        self.checker.post("/admin/contributions", {"action": "adjust_approve", "adjustment_id": str(adj2)})
        self.assertEqual(funding.pool_balance(_db(), self.pool)["available"], 750000)
        self.assertEqual(_one("SELECT amount_cents FROM provider_contributions WHERE id=?", (cid,))[0], 1000000,
                         "the original record is never overwritten")

    def test_totals_by_provider_and_cycle(self):
        cycle = isolated_cycle([])
        pool = make_pool(self.maker, cycle_id=cycle)
        contribute(self.maker, pool, "33333", checker=self.checker)
        page = self.maker.get("/admin/contributions").get_data(as_text=True)
        self.assertIn("Totals by provider and cycle", page)  # v12 name
        name = _one("SELECT name FROM application_cycles WHERE id=?", (cycle,))[0]
        self.assertRegex(page, re.escape(name) + r"</td><td class=\"text-end fw-semibold\">KES 33,333.00")


class AllocationTests(unittest.TestCase):
    def setUp(self):
        self.maker, self.checker = make_admin("Admin"), make_admin("Admin")

    def _approved(self, n, amounts):
        ids = []
        for amount in amounts[:n]:
            _c, _e, app_id = funding_app()
            verify_and_approve(self.maker, app_id, amount=amount)
            ids.append(app_id)
        return ids

    def test_chronological_order_with_tie_break_and_approved_only(self):
        a, b, c = self._approved(3, ["10000", "10000", "10000"])
        _cl, _em, unapproved = funding_app()
        cycle = isolated_cycle([a, b, c, unapproved])
        set_submitted(a, "2026-10-05 09:00:00")
        set_submitted(b, "2026-10-03 09:00:00")
        set_submitted(c, "2026-10-03 09:00:00")  # same time as b: lower id first
        set_submitted(unapproved, "2026-10-01 09:00:00")
        pool = make_pool(self.maker, cycle_id=cycle)
        conn = _db()
        conn.row_factory = __import__("sqlite3").Row
        preview = allocation_lib.preview(conn, conn.execute("SELECT * FROM funding_pools WHERE id=?", (pool,)).fetchone())
        conn.close()
        self.assertEqual([l["application_id"] for l in preview["lines"]], [b, c, a], "submission order, then id")
        self.assertNotIn(unapproved, [l["application_id"] for l in preview["lines"]], "only approved applications queue")
        contribute(self.maker, pool, "15000", checker=self.checker)  # v14: allocated automatically on verification
        self.assertEqual((allocated(b), allocated(c), allocated(a)), (1000000, 500000, 0))
        self.assertEqual(allocated(unapproved), 0)
        html = self.maker.get(f"/admin/funding?cycle={cycle}").get_data(as_text=True)
        self.assertIn("Funding Management", html)  # v14 name
        self.assertLess(html.index(application_ref(c)), html.index(application_ref(a)))

    def test_partial_disabled_keeps_order_and_waiting_applicants_continue_later(self):
        a, b, c = self._approved(3, ["60000", "60000", "30000"])
        cycle = isolated_cycle([a, b, c])
        pool = make_pool(self.maker, cycle_id=cycle, allow_partial=False)
        contribute(self.maker, pool, "100000", checker=self.checker)
        allocate(self.maker, self.checker, pool)
        self.assertEqual((allocated(a), allocated(b), allocated(c)), (6000000, 0, 0),
                         "with partial allocation off, B waits and C is not funded ahead of B")
        # A second contribution: allocation continues from the queue without duplicating A.
        self.assertEqual(funding.pool_balance(_db(), pool)["available"], 4000000, "the unallocated balance stays in the pool")
        contribute(self.maker, pool, "50000", checker=self.checker)
        allocate(self.maker, self.checker, pool)
        self.assertEqual((allocated(a), allocated(b), allocated(c)), (6000000, 6000000, 3000000))
        self.assertEqual(funding.pool_balance(_db(), pool)["available"], 0, "never negative")
        self.assertIsNone(allocate(self.maker, self.checker, pool), "nothing left to allocate")
        self.assertEqual(_one("SELECT COUNT(*) FROM funding_allocations WHERE application_id=?", (a,))[0], 1, "no duplicates")

    def test_partial_enabled_and_top_up_never_exceeds_approved(self):
        a, b = self._approved(2, ["60000", "60000"])
        pool = make_pool(self.maker, cycle_id=isolated_cycle([a, b]))
        contribute(self.maker, pool, "100000", checker=self.checker)
        allocate(self.maker, self.checker, pool)
        self.assertEqual((allocated(a), allocated(b)), (6000000, 4000000))
        contribute(self.maker, pool, "100000", checker=self.checker)
        allocate(self.maker, self.checker, pool)
        self.assertEqual((allocated(a), allocated(b)), (6000000, 6000000), "never more than the approved amount")
        self.assertEqual(funding.pool_balance(_db(), pool)["available"], 8000000)

    def test_approved_amount_cannot_exceed_request(self):
        _c, email, app_id = funding_app()
        verify_and_approve(self.maker, app_id, amount="150000.01")
        self.assertNotEqual(application(email)["funding_status"], "Approved")
        verify_and_approve(self.maker, app_id, amount="150000")
        self.assertEqual((application(email)["funding_status"], application(email)["funding_approved_cents"]), ("Approved", 15000000))

    def test_automatic_allocation_on_verification_and_earlier_two_person_batches(self):
        """v14: verified money is allocated automatically and only once. Batches prepared before v14 still
        need a different administrator and are refused when the figures changed."""
        (a,) = self._approved(1, ["20000"])
        pool = make_pool(self.maker, cycle_id=isolated_cycle([a]))
        cid, _ = contribute(self.maker, pool, "10000")
        self.assertEqual(allocated(a), 0, "nothing is allocated before a second administrator verifies the money")
        self.checker.post("/admin/contributions", {"action": "verify", "contribution_id": str(cid)})
        self.assertEqual(allocated(a), 1000000, "allocated automatically once verified")
        auto = _one("SELECT * FROM allocation_batches WHERE pool_id=? ORDER BY id DESC", (pool,))
        self.assertEqual(auto["status"], "Approved")
        self.assertTrue(auto["note"].startswith("Automatic allocation"))
        self.assertTrue(_one("SELECT 1 FROM admin_audit_log WHERE action='allocation_automatic'"))
        self.assertIsNone(allocate(self.maker, self.checker, pool), "running again allocates nothing twice")
        self.assertEqual(_one("SELECT COUNT(*) FROM funding_allocations WHERE application_id=?", (a,))[0], 1)
        # An earlier (pre-v14) prepared batch: kept, blocks automatic runs for that pool until decided.
        conn = _db()
        batch = conn.execute("""INSERT INTO allocation_batches(pool_id, available_cents, total_cents, allow_partial, prepared_by_user_id)
                                VALUES(?, 0, 0, 1, (SELECT id FROM users WHERE role='admin' ORDER BY id DESC LIMIT 1))""", (pool,)).lastrowid
        conn.commit(); conn.close()
        contribute(self.maker, pool, "5000", checker=self.checker)
        self.assertEqual(allocated(a), 1000000, "automatic run waits for the earlier batch")
        self.checker.post("/admin/funding/allocate", {"action": "approve", "batch_id": str(batch)})
        self.assertEqual(_one("SELECT status FROM allocation_batches WHERE id=?", (batch,))[0], "Prepared",
                         "the administrator who prepared it cannot approve it")
        self.maker.post("/admin/funding/allocate", {"action": "approve", "batch_id": str(batch)})
        self.assertEqual(_one("SELECT status FROM allocation_batches WHERE id=?", (batch,))[0], "Out of date")
        allocate(self.maker, self.checker, pool)
        self.assertEqual(allocated(a), 1500000)
        self.assertEqual(funding.pool_balance(_db(), pool)["available"], 0)

    def test_permissions(self):
        for role in ("Reviewer", "Support"):
            who = make_admin(role)
            for url in ("/admin/funding", "/admin/funding/allocate", "/admin/funding/disbursements", "/admin/contributions"):
                self.assertEqual(who.get(url).status_code, 403, (role, url))
        self.assertIn("/admin/login", Client().get("/admin/funding").headers["Location"])


def application_ref(app_id):
    return _one("SELECT reference FROM student_applications WHERE id=?", (app_id,))[0]


class DisbursementFlowTests(unittest.TestCase):
    def setUp(self):
        self.maker, self.checker = make_admin("Admin"), make_admin("Admin")
        self.client, self.email, self.app_id = funding_app()
        verify_and_approve(self.maker, self.app_id, amount="50000")
        self.pool = make_pool(self.maker, cycle_id=isolated_cycle([self.app_id]))
        contribute(self.maker, self.pool, "50000", checker=self.checker)
        allocate(self.maker, self.checker, self.pool)
        self.post = lambda who, data: who.post(f"/admin/applications/{self.app_id}", data)
        self.post(self.maker, {"action": "bank_verify", "holder_checked": "yes"})

    def _create(self, amount):
        self.post(self.maker, {"action": "disburse_create", "amount": amount, "currency": "KES", "authorized": "yes"})
        return _one("SELECT * FROM application_disbursements WHERE application_id=? ORDER BY id DESC", (self.app_id,))

    def test_successful_failed_and_reversed_payments_and_duplicates(self):
        page = self.maker.get("/admin/funding/disbursements?show=awaiting").get_data(as_text=True)
        self.assertIn(application_ref(self.app_id), page)
        self.assertIn("8901", page, "masked destination is shown")
        self.assertNotIn("012345678901", page, "the full account number is never shown")
        self.post(self.maker, {"action": "disburse_create", "amount": "50000.01", "currency": "KES", "authorized": "yes"})
        self.assertIsNone(_one("SELECT 1 FROM application_disbursements WHERE application_id=?", (self.app_id,)), "over the allocation")
        d = self._create("30000")
        self._create("10000")
        self.assertEqual(_one("SELECT COUNT(*) FROM application_disbursements WHERE application_id=?", (self.app_id,))[0], 1,
                         "only one payment in progress at a time")
        self.post(self.checker, {"action": "disburse_approve", "disbursement_id": str(d["id"])})
        self.post(self.maker, {"action": "disburse_outcome", "disbursement_id": str(d["id"]), "outcome": "Failed",
                               "reason": "Account name mismatch"})
        d = _one("SELECT * FROM application_disbursements WHERE id=?", (d["id"],))
        self.assertEqual((d["status"], d["payment_outcome"]), ("Cancelled", "Failed"))
        d2 = self._create("50000")
        self.post(self.checker, {"action": "disburse_approve", "disbursement_id": str(d2["id"])})
        confirm_payment(self.maker, self.app_id, d2["id"], "PAY-1", "50000")
        self.assertEqual(_one("SELECT status FROM application_disbursements WHERE id=?", (d2["id"],))[0], "Disbursed")
        self.assertEqual(application(self.email)["funding_status"], "Disbursed")
        self._create("1")
        self.assertEqual(_one("SELECT COUNT(*) FROM application_disbursements WHERE application_id=?", (self.app_id,))[0], 2,
                         "nothing is left to pay: no duplicate payment")
        dash = self.client.get("/dashboard").get_data(as_text=True)
        self.assertIn("Education Funding", dash)
        self.assertIn("Fully Disbursed", dash)
        self.post(self.maker, {"action": "disburse_outcome", "disbursement_id": str(d2["id"]), "outcome": "Reversed",
                               "reason": "Returned by receiving bank"})
        self.assertEqual(_one("SELECT payment_outcome FROM application_disbursements WHERE id=?", (d2["id"],))[0], "Reversed")
        self.assertEqual(allocation_lib.application_money(_db(), self.app_id)["disbursed"], 0)
        hist = [r[0] for r in _db().execute("SELECT h.action FROM disbursement_history h WHERE h.disbursement_id=? ORDER BY h.id", (d2["id"],))]
        self.assertEqual(hist, ["created", "approved", "completed", "reversed"])
        d3 = self._create("50000")
        self.post(self.checker, {"action": "disburse_approve", "disbursement_id": str(d3["id"])})
        confirm_payment(self.maker, self.app_id, d3["id"], "PAY-1", "50000")
        self.assertEqual(_one("SELECT status FROM application_disbursements WHERE id=?", (d3["id"],))[0], "Disbursement Pending",
                         "a payment reference can be recorded only once")

    def test_applicant_sees_only_own_funding(self):
        dash = self.client.get("/dashboard").get_data(as_text=True)
        self.assertIn("Education Funding", dash)
        self.assertIn("KES 50,000.00", dash)
        self.assertIn("Awaiting Disbursement", dash)  # v14 wording: allocated in full, details verified, not yet paid
        other, _e, _r = register_student()
        self.assertNotIn(application_ref(self.app_id), other.get("/dashboard").get_data(as_text=True))


class AdmissionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client, cls.email, cls.app_id = funding_app("admission")
        cls.ref = application_ref(cls.app_id)
        cls.maker, cls.issuer = make_admin("Super Admin"), make_admin("Super Admin")
        # v14: University Admissions lists verified applicants, and letters use verified information only.
        cls.maker.post(f"/admin/applications/{cls.app_id}", {"action": "verification_status", "component_status": "Verified"})

    def detail(self, who, data):
        return who.post(f"/admin/admissions/{self.app_id}", data)

    def latest_doc(self):
        return _one("SELECT * FROM admission_documents WHERE application_id=? ORDER BY id DESC", (self.app_id,))

    def test_1_list_filters_and_review_page(self):
        _c, _e, funding_only = funding_app("funding")
        html = self.maker.get("/admin/admissions").get_data(as_text=True)
        self.assertIn(self.ref, html)
        self.assertNotIn(application_ref(funding_only), html, "funding-only applications are not admissions")
        self.assertIn("University of Oxford", html)
        self.assertIn(self.ref, self.maker.get(f"/admin/admissions?q={self.ref}").get_data(as_text=True))
        self.assertNotIn(self.ref, self.maker.get("/admin/admissions?status=Accepted+by+University").get_data(as_text=True))
        self.assertIn(self.ref, self.maker.get("/admin/admissions?programme=computer").get_data(as_text=True))
        page = self.maker.get(f"/admin/admissions/{self.app_id}").get_data(as_text=True)
        for text in ("Personal Information", "Academic Background", "Alliance Girls High School", "BSc Computer Science",
                     "Uploaded documents", "Record the university"):
            self.assertIn(text, page)
        self.assertEqual(make_admin("Support").post(f"/admin/admissions/{self.app_id}", {
            "action": "processing_status", "component_status": "Under Review"}).status_code, 403)

    def test_2_processing_and_university_decision(self):
        self.detail(self.maker, {"action": "processing_status", "component_status": "Submitted to University"})
        self.assertEqual(application(self.email)["admission_status"], "Submitted", "v17: only a recorded submission sets this")
        tpw.record_submission(self.maker, self.app_id)
        self.assertEqual(application(self.email)["admission_status"], "Submitted to University")
        self.detail(self.maker, {"action": "decision", "decision": "Accepted by University", "decision_date": "2026-11-10"})
        self.assertEqual(application(self.email)["admission_status"], "Submitted to University", "needs the university's reference")
        self.detail(self.maker, {"action": "decision", "decision": "Accepted by University", "decision_date": "2099-01-01",
                                 "university_reference": "OX/1"})
        self.assertEqual(application(self.email)["admission_status"], "Submitted to University", "no future decision dates")
        self.detail(self.maker, {"action": "decision", "decision": "Accepted by University", "decision_date": "2026-11-10",
                                 "letter_checked": "yes", "university_reference": "OX/ADM/2027/77", "conditions": "Original certificates on arrival",
                                 "evidence": (io.BytesIO(_pdf_bytes()), "oxford-offer.pdf")})
        self.assertEqual(application(self.email)["admission_status"], "Accepted by University")
        self.assertIn("Admission Letter Received", self.client.get("/my-admission").get_data(as_text=True))

    def test_3_status_notice_draft_issue_download_and_verify(self):
        self.detail(self.maker, {"action": "prepare_document", "document_type": "Authorized University Admission Letter"})
        self.assertIsNone(self.latest_doc(), "no official letter without the university's written authorization")
        self.detail(self.maker, {"action": "prepare_document", "document_type": "Admission Status Notice"})
        doc = self.latest_doc()
        self.assertEqual((doc["status"], doc["document_type"]), ("Draft", "Admission Status Notice"))
        pdf = self.maker.get(f"/admin/admission-documents/{doc['id']}.pdf").data
        self.assertTrue(pdf.startswith(b"%PDF"))
        text = pdf_text(pdf)
        self.assertIn("NOT an admission letter", text)
        self.assertIn(doc["verification_code"], text)
        self.assertIn("DRAFT", text)
        # Drafts are never available to the applicant.
        self.assertEqual(self.client.get(f"/my-admission/documents/{doc['id']}.pdf").status_code, 404)
        self.assertNotIn(doc["reference"], self.client.get("/my-admission").get_data(as_text=True))
        self.assertNotIn("Valid document", Client().get(f"/verify-document?code={doc['verification_code']}").get_data(as_text=True))
        # Maker-checker: the preparer cannot issue.
        self.detail(self.maker, {"action": "issue_document", "document_id": str(doc["id"]), "reviewed": "yes"})
        self.assertEqual(self.latest_doc()["status"], "Draft")
        self.assertEqual(make_admin("Reviewer").post(f"/admin/admissions/{self.app_id}", {
            "action": "issue_document", "document_id": str(doc["id"]), "reviewed": "yes"}).status_code, 403)
        self.detail(self.issuer, {"action": "issue_document", "document_id": str(doc["id"])})
        self.assertEqual(self.latest_doc()["status"], "Draft", "the reviewer must confirm the review")
        self.detail(self.issuer, {"action": "issue_document", "document_id": str(doc["id"]), "reviewed": "yes"})
        self.assertEqual(self.latest_doc()["status"], "Issued")
        r = self.client.get(f"/my-admission/documents/{doc['id']}.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("DRAFT", pdf_text(r.data))
        other, _e, _r = register_student()
        self.assertEqual(other.get(f"/my-admission/documents/{doc['id']}.pdf").status_code, 404, "own documents only")
        verify = Client().get(f"/verify-document?code={doc['verification_code']}").get_data(as_text=True)
        self.assertIn("Valid document", verify)
        self.assertNotIn(self.email, verify)

    def test_4_correction_supersedes_and_revocation(self):
        original = self.latest_doc()
        self.detail(self.maker, {"action": "prepare_document", "supersedes_id": str(original["id"]),
                                 "document_type": original["document_type"], "reason": "Programme name corrected"})
        correction = self.latest_doc()
        self.assertEqual((correction["version"], correction["supersedes_id"]), (original["version"] + 1, original["id"]))
        self.detail(self.issuer, {"action": "issue_document", "document_id": str(correction["id"]), "reviewed": "yes"})
        self.assertEqual(_one("SELECT status FROM admission_documents WHERE id=?", (original["id"],))[0], "Superseded",
                         "the original is kept and marked superseded")
        self.assertIn("replaced", Client().get(f"/verify-document?code={original['verification_code']}").get_data(as_text=True))
        self.detail(self.issuer, {"action": "revoke_document", "document_id": str(correction["id"]), "reason": "Issued in error"})
        self.assertEqual(self.latest_doc()["status"], "Revoked")
        self.assertIn("revoked", Client().get(f"/verify-document?code={correction['verification_code']}").get_data(as_text=True))
        self.assertEqual(self.client.get(f"/my-admission/documents/{correction['id']}.pdf").status_code, 404)
        self.assertEqual(_one("SELECT COUNT(*) FROM admission_documents WHERE application_id=?", (self.app_id,))[0], 2)
        actions = [r[0] for r in _db().execute("""SELECT h.action FROM admission_document_history h JOIN admission_documents d
                                                  ON d.id=h.document_id WHERE d.application_id=? ORDER BY h.id""", (self.app_id,))]
        self.assertEqual(actions, ["prepared", "issued", "prepared", "superseded", "issued", "revoked"])

    def test_5_template_authorization_and_official_letter(self):
        uni = _one("SELECT university_id FROM student_applications WHERE id=?", (self.app_id,))[0]
        url = f"/admin/admission-templates/{uni}"
        png = io.BytesIO()
        from PIL import Image
        Image.new("RGB", (20, 20), "navy").save(png, "PNG")
        self.maker.post(url, {"authorization_status": "Not authorized", "signatory_name": "Dr Jane Registrar",
                              "logo": (io.BytesIO(png.getvalue()), "logo.png")})
        self.assertIsNone(_one("SELECT 1 FROM university_document_templates WHERE university_id=?", (uni,)),
                          "no logo or signature without written authorization")
        self.maker.post(url, {"authorization_status": "Authorized", "authorization_reference": "MOU-2026-04",
                              "authorization_date": "2026-09-01", "signatory_name": "Dr Jane Registrar"})
        self.assertIsNone(_one("SELECT 1 FROM university_document_templates WHERE university_id=?", (uni,)),
                          "authorization needs the signed evidence")
        self.assertEqual(make_admin("Manager").post(url, {"authorization_status": "Not authorized"}).status_code, 403)
        self.maker.post(url, {"authorization_status": "Authorized", "authorization_reference": "MOU-2026-04",
                              "authorization_date": "2026-09-01", "signatory_name": "Dr Jane Registrar",
                              "signatory_title": "Head of Admissions", "address": "Wellington Square, Oxford",
                              "wording": "{university} admits {student_name} to {programme}.",
                              "authorization_evidence": (io.BytesIO(_pdf_bytes()), "mou.pdf"),
                              "logo": (io.BytesIO(png.getvalue()), "logo.png")})
        template = _one("SELECT * FROM university_document_templates WHERE university_id=?", (uni,))
        self.assertEqual(template["authorization_status"], "Authorized")
        self.assertIn("Authorized", self.maker.get("/admin/admission-templates").get_data(as_text=True))
        self.detail(self.maker, {"action": "prepare_document", "document_type": "Authorized University Admission Letter"})
        doc = self.latest_doc()
        self.assertEqual(doc["document_type"], "Authorized University Admission Letter")
        self.assertEqual(doc["template_id"], template["id"], "the university's own template is used")
        text = pdf_text(self.maker.get(f"/admin/admission-documents/{doc['id']}.pdf").data)
        for expected in ("Dr Jane Registrar", "MOU-2026-04", "admits Amina Wanjiru to BSc Computer Science"):
            self.assertIn(expected, text)
        # Authorization withdrawn before issue: the official letter can no longer be issued.
        self.maker.post(url, {"authorization_status": "Withdrawn"})
        self.detail(self.issuer, {"action": "issue_document", "document_id": str(doc["id"]), "reviewed": "yes"})
        self.assertEqual(self.latest_doc()["status"], "Draft")
        self.detail(self.issuer, {"action": "reject_document", "document_id": str(doc["id"]), "reason": "Authorization withdrawn"})
        self.assertEqual(self.latest_doc()["status"], "Rejected")

    def test_6_rejected_university_decision_blocks_official_letter(self):
        _c, email, app_id = funding_app("admission")
        admin = make_admin()
        tpw.record_submission(admin, app_id)
        admin.post(f"/admin/admissions/{app_id}", {"action": "decision", "decision": "Rejected by University",
                                                   "decision_date": "2026-11-12", "university_reference": "OX/REJ/1"})
        admin.post(f"/admin/admissions/{app_id}", {"action": "prepare_document", "document_type": "Authorized University Admission Letter"})
        self.assertIsNone(_one("SELECT 1 FROM admission_documents WHERE application_id=?", (app_id,)),
                          "an admission letter is never produced without the university's acceptance")
        self.assertEqual(application(email)["admission_status"], "Rejected by University")


class RegressionTests(unittest.TestCase):
    def test_admin_pages_load(self):
        admin = make_admin()
        for url in ("/admin/dashboard", "/admin/applications", "/admin/funding", "/admin/funding?status=awaiting",
                    "/admin/funding/allocate", "/admin/funding/disbursements", "/admin/contributions", "/admin/funding-pools",
                    "/admin/allocations", "/admin/disbursements", "/admin/admissions", "/admin/admission-templates",
                    "/admin/application-cycles", "/admin/universities", "/admin/organizations", "/admin/reports"):
            self.assertEqual(admin.get(url).status_code, 200, url)

    def test_public_and_student_pages(self):
        self.assertEqual(Client().get("/verify-document").status_code, 200)
        self.assertIn("No issued document", Client().get("/verify-document?code=NOPE1234").get_data(as_text=True))
        self.assertIn("/login", Client().get("/my-admission").headers["Location"])
        client, _e, _r = register_student()
        self.assertEqual(client.get("/my-admission").status_code, 200)
        self.assertEqual(client.get("/admin/funding").status_code, 302)


if __name__ == "__main__":
    unittest.main()
