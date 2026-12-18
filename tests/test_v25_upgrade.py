"""v25: applications sent under the v25 passport and visa rules, statuses, staff pages, imports, security, storage and production set-up."""
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import test_platform_workflows as tpw  # noqa: E402
from test_platform_workflows import (Client, _db, _one, _unique, application, complete, make_admin, record_submission,  # noqa: E402
                                     register_student, start, submit, verify_and_approve)
from test_v21_global_scholarships import main_part, page  # noqa: E402
import cycles  # noqa: E402
import database  # noqa: E402
import journey  # noqa: E402

app_module, PROJECT = tpw.app_module, Path(__file__).resolve().parents[1]


def without_travel(slug, send=True):
    client, email, _r = register_student()
    start(client, slug)
    complete(client, slug)
    app_id = application(email)["id"]
    if send:
        submit(client)  # v26: the current rules need the copies, so an application sent under the v25 rules is recreated here
    conn = _db()
    conn.execute("DELETE FROM application_documents WHERE application_id=? AND document_key IN ('passport','student_visa')", (app_id,))
    if send:
        conn.execute("UPDATE student_applications SET document_rules=25 WHERE id=?", (app_id,))
    conn.commit(); conn.close()
    return client, email, app_id


def picture(size=(1400, 900)):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", size, (30, 80, 160)).save(out, "JPEG")
    return out.getvalue()


class PassportAndVisaTests(unittest.TestCase):
    def test_combined_is_submitted_and_funded_without_passport_or_visa(self):
        client, email, app_id = without_travel("both")
        self.assertEqual(application(email)["status"], "Submitted")
        html = main_part(page("/my-dashboard", client))
        self.assertIn("data-placement-waits", html)
        self.assertIn("Your funding application continues without it.", html)
        admin = make_admin()
        verify_and_approve(admin, app_id)
        self.assertEqual(application(email)["funding_status"], "Approved", "the funding part never waits")

    def test_placement_waits_until_the_passport_is_uploaded(self):
        client, email, app_id = without_travel("both")
        admin = make_admin()
        admin.post(f"/admin/applications/{app_id}", {"action": "admission_status", "component_status": "Under Review"})
        prepare = {"action": "admission_status", "component_status": "Preparing University Application"}
        admin.post(f"/admin/applications/{app_id}", prepare)
        self.assertEqual(application(email)["admission_status"], "Under Review")
        self.assertIn("The university part waits for the student&#39;s passport.", page(f"/admin/applications/{app_id}", admin))
        record_submission(admin, app_id)
        self.assertIsNone(_one("SELECT 1 FROM university_submissions WHERE application_id=?", (app_id,)))
        client.upload("passport")  # v26.1: the visa never holds the university part up
        admin.post(f"/admin/applications/{app_id}", prepare)
        self.assertEqual(application(email)["admission_status"], "Preparing University Application")
        record_submission(admin, app_id)
        self.assertEqual(application(email)["admission_status"], "Submitted to University")

    def test_university_admission_still_needs_a_passport_before_submission(self):
        client, email, _a = without_travel("admission", send=False)
        submit(client)
        self.assertEqual(application(email)["status"], "Draft")

    def test_a_passport_uploaded_earlier_for_funding_is_kept(self):
        client, email, app_id = without_travel("funding")
        conn = _db()
        conn.execute("INSERT INTO application_documents(application_id,document_key,original_name,stored_name,mime_type,size_bytes,status) VALUES(?,'passport','old.pdf','x.pdf','application/pdf',1,'Pending Review')", (app_id,))
        conn.commit(); conn.close()
        self.assertIn("Kept on record", page("/application/documents-step", client))
        self.assertEqual(application(email)["status"], "Submitted")


