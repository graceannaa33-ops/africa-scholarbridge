"""v5 tests: centralized funding application, informational provider directory, two annual cycles,
free-text current institution, conditional documents, verification before approval, link audit.

Shares the temporary database and helpers of test_platform_workflows (production data is never
touched). Dates are pinned with mock so the results do not depend on the real calendar.
Numbers in brackets refer to the 24-item testing checklist in the v5 brief.
"""
import json
import re
import sqlite3
import unittest
from datetime import date
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

import test_platform_workflows as tpw
from test_platform_workflows import (APP, Client, _db, _one, application, complete, database, make_admin,
                                     make_programme, register_student, start, submit, university_id,
                                     verify_and_approve, PERSONAL, ACADEMIC_SECONDARY)
import app as app_module
import cycles
import pathways

WORKFLOW_DB = str(Path(tpw._TMP.name) / "workflow.sqlite")
NOTICE = ("Applications for the January funding cycle close on 31 December. Applications are reviewed and "
          "verified before funding decisions and disbursement. Approved applicants will receive funding "
          "according to the available funds and the January disbursement schedule.")


def _restore_db_path():
    # Other test modules point database.DB_PATH at their own temporary databases.
    database.DB_PATH = WORKFLOW_DB


def _today(d):
    return mock.patch.object(app_module, "_nairobi_today", return_value=d)


def _set_test_cycle_open(is_open):
    conn = _db()
    conn.execute("UPDATE application_cycles SET is_open=? WHERE code='TEST-OPEN'", (1 if is_open else 0,))
    conn.commit()
    conn.close()


def _cycle(code):
    return _one("SELECT * FROM application_cycles WHERE code=?", (code,))


def _provider_cards(html):
    return re.findall(r'<li class="asb-provider-item" data-provider-card>(.*?)</li>', html, re.S)


class V5Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _restore_db_path()

    def setUp(self):
        _restore_db_path()
        _set_test_cycle_open(True)

    def tearDown(self):
        _set_test_cycle_open(True)
        conn = _db()  # restore seeded cycles changed by a test
        conn.execute("UPDATE application_cycles SET is_open=1 WHERE code IN ('2027-JAN','2027-JUN')")
        conn.commit()
        conn.close()


