"""v27.4.1: one student can apply for all three opportunities; each application lives on its own."""
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_platform_workflows as tpw  # noqa: E402
from test_platform_workflows import _db, _one, complete, make_admin, register_student, start, submit, where  # noqa: E402
import app as app_module  # noqa: E402
import cycles as cycles_lib  # noqa: E402
import database  # noqa: E402
import funding  # noqa: E402

ROOT = os.path.dirname(os.path.abspath(app_module.__file__))
CODES = {"funding": "funding", "admission": "international", "both": "both"}
YES = {"declaration_accuracy": "yes", "declaration_guarantee": "yes", "declaration_consent": "yes"}


class At:
    """The student's browser on the pages of one application: every address names it, as the site's own links do."""

    def __init__(self, client, app_id):
        self.client, self.id, self.c = client, app_id, client.c

    def url(self, url):
        return url + ("&" if "?" in url else "?") + f"application={self.id}"

    def get(self, url, **kw):
        return self.client.get(self.url(url), **kw)

    def post(self, url, data=None, **kw):
        return self.client.post(self.url(url), data, **kw)

    def upload(self, key, content=None, name=None):
        import io
        return self.c.post(self.url("/application/documents"), content_type="multipart/form-data",
                           data={"csrf_token": "test-token", "document_key": key, "document": (io.BytesIO(content or tpw._pdf_bytes()), name or key + ".pdf")})


def text(client, url):
    r = client.get(url)
    assert r.status_code == 200, (url, r.status_code)
    return r.get_data(as_text=True)


def rows(email):
    conn = _db()
    found = conn.execute("""SELECT a.* FROM student_applications a JOIN students s ON s.id=a.student_id JOIN users u ON u.id=s.user_id
                            WHERE u.email=? ORDER BY a.id""", (email,)).fetchall()
    conn.close()
    return found


def apply_for(client, email, slug, send=True):
    """Exactly what a student does: the button on the dashboard, the form, the submit button."""
    start(client, slug)
    row = next(r for r in rows(email) if r["pathway"] == CODES[slug])
    mine = At(client, row["id"])
    complete(mine, slug)
    if send:
        r = submit(mine)
        assert where(r).endswith("/dashboard"), r.headers["Location"]
    return mine


def cards(html):
    """{opportunity: its card} from a dashboard."""
    parts = re.split(r'data-opportunity="(\w+)"', html)[1:]
    return dict(zip(parts[::2], parts[1::2]))


def run_sql(sql, args=()):
    conn = _db()
    try:
        conn.execute("PRAGMA foreign_keys = ON"); conn.execute(sql, args); conn.commit()
    finally:
        conn.close()


