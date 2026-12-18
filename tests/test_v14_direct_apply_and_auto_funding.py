"""v14 tests: Apply goes straight to Step 1, one application with only the relevant steps, the short
applicant dashboard, one-click admission letters, and automatic funding allocation.

Uses the shared temporary database of test_platform_workflows (production data is never touched).
Allocation tests use pools restricted to their own closed test cycle so other tests' applicants
never take part.
"""
import io
import unittest

import test_platform_workflows as tpw
from test_platform_workflows import (ACADEMIC_SECONDARY, BANK, FUNDING, PERSONAL, Client, _db, _one, _pdf_bytes, application,
                                     complete, confirm_payment, contribute, isolated_cycle, make_admin, make_pool,
                                     provider_id, register_student, submit)
import funding


def steps_shown(client):
    html = client.get("/application/form?step=personal").get_data(as_text=True)
    nav = html[html.index('aria-label="Application steps"'):html.index("</nav>", html.index('aria-label="Application steps"'))]
    import re
    return re.findall(r'class="asb-stepper-label">([^<]+)<', nav)


def new_application(slug):
    """v15: started through the three workflows (University Admission and Both select a university first)."""
    client, email, _ = register_student()
    tpw.start(client, slug)
    return client, email


# v14 DirectApplyTests (one "Application Type" step) were replaced by the three v15 workflows:
# see tests/test_v15_three_pathways.py.


