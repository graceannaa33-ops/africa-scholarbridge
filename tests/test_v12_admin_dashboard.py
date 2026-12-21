"""v12 tests: simplified admin dashboard, sidebar navigation, task list and slimmer pages.

Uses the shared temporary database of test_platform_workflows (production data is never touched).
Dashboard figures are compared with independent SQL on the same database, so the tests prove the
numbers are real database values rather than fixed text.
"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

import test_platform_workflows as tpw
from test_platform_workflows import (Client, _db, _one, allocate, application, complete, contribute, isolated_cycle,
                                     make_admin, make_pool, register_student, start, submit, verify_and_approve)
import funding

# v25 sidebar: every section named in the owner's December 2026 list.
SIDEBAR = [
    ("Overview", ["Dashboard", "Document Verification", "Applications", "Funding applications", "University applications", "Combined applications"]),
    ("Students", ["Students", "Messages", "Support Requests", "Notifications"]),
    ("Funding", ["Funding Management", "Provider Contributions", "Funding Allocation", "Disbursements"]),
    ("University placement", ["University Admissions", "Admission Letters", "Admission Decisions", "Admission Documents"]),
    ("Directories", ["Universities", "Scholarships", "Open Providers", "Funding Providers", "Student Interest"]),
    ("Administration", ["Application Cycles", "Website Content", "Staff and Roles", "Reports", "Audit Logs", "Settings"]),
]


def sidebar(html):
    start_ = html.index('class="asb-sidebar-nav"')
    nav = html[start_:html.index("</nav>", start_)]
    titles = re.findall(r'<span class="asb-sidebar-title">([^<]+)</span>', nav)
    links = re.findall(r'<a class="nav-link ?([^"]*)" href="([^"]+)"[^>]*data-sidebar-link>([^<]+)</a>', nav)
    return titles, [(label, href, "active" in cls) for cls, href, label in links]


def submitted(slug="funding"):
    client, email, _ = register_student()
    start(client, slug)
    complete(client, slug)
    submit(client)
    return client, email, application(email)


def card_values(html):
    """{card label: text of its value} from the dashboard."""
    out = {}
    for value, label in re.findall(r'data-admin-card>\s*<div class="asb-stat-value">(.*?)</div>\s*<div class="asb-stat-label">([^<]+)</div>',
                                   html, re.S):
        out[label] = " ".join(re.sub(r"<[^>]+>", " ", value).split())
    return out


class SidebarTests(unittest.TestCase):
    def test_sections_labels_and_no_duplicates(self):
        admin = make_admin("Super Admin")
        titles, links = sidebar(admin.get("/admin/dashboard").get_data(as_text=True))
        self.assertEqual(titles, [t for t, _ in SIDEBAR])
        self.assertEqual([l for l, _, _ in links], [x for _, items in SIDEBAR for x in items])
        hrefs = [h for _, h, _ in links]
        self.assertEqual(len(hrefs), len(set(hrefs)), "each function has one menu entry")
        for label, href, _ in links:
            self.assertEqual(admin.get(href).status_code, 200, (label, href))

    def test_every_page_highlights_its_section(self):
        admin = make_admin("Super Admin")
        expected = {"/admin/funding-pools": "Funding Management", "/admin/allocations": "Funding Management",
                    "/admin/funding/allocate": "Funding Allocation", "/admin/applications?pathway=both": "Combined applications",
                    "/admin/bank-verification": "Disbursements", "/admin/disbursements": "Disbursements",
                    "/admin/admission-templates": "Admission Documents", "/admin/team": "Staff and Roles", "/admin/banks": "Settings",
                    "/admin/application-cycles": "Application Cycles", "/admin/audit-logs": "Audit Logs", "/admin/support": "Support Requests",
                    "/admin/review/id_front": "Document Verification", "/admin/admission-decisions": "Admission Decisions",
                    "/admin/opportunities": "Scholarships", "/admin/applications": "Applications",
                    "/admin/admissions": "University Admissions"}
        for url, label in expected.items():
            _t, links = sidebar(admin.get(url).get_data(as_text=True))
            self.assertEqual([l for l, _, active in links if active], [label], url)

    def test_reviewer_sees_only_permitted_entries(self):
        reviewer = make_admin("Reviewer")
        titles, links = sidebar(reviewer.get("/admin/dashboard").get_data(as_text=True))
        labels = [l for l, _, _ in links]
        self.assertNotIn("Funding", titles)
        for hidden in ("Provider Contributions", "Funding Management", "Students"):
            self.assertNotIn(hidden, labels)
        for label, href, _ in links:
            self.assertEqual(reviewer.get(href).status_code, 200, (label, href))
        self.assertEqual(reviewer.get("/admin/funding").status_code, 403, "hidden pages stay protected")

    def test_settings_hub_and_secondary_links_work(self):
        admin = make_admin("Super Admin")
        hub = admin.get("/admin/settings").get_data(as_text=True)
        links = re.findall(r'href="([^"]+)" data-settings-link', hub)
        for title in ("Staff and roles", "Application cycles", "Funding pools", "Admission document templates", "Audit log"):
            self.assertIn(title, hub)
        for href in links:
            self.assertEqual(admin.get(href).status_code, 200, href)
        for page, link in (("/admin/funding/allocate", "/admin/funding-pools"), ("/admin/funding/disbursements", "/admin/bank-verification"),
                           ("/admin/funding/disbursements", "/admin/disbursements"), ("/admin/admission-documents", "/admin/admission-templates"),
                           ("/admin/organizations", "/admin/opportunities")):
            self.assertIn(f'href="{link}', admin.get(page).get_data(as_text=True), (page, link))
        support = make_admin("Support").get("/admin/settings").get_data(as_text=True)
        self.assertNotIn("Staff and roles", support)

    def test_students_and_public_pages_have_no_admin_sidebar(self):
        client, _e, _r = register_student()
        self.assertNotIn("asb-sidebar", client.get("/dashboard").get_data(as_text=True))
        self.assertNotIn("asb-sidebar", Client().get("/admin/login").get_data(as_text=True))
        self.assertNotIn("asb-sidebar", Client().get("/").get_data(as_text=True))
        html = make_admin().get("/admin/dashboard").get_data(as_text=True)
        self.assertIn('data-bs-target="#adminSidebar"', html, "mobile menu button")
        self.assertIn('name="viewport"', html)


class DashboardTests(unittest.TestCase):
    def test_six_cards_with_real_values(self):
        submitted()
        admin = make_admin("Super Admin")
        html = admin.get("/admin/dashboard").get_data(as_text=True)
        cards = card_values(html)
        self.assertEqual(list(cards), ["Total Applications", "Applications Awaiting Review", "Documents Awaiting Review",
                                       "Funding Available", "Funding Awaiting Disbursement", "University Admissions Awaiting Review"])
        conn = _db()
        q = lambda sql: conn.execute(sql).fetchone()[0]
        self.assertEqual(cards["Total Applications"], str(q("SELECT COUNT(*) FROM student_applications WHERE status <> 'Draft'")))
        self.assertEqual(cards["Applications Awaiting Review"], str(q("""SELECT COUNT(*) FROM student_applications WHERE status IN ('Submitted','Under Review')
                                                              AND COALESCE(verification_status,'Not Started') <> 'Verified'""")))
        self.assertEqual(cards["University Admissions Awaiting Review"], str(q("""SELECT COUNT(*) FROM student_applications WHERE pathway IN ('international','both')
                              AND status NOT IN ('Draft','Withdrawn') AND admission_status IN ('Submitted','Under Review')""")))
        available = sum(funding.pool_balance(conn, r[0])["available"] for r in conn.execute("SELECT id FROM funding_pools WHERE currency='KES'"))
        self.assertIn(funding.format_amount(available, "KES") if available else "0", cards["Funding Available"])
        self.assertEqual(cards["Documents Awaiting Review"], str(q("""SELECT COUNT(*) FROM application_documents d
            JOIN student_applications a ON a.id=d.application_id WHERE d.status='Pending Review'
            AND a.status NOT IN ('Draft','Withdrawn','Closed','Rejected')""")))
        conn.close()
        for href in ("/admin/applications", "/admin/applications?status=awaiting_review", "/admin/review",
                     "/admin/funding/allocate", "/admin/funding/disbursements?show=awaiting", "/admin/admissions?status=awaiting"):
            self.assertIn(f'href="{href}" data-admin-card', html)
            self.assertEqual(admin.get(href).status_code, 200, href)
        for removed in ("At a glance", "How funding is processed", "Needs your attention"):
            self.assertNotIn(removed, html)

    def test_task_list_reflects_pending_work(self):
        maker, checker = make_admin("Super Admin"), make_admin("Super Admin")
        _c, _e, row = submitted()
        verify_and_approve(maker, row["id"], amount="1000")
        pool = make_pool(maker, cycle_id=isolated_cycle([row["id"]]))
        contribute(maker, pool, "500")  # recorded, not yet verified
        html = checker.get("/admin/dashboard").get_data(as_text=True)
        pending = _one("SELECT COUNT(*) FROM provider_contributions WHERE status='Received' AND verification_status='Unverified'")[0]
        self.assertRegex(html, rf'<span class="asb-task-count">{pending}</span> provider contributions to verify')
        for href in re.findall(r'data-admin-task>.*?href="([^"]+)"', html, re.S):
            self.assertEqual(checker.get(href.replace("&amp;", "&")).status_code, 200, href)
        cid = _one("SELECT id FROM provider_contributions WHERE pool_id=?", (pool,))[0]
        checker.post("/admin/contributions", {"action": "verify", "contribution_id": str(cid)})
        self.assertEqual(_one("SELECT SUM(amount_cents) FROM funding_allocations WHERE application_id=?", (row["id"],))[0], 50000,
                         "v14: verified money is allocated automatically")

    def test_reviewer_dashboard_hides_finance(self):
        html = make_admin("Reviewer").get("/admin/dashboard").get_data(as_text=True)
        main = html.split("<main")[1]
        self.assertNotIn('href="/admin/funding', main)
        self.assertEqual(list(card_values(html)), ["Total Applications", "Applications Awaiting Review", "Documents Awaiting Review", "University Admissions Awaiting Review"],
                         "v27.2: money is shown only to roles that work with it")
        self.assertNotIn("provider contributions to verify", html)


class SimplerPagesTests(unittest.TestCase):
    def test_funding_applications_table_and_summary(self):
        admin = make_admin("Super Admin")
        submitted()
        html = admin.get("/admin/funding").get_data(as_text=True)
        head = re.search(r"<thead><tr>(.*?)</tr></thead>", html, re.S).group(1)
        self.assertEqual([re.sub("<[^>]+>", "", h) for h in re.findall(r"<th[^>]*>.*?</th>", head)],
                         ["Applicant", "Application date", "Approved", "Allocated", "Disbursed", "Status", "Action"])
        for label in ("Total funding received", "Total allocated", "Total disbursed", "Remaining available",
                      "Approved, awaiting allocation"):
            self.assertIn(label, html)
        self.assertIn(">Add Available Funding</a>", html)

    def test_applications_and_university_tables_are_short(self):
        admin = make_admin("Super Admin")
        _c, _e, row = submitted("admission")
        for url, expected in (("/admin/applications", ["Applicant", "Reference", "Opportunity", "Status", "Action"]),
                              ("/admin/admissions?show=all", ["Applicant Name", "Application Reference", "University", "Programme",
                                                              "Verification Status", "Admission Status", "Action"])):
            html = admin.get(url).get_data(as_text=True)
            head = re.search(r"<thead><tr>(.*?)</tr></thead>", html, re.S).group(1)
            self.assertEqual([re.sub("<[^>]+>", "", h) for h in re.findall(r"<th[^>]*>.*?</th>", head)], expected, url)
        self.assertNotIn(row["reference"], admin.get("/admin/admissions").get_data(as_text=True), "v14: verified applicants by default")
        html = admin.get("/admin/admissions?status=awaiting&show=all").get_data(as_text=True)
        self.assertIn(row["reference"], html)
        self.assertNotIn(row["reference"], admin.get("/admin/admissions?status=decision_pending&show=all").get_data(as_text=True))
        tpw.record_submission(admin, row["id"])
        self.assertIn(row["reference"], admin.get("/admin/admissions?status=decision_pending&show=all").get_data(as_text=True))
        for label in ("Awaiting review", "University decision pending", "Admission offers received", "To send to university", "Documents ready to issue", "Documents issued"):
            self.assertIn(label, html)

    def test_admission_documents_page(self):
        admin = make_admin("Super Admin")
        _c, _e, row = submitted("admission")
        admin.post(f"/admin/applications/{row['id']}", {"action": "verification_status", "component_status": "Verified"})
        admin.post(f"/admin/admissions/{row['id']}", {"action": "prepare_document", "document_type": "auto"})
        html = admin.get("/admin/admission-documents?status=Draft").get_data(as_text=True)
        self.assertIn("Amina Wanjiru", html)
        self.assertIn("Ready to issue", html)
        self.assertIn("never an official university letter", html)
        self.assertEqual(admin.get("/admin/admission-documents?status=Issued").status_code, 200)

    def test_contribution_form_marks_required_and_groups_optional(self):
        html = make_admin("Super Admin").get("/admin/contributions").get_data(as_text=True)
        form = html[html.index('id="record"'):]
        self.assertIn('<summary class="small">Optional details</summary>', form)
        optional = form[form.index("Optional details"):form.index("</details>", form.index("Optional details"))]
        for name in ("agreement_reference", "notes", "evidence"):
            self.assertIn(f'name="{name}"', optional)
        for label in ("Funding provider", "Amount", "Contribution reference", "Funding pool"):
            self.assertRegex(form, rf'class="form-label small asb-req"[^>]*>{label}</label>')

    def test_confirmations_and_double_submit_guard(self):
        js = open(os.path.join(ROOT, "static/js/app.js"), encoding="utf-8").read()
        self.assertIn("form.dataset.submitting", js)
        templates = {"templates/admin/allocate_funding.html": "Allocate Funds", "templates/admin/admission_detail.html": "Issue Admission Letter",
                     "templates/applications/admin_detail.html": "Record Payment", "templates/admin/contributions.html": ">Approve</button>"}
        for path, label in templates.items():
            text = open(os.path.join(ROOT, path), encoding="utf-8").read()
            self.assertRegex(text, r'data-confirm="[^"]+"[^>]*>' + re.escape(label.strip(">").replace("</button>", "")), path)


if __name__ == "__main__":
    unittest.main()