class ProviderDirectoryTests(V5Base):
    def test_provider_directory_browsable_without_account_and_without_selection(self):  # [1]
        r = Client().get("/opportunities")  # v7: the provider list lives on the Funding page
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertTrue(_provider_cards(html), "provider cards render")
        self.assertNotIn('type="checkbox"', tpw._main(html))
        self.assertNotRegex(html, r'name="(provider|organization|programme)_ids?"')

    def test_no_application_links_on_provider_cards(self):  # [2]
        for url in ("/opportunities", "/opportunities?ppage=2"):
            for card in _provider_cards(Client().get(url).get_data(as_text=True)):
                self.assertNotIn("/apply", card)
                self.assertNotIn("Apply", card)
        org = _one("SELECT id FROM organizations WHERE COALESCE(is_platform,0)=0 LIMIT 1")[0]
        r = Client().get(f"/providers/{org}")
        self.assertEqual(r.status_code, 301, "v6: provider profiles removed; old links go to the directory")
        self.assertTrue(r.headers["Location"].endswith("/opportunities#providers"))

    def test_apply_for_education_funding_button_opens_step_1(self):  # [3]
        for page in ("/opportunities", "/"):
            self.assertIn('href="/apply/education-funding"', Client().get(page).get_data(as_text=True), page)
        client = Client()
        r = client.get("/apply/education-funding")
        self.assertTrue(r.headers["Location"].endswith("/register"), "visitors register first, selection kept")
        _c, email, r = register_student(client)
        self.assertTrue(r.headers["Location"].endswith("/my-dashboard?welcome=1"), "v15.1: new accounts open the dashboard")
        r = client.get("/application/start")
        self.assertIn("/application/form?step=personal", r.headers["Location"], "v15: funding goes straight to Personal Information")
        row = application(email)
        self.assertEqual((row["pathway"], row["status"]), ("funding", "Draft"))
        html = client.get("/application/form?step=personal").get_data(as_text=True)
        self.assertIn("Step 1 of 5 — Personal Information", html)  # v16: payment details are part of the funding stage; v15: no type step, no university directory
        # A logged-in applicant with a funding draft continues where something is still missing.
        self.assertIn("step=personal", client.get("/apply/education-funding").headers["Location"])

    def test_funding_button_never_downgrades_or_switches_a_pathway(self):
        for slug, code in (("both", "both"), ("admission", "international")):
            client, email, _ = register_student()
            start(client, slug)
            first = application(email)["id"]
            r = client.get("/apply/education-funding")
            self.assertIn("/application/start", r.headers["Location"])  # v27.4.1: a separate application
            client.get("/application/start")
            conn = _db()
            rows = [tuple(x) for x in conn.execute("SELECT id, pathway FROM student_applications WHERE student_id=(SELECT student_id FROM student_applications WHERE id=?) ORDER BY id", (first,))]
            conn.close()
            self.assertEqual(rows[0], (first, code), "never switched by another button")
            self.assertEqual([x[1] for x in rows], [code, "funding"])

    def test_no_negative_programme_availability_messages(self):  # [4] [5]
        make_programme(open_=False)
        org = _one("SELECT id FROM organizations WHERE COALESCE(is_platform,0)=0 LIMIT 1")[0]
        for url in ("/", "/providers", "/providers?q=zzzz-nothing", "/opportunities", "/opportunities?q=zzzz",
                    "/funding", f"/providers/{org}"):
            html = Client().get(url).get_data(as_text=True)
            self.assertNotIn("No currently available funding programmes", html, url)
            self.assertNotRegex(html, r"\b0 programmes? found", url)
            self.assertNotIn("not accepting applications right now", html, url)
        for path in Path(app_module.__file__).parent.joinpath("templates").rglob("*.html"):
            self.assertNotIn("No currently available funding programmes", path.read_text(encoding="utf-8"), path)

    def test_applicant_cannot_select_a_provider_or_programme(self):  # [6]
        opp = make_programme()
        org = _one("SELECT id FROM organizations WHERE COALESCE(is_platform,0)=0 LIMIT 1")[0]
        client, email, _ = register_student()
        start(client, "funding")
        html = client.get("/application/form?step=funding").get_data(as_text=True)
        self.assertNotIn('name="programme_ids"', html)
        self.assertIn("you do not choose a funding provider", html)
        client.post("/application/form?step=choices", {"programme_ids": str(opp), "organization_id": str(org),
                                                       "provider_id": str(org)})
        app_id = application(email)["id"]
        self.assertEqual(_one("SELECT COUNT(*) FROM application_funding_choices WHERE application_id=?", (app_id,))[0], 0)
        self.assertIsNone(application(email)["opportunity_id"])
        self.assertTrue(client.get(f"/opportunities/{opp}/apply").headers["Location"].endswith("/apply/education-funding"))
        complete(client, "funding")
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted", "submission needs no programme or provider choice")


