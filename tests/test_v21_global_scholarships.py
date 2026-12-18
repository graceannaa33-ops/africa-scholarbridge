"""v21: the global scholarship directory is read completely inside Africa ScholarBridge."""
import json
import os
import re
import sys
import unittest
from datetime import date, timedelta
from html import unescape
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, _db, _one, _unique, make_admin, register_student  # noqa: E402
import app as app_module  # noqa: E402
import countries_lib  # noqa: E402
import directory  # noqa: E402
import scholarships_lib as lib  # noqa: E402

TODAY = date(2026, 12, 16)


def page(url, client=None):
    r = (client or Client()).get(url)
    assert r.status_code == 200, (url, r.status_code)
    return r.get_data(as_text=True)


def main_part(html):
    return unescape(html.split('<main id="main">')[1].split("</main>")[0])


def opp_id(key):
    return _one("SELECT id FROM funding_opportunities WHERE seed_key=?", (key,))[0]


def titles(html):
    return [unescape(t) for t in re.findall(r'stretched-link" href="/scholarships/\d+">([^<]+)<', html)]


class NoOutsideLinksTests(unittest.TestCase):
    def test_no_page_of_the_section_leaves_the_site(self):
        student, _e, _r = register_student()
        ids = [r[0] for r in _db().execute("SELECT id FROM funding_opportunities WHERE verification_status='Verified' AND seed_key IS NOT NULL")]
        orgs = {r[0] for r in _db().execute("SELECT p.organization_id FROM funding_programs p JOIN funding_opportunities o ON o.program_id=p.id WHERE o.seed_key IS NOT NULL")}
        student.post(f"/scholarships/{ids[0]}/interest", {"understood": "yes"})
        urls = ["/scholarships/all", "/scholarships/providers", "/my-scholarships", "/my-dashboard"]
        urls += [f"/scholarships/{i}" for i in ids] + [f"/scholarships/{i}/interest" for i in ids] + [f"/scholarships/providers/{i}" for i in orgs]
        secrets = {r[0] for r in _db().execute("SELECT application_url FROM funding_opportunities WHERE application_url IS NOT NULL")}
        secrets |= {r[0] for r in _db().execute("SELECT verification_source FROM funding_opportunities WHERE verification_source IS NOT NULL")}
        for url in urls:
            html = main_part(page(url, student))
            for target in re.findall(r'(?:href|action|src|data-href)="([^"]*)"', html):
                self.assertTrue(target.startswith(("/", "#")) and not target.startswith("//"), (url, target))
            self.assertNotRegex(html, r"https?://|www\.", url)
            self.assertNotRegex(html, r"(?i)visit (the )?official website|apply on (the )?provider", url)
            self.assertFalse([s for s in secrets if s in html], url)

    def test_links_typed_by_staff_are_removed(self):
        for text in ("See https://example.org/apply now", "Go to www.example.com/x.", "Visit scholarships.example.ac.ke today", "Site: example.org/apply"):
            self.assertNotRegex(lib.without_links(text), r"example", text)
        self.assertNotIn("@", lib.without_links("Write to help@example.org"))
        for text in ("Ph.D. in the U.S. at 2 p.m.", "e.g. law, i.e. LL.M.", "It ends.In May it opens", "6.5 of 9.0"):
            self.assertEqual(lib.without_links(text), text)