class PlacementStatusTests(unittest.TestCase):
    def test_each_status_needs_its_event(self):
        row = lambda **k: {"status": "Under Review", "admission_status": "Submitted", "final_stage": None, **k}
        for application_, letter, expected in (
                (row(status="Draft", admission_status="Draft"), False, "Draft"), (row(status="Submitted"), False, "Submitted to Africa ScholarBridge"),
                (row(), False, "Under Review"), (row(admission_status="Preparing University Application"), False, "Prepared for University"),
                (row(admission_status="Submitted to University"), False, "Submitted to University"),
                (row(admission_status="University Decision Pending"), False, "Submitted to University"),
                (row(admission_status="Rejected by University"), True, "University Decision Received"),
                (row(admission_status="Accepted by University"), False, "University Decision Received"),
                (row(admission_status="Accepted by University"), True, "Admission Letter Verified"),
                (row(admission_status="Accepted by University", final_stage=journey.FINAL_COMPLETED), True, "Completed"),
                (row(admission_status=None), False, None)):
            self.assertEqual(journey.placement_status(application_, letter), expected)
        self.assertIn("Submitted to Africa ScholarBridge", page("/how-it-works"))


class CalendarTests(unittest.TestCase):
    def test_year_crosses_into_the_next_one_as_one_cycle(self):
        rows = [{"cycle_type": t, "year": 2027, **cycles.default_dates(t, 2027)} for t in ("January", "June")]
        view = cycles.year_view(rows)
        self.assertEqual((view["months"][0], len(view["months"])), ("Nov", 12))
        self.assertEqual([(s["kind"], s["start"], s["length"], s["label"]) for s in view["spans"]],
                         [("apply", 1, 3, "November 2026–January 2027"), ("pay", 4, 3, "February–April 2027"),
                          ("apply", 8, 3, "June–August 2027"), ("pay", 11, 2, "September–October 2027")])
        self.assertIsNone(cycles.year_view([]))


class StaffPageTests(unittest.TestCase):
    def test_support_requests_reach_staff_and_are_followed_up(self):
        subject = _unique("Help ")
        Client().post("/contact", {"name": "Musa", "email": "musa@example.org", "category": "Application Help", "subject": subject, "message": "<b>Please</b> help"})
        about = _unique("Fake fee ")
        Client().post("/scam-alerts", {"opportunity_name": about, "description": "Someone asked me for money"})
        Client().post("/scam-alerts", {"opportunity_name": "empty", "description": " "})
        self.assertIsNone(_one("SELECT 1 FROM scam_reports WHERE opportunity_name='empty'"))
        staff = make_admin("Support")
        html = page("/admin/support", staff)
        self.assertIn(subject, html)
        self.assertIn("&lt;b&gt;Please", html)
        self.assertIn(about, page("/admin/support?kind=scam", staff))
        rid = _one("SELECT id FROM contact_messages WHERE subject=?", (subject,))[0]
        staff.post("/admin/support", {"kind": "contact", "id": rid, "status": "Closed", "staff_note": "Answered by email"})
        self.assertNotIn(subject, page("/admin/support", staff))
        self.assertIn(subject, page("/admin/support?show=Closed", staff))
        self.assertEqual(staff.post("/admin/support", {"id": rid, "status": "Deleted"}).status_code, 400)
        student, _e, _r = register_student()
        self.assertEqual(student.get("/admin/support").status_code, 302)

    def test_dashboard_figures_come_from_the_database(self):
        admin = make_admin()
        read = lambda: dict(re.findall(r"data-admin-figure>\s*<span>([^<]+)</span><strong>([\d,]+)</strong>", page("/admin/dashboard", admin)))
        before = read()
        register_student(); without_travel("both")
        after = read()
        num = lambda d, k: int(d[k].replace(",", ""))
        self.assertEqual(num(after, "Registered students") - num(before, "Registered students"), 2)
        self.assertEqual(num(after, "Combined applications") - num(before, "Combined applications"), 1)
        self.assertEqual(num(after, "Registered students"), _one("SELECT COUNT(*) FROM students")[0])
        for key in ("Approved funding applications", "Pending university decisions", "Completed disbursements", "Open scholarships"):
            self.assertIn(key, after)

    def test_staff_accounts_and_access(self):
        boss, email = make_admin("Super Admin"), _unique("new-staff") + "@example.org"
        form = {"action": "add", "full_name": "Grace Njeri", "email": email, "admin_role": "Reviewer", "password": "short"}
        boss.post("/admin/team", form)
        self.assertIsNone(_one("SELECT 1 FROM users WHERE email=?", (email,)))
        boss.post("/admin/team", {**form, "password": "first-password-1"})
        login = lambda pw: (lambda c: (c, c.post("/admin/login", {"email": email, "password": pw})))(Client())
        grace, r = login("first-password-1")
        self.assertIn("/admin/dashboard", r.headers["Location"])
        grace.keep_token()
        self.assertEqual(grace.get("/admin/team").status_code, 403)
        self.assertEqual(grace.post("/admin/team", form).status_code, 403, "only a Super Admin adds staff")
        other, _r = login("first-password-1")
        grace.post("/admin/my-account", {"current_password": "first-password-1", "new_password": "second-password-2", "confirm_password": "second-password-2"})
        self.assertEqual(grace.get("/admin/dashboard").status_code, 200)
        self.assertEqual(other.get("/admin/dashboard").status_code, 302, "other devices are signed out")
        aid = _one("SELECT a.id FROM admins a JOIN users u ON u.id=a.user_id WHERE u.email=?", (email,))[0]
        boss.post("/admin/team", {"admin_id": aid, "admin_role": "Reviewer", "access": "off"})
        self.assertEqual(grace.get("/admin/dashboard").status_code, 302, "access ends at once")
        self.assertNotIn("/admin/dashboard", login("second-password-2")[1].headers["Location"])
        boss.post("/admin/team", {"admin_id": aid, "admin_role": "Reviewer", "access": "on"})
        self.assertIn("/admin/dashboard", login("second-password-2")[1].headers["Location"])
        me = _one("SELECT id FROM admins ORDER BY id DESC")[0]
        self.assertTrue(me)

    def test_student_interest_list(self):
        client, email, _r = register_student()
        opp = _one("SELECT id FROM funding_opportunities WHERE seed_key='clarendon'")[0]
        client.post(f"/scholarships/{opp}/interest", {"understood": "yes"})
        html = page("/admin/scholarship-interest?q=" + email, make_admin("Support"))
        self.assertIn(email, html)
        self.assertIn("It is not an application", html)
        self.assertEqual(client.get("/admin/scholarship-interest").status_code, 302)


