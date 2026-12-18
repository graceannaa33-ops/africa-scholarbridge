"""Regression tests for the imported university directory.

Run with: python -m unittest discover -s tests
The test uses a temporary SQLite database and never touches production data.
"""
import json
import os
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]


class UniversityDirectoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        os.environ["DATABASE_PATH"] = str(Path(cls.tmp.name) / "test.sqlite")
        import database
        cls.database = database
        database.init_db()
        cls.seed = json.loads((PROJECT / "university_directory_seed.json").read_text(encoding="utf-8"))
        cls.conn = database.get_db()

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()
        cls.tmp.cleanup()
        os.environ.pop("DATABASE_PATH", None)

    def test_exactly_120_seed_records(self):
        self.assertEqual(len(self.seed), 120)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM universities WHERE source_number IS NOT NULL").fetchone()[0], 120)

    def test_24_universities_per_country(self):
        rows = self.conn.execute(
            "SELECT country, COUNT(*) AS n FROM universities WHERE source_number IS NOT NULL GROUP BY country"
        ).fetchall()
        counts = {r["country"]: r["n"] for r in rows}
        expected = {
            "Australia": 24,
            "Canada": 24,
            "Germany": 24,
            "United Kingdom": 24,
            "United States of America": 24,
        }
        self.assertEqual(counts, expected)

    def test_imported_names_and_locations_match_seed(self):
        rows = self.conn.execute(
            "SELECT source_number, name, country, location FROM universities WHERE source_number IS NOT NULL ORDER BY source_number"
        ).fetchall()
        actual = [dict(row) for row in rows]
        expected = [
            {"source_number": x["source_number"], "name": x["name"],
             "country": x["country"], "location": x["location"]}
            for x in sorted(self.seed, key=lambda x: x["source_number"])
        ]
        self.assertEqual(actual, expected)

    def test_no_duplicate_university_country_pairs(self):
        duplicates = self.conn.execute(
            """SELECT name, country, COUNT(*) n FROM universities
               GROUP BY lower(trim(name)), lower(trim(country)) HAVING COUNT(*) > 1"""
        ).fetchall()
        self.assertEqual(duplicates, [])

    def test_seed_is_idempotent(self):
        before = self.conn.execute("SELECT COUNT(*) FROM universities").fetchone()[0]
        self.database.init_db()
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM universities").fetchone()[0], before)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM universities WHERE source_number IS NOT NULL").fetchone()[0], 120)

    def test_worldwide_directory_is_added_to_the_original_120(self):
        # v16: the owner asked for a worldwide directory. The original 120 records stay.
        self.assertFalse((PROJECT / "university_directory_africa_seed.json").exists())
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM universities WHERE is_active=1").fetchone()[0], 7370)
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) FROM universities WHERE is_active=1 AND source_number IS NULL").fetchone()[0], 7251)


if __name__ == "__main__":
    unittest.main()