class AutomaticAllocationTests(unittest.TestCase):
    def setUp(self):
        self.maker, self.checker = make_admin("Admin"), make_admin("Admin")

    def _students(self, amounts):
        ids = []
        for amount in amounts:
            client, email = new_application("funding")
            complete(client, "funding")
            submit(client)
            app_id = application(email)["id"]
            tpw.verify_and_approve(self.maker, app_id, amount=amount)
            ids.append((app_id, client))
        cycle = isolated_cycle([i for i, _c in ids])
        for n, (app_id, _c) in enumerate(ids):
            conn = _db()
            conn.execute("UPDATE student_applications SET submitted_at=? WHERE id=?", (f"2026-10-0{n + 1} 09:00:00", app_id))
            conn.commit(); conn.close()
        return ids, cycle

    def _add_funding(self, pool, amount):
        """Add Available Funding from the Funding Management page, then a second administrator confirms it."""
        r = self.maker.post("/admin/contributions", {"action": "create", "next": "funding", "status": "Received",
                                                     "organization_id": str(provider_id()), "amount": amount, "currency": "KES",
                                                     "received_date": "2026-11-20", "pool_id": str(pool)})
        self.assertTrue(r.headers["Location"].endswith("/admin/funding"))
        cid = _one("SELECT id FROM provider_contributions WHERE pool_id=? ORDER BY id DESC", (pool,))[0]
        return cid

    def allocated(self, ids):
        return [_one("SELECT COALESCE(SUM(amount_cents),0) FROM funding_allocations WHERE application_id=? AND status='Allocated'",
                     (i,))[0] // 100 for i, _c in ids]

    def test_owner_example_partial_allowed(self):
        ids, cycle = self._students(["100000", "80000", "100000", "90000", "70000"])
        pool = make_pool(self.maker, cycle_id=cycle, allow_partial=True)
        cid = self._add_funding(pool, "300000")
        self.assertEqual(self.allocated(ids), [0, 0, 0, 0, 0], "only verified money is allocated")
        self.checker.post("/admin/contributions", {"action": "verify", "contribution_id": str(cid)})
        self.assertEqual(self.allocated(ids), [100000, 80000, 100000, 20000, 0])
        self.assertEqual(funding.pool_balance(_db(), pool)["available"], 0, "stops when the balance reaches zero")
        html = self.maker.get("/admin/funding").get_data(as_text=True)
        for label in ("Total funding received", "Total allocated", "Total disbursed", "Remaining available", "Approved, awaiting allocation"):
            self.assertIn(label, html)
        dash_d = ids[3][1].get("/dashboard").get_data(as_text=True)
        self.assertIn("Education Funding", dash_d)
        self.assertIn(">Partially Allocated<", dash_d)
        self.assertIn("KES 20,000.00", dash_d)
        dash_e = ids[4][1].get("/dashboard").get_data(as_text=True)
        self.assertIn(">Funding Approved — Awaiting Allocation<", dash_e, "not rejected because the money ran out")
        # More money continues from the next applicant; earlier allocations are never changed.
        before = _db().execute("SELECT id, amount_cents FROM funding_allocations WHERE application_id IN (%s) ORDER BY id"
                               % ",".join(str(i) for i, _c in ids)).fetchall()
        cid = self._add_funding(pool, "150000")
        self.checker.post("/admin/contributions", {"action": "verify", "contribution_id": str(cid)})
        self.assertEqual(self.allocated(ids), [100000, 80000, 100000, 90000, 70000])
        self.assertEqual(funding.pool_balance(_db(), pool)["available"] // 100, 10000)
        after = _db().execute("SELECT id, amount_cents FROM funding_allocations WHERE id IN (%s) ORDER BY id"
                              % ",".join(str(r[0]) for r in before)).fetchall()
        self.assertEqual([tuple(r) for r in before], [tuple(r) for r in after], "earlier allocations unchanged")

    def test_owner_example_partial_not_allowed(self):
        ids, cycle = self._students(["100000", "80000", "100000", "90000", "70000"])
        pool = make_pool(self.maker, cycle_id=cycle, allow_partial=False)
        cid = self._add_funding(pool, "300000")
        self.checker.post("/admin/contributions", {"action": "verify", "contribution_id": str(cid)})
        self.assertEqual(self.allocated(ids), [100000, 80000, 100000, 0, 0], "Student D waits; nobody jumps the queue")
        self.assertEqual(funding.pool_balance(_db(), pool)["available"] // 100, 20000)
        cid = self._add_funding(pool, "70000")
        self.checker.post("/admin/contributions", {"action": "verify", "contribution_id": str(cid)})
        self.assertEqual(self.allocated(ids), [100000, 80000, 100000, 90000, 0])

    def test_approval_when_money_is_available_allocates_and_payment_is_separate(self):
        client, email = new_application("funding")
        complete(client, "funding")
        submit(client)
        app_id = application(email)["id"]
        pool = make_pool(self.maker, cycle_id=isolated_cycle([app_id]))
        contribute(self.maker, pool, "50000", checker=self.checker)
        self.assertEqual(_one("SELECT COUNT(*) FROM funding_allocations WHERE application_id=?", (app_id,))[0], 0)
        tpw.verify_and_approve(self.maker, app_id, amount="40000")
        self.assertEqual(_one("SELECT SUM(amount_cents) FROM funding_allocations WHERE application_id=?", (app_id,))[0], 4000000,
                         "approval allocates automatically when verified money is waiting")
        dash = client.get("/dashboard").get_data(as_text=True)
        self.assertIn('Amount disbursed</dt><dd class="col-6">KES 0.00', dash, "an allocation is never shown as paid")
        self.assertNotIn("Fully Disbursed", dash)
        post = lambda who, data: who.post(f"/admin/applications/{app_id}", data)
        post(self.maker, {"action": "bank_verify", "holder_checked": "yes"})
        self.assertIn(">Awaiting Disbursement<", client.get("/dashboard").get_data(as_text=True))
        post(self.maker, {"action": "disburse_create", "amount": "40000", "currency": "KES", "authorized": "yes"})
        d = _one("SELECT id FROM application_disbursements WHERE application_id=?", (app_id,))[0]
        post(self.checker, {"action": "disburse_approve", "disbursement_id": str(d)})
        confirm_payment(self.maker, app_id, d, "PAY-V14", "40000")
        dash = client.get("/dashboard").get_data(as_text=True)
        self.assertIn(">Fully Disbursed<", dash)
        self.assertIn("KES 40,000.00", dash)

    def test_add_available_funding_minimal_fields_and_general_pool(self):
        r = self.maker.post("/admin/contributions", {"action": "create", "next": "funding", "status": "Received",
                                                     "organization_id": str(provider_id()), "amount": "1234.50", "currency": "UGX",
                                                     "received_date": "2026-11-21"})
        self.assertTrue(r.headers["Location"].endswith("/admin/funding"))
        row = _one("""SELECT c.*, p.name AS pool_name, p.cycle_id FROM provider_contributions c JOIN funding_pools p ON p.id=c.pool_id
                      WHERE c.currency='UGX' ORDER BY c.id DESC""")
        self.assertEqual((row["amount_cents"], row["pool_name"], row["cycle_id"]), (123450, "General pool (UGX)", None))
        self.assertTrue(row["contribution_reference"].startswith("FUND-"), "a reference is generated")
        self.assertIsNone(row["receipt_reference"], "the payment reference is optional")
        self.assertEqual(row["verification_status"], "Unverified")
        self.assertIn("waiting for a second administrator", self.maker.get("/admin/funding").get_data(as_text=True))


class AdmissionLetterTests(unittest.TestCase):
    def test_issue_admission_letter_in_one_step(self):
        client, email = new_application("admission")
        complete(client, "admission")
        submit(client)
        app_id = application(email)["id"]
        maker, issuer = make_admin("Super Admin"), make_admin("Super Admin")
        self.assertNotIn(application(email)["reference"], maker.get("/admin/admissions").get_data(as_text=True),
                         "the list shows verified applicants")
        maker.post(f"/admin/admissions/{app_id}", {"action": "prepare_document", "document_type": "auto"})
        self.assertIsNone(_one("SELECT 1 FROM admission_documents WHERE application_id=?", (app_id,)), "verified information only")
        maker.post(f"/admin/applications/{app_id}", {"action": "verification_status", "component_status": "Verified"})
        listing = maker.get("/admin/admissions").get_data(as_text=True)
        self.assertIn(application(email)["reference"], listing)
        page = maker.get(f"/admin/admissions/{app_id}").get_data(as_text=True)
        self.assertIn(">Issue Admission Letter<", page)
        self.assertIn("Admission Status Notice", page, "no authorization recorded: the clearly labelled notice")
        maker.post(f"/admin/admissions/{app_id}", {"action": "prepare_document", "document_type": "auto"})
        doc = _one("SELECT * FROM admission_documents WHERE application_id=?", (app_id,))
        self.assertEqual((doc["document_type"], doc["status"]), ("Admission Status Notice", "Draft"))
        page = maker.get(f"/admin/admissions/{app_id}").get_data(as_text=True)
        self.assertIn(f"/admin/admission-documents/{doc['id']}.pdf?view=1", page, "the PDF is shown for review")
        self.assertIn("Waiting for a second senior administrator", page)
        r = maker.get(f"/admin/admission-documents/{doc['id']}.pdf?view=1")
        self.assertEqual(r.headers["Content-Type"], "application/pdf")
        self.assertFalse(r.headers.get("Content-Disposition", "").startswith("attachment"))
        from pypdf import PdfReader
        text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(r.data)).pages)
        for expected in ("Amina Wanjiru", application(email)["reference"], "University of Oxford", "BSc Computer Science",
                         doc["reference"]):
            self.assertIn(expected, text)
        self.assertNotIn("/my-admission/documents/", client.get("/dashboard").get_data(as_text=True), "drafts are never shown")
        issuer.post(f"/admin/admissions/{app_id}", {"action": "issue_document", "document_id": str(doc["id"]), "reviewed": "yes"})
        self.assertEqual(_one("SELECT status FROM admission_documents WHERE id=?", (doc["id"],))[0], "Issued")
        dash = client.get("/dashboard").get_data(as_text=True)
        self.assertIn("Admission letter</dt><dd class=\"col-6\">Issued", dash)
        self.assertIn(f"/my-admission/documents/{doc['id']}.pdf", dash)
        self.assertEqual(client.get(f"/my-admission/documents/{doc['id']}.pdf").status_code, 200)
        self.assertTrue(_one("SELECT 1 FROM notifications WHERE student_id=? AND message LIKE '%ready to download%'",
                             (application(email)["student_id"],)))

    def test_official_letter_only_with_authorization_and_acceptance(self):
        client, email = new_application("admission")
        complete(client, "admission")
        submit(client)
        app_id = application(email)["id"]
        admin = make_admin("Super Admin")
        admin.post(f"/admin/applications/{app_id}", {"action": "verification_status", "component_status": "Verified"})
        uni = application(email)["university_id"]
        admin.post(f"/admin/admission-templates/{uni}", {"authorization_status": "Authorized", "authorization_reference": "MOU-V14",
                                                        "authorization_date": "2026-09-01", "signatory_name": "Dr Jane Registrar",
                                                        "signatory_title": "Head of Admissions",
                                                        "authorization_evidence": (io.BytesIO(_pdf_bytes()), "mou.pdf")})
        page = admin.get(f"/admin/admissions/{app_id}").get_data(as_text=True)
        self.assertIn('data-letter-type>Admission Status Notice<', page, "authorization alone is not enough")
        tpw.record_offer(admin, app_id, "OX/V14/1", "2026-11-15")
        page = admin.get(f"/admin/admissions/{app_id}").get_data(as_text=True)
        self.assertIn('data-letter-type>Authorized University Admission Letter<', page)
        admin.post(f"/admin/admissions/{app_id}", {"action": "prepare_document", "document_type": "auto"})
        doc = _one("SELECT * FROM admission_documents WHERE application_id=?", (app_id,))
        self.assertEqual(doc["document_type"], "Authorized University Admission Letter")
        from pypdf import PdfReader
        text = "\n".join(p.extract_text() for p in PdfReader(io.BytesIO(admin.get(f"/admin/admission-documents/{doc['id']}.pdf").data)).pages)
        self.assertIn("Dr Jane Registrar", text)


if __name__ == "__main__":
    unittest.main()
