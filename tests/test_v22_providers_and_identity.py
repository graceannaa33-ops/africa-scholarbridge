"""v22: provider pages, no dates for students, national ID number, passport for every pathway."""
import json
import os
import re
import sys
import unittest
from html import unescape
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_platform_workflows as tpw  # noqa: E402
from test_platform_workflows import Client, _db, _one, application, complete, register_student, start, submit  # noqa: E402
from test_v21_global_scholarships import main_part, page  # noqa: E402


class ProviderPageTests(unittest.TestCase):
    def test_scholarships_menu_opens_the_directory_with_the_providers_beside_it(self):
        html = page("/scholarships")
        self.assertIn("data-scholarship-card", html)
        self.assertIn('href="/scholarships/providers">Providers', html)
        self.assertIn("data-scholarship-provider", page("/scholarships/providers"))
        self.assertNotIn("No scholarship listed yet", html)

    def test_every_provider_shows_documents_and_how_to_apply(self):
        for r in _db().execute("SELECT id, name FROM organizations WHERE COALESCE(is_platform,0)=0 AND is_demo=0").fetchall():
            html = main_part(page(f"/scholarships/providers/{r['id']}"))
            self.assertIn("Required documents", html, r["name"])
            self.assertIn("How to apply", html, r["name"])
            self.assertNotIn("No confirmed scholarship", html)

    def test_students_see_only_open_scholarships_and_no_dates(self):  # v25.1 (owner's decision)
        app = tpw.app_module
        for day in (date(2026, 12, 17), date(2027, 2, 10), date(2027, 4, 20)):
            with mock.patch.object(app, "_nairobi_today", return_value=day):
                with app.app.test_request_context():
                    app.open_db()
                    rows = app._scholarship_rows()
                    app.g.db.close()
                is_open = {s["id"] for s in rows if s["shown_status"] == "OPEN"}
                listing = page("/scholarships")
                self.assertEqual({int(i) for i in re.findall(r'stretched-link" href="/scholarships/(\d+)"', listing)}, is_open)
                for html in [listing, page("/")] + [page(f"/scholarships/providers/{s['org_id']}") for s in rows]:
                    self.assertLessEqual({int(i) for i in re.findall(r'href="/scholarships/(\d+)"', html)}, is_open)
                    self.assertEqual(set(re.findall(r"data-scholarship-status>([^<]+)<", html)) - {"OPEN"}, set())
                for s in rows:
                    html = main_part(page(f"/scholarships/{s['id']}"))
                    label = re.search(r"data-scholarship-status>([^<]+)<", html).group(1)
                    self.assertEqual(label, "OPEN" if s["id"] in is_open else "Not accepting applications now", "never called open when it is not")
                    for key in ("open_date", "close_date"):
                        if s[key]:
                            self.assertNotIn(app.cycles_lib.fmt(s[key]), html.replace(unescape(s["requirements"] or ""), ""))

    def test_funding_statement_needs_verified_money(self):
        """A provider is said to fund Africa ScholarBridge only when its money was received and verified."""
        org = _one("SELECT id FROM organizations WHERE name='Ford Foundation'")[0]
        shown = lambda: "data-funds-scholarbridge" in page(f"/scholarships/providers/{org}")
        self.assertFalse(shown())
        with tpw.app_module.app.test_request_context():
            tpw.app_module.open_db()
            info = tpw.app_module._cycle_info()
            tpw.app_module.g.db.close()
        conn = _db()
        cid = conn.execute("INSERT INTO provider_contributions(organization_id, amount_cents, currency, status) VALUES(?, 100, 'KES', 'Pledged')", (org,)).lastrowid
        conn.commit()
        self.assertFalse(shown(), "a pledge is not money received")
        self.assertNotIn("data-provider-funds", page("/scholarships/providers?q=Ford+Foundation"))
        self.assertNotIn("data-provider-open", page("/scholarships/providers?q=Ford+Foundation"))
        conn.execute("UPDATE provider_contributions SET status='Received', received_date='2026-12-01', verification_status='Not Verified' WHERE id=?", (cid,)); conn.commit()
        self.assertFalse(shown())
        conn.execute("UPDATE provider_contributions SET verification_status='Verified' WHERE id=?", (cid,)); conn.commit()
        self.assertTrue(shown())
        self.assertIn("bank transfer or mobile money", page(f"/scholarships/providers/{org}"))
        for cycle, is_open in (({"id": 1}, True), (None, False)):  # v25.3: OPEN while Education Funding accepts applications
            with mock.patch.object(tpw.app_module.cycles_lib, "active_cycle", return_value=cycle), \
                    mock.patch.object(tpw.app_module, "_cycle_info", return_value=info):
                card = page("/scholarships/providers?q=Ford+Foundation")
            self.assertIn("data-provider-funds", card)
            self.assertEqual("data-provider-open" in card, is_open)
        conn.execute("DELETE FROM provider_contributions WHERE id=?", (cid,)); conn.commit(); conn.close()


