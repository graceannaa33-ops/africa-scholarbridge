"""v8 tests: Academic Background with eight education levels (each with its own questions),
funding-only applications without Step 1, and one document list for every pathway.
Shares the temporary database of test_platform_workflows; production data is never touched."""
import json
import re
import unittest

import test_platform_workflows as tpw
from test_platform_workflows import Client, application, make_admin, register_student, start, submit, complete, _db
from test_v5_centralized_workflow import V5Base
import pathways

EXPECTED_LEVELS = ["Secondary School Completed", "Certificate", "Diploma", "Undergraduate Degree",
                   "Postgraduate Diploma", "Master's Degree", "Doctorate (PhD)", "Other"]
EXPECTED_QUESTIONS = {
    "Secondary School Completed": ["Name of secondary school", "Country where you studied", "Secondary school qualification",
                                   "Year completed", "Overall grade/result", "Do you have your examination certificate?",
                                   "Are your results available?"],
    "Certificate": ["Certificate programme/course", "Institution name", "Country of institution", "Year started",
                    "Have you completed the programme?", "Year completed or expected completion", "Do you have your certificate?"],
    "Diploma": ["Diploma programme/course", "Institution name", "Country of institution", "Current year of study", "Year started",
                "Study status", "Expected or actual completion year", "Do you have your diploma certificate?"],
    "Undergraduate Degree": ["Degree programme/course", "Institution/university name", "Country of institution",
                             "Current year of study", "Year started", "Study status", "Expected or actual graduation year",
                             "Previous qualification"],
    "Postgraduate Diploma": ["Postgraduate diploma programme", "Institution/university name", "Country of institution",
                             "Previous undergraduate qualification", "Previous degree programme",
                             "University that awarded the previous degree", "Year previous degree was completed",
                             "Current study status", "Expected or actual completion year"],
    "Master's Degree": ["Master's programme/course", "Institution/university name", "Country of institution",
                        "Previous undergraduate degree", "University that awarded the undergraduate degree",
                        "Year undergraduate degree was completed", "Current year of study", "Study status",
                        "Expected or actual graduation year"],
    "Doctorate (PhD)": ["Research field", "PhD programme/title", "Institution/university name", "Country of institution",
                        "Previous Master's qualification", "University that awarded the Master's degree",
                        "Year Master's degree was completed", "Research status", "Expected or actual completion year"],
    "Other": ["Specify your education level", "Qualification or programme", "Institution name", "Country of institution",
              "Study status", "Year started", "Expected or actual completion year"],
}
YEARS = {"Year Started": "2020", "Completion Year": "2024", "Year Completed": "2022", "Previous Degree Year": "2019"}


def answers(level):
    """A complete, valid set of form values for one level."""
    slug = pathways.level_slug(level)
    out = {"Education Level": level}
    for key, _label, kind, options, _req in pathways.level_questions(level):
        out[f"{slug}__{key}"] = {"text": f"Sample {key}", "country": "Kenya", "year": YEARS.get(key, "2024"),
                                 "select": (options or [""])[0]}[kind]
    return out


def block(html, slug):
    m = re.search(r'<div class="col-12" data-level-questions="%s"( hidden)?\s*>(.*?)\n</div>\n' % re.escape(slug), html, re.S)
    return m.group(1) is not None, m.group(2)