class CycleRuleTests(V5Base):
    """v18 calendar: first cycle 1 Nov - 31 Jan (paid/letters Feb-Apr); second 1 Jun - 31 Aug (Sep-Oct)."""

    def test_first_cycle_opens_november_and_closes_31_january(self):  # v6 [4] [6] [7]
        c = _cycle("2027-JAN")
        self.assertEqual((c["opens_on"], c["closes_on"]), ("2026-11-01", "2027-01-31"))
        self.assertEqual((c["disbursement_from"], c["disbursement_to"]), ("2027-02-01", "2027-04-30"))
        self.assertEqual((c["admission_letters_from"], c["admission_letters_to"]), ("2027-02-01", "2027-04-30"))
        self.assertFalse(cycles.is_accepting(c, date(2026, 10, 31)))
        self.assertTrue(cycles.is_accepting(c, date(2026, 11, 1)))
        self.assertTrue(cycles.is_accepting(c, date(2026, 12, 31)))
        self.assertTrue(cycles.is_accepting(c, date(2027, 1, 1)), "the cycle continues across the year end")
        self.assertTrue(cycles.is_accepting(c, date(2027, 1, 31)))
        self.assertFalse(cycles.is_accepting(c, date(2027, 2, 1)))
        with _today(date(2026, 11, 25)):
            html = Client().get("/").get_data(as_text=True)
        self.assertIn("November 2026–January 2027", html)
        self.assertIn("February–April 2027", html)
        self.assertIn("open until <strong>31 January 2027</strong>", html)

    def test_second_cycle_opens_june_and_closes_31_august(self):  # v6 [5] [6] [7]
        c = _cycle("2027-JUN")
        self.assertEqual((c["opens_on"], c["closes_on"]), ("2027-06-01", "2027-08-31"))
        self.assertEqual((c["disbursement_from"], c["disbursement_to"]), ("2027-09-01", "2027-10-31"))
        self.assertEqual((c["admission_letters_from"], c["admission_letters_to"]), ("2027-09-01", "2027-10-31"))
        self.assertFalse(cycles.is_accepting(c, date(2027, 5, 31)))
        self.assertTrue(cycles.is_accepting(c, date(2027, 6, 1)))
        self.assertTrue(cycles.is_accepting(c, date(2027, 8, 31)))
        self.assertFalse(cycles.is_accepting(c, date(2027, 9, 1)))
        with _today(date(2027, 7, 1)):
            html = Client().get("/universities").get_data(as_text=True) + Client().get("/").get_data(as_text=True)
        self.assertIn("June–August 2027", html)
        self.assertIn("September–October 2027", html)
        self.assertIn("admission letters expected September–October 2027", html)

    def test_closed_period_shows_next_opening_date(self):  # v6 [3]
        _set_test_cycle_open(False)
        with _today(date(2027, 2, 1)):
            html = Client().get("/opportunities").get_data(as_text=True)
        self.assertIn("Closed</span> The next cycle opens on <strong>1 June 2027</strong>", html)

    def test_year_rolls_forward_and_never_a_third_cycle(self):  # v6 [3]
        _set_test_cycle_open(False)
        for d in (date(2026, 11, 25), date(2027, 2, 1), date(2027, 7, 15), date(2028, 12, 31)):
            pairs = cycles.cycles_to_ensure(d)
            self.assertEqual(len(pairs), 2)
            self.assertEqual({t for t, _y in pairs}, {"January", "June"}, "one first and one second cycle")
        with _today(date(2027, 9, 15)):
            html = Client().get("/").get_data(as_text=True)
        first = _cycle("2028-JAN")
        second = _cycle("2028-JUN")
        self.assertEqual((first["opens_on"], first["closes_on"], first["disbursement_to"]), ("2027-11-01", "2028-01-31", "2028-04-30"))
        self.assertEqual((second["opens_on"], second["closes_on"], second["disbursement_to"]), ("2028-06-01", "2028-08-31", "2028-10-31"))
        self.assertIn("The next cycle opens on <strong>1 November 2027</strong>", html)
        for year, count in _db().execute("SELECT year, COUNT(*) FROM application_cycles WHERE code<>'TEST-OPEN' GROUP BY year"):
            self.assertLessEqual(count, 2, year)

    def test_dates_are_configurable_by_administrators(self):  # v6 [3]
        admin = make_admin()
        c = _cycle("2027-JUN")
        form = {"action": "update", "cycle_id": str(c["id"]), "cycle_type": "June", "year": "2027",
                "opens_on": "2027-06-01", "closes_on": "2027-09-15", "disbursement_from": "2027-09-20",
                "disbursement_to": "2027-10-31", "admission_letters_from": "2027-09-20", "admission_letters_to": "2027-10-31",
                "accepts_funding": "1", "accepts_admission": "1"}
        admin.post("/admin/application-cycles", dict(form, closes_on="2027-03-01"))
        self.assertEqual(_cycle("2027-JUN")["closes_on"], "2027-08-31", "closing before opening is refused")
        admin.post("/admin/application-cycles", form)
        self.assertEqual(_cycle("2027-JUN")["closes_on"], "2027-09-15")
        self.assertTrue(cycles.is_accepting(_cycle("2027-JUN"), date(2027, 9, 10)))
        self.assertTrue(_one("SELECT 1 FROM application_cycle_history WHERE cycle_id=? AND action='dates_updated'", (c["id"],)))
        conn = _db()  # restore the standard dates for the other tests
        conn.execute("UPDATE application_cycles SET closes_on='2027-08-31', disbursement_from='2027-09-01', admission_letters_from='2027-09-01' WHERE id=?", (c["id"],))
        conn.commit(); conn.close()

    def test_two_cycles_managed_independently(self):  # [9]
        admin = make_admin()
        jan, jun = _cycle("2027-JAN"), _cycle("2027-JUN")
        admin.post("/admin/application-cycles", {"action": "close", "cycle_id": str(jan["id"])})
        self.assertEqual(_cycle("2027-JAN")["is_open"], 1, "a reason is required")
        admin.post("/admin/application-cycles", {"action": "close", "cycle_id": str(jan["id"]), "reason": "Funds fully committed"})
        self.assertEqual((_cycle("2027-JAN")["is_open"], _cycle("2027-JUN")["is_open"]), (0, 1))
        self.assertEqual(_cycle("2027-JUN")["opens_on"], jun["opens_on"])
        admin.post("/admin/application-cycles", {"action": "create", "cycle_type": "January", "year": "2027", "accepts_funding": "1"})
        self.assertEqual(_one("SELECT COUNT(*) FROM application_cycles WHERE cycle_type='January' AND year=2027")[0], 1)
        admin.post("/admin/application-cycles", {"action": "create", "cycle_type": "January", "year": "2029",
                                                 "accepts_funding": "1", "accepts_admission": "1"})
        created = _cycle("2029-JAN")
        self.assertEqual((created["opens_on"], created["closes_on"]), ("2028-11-01", "2029-01-31"), "standard dates by default")
        self.assertEqual(make_admin("Reviewer").post("/admin/application-cycles", {"action": "open", "cycle_id": str(jan["id"]),
                                                                                    "reason": "x"}).status_code, 403)
        page = admin.get("/admin/application-cycles").get_data(as_text=True)
        self.assertIn("First Cycle 2028–2029", page)
        self.assertIn("Funds fully committed", page)

    def test_applications_are_associated_with_the_cycle_they_are_submitted_in(self):  # [10]
        _set_test_cycle_open(False)
        client, email, _ = register_student()
        start(client, "funding")
        complete(client, "funding")
        with _today(date(2026, 12, 15)):
            self.assertIn("First Cycle 2026–2027", client.get("/application/review").get_data(as_text=True))
            submit(client)
        row = application(email)
        self.assertEqual((row["status"], row["cycle_id"]), ("Submitted", _cycle("2027-JAN")["id"]))
        with _today(date(2026, 12, 15)):
            dash = client.get("/application/dashboard").get_data(as_text=True)
        self.assertIn("First Cycle 2026–2027", dash)
        self.assertIn("February–April 2027", dash, "expected disbursement period shown")

    def test_closed_cycle_rejects_submission_unless_authorized_exception(self):  # [11]
        _set_test_cycle_open(False)
        client, email, _ = register_student()
        start(client, "funding")
        complete(client, "funding")
        with _today(date(2027, 3, 1)):
            self.assertIn("No funding cycle is accepting submissions", client.get("/application/review").get_data(as_text=True))
            submit(client)
            self.assertEqual(application(email)["status"], "Draft")
            ref = application(email)["reference"]
            reviewer = make_admin("Reviewer")
            self.assertEqual(reviewer.post("/admin/application-cycles", {"action": "grant_exception", "reference": ref,
                                                                         "cycle_id": str(_cycle("2027-JAN")["id"]),
                                                                         "reason": "x"}).status_code, 403)
            admin = make_admin("Super Admin")
            admin.post("/admin/application-cycles", {"action": "grant_exception", "reference": ref,
                                                     "cycle_id": str(_cycle("2027-JAN")["id"])})
            self.assertIsNone(_one("SELECT 1 FROM application_cycle_exceptions e JOIN student_applications a ON a.student_id=e.student_id WHERE a.reference=?", (ref,)),
                              "a reason is required")
            admin.post("/admin/application-cycles", {"action": "grant_exception", "reference": ref,
                                                     "cycle_id": str(_cycle("2027-JAN")["id"]),
                                                     "reason": "Hospitalised during the closing week"})
            submit(client)
        row = application(email)
        self.assertEqual((row["status"], row["cycle_id"]), ("Submitted", _cycle("2027-JAN")["id"]))
        exc = _one("SELECT * FROM application_cycle_exceptions WHERE student_id=?", (row["student_id"],))
        self.assertIsNotNone(exc["used_at"], "exceptions are single-use")
        self.assertTrue(_one("SELECT 1 FROM admin_audit_log WHERE action='cycle_exception_granted' AND target_label=?", (ref,)))

    def test_previous_cycle_records_remain_accessible(self):  # [12]
        _set_test_cycle_open(False)
        client, email, _ = register_student()
        start(client, "funding")
        complete(client, "funding")
        with _today(date(2026, 12, 20)):
            submit(client)
        row = application(email)
        admin = make_admin()
        jan = _cycle("2027-JAN")
        admin.post("/admin/application-cycles", {"action": "close", "cycle_id": str(jan["id"]), "reason": "Cycle ended"})
        with _today(date(2027, 3, 1)):
            listing = admin.get(f"/admin/applications?cycle={jan['id']}").get_data(as_text=True)
            self.assertIn(row["reference"], listing)
            self.assertEqual(admin.get(f"/admin/applications/{row['id']}").status_code, 200)
            self.assertIn("First Cycle 2026–2027", client.get("/dashboard").get_data(as_text=True))
            self.assertIn(row["reference"], admin.get("/admin/application-cycles").get_data(as_text=True) +
                          admin.get(f"/admin/applications?cycle={jan['id']}").get_data(as_text=True))
        self.assertIsNotNone(_cycle("2027-JAN"), "cycle records are never deleted")
        self.assertFalse([r for r in APP.url_map.iter_rules() if "cycle" in r.rule and "delete" in r.rule])


