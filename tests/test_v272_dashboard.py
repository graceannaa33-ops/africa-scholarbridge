"""v27.2: the staff dashboard. One rule for the next step, only the work of the role, overdue work, updates without reload."""
import os
import re
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, _db, _one, make_admin, record_submission, verify_and_approve  # noqa: E402
from test_v12_admin_dashboard import sidebar, submitted  # noqa: E402
from test_v17_student_journey import student  # noqa: E402
from test_v21_global_scholarships import page  # noqa: E402
from test_v26_production import run_sql  # noqa: E402
import permissions  # noqa: E402
import work_steps as ws  # noqa: E402

ROLES = permissions.ADMIN_ROLES


def step(app_id):
    return _one(f"SELECT {ws.NEXT_SQL} FROM student_applications a WHERE a.id=?", (app_id,))[0]


def counts():
    conn = _db()
    rows = [r[0] for r in conn.execute(f"SELECT {ws.NEXT_SQL} FROM student_applications a")]
    conn.close()
    return {g: sum(ws.STEPS[r][0] == g for r in rows) for g in (ws.ACTION, ws.WAITING, ws.FINISHED)}


class StepTests(unittest.TestCase):
    def test_every_step_is_complete(self):
        self.assertEqual(set(re.findall(r"(?:THEN|ELSE) '(\w+)'", ws.NEXT_SQL)), set(ws.STEPS))
        for key, (group, needs, short, full, button, _where) in ws.STEPS.items():
            self.assertTrue(short and full, key)
            self.assertEqual(group == ws.ACTION, bool(button and needs), key)
            self.assertIn(needs, (None, *permissions.PERMISSIONS), key)
        for perm, _text in ws.ABILITIES:
            self.assertIn(perm, permissions.PERMISSIONS)

    def test_funding_application_from_start_to_queue(self):
        admin = make_admin()
        _c, _e, row = submitted()
        self.assertEqual(step(row["id"]), "verify")
        path = f"/admin/applications/{row['id']}"
        admin.post(path, {"action": "status", "status": "Additional Information Required", "note": "Please explain"})
        self.assertEqual(step(row["id"]), "student")
        run_sql("UPDATE student_applications SET status='Under Review' WHERE id=?", (row["id"],))
        admin.post(path, {"action": "verification_status", "component_status": "Verified"})
        self.assertEqual(step(row["id"]), "funding")
        verify_and_approve(admin, row["id"], amount="1000")
        run_sql("UPDATE application_documents SET status='Verified' WHERE application_id=?", (row["id"],))
        self.assertIn(step(row["id"]), ("queue", "bank", "pay"))

    def test_university_application(self):
        admin = make_admin()
        _c, _e, app_id = student()
        set_ = lambda **v: run_sql(f"UPDATE student_applications SET {', '.join(k + '=?' for k in v)} WHERE id=?", (*v.values(), app_id))
        run_sql("UPDATE application_documents SET status='Verified' WHERE application_id=?", (app_id,))
        set_(verification_status="Verified", admission_status="Submitted")
        self.assertEqual(step(app_id), "admission")
        self.assertIn(f'href="/admin/admissions/{app_id}" data-next-link', page(f"/admin/applications/{app_id}", admin))
        record_submission(admin, app_id)
        self.assertEqual(step(app_id), "university")
        run_sql("UPDATE application_documents SET status='Pending Review' WHERE id=(SELECT MIN(id) FROM application_documents WHERE application_id=?)", (app_id,))
        self.assertEqual(step(app_id), "documents", "a new document is work for staff, also while the university decides")
        set_(status="Closed")
        self.assertEqual(step(app_id), "finished")

    def test_a_combined_application_waiting_for_money_still_shows_its_university_work(self):
        _c, _e, app_id = student("both")
        run_sql("UPDATE student_applications SET verification_status='Verified', funding_status='Approved', admission_status='Submitted' WHERE id=?", (app_id,))
        self.assertEqual(step(app_id), "admission")

    def test_waiting_time(self):
        now = datetime(2026, 12, 19, 12)
        self.assertEqual([ws.days_since(t, now) for t in ("2026-12-19 11:00:00", "2026-12-18 11:00:00", "2026-12-09T12:00:00+00:00", "", None, "soon")], [0, 1, 10, 0, 0, 0])


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_client, cls.old_email, cls.old = submitted()
        run_sql("UPDATE student_applications SET submitted_at='2001-01-01 08:00:00' WHERE id=?", (cls.old["id"],))
        student("both")

    def test_attention_comes_first_and_overdue_work_is_marked(self):
        html = page("/admin/dashboard", make_admin())
        order = [html.index(x) for x in ("data-attention", "data-to-open", "data-standing", "data-done", "data-admin-card")]
        self.assertEqual(order, sorted(order))
        self.assertEqual(re.findall(r'data-open-application="([^"]+)"', html)[0], self.old["reference"], "the longest waiting first")
        tasks = re.findall(r'data-admin-task>(.*?)</li>', html, re.S)
        late = ["data-overdue" in t for t in tasks]
        self.assertTrue(late[0])
        self.assertEqual(late, sorted(late, reverse=True))

    def test_the_numbers_are_the_ones_in_the_database(self):
        admin = make_admin()
        html = page("/admin/dashboard", admin)
        shown = {k: int(v.replace(",", "")) for k, v in re.findall(r'data-standing="(\w+)"><span>[^<]+</span><strong>([\d,]+)<', html)}
        self.assertEqual(shown, counts())
        for view, n in shown.items():
            listing = page(f"/admin/applications?view={view}", admin)
            steps = re.findall(r'data-row-step="(\w+)"', listing)
            self.assertEqual(len(steps), min(n, 500))
            self.assertEqual({ws.STEPS[k][0] for k in steps} - {view}, set())

    def test_the_three_places_agree(self):
        admin = make_admin()
        for ref, key in re.findall(r'data-open-application="([^"]+)" data-step="(\w+)"', page("/admin/dashboard", admin)):
            app_id = _one("SELECT id FROM student_applications WHERE reference=?", (ref,))[0]
            detail = page(f"/admin/applications/{app_id}", admin)
            self.assertIn(ws.STEPS[key][3].replace("'", "&#39;"), detail)
            self.assertIn(f'data-row-step="{key}"', page(f"/admin/applications?q={ref}", admin))

    def test_every_role_sees_its_own_work_and_every_link_opens(self):
        for role in ROLES:
            with self.subTest(role=role):
                admin = make_admin(role)
                html = page("/admin/dashboard", admin).split("<main")[1]
                for href in set(re.findall(r'href="(/admin[^"#]*)', html)):
                    self.assertEqual(admin.get(href.replace("&amp;", "&")).status_code, 200, (role, href))
                for key in re.findall(r'data-step="(\w+)"', html):
                    self.assertTrue(permissions.has_permission(role, ws.STEPS[key][1]), (role, key))
                can = re.search(r"data-can>(.*?)</ul>", html, re.S).group(1)
                for perm, text in ws.ABILITIES:
                    self.assertEqual(text in can, permissions.has_permission(role, perm), (role, perm))
                for words, perm in (("university decisions pending", "manage_admissions"), ("applications to send to universities", "manage_admissions"), ("admission documents awaiting issue", "issue_admission_documents")):
                    self.assertTrue(words not in html or permissions.has_permission(role, perm), (role, words))
                finance = permissions.has_permission(role, "manage_funding")
                self.assertEqual("Funding Available" in html, finance, role)
                self.assertEqual("Staff and Roles" in page("/admin/dashboard", admin), role == "Super Admin", role)
                self.assertEqual("data-to-open" in html, role != "Support", role)

    def test_support_is_not_offered_decisions(self):
        support = make_admin("Support")
        detail = page(f"/admin/applications/{self.old['id']}", support)
        self.assertIn("data-next-other", detail)
        self.assertNotIn("data-next-link", detail)
        before = tuple(_one("SELECT status, verification_status FROM student_applications WHERE id=?", (self.old["id"],)))
        self.assertEqual(support.post(f"/admin/applications/{self.old['id']}", {"action": "verification_status", "component_status": "Verified"}).status_code, 403)
        self.assertEqual(tuple(_one("SELECT status, verification_status FROM student_applications WHERE id=?", (self.old["id"],))), before)

    def test_notifications_follow_the_role_and_nobody_clears_those_of_others(self):
        run_sql("UPDATE admin_notifications SET is_read=1")
        run_sql("INSERT INTO admin_notifications(message,link) VALUES('Money batch waiting','/admin/funding/allocate')")
        run_sql("INSERT INTO admin_notifications(message,link) VALUES('A message came','/admin/messages')")
        run_sql("INSERT INTO admin_notifications(message,link) VALUES('Strange link','/nowhere')")
        support, boss = make_admin("Support"), make_admin("Super Admin")
        html = page("/admin/dashboard", support)
        self.assertIn("A message came", html)
        self.assertNotIn("Money batch waiting", html)
        self.assertNotIn("Strange link", html)
        support.post("/admin/notifications/mark-read")
        html = page("/admin/dashboard", boss)
        self.assertIn("Money batch waiting", html)
        self.assertNotIn("A message came", html)

    def test_my_completed_work_is_only_mine(self):
        me, other = make_admin("Reviewer"), make_admin("Reviewer")
        _c, _e, row = submitted()
        self.assertIn("Nothing recorded yet", page("/admin/dashboard", me))
        me.post(f"/admin/applications/{row['id']}", {"action": "verification_status", "component_status": "Verified"})
        html = page("/admin/dashboard", me)
        self.assertIn("Verification recorded", html)
        self.assertIn(row["reference"], html[html.index("data-done"):html.index("note-title")])
        self.assertIn("Nothing recorded yet", page("/admin/dashboard", other))

    def test_looking_changes_nothing(self):
        state = lambda: [tuple(r) for r in _db().execute("SELECT id,status,verification_status,funding_status,admission_status,updated_at FROM student_applications ORDER BY id")]
        documents = lambda: [tuple(r) for r in _db().execute("SELECT id,status FROM application_documents ORDER BY id")]
        before = state(), documents()
        for role in ROLES:
            admin = make_admin(role)
            for path in ("/admin/dashboard", "/admin/dashboard?part=live", "/admin/applications?view=action"):
                page(path, admin)
        self.assertEqual((state(), documents()), before)

    def test_live_part(self):
        admin = make_admin("Reviewer")
        r = admin.get("/admin/dashboard?part=live")
        html = r.get_data(as_text=True)
        self.assertEqual((r.status_code, r.headers["X-Dashboard"], r.headers["Cache-Control"]), (200, "live", "private, no-store"))
        self.assertNotIn("<html", html)
        self.assertNotIn("Set-Cookie", r.headers, "updating in the background does not extend the login")
        self.assertIn(self.old["reference"], html)
        _c, _e, row = submitted()
        run_sql("UPDATE student_applications SET submitted_at='2000-06-01 08:00:00' WHERE id=?", (row["id"],))
        self.assertIn(row["reference"], admin.get("/admin/dashboard?part=live").get_data(as_text=True), "new work appears")
        out = Client().get("/admin/dashboard?part=live")
        self.assertEqual(out.status_code, 302)
        self.assertNotIn("X-Dashboard", out.headers)