class AcademicLevelTests(V5Base):
    def setUp(self):
        super().setUp()
        self.client, self.email, _ = register_student()
        start(self.client, "both")
        self.client.upload("passport"); self.client.upload("student_visa")  # v20: needed to open the review page

    def data(self):
        return json.loads(application(self.email)["data_json"])

    def test_options_exact_order_without_primary_or_secondary_school(self):
        self.assertEqual(pathways.EDUCATION_LEVELS, EXPECTED_LEVELS)
        html = self.client.get("/application/form?step=academic").get_data(as_text=True)
        shown = re.findall(r'name="Education Level" id="[^"]+" value="([^"]+)"', html)
        self.assertEqual([v.replace("&#39;", "'") for v in shown], EXPECTED_LEVELS)
        for removed in ('value="Primary School"', 'value="Secondary School"', 'value="High School"'):
            self.assertNotIn(removed, html)
        self.client.post("/application/form?step=academic", {"Education Level": "Primary School"})
        self.assertNotEqual(self.data().get("Education Level"), "Primary School")

    def test_each_level_shows_only_its_own_questions(self):  # all eight levels individually
        for level in EXPECTED_LEVELS:
            self.assertEqual([q[1] for q in pathways.level_questions(level)], EXPECTED_QUESTIONS[level], level)
            self.client.post("/application/form?step=academic", {"Education Level": level})
            html = self.client.get("/application/form?step=academic").get_data(as_text=True)
            for other in EXPECTED_LEVELS:
                hidden, content = block(html, pathways.level_slug(other))
                self.assertEqual(hidden, other != level, (level, other))
                if other != level:
                    self.assertNotRegex(content, r"<(input|select)(?![^>]*disabled)[^>]*name=", "hidden questions are disabled")
                else:
                    for label in EXPECTED_QUESTIONS[level]:
                        self.assertIn(label.replace("'", "&#39;"), content, (level, label))

    def test_required_validation_save_and_reload_for_each_level(self):
        for level in EXPECTED_LEVELS:
            self.client.post("/application/form?step=academic", {"Education Level": level})
            review = self.client.get("/application/review").get_data(as_text=True)
            required = [q[1] for q in pathways.level_questions(level) if q[4]]
            self.assertIn("Academic Background: Complete:", review, level)
            for label in required:
                self.assertIn(label.replace("'", "&#39;"), review, (level, label))
            self.client.post("/application/form?step=academic", answers(level))
            data = self.data()
            for key, _l, kind, _o, _r in pathways.level_questions(level):
                self.assertTrue(data.get(key), (level, key))
            review = self.client.get("/application/review").get_data(as_text=True)
            self.assertNotIn("Academic Background: Complete:", review, level)
            # Navigate away and back: the answers are still shown.
            self.client.get("/application/form?step=personal")
            html = self.client.get("/application/form?step=academic").get_data(as_text=True)
            _hidden, content = block(html, pathways.level_slug(level))
            self.assertIn('value="Sample Current or Previous Institution"' if level != "Doctorate (PhD)" else 'value="Sample Research / Study Focus"', content)
            self.assertIn("selected>Kenya<", content)

    def test_optional_question_is_marked_and_not_required(self):
        level = "Secondary School Completed"
        values = answers(level)
        values.pop("secondary-school-completed__Overall Grade")
        self.client.post("/application/form?step=academic", values)
        self.assertNotIn("Academic Background: Complete:", self.client.get("/application/review").get_data(as_text=True))
        html = self.client.get("/application/form?step=academic").get_data(as_text=True)
        self.assertRegex(html, r"Overall grade/result <span class=\"text-muted fw-normal\">\(Optional\)</span>")

    def test_dropdowns_reject_invalid_values(self):
        values = answers("Diploma")
        values["diploma__Study Status"] = "Graduated with honours"
        values["diploma__Year Started"] = "1800"
        values["diploma__Current Institution Country"] = "Atlantis"
        self.client.post("/application/form?step=academic", values)
        data = self.data()
        self.assertEqual((data["Study Status"], data["Year Started"], data["Current Institution Country"]), ("", "", ""))
        values = answers("Certificate")
        values["certificate__Year Started"] = "2024"
        values["certificate__Completion Year"] = "2021"
        self.client.post("/application/form?step=academic", values)
        self.assertIn("cannot be before the year you started", self.client.get("/application/review").get_data(as_text=True))

    def test_hidden_and_previous_level_answers_are_not_kept_as_current(self):
        self.client.post("/application/form?step=academic", answers("Diploma"))
        self.assertEqual(self.data()["Certificate Available"], "Yes")
        values = answers("Master's Degree")
        values["diploma__Certificate Available"] = "Yes"  # a hidden question from another level
        values["phd__Research Status"] = "Completed"
        self.client.post("/application/form?step=academic", values)
        data = self.data()
        self.assertEqual(data["Education Level"], "Master's Degree")
        for key in ("Certificate Available", "Research Status", "Programme Completed"):
            self.assertNotIn(key, data, key)
        self.assertEqual(data["Previous Degree University"], "Sample Previous Degree University")

    def test_answers_show_in_dashboard_review_and_admin_review(self):
        tpw.complete(self.client, "both")
        self.client.post("/application/form?step=academic", answers("Undergraduate Degree"))
        review = self.client.get("/application/review").get_data(as_text=True)
        self.assertIn("Degree programme/course", review)
        self.assertIn("Sample Current Course or Programme", review)
        submit(self.client)
        row = application(self.email)
        self.assertEqual(row["status"], "Submitted")
        admin = make_admin()
        page = admin.get(f"/admin/applications/{row['id']}").get_data(as_text=True)
        for text in ("Current level of education", "Undergraduate Degree", "Institution/university name",
                     "Expected or actual graduation year", "Previous qualification"):
            self.assertIn(text, page)
        self.assertIn('value="Sample Current Course or Programme"', self.client.get("/profile").get_data(as_text=True))

    def test_secondary_school_completed_applicant_can_apply_for_a_bachelors(self):
        self.client.post("/application/form?step=choices", {"Country of Institution": "United Kingdom",
                                                            "University Selection": "University of Oxford",
                                                            "Course/Programme Other": "BSc Economics",
                                                            "Intended Study Level": "Undergraduate / Bachelor's Degree",
                                                            "Intended Intake Month": "September",
                                                            "Intended Intake Year": str(tpw.THIS_YEAR + 1)})
        self.client.post("/application/form?step=academic", answers("Secondary School Completed"))
        data = self.data()
        self.assertEqual((data["Education Level"], data["Intended Study Level"], data["Intended Intake Month"]),
                         ("Secondary School Completed", "Bachelor's Degree", "September"), "v18: shorter names; earlier ones are converted")

    def test_existing_records_with_earlier_levels_remain_accessible(self):
        conn = _db()
        conn.execute("UPDATE student_applications SET data_json=? WHERE id=?",
                     (json.dumps({"Education Level": "High School", "Field of Study": "Law",
                                  "Institution Status": "Previously attended"}), application(self.email)["id"]))
        conn.commit(); conn.close()
        html = self.client.get("/application/form?step=academic").get_data(as_text=True)
        self.assertIn("Your earlier answer was “High School”", html)
        self.client.upload("passport"); self.client.upload("student_visa")  # v26: the name in the record above changed
        self.assertIn("Field of Study", self.client.get("/application/review").get_data(as_text=True), "earlier answers stay on record")
        self.assertEqual(pathways.normalise_level("Undergraduate / Bachelor's Degree"), "Undergraduate Degree")
        self.assertEqual(pathways.normalise_level("PhD / Doctorate"), "Doctorate (PhD)")