class AcademicTests(V5Base):
    """v8 form: inputs are named "<level-slug>__<key>"."""

    def test_current_institution_is_free_text_and_not_restricted_to_directory(self):  # [13] [14]
        client, email, _ = register_student()
        start(client, "both")
        client.post("/application/form?step=academic", {
            "Education Level": "Diploma", "diploma__Current or Previous Institution": "Kisumu National Polytechnic",
            "diploma__Current Institution Country": "Kenya", "diploma__Current Course or Programme": "Diploma in ICT",
            "diploma__Current Year of Study": "Year 2"})
        data = json.loads(application(email)["data_json"])
        self.assertEqual((data["Current or Previous Institution"], data["Current Course or Programme"],
                          data["Current Institution Country"]), ("Kisumu National Polytechnic", "Diploma in ICT", "Kenya"))
        self.assertIsNone(_one("SELECT 1 FROM universities WHERE name='Kisumu National Polytechnic'"))
        html = client.get("/application/form?step=academic").get_data(as_text=True)
        self.assertIn('name="diploma__Current or Previous Institution" maxlength="200" value="Kisumu National Polytechnic"', html)
        client.post("/application/form?step=academic", {"Education Level": "Diploma", "diploma__Current Institution Country": "Atlantis"})
        self.assertEqual(json.loads(application(email)["data_json"])["Current Institution Country"], "")

    def test_intended_university_is_separate_from_current_institution(self):  # [15]
        client, email, _ = register_student()
        start(client, "admission")
        client.post("/application/form?step=choices", {"Country of Institution": "United Kingdom",
                                                       "University Selection": "University of Oxford",
                                                       "Course/Programme Other": "BSc Nursing",
                                                       "Intended Study Level": "Undergraduate / Bachelor's Degree"})
        client.post("/application/form?step=academic", dict(ACADEMIC_SECONDARY, **{
            "secondary-school-completed__Current or Previous Institution": "Starehe Boys Centre"}))
        row = application(email)
        data = json.loads(row["data_json"])
        self.assertEqual(row["university_id"], university_id("University of Oxford"))
        self.assertEqual((data["University Selection"], data["Current or Previous Institution"]),
                         ("University of Oxford", "Starehe Boys Centre"))