class StatusTests(unittest.TestCase):
    def check(self, expected, today=TODAY, **item):
        self.assertEqual(lib.status_for(item, today), expected, item)

    def test_rules(self):
        self.check("OPEN", open_date="2026-12-01", close_date="2026-12-16")
        self.check("CLOSED", open_date="2026-12-01", close_date="2026-12-15")
        self.check("OPENING SOON", open_date="2026-12-17")
        self.check("DATES NOT ANNOUNCED")
        self.check("DATES NOT ANNOUNCED", close_date="2027-02-01")
        self.check("DATES NOT ANNOUNCED", open_date="2026-12-01")
        self.check("OPEN", close_date="2027-02-01", application_state="OPEN", state_confirmed_on="2026-12-16")
        self.check("CLOSED", close_date="2026-12-15", application_state="OPEN", state_confirmed_on="2026-12-16")
        self.check("CLOSED", open_date="2026-12-01", close_date="2027-02-01", application_state="CLOSED", state_confirmed_on="2026-06-01")
        self.check("DATES NOT ANNOUNCED", application_state="OPEN", state_confirmed_on="2026-10-01")
        self.check("DATES NOT ANNOUNCED", application_state="OPEN")
        self.check("CLOSED", open_date="2026-12-01", close_date="2027-02-01", archived_at="x")

    def test_every_listed_scholarship_over_the_next_year(self):
        """No scholarship is ever OPEN after its closing date, before its opening date or on an old confirmation."""
        rows = [dict(r) for r in _db().execute("SELECT * FROM funding_opportunities WHERE seed_key IS NOT NULL")]
        for n in range(0, 400, 5):
            day = TODAY + timedelta(days=n)
            for r in rows:
                if lib.status_for(r, day) == lib.OPEN:
                    self.assertFalse(r["close_date"] and r["close_date"] < day.isoformat() or r["open_date"] and r["open_date"] > day.isoformat(), r["title"])
                    self.assertTrue(r["open_date"] and r["close_date"] or n <= lib.CONFIRMATION_DAYS, r["title"])

    def test_labels_on_cards(self):
        with mock.patch.object(app_module, "_nairobi_today", return_value=TODAY):
            html = page("/scholarships/all")
            self.assertEqual(set(re.findall(r"data-scholarship-status>([^<]+)<", html)), {"OPEN"}, "v25.1: only open scholarships are listed")
            card = next(c for c in html.split("<article")[1:] if "Eiffel Scholarship 2027" in c)
            for text in ("OPEN", "French Government – Eiffel Excellence Scholarship", "France", "PhD / Doctorate", "Partially funded"):
                self.assertIn(text, unescape(card))


class DataTests(unittest.TestCase):
    def test_records_are_complete_and_unique(self):
        data = json.load(open(directory.SCHOLARSHIP_FILE, encoding="utf-8"))
        keys = [s["key"] for s in data["scholarships"] + data["drafts"]]
        self.assertEqual(len(keys), len(set(keys)))
        pairs = [(s["provider"], lib.same_title(s["title"])) for s in data["scholarships"]]
        self.assertEqual(len(set(pairs)), len(pairs), [p for p in pairs if pairs.count(p) > 1])
        for s in data["scholarships"]:
            self.assertRegex(s["source"], r"^https://", s["key"])
            for k in ("open_date", "close_date"):
                if s[k]:
                    date.fromisoformat(s[k])
            self.assertIn(s.get("state"), (None,) + lib.CONFIRMABLE)
            self.assertIn(s.get("funding_level", lib.FULL), lib.FUNDING_LEVELS)

    def test_every_region_and_provider_type(self):
        regions, types = set(), set()
        with app_module.app.test_request_context():
            app_module.open_db()
            for s in app_module._scholarship_rows():
                regions.update(s["regions"])
                types.add(s["provider_category"])
            app_module.g.db.close()
        self.assertEqual(regions, set(lib.REGIONS))
        self.assertTrue({"Government", "International organisation", "Foundation", "University"} <= types)

    def test_drafts_are_for_staff_only(self):
        drafts = _db().execute("SELECT id, title, verification_status FROM funding_opportunities WHERE seed_key LIKE 'draft-%'").fetchall()
        self.assertGreater(len(drafts), 10)
        html = page("/scholarships/all")
        for d in drafts:
            self.assertEqual(d["verification_status"], "Pending")
            self.assertEqual(Client().get(f"/scholarships/{d['id']}").status_code, 404)
            self.assertNotIn(d["title"], titles(html))
        self.assertIn("Singapore International Graduate Award", page("/admin/opportunities?show=pending", make_admin()))


