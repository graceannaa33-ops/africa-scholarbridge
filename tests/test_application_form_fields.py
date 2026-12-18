"""Regression checks for the requested education and financial form fields."""
import ast
import unittest
from pathlib import Path


class ApplicationFormFieldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(__file__).resolve().parents[1] / "app.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        fields = {}
        for node in tree.body:
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "APP_FIELDS":
                        fields.update(ast.literal_eval(node.value))
                    elif (isinstance(target, ast.Subscript) and isinstance(target.value, ast.Name)
                          and target.value.id == "APP_FIELDS"):
                        key = ast.literal_eval(target.slice)
                        try:
                            fields[key] = ast.literal_eval(node.value)
                        except ValueError:  # computed lists (v8: step_academic comes from pathways.py)
                            continue
        cls.fields = fields

    def test_retired_fields_are_absent_from_all_active_education_and_financial_sections(self):
        retired = {"Academic Performance/GPA", "Grading System", "University Education History",
                   "Additional Academic Information", "Explanation of Financial Need"}
        active = set()
        for section in ("education_funding", "international_academic", "combined_academic", "financial"):
            active.update(self.fields[section])
        self.assertTrue(retired.isdisjoint(active))

    def test_financial_fields_are_preserved_except_requested_removal(self):
        self.assertEqual(self.fields["financial"], [
            "Household Financial Situation", "Main Source of Financial Support",
            "Parent/Guardian Occupation (optional)", "Number of Household Dependants",
            "Annual Household Income (optional)", "Funding Already Received",
            "Existing Scholarships or Sponsorships",
        ])

    def test_country_university_and_secondary_qualification_fields_exist(self):
        for section in ("education_funding", "international_academic", "combined_academic"):
            self.assertIn("Country of Institution", self.fields[section])
            self.assertIn("University Selection", self.fields[section])
            self.assertIn("Secondary School Qualifications", self.fields[section])

    def test_existing_course_and_study_year_fields_are_retained(self):
        self.assertIn("Course/Programme", self.fields["education_funding"])
        self.assertIn("Field of Study", self.fields["education_funding"])
        self.assertIn("Current Year of Study", self.fields["education_funding"])
        self.assertIn("Expected Graduation Year", self.fields["education_funding"])


if __name__ == "__main__":
    unittest.main()