class DocumentRuleTests(V5Base):
    """v26 policy (owner's decision): a passport for every pathway; v26.1: a student visa is optional."""

    def test_documents_by_pathway(self):
        expected = {"national_id_front": "Required", "national_id_back": "Required", "national_id": "Not applicable",
                    "kcse_certificate": "Optional", "academic_transcript": "Optional", "admission_letter": "Not applicable",
                    "passport": "Required", "photograph": "Not applicable", "student_visa": "Optional", "other_supporting": "Optional"}
        for p in pathways.PATHWAYS:
            for data in ({}, {"Citizenship": "Kenya", "Education Level": "Diploma"}):
                self.assertEqual({k: r for k, _l, _h, r in pathways.document_requirements(p, data, "Kenya")},
                                 {**expected, **({"student_visa": "Not applicable"} if p == "funding" else {})})
        labels = {k: (l, h) for k, l, h, _r in pathways.document_requirements("funding", {})}
        self.assertEqual(labels["kcse_certificate"][0], "Academic Certificate", "v17: certificates of every country")

    def test_required_documents_block_submission(self):
        client, email, _ = register_student()
        start(client, "funding")
        client.post("/application/form?step=personal", PERSONAL)
        client.post("/application/form?step=academic", ACADEMIC_SECONDARY)
        client.post("/application/form?step=funding", tpw.FUNDING)
        client.post("/application/bank-details", tpw.BANK)
        page = client.get("/application/documents-step").get_data(as_text=True)
        self.assertNotIn("Documents not needed", page, "every document is listed for every pathway")
        for key in ("national_id_front", "national_id_back"):
            client.upload(key)
        submit(client)
        self.assertEqual(application(email)["status"], "Draft", "the applicant said the certificate is available")
        client.upload("kcse_certificate")
        submit(client)
        self.assertEqual(application(email)["status"], "Draft", "v26: the passport is needed too")
        client.upload("passport")
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted", "the admission letter is never needed to submit")