class AllThreeTests(unittest.TestCase):
    def test_one_student_applies_for_all_three_in_any_order(self):
        for order in (("funding", "admission", "both"), ("both", "admission", "funding")):
            client, email, _ = register_student()
            for n, slug in enumerate(order, 1):
                done = apply_for(client, email, slug)
                self.assertEqual([r["status"] for r in rows(email)], ["Submitted"] * n, f"{slug} as number {n}")
                html = text(client, f"/dashboard?application={done.id}")
                self.assertIn("data-submitted", html)
                self.assertIn("Return to My Dashboard", html)
                self.assertEqual("data-apply-next" in html, n < 3, "the rest is offered straight away")
            mine = rows(email)
            self.assertEqual({r["pathway"] for r in mine}, set(CODES.values()))
            self.assertEqual(len({r["reference"] for r in mine}), 3)
            self.assertTrue(all(r["submitted_at"] for r in mine))
            html = text(client, "/my-dashboard")
            for slug, card in cards(html).items():
                row = next(r for r in mine if r["pathway"] == CODES[slug])
                self.assertIn(row["reference"], card)
                self.assertIn(row["submitted_at"][:10], card)
                self.assertIn(f'href="/dashboard?application={row["id"]}"', card)

    def test_the_dashboard_always_shows_the_three(self):
        client, email, _ = register_student()
        for page in ("/my-dashboard", "/dashboard"):
            self.assertEqual(set(cards(text(client, page))), set(CODES), page)
        apply_for(client, email, "funding")
        for page in ("/my-dashboard", "/dashboard"):
            card = cards(text(client, page))
            self.assertEqual(set(card), set(CODES), page)
            for slug in ("admission", "both"):
                self.assertIn("Start application", card[slug])
                self.assertIn(f'href="/apply/start/{slug}"', card[slug])
            self.assertIn("View application", card["funding"])
        html = text(client, "/apply")
        self.assertEqual(html.count("data-type-option"), 3, "the Apply page offers all three as well")

    def test_no_status_of_one_application_blocks_another(self):
        for status in funding.APPLICATION_STATUSES:
            client, email, _ = register_student()
            start(client, "funding")
            first = rows(email)[0]["id"]
            run_sql("UPDATE student_applications SET status=?, submitted_at=CURRENT_TIMESTAMP WHERE id=?", (status, first))
            for slug in ("admission", "both"):
                self.assertIn("/universities?select=" + slug, client.get("/apply/start/" + slug).headers["Location"], status)
                start(client, slug)
            self.assertEqual([r["pathway"] for r in rows(email)], ["funding", "international", "both"], status)
            self.assertEqual(rows(email)[0]["status"], status, "the first one is untouched")

    def test_the_same_opportunity_is_never_applied_for_twice(self):
        client, email, _ = register_student()
        mine = apply_for(client, email, "funding")
        before = tuple(rows(email)[0])
        again = submit(mine)
        self.assertEqual(again.status_code, 302)
        self.assertIn("already submitted", text(client, again.headers["Location"]))
        for r in (client.get("/apply/education-funding"), client.post("/apply", {"pathway": "funding"}), client.get("/apply/start/funding")):
            self.assertIn(f"/dashboard?application={mine.id}", r.headers["Location"])
        self.assertEqual([tuple(r) for r in rows(email)], [before])
        self.assertEqual(_one("SELECT COUNT(*) FROM application_revisions WHERE application_id=?", (mine.id,))[0], 1)
        with self.assertRaises(sqlite3.IntegrityError):
            run_sql("INSERT INTO student_applications(student_id,reference,pathway) VALUES(?,'ASB-TWICE','funding')", (before[1],))

    def test_two_presses_of_start_make_one_application(self):
        client, email, _ = register_student()
        client.post("/apply", {"pathway": "funding"})
        other_tab = session_of(client)
        self.assertEqual(client.post("/application/start").status_code, 302)
        restore(client, other_tab)
        real, calls = app_module._application_for, []

        def not_there_yet(*args):  # the second press looked just before the first one was saved
            calls.append(1)
            return None if len(calls) == 1 else real(*args)
        with mock.patch.object(app_module, "_application_for", not_there_yet):
            self.assertEqual(client.post("/application/start").status_code, 302)
        self.assertEqual(len(rows(email)), 1)


def session_of(client):
    with client.c.session_transaction() as s:
        return dict(s)


def restore(client, values):
    with client.c.session_transaction() as s:
        s.clear(); s.update(values)


