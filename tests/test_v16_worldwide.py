"""v16: worldwide directory and filters, verified scholarships, six stages, email verification, respectful
wording, administrator tools, safe upgrade from v15.2 and backups."""
import io
import json
import os
import re
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_platform_workflows as tpw  # noqa: E402
from test_platform_workflows import Client, _db, _one, application, complete, make_admin, register_student, university_id  # noqa: E402
import app as app_module  # noqa: E402
import countries_lib  # noqa: E402
import database  # noqa: E402
import directory  # noqa: E402
import email_lib  # noqa: E402
import pathways  # noqa: E402
import wording  # noqa: E402

PROJECT = Path(__file__).resolve().parents[1]
REQUESTED_COUNTRIES = (
    "United States of America", "Canada", "United Kingdom", "Germany", "France", "Netherlands", "Sweden", "Norway",
    "Finland", "Switzerland", "Italy", "Spain", "Ireland", "Belgium", "Denmark", "Austria", "Poland", "Portugal",
    "China", "Japan", "Singapore", "South Korea", "Malaysia", "Hong Kong", "India", "Saudi Arabia",
    "United Arab Emirates", "Turkey", "Australia", "New Zealand", "South Africa", "Egypt", "Morocco", "Ghana",
    "Nigeria", "Rwanda", "Uganda", "Kenya")


def page(url, client=None):
    r = (client or Client()).get(url)
    assert r.status_code == 200, (url, r.status_code)
    return r.get_data(as_text=True)


def found(html):
    return int(re.search(r"data-result-count>([\d,]+)", html).group(1).replace(",", ""))


class DirectoryDataTests(unittest.TestCase):
    def test_every_requested_country_is_covered(self):
        for country in REQUESTED_COUNTRIES:
            self.assertGreaterEqual(_one("SELECT COUNT(*) FROM universities WHERE is_active=1 AND country=?", (country,))[0], 5, country)

    def test_records_are_complete_unique_and_have_a_source(self):
        rows = [dict(r) for r in _db().execute("SELECT * FROM universities WHERE registry_id IS NOT NULL OR data_sources IS NOT NULL")]
        self.assertGreater(len(rows), 7300)
        seen = set()
        for r in rows:
            self.assertTrue(r["name"] and r["location"] and r["continent"] and r["data_sources"], r["name"])
            self.assertRegex(r["official_website"], r"^https?://[^ ]+\.[^ ]+", r["name"])
            for link in (r["admission_url"], r["scholarship_url"]):
                self.assertTrue(link is None or re.match(r"^https?://[^ ]+\.[^ ]+", link), (r["name"], link))
            self.assertIn(r["country"], countries_lib.country_names())
            key = (r["country"], directory.normalise_name(r["name"]))
            self.assertNotIn(key, seen, "duplicate record")
            seen.add(key)
            for area in directory.split_areas(r["subject_areas"]):
                self.assertIn(area, directory.SUBJECT_AREAS)

    def test_second_run_changes_nothing_and_staff_edits_survive(self):
        conn = _db()
        conn.execute("UPDATE universities SET description='Staff text', official_website='https://staff.example.org' WHERE name='Makerere University'")
        conn.execute("UPDATE universities SET is_active=0 WHERE name='Kyambogo University'")
        conn.execute("UPDATE app_settings SET value='older' WHERE key IN ('v16_worldwide_directory','v16_verified_scholarships')")
        conn.commit()
        before = [tuple(r) for r in conn.execute("SELECT COUNT(*), SUM(is_active) FROM universities UNION ALL SELECT COUNT(*), 0 FROM funding_opportunities")]
        database.init_db()
        after = [tuple(r) for r in _db().execute("SELECT COUNT(*), SUM(is_active) FROM universities UNION ALL SELECT COUNT(*), 0 FROM funding_opportunities")]
        self.assertEqual(before, after)
        row = _one("SELECT description, official_website FROM universities WHERE name='Makerere University'")
        self.assertEqual(tuple(row), ("Staff text", "https://staff.example.org"))
        self.assertEqual(_one("SELECT is_active FROM universities WHERE name='Kyambogo University'")[0], 0, "stays hidden")
        conn.execute("UPDATE universities SET is_active=1 WHERE name='Kyambogo University'")
        conn.commit()


