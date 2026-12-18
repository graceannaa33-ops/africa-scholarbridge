"""v27: checks that run over every address of the site, so that a new page cannot forget a protection."""
import os
import re
import sys
import unittest

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, make_admin, register_student  # noqa: E402
import app as app_module  # noqa: E402

APP = app_module.app
STAFF_BEFORE_LOGIN = {"admin_login", "admin_login_code"}


def rules(method):
    for rule in APP.url_map.iter_rules():
        if method in rule.methods and rule.endpoint != "static":
            kind = lambda a: rule._converters[a].__class__.__name__
            values = {a: "site" if kind(a) == "AnyConverter" else "secondary" if kind(a) in ("UnicodeConverter", "PathConverter") else 1 for a in rule.arguments}
            with APP.test_request_context():
                yield rule.endpoint, app_module.url_for(rule.endpoint, **values)


class EveryAddressTests(unittest.TestCase):
    def test_staff_pages_never_open_for_visitors_or_students(self):
        seen = 0
        for endpoint, path in rules("GET"):
            if not path.startswith("/admin") or endpoint in STAFF_BEFORE_LOGIN:
                continue
            seen += 1
            self.assertIn(Client().get(path).status_code, (302, 405), path)
        student, _e, _r = register_student()
        for endpoint, path in rules("GET"):
            if path.startswith("/admin") and endpoint not in STAFF_BEFORE_LOGIN:
                with student.c.session_transaction() as s:
                    keep = dict(s)
                self.assertIn(student.get(path).status_code, (302, 403, 405), path)
                with student.c.session_transaction() as s:
                    s.update(keep)
        self.assertGreater(seen, 60)

    def test_every_form_needs_its_token(self):
        admin = make_admin()
        for endpoint, path in rules("POST"):
            self.assertEqual(admin.c.post(path, data={"x": "1"}).status_code, 400, (endpoint, path))

    def test_support_staff_cannot_change_other_areas(self):
        support = make_admin("Support")
        for path in ("/admin/team", "/admin/backups", "/admin/settings", "/admin/banks"):
            self.assertIn(support.post(path, {"action": "x"}).status_code, (403, 405), path)

    def test_headers_on_every_kind_of_page(self):
        for path in ("/", "/login", "/admin/login", "/nothing-here", "/robots.txt"):
            h = Client().get(path).headers
            self.assertEqual((h["X-Content-Type-Options"], h["X-Frame-Options"]), ("nosniff", "DENY"), path)
            self.assertIn("frame-ancestors 'none'", h["Content-Security-Policy"])
            self.assertNotIn("'unsafe-inline'", h["Content-Security-Policy"].split("script-src")[1])


class TemplateTests(unittest.TestCase):
    def files(self):
        for folder, _d, names in os.walk(os.path.join(PROJECT, "templates")):
            for name in names:
                if name.endswith(".html"):
                    with open(os.path.join(folder, name), encoding="utf-8") as fh:
                        yield os.path.relpath(os.path.join(folder, name), PROJECT), fh.read()

    def test_forms_pictures_and_tables(self):
        for name, text in self.files():
            if "email" + os.sep in name:
                continue
            for form in re.findall(r"<form\b[^>]*method=\"post\".*?</form>", text, re.S | re.I):
                self.assertIn("csrf_token", form, name)
            self.assertIsNone(re.search(r"<th[^>]*></th>", text), f"{name}: a column without a name")
            for picture in re.findall(r"<img\b(?:[^>{]|\{\{.*?\}\}|\{%.*?%\})*>", text):
                self.assertIn("alt=", picture, name)

    def test_links_to_other_websites_are_safe(self):
        for name, text in self.files():
            for link in re.findall(r"<a\b[^>]*target=\"_blank\"[^>]*>", text):
                if "url_for(" not in link:  # our own pages are no danger
                    self.assertIn("noopener", link, name)


class SearchTests(unittest.TestCase):
    def test_every_address_in_the_sitemap_opens_and_can_be_indexed(self):
        import html
        c = Client()
        found = re.findall(r"<loc>https://africascholarbridge\.co\.ke([^<]*)</loc>", c.get("/sitemap.xml").get_data(as_text=True))
        self.assertEqual(len(found), len(set(found)))
        plain = [p for p in found if not re.search(r"/\d+$", p)]
        detail = [p for p in found if re.search(r"/\d+$", p)]
        for path in plain + detail[::max(1, len(detail) // 60)]:
            r = c.get(path)
            text = r.get_data(as_text=True)
            self.assertEqual(r.status_code, 200, path)
            self.assertNotIn("noindex", text[:5000], path)
            self.assertIn(f'<link rel="canonical" href="https://africascholarbridge.co.ke{path}"', html.unescape(text), path)
            self.assertEqual(len(re.findall(r"<h1\b", text)), 1, path)
            description = html.unescape(re.search(r'<meta name="description" content="([^"]*)"', text).group(1))
            self.assertTrue(40 <= len(description) <= 200, (path, len(description)))

    def test_private_pages_are_never_offered(self):
        client, _e, _r = register_student()
        for path in ("/my-dashboard", "/my-admission", "/notifications", "/travel-documents", "/profile"):
            r = client.get(path)
            if r.status_code == 200:
                self.assertIn("noindex", r.get_data(as_text=True) + str(r.headers), path)
        robots = Client().get("/robots.txt").get_data(as_text=True)
        for path in ("/admin", "/my-admission", "/application/", "/travel-documents", "/profile"):
            self.assertIn(f"Disallow: {path}", robots)


if __name__ == "__main__":
    unittest.main()