class ScholarshipFileTests(unittest.TestCase):
    def send(self, admin, text):
        return admin.c.post("/admin/opportunities/import", data={"csrf_token": "test-token", "file": (io.BytesIO(text.encode()), "s.csv")},
                            content_type="multipart/form-data")

    def test_import_waits_for_verification_and_never_half_finishes(self):
        admin = make_admin()
        provider, title = _one("SELECT name FROM organizations WHERE COALESCE(is_platform,0)=0 ORDER BY id LIMIT 1")[0], _unique("Baobab Award ")
        head = "provider,title,funding_level,open_date,close_date,study_destination\n"
        find = lambda: _one("SELECT * FROM funding_opportunities WHERE title=?", (title,))
        self.send(admin, head + f'"{provider}","{title}",Fully funded,2026-11-01,2027-02-01,Ghana\n"Nobody Known","X",,,,\n')
        self.assertIsNone(find(), "one bad line refuses the file")
        self.send(admin, head + f'"{provider}","{title}",Fully funded,2027-02-01,2026-11-01,Ghana\n')
        self.assertIsNone(find())
        self.send(admin, head + f'"{provider}","{title}",Fully funded,2026-11-01,2027-02-01,Ghana\n')
        row = find()
        self.assertEqual((row["verification_status"], row["study_destination"]), ("Pending", "Ghana"))
        self.assertEqual(Client().get(f"/scholarships/{row['id']}").status_code, 404, "not public before staff verify it")
        self.send(admin, head + f'"{provider}","{title}",,,2027-03-01,\n')
        self.assertEqual((find()["close_date"], find()["study_destination"]), ("2027-03-01", "Ghana"), "blank cells erase nothing")
        csv = admin.get("/admin/opportunities/export.csv")
        self.assertIn(title, csv.get_data(as_text=True))
        self.assertEqual(make_admin("Reviewer").get("/admin/opportunities/export.csv").status_code, 403)

    def test_no_provider_address_on_any_student_page(self):
        rows = _db().execute("SELECT id, application_url, verification_source FROM funding_opportunities WHERE verification_status='Verified' AND seed_key IS NOT NULL").fetchall()
        for url in ["/", "/scholarships", "/scholarships/providers"] + [f"/scholarships/{r['id']}" for r in rows]:
            self.assertEqual(re.findall(r'href="(https?:[^"]+)"', page(url).split("<body>")[1]), [], url)

    def test_no_university_address_on_student_pages(self):
        rows = _db().execute("SELECT id FROM universities WHERE admission_url IS NOT NULL ORDER BY id LIMIT 25").fetchall()
        for url in ["/universities"] + [f"/universities/{r['id']}" for r in rows]:
            self.assertEqual(re.findall(r'href="(https?:[^"]+)"', page(url).split("<body>")[1]), [], url)

    def test_search_filters_and_region(self):
        html = page("/scholarships?region=Oceania&country=")
        everything = page("/scholarships?country=")
        self.assertTrue(0 < html.count("data-scholarship-card") < everything.count("data-scholarship-card"))
        self.assertEqual(set(re.findall(r"data-scholarship-status>([^<]+)<", everything)), {"OPEN"})


