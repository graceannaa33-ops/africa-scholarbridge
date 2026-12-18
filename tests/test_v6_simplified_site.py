"""v6 tests: simple provider list, simple homepage, admission/funding periods on public pages,
original 120-university directory, payment method in payment history, safe v6 migration.

Shares the temporary database and helpers of test_platform_workflows; production data is never
touched. Numbers in brackets refer to the 13-item testing list in the v6 brief.
"""
import json
import re
import sqlite3
import unittest
from datetime import date
from pathlib import Path

import test_platform_workflows as tpw
from test_platform_workflows import (Client, _db, _one, application, complete, database, make_admin,
                                     register_student, start, submit, verify_and_approve)
from test_v5_centralized_workflow import V5Base, _today, _set_test_cycle_open

PROJECT = Path(__file__).resolve().parents[1]
ORIGINAL_120 = json.loads((PROJECT / "university_directory_seed.json").read_text(encoding="utf-8"))


class ProviderListTests(V5Base):
    def test_provider_entries_show_only_name_and_registered_provider(self):  # [2] [3]
        conn = _db()
        conn.execute("UPDATE organizations SET partner_visible=1 WHERE id=(SELECT MIN(id) FROM organizations WHERE COALESCE(is_platform,0)=0)")
        conn.commit(); conn.close()
        html = Client().get("/opportunities").get_data(as_text=True)
        entries = re.findall(r'<li class="asb-provider-item" data-provider-card>(.*?)</li>', html, re.S)
        self.assertGreaterEqual(len(entries), 50)
        for entry in entries:
            texts = [t.strip() for t in re.sub(r"<[^>]+>", "\n", entry).split("\n") if t.strip()]
            self.assertEqual(len(texts), 2, texts)
            self.assertEqual(texts[1], "Registered provider")
            self.assertNotIn("href", entry)
        main = tpw._main(html)
        for removed in ("About this provider", "Confirmed funding partner", "Coverage:", "Funding type:", "<img"):
            self.assertNotIn(removed, main, removed)
        self.assertNotRegex(main, r'href="/providers/\d+')
        self.assertNotRegex(main, r'href="/opportunities/\d+')
        self.assertIn("all applications go through Africa ScholarBridge", main)
        self.assertIn('href="/apply/education-funding"', main)
        searched = Client().get("/opportunities?pq=Bank").get_data(as_text=True)
        self.assertIn("Registered provider", searched)
        self.assertNotIn("funding provider directory", main, "v7: the separate directory link was removed")


class PublicPeriodTests(V5Base):
    def test_university_pages_explain_cycles_and_letters(self):  # [7]
        uid = _one("SELECT id FROM universities WHERE name='University of Toronto'")[0]
        for url in ("/universities", f"/universities/{uid}"):
            with _today(date(2026, 12, 1)):
                html = Client().get(url).get_data(as_text=True)
            self.assertIn("University applications are submitted through Africa ScholarBridge", html)
            self.assertIn("applications November 2026–January 2027; admission letters expected February–April 2027", html)
            self.assertIn("applications June–August 2027; admission letters expected September–October 2027", html)
            self.assertIn("Africa ScholarBridge processing periods, not university deadlines", html)
            self.assertIn("full authority over its admission decisions", html)

    def test_funding_page_explains_cycles_and_direct_payment(self):  # [6]
        with _today(date(2026, 12, 1)):
            html = tpw._main(Client().get("/opportunities").get_data(as_text=True))
        for text in ("<strong>Applications</strong>November 2026–January 2027", "<strong>Expected disbursement</strong>February–April 2027",
                     "<strong>Applications</strong>June–August 2027", "<strong>Expected disbursement</strong>September–October 2027",
                     "registered bank account or supported mobile money account", "Not every applicant will receive funding",
                     "date, amount, payment method and transaction reference"):
            self.assertIn(text, html)
        self.assertNotIn("University admission letters</th>", html, "letters column hidden on the funding page")


