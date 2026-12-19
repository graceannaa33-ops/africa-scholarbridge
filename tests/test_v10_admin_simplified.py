"""v10 tests: simpler admin dashboard, grouped admin menu, quick views and a next-step hint."""
import re
import unittest

import test_platform_workflows as tpw
from test_platform_workflows import application, complete, make_admin, register_student, start, submit, verify_and_approve
from test_v5_centralized_workflow import V5Base


def submitted(slug="funding"):
    client, email, _ = register_student()
    start(client, slug)
    complete(client, slug)
    submit(client)
    return client, email, application(email)


class AdminDashboardTests(V5Base):
    # v12 replaced the v10 dashboard and grouped top menu with summary cards, a to-do list and a sidebar;
    # the v12 tests (test_v12_admin_dashboard.py) cover them. This keeps the v10 intent: what needs
    # attention is shown with links to the matching filtered list.
    def test_dashboard_shows_what_needs_attention(self):
        _c, _e, row = submitted()
        admin = make_admin()
        html = tpw._main(admin.get("/admin/dashboard").get_data(as_text=True))
        self.assertIn("To do", html)
        self.assertIn("applications awaiting review", html.lower())
        self.assertIn('href="/admin/applications?status=awaiting_review"', html)
        listing = admin.get("/admin/applications?status=awaiting_review").get_data(as_text=True)
        self.assertIn(row["reference"], listing)

    def test_menu_respects_permissions(self):
        reviewer = make_admin("Reviewer").get("/admin/dashboard").get_data(as_text=True)
        self.assertNotIn("Provider Contributions", reviewer)
        self.assertNotIn('href="/admin/team"', reviewer)


class ApplicationScreensTests(V5Base):
    def test_list_quick_views_and_more_filters(self):
        _c, _e, row = submitted()
        admin = make_admin()
        html = admin.get("/admin/applications").get_data(as_text=True)
        for tab in ("To review &amp; verify", "Waiting for student", "Funding decision needed", "Approved — to be paid"):
            self.assertIn(tab, html)
        self.assertIn("<summary class=\"small\">More filters</summary>", html)
        self.assertIn(f'href="/admin/applications/{row["id"]}"', html)
        verify = admin.post(f"/admin/applications/{row['id']}", {"action": "verification_status", "component_status": "Verified"})
        self.assertIn(row["reference"], admin.get("/admin/applications?status=funding_decision").get_data(as_text=True))

    def test_next_step_hint_follows_the_record(self):
        _c, _e, row = submitted()
        admin = make_admin()
        page = lambda: re.search(r"<strong>Next step:</strong> ([^<]+)</div>", admin.get(f"/admin/applications/{row['id']}").get_data(as_text=True)).group(1)
        self.assertIn("record the staff verification", page())
        admin.post(f"/admin/applications/{row['id']}", {"action": "verification_status", "component_status": "Verified"})
        self.assertIn("Record the funding decision", page())
        verify_and_approve(admin, row["id"])
        self.assertIn("documents that are waiting", page())  # v27.2: unreviewed documents are work for staff, so they come first
        for (doc,) in [tuple(r) for r in tpw._db().execute("SELECT id FROM application_documents WHERE application_id=? AND status='Pending Review'", (row["id"],))]:
            admin.post(f"/admin/applications/{row['id']}", {"action": "document", "document_id": str(doc), "document_status": "Verified"})
        self.assertIn("funding queue", page())  # v11: allocation runs from the chronological queue
        detail = admin.get(f"/admin/applications/{row['id']}").get_data(as_text=True)
        self.assertIn("Application answers", detail)
        self.assertIn("Request corrections or change status", detail)


if __name__ == "__main__":
    unittest.main()