class PictureTests(unittest.TestCase):
    def test_homepage_photograph_is_stored_with_the_uploads(self):
        admin = make_admin()
        post = lambda **kw: admin.c.post("/admin/site-content", data={"csrf_token": "test-token", "action": "picture", "slot": "campus", **kw}, content_type="multipart/form-data")
        post(picture=(io.BytesIO(picture()), "a.jpg"), alt="Students in a library")
        self.assertNotIn("Students in a library", page("/"), "the right to publish must be confirmed")
        post(picture=(io.BytesIO(b"<script>alert(1)</script>"), "a.jpg"), alt="Students in a library", rights="yes")
        self.assertNotIn("Students in a library", page("/"))
        post(picture=(io.BytesIO(picture()), "a.jpg"), alt="Students in a library", rights="yes")
        src = re.search(r'src="(/media/site/[0-9a-f]{32}\.webp)" alt="Students in a library"', page("/")).group(1)
        r = Client().get(src)
        self.assertEqual((r.status_code, r.mimetype), (200, "image/webp"))
        self.assertTrue((Path(app_module.UPLOAD_ROOT) / "public_images" / "site" / src.split("/")[-1]).is_file())
        for bad in ("/media/site/../../student_applications/x.webp", "/media/site/secret.pdf", "/media/student_applications/" + "a" * 32 + ".webp"):
            self.assertEqual(Client().get(bad).status_code, 404)
        post(remove="yes")
        self.assertNotIn("/media/site/", page("/"))