class FilterTests(unittest.TestCase):
    def test_filters(self):
        with mock.patch.object(app_module, "_nairobi_today", return_value=TODAY):
            everything = titles(page("/scholarships/all"))
            cases = {"q=clarendon": ("Clarendon Scholarships", "Gates"), "region=South+America": ("TWAS–FAPESP Postdoctoral Fellowship", "Clarendon"),
                     "region=Middle+East": ("Khalifa University PhD Scholarships — Fall 2027", "Clarendon"),
                     "level=Undergraduate": ("Stipendium Hungaricum Scholarship Programme 2027/28", "Clarendon"), "country=France": ("Clarendon Scholarships", "Eiffel")}
            for query, (has, lacks) in cases.items():
                html = page("/scholarships/all?" + query)
                found = titles(html)
                self.assertIn(has, found, query)
                self.assertFalse([t for t in found if lacks in t], query)
                self.assertTrue(0 < len(found) < len(everything), query)
                self.assertRegex(html, rf"data-scholarship-count>{len(found)} scholarship")
            self.assertEqual(len(titles(page("/scholarships/all?status=CLOSED&region=y&level=z"))), len(everything), "unknown values are ignored, and nothing lists closed ones")
            self.assertIn("No open scholarships found", page("/scholarships/all?q=zzzzzz"))
            self.assertIn(">Clear</a>", page("/scholarships/all"))

    def test_sorting(self):
        with app_module.app.test_request_context():
            app_module.open_db()
            with mock.patch.object(app_module, "_nairobi_today", return_value=TODAY):
                rows = app_module._scholarship_rows()
            app_module.g.db.close()
        self.assertEqual([s["shown_status"] for s in rows], sorted((s["shown_status"] for s in rows), key=lib.STATUS_ORDER.get), "open first")
        for sort, key in (("deadline", "close_date"), ("opening", "open_date")):
            live = [s[key] or "9999" for s in lib.sort_rows(list(rows), sort) if s["shown_status"] != "CLOSED"]
            self.assertEqual(live, sorted(live))

    def test_nationality_rules(self):
        self.assertEqual(directory.eligibility_for("All countries except China", "China"), "not_listed")
        self.assertEqual(directory.eligibility_for("All countries except China", "Kenya"), "open")
        self.assertEqual(directory.eligibility_for("Latin American and Caribbean countries", "Kenya"), "not_listed")
        self.assertEqual(directory.eligibility_for("Latin American and Caribbean countries", "Jamaica"), "check")


class ProviderTests(unittest.TestCase):
    def test_directory_and_profile(self):
        html = page("/scholarships/providers")
        everyone = _one("SELECT COUNT(*) FROM organizations WHERE COALESCE(is_platform,0)=0 AND is_demo=0")[0]
        self.assertEqual(html.count("data-scholarship-provider"), everyone, "v25.2: all on one page")
        with app_module.app.test_request_context():
            app_module.open_db()
            givers = {s["org_id"] for s in app_module._open_scholarships()}
            if app_module.cycles_lib.active_cycle(app_module._all_cycles(), app_module._nairobi_today(), "funding"):
                givers |= {r[0] for r in app_module.g.db.execute("""SELECT c.organization_id FROM provider_contributions c
                    JOIN organizations o ON o.id=c.organization_id WHERE COALESCE(o.is_platform,0)=0 AND o.is_demo=0
                    AND c.status='Received' AND c.verification_status='Verified'""")}
            app_module.g.db.close()
        self.assertEqual(html.count("data-provider-open"), len(givers), "OPEN only with an open scholarship or verified money while funding is open")
        # v25.5: every card has a badge and its own profile; no provider is listed twice
        self.assertEqual(html.count("data-provider-open") + html.count("data-provider-profile"), everyone)
        cards = re.findall(r'stretched-link" href="(/scholarships/providers/\d+)">([^<]+)<', html)
        self.assertEqual((len(cards), len(set(cards)), len({n.strip().lower() for _u, n in cards})), (everyone,) * 3)
        client = Client()
        for url, name in cards:
            self.assertIn(f'<h1 class="h2 fw-bold">{name}</h1>', page(url, client))
        self.assertIn("World Bank", page("/scholarships/providers?q=world+bank"))
        self.assertNotIn("Marie Sk■", page("/scholarships/providers?q=marie"))
        only = page("/scholarships/providers?region=Oceania&category=University")
        self.assertIn("University of Melbourne", only)
        self.assertNotIn("University of Oxford", only)
        org = _one("SELECT id FROM organizations WHERE name='University of Oxford'")[0]
        self.assertIn("Clarendon Scholarships", page(f"/scholarships/providers/{org}"))
        empty = _one("SELECT id FROM organizations WHERE name='Ford Foundation'")[0]
        self.assertIn("Required documents", page(f"/scholarships/providers/{empty}"))
        platform = _one("SELECT id FROM organizations WHERE is_platform=1")[0]
        self.assertEqual(Client().get(f"/scholarships/providers/{platform}").status_code, 404)