class DirectoryPageTests(unittest.TestCase):
    def test_search_and_each_filter(self):
        self.assertIn("University of Cape Town", page("/universities?q=cape+town"))
        africa = found(page("/universities?continent=Africa"))
        self.assertEqual(africa, _one("SELECT COUNT(*) FROM universities WHERE is_active=1 AND continent='Africa'")[0])
        kenya = page("/universities?country=Kenya")
        self.assertIn("University of Nairobi", page("/universities?country=Kenya&q=nairobi"))
        self.assertEqual(found(kenya), _one("SELECT COUNT(*) FROM universities WHERE is_active=1 AND country='Kenya'")[0])
        nursing = found(page("/universities?programme=nursing"))
        self.assertTrue(0 < nursing < found(page("/universities")))
        phd = page("/universities?country=Germany&degree=PhD+/+Doctorate")
        self.assertTrue(0 < found(phd) < found(page("/universities?country=Germany")))
        self.assertIn("data-unconfirmed", phd, "says when more records may fit but are not confirmed")
        area = found(page("/universities?country=France&area=Health+%26+Welfare"))
        self.assertTrue(0 < area < found(page("/universities?country=France")))
        self.assertEqual(found(page("/universities?continent=Africa&country=Canada")), 0)

    def test_undergraduate_filter_does_not_match_postgraduate_only(self):
        conn = _db()
        conn.execute("INSERT INTO universities(name,country,location,education_levels,is_active,continent) VALUES('Postgrad Only Test','Kenya','x','Postgraduate Diploma',1,'Africa')")
        conn.commit()
        self.assertEqual(found(page("/universities?q=Postgrad+Only+Test&degree=Undergraduate")), 0)
        self.assertEqual(found(page("/universities?q=Postgrad+Only+Test&degree=Master's")), 1)
        conn.execute("DELETE FROM universities WHERE name='Postgrad Only Test'")
        conn.commit()

    def test_first_page_shows_many_countries(self):
        ids = re.findall(r'class="asb-uni-name" href="/universities/(\d+)"', page("/universities"))
        countries = {_one("SELECT country FROM universities WHERE id=?", (i,))[0] for i in ids}
        self.assertGreaterEqual(len(countries), 20)

    def test_pagination_keeps_filters_and_shows_every_record_once(self):
        names, total = [], found(page("/universities?country=Ghana"))
        pages = -(-total // 24)
        for n in range(1, pages + 1):
            html = page(f"/universities?country=Ghana&page={n}")
            names += re.findall(r'class="asb-uni-name" href="/universities/(\d+)"', html)
            if n < pages:
                self.assertRegex(html, rf'rel="next" href="/universities\?page={n + 1}&amp;country=Ghana"')
        self.assertEqual((len(names), len(set(names))), (total, total))
        # v27.5 (owner's decision of 21 Dec 2026): a page number beyond the list is "not found", not the last page.
        self.assertEqual(Client().get(f"/universities?page={-(-found(page('/universities')) // 24) + 1}").status_code, 404)
        self.assertIn('aria-current="page"', page(f"/universities?page={-(-found(page('/universities')) // 24)}"), "the real last page opens")

    def test_hostile_and_unknown_values_are_harmless(self):
        for url in ("/universities?q=%25", "/universities?q=_", "/universities?q=%27%22%3Cscript%3Ealert(1)%3C/script%3E",
                    "/universities?continent=Atlantis&degree=x&area=y&sort=z&page=-4", "/universities?page=abc"):
            r = Client().get(url)  # v27.5: page=-4 is "not found"; the others open
            self.assertEqual(r.status_code, 404 if "page=-4" in url else 200, url)
            self.assertNotIn("<script>alert(1)", r.get_data(as_text=True))
        self.assertEqual(found(page("/universities?q=%25")), 0, "a percent sign is searched literally")

    def test_profile_is_internal_and_never_invents_missing_details(self):
        stanford = page(f"/universities/{university_id('Stanford University')}")
        for text in ("Computer Science", "international students in 2023–24",
                     "US Department of Education (IPEDS)"):
            self.assertIn(text, stanford)
        nairobi = page(f"/universities/{university_id('University of Nairobi')}")
        for html in (stanford, nairobi, page("/universities"), page("/universities?country=United+States+of+America")):
            # v17 (owner's decision): students apply here, so no links to university websites.
            self.assertFalse([u for u in re.findall(r'href="(https?://[^"]+)"', html.split("<body>")[1])])
            self.assertNotIn("uonbi.ac.ke", html)
        self.assertIn("Not confirmed yet", nairobi)


class ScholarshipTests(unittest.TestCase):
    def test_listing_is_verified(self):
        html = page("/scholarships/all")
        rows = _db().execute("SELECT * FROM funding_opportunities WHERE seed_key IS NOT NULL AND verification_status='Verified'").fetchall()
        self.assertTrue(0 < html.count("data-scholarship-card") < len(rows), "v25.1: only the open ones")
        self.assertGreaterEqual(len(rows), 60)
        for r in rows:
            self.assertTrue(r["verification_source"].startswith("https://") and r["last_verified_date"])

    def test_status_is_never_open_without_a_closing_date(self):
        with app_module.app.test_request_context():
            app_module.open_db()
            for day, expected in ((app_module.date(2026, 12, 16), {"stipendium-hungaricum": "OPEN", "chevening": "CLOSED",
                                                                   "turkiye-burslari": "OPENING SOON", "gks": "DATES NOT ANNOUNCED"}),
                                  (app_module.date(2027, 1, 20), {"stipendium-hungaricum": "CLOSED", "turkiye-burslari": "OPEN"}),
                                  (app_module.date(2027, 6, 1), {"mandela-rhodes": "DATES NOT ANNOUNCED"})):
                with mock.patch.object(app_module, "_nairobi_today", return_value=day):
                    rows = {s["seed_key"]: s for s in app_module._scholarship_rows()}
                for key, status in expected.items():
                    self.assertEqual(rows[key]["shown_status"], status, (day, key))
                for x in rows.values():  # v21: OPEN needs a running period, or a recent confirmation by staff
                    if x["shown_status"] == "OPEN":
                        self.assertTrue((x["open_date"] and x["close_date"]) or x["application_state"] == "OPEN", x["title"])
            app_module.g.db.close()

    def test_filters_and_country_matching(self):
        with mock.patch.object(app_module, "_nairobi_today", return_value=app_module.date(2027, 2, 10)):
            self.assertIn("SI Scholarship", page("/scholarships/all?country=Kenya"))
            self.assertNotIn("SI Scholarship", page("/scholarships/all?country=Chad"))
            self.assertNotIn("SI Scholarship", page("/scholarships/all?level=Undergraduate"))
        self.assertEqual(directory.eligibility_for("Guinea-Bissau, Kenya", "Guinea"), "not_listed", "no partial country names")
        self.assertEqual(directory.eligibility_for("Democratic Republic of the Congo", "Congo, Republic of the"), "not_listed")
        self.assertEqual(directory.eligibility_for("All African countries", "Mali"), "open")
        self.assertEqual(directory.eligibility_for("All African countries", "France"), "not_listed")

    def test_unverified_archived_and_demo_records_stay_private(self):
        conn = _db()
        row = conn.execute("SELECT id FROM funding_opportunities WHERE seed_key='kaust-fellowship'").fetchone()
        for change, undo in (("verification_status='Pending'", "verification_status='Verified'"), ("archived_at='x'", "archived_at=NULL"),
                             ("is_demo=1", "is_demo=0"), ("is_open=0", "is_open=1")):
            conn.execute(f"UPDATE funding_opportunities SET {change} WHERE id=?", (row["id"],)); conn.commit()
            self.assertEqual(Client().get(f"/scholarships/{row['id']}").status_code, 404)
            conn.execute(f"UPDATE funding_opportunities SET {undo} WHERE id=?", (row["id"],)); conn.commit()

    def test_student_can_save_and_sees_suggestions(self):
        client, _e, _r = register_student()
        opp = _one("SELECT id FROM funding_opportunities WHERE seed_key='mandela-rhodes'")[0]
        client.post(f"/opportunities/{opp}/save")
        self.assertEqual(client.get("/scholarships/all?saved=1").headers["Location"], "/my-scholarships")
        self.assertIn("Mandela Rhodes", page("/my-scholarships", client))
        dash = page("/my-dashboard", client)
        self.assertIn("My Scholarships (1)", dash)
        self.assertEqual(dash.count("data-suggested-scholarship"), 3)


class SixStageTests(unittest.TestCase):
    def test_stages_match_the_brief(self):
        self.assertEqual([t for _k, t in pathways.stages_for("both")],
                         ["Personal Information", "Academic Background", "University and Programme Preferences",
                          "Funding Requirements", "Supporting Documents", "Review and Submission"])
        self.assertEqual([k for k, _t in pathways.stages_for("international")], ["personal", "academic", "choices", "documents", "review"])
        self.assertEqual([k for k, _t in pathways.stages_for("funding")], ["personal", "academic", "funding", "documents", "review"])

    def test_payment_details_are_part_two_of_the_funding_stage(self):
        client, _e, _r = register_student()
        tpw.start(client, "both")
        funding_page = page("/application/form?step=funding", client)
        self.assertIn("Step 4 of 6 — Funding Requirements", funding_page)
        self.assertIn("Part 1 of 2", funding_page)
        bank = page("/application/bank-details", client)
        self.assertIn("Step 4 of 6 — Funding Requirements", bank)
        self.assertIn("Part 2 of 2", bank)
        self.assertIn("Step 5 of 6", page("/application/documents-step", client))
        r = client.post("/application/form?step=funding", {"action": "continue"})
        self.assertIn("step=disbursement", r.headers["Location"])

    def test_each_pathway_can_be_submitted_and_appears_for_staff(self):
        admin = make_admin()
        for slug in ("admission", "funding", "both"):
            client, email, _r = register_student()
            tpw.start(client, slug)
            complete(client, slug)
            r = client.post("/application/submit", {"declaration_accuracy": "yes", "declaration_guarantee": "yes", "declaration_consent": "yes"})
            record = application(email)
            self.assertEqual(record["status"], "Submitted", (slug, r.headers.get("Location")))
            self.assertIn(record["reference"], page("/admin/applications", admin))

    def test_new_university_can_be_selected_for_an_application(self):
        client, email, _r = register_student()
        client.get("/apply/start/admission")
        uid = university_id("University of Cape Town")
        client.post(f"/universities/{uid}/select", {"pathway": "admission"})
        client.get("/application/start")
        self.assertEqual(application(email)["university_id"], uid)


class NoEmailVerificationTests(unittest.TestCase):
    """v18 (owner's decision): email verification was removed completely."""

    def test_register_and_submit_without_any_verification(self):
        sent = []
        with mock.patch.object(email_lib, "send_email", side_effect=lambda to, s, b, html=None, **kw: (sent.append((to, b)), (True, None))[1]), \
                mock.patch.object(email_lib, "is_configured", return_value=True):
            client, email, _r = register_student()
            self.assertEqual(sent[0][0], email)
            self.assertNotRegex(sent[0][1], r"verify|confirm|code")  # v26: the welcome email has links, and still nothing to confirm
            self.assertNotIn("confirm your email", page("/my-dashboard", client).lower())
            tpw.start(client, "funding")
            complete(client, "funding")
            client.post("/application/submit", {"declaration_accuracy": "yes", "declaration_guarantee": "yes", "declaration_consent": "yes"})
        self.assertEqual(application(email)["status"], "Submitted")
        self.assertIn("/my-dashboard", client.get("/verify-email/old-link").headers["Location"])


class WordingTests(unittest.TestCase):
    def test_outcome_is_kind_accurate_and_has_next_steps(self):
        client, email, _r = register_student()
        tpw.start(client, "funding")
        complete(client, "funding")
        client.post("/application/submit", {"declaration_accuracy": "yes", "declaration_guarantee": "yes", "declaration_consent": "yes"})
        record = application(email)
        admin = make_admin()
        admin.post(f"/admin/applications/{record['id']}", {"action": "funding_status", "component_status": "Declined", "note": "Funds are limited"})
        self.assertEqual(application(email)["funding_status"], "Declined", "the stored decision is unchanged")
        for url in ("/my-dashboard", "/dashboard", "/application/dashboard"):
            html = tpw._main(page(url, client))
            self.assertIn("Funding not awarded in this round", html, url)
            for word in ("Rejected", "rejected", "Declined", "unsuccessful", "Denied"):
                self.assertNotIn(word, re.sub(r"<[^>]+>", " ", html), (url, word))
        dash = page("/dashboard", client)
        self.assertIn("data-outcome-note", dash)
        self.assertNotIn(">Approved<", dash)

    def test_no_negative_outcome_reads_like_an_approval(self):
        for stored in ("Rejected", "Declined", "Not Approved", "Rejected by University", "Admission Declined", "Not Eligible"):
            self.assertRegex(wording.student_status(stored), r"\b[Nn]ot\b", stored)


class AdminToolTests(unittest.TestCase):
    def test_add_edit_and_duplicate_protection(self):
        admin = make_admin()
        form = {"name": "Test Horizon University", "country": "Rwanda", "location": "Huye", "official_website": "https://horizon.example.org",
                "admission_url": "https://horizon.example.org/apply", "scholarship_url": "https://horizon.example.org/aid",
                "education_levels": "Undergraduate, Master's", "programmes": "BSc Nursing\nBSc Nursing\nMBA", "subject_areas": "Health & Welfare",
                "founded_year": "2001"}
        admin.post("/admin/universities", form)
        row = _one("SELECT * FROM universities WHERE name='Test Horizon University'")
        self.assertEqual((row["continent"], row["programmes"], row["subject_areas"]), ("Africa", "BSc Nursing\nMBA", "Health & Welfare"))
        admin.post("/admin/universities", dict(form, name="The Test Horizon University"))
        self.assertIsNone(_one("SELECT 1 FROM universities WHERE name='The Test Horizon University'"), "same institution written differently")
        admin.post(f"/admin/universities/{row['id']}/edit", dict(form, admission_url="javascript:alert(1)"))
        self.assertEqual(_one("SELECT admission_url FROM universities WHERE id=?", (row["id"],))[0], "https://horizon.example.org/apply")
        admin.post(f"/admin/universities/{row['id']}/edit", dict(form, location="Kigali"))
        self.assertEqual(_one("SELECT location FROM universities WHERE id=?", (row["id"],))[0], "Kigali")
        self.assertIn("Test Horizon University", page("/universities?q=Test+Horizon&degree=Master's&area=Health+%26+Welfare&programme=MBA"))
        self.assertIsNotNone(_one("SELECT 1 FROM admin_audit_log WHERE action='university_updated' AND target_label='Test Horizon University'"))

    def test_editing_a_large_imported_record_loses_nothing(self):
        admin = make_admin()
        row = dict(_one("SELECT * FROM universities WHERE name='University of Sydney'"))
        self.assertIn("Bachelor of", page(f"/admin/universities/{row['id']}/edit", admin))
        form = {k: row[k] or "" for k in app_module.UNIVERSITY_EDIT_COLUMNS if k != "subject_areas"}
        form["subject_areas"] = directory.split_areas(row["subject_areas"])
        admin.post(f"/admin/universities/{row['id']}/edit", form)
        after = dict(_one("SELECT * FROM universities WHERE id=?", (row["id"],)))
        self.assertEqual({k: row[k] for k in app_module.UNIVERSITY_EDIT_COLUMNS}, {k: after[k] for k in app_module.UNIVERSITY_EDIT_COLUMNS})

    def _import(self, admin, text):
        return admin.c.post("/admin/universities/import", data={"csrf_token": "test-token", "file": (io.BytesIO(text.encode()), "u.csv")},
                            content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)

    def test_csv_import_is_all_or_nothing_and_never_erases(self):
        admin = make_admin()
        before = dict(_one("SELECT * FROM universities WHERE name='Moi University'"))
        html = self._import(admin, "name,country,location,admission_url\nMoi University,Kenya,,https://mu.example.org/admissions\nBad,Nowhere,x,\n")
        self.assertIn("Nothing was imported", html)
        self.assertIsNone(_one("SELECT admission_url FROM universities WHERE name='Moi University'")[0])
        html = self._import(admin, "name,country,location,admission_url,programmes\nMoi University,Kenya,,https://mu.example.org/admissions,\nCSV New University,Togo,Lomé,,Law | Nursing\n")
        self.assertIn("1 added, 1 updated", html)
        after = dict(_one("SELECT * FROM universities WHERE name='Moi University'"))
        self.assertEqual((after["admission_url"], after["location"], after["official_website"], after["description"]),
                         ("https://mu.example.org/admissions", before["location"], before["official_website"], before["description"]))
        self.assertEqual(_one("SELECT programmes FROM universities WHERE name='CSV New University'")[0], "Law\nNursing")

    def test_export_can_be_imported_again_without_changes(self):
        admin = make_admin()
        csv_text = admin.get("/admin/universities/export.csv?country=Australia").get_data(as_text=True)
        self.assertIn("0 added, 0 updated", self._import(admin, csv_text))

    def test_new_scholarship_is_private_until_verified(self):
        admin = make_admin()
        program = _one("""SELECT p.id FROM funding_programs p JOIN organizations o ON o.id=p.organization_id
                          WHERE o.name='Mandela Rhodes Foundation'""")[0]
        form = {"program_id": program, "title": "V16 Test Award", "funding_type": "Research grant", "education_levels": "PhD / Doctorate",
                "application_method": "Official External Application", "close_date": "2099-01-01", "eligible_countries": "All countries"}
        admin.post("/admin/opportunities", form)
        self.assertIsNone(_one("SELECT 1 FROM funding_opportunities WHERE title='V16 Test Award'"), "an official link is required")
        admin.post("/admin/opportunities", dict(form, application_url="https://award.example.org/apply"))
        opp = _one("SELECT id FROM funding_opportunities WHERE title='V16 Test Award'")[0]
        self.assertNotIn("V16 Test Award", page("/scholarships/all"))
        admin.post(f"/admin/opportunities/{opp}/verify", {"verification_source": "https://award.example.org/"})
        self.assertNotIn("V16 Test Award", page("/scholarships/all"), "not shown before it is open")
        conn = _db(); conn.execute("UPDATE funding_opportunities SET open_date='2020-01-01' WHERE id=?", (opp,)); conn.commit(); conn.close()
        self.assertIn("V16 Test Award", page("/scholarships/all"))
        admin.post(f"/admin/opportunities/{opp}/archive")
        self.assertNotIn("V16 Test Award", page("/scholarships/all"))

    def test_notifications_reach_only_the_chosen_students(self):
        admin = make_admin()
        _c1, e1, _ = register_student()
        c2, e2, _ = register_student()
        tpw.start(c2, "funding")
        sid = lambda e: _one("SELECT s.id FROM students s JOIN users u ON u.id=s.user_id WHERE u.email=?", (e,))[0]
        count = lambda e, m: _one("SELECT COUNT(*) FROM notifications WHERE student_id=? AND message=?", (sid(e), m))[0]
        admin.post("/admin/send-notification", {"audience": "one", "student_email": e1, "message": "Hello just you"})
        self.assertEqual((count(e1, "Hello just you"), count(e2, "Hello just you")), (1, 0))
        admin.post("/admin/send-notification", {"audience": "drafts", "message": "Finish when ready"})
        admin.post("/admin/send-notification", {"audience": "drafts", "message": "Finish when ready"})
        self.assertEqual((count(e1, "Finish when ready"), count(e2, "Finish when ready")), (0, 1), "a double click sends once")
        self.assertIn("Finish when ready", page("/notifications", c2))

    def test_permissions(self):
        for role in ("Reviewer", "Support"):
            staff = make_admin(role)
            for url in ("/admin/universities", "/admin/universities/export.csv", "/admin/opportunities", "/admin/send-notification"):
                self.assertEqual(staff.get(url).status_code, 403, (role, url))
        student, _e, _r = register_student()
        for client in (Client(), student):
            for url in ("/admin/universities", "/admin/send-notification", "/admin/universities/export.csv"):
                r = client.get(url)
                self.assertTrue(r.status_code == 302 and "/admin/login" in r.headers["Location"], url)


class UpgradeAndBackupTests(unittest.TestCase):
    def test_v15_database_upgrade_preserves_everything(self):
        """A database in the exact v15.2 shape (the v16 migration switched off) is upgraded in place."""
        with tempfile.TemporaryDirectory() as tmp:
            path, saved = str(Path(tmp) / "v15.db"), database.DB_PATH
            try:
                database.DB_PATH = path
                with mock.patch.object(directory, "migrate", lambda cur: None):
                    database.init_db()
                conn = sqlite3.connect(path)
                self.assertNotIn("admission_url", [r[1] for r in conn.execute("PRAGMA table_info(universities)")])
                uid = conn.execute("INSERT INTO users(email,password_hash,role) VALUES('keep@example.org','hash','student')").lastrowid
                conn.execute("INSERT INTO users(email,password_hash,role) VALUES('boss@example.org','hash2','admin')")
                sid = conn.execute("INSERT INTO students(user_id,full_name) VALUES(?,'Keep Me')", (uid,)).lastrowid
                oxford, adelaide = (conn.execute("SELECT id FROM universities WHERE name=?", (n,)).fetchone()[0]
                                    for n in ("University of Oxford", "University of Adelaide"))
                conn.execute("UPDATE universities SET programmes='Law' WHERE id=?", (oxford,))
                conn.execute("INSERT INTO universities(name,country,location) VALUES('University of Cape Town','South Africa','Cape Town')")
                conn.execute("""INSERT INTO student_applications(student_id,reference,pathway,status,data_json,university_id,funding_status,funding_approved_cents)
                                VALUES(?,'ASB-KEEP','both','Under Review','{"a":1}',?,'Approved',5000)""", (sid, adelaide))
                conn.commit()
                tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
                grows = {"universities", "funding_opportunities", "funding_programs", "organizations", "app_settings"}
                before = {t: conn.execute(f'SELECT * FROM "{t}" ORDER BY rowid').fetchall() for t in tables}
                columns = {t: [r[1] for r in conn.execute(f'PRAGMA table_info("{t}")')] for t in tables}
                conn.close()
                database.init_db()
                database.init_db()
                conn = sqlite3.connect(path)
                for t in tables:
                    cols = ",".join(f'"{c}"' for c in columns[t])
                    after = conn.execute(f'SELECT {cols} FROM "{t}" ORDER BY rowid').fetchall()
                    if t in grows:
                        self.assertGreaterEqual(len(after), len(before[t]), t)
                        ids = {r[0] for r in after}
                        self.assertTrue({r[0] for r in before[t]} <= ids, t)
                    else:
                        self.assertEqual(after, before[t], f"{t} is unchanged")
                self.assertEqual(conn.execute("SELECT programmes FROM universities WHERE id=?", (oxford,)).fetchone()[0], "Law")
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM universities WHERE name='University of Cape Town'").fetchone()[0], 1)
                self.assertEqual(conn.execute("SELECT is_active FROM universities WHERE id=?", (adelaide,)).fetchone()[0], 1, "in use: stays listed")
                self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                conn.close()
            finally:
                database.DB_PATH = saved

    def test_backup_contains_a_usable_database_and_rotates(self):
        import backup_data
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(backup_data, "DB_PATH", database.DB_PATH), \
                mock.patch.object(backup_data, "UPLOAD_ROOT", os.environ["UPLOAD_ROOT"]), \
                tempfile.TemporaryDirectory() as keys, mock.patch.dict(os.environ, {"BACKUP_KEY_FILE": os.path.join(keys, "backup.key")}):
            for _ in range(3):
                last = backup_data.create_backup(tmp, keep=2)
            self.assertEqual(len(os.listdir(tmp)), 2)
            self.assertFalse(zipfile.is_zipfile(last), "v27: encrypted")
            with zipfile.ZipFile(backup_data.open_backup(last, tmp)) as archive:
                self.assertIsNone(archive.testzip())
                archive.extract("database/scholarbridge.db", tmp)
            copy = sqlite3.connect(Path(tmp) / "database" / "scholarbridge.db")
            self.assertEqual(copy.execute("SELECT COUNT(*) FROM users").fetchone()[0], _one("SELECT COUNT(*) FROM users")[0])
            copy.close()


if __name__ == "__main__":
    unittest.main()