class IndependenceTests(unittest.TestCase):
    def setUp(self):
        self.client, self.email, _ = register_student()
        self.fund = apply_for(self.client, self.email, "funding")
        self.place = apply_for(self.client, self.email, "admission", send=False)

    def snapshot(self, app_id):
        conn = _db()
        found = [[tuple(r) for r in conn.execute(f"SELECT * FROM {t} WHERE {c}=? ORDER BY id", (app_id,))] for t, c in (
            ("student_applications", "id"), ("application_documents", "application_id"), ("application_status_history", "application_id"),
            ("application_audit_log", "application_id"), ("application_revisions", "application_id"), ("student_bank_details", "student_application_id"))]
        conn.close()
        return found

    def test_student_actions_change_only_the_named_application(self):
        before = self.snapshot(self.fund.id)
        self.place.upload("national_id_front", name="new-front.pdf")
        doc = _one("SELECT id FROM application_documents WHERE application_id=? AND document_key='national_id_back'", (self.place.id,))[0]
        self.assertEqual(self.place.post(f"/application/documents/{doc}/remove").status_code, 302)
        self.place.upload("national_id_back")
        self.place.post("/application/form?step=choices", {"Country of Institution": "United Kingdom", "University Selection": "University of Oxford", "Course/Programme Other": "BSc Physics",
                                                              "Intended Study Level": "Undergraduate / Bachelor's Degree", "Mode of Study": "Full-time"})
        self.assertEqual(self.place.post("/application/withdraw", {"confirm": "yes"}).status_code, 302)
        self.assertEqual(rows(self.email)[1]["status"], "Withdrawn")
        self.assertEqual(self.snapshot(self.fund.id), before)
        self.assertEqual(self.place.post("/application/restart").status_code, 302)
        self.assertEqual(where(submit(self.place)), "/dashboard")
        self.assertEqual([r["status"] for r in rows(self.email)], ["Submitted", "Submitted"])
        self.assertEqual(self.snapshot(self.fund.id), before)

    def test_documents_status_and_history_stay_apart(self):
        names = lambda a: {r[0] for r in _db().execute("SELECT stored_name FROM application_documents WHERE application_id=?", (a.id,))}
        self.assertTrue(names(self.fund) and names(self.place))
        self.assertFalse(names(self.fund) & names(self.place), "each application has its own files")
        self.place.upload("other_supporting", name="only-for-the-university.pdf")
        self.assertIn("only-for-the-university.pdf", text(self.place, "/application/documents-step"))
        self.assertNotIn("only-for-the-university.pdf", text(self.fund, "/application/dashboard"))

    def test_links_and_forms_name_their_application(self):
        for mine, other in ((self.place, self.fund), (self.fund, self.place)):
            for page in ("/dashboard", "/application/dashboard", "/my-dashboard", "/travel-documents"):
                main = text(mine, page).split('<main id="main">')[1]
                main = re.sub(r'<section class="mb-4" id="start".*?</section>', "", main, flags=re.S)
                self.assertNotIn(f"application={other.id}", main, page)
                for action in re.findall(r'<form[^>]+action="(/application/[^"]+)"', main):
                    self.assertIn(f"application={mine.id}", action, page)
        html = text(self.place, "/application/review")
        self.assertIn(f'action="/application/submit?application={self.place.id}"', html)

    def test_a_change_is_never_guessed(self):
        """A form without a named application (an old tab) changes nothing when there are several."""
        before = self.snapshot(self.fund.id), self.snapshot(self.place.id)
        for url, data in (("/application/submit", YES), ("/application/withdraw", {"confirm": "yes"}), ("/application/form?step=personal", {"Full Legal Name": "X"}),
                          ("/application/bank-details", tpw.BANK), ("/application/autosave?step=personal", {"Full Legal Name": "X"})):
            r = self.client.post(url, data)
            self.assertTrue(r.headers["Location"].endswith("/my-dashboard"), url)
        self.assertEqual((self.snapshot(self.fund.id), self.snapshot(self.place.id)), before)
        self.assertIn("Open the one you want to change", text(self.client, "/my-dashboard"))

    def test_another_students_application_cannot_be_named(self):
        stranger, _e, _r = register_student()
        start(stranger, "funding")
        before = self.snapshot(self.place.id)
        for value in (self.place.id, "x", "999999"):
            for url in ("/dashboard", "/application/dashboard", "/application/review", "/my-dashboard"):
                self.assertEqual(stranger.get(f"{url}?application={value}").status_code, 404, (url, value))
            self.assertEqual(stranger.post(f"/application/submit?application={value}", YES).status_code, 404)
        self.assertEqual(self.snapshot(self.place.id), before)

    def test_every_button_on_the_dashboards_works(self):
        apply_for(self.client, self.email, "both")
        seen = set()
        for mine in (self.fund, self.place):
            for page in ("/my-dashboard", "/dashboard", "/application/dashboard"):
                main = text(mine, page).split('<main id="main">')[1].split("</main>")[0]
                for href in re.findall(r'href="(/[^"#]*)', main):
                    href = href.replace("&amp;", "&")
                    if href not in seen:
                        seen.add(href)
                        self.assertIn(self.client.get(href).status_code, (200, 302), href)
        self.assertGreater(len(seen), 20)

    def test_personal_details_are_shared_with_open_applications_only(self):
        sent = self.snapshot(self.fund.id)
        self.client.post("/dashboard/personal", dict(tpw.PERSONAL, **{"Residential Address": "P.O. Box 77, Nakuru"}))
        self.assertIn("P.O. Box 77", rows(self.email)[1]["data_json"])
        self.assertEqual(self.snapshot(self.fund.id), sent, "a submitted application keeps what was sent")