class InterestTests(unittest.TestCase):
    def test_express_track_and_remove(self):
        client, email, _r = register_student()
        opp = opp_id("clarendon")
        url = f"/scholarships/{opp}"
        self.assertIn("data-express-interest", page(url, client))
        html = page(url + "/interest", client)
        for text in ("This is not an application.", "does not send anything to University of Oxford", "Check that it fits you", "Open to Kenya."):
            self.assertIn(text, main_part(html))
        client.post(url + "/interest", {"note": "x"})
        sid = _one("SELECT s.id FROM students s JOIN users u ON u.id=s.user_id WHERE u.email=?", (email,))[0]
        rows = lambda t: _one(f"SELECT COUNT(*) FROM {t} WHERE student_id=?", (sid,))[0]
        self.assertEqual(rows("scholarship_interests"), 0, "the confirmation is required")
        for note in ("Ask my lecturer", "Ask my lecturer again"):
            client.post(url + "/interest", {"understood": "yes", "note": note})
        self.assertEqual((rows("scholarship_interests"), rows("saved_opportunities")), (1, 1))
        self.assertEqual(rows("student_applications"), 0, "no application is created")
        dash = page("/my-dashboard", client)
        self.assertIn("My progress: Interested", dash)
        self.assertIn("These are not applications to the providers.", dash)
        self.assertIn("Ask my lecturer again", page("/my-scholarships", client))
        client.post(f"/my-scholarships/{opp}", {"status": "I applied to the provider"})
        self.assertIn("Your record: <strong>I applied to the provider</strong>", page(url, client))
        self.assertEqual(client.post(f"/my-scholarships/{opp}", {"status": "Awarded"}).status_code, 400)
        client.post(f"/opportunities/{opp}/save")
        self.assertEqual(rows("saved_opportunities"), 1, "saving again does not undo an interest")
        conn = _db()
        conn.execute("UPDATE funding_opportunities SET is_open=0 WHERE id=?", (opp,)); conn.commit()
        self.assertIn("No longer listed", page("/my-scholarships", client))
        conn.execute("UPDATE funding_opportunities SET is_open=1 WHERE id=?", (opp,)); conn.commit(); conn.close()
        client.post(f"/my-scholarships/{opp}", {"action": "remove"})
        self.assertEqual((rows("scholarship_interests"), rows("saved_opportunities")), (0, 0))

    def test_private_to_the_student(self):
        one, _e, _r = register_student()
        two, _e2, _r2 = register_student()
        opp = opp_id("schwarzman")
        one.post(f"/scholarships/{opp}/interest", {"understood": "yes", "note": "private words"})
        self.assertNotIn("private words", page("/my-scholarships", two))
        self.assertEqual(two.post(f"/my-scholarships/{opp}", {"status": "Interested"}).status_code, 404)
        for url in (f"/scholarships/{opp}/interest", "/my-scholarships"):
            self.assertIn("/login", Client().get(url).headers["Location"])
        self.assertNotIn("private words", page(f"/admin/opportunities/{opp}/edit", make_admin()))