class SecurityTests(unittest.TestCase):
    def test_password_change_signs_out_other_devices(self):
        client, email, _r = register_student()
        second = Client(); second.post("/login", {"email": email, "password": "student-pass-1"}); second.keep_token()
        self.assertEqual(second.get("/my-dashboard").status_code, 200)
        client.post("/account/password", {"current_password": "student-pass-1", "new_password": "another-pass-2", "confirm_password": "another-pass-2"})
        self.assertEqual(client.get("/my-dashboard").status_code, 200)
        self.assertEqual(second.get("/my-dashboard").status_code, 302)

    def test_scripts_need_the_one_time_value(self):
        client, _e, _a = without_travel("funding", send=False)
        values = set()
        for url in ("/application/form?step=academic", "/application/bank-details"):
            r = client.get(url)
            policy = r.headers["Content-Security-Policy"]
            nonce = re.search(r"script-src 'self' 'nonce-([\w-]+)'", policy).group(1)
            values.add(nonce)
            html = r.get_data(as_text=True)
            for attrs in re.findall(r"<script([^>]*)>", html):
                self.assertTrue("src=" in attrs or f'nonce="{nonce}"' in attrs, attrs)
        self.assertEqual(len(values), 2)
        for path in (PROJECT / "templates").rglob("*.html"):
            self.assertNotRegex(path.read_text(encoding="utf-8"), r'\son(click|change|submit|load|input)="|href="javascript:', path.name)

    def test_open_forms_are_limited(self):
        app_module.app.config["TEST_FORM_LIMITS"] = True
        try:
            c, codes = Client(), []
            before = _one("SELECT COUNT(*) FROM contact_messages")[0]
            with mock.patch.dict(app_module._FORM_LIMITS, {"contact": 3}):
                for n in range(5):
                    c.post("/contact", {"name": "A", "email": "a@example.org", "message": f"m{n}"})
            self.assertEqual(_one("SELECT COUNT(*) FROM contact_messages")[0] - before, 3)
        finally:
            app_module.app.config.pop("TEST_FORM_LIMITS")
            conn = _db(); conn.execute("DELETE FROM login_rate_limit_attempts"); conn.commit(); conn.close()

    def test_students_cannot_open_each_others_files(self):
        one, email, _a = without_travel("both")
        two, _e2, _a2 = without_travel("funding")
        doc = _one("SELECT id FROM application_documents WHERE application_id=? LIMIT 1", (application(email)["id"],))[0]
        self.assertEqual(one.get(f"/application/documents/{doc}").status_code, 200)
        self.assertIn(two.get(f"/application/documents/{doc}").status_code, (403, 404))
        self.assertEqual(Client().get(f"/application/documents/{doc}").status_code, 302)

    def test_every_staff_page_is_closed_to_visitors_and_students(self):
        student, _e, _r = register_student()
        for rule in app_module.app.url_map.iter_rules():
            if not str(rule).startswith("/admin") or rule.endpoint in ("admin_login",):
                continue
            url = re.sub(r"<(?:int:)?\w+>", "1", str(rule))
            for who in (Client(), student):
                for method in rule.methods & {"GET", "POST"}:
                    r = who.get(url) if method == "GET" else who.post(url)
                    self.assertEqual((r.status_code, r.headers.get("Location")), (302, "/admin/login"), (method, url))

    def test_reviewers_and_support_cannot_reach_money_or_settings(self):
        for role in ("Reviewer", "Support"):
            staff = make_admin(role)
            for url in ("/admin/funding", "/admin/funding/allocate", "/admin/funding/disbursements", "/admin/contributions", "/admin/funding-pools",
                        "/admin/bank-verification", "/admin/team", "/admin/site-content", "/admin/reports", "/admin/audit-logs", "/admin/opportunities"):
                self.assertEqual(staff.get(url).status_code, 403, (role, url))

    def test_posts_without_the_form_token_are_refused(self):
        student, _e, _r = register_student()
        for url in ("/contact", "/login", "/register", "/application/submit", "/admin/team", "/admin/support"):
            self.assertEqual(student.c.post(url, data={"email": "x"}).status_code, 400, url)

    def test_health_check(self):
        r = Client().get("/healthz")
        self.assertEqual((r.status_code, r.get_json()), (200, {"status": "ok"}))
        with mock.patch.object(app_module.os, "access", return_value=False):
            self.assertEqual(Client().get("/healthz").status_code, 503)


class EmailTests(unittest.TestCase):
    def test_staff_are_told_without_student_details(self):
        sent = []
        with mock.patch.object(app_module.email_lib, "send_email", side_effect=lambda *a, html=None: (sent.append(a), (True, None))[1]), \
                mock.patch.object(app_module.email_lib, "is_configured", return_value=True), \
                mock.patch.dict(os.environ, {"STAFF_NOTIFICATION_EMAIL": "team@example.org"}):
            _c, email, _a = without_travel("funding")
        staff = [s for s in sent if s[0] == "team@example.org"]
        self.assertEqual(len(staff), 1)
        self.assertNotIn(email, " ".join(staff[0]))
        self.assertTrue(any(s[0] == email for s in sent))