class OpenProviderTests(unittest.TestCase):
    """v25.4: staff decide on each provider; OPEN needs the page that was checked and goes off by itself."""
    def test_staff_open_status(self):
        app = tpw.app_module
        org = _one("SELECT id FROM organizations WHERE name='Rockefeller Foundation'")[0]
        url, card = f"/admin/open-providers/{org}", lambda: page("/scholarships/providers?q=Rockefeller+Foundation")
        self.assertNotIn("data-provider-open", card())
        self.assertEqual(Client().get("/admin/open-providers").status_code, 302)
        student, _e, _r = register_student()
        self.assertNotEqual(student.get(url).status_code, 200)
        admin = tpw.make_admin()
        admin = admin[0] if isinstance(admin, tuple) else admin
        total = _one("SELECT COUNT(*) FROM organizations WHERE COALESCE(is_platform,0)=0 AND is_demo=0")[0]
        self.assertEqual(page("/admin/open-providers", admin).count("data-open-row"), total)
        good = {"state": "open", "levels": ["Master's", "Undergraduate", "Nonsense"], "source": "https://example.org/apply", "until": ""}
        for bad in ({"source": ""}, {"source": "javascript:alert(1)"}, {"until": "2020-01-01"}, {"until": "soon"}):
            admin.post(url, {**good, **bad})
            self.assertNotIn("data-provider-open", card(), bad)
        self.assertEqual(admin.post(url, good).status_code, 302)
        html = unescape(card())
        self.assertIn("data-provider-open", html)
        self.assertIn("Undergraduate, Master's", html)
        self.assertNotIn("Nonsense", html)
        self.assertNotIn("example.org/apply", html + page(f"/scholarships/providers/{org}"))
        self.assertIsNotNone(_one("SELECT 1 FROM admin_audit_log WHERE action='provider_open_status'"))
        row = dict(_one("SELECT * FROM organizations WHERE id=?", (org,)))
        today = app._nairobi_today()
        later = lambda n: app.scholarships_lib.staff_says_open(row, today + app.timedelta(days=n))
        self.assertTrue(later(45)); self.assertFalse(later(46))
        row["staff_open_until"] = today.isoformat()
        self.assertTrue(later(0)); self.assertFalse(later(1))
        admin.post(url, {"state": "not"})
        self.assertNotIn("data-provider-open", card())


class IdentityTests(unittest.TestCase):
    def test_national_id_number(self):
        client, email, _r = register_student()
        start(client, "funding")
        complete(client, "funding")
        saved = lambda: json.loads(application(email)["data_json"]).get("National ID Number")
        for typed, kept in (("", ""), ("abc", ""), ("<b>1</b>", ""), ("ab 123-45/6", "AB 123-45/6")):
            client.post("/application/form?step=personal", {**tpw.PERSONAL, "National ID Number": typed})
            self.assertEqual(saved(), kept, typed)
            if not kept:
                submit(client)
                self.assertEqual(application(email)["status"], "Draft")
        self.assertIn('name="National ID Number" value="AB 123-45/6"', page("/profile", client))
        self.assertIn("AB 123-45/6", page("/application/review", client))
        submit(client)
        self.assertEqual(application(email)["status"], "Submitted")

    def test_payment_details_are_compulsory_for_funding(self):
        for slug in ("funding", "both"):
            client, email, _r = register_student()
            start(client, slug)
            complete(client, slug)
            conn = _db()
            conn.execute("DELETE FROM student_bank_details WHERE student_application_id=?", (application(email)["id"],)); conn.commit(); conn.close()
            submit(client)
            self.assertEqual(application(email)["status"], "Draft", slug)
            html = page("/application/bank-details", client)
            self.assertIn("Mobile Money", html)
            self.assertIn("Bank Account", html)


if __name__ == "__main__":
    unittest.main()