class ReviewAndFundingTests(V5Base):
    def _submitted(self):
        client, email, _ = register_student()
        start(client, "funding")
        complete(client, "funding")
        submit(client)
        return client, email, application(email)["id"]

    def test_verification_required_before_funding_approval(self):  # [21]
        client, email, app_id = self._submitted()
        admin = make_admin("Manager")
        admin.post(f"/admin/applications/{app_id}", {"action": "funding_status", "component_status": "Approved",
                                                     "note": "ok"})
        self.assertEqual(application(email)["funding_status"], "Submitted", "no approval before verification")
        admin.post(f"/admin/applications/{app_id}", {"action": "verification_status", "component_status": "Issues Found"})
        self.assertEqual(application(email)["verification_status"], "Not Started", "issues need a reason")
        admin.post(f"/admin/applications/{app_id}", {"action": "verification_status", "component_status": "Issues Found",
                                                     "note": "KCSE certificate unreadable"})
        self.assertEqual(application(email)["verification_status"], "Issues Found")
        self.assertIn("KCSE certificate unreadable", client.get("/application/dashboard").get_data(as_text=True))
        admin.post(f"/admin/applications/{app_id}", {"action": "funding_status", "component_status": "Approved"})
        self.assertEqual(application(email)["funding_status"], "Submitted", "approval needs a recorded reason")
        self.assertEqual(make_admin("Support").post(f"/admin/applications/{app_id}", {
            "action": "verification_status", "component_status": "Verified"}).status_code, 403)
        verify_and_approve(admin, app_id)
        row = application(email)
        self.assertEqual((row["verification_status"], row["funding_status"]), ("Verified", "Approved"))
        self.assertTrue(_one("SELECT 1 FROM admin_audit_log WHERE action='funding_decision' AND reason LIKE 'Eligible%'"))
        self.assertEqual(_one("SELECT COUNT(*) FROM application_disbursements WHERE application_id=?", (app_id,))[0], 0,
                         "approval never creates a payment")
        listing = admin.get("/admin/applications?disbursement=awaiting").get_data(as_text=True)
        self.assertIn(row["reference"], listing, "approved applicants awaiting disbursement are identifiable")

    def test_admin_filters(self):
        client, email, app_id = self._submitted()
        admin = make_admin()
        ref = application(email)["reference"]
        for query in ("pathway=funding", "verification=Not+Started", "funding=Submitted", "applicant_country=Kenya",
                      f"cycle={application(email)['cycle_id']}", "status=awaiting_review"):
            self.assertIn(ref, admin.get(f"/admin/applications?{query}").get_data(as_text=True), query)
        self.assertNotIn(ref, admin.get("/admin/applications?verification=Verified").get_data(as_text=True))
        self.assertNotIn(ref, admin.get(f"/admin/applications?university={university_id()}").get_data(as_text=True))

    def test_allocation_limited_to_received_funds_and_disbursed_only_after_payment(self):  # [22] [23]
        client, email, app_id = self._submitted()
        maker, checker = make_admin("Admin"), make_admin("Admin")
        verify_and_approve(maker, app_id, amount="40000")
        pool = tpw.make_pool(maker, cycle_id=tpw.isolated_cycle([app_id]))
        tpw.contribute(maker, pool, "90000", checker=checker, received=False)
        tpw.allocate(maker, checker, pool)
        self.assertIsNone(_one("SELECT 1 FROM funding_allocations WHERE application_id=?", (app_id,)), "pledges are not funds")
        tpw.contribute(maker, pool, "40000")
        tpw.allocate(maker, checker, pool)
        self.assertIsNone(_one("SELECT 1 FROM funding_allocations WHERE application_id=?", (app_id,)),
                          "received money counts only after a second administrator verifies it")
        tpw.contribute(maker, pool, "40000", checker=checker)
        tpw.allocate(maker, checker, pool)
        self.assertEqual(_one("SELECT SUM(amount_cents) FROM funding_allocations WHERE application_id=?", (app_id,))[0], 4000000)
        maker.post(f"/admin/applications/{app_id}", {"action": "bank_verify", "holder_checked": "yes"})
        maker.post(f"/admin/applications/{app_id}", {"action": "disburse_create", "amount": "40000", "currency": "KES", "authorized": "yes"})
        self.assertEqual(application(email)["funding_status"], "Disbursement Pending")
        dash = client.get("/application/dashboard").get_data(as_text=True)
        self.assertIn("Payment being processed", dash)
        self.assertNotIn('<dd class="col-sm-8">Disbursed</dd>', dash)
        d = _one("SELECT * FROM application_disbursements WHERE application_id=?", (app_id,))
        tpw.confirm_payment(maker, app_id, d["id"], "TX-V5", "40000")
        checker.post(f"/admin/applications/{app_id}", {"action": "disburse_approve", "disbursement_id": str(d["id"])})
        tpw.confirm_payment(maker, app_id, d["id"], "TX-V5", "40000")
        self.assertEqual(application(email)["funding_status"], "Disbursed")
        self.assertEqual(pathways.funding_progress(application(email)), 7)


