"""Regression checks for the 274-entry provider directory presentation."""
import json
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_platform_workflows as tpw
from test_platform_workflows import _db
from test_v21_global_scholarships import page


class ProviderDirectory274Tests(unittest.TestCase):
    def test_seed_and_metadata_reconcile_to_274_unique_providers(self):
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        seed = json.load(open(os.path.join(base, "provider_directory_seed.json"), encoding="utf-8"))
        metadata = json.load(open(os.path.join(base, "data", "providers_meta.json"), encoding="utf-8"))["providers"]
        self.assertEqual(len(seed), 274)
        self.assertEqual(len({x["name"].strip().casefold() for x in seed}), 274)
        self.assertEqual(len(metadata), 274)
        self.assertEqual({x["name"].strip().casefold() for x in seed}, {x.strip().casefold() for x in metadata})

    def test_directory_shows_all_274_with_open_badges_and_profile_links(self):
        html = page("/scholarships/providers")
        # The other test files share this database and add a few providers of their own, so the page is compared with it.
        rows = {str(r[0]): r[1].strip().casefold() for r in _db().execute("SELECT id, name FROM organizations WHERE COALESCE(is_platform,0)=0 AND is_demo=0")}
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        seed = {x["name"].strip().casefold() for x in json.load(open(os.path.join(base, "provider_directory_seed.json"), encoding="utf-8"))}
        self.assertEqual(len(seed - set(rows.values())), 0, "all 274 are there")
        self.assertIn(f"{len(rows)} providers", html)
        self.assertEqual(html.count("data-provider-directory-open"), len(rows))
        ids = re.findall(r'href="/scholarships/providers/(\d+)"', html)
        self.assertEqual((len(ids), set(ids)), (len(rows), set(rows)))

    def test_search_filter_and_profile_routes_remain_available(self):
        html = page("/scholarships/providers?q=Ford+Foundation")
        self.assertIn("Ford Foundation", html)
        self.assertEqual(html.count("data-provider-directory-open"), 1)
        org_id = _db().execute("SELECT id FROM organizations WHERE name='Ford Foundation'").fetchone()[0]
        self.assertEqual(tpw.Client().get(f"/scholarships/providers/{org_id}").status_code, 200)