class UpgradeAndRecoveryTests(unittest.TestCase):
    def run_py(self, code, env):
        return subprocess.run([sys.executable, "-c", code], cwd=PROJECT, env={**os.environ, **env}, capture_output=True, text=True, timeout=180)

    def test_upgrade_keeps_a_copy_once_and_restore_brings_everything_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"DATABASE_PATH": os.path.join(tmp, "db", "site.db"), "UPLOAD_ROOT": os.path.join(tmp, "up"), "BACKUP_DIR": os.path.join(tmp, "bk"), "BACKUP_KEY_FILE": os.path.join(tmp, "backup.key")}
            setup = "import database; database.init_db(); c=database.get_db(); c.execute(\"DELETE FROM app_settings WHERE key='schema_release'\"); c.execute(\"INSERT INTO users(email,password_hash,role) VALUES('old@example.org','h','student')\"); c.commit()"
            self.assertEqual(self.run_py(setup, env).returncode, 0)
            copy = os.path.join(tmp, "db", "before-upgrade", f"scholarbridge-before-{database.SCHEMA_RELEASE}.db")
            self.assertFalse(os.path.exists(copy), "a new database has nothing to copy")
            for _ in range(2):
                self.assertEqual(self.run_py("import database; database.init_db()", env).returncode, 0)
            conn = sqlite3.connect(copy)
            self.assertEqual(conn.execute("SELECT email FROM users").fetchall(), [("old@example.org",)]); conn.close()
            os.makedirs(env["UPLOAD_ROOT"], exist_ok=True)
            Path(env["UPLOAD_ROOT"], "id.pdf").write_bytes(b"%PDF-1")
            run = lambda *a: subprocess.run([sys.executable, *a], cwd=PROJECT, env={**os.environ, **env}, capture_output=True, text=True, timeout=180)
            self.assertEqual(run("backup_data.py").returncode, 0)
            backup = str(next(Path(env["BACKUP_DIR"]).glob("*.asb")))
            self.run_py("import database; c=database.get_db(); c.execute('DELETE FROM users'); c.commit()", env)
            os.remove(os.path.join(env["UPLOAD_ROOT"], "id.pdf"))
            refused = run("restore_data.py", backup)
            self.assertEqual(refused.returncode, 1, "needs --yes")
            done = run("restore_data.py", backup, "--yes")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            conn = sqlite3.connect(env["DATABASE_PATH"])
            self.assertEqual(conn.execute("SELECT email FROM users").fetchall(), [("old@example.org",)]); conn.close()
            self.assertTrue(os.path.exists(os.path.join(env["UPLOAD_ROOT"], "id.pdf")))
            self.assertTrue(list(Path(tmp, "db").glob("site.db.replaced-*")), "the replaced database is kept")

    def test_daily_backup_is_due_once_a_day(self):
        import backup_data
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(backup_data.backup_is_due(tmp))
            self.assertTrue(backup_data.backup_is_due(os.path.join(tmp, "missing")))
            path = os.path.join(tmp, "scholarbridge-backup-x.zip")
            Path(path).write_bytes(b"x")
            made = os.path.getmtime(path)
            self.assertFalse(backup_data.backup_is_due(tmp, now=made + 3600))
            self.assertTrue(backup_data.backup_is_due(tmp, now=made + 25 * 3600))

    def test_production_refuses_to_start_without_its_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = {"APP_ENV": "production", "DATABASE_PATH": os.path.join(tmp, "a.db"), "UPLOAD_ROOT": os.path.join(tmp, "up"), "FLASK_DEBUG": "0"}
            from cryptography.fernet import Fernet
            good = {**base, "SECRET_KEY": "k" * 40, "BANK_DATA_ENCRYPTION_KEY": Fernet.generate_key().decode()}
            self.assertNotEqual(self.run_py("import wsgi", {**good, "SECRET_KEY": ""}).returncode, 0)
            self.assertNotEqual(self.run_py("import wsgi", {**good, "BANK_DATA_ENCRYPTION_KEY": ""}).returncode, 0)
            r = self.run_py("import wsgi; a=wsgi.app; print(a.debug, a.config['SESSION_COOKIE_SECURE'], a.test_client().get('/healthz').status_code)", good)
            self.assertEqual(r.stdout.split()[-3:], ["False", "True", "200"], r.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