class ProgressAndMessagingTests(V5Base):
    def test_dashboard_progress_tracker_and_cycle_notice(self):
        client, email, _ = register_student()
        self.assertIn("Application cycles", client.get("/dashboard").get_data(as_text=True), "applicant dashboard shows the dates")
        start(client, "both")
        html = client.get("/application/dashboard").get_data(as_text=True)
        for label in pathways.FUNDING_PROGRESS:
            if label != "Approved / Declined":
                self.assertIn(label, html)
        self.assertIn('aria-current="step"', html)
        self.assertIn("Approval is not immediate payment", html)
        self.assertIn("Expected admission-letter period", html)
        self.assertIn("Expected disbursement period", html)

    def test_homepage_has_every_section(self):  # v25 (owner's list)
        with _today(date(2026, 11, 25)):
            html = tpw._main(Client().get("/").get_data(as_text=True))
        for text in ("Your Gateway to Global Education Opportunities", "Explore Universities", "Find Scholarships", "Apply Now", "Create an Account",
                     "Apply for University Admission", "Apply for Education Funding", "Apply for Both", "How it works", "Featured universities",
                     "Open scholarships", "Two funding cycles every year", "About Africa ScholarBridge", "Frequently asked questions", "Contact us"):
            self.assertIn(text, html)
        self.assertEqual(html.count("data-main-apply"), 1, "one main Apply button")
        self.assertNotIn("500,000", html, "shown only with confirmed records")
        self.assertIn("not guaranteed", html)


class NavigationAuditTests(V5Base):
    REQUIRED = {"/": "Home", "/universities": "Universities", "/opportunities": "Funding", "/scholarships": "Scholarships", "/how-it-works": "How It Works",
                "/about": "About Us", "/register": "Create Account",
                "/contact": "Contact", "/login": "Login", "/privacy": "Privacy Policy", "/terms": "Terms of Use"}

    def _links(self, html):
        out = set()
        for href in re.findall(r'href="([^"#]*)', html):
            if not href or href.startswith(("http", "mailto:", "tel:", "data:", "javascript")) or href.startswith("/static/"):
                continue
            out.add(href.replace("&amp;", "&"))
        return out

    def test_required_navigation_present(self):
        html = Client().get("/").get_data(as_text=True)
        for href, label in self.REQUIRED.items():
            self.assertRegex(html, rf'href="{re.escape(href)}"[^>]*>\s*{re.escape(label)}\s*<', label)
        navbar = html[html.index('<nav class="navbar'):html.index('</nav>')]
        labels = re.findall(r'class="nav-link[^"]*" href="[^"]*"[^>]*>([^<]+)<', navbar)
        # v25 (owner's list), followed by Login and Create Account.
        self.assertEqual(labels, ["Home", "Universities", "Funding", "Scholarships", "How It Works", "About Us", "Contact"])
        client, _e, _ = register_student()
        self.assertIn('href="/dashboard">My Applications<', client.get("/universities").get_data(as_text=True))

    def test_every_public_link_works(self):
        seen, queue, broken = set(), ["/"], []
        client = Client()
        while queue and len(seen) < 400:
            url = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            r = client.get(url)
            if r.status_code not in (200, 302):
                broken.append((url, r.status_code))
                continue
            if r.status_code == 200 and urlparse(url).path.count("/") <= 2:
                for link in self._links(r.get_data(as_text=True)):
                    if link not in seen and link.startswith("/") and not link.startswith("/logout"):
                        queue.append(link)
        self.assertFalse(broken, broken)
        self.assertGreater(len(seen), 30)

    def test_every_student_and_admin_link_works(self):
        client, _e, _ = register_student()
        start(client, "both")
        client.upload("passport"); client.upload("student_visa")  # v20: needed to open the review page
        admin = make_admin()
        for who, pages in ((client, ["/dashboard", "/application/dashboard", "/application/form?step=choices",
                                     "/application/documents-step", "/application/review"]),
                           (admin, ["/admin/dashboard", "/admin/applications", "/admin/application-cycles"])):
            for page in pages:
                r = who.get(page)
                self.assertEqual(r.status_code, 200, page)
                for link in self._links(r.get_data(as_text=True)):
                    if link.startswith("/") and "logout" not in link and "/file" not in link:
                        status = who.get(link).status_code
                        self.assertIn(status, (200, 302), (page, link, status))