class OwnDocumentsTests(unittest.TestCase):
    """The checks of passports, visas and GTDC records are the same; they only no longer see the student as a stranger."""

    def test_own_gtdc_record_is_accepted_in_each_application_and_nobody_elses(self):
        import test_v24_travel_check as t24
        with mock.patch.object(app_module.travel_check, "check", tpw.REAL_TRAVEL_CHECK), mock.patch.object(app_module, "_nairobi_today", lambda: t24.TODAY):
            client, email, _ = register_student()
            record = t24.gtdc(code="OWNR1234")
            for slug in ("funding", "admission"):
                start(client, slug)
                mine = At(client, next(r["id"] for r in rows(email) if r["pathway"] == CODES[slug]))
                mine.post("/application/form?step=personal", tpw.PERSONAL)
                mine.upload("passport", record)
                doc = _one("SELECT * FROM application_documents WHERE application_id=? AND document_key='passport'", (mine.id,))
                self.assertEqual(doc["document_kind"], app_module.travel_check.TEMPORARY["passport"], slug)
                self.assertNotIn("same file", doc["check_notes"], "the student's own copy is nothing to warn about")
            stranger, _e, _r = register_student()
            start(stranger, "funding")
            stranger.post("/application/form?step=personal", tpw.PERSONAL)
            stranger.upload("passport", record)
            self.assertIn("already used by another applicant", text(stranger, "/application/documents-step"))
            real = t24.document()
            mine.upload("passport", real)
            stranger.upload("passport", real)
            note = _one("SELECT check_notes FROM application_documents WHERE application_id=(SELECT MAX(id) FROM student_applications) AND document_key='passport'")[0]
            self.assertIn("same file", note, "staff are still warned about somebody else's file")

    def test_a_temporary_record_in_one_application_does_not_hide_a_real_passport_in_another(self):
        client, email, _ = register_student()
        for slug in ("funding", "admission"):
            start(client, slug)
        first, second = [r["id"] for r in rows(email)]
        for app_id in (first, second):
            At(client, app_id).upload("passport")
        run_sql("UPDATE application_documents SET document_kind=? WHERE application_id=?", (app_module.travel_check.TEMPORARY["passport"], first))
        with app_module.app.test_request_context():
            app_module.open_db()
            self.assertEqual((app_module._temporary_keys(first), app_module._temporary_keys(second)), ({"passport"}, set()))

    def test_a_late_submission_is_allowed_for_the_application_it_was_given_for(self):
        client, email, _ = register_student()
        for slug in ("funding", "admission"):
            start(client, slug)
        first, second = rows(email)
        cycle = _one("SELECT id FROM application_cycles ORDER BY id LIMIT 1")[0]
        admin = make_admin()
        admin.post("/admin/application-cycles", {"action": "grant_exception", "reference": second["reference"], "cycle_id": str(cycle), "reason": "Hospital"})
        self.assertEqual(_one("SELECT application_id FROM application_cycle_exceptions ORDER BY id DESC LIMIT 1")[0], second["id"])
        with app_module.app.test_request_context(), mock.patch.object(cycles_lib, "active_cycle", lambda *_a: None):
            app_module.open_db()
            self.assertEqual(app_module._submission_cycle(first["student_id"], "funding", first["id"]), (None, None))
            self.assertIsNotNone(app_module._submission_cycle(first["student_id"], "international", second["id"])[1])


class StaffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client, cls.email, _ = register_student()
        for slug in ("funding", "admission", "both"):
            apply_for(cls.client, cls.email, slug)
        cls.rows = {r["pathway"]: r for r in rows(cls.email)}

    def test_list_by_opportunity_and_status(self):
        for role in ("Reviewer", "Support", "Manager", "Admin", "Super Admin"):
            staff = make_admin(role)
            for pathway, row in self.rows.items():
                html = text(staff, f"/admin/applications?pathway={pathway}&status=Submitted&q={self.email}")
                for other in self.rows.values():
                    self.assertEqual(other["reference"] in html, other is row, (role, pathway))
            self.assertNotIn(self.rows["funding"]["reference"], text(staff, f"/admin/applications?pathway=funding&status=Rejected&q={self.email}"))
            html = text(staff, f"/admin/applications/{self.rows['both']['id']}")
            for pathway in ("funding", "international"):
                self.assertIn(self.rows[pathway]["reference"], html, "links to the student's other applications")

    def test_one_line_for_a_student_with_every_application(self):
        admin = make_admin("Super Admin")
        html = text(admin, f"/admin/accounts?q={self.email}")
        self.assertEqual(html.count(f">{self.email}</div>"), 1)
        for row in self.rows.values():
            self.assertIn(row["reference"], html)
            self.assertIn(self.email, text(admin, f"/admin/accounts?q={row['reference']}"))
            self.assertIn(self.email, text(admin, f"/admin/accounts?pathway={row['pathway']}&q={self.email}"))
        self.assertNotIn(f">{self.email}</div>", text(admin, f"/admin/accounts?pathway=none&q={self.email}"))
        user = _one("SELECT id FROM users WHERE email=?", (self.email,))[0]
        for url in (f"/admin/accounts/{user}", f"/admin/messages/{self.rows['both']['student_id']}"):
            html = text(admin, url)
            for row in self.rows.values():
                self.assertIn(row["reference"], html, url)

    def test_a_decision_on_one_leaves_the_others_alone(self):
        client, email, _ = register_student()
        for slug in ("funding", "admission", "both"):
            apply_for(client, email, slug)
        fund, place, both = rows(email)
        admin, approver = make_admin(), make_admin()
        snap = IndependenceTests.snapshot
        before = snap(self, place["id"]), snap(self, both["id"])
        doc = _one("SELECT id FROM application_documents WHERE application_id=? ORDER BY id", (fund["id"],))[0]
        admin.post(f"/admin/applications/{fund['id']}", {"action": "document", "document_id": str(doc), "document_status": "Verified"})
        self.assertEqual(_one("SELECT status FROM application_documents WHERE id=?", (doc,))[0], "Verified")
        admin.post(f"/admin/applications/{place['id']}", {"action": "document", "document_id": str(doc), "document_status": "Rejected", "reason": "Wrong one"})
        self.assertEqual(_one("SELECT status FROM application_documents WHERE id=?", (doc,))[0], "Verified", "a document of another application cannot be reached")
        admin.post(f"/admin/applications/{fund['id']}", {"action": "note", "note": "Only here"})
        admin.post(f"/admin/applications/{fund['id']}", {"action": "status", "status": "Documents Required", "note": "A clearer copy, please"})
        self.assertEqual([r["status"] for r in rows(email)], ["Documents Required", "Submitted", "Submitted"])
        self.assertEqual((snap(self, place["id"]), snap(self, both["id"])), before)
        self.assertEqual(where(submit(At(client, fund["id"]))), "/dashboard")
        self.assertEqual([r["revision"] for r in rows(email)], [2, 1, 1])
        tpw.verify_and_approve(approver, fund["id"])
        self.assertEqual([r["funding_status"] for r in rows(email)], ["Approved", None, "Submitted"])
        self.assertEqual((snap(self, place["id"]), snap(self, both["id"])), before)
        self.assertIsNotNone(_one("SELECT 1 FROM application_audit_log WHERE application_id=? AND actor_user_id IS NOT NULL", (fund["id"],)), "still on record")

    def test_reviewers_still_cannot_decide_funding_payments(self):
        support = make_admin("Support")
        r = support.post(f"/admin/applications/{self.rows['funding']['id']}", {"action": "status", "status": "Under Review"})
        self.assertEqual(r.status_code, 403)

    def test_a_letter_for_one_university_application_opens_for_the_student(self):
        client, email, _ = register_student()
        for slug in ("admission", "funding"):
            apply_for(client, email, slug)
        place, fund = rows(email)
        tpw.record_offer(make_admin(), place["id"], "OX/3/1")
        text(client, f"/dashboard?application={fund['id']}")  # the funding application was opened last
        self.assertIn(place["reference"], text(client, "/my-admission"))
        self.assertEqual(rows(email)[1]["admission_status"], None)


