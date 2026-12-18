"""v18: registration, African countries and calling codes, document rules, cycle migration, site content, admin search."""
import json
import os
import re
import sqlite3
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_platform_workflows as tpw  # noqa: E402
from test_platform_workflows import (Client, _db, _one, _unique, application, complete, make_admin, register_student,  # noqa: E402
                                     start, submit)
import countries_lib  # noqa: E402
import cycles  # noqa: E402
import pathways  # noqa: E402
import student_accounts  # noqa: E402

# The 54 member states of the African Union that are UN members, with ITU calling codes, written out independently.
AFRICA = dict(DZ=213, AO=244, BJ=229, BW=267, BF=226, BI=257, CV=238, CM=237, CF=236, TD=235, KM=269, CD=243, CG=242, CI=225, DJ=253, EG=20,
              GQ=240, ER=291, SZ=268, ET=251, GA=241, GM=220, GH=233, GN=224, GW=245, KE=254, LS=266, LR=231, LY=218, MG=261, MW=265, ML=223,
              MR=222, MU=230, MA=212, MZ=258, NA=264, NE=227, NG=234, RW=250, ST=239, SN=221, SC=248, SL=232, SO=252, ZA=27, SS=211, SD=249,
              TZ=255, TG=228, TN=216, UG=256, ZM=260, ZW=263)
TERRITORIES = dict(YT=262, RE=262, SH=290, EH=212)


def form(**changes):
    base = {"first_name": "Chidi", "middle_name": "", "last_name": "Okafor", "email": _unique("reg") + "@example.org", "country": "Nigeria",
            "phone": "0803 123 4567", "password": "river-stone-42", "confirm_password": "river-stone-42"}
    return {**base, **changes}


def student_row(email):
    return _one("SELECT s.*, u.password_hash, u.email_verification_required FROM students s JOIN users u ON u.id=s.user_id WHERE u.email=?", (email,))


class RegistrationTests(unittest.TestCase):
    def test_every_african_country_with_its_code_and_flag(self):
        html = Client().get("/register").get_data(as_text=True)
        listed = {iso.upper(): int(code) for iso, code in re.findall(r'data-iso="(\w\w)" data-code="\+(\d+)"', html)}
        self.assertEqual(listed, {**AFRICA, **TERRITORIES})
        for iso in listed:
            self.assertEqual(Client().get(f"/static/vendor/flags/{iso.lower()}.svg").status_code, 200, iso)
        for country in ("United States of America", "India", "France"):
            self.assertNotIn(f'value="{country}"', html)

    def test_valid_mobile_number_is_accepted_for_every_country(self):
        import phonenumbers
        for country in countries_lib.african_countries():
            iso = countries_lib.iso_code(country)
            example = phonenumbers.example_number_for_type(iso, phonenumbers.PhoneNumberType.MOBILE) or phonenumbers.example_number(iso)
            for style in (phonenumbers.PhoneNumberFormat.NATIONAL, phonenumbers.PhoneNumberFormat.INTERNATIONAL):
                number, error = student_accounts.parse_phone(phonenumbers.format_number(example, style), country)
                self.assertIsNone(error, (country, style))
                self.assertTrue(number.startswith(student_accounts.calling_code(country)), country)

    def test_register_opens_the_dashboard_and_login_works_at_once(self):
        c, data = Client(), form(middle_name="Emeka")
        r = c.post("/register", data)
        self.assertIn("/my-dashboard", r.headers["Location"])
        c.keep_token()
        self.assertEqual(c.get("/my-dashboard").status_code, 200)
        row = student_row(data["email"])
        self.assertEqual((row["first_name"], row["middle_name"], row["last_name"], row["full_name"]), ("Chidi", "Emeka", "Okafor", "Chidi Emeka Okafor"))
        self.assertEqual((row["registration_country"], row["country_iso"], row["calling_code"], row["phone"]), ("Nigeria", "NG", "+234", "+2348031234567"))
        self.assertNotIn("river-stone-42", row["password_hash"])
        self.assertEqual(row["email_verification_required"], 0)
        self.assertIn("Nigeria (+234)", c.get("/profile").get_data(as_text=True))
        self.assertIn("+234 803 123 4567", c.get("/profile").get_data(as_text=True))
        other = Client()
        self.assertIn("/my-dashboard", other.post("/login", {"email": data["email"].upper(), "password": "river-stone-42"}).headers["Location"])

    def test_errors_are_shown_at_the_field_and_passwords_are_never_sent_back(self):
        for changes, message in (
                ({"country": "India", "phone": "9876543210"}, "Select your country from the list."),
                ({"country": ""}, "Select your country from the list."),
                ({"phone": ""}, "Enter your phone number."), ({"phone": "abc"}, "Enter your phone number."),
                ({"first_name": ""}, "Enter your first name."), ({"last_name": "<b>x</b>"}, "using letters only"),
                ({"email": "nope"}, "Enter a valid email address"), ({"password": "short1", "confirm_password": "short1"}, "Use at least 8 characters"),
                ({"password": "onlyletters", "confirm_password": "onlyletters"}, "at least one letter and one number"),
                ({"password": "password123", "confirm_password": "password123"}, "easy to guess"),
                ({"confirm_password": "river-stone-43"}, "The two passwords are not the same.")):
            data = form(**changes)
            r = Client().post("/register", data)
            html = r.get_data(as_text=True)
            self.assertEqual(r.status_code, 400, changes)
            self.assertIn(message, html, changes)
            self.assertIsNone(student_row(data["email"]), changes)
            self.assertNotIn("river-stone-4", html)

    def test_duplicate_email_is_refused(self):
        data = form()
        Client().post("/register", data)
        r = Client().post("/register", {**form(), "email": data["email"].upper()})
        self.assertEqual(r.status_code, 400)
        self.assertIn("already exists", r.get_data(as_text=True))
        self.assertEqual(_one("SELECT COUNT(*) FROM users WHERE lower(email)=?", (data["email"],))[0], 1)

    def test_independent_password_buttons_and_no_travel_questions(self):
        html = Client().get("/register").get_data(as_text=True)
        self.assertEqual(re.findall(r'data-toggle-password="(\w+)"', html), ["password", "confirm_password"])
        self.assertEqual(html.count("bi bi-eye"), 2)
        main = html.split("<main")[1].split("</main>")[0].lower()
        for word in ("passport", "visa", "verif"):
            self.assertNotIn(word, main)

    def test_names_with_accents_and_marks(self):
        for name in ("Aïcha", "N'Golo", "Anne-Marie", "José", "ምህረት"):
            self.assertIsNone(student_accounts.name_error(name, "first name"), name)