class MigrationV4ToV5Tests(V5Base):
    def test_upgrade_from_v4_preserves_everything_and_adds_cycles(self):
        path = Path(tpw._TMP.name) / "legacy_v4.sqlite"
        tpw._build_previous_release_db(Path(tpw.__file__).parent / "fixtures" / "database_v4_release.py", path)
        conn = sqlite3.connect(path)
        uid = conn.execute("INSERT INTO users(email,password_hash,role) VALUES('v4@example.org','h','student')").lastrowid
        sid = conn.execute("INSERT INTO students(user_id,full_name,country) VALUES(?, 'V4 Student', 'Kenya')", (uid,)).lastrowid
        aid = conn.execute("""INSERT INTO student_applications(student_id,reference,pathway,status,data_json,admission_status,
                              funding_status,submitted_at) VALUES(?, 'ASB-V4-1', 'both', 'Submitted',
                              '{"Current or Previous Institution": "Old High School", "Institution Not Listed": "Yes"}',
                              'Submitted', 'Submitted', '2026-11-20 10:00:00')""", (sid,)).lastrowid
        conn.execute("""INSERT INTO application_documents(application_id,document_key,original_name,stored_name,mime_type,size_bytes,status)
                        VALUES(?, 'national_id', 'id.pdf', 'stored-id.pdf', 'application/pdf', 100, 'Pending Review')""", (aid,))
        conn.commit()
        before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("users", "students", "student_applications", "application_documents", "universities",
                            "organizations", "banks")}
        conn.close()
        saved = database.DB_PATH
        try:
            database.DB_PATH = str(path)
            database.init_db()
            database.init_db()
        finally:
            database.DB_PATH = saved
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        for table, count in before.items():
            # Never fewer rows; the university/provider/bank directories may gain their additive seeds.
            self.assertGreaterEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], count, table)
        for table in ("users", "students", "student_applications", "application_documents"):
            self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], before[table], table)
        row = conn.execute("SELECT * FROM student_applications WHERE reference='ASB-V4-1'").fetchone()
        jan = conn.execute("SELECT id FROM application_cycles WHERE code='2027-JAN'").fetchone()[0]
        self.assertEqual((row["cycle_id"], row["verification_status"]), (jan, "Not Started"))
        self.assertIn("Old High School", row["data_json"])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM application_cycles").fetchone()[0], 2, "seeded once")
        conn.close()

    def test_old_submissions_are_not_guessed_and_can_be_associated_by_staff(self):
        client, email, _ = register_student()
        start(client, "funding")
        complete(client, "funding")
        submit(client)
        row = application(email)
        conn = _db()
        conn.execute("UPDATE student_applications SET cycle_id=NULL, submitted_at='2026-03-01 09:00:00' WHERE id=?", (row["id"],))
        conn.commit(); conn.close()
        database.init_db()
        self.assertIsNone(application(email)["cycle_id"], "pre-November 2026 submissions are not assigned by guesswork")
        admin = make_admin()
        jan = _cycle("2027-JAN")["id"]
        admin.post(f"/admin/applications/{row['id']}", {"action": "associate_cycle", "cycle_id": str(jan)})
        self.assertIsNone(application(email)["cycle_id"], "a reason is required")
        self.assertEqual(make_admin("Reviewer").post(f"/admin/applications/{row['id']}", {
            "action": "associate_cycle", "cycle_id": str(jan), "note": "x"}).status_code, 403)
        admin.post(f"/admin/applications/{row['id']}", {"action": "associate_cycle", "cycle_id": str(jan),
                                                        "note": "Funded from the January 2027 pool"})
        self.assertEqual(application(email)["cycle_id"], jan)


if __name__ == "__main__":
    unittest.main()