class UpgradeTests(unittest.TestCase):
    def old_site(self, folder):
        """A database the way v27.4 left it: one application for each student."""
        path = os.path.join(folder, "site.db")
        env = {**os.environ, "DATABASE_PATH": path, "UPLOAD_ROOT": os.path.join(folder, "up")}
        self.run_upgrade(env)
        conn = sqlite3.connect(path)
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name='student_applications'").fetchone()[0]
        others = [r[0] for r in conn.execute("SELECT sql FROM sqlite_master WHERE tbl_name='student_applications' AND type='index' AND sql IS NOT NULL AND name<>'uq_student_apps_opportunity'")]
        conn.execute("DROP TABLE student_applications")
        conn.execute(sql.replace("student_id INTEGER NOT NULL REFERENCES", "student_id INTEGER NOT NULL UNIQUE REFERENCES"))
        for other in others:
            conn.execute(other)
        conn.execute("UPDATE app_settings SET value='v27.0' WHERE key='schema_release'")
        for n, (pathway, status) in enumerate((("funding", "Under Review"), ("international", "Submitted"), ("both", "Draft")), 1):
            uid = conn.execute("INSERT INTO users(email,password_hash,role) VALUES(?,'h','student')", (f"old{n}@example.org",)).lastrowid
            sid = conn.execute("INSERT INTO students(user_id,full_name) VALUES(?,?)", (uid, f"Old Student {n}")).lastrowid
            aid = conn.execute("INSERT INTO student_applications(id,student_id,reference,pathway,data_json,status) VALUES(?,?,?,?,'{\"a\": \"é\"}',?)", (n * 7, sid, f"ASB-OLD-{n}", pathway, status)).lastrowid
            conn.execute("INSERT INTO application_documents(application_id,document_key,original_name,stored_name,mime_type,size_bytes) VALUES(?,'passport','a.pdf',?,'application/pdf',1)", (aid, f"{n}.pdf"))
            conn.execute("INSERT INTO application_status_history(application_id,status) VALUES(?,?)", (aid, status))
        conn.execute("UPDATE sqlite_sequence SET seq=99 WHERE name='student_applications'")
        conn.commit(); conn.close()
        self.run_upgrade(env, code="import database; database._create_and_upgrade()")  # what every start did before: fills the status columns
        conn = sqlite3.connect(path); conn.execute("UPDATE app_settings SET value='v27.0' WHERE key='schema_release'"); conn.commit(); conn.close()
        return path, env

    def run_upgrade(self, env, ok=True, code="import database; database.init_db()"):
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True)
        self.assertEqual(done.returncode == 0, ok, done.stderr[-600:])
        return done

    @staticmethod
    def everything(path):
        conn = sqlite3.connect(path)
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        found = {t: conn.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall() for t in tables if t != "app_settings"}
        conn.close()
        return found

    def test_every_record_is_kept_and_the_limit_is_gone(self):
        with tempfile.TemporaryDirectory() as folder:
            path, env = self.old_site(folder)
            conn = sqlite3.connect(path)
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO student_applications(student_id,reference,pathway) VALUES(1,'X','both')")
            conn.close()
            before = self.everything(path)
            for _ in range(2):
                self.run_upgrade(env)
                self.assertEqual(self.everything(path), before)
            conn = sqlite3.connect(path); conn.execute("PRAGMA foreign_keys = ON")
            self.assertEqual((conn.execute("PRAGMA integrity_check").fetchone()[0], conn.execute("PRAGMA foreign_key_check").fetchall()), ("ok", []))
            names = {r[1] for r in conn.execute("PRAGMA index_list(student_applications)")}
            self.assertTrue({"idx_student_apps_status", "idx_student_apps_university", "idx_student_apps_cycle", "uq_student_apps_opportunity"} <= names, names)
            new = conn.execute("INSERT INTO student_applications(student_id,reference,pathway) VALUES(1,'X','both')").lastrowid
            self.assertEqual(new, 100, "numbers of deleted applications are not used again")
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO student_applications(student_id,reference,pathway) VALUES(1,'Y','funding')")
            conn.execute("DELETE FROM student_applications WHERE id=7")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM application_documents WHERE application_id=7").fetchone()[0], 0, "linked records still follow the application")
            conn.close()
            self.assertTrue(os.path.isfile(os.path.join(folder, "before-upgrade", f"scholarbridge-before-{database.SCHEMA_RELEASE}.db")))

    def test_a_failed_upgrade_changes_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            path, env = self.old_site(folder)
            before = self.everything(path)
            broken = ("import database, sqlite3\nreal = sqlite3.connect\n"
                      "class C(sqlite3.Connection):\n"
                      "    def execute(self, sql, *a):\n"
                      "        if sql.startswith('ALTER TABLE student_applications_new'): raise sqlite3.OperationalError('disk I/O error')\n"
                      "        return super().execute(sql, *a)\n"
                      "database.sqlite3.connect = lambda *a, **k: real(*a, **{**k, 'factory': C})\n"
                      "database._one_application_per_opportunity()")
            self.assertIn("disk I/O error", self.run_upgrade(env, ok=False, code=broken).stderr)
            self.assertEqual(self.everything(path), before)
            self.run_upgrade(env)
            self.assertEqual(self.everything(path).keys(), before.keys())


if __name__ == "__main__":
    unittest.main()