class StaffTests(unittest.TestCase):
    def test_provider_scholarship_dates_duplicate_archive_restore(self):
        admin = make_admin()
        name = _unique("Test Provider ")
        admin.post("/admin/organizations", {"name": name, "org_type": "Foundation", "provider_category": "Foundation", "country": "Norway"})
        org = _one("SELECT * FROM organizations WHERE name=?", (name,))
        self.assertEqual((org["provider_category"], org["country"]), ("Foundation", "Norway"))
        count = lambda: _one("SELECT COUNT(*) FROM organizations WHERE name=?", (name,))[0]
        admin.post("/admin/organizations", {"name": name.upper()})
        self.assertEqual(count(), 1)
        conn = _db()
        conn.execute("""UPDATE organizations SET verification_status='Verified', verification_date='2026-12-16', verification_source='https://p.example.org',
                        website_url='https://p.example.org' WHERE id=?""", (org["id"],)); conn.commit(); conn.close()
        form = {"organization_id": org["id"], "title": "Fjord Award 2027", "funding_type": "PhD scholarship", "education_levels": "PhD / Doctorate",
                "application_method": directory.EXTERNAL_METHOD, "application_url": "https://p.example.org/a", "funding_level": "Not confirmed",
                "eligible_countries": "All countries", "study_destination": "Norway", "description": "See https://p.example.org/more for more."}
        admin.post("/admin/opportunities", form)
        rows = lambda: _db().execute("SELECT o.* FROM funding_opportunities o JOIN funding_programs p ON p.id=o.program_id WHERE p.organization_id=?", (org["id"],)).fetchall()
        self.assertEqual((len(rows()), rows()[0]["verification_status"]), (1, "Pending"))
        opp = rows()[0]["id"]
        r = admin.post("/admin/opportunities", {**form, "title": "Fjord Awards 2028".replace("Awards", "Award")})
        self.assertIn(f"/admin/opportunities/{opp}/edit", r.headers["Location"])
        self.assertEqual(len(rows()), 1, "the same programme is not added twice")
        self.assertEqual(Client().get(f"/scholarships/{opp}").status_code, 404)
        admin.post(f"/admin/opportunities/{opp}/verify", {"verification_source": "https://p.example.org/a"})
        html = main_part(page(f"/scholarships/{opp}"))
        self.assertIn("Not accepting applications now", html)
        self.assertNotIn("example.org", html)
        today = app_module._nairobi_today()
        dates = lambda **kw: admin.post(f"/admin/opportunities/{opp}/dates", {"verification_source": "https://p.example.org/a", **kw})
        status = lambda: re.search(r"data-scholarship-status>([^<]+)<", page(f"/admin/opportunities/{opp}/edit", admin)).group(1)
        dates(open_date=today.isoformat(), close_date=(today + timedelta(days=9)).isoformat())
        self.assertEqual(status(), "OPEN")
        self.assertEqual(rows()[0]["verification_status"], "Verified")
        dates(open_date=(today + timedelta(days=5)).isoformat())
        self.assertEqual(status(), "OPENING SOON")
        dates(close_date=(today - timedelta(days=1)).isoformat(), application_state="OPEN")
        self.assertEqual(status(), "OPENING SOON", "a past closing date cannot be saved as OPEN")
        dates(application_state="CLOSED")
        self.assertEqual(status(), "CLOSED")
        dates(application_state="OPEN", verification_source="not a link")
        self.assertEqual(status(), "CLOSED", "a source is needed")
        dates(application_state="OPEN")
        self.assertEqual(status(), "OPEN")
        with mock.patch.object(app_module, "_nairobi_today", return_value=today + timedelta(days=lib.CONFIRMATION_DAYS + 1)):
            self.assertEqual(status(), "DATES NOT ANNOUNCED", "an old confirmation is not repeated")
            self.assertIn("Fjord Award", page("/admin/opportunities?show=check", admin))
        admin.post(f"/admin/opportunities/{opp}/archive")
        self.assertEqual(Client().get(f"/scholarships/{opp}").status_code, 404)
        self.assertIn("Fjord Award", page("/admin/opportunities?show=archived", admin))
        admin.post(f"/admin/opportunities/{opp}/restore")
        self.assertEqual(rows()[0]["verification_status"], "Pending", "checked again before students see it")

    def test_only_content_staff(self):
        opp = opp_id("clarendon")
        for role in ("Reviewer", "Support"):
            staff = make_admin(role)
            self.assertEqual(staff.post(f"/admin/opportunities/{opp}/dates", {"application_state": "CLOSED", "verification_source": "https://x.org"}).status_code, 403, role)
        student, _e, _r = register_student()
        student.post(f"/admin/opportunities/{opp}/dates", {"application_state": "CLOSED", "verification_source": "https://x.org"})
        self.assertEqual(_one("SELECT application_state FROM funding_opportunities WHERE id=?", (opp,))[0], "OPEN")


if __name__ == "__main__":
    unittest.main()