class EligibilityTests(unittest.TestCase):
    def test_staff_manage_countries_without_touching_accounts(self):
        data = form(country="Togo", phone="90112345")
        Client().post("/register", data)
        self.assertIsNotNone(student_row(data["email"]))
        admin = make_admin()
        keep = [c for c in countries_lib.african_countries() if c != "Togo"]
        post = lambda a, **kw: a.c.post("/admin/eligibility", data={"csrf_token": "test-token", "country": keep, **kw})
        self.assertEqual(post(make_admin("Manager"), reason="x").status_code, 403)
        post(admin)
        self.assertEqual(_one("SELECT is_eligible FROM eligible_countries WHERE country='Togo'")[0], 1, "a reason is needed")
        post(admin, reason="Temporary pause")
        try:
            self.assertEqual(Client().post("/register", form(country="Togo", phone="90112345")).status_code, 400)
            c = Client()
            self.assertIn("/my-dashboard", c.post("/login", {"email": data["email"], "password": data["password"]}).headers["Location"])
            self.assertIn("eligibility_updated", [r[0] for r in _db().execute("SELECT action FROM admin_audit_log")])
        finally:
            conn = _db(); conn.execute("UPDATE eligible_countries SET is_eligible=1"); conn.commit(); conn.close()

    def test_registered_country_decides_the_matching_scholarships(self):
        c, data = Client(), form()
        c.post("/register", data)
        self.assertRegex(c.get("/scholarships/all").get_data(as_text=True), r"<option[^>]*selected[^>]*>Nigeria")