class UniversityDirectoryTests(V5Base):
    def test_directory_retains_the_original_120(self):  # [9] [10]; v16 adds the worldwide directory
        rows = _db().execute("SELECT name, country, source_number FROM universities WHERE source_number IS NOT NULL").fetchall()
        self.assertEqual(len(rows), 120)
        self.assertEqual({(r["name"], r["country"]) for r in rows}, {(u["name"], u["country"]) for u in ORIGINAL_120})
        self.assertIn("University of Oxford", Client().get("/universities?q=Oxford").get_data(as_text=True))

    def test_migration_hides_only_untouched_unreferenced_v3_additions(self):  # [9] [10] [13]
        path = Path(tpw._TMP.name) / "legacy_v5_with_v3_universities.sqlite"
        tpw._build_previous_release_db(Path(tpw.__file__).parent / "fixtures" / "database_v4_release.py", path)
        conn = sqlite3.connect(path)
        ids = {}
        for name, country in database.V3_ADDED_UNIVERSITIES:
            ids[name] = conn.execute("INSERT INTO universities(name,country,location,is_active) VALUES(?,?,'x',1)",
                                     (name, country)).lastrowid
        conn.execute("UPDATE universities SET description='Edited by an administrator' WHERE id=?", (ids["Strathmore University"],))
        uid = conn.execute("INSERT INTO users(email,password_hash,role) VALUES('v5@example.org','h','student')").lastrowid
        sid = conn.execute("INSERT INTO students(user_id,full_name) VALUES(?, 'V5 Student')", (uid,)).lastrowid
        conn.execute("""INSERT INTO student_applications(student_id,reference,pathway,status,data_json,university_id)
                        VALUES(?, 'ASB-V5-UON', 'international', 'Submitted', '{}', ?)""", (sid, ids["University of Nairobi"]))
        conn.execute("""INSERT INTO application_documents(application_id,document_key,original_name,stored_name,mime_type,size_bytes)
                        VALUES((SELECT id FROM student_applications WHERE reference='ASB-V5-UON'),'passport','p.pdf','s.pdf','application/pdf',10)""")
        # An administrator had already changed the v5 first-cycle seed before upgrading: it must not be overwritten.
        conn.execute("""CREATE TABLE application_cycles (id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE,
                        name TEXT NOT NULL, cycle_type TEXT NOT NULL CHECK (cycle_type IN ('January','June')), year INTEGER NOT NULL,
                        opens_on TEXT, closes_on TEXT, disbursement_from TEXT, disbursement_to TEXT,
                        accepts_funding INTEGER NOT NULL DEFAULT 1, accepts_admission INTEGER NOT NULL DEFAULT 1,
                        is_open INTEGER NOT NULL DEFAULT 1, notes TEXT, updated_by_user_id INTEGER,
                        created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE (cycle_type, year))""")
        conn.execute("""INSERT INTO application_cycles(code,name,cycle_type,year,opens_on,closes_on,disbursement_from,disbursement_to)
                        VALUES('2027-JAN','January 2027 Funding Cycle','January',2027,'2026-11-01','2026-12-31','2027-01-01','2027-01-31')""")
        conn.commit()
        before = {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("universities", "users", "students", "student_applications", "application_documents")}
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
            after = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            if table == "universities":  # the fixture had no directory yet; the 120 are added, none removed
                self.assertEqual(after, 7371, "the worldwide directory without duplicating the seven existing records")
            else:
                self.assertEqual(after, count, f"nothing deleted from {table}")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM universities WHERE name IN (%s)" % ",".join("?" * 7),
                                      [n for n, _c in database.V3_ADDED_UNIVERSITIES]).fetchone()[0], 7, "hidden, never deleted")
        active = {r["name"] for r in conn.execute("SELECT name FROM universities WHERE is_active=1")}
        self.assertEqual(len([u for u in ORIGINAL_120 if u["name"] in active]), 119, "v16: the University of Adelaide merged into Adelaide University")
        self.assertIn("University of Nairobi", active, "kept: referenced by an application")
        self.assertIn("Strathmore University", active, "kept: edited by an administrator")
        for name in ("Kenyatta University", "Makerere University", "Uganda Christian University", "University of Ghana",
                     "Kwame Nkrumah University of Science and Technology"):
            self.assertIn(name, active, name + ": hidden by v6, listed again by the v16 worldwide directory")
        report = json.loads(conn.execute("SELECT value FROM app_settings WHERE key='v6_university_directory'").fetchone()[0])
        self.assertEqual((len(report["hidden"]), len(report["kept_for_review"])), (5, 2))
        app_row = conn.execute("SELECT * FROM student_applications WHERE reference='ASB-V5-UON'").fetchone()
        self.assertEqual(app_row["university_id"], ids["University of Nairobi"], "application references preserved")
        first = conn.execute("SELECT * FROM application_cycles WHERE code='2027-JAN'").fetchone()
        self.assertEqual((first["name"], first["opens_on"], first["disbursement_to"]),
                         ("January 2027 Funding Cycle", "2026-11-01", "2027-01-31"), "administrator edits are never overwritten")
        second = conn.execute("SELECT * FROM application_cycles WHERE code='2027-JUN'").fetchone()
        self.assertEqual((second["opens_on"], second["closes_on"], second["admission_letters_to"]),
                         ("2027-06-01", "2027-08-31", "2027-10-31"), "untouched v5 seed moved to the v18 calendar")
        conn.close()


