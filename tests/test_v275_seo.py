"""v27.5: country pages, internal links, page numbers that do not exist, shorter titles, and university facts.
Approved by the owner on 21 December 2026. Nothing here may invent a fact: every number comes from the records."""
import json
import os
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_platform_workflows as tpw  # noqa: E402,F401
from test_platform_workflows import Client, _db, university_id  # noqa: E402
import directory  # noqa: E402

SITE = "https://africascholarbridge.co.ke"
BRAND = " | Africa ScholarBridge"
HOME_TITLE = "Africa ScholarBridge | Study Abroad &amp; Scholarships for Africans"  # Option B, approved 21 Dec 2026


def get(url):
    r = Client().get(url)
    return r, r.get_data(as_text=True)


def page(url):
    r, html = get(url)
    assert r.status_code == 200, (url, r.status_code)
    return html


def head(html):
    return html.split("</head>")[0]


def title(html):
    return re.search(r"<title>(.*?)</title>", html).group(1)


def canonical(html):
    found = re.search(r'rel="canonical" href="([^"]+)"', head(html))
    return found.group(1) if found else None


def db_rows(sql, args=()):
    conn = _db()
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def qualifying():
    return {r["country"]: r for r in db_rows(
        f"""SELECT country, COUNT(*) AS total, SUM({directory.DETAILED_SQL}) AS detailed FROM universities WHERE is_active=1
            GROUP BY country HAVING SUM({directory.DETAILED_SQL}) >= ?""", (directory.COUNTRY_PAGE_MIN,))}


def sitemap_urls():
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    return [u.find(ns + "loc").text for u in ET.fromstring(Client().get("/sitemap.xml").data)]


class CountryPageTests(unittest.TestCase):
    def test_hub_lists_exactly_the_countries_with_enough_details(self):
        html = page("/universities/countries")
        slugs = set(re.findall(r'href="/universities/country/([a-z0-9-]+)"', html))
        self.assertEqual(slugs, {directory.country_slug(c) for c in qualifying()})
        self.assertGreaterEqual(len(slugs), 20)
        self.assertEqual(canonical(html), SITE + "/universities/countries")

    def test_country_page_counts_come_from_the_records(self):
        germany = qualifying()["Germany"]
        html = page("/universities/country/germany")
        self.assertIn(f"lists {germany['total']:,} universities in Germany", html)
        self.assertIn(f"{germany['detailed']:,} have published study details", html)
        self.assertEqual(canonical(html), SITE + "/universities/country/germany")
        self.assertIn("<h1", html)
        self.assertEqual(html.count("<h1"), 1)

    def test_every_university_of_the_country_is_listed_once(self):
        for name in ("Germany", "United States of America"):
            slug = directory.country_slug(name)
            expected = {r["id"] for r in db_rows("SELECT id FROM universities WHERE is_active=1 AND country=?", (name,))}
            seen, n = [], 1
            while True:
                r, html = get(f"/universities/country/{slug}?page={n}" if n > 1 else f"/universities/country/{slug}")
                if r.status_code == 404:
                    break
                self.assertEqual(canonical(html), SITE + f"/universities/country/{slug}" + (f"?page={n}" if n > 1 else ""))
                seen += [int(x) for x in re.findall(r'class="asb-uni-name" href="/universities/(\d+)"', html)]
                n += 1
            self.assertEqual((len(seen), set(seen)), (len(expected), expected), name)
            r, html = get(f"/universities/country/{slug}?page={n}")
            self.assertEqual((r.status_code, r.headers.get("X-Robots-Tag")), (404, "noindex"))
            self.assertIsNone(canonical(html))

    def test_unknown_and_thin_countries_have_no_page(self):
        thin = db_rows(f"SELECT country FROM universities WHERE is_active=1 GROUP BY country HAVING SUM({directory.DETAILED_SQL}) < ?",
                       (directory.COUNTRY_PAGE_MIN,))[0]["country"]
        for url in ("/universities/country/atlantis", f"/universities/country/{directory.country_slug(thin)}",
                    "/universities/country/germany?page=0", "/universities/country/germany?page=-1"):
            r, html = get(url)
            self.assertEqual((r.status_code, r.headers.get("X-Robots-Tag")), (404, "noindex"), url)
            self.assertIn('name="robots" content="noindex"', html)

    def test_slugs(self):
        self.assertEqual(directory.country_slug("Côte d'Ivoire"), "cote-d-ivoire")
        self.assertEqual(directory.country_slug("United States of America"), "united-states-of-america")
        slugs = [directory.country_slug(c) for c in qualifying()]
        self.assertEqual(len(slugs), len(set(slugs)))