class DocumentRuleTests(unittest.TestCase):
    def req(self, **data):
        return {k: r for k, _l, _h, r in pathways.document_requirements("funding", data)}

    def test_academic_documents_are_required_only_when_they_apply(self):
        for data, certificate, transcript in (
                ({"Education Level": "Secondary School Completed", "Certificate Available": "Yes"}, "Required", "Optional"),
                ({"Education Level": "Secondary School Completed", "Certificate Available": "Awaiting certificate"}, "Optional", "Optional"),
                ({"Education Level": "Undergraduate Degree", "Study Status": "Currently studying", "Current Year of Study": "Year 1"}, "Optional", "Optional"),
                ({"Education Level": "Undergraduate Degree", "Study Status": "Currently studying", "Current Year of Study": "Year 3"}, "Optional", "Required"),
                ({"Education Level": "Undergraduate Degree", "Study Status": "Completed"}, "Required", "Required"),
                ({"Education Level": "Master's Degree"}, "Required", "Required")):
            r = self.req(**data)
            self.assertEqual((r["kcse_certificate"], r["academic_transcript"]), (certificate, transcript), data)

    def test_applications_submitted_earlier_are_not_asked_again(self):
        client, email, _ = register_student()
        start(client, "funding"); complete(client, "funding"); submit(client)
        app_id = application(email)["id"]
        self.assertEqual(application(email)["document_rules"], 26)
        conn = _db()
        conn.execute("DELETE FROM application_documents WHERE application_id=? AND document_key='kcse_certificate'", (app_id,))
        conn.commit()
        self.assertIn("Add your Academic Certificate", client.get("/dashboard").get_data(as_text=True))
        conn.execute("UPDATE student_applications SET document_rules=NULL WHERE id=?", (app_id,))
        conn.commit(); conn.close()
        self.assertNotIn("Add your Academic Certificate", client.get("/dashboard").get_data(as_text=True))


class SimpleFormTests(unittest.TestCase):
    def test_purposes_destination_and_conditional_questions(self):
        client, email, _ = register_student()
        start(client, "funding")
        html = client.get("/application/form?step=funding").get_data(as_text=True)
        for text in ("Tuition fees", "Accommodation", "Learning materials", "Living expenses", "Full education support", "Doctoral Degree",
                     "Country where you study or want to study", "Annual Household Income"):
            self.assertIn(text, html)
        key = "Type of Financial Assistance Requested"
        client.c.post("/application/form?step=funding", data={"csrf_token": "test-token", key: ["Tuition fees", "Other", "Gold"], "Other Funding Purpose": "Laptop",
                                                              "Household Financial Situation": "Low income", "Study Destination": "Ghana", "Preferred Study Level": "Diploma"})
        data = json.loads(application(email)["data_json"])
        self.assertEqual((data[key], data["Other Funding Purpose"], data["Study Destination"]), ("Tuition fees, Other", "Laptop", "Ghana"))
        client.c.post("/application/form?step=funding", data={"csrf_token": "test-token", key: ["Accommodation"], "Other Funding Purpose": "Laptop",
                                                              "Household Financial Situation": "Low income", "Study Destination": "Atlantis"})
        data = json.loads(application(email)["data_json"])
        self.assertEqual((data["Other Funding Purpose"], data["Study Destination"]), ("", ""))
        self.assertNotIn("Study Destination", pathways.funding_fields_for("both", "Kenya"), "known from the university already")
        self.assertNotIn("Annual Household Income (optional)", pathways.funding_fields_for("funding", "Ghana"), "the bands are in Kenyan shillings")

    def test_education_status(self):
        client, email, _ = register_student()
        start(client, "admission")
        client.post("/application/form?step=academic", {**tpw.ACADEMIC_SECONDARY, "Current Education Status": "Completed secondary school"})
        self.assertEqual(json.loads(application(email)["data_json"])["Current Education Status"], "Completed secondary school")


