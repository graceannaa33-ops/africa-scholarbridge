"""Application workflow tests: registration, 9-step education application, review, submission, and confirmation."""
import io
import re
import secrets
import uuid

import pytest
from werkzeug.security import generate_password_hash

import app as app_module
from conftest import APPLICANT, complete_steps_before_review, get_application
from database import get_db


def q(sql, args=()):
    db = get_db()
    rows = db.execute(sql, args).fetchall()
    db.close()
    return rows


def execute(sql, args=()):
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    rid = cur.lastrowid
    db.close()
    return rid


def new_student(name=APPLICANT["full_name"]):
    """A student who has only registered + filled the personal step."""
    c = app_module.app.test_client()
    email = f"wf-{uuid.uuid4().hex[:10]}@example.com"
    c.post("/register", data={"email": email, "password": "Passw0rd!", "confirm_password": "Passw0rd!",
                              "full_name": name, "country": "Kenya", "citizenship": "Kenyan", "phone": "0712345678"})
    c.get("/application/start")
    c.post("/application/step/personal", data={
        "full_name": name, "date_of_birth": APPLICANT["date_of_birth"], "country": "Kenya", "citizenship": "Kenyan",
        "phone": "0712345678", "email": email, "gender": "Female"})
    sid = q("SELECT s.id FROM students s JOIN users u ON u.id = s.user_id WHERE u.email = ?", (email,))[0][0]
    return c, {"email": email, "student_id": sid}


def flashes(client):
    with client.session_transaction() as s:
        return " ".join(m for _, m in s.get("_flashes", []))


def test_application_workflow_completion(client, student):
    """Student completes all steps up to review and submits successfully without fees."""
    complete_steps_before_review(client)
    r = client.get("/application/step/review")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Review Your Application" in html
    
    # Submit application
    r = client.post("/application/submit")
    assert r.status_code == 302
    row = get_application(student["student_id"])
    assert row["status"] != "Draft" and row["reference_number"]
    
    page = client.get(r.headers["Location"]).get_data(as_text=True)
    assert "Application Completed Successfully" in page
    assert row["reference_number"] in page
    assert "Submitted" in page
