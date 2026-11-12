"""Shared fixtures for Africa ScholarBridge tests.

The app creates its database and upload folders at import time, so the
environment is pointed at a throwaway directory BEFORE `app` is imported.
Nothing here touches the real database/ or uploads/ folders.
"""
import io
import os
import sys
import tempfile
import uuid
from datetime import date, timedelta

import pytest

_TMP = tempfile.mkdtemp(prefix="asb-tests-")
os.environ["DATABASE_PATH"] = os.path.join(_TMP, "test.db")
os.environ["UPLOAD_ROOT"] = os.path.join(_TMP, "uploads")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402
from database import get_db  # noqa: E402


def _ensure_cycle():
    db = get_db()
    if not db.execute("SELECT 1 FROM funding_cycles WHERE is_current = 1").fetchone():
        d = lambda n: (date.today() + timedelta(days=n)).isoformat()  # noqa: E731
        db.execute(
            """INSERT INTO funding_cycles (name, year, open_date, close_date, status, is_current)
               VALUES ('Test Cycle', '2026/2027', ?, ?, 'Open', 1)""",
            (d(-30), d(180)),
        )
        db.commit()
    db.close()


@pytest.fixture()
def client():
    app_module.app.config["TESTING"] = True
    _ensure_cycle()
    with app_module.app.test_client() as c:
        yield c


APPLICANT = {"full_name": "Amina Wanjiru Otieno", "date_of_birth": "2003-05-14"}


@pytest.fixture()
def student(client):
    """A freshly registered Kenyan student whose application has reached
    the review/confirmation step with personal details filled in."""
    email = f"student-{uuid.uuid4().hex[:10]}@example.com"
    r = client.post("/register", data={
        "email": email, "password": "Passw0rd!", "confirm_password": "Passw0rd!",
        "full_name": APPLICANT["full_name"], "country": "Kenya", "citizenship": "Kenyan",
        "phone": "0712345678",
    })
    assert r.status_code == 302
    client.get("/application/start")
    client.post("/application/step/personal", data={
        "full_name": APPLICANT["full_name"], "date_of_birth": APPLICANT["date_of_birth"],
        "country": "Kenya", "citizenship": "Kenyan", "phone": "0712345678",
        "email": email, "gender": "Female",
    })
    complete_steps_before_review(client)
    db = get_db()
    user = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
    stu = db.execute("SELECT id FROM students WHERE user_id = ?", (user["id"],)).fetchone()
    db.close()
    return {"email": email, "student_id": stu["id"]}


def complete_steps_before_review(client):
    """Complete education, funding need, financial, preferences, statement, and documents steps."""
    client.post("/application/step/education", data={
        "institution": "University of Nairobi", "education_level": "Undergraduate", "course": "BSc Computer Science",
        "field_of_study": "Computer Science", "year_of_study": "2", "graduation_year": "2027", "academic_info": ""})
    client.post("/application/step/funding_need", data={
        "funding_type_needed": "Full tuition", "tuition_need": "Full", "accommodation_need": "Partial",
        "living_expenses_need": "Partial", "books_need": "Partial", "transport_need": "Not Needed",
        "technology_need": "Not Needed", "other_expenses": ""})
    client.post("/application/step/financial", data={
        "household_situation": "Single parent household", "source_of_support": "Family",
        "estimated_financial_need": "USD 3,000 / year", "funding_already_received": ""})
    client.post("/application/step/preferences", data={"preferences": ["International Study", "Scholarship"]})
    client.post("/application/step/statement", data={"personal_statement": "I want to study computer science."})
    client.post("/application/step/documents", data={})
    client.post("/application/step/bank", data={"bank_name": "Equity Bank", "account_number": "1234567890", "account_name": "Test Student"})


def get_application(student_id):
    db = get_db()
    row = db.execute("SELECT * FROM funding_applications WHERE student_id = ?", (student_id,)).fetchone()
    db.close()
    return row


def count_applications(student_id):
    db = get_db()
    n = db.execute("SELECT COUNT(*) FROM funding_applications WHERE student_id = ?", (student_id,)).fetchone()[0]
    db.close()
    return n