class CycleMigrationTests(unittest.TestCase):
    def test_only_current_standard_cycles_move_and_only_once(self):
        conn = sqlite3.connect(":memory:")
        cur = conn.cursor()
        cols = "opens_on, closes_on, disbursement_from, disbursement_to, admission_letters_from, admission_letters_to"
        cur.executescript(f"""CREATE TABLE app_settings(key TEXT PRIMARY KEY, value TEXT);
            CREATE TABLE application_cycles(id INTEGER PRIMARY KEY, code TEXT, cycle_type TEXT, year INTEGER, {cols}, notes TEXT, updated_at TEXT);
            CREATE TABLE application_cycle_history(cycle_id, action, details);""")
        for code, kind, year in (("2026-JUN", "June", 2026), ("2027-JAN", "January", 2027), ("2027-JUN", "June", 2027)):
            cur.execute(f"INSERT INTO application_cycles(code, cycle_type, year, {cols}) VALUES(?,?,?,?,?,?,?,?,?)", (code, kind, year, *cycles._v6_dates(kind, year).values()))
        cur.execute("UPDATE application_cycles SET closes_on='2027-07-15' WHERE code='2027-JUN'")
        cycles.migrate(cur, date(2026, 12, 16))
        rows = {r[0]: r[1:] for r in cur.execute("SELECT code, opens_on, closes_on, disbursement_from, disbursement_to FROM application_cycles")}
        self.assertEqual(rows["2027-JAN"], ("2026-11-01", "2027-01-31", "2027-02-01", "2027-04-30"))
        self.assertEqual(rows["2026-JUN"][1], "2026-06-30", "a finished cycle keeps its history")
        self.assertEqual(rows["2027-JUN"][1], "2027-07-15", "dates set by an administrator are kept")
        self.assertEqual(json.loads(cur.execute("SELECT value FROM app_settings").fetchone()[0]), {"moved": ["2027-JAN"], "kept": ["2027-JUN"]})
        cur.execute("UPDATE application_cycles SET opens_on='2026-10-01', closes_on='2026-12-31' WHERE code='2027-JAN'")
        cycles.migrate(cur, date(2026, 12, 17))
        self.assertEqual(cur.execute("SELECT closes_on FROM application_cycles WHERE code='2027-JAN'").fetchone()[0], "2026-12-31", "never applied twice")

    def test_student_dashboard_shows_the_cycle(self):
        client, email, _ = register_student()
        html = client.get("/my-dashboard").get_data(as_text=True)
        self.assertIn("data-my-cycle", html)
        start(client, "funding"); complete(client, "funding"); submit(client)
        block = client.get("/my-dashboard").get_data(as_text=True).split("data-my-cycle")[1].split("</section>")[0]
        for text in ("Applications open", "Applications close", "Application status", "Funding assessment", "Expected disbursement",
                     "Only for students whose funding is approved"):
            self.assertIn(text, block)


class SiteContentTests(unittest.TestCase):
    def test_figure_is_hidden_until_its_records_are_confirmed(self):
        home = lambda: Client().get("/").get_data(as_text=True) + Client().get("/about").get_data(as_text=True)
        self.assertEqual(home().count("Established in 2023, Africa ScholarBridge is committed"), 2)
        self.assertNotIn("500,000", home())
        admin = make_admin()
        data = {"founded_year": "2023", "statement": "Established in 2023, Africa ScholarBridge is committed to education.", "beneficiaries": "500,000",
                "beneficiaries_label": "Students Benefited Across Africa", "publish": "yes"}
        self.assertEqual(admin.post("/admin/site-content", data).status_code, 400)
        self.assertNotIn("500,000", home())
        self.assertEqual(make_admin("Manager").post("/admin/site-content", data).status_code, 403)
        admin.post("/admin/site-content", {**data, "evidence": "Beneficiary register 2023-2026", "confirm_evidence": "yes"})
        html = home()
        self.assertEqual(html.count("500,000"), 2)
        self.assertIn("Students Benefited Across Africa", html)
        self.assertIn("According to Africa ScholarBridge&#39;s own records", html.replace("ScholarBridge's", "ScholarBridge&#39;s"))
        self.assertNotIn("Beneficiary register", html, "the evidence note is internal")
        admin.post("/admin/site-content", {k: v for k, v in data.items() if k != "publish"})
        self.assertNotIn("500,000", home())


class AdminSearchTests(unittest.TestCase):
    def test_search_and_pathway_filter(self):
        client, email, _ = register_student()
        start(client, "both")
        ref = application(email)["reference"]
        admin = make_admin()
        find = lambda q: admin.get("/admin/accounts?" + q).get_data(as_text=True)
        self.assertIn(email, find("q=" + ref))
        self.assertIn(email, find("q=" + ref + "&pathway=both&country=Kenya"))
        self.assertIn("No student accounts found", find("q=" + ref + "&pathway=funding"))
        self.assertIn(ref, find("q=" + email))
        self.assertIn("No student accounts found", find("pathway=none&q=" + email))


if __name__ == "__main__":
    unittest.main()