class LinkTests(unittest.TestCase):
    def test_homepage_and_directory_link_to_country_pages(self):
        for url in ("/", "/universities"):
            html = page(url)
            self.assertIn('href="/universities/countries"', html, url)
            self.assertGreaterEqual(len(set(re.findall(r'href="/universities/country/[a-z0-9-]+"', html))), 10, url)

    def test_university_links_to_its_country_page_and_breadcrumb(self):
        uid = university_id("Heidelberg University")
        html = page(f"/universities/{uid}")
        self.assertGreaterEqual(html.count('href="/universities/country/germany"'), 2)
        data = json.loads(re.search(r'<script type="application/ld\+json"[^>]*>(.+?)</script>', html).group(1))
        crumbs = next(x for x in data["@graph"] if x["@type"] == "BreadcrumbList")["itemListElement"]
        self.assertEqual([c["name"] for c in crumbs], ["Home", "Universities", "Germany", "Heidelberg University"])
        self.assertEqual(crumbs[2]["item"], SITE + "/universities/country/germany")

    def test_university_without_a_country_page_links_to_the_filtered_directory(self):
        html = page(f"/universities/{university_id('University of Nairobi')}")
        self.assertIn('href="/universities?country=Kenya"', html)
        self.assertNotIn("/universities/country/kenya", html)

    def test_directory_filtered_on_a_country_points_to_its_page(self):
        self.assertIn('href="/universities/country/germany"', page("/universities?country=Germany"))


class PageNumberTests(unittest.TestCase):
    def test_pages_beyond_the_list_are_not_found(self):
        total = int(re.search(r"data-result-count>([\d,]+)", page("/universities")).group(1).replace(",", ""))
        last = -(-total // 24)
        self.assertEqual(canonical(page(f"/universities?page={last}")), SITE + f"/universities?page={last}")
        for n in (last + 1, 9999, 0, -3):
            r, html = get(f"/universities?page={n}")
            self.assertEqual((r.status_code, r.headers.get("X-Robots-Tag")), (404, "noindex"), n)
            self.assertIsNone(canonical(html))
        r, html = get("/universities?country=Ghana&page=50")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(canonical(page("/universities?page=abc")), SITE + "/universities", "no number: the first page, as before")


class TitleTests(unittest.TestCase):
    def test_homepage_title_is_the_approved_one(self):
        self.assertEqual(title(page("/")), HOME_TITLE)

    def test_branded_titles_fit(self):
        urls = sitemap_urls()
        for url in [u for u in urls if not re.search(r"/universities/\d+$", u)] + urls[::40]:
            path = url[len(SITE):]
            if path == "/":
                continue
            t = title(page(path)).replace("&amp;", "&").replace("&#39;", "'")
            if t.endswith(BRAND):
                self.assertLessEqual(len(t), 65, path)
            else:  # the name alone is long: it keeps the name and drops the brand
                self.assertGreater(len(t) + len(BRAND), 65, path)

    def test_long_university_name_keeps_the_name(self):
        uid = university_id("Heidelberg University")
        self.assertEqual(title(page(f"/universities/{uid}")), "Heidelberg University, Germany" + BRAND)


class UniversityFactsTests(unittest.TestCase):
    def test_facts_are_only_what_is_recorded(self):
        row = db_rows("SELECT * FROM universities WHERE is_active=1 AND institution_type IS NULL AND founded_year IS NULL LIMIT 1")
        if row:
            html = page(f"/universities/{row[0]['id']}")
            glance = html.split("data-at-a-glance")[1].split("</section>")[0]
            self.assertNotIn("<dt class=\"col-sm-4\">Type</dt>", glance)
            self.assertNotIn("Founded", glance)
        stanford = db_rows("SELECT * FROM universities WHERE name='Stanford University'")[0]
        html = page(f"/universities/{stanford['id']}")
        glance = html.split("data-at-a-glance")[1].split("</section>")[0]
        self.assertIn(stanford["location"], glance)
        if stanford["founded_year"]:
            self.assertIn(str(stanford["founded_year"]), glance)
        listed = len([p for p in (stanford["programmes"] or "").splitlines() if p.strip()])
        if listed:
            self.assertIn(f"{listed:,}", glance)

    def test_description_mentions_subjects_from_the_record(self):
        uid = university_id("Heidelberg University")
        areas = directory.split_areas(db_rows("SELECT subject_areas FROM universities WHERE id=?", (uid,))[0]["subject_areas"])
        description = re.search(r'name="description" content="([^"]+)"', page(f"/universities/{uid}")).group(1).replace("&amp;", "&")
        self.assertIn(areas[0], description)
        self.assertLessEqual(len(description), 160)


class SitemapTests(unittest.TestCase):
    def test_sitemap_keeps_everything_and_adds_country_pages(self):
        urls = sitemap_urls()
        self.assertEqual(len(urls), len(set(urls)))
        self.assertIn(SITE + "/universities/countries", urls)
        for country in qualifying():
            self.assertIn(SITE + "/universities/country/" + directory.country_slug(country), urls)
        detailed = db_rows(f"SELECT id FROM universities WHERE is_active=1 AND {directory.DETAILED_SQL}")
        self.assertEqual(sum(bool(re.search(r"/universities/\d+$", u)) for u in urls), len(detailed))
        for url in [u for u in urls if "/country/" in u][::7]:
            self.assertEqual(canonical(page(url[len(SITE):])), url)

    def test_robots_and_verification_unchanged(self):
        robots = Client().get("/robots.txt").get_data(as_text=True)
        self.assertNotIn("/universities/country", robots)
        self.assertIn(f"Sitemap: {SITE}/sitemap.xml", robots)
        with mock.patch.dict(os.environ, {"GOOGLE_SITE_VERIFICATION": "abc"}):
            for url in ("/", "/universities/country/germany", "/universities/countries"):
                self.assertIn('<meta name="google-site-verification" content="abc">', page(url))


if __name__ == "__main__":
    unittest.main()