class PathwayAndPaymentTests(V5Base):
    def test_all_three_pathways_submit(self):  # [8]
        for slug, code in (("admission", "international"), ("funding", "funding"), ("both", "both")):
            client, email, _ = register_student()
            start(client, slug)
            complete(client, slug)
            submit(client)
            row = application(email)
            self.assertEqual((row["pathway"], row["status"]), (code, "Submitted"), slug)
            self.assertIsNotNone(row["cycle_id"])

    def test_payment_history_records_method_and_is_paid_only_after_confirmation(self):  # [11] [12]
        client, email, _ = register_student()
        start(client, "funding")
        complete(client, "funding")
        submit(client)
        app_id = application(email)["id"]
        maker, checker = make_admin("Admin"), make_admin("Admin")
        verify_and_approve(maker, app_id, amount="60000")
        pool = tpw.make_pool(maker, cycle_id=tpw.isolated_cycle([app_id]))
        tpw.contribute(maker, pool, "60000", checker=checker)
        tpw.allocate(maker, checker, pool)
        maker.post(f"/admin/applications/{app_id}", {"action": "bank_verify", "holder_checked": "yes"})
        maker.post(f"/admin/applications/{app_id}", {"action": "disburse_create", "amount": "60000", "currency": "KES", "authorized": "yes"})
        d = _one("SELECT * FROM application_disbursements WHERE application_id=?", (app_id,))
        self.assertEqual(d["payment_method"], "Bank Account — Example Bank Kenya")
        dash = client.get("/application/dashboard").get_data(as_text=True)
        self.assertIn("Payment history", dash)
        self.assertIn("Bank Account — Example Bank Kenya", dash)
        self.assertIn("Being processed", dash)
        self.assertNotIn(">Paid<", dash)
        tpw.confirm_payment(maker, app_id, d["id"], "TX-V6", "60000")
        self.assertNotIn(">Paid<", client.get("/application/dashboard").get_data(as_text=True), "not paid before approval")
        checker.post(f"/admin/applications/{app_id}", {"action": "disburse_approve", "disbursement_id": str(d["id"])})
        tpw.confirm_payment(maker, app_id, d["id"], "TX-V6", "60000")
        dash = client.get("/application/dashboard").get_data(as_text=True)
        self.assertIn(">Paid<", dash)
        self.assertIn("TX-V6", dash)
        self.assertIn("Bank Account — Example Bank Kenya", admin_page := maker.get(f"/admin/applications/{app_id}").get_data(as_text=True))
        self.assertNotIn("012345678901", dash + admin_page, "full account numbers are never shown")


if __name__ == "__main__":
    unittest.main()