class ListAndMenuTests(unittest.TestCase):
    def test_sorting(self):
        admin = make_admin()
        submitted(); submitted("admission")
        for sort, column in (("newest", "submitted_at DESC, id DESC"), ("name", "full_name COLLATE NOCASE, id")):
            shown = re.findall(r'href="/admin/applications/(\d+)"', page(f"/admin/applications?sort={sort}", admin))
            conn = _db()
            wanted = [str(r[0]) for r in conn.execute(f"SELECT id FROM (SELECT a.*, s.full_name FROM student_applications a JOIN students s ON s.id=a.student_id) ORDER BY {column} LIMIT 500")]
            conn.close()
            self.assertEqual(shown, wanted, sort)
        for bad in ("id;DROP TABLE users", "'"):
            self.assertEqual(admin.get("/admin/applications", query_string={"sort": bad, "view": bad}).status_code, 200)

    def test_filters_work_together_with_the_view(self):
        admin = make_admin()
        _c, _e, row = submitted()
        html = page(f"/admin/applications?view=action&q={row['reference']}", admin)
        self.assertIn(row["reference"], html)
        self.assertIn('name="view" value="action"', html)
        self.assertNotIn(row["reference"], page(f"/admin/applications?view=finished&q={row['reference']}", admin).split("<tbody>")[1])

    def test_only_the_part_of_the_menu_in_use_is_open(self):
        admin = make_admin()
        for path, title in (("/admin/messages", "Students"), ("/admin/team", "Administration"), ("/admin/dashboard", None)):
            groups = re.findall(r'<details class="asb-side-group" (open)?>.*?asb-sidebar-title">([^<]+)<', page(path, admin), re.S)
            self.assertEqual([t for o, t in groups if o], ["Overview"] + ([title] if title else []), path)
        self.assertEqual(len(sidebar(page("/admin/dashboard", admin))[0]), 6)


if __name__ == "__main__":
    unittest.main()