class StepsAndDocumentsTests(V5Base):
    def test_funding_only_has_no_step_one_choices(self):
        # v15: funding-only goes straight to Personal Information and never shows University and Programme.
        self.assertEqual([k for k, _t in pathways.steps_for("funding")],
                         ["personal", "academic", "funding", "disbursement", "documents", "review"])
        client, email, _ = register_student()
        start(client, "funding")
        html = client.get("/application/form?step=personal").get_data(as_text=True)
        self.assertIn("Step 1 of 5 — Personal Information", html)
        self.assertNotIn("step=choices", html)
        self.assertNotIn("University (optional)", client.get("/application/form?step=choices").get_data(as_text=True))
        self.assertIn("you do not choose a funding provider", client.get("/application/form?step=funding").get_data(as_text=True))
        for slug in ("admission", "both"):
            keys = [k for k, _t in pathways.steps_for(pathways.SLUG_TO_CODE[slug])]
            self.assertEqual(keys[:3], ["personal", "academic", "choices"])

    def test_documents_shown_and_required_by_pathway(self):
        for slug in ("admission", "funding", "both"):
            client, email, _ = register_student()
            start(client, slug)
            page = client.get("/application/documents-step").get_data(as_text=True)
            for label, req in (("National Identity Card — Front Side", "Required"), ("National Identity Card — Back Side", "Required"),
                               ("Academic Certificate", "Optional"), ("Academic Transcript", "Optional"),
                               ("Other Supporting Document", "Optional")):
                self.assertRegex(page, rf"<strong>{re.escape(label)}</strong>\s*<span class=\"badge[^\"]*\">{req}</span>", (slug, label))
            self.assertNotIn("Photograph", page, "v19: no longer requested")
            travel = "Required"
            found = re.search(r"<strong>Passport</strong>\s*<span class=\"badge[^\"]*\">([^<]+)", page)
            self.assertEqual(found and found.group(1), travel, "v26: needed for every application")
            (self.assertNotIn if slug == "funding" else self.assertIn)('data-document="student_visa"', page, slug)
            self.assertIn("Request Passport or Visa Assistance", page, slug)
            self.assertNotIn("Upload University Admission Letter", page, "v9: admission-letter upload removed")
            self.assertNotIn("If you have already received an admission letter", page)
            complete(client, slug)
            conn = _db()
            conn.execute("DELETE FROM application_documents WHERE application_id=? AND document_key='national_id_back'",
                         (application(email)["id"],))  # test data only: remove one required upload
            conn.commit(); conn.close()
            submit(client)
            self.assertEqual(application(email)["status"], "Draft", f"{slug}: national ID back side required")
            client.upload("national_id_back")
            submit(client)
            self.assertEqual(application(email)["status"], "Submitted", slug)


if __name__ == "__main__":
    unittest.main()
