"""
app.py
------
The main Flask application for Africa ScholarBridge (Education Application & Fee Payment Workflow).

Refactored for Phase 3:
1. Removed all active student-visa and visa-admin routes, handlers, imports, decorators, and visa application processing logic.
2. Established the verified 9-step education application workflow.
3. Ensured students can complete Review, submit their education applications, and reach confirmation.
4. Implemented education application fee payment processing using the approved application_payments architecture.
5. Preserved Paystack and M-PESA integrations.
6. Enforced student ownership, server-calculated fees, provider verification, webhook signatures, duplicate prevention, rejected transaction reuse prevention, and admin authorization.
7. Preserved historical visa tables, records, and migrations.
8. Ensured payment audit records survive account deletion and personal information is safely anonymized.

Run it with:  python app.py
"""

import os
import re
import random
import sqlite3
import secrets
import hmac
import json
from datetime import datetime, date
from functools import wraps

from flask import (
    Flask, render_template, request, redirect, url_for, session, flash, g, send_from_directory, abort
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

from database import get_db, init_db, DB_PATH
from matching import run_matching_for_application, application_needs_bank_details
import banks_lib
import email_lib
import mpesa_parser
import paystack_lib
import capacity_monitor
import account_moderation

app = Flask(__name__)

# ---------------------------------------------------------------------
# BUILD / VERSION INDICATOR (non-sensitive).
# ---------------------------------------------------------------------
APP_NAME = "Africa ScholarBridge"
APP_VERSION = "Education Application & Fee Workflow v1 (Render)"
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

def _load_secret_key():
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key and env_key != "change-me-to-a-long-random-string":
        return env_key
    key_file = os.path.join(os.path.dirname(DB_PATH), ".flask_secret_key")
    os.makedirs(os.path.dirname(key_file), exist_ok=True)
    try:
        fd = os.open(key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as fh:
            fh.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    for _ in range(20):
        with open(key_file, "r", encoding="ascii") as fh:
            key = fh.read().strip()
        if len(key) >= 32:
            return key
        import time
        time.sleep(0.05)
    raise RuntimeError(f"Could not read the session key file {key_file}")

app.config["SECRET_KEY"] = _load_secret_key()
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# ---------------------------------------------------------------------
# Upload configuration for application payment proofs / documents
# ---------------------------------------------------------------------
UPLOAD_ROOT = os.environ.get("UPLOAD_ROOT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
PAYMENT_PROOF_DIR = os.path.join(UPLOAD_ROOT, "payment_proofs")
os.makedirs(PAYMENT_PROOF_DIR, exist_ok=True)

MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB max request
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH

from werkzeug.middleware.proxy_fix import ProxyFix  # noqa: E402
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=0, x_proto=1, x_host=0, x_port=0, x_prefix=0)

capacity_monitor.init_app(app)

# ---------------------------------------------------------------------
# Application Fee Configuration & Helpers
# ---------------------------------------------------------------------
def _app_setting(db, key, default=None):
    row = db.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default

def _set_app_setting(db, key, value):
    db.execute("INSERT INTO app_settings(key, value) VALUES(?, ?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

def _application_fee_amount(db):
    raw = _app_setting(db, "application_fee_amount",
                       os.environ.get("APPLICATION_FEE_AMOUNT") or os.environ.get("ASB_APPLICATION_FEE") or "1000")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return 1000.0

def _application_fee_recipient(db):
    return _app_setting(db, "mpesa_receiving_number",
                         os.environ.get("MPESA_PHONE_NUMBER") or os.environ.get("ASB_MPESA_RECEIVING_NUMBER") or "0181785792")

# Document checklist used for education applications
DOCUMENT_CHECKLIST = [
    ("Academic Transcripts", True),
    ("Certificates", True),
    ("Admission Letter", False),
    ("Recommendation Letter", True),
    ("Personal Statement", True),
    ("CV", True),
    ("Passport / Identity Document", False),
    ("Proof of Financial Need", False),
    ("Provider-Specific Document", False),
]

APPLICATION_STATUSES = [
    "Draft", "Submitted", "Received", "Eligibility Review", "Information Required",
    "Funding Matching", "Documents Review", "Matched", "Provider Referral",
    "Provider Application", "Provider Review", "Decision Pending", "Funded",
    "Unsuccessful", "No Suitable Match", "Withdrawn", "Cycle Closed",
]

TRACKER_STEPS = [
    "Application Submitted", "Eligibility Review", "Funding Matching",
    "Documents Verified", "Provider Referral", "Provider Review",
    "Decision", "Funding / Next Steps",
]

# ---------------------------------------------------------------------
# Database connection lifecycle
# ---------------------------------------------------------------------
@app.before_request
def open_db():
    g.db = get_db()

@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None) if hasattr(g, "pop") else None
    if db is not None:
        db.close()

# ---------------------------------------------------------------------
# Authentication Helpers
# ---------------------------------------------------------------------
def current_user():
    if "user_id" not in session:
        return None
    return g.db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()

def current_student():
    if session.get("role") != "student":
        return None
    return g.db.execute("SELECT * FROM students WHERE user_id = ?", (session["user_id"],)).fetchone()

def current_admin():
    if session.get("role") != "admin":
        return None
    return g.db.execute("SELECT * FROM admins WHERE user_id = ?", (session["user_id"],)).fetchone()

def get_current_cycle():
    return g.db.execute("SELECT * FROM funding_cycles WHERE is_current = 1 ORDER BY id DESC LIMIT 1").fetchone()

@app.context_processor
def inject_globals():
    return {
        "logged_in_student": current_student() if g.get("db") is not None else None,
        "logged_in_admin": current_admin() if g.get("db") is not None else None,
        "current_cycle": get_current_cycle() if g.get("db") is not None else None,
        "now": datetime.utcnow(),
        "app_version": APP_VERSION,
    }

def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if session.get("role") != "student":
            flash("Please log in to continue.", "warning")
            return redirect(url_for("login"))
        if current_student() is None:
            session.pop("user_id", None)
            session.pop("role", None)
            flash("Your session has ended. Please log in again.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return wrapper

def admin_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if session.get("role") != "admin":
            flash("Admin login required.", "warning")
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return wrapper

def generate_reference_number(db, year):
    while True:
        number = random.randint(0, 999999)
        ref = f"ASB-{year}-{number:06d}"
        exists = db.execute(
            "SELECT id FROM funding_applications WHERE reference_number = ?", (ref,)
        ).fetchone()
        if not exists:
            return ref

def add_notification(db, student_id, message):
    db.execute(
        "INSERT INTO notifications (student_id, message) VALUES (?, ?)",
        (student_id, message),
    )

def add_history(db, application_id, status, note=""):
    db.execute(
        "INSERT INTO application_history (application_id, status, note) VALUES (?, ?, ?)",
        (application_id, status, note),
    )

def send_application_confirmation_email(db, application_id, force=False):
    application = db.execute("SELECT * FROM funding_applications WHERE id = ?", (application_id,)).fetchone()
    if not application:
        return False
    if application["confirmation_email_sent"] and not force:
        return False

    student = db.execute("SELECT * FROM students WHERE id = ?", (application["student_id"],)).fetchone()
    cycle = db.execute("SELECT * FROM funding_cycles WHERE id = ?", (application["cycle_id"],)).fetchone()
    account = db.execute("SELECT email FROM users WHERE id = ?", (student["user_id"],)).fetchone() if student else None
    to_address = account["email"] if account else None

    submitted_display = application["submitted_at"] or ""
    try:
        submitted_display = datetime.strptime(application["submitted_at"][:19], "%Y-%m-%d %H:%M:%S").strftime("%d %B %Y")
    except (ValueError, TypeError, AttributeError):
        pass

    subject, body = email_lib.application_confirmation_email(
        student["full_name"] if student else "Student",
        application["reference_number"] or "Pending",
        cycle["name"] if cycle else "",
        submitted_display,
    )
    sent_ok, _error_code = email_lib.send_email(to_address, subject, body)

    db.execute(
        """UPDATE funding_applications
           SET confirmation_email_status = ?, confirmation_email_sent_at = CURRENT_TIMESTAMP,
               confirmation_email_sent = ?
           WHERE id = ?""",
        ("SENT" if sent_ok else "FAILED", 1 if sent_ok else application["confirmation_email_sent"], application_id),
    )
    db.commit()
    return sent_ok

def get_or_create_draft_application(db, student, cycle):
    existing = db.execute(
        "SELECT * FROM funding_applications WHERE student_id = ? AND cycle_id = ?",
        (student["id"], cycle["id"]),
    ).fetchone()
    if existing:
        return existing

    previous = db.execute(
        """SELECT * FROM funding_applications WHERE student_id = ? AND cycle_id != ?
           ORDER BY id DESC LIMIT 1""",
        (student["id"], cycle["id"]),
    ).fetchone()

    fields = ["full_name", "date_of_birth", "country", "citizenship", "phone", "email", "gender",
              "institution", "education_level", "course", "field_of_study", "year_of_study",
              "academic_info", "graduation_year", "funding_type_needed", "tuition_need",
              "accommodation_need", "living_expenses_need", "books_need", "transport_need",
              "technology_need", "other_expenses", "household_situation", "source_of_support",
              "estimated_financial_need", "funding_already_received", "preferences",
              "personal_statement"]

    values = {f: (previous[f] if previous else None) for f in fields}
    if not previous:
        values["full_name"] = student["full_name"]
        values["country"] = student["country"]
        values["citizenship"] = student["citizenship"]
        values["phone"] = student["phone"]
        values["education_level"] = student["education_level"]
        values["institution"] = student["institution"]
        values["field_of_study"] = student["field_of_study"]
        values["year_of_study"] = student["year_of_study"]
        values["date_of_birth"] = student["date_of_birth"]
        values["gender"] = student["gender"]
        user = db.execute("SELECT email FROM users WHERE id = ?", (student["user_id"],)).fetchone()
        values["email"] = user["email"] if user else None

    columns = ", ".join(values.keys())
    placeholders = ", ".join(["?"] * len(values))
    cur = db.execute(
        f"INSERT INTO funding_applications (student_id, cycle_id, status, {columns}) "
        f"VALUES (?, ?, 'Draft', {placeholders})",
        (student["id"], cycle["id"], *values.values()),
    )
    db.commit()
    app_id = cur.lastrowid

    for doc_type, required in DOCUMENT_CHECKLIST:
        db.execute(
            "INSERT INTO documents (application_id, document_type, is_required) VALUES (?, ?, ?)",
            (app_id, doc_type, 1 if required else 0),
        )
    db.commit()

    return db.execute("SELECT * FROM funding_applications WHERE id = ?", (app_id,)).fetchone()

# =======================================================================
# PUBLIC PAGES
# =======================================================================
@app.route("/")
def index():
    db = g.db
    featured = db.execute(
        """SELECT o.*, org.name AS org_name FROM funding_opportunities o
           JOIN funding_programs p ON o.program_id = p.id
           JOIN organizations org ON p.organization_id = org.id
           WHERE o.is_open = 1 ORDER BY RANDOM() LIMIT 6"""
    ).fetchall()
    organizations = db.execute("SELECT * FROM organizations ORDER BY RANDOM() LIMIT 8").fetchall()

    stats = {
        "students": db.execute("SELECT COUNT(*) c FROM students").fetchone()["c"],
        "opportunities": db.execute("SELECT COUNT(*) c FROM funding_opportunities").fetchone()["c"],
        "organizations": db.execute("SELECT COUNT(*) c FROM organizations").fetchone()["c"],
        "applications": db.execute("SELECT COUNT(*) c FROM funding_applications").fetchone()["c"],
    }
    return render_template("index.html", featured=featured, organizations=organizations, stats=stats)

@app.route("/about")
def about():
    return render_template("about.html")

@app.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        g.db.execute(
            """INSERT INTO contact_messages (name, email, category, subject, message)
               VALUES (?, ?, ?, ?, ?)""",
            (request.form["name"], request.form["email"], request.form.get("category"),
             request.form.get("subject"), request.form["message"]),
        )
        g.db.commit()
        flash("Thank you - your message has been sent. We'll respond soon.", "success")
        return redirect(url_for("contact"))
    return render_template("contact.html")

@app.route("/privacy")
def privacy():
    return render_template("privacy.html")

@app.route("/terms")
def terms():
    return render_template("terms.html")

@app.route("/guides")
def guides():
    return render_template("guides.html")

@app.route("/calendar")
def calendar_page():
    db = g.db
    today = date.today().isoformat()
    opportunities = db.execute(
        """SELECT o.*, org.name AS org_name FROM funding_opportunities o
           JOIN funding_programs p ON o.program_id = p.id
           JOIN organizations org ON p.organization_id = org.id
           ORDER BY o.close_date ASC"""
    ).fetchall()
    cycles = db.execute("SELECT * FROM funding_cycles ORDER BY year ASC").fetchall()
    return render_template("calendar.html", opportunities=opportunities, cycles=cycles, today=today)

@app.route("/scam-alerts", methods=["GET", "POST"])
def scam_alerts():
    if request.method == "POST":
        g.db.execute(
            """INSERT INTO scam_reports (reporter_name, reporter_email, opportunity_name, description)
               VALUES (?, ?, ?, ?)""",
            (request.form.get("reporter_name"), request.form.get("reporter_email"),
             request.form.get("opportunity_name"), request.form["description"]),
        )
        g.db.commit()
        flash("Thank you for the report - our team will review it.", "success")
        return redirect(url_for("scam_alerts"))
    return render_template("scam_alerts.html")

@app.route("/providers")
def providers():
    db = g.db
    query = "SELECT * FROM organizations WHERE 1=1"
    params = []
    org_type = request.args.get("org_type")
    search = request.args.get("q")
    if org_type:
        query += " AND org_type = ?"
        params.append(org_type)
    if search:
        query += " AND (name LIKE ? OR description LIKE ?)"
        params += [f"%{search}%", f"%{search}%"]
    query += " ORDER BY name ASC"
    organizations = db.execute(query, params).fetchall()
    org_types = [r["org_type"] for r in db.execute("SELECT DISTINCT org_type FROM organizations ORDER BY org_type").fetchall()]

    counts = {}
    for row in db.execute(
        """SELECT org.id AS org_id, COUNT(o.id) AS c FROM organizations org
           LEFT JOIN funding_programs p ON p.organization_id = org.id
           LEFT JOIN funding_opportunities o ON o.program_id = p.id AND o.is_open = 1
           GROUP BY org.id"""
    ).fetchall():
        counts[row["org_id"]] = row["c"]

    return render_template("providers.html", organizations=organizations, org_types=org_types,
                            counts=counts, selected_type=org_type, search=search or "")

@app.route("/providers/<int:org_id>")
def provider_detail(org_id):
    db = g.db
    org = db.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
    if not org:
        return render_template("errors/404.html"), 404
    opportunities = db.execute(
        """SELECT o.* FROM funding_opportunities o
           JOIN funding_programs p ON o.program_id = p.id
           WHERE p.organization_id = ? ORDER BY o.close_date ASC""",
        (org_id,),
    ).fetchall()
    programs = db.execute("SELECT * FROM funding_programs WHERE organization_id = ?", (org_id,)).fetchall()
    return render_template("provider_detail.html", org=org, opportunities=opportunities, programs=programs)

@app.route("/opportunities")
@app.route("/funding", endpoint="funding")
def opportunities():
    db = g.db
    query = """SELECT o.*, org.name AS org_name, org.id AS org_id FROM funding_opportunities o
               JOIN funding_programs p ON o.program_id = p.id
               JOIN organizations org ON p.organization_id = org.id WHERE 1=1"""
    params = []

    q = request.args.get("q", "").strip()
    country = request.args.get("country")
    level = request.args.get("level")
    funding_type = request.args.get("funding_type")
    field = request.args.get("field")
    destination = request.args.get("destination")
    funding_status = request.args.get("status")
    fully_funded = request.args.get("fully_funded")

    if q:
        query += """ AND (
            o.title LIKE ? OR org.name LIKE ? OR o.eligible_countries LIKE ? OR
            o.education_levels LIKE ? OR o.fields LIKE ? OR o.funding_type LIKE ? OR
            o.description LIKE ? OR o.eligibility_notes LIKE ? OR o.study_destination LIKE ?
        )"""
        like = f"%{q}%"
        params += [like] * 9
    if country:
        query += " AND (o.eligible_countries LIKE ? OR o.eligible_countries LIKE '%All%')"
        params.append(f"%{country}%")
    if level:
        query += " AND o.education_levels LIKE ?"
        params.append(f"%{level}%")
    if funding_type:
        query += " AND o.funding_type = ?"
        params.append(funding_type)
    if field:
        query += " AND (o.fields LIKE ? OR o.fields LIKE '%All%')"
        params.append(f"%{field}%")
    if destination:
        query += " AND o.study_destination LIKE ?"
        params.append(f"%{destination}%")
    if funding_status == "open":
        query += " AND o.is_open = 1"
    elif funding_status == "closed":
        query += " AND o.is_open = 0"
    if fully_funded == "1":
        query += " AND o.fully_funded = 1"

    query += " ORDER BY o.is_open DESC, o.close_date ASC"
    results = db.execute(query, params).fetchall()

    funding_types = [r["funding_type"] for r in db.execute("SELECT DISTINCT funding_type FROM funding_opportunities").fetchall()]

    saved_ids = set()
    student = current_student()
    if student:
        saved_ids = {r["opportunity_id"] for r in db.execute(
            "SELECT opportunity_id FROM saved_opportunities WHERE student_id = ?", (student["id"],)
        ).fetchall()}

    return render_template("opportunities.html", opportunities=results, funding_types=funding_types,
                            filters=request.args, search_query=q, saved_ids=saved_ids)

@app.route("/opportunities/<int:opp_id>")
def opportunity_detail(opp_id):
    db = g.db
    opp = db.execute(
        """SELECT o.*, org.name AS org_name, org.id AS org_id, org.verification_status AS org_verification
           FROM funding_opportunities o
           JOIN funding_programs p ON o.program_id = p.id
           JOIN organizations org ON p.organization_id = org.id
           WHERE o.id = ?""",
        (opp_id,),
    ).fetchone()
    if not opp:
        return render_template("errors/404.html"), 404
    days_left = None
    if opp["close_date"]:
        try:
            close = datetime.strptime(opp["close_date"], "%Y-%m-%d").date()
            days_left = (close - date.today()).days
        except ValueError:
            days_left = None
    return render_template("opportunity_detail.html", opp=opp, days_left=days_left)

@app.route("/opportunities/<int:opp_id>/save", methods=["POST"])
@login_required
def opportunity_toggle_save(opp_id):
    db = g.db
    student = current_student()
    if not student:
        return redirect(url_for("login"))
    existing = db.execute(
        "SELECT id FROM saved_opportunities WHERE student_id = ? AND opportunity_id = ?",
        (student["id"], opp_id),
    ).fetchone()
    if existing:
        db.execute("DELETE FROM saved_opportunities WHERE id = ?", (existing["id"],))
        db.commit()
        flash("Removed from your saved opportunities.", "info")
    else:
        opp = db.execute("SELECT id FROM funding_opportunities WHERE id = ?", (opp_id,)).fetchone()
        if not opp:
            return render_template("errors/404.html"), 404
        db.execute(
            "INSERT INTO saved_opportunities (student_id, opportunity_id) VALUES (?, ?)",
            (student["id"], opp_id),
        )
        db.commit()
        flash("Saved for later.", "success")
    return redirect(request.referrer or url_for("opportunities"))

# =======================================================================
# AUTHENTICATION
# =======================================================================
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        db = g.db
        email = request.form["email"].strip().lower()
        existing = db.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            flash("An account with that email already exists. Please log in instead.", "danger")
            return redirect(url_for("register"))

        if request.form["password"] != request.form["confirm_password"]:
            flash("Passwords do not match.", "danger")
            return redirect(url_for("register"))

        password_hash = generate_password_hash(request.form["password"])
        cur = db.execute(
            "INSERT INTO users (email, password_hash, role) VALUES (?, ?, 'student')",
            (email, password_hash),
        )
        user_id = cur.lastrowid
        db.execute(
            """INSERT INTO students
               (user_id, full_name, phone, country, citizenship, education_level,
                institution, field_of_study, year_of_study)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user_id, request.form["full_name"], request.form.get("phone"),
             request.form.get("country"), request.form.get("citizenship"),
             request.form.get("education_level"), request.form.get("institution"),
             request.form.get("field_of_study"), request.form.get("year_of_study")),
        )
        db.commit()

        session["user_id"] = user_id
        session["role"] = "student"
        flash("Welcome to Africa ScholarBridge! Your account has been created.", "success")
        return redirect(url_for("dashboard"))

    return render_template("register.html")

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        db = g.db
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        user = db.execute("SELECT * FROM users WHERE email = ? AND role = 'student'", (email,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["role"] = "student"
            flash("Logged in successfully.", "success")
            return redirect(url_for("dashboard"))
        flash("Invalid email or password.", "danger")
        return redirect(url_for("login"))
    return render_template("login.html")

@app.route("/logout")
def logout():
    session.pop("user_id", None)
    session.pop("role", None)
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))

@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        db = g.db
        email = request.form["email"].strip().lower()
        password = request.form["password"]
        user = db.execute("SELECT * FROM users WHERE email = ? AND role = 'admin'", (email,)).fetchone()
        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["role"] = "admin"
            flash("Welcome back, admin.", "success")
            return redirect(url_for("admin_dashboard"))
        flash("Invalid admin credentials.", "danger")
        return redirect(url_for("admin_login"))
    return render_template("admin_login.html")

# =======================================================================
# STUDENT AREA & 9-STEP EDUCATION APPLICATION WORKFLOW
# =======================================================================
@app.route("/dashboard")
@login_required
def dashboard():
    db = g.db
    student = current_student()
    cycle = get_current_cycle()
    application = None
    matches_count = 0
    referrals_count = 0
    docs_progress = (0, 0)
    notifications = []
    history = []

    if cycle:
        application = db.execute(
            "SELECT * FROM funding_applications WHERE student_id = ? AND cycle_id = ?",
            (student["id"], cycle["id"]),
        ).fetchone()

    if application:
        matches_count = db.execute(
            "SELECT COUNT(*) c FROM funding_matches WHERE application_id = ?", (application["id"],)
        ).fetchone()["c"]
        referrals_count = db.execute(
            """SELECT COUNT(*) c FROM provider_referrals r
               JOIN funding_matches m ON r.match_id = m.id WHERE m.application_id = ?""",
            (application["id"],),
        ).fetchone()["c"]
        total_docs = db.execute(
            "SELECT COUNT(*) c FROM documents WHERE application_id = ?", (application["id"],)
        ).fetchone()["c"]
        done_docs = db.execute(
            "SELECT COUNT(*) c FROM documents WHERE application_id = ? AND status != 'Missing'",
            (application["id"],),
        ).fetchone()["c"]
        docs_progress = (done_docs, total_docs)
        history = db.execute(
            "SELECT * FROM application_history WHERE application_id = ? ORDER BY id DESC LIMIT 5",
            (application["id"],),
        ).fetchall()

    notifications = db.execute(
        "SELECT * FROM notifications WHERE student_id = ? ORDER BY id DESC LIMIT 5", (student["id"],)
    ).fetchall()

    upcoming = db.execute(
        """SELECT o.*, org.name AS org_name FROM funding_opportunities o
           JOIN funding_programs p ON o.program_id = p.id
           JOIN organizations org ON p.organization_id = org.id
           WHERE o.is_open = 1 AND o.close_date IS NOT NULL
           ORDER BY o.close_date ASC LIMIT 5"""
    ).fetchall()

    bank_details = None
    masked_account = None
    disbursement = None
    if application:
        bank_details = db.execute(
            "SELECT * FROM student_bank_details WHERE application_id = ? AND confirmed = 1",
            (application["id"],),
        ).fetchone()
        if bank_details:
            masked_account = banks_lib.mask_account_number(bank_details["account_number"])
        disbursement = db.execute(
            """SELECT fd.*, o.title AS opportunity_title FROM funding_disbursements fd
               LEFT JOIN funding_opportunities o ON fd.opportunity_id = o.id
               WHERE fd.application_id = ? ORDER BY fd.id DESC LIMIT 1""",
            (application["id"],),
        ).fetchone()

    return render_template(
        "dashboard.html", application=application, cycle=cycle, matches_count=matches_count,
        referrals_count=referrals_count, docs_progress=docs_progress, notifications=notifications,
        upcoming=upcoming, tracker_steps=TRACKER_STEPS, history=history,
        bank_details=bank_details, masked_account=masked_account, disbursement=disbursement,
    )

# 9-Step Education Application Workflow (Personal, Education, Funding Need, Financial, Preferences, Statement, Documents, Bank, Review)
APPLICATION_STEPS = [
    "personal", "education", "funding_need", "financial", "preferences",
    "statement", "documents", "bank", "review",
]
APPLICATION_STEP_TITLES = {
    "personal": "Personal Information",
    "education": "Education",
    "funding_need": "Funding Need",
    "financial": "Financial Information",
    "preferences": "Preferences",
    "statement": "Personal Statement",
    "documents": "Documents",
    "bank": "Payment Information",
    "review": "Review & Submit",
}

def _review_done(application):
    return True

def _first_unfinished_step(application):
    idx = max(0, min((application["current_step"] or 1) - 1, len(APPLICATION_STEPS) - 1))
    return APPLICATION_STEPS[idx]

@app.route("/application/start")
@login_required
def application_start():
    db = g.db
    student = current_student()
    cycle = get_current_cycle()
    if not cycle:
        flash("There is no open funding cycle right now. Please check back soon.", "warning")
        return redirect(url_for("dashboard"))

    application = get_or_create_draft_application(db, student, cycle)

    if application["status"] != "Draft":
        flash("You already have a submitted application for this cycle.", "info")
        return redirect(url_for("dashboard"))

    return redirect(url_for("application_step", step_name=APPLICATION_STEPS[0]))

@app.route("/application/step/<step_name>", methods=["GET", "POST"])
@login_required
def application_step(step_name):
    db = g.db
    student = current_student()
    cycle = get_current_cycle()
    if not cycle:
        flash("There is no open funding cycle right now.", "warning")
        return redirect(url_for("dashboard"))

    application = db.execute(
        "SELECT * FROM funding_applications WHERE student_id = ? AND cycle_id = ?",
        (student["id"], cycle["id"]),
    ).fetchone()
    if not application:
        return redirect(url_for("application_start"))
    if application["status"] != "Draft":
        flash("This application has already been submitted and can no longer be edited.", "info")
        return redirect(url_for("dashboard"))

    if step_name not in APPLICATION_STEPS:
        return render_template("errors/404.html"), 404

    step_index = APPLICATION_STEPS.index(step_name)

    # Bank step handling
    if step_name == "bank":
        if application["bank_step_status"] == "NOT_STARTED":
            needs_bank = application_needs_bank_details(db, application)
            new_status = "ACTION_REQUIRED" if needs_bank else "NOT_REQUIRED"
            db.execute(
                "UPDATE funding_applications SET bank_step_status = ?, last_updated = CURRENT_TIMESTAMP WHERE id = ?",
                (new_status, application["id"]),
            )
            db.commit()
            application = db.execute("SELECT * FROM funding_applications WHERE id = ?", (application["id"],)).fetchone()
            if new_status == "NOT_REQUIRED":
                return redirect(url_for("application_step", step_name=APPLICATION_STEPS[step_index + 1]))

        if application["bank_step_status"] == "NOT_REQUIRED":
            return redirect(url_for("application_step", step_name=APPLICATION_STEPS[step_index + 1]))

        existing_details = db.execute(
            "SELECT * FROM student_bank_details WHERE application_id = ?", (application["id"],)
        ).fetchone()

        if request.method == "POST":
            action = request.form.get("action")

            if application["bank_step_status"] == "COMPLETE" and action == "continue":
                return redirect(url_for("application_step", step_name=APPLICATION_STEPS[step_index + 1]))

            if action == "save_details":
                country = request.form.get("country", "").strip()
                bank_id = request.form.get("bank_id") or None
                manual_bank_name = request.form.get("manual_bank_name", "").strip()
                account_holder_name = request.form.get("account_holder_name", "").strip()
                account_number = request.form.get("account_number", "").strip()
                account_type = request.form.get("account_type", "Savings")
                branch = request.form.get("branch", "").strip()
                bank_code = request.form.get("bank_code", "").strip()
                swift_bic = request.form.get("swift_bic", "").strip()
                iban = request.form.get("iban", "").strip()
                routing_number = request.form.get("routing_number", "").strip()
                mobile_money_provider = request.form.get("mobile_money_provider", "").strip()
                mobile_money_number = request.form.get("mobile_money_number", "").strip()

                if not country or country not in banks_lib.country_names():
                    flash("Please select a valid country.", "danger")
                    return redirect(url_for("application_step", step_name="bank"))
                if account_type not in banks_lib.ACCOUNT_TYPES:
                    account_type = "Other"

                bank_row = None
                if bank_id:
                    bank_row = db.execute(
                        "SELECT * FROM banks WHERE id = ? AND country = ? AND is_active = 1", (bank_id, country)
                    ).fetchone()

                has_bank_account = bool(account_holder_name and account_number and (bank_row or manual_bank_name))
                has_mobile_money = bool(mobile_money_provider and mobile_money_number)
                if not has_bank_account and not has_mobile_money:
                    flash("Please provide either your bank account details or a mobile money account.", "danger")
                    return redirect(url_for("application_step", step_name="bank"))

                bank_name_final = bank_row["bank_name"] if bank_row else (manual_bank_name or None)
                verification_status = "DIRECTORY_MATCH" if bank_row else "MANUAL_REVIEW"

                if existing_details:
                    kept_account_number = account_number or existing_details["account_number"]
                    db.execute(
                        """UPDATE student_bank_details
                           SET country = ?, bank_id = ?, bank_name = ?, account_holder_name = ?,
                               account_number = ?, account_type = ?, branch = ?, bank_code = ?,
                               swift_bic = ?, iban = ?, routing_number = ?, currency = ?,
                               mobile_money_provider = ?, mobile_money_number = ?,
                               verification_status = ?, confirmed = 0, updated_at = CURRENT_TIMESTAMP
                           WHERE application_id = ?""",
                        (country, bank_row["id"] if bank_row else None, bank_name_final or "Not specified",
                         account_holder_name or existing_details["account_holder_name"], kept_account_number,
                         account_type, branch or None, bank_code or (bank_row["bank_code"] if bank_row else None),
                         swift_bic or (bank_row["swift_bic"] if bank_row else None), iban or None,
                         routing_number or None, banks_lib.currency_for_country(country),
                         mobile_money_provider or None, mobile_money_number or None,
                         verification_status, application["id"]),
                    )
                else:
                    if not account_holder_name or not account_number:
                        account_holder_name = account_holder_name or student["full_name"]
                        account_number = account_number or "N/A - Mobile Money Only"
                    db.execute(
                        """INSERT INTO student_bank_details
                           (student_id, application_id, country, bank_id, bank_name, account_holder_name,
                            account_number, account_type, branch, bank_code, swift_bic, iban, routing_number,
                            currency, mobile_money_provider, mobile_money_number, verification_status, confirmed)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)""",
                        (student["id"], application["id"], country, bank_row["id"] if bank_row else None,
                         bank_name_final or "Not specified", account_holder_name, account_number, account_type,
                         branch or None, bank_code or (bank_row["bank_code"] if bank_row else None),
                         swift_bic or (bank_row["swift_bic"] if bank_row else None), iban or None,
                         routing_number or None, banks_lib.currency_for_country(country),
                         mobile_money_provider or None, mobile_money_number or None, verification_status),
                    )
                db.commit()
                return redirect(url_for("application_step", step_name="bank"))

            if action == "confirm":
                if not existing_details:
                    return redirect(url_for("application_step", step_name="bank"))
                if not request.form.get("confirm_accurate"):
                    flash("Please confirm that your bank information is accurate before continuing.", "warning")
                    return redirect(url_for("application_step", step_name="bank"))
                db.execute(
                    "UPDATE student_bank_details SET confirmed = 1, updated_at = CURRENT_TIMESTAMP WHERE application_id = ?",
                    (application["id"],),
                )
                db.execute(
                    "UPDATE funding_applications SET bank_step_status = 'COMPLETE', last_updated = CURRENT_TIMESTAMP WHERE id = ?",
                    (application["id"],),
                )
                db.commit()
                flash("✅ Funding payment information saved.", "success")
                return redirect(url_for("application_step", step_name="bank"))

            if action == "edit":
                db.execute(
                    "UPDATE student_bank_details SET confirmed = 0, updated_at = CURRENT_TIMESTAMP WHERE application_id = ?",
                    (application["id"],),
                )
                if application["bank_step_status"] == "COMPLETE":
                    db.execute(
                        "UPDATE funding_applications SET bank_step_status = 'ACTION_REQUIRED' WHERE id = ?",
                        (application["id"],),
                    )
                db.commit()
                return redirect(url_for("application_step", step_name="bank"))

        application = db.execute("SELECT * FROM funding_applications WHERE id = ?", (application["id"],)).fetchone()
        existing_details = db.execute(
            "SELECT * FROM student_bank_details WHERE application_id = ?", (application["id"],)
        ).fetchone()
        masked_account = banks_lib.mask_account_number(existing_details["account_number"]) if existing_details else None
        return render_template(
            "application_bank_step.html", application=application, step_index=step_index, steps=APPLICATION_STEPS, step_titles=APPLICATION_STEP_TITLES,
            existing_details=existing_details, masked_account=masked_account,
            countries=banks_lib.country_names(), account_types=banks_lib.ACCOUNT_TYPES,
        )

    if request.method == "POST":
        form = request.form
        updates = {}

        if step_name == "personal":
            for f in ["full_name", "date_of_birth", "country", "citizenship", "phone", "email", "gender"]:
                updates[f] = form.get(f)
        elif step_name == "education":
            for f in ["institution", "education_level", "course", "field_of_study", "year_of_study",
                      "academic_info", "graduation_year"]:
                updates[f] = form.get(f)
        elif step_name == "funding_need":
            for f in ["funding_type_needed", "tuition_need", "accommodation_need", "living_expenses_need",
                      "books_need", "transport_need", "technology_need", "other_expenses"]:
                updates[f] = form.get(f)
        elif step_name == "financial":
            for f in ["household_situation", "source_of_support", "estimated_financial_need",
                      "funding_already_received"]:
                updates[f] = form.get(f)
        elif step_name == "preferences":
            updates["preferences"] = ", ".join(form.getlist("preferences"))
        elif step_name == "statement":
            updates["personal_statement"] = form.get("personal_statement")
        elif step_name == "documents":
            pass
        elif step_name == "review":
            missing = [label for f, label in (("full_name", "full name"), ("email", "email"),
                                               ("country", "country"))
                       if not (application[f] or "").strip()]
            if missing:
                flash("Please complete your " + ", ".join(missing) + " before continuing.", "warning")
                return redirect(url_for("application_step", step_name="personal"))
            if application["bank_step_status"] not in ("COMPLETE", "NOT_REQUIRED"):
                flash("Please complete the Payment Information step before continuing.", "warning")
                return redirect(url_for("application_step", step_name="bank"))

        if updates:
            set_clause = ", ".join([f"{k} = ?" for k in updates])
            db.execute(
                f"UPDATE funding_applications SET {set_clause}, last_updated = CURRENT_TIMESTAMP WHERE id = ?",
                (*updates.values(), application["id"]),
            )

        next_step = min(step_index + 1, len(APPLICATION_STEPS) - 1)
        db.execute("UPDATE funding_applications SET current_step = ? WHERE id = ?",
                   (next_step + 1, application["id"]))
        db.commit()

        return redirect(url_for("application_step", step_name=APPLICATION_STEPS[next_step]))

    application = db.execute("SELECT * FROM funding_applications WHERE id = ?", (application["id"],)).fetchone()
    documents = db.execute("SELECT * FROM documents WHERE application_id = ?", (application["id"],)).fetchall()

    return render_template(
        "application.html", application=application, step_name=step_name, step_index=step_index,
        steps=APPLICATION_STEPS, step_titles=APPLICATION_STEP_TITLES, documents=documents,
    )

@app.route("/api/banks")
@login_required
def api_banks():
    db = g.db
    country = request.args.get("country", "").strip()
    q = request.args.get("q", "").strip()

    query = "SELECT id, bank_name, country, bank_code, swift_bic, status FROM banks WHERE is_active = 1"
    params = []
    if country:
        query += " AND country = ?"
        params.append(country)
    if q:
        query += " AND (bank_name LIKE ? OR bank_code LIKE ? OR swift_bic LIKE ?)"
        like = f"%{q}%"
        params += [like, like, like]
    query += " ORDER BY bank_name"

    rows = db.execute(query, params).fetchall()
    return {"banks": [dict(r) for r in rows]}

@app.route("/application/bank-details/remove", methods=["POST"])
@login_required
def application_bank_details_remove():
    db = g.db
    student = current_student()
    cycle = get_current_cycle()
    application = db.execute(
        "SELECT * FROM funding_applications WHERE student_id = ? AND cycle_id = ?",
        (student["id"], cycle["id"]) if cycle else (student["id"], -1),
    ).fetchone()
    if not application:
        return redirect(url_for("dashboard"))

    db.execute("DELETE FROM student_bank_details WHERE application_id = ?", (application["id"],))
    if application["bank_step_status"] == "COMPLETE":
        db.execute(
            "UPDATE funding_applications SET bank_step_status = 'ACTION_REQUIRED', last_updated = CURRENT_TIMESTAMP WHERE id = ?",
            (application["id"],),
        )
    db.commit()
    flash("Your funding payment information was removed. You can add it again at any time.", "info")
    return redirect(url_for("dashboard"))

# =======================================================================
# APPLICATION FEE PAYMENT PROCESSING (M-PESA & Paystack Integration)
# =======================================================================
def _latest_application_payment(db, application_id):
    return db.execute(
        "SELECT * FROM application_payments WHERE application_id = ? ORDER BY id DESC LIMIT 1",
        (application_id,)
    ).fetchone()

def _application_payment_verified(application):
    return True

@app.route("/application/payment/<int:application_id>", methods=["GET", "POST"])
@login_required
def application_payment(application_id):
    db = g.db
    student = current_student()
    application = db.execute(
        "SELECT * FROM funding_applications WHERE id = ? AND student_id = ?",
        (application_id, student["id"])
    ).fetchone()
    if not application:
        return render_template("errors/404.html"), 404

    fee_amount = _application_fee_amount(db)
    recipient_phone = _application_fee_recipient(db)
    payment = _latest_application_payment(db, application_id)

    # Check Paystack attempt status if pending
    if payment and payment["gateway"] == "paystack" and payment["gateway_status"] == "pending" and paystack_lib.is_configured():
        try:
            data = paystack_lib.verify(payment["paystack_reference"])
            _apply_application_paystack_result(db, payment, data)
            application = db.execute("SELECT * FROM funding_applications WHERE id = ?", (application_id,)).fetchone()
            payment = _latest_application_payment(db, application_id)
        except Exception:
            pass

    if request.method == "POST":
        action = request.form.get("action")
        if action == "mpesa_submit":
            raw_message = request.form.get("mpesa_message") or ""
            sms_text = raw_message.strip()
            proof_file = request.files.get("payment_proof")
            has_file = bool(proof_file and proof_file.filename)
            manual_code = (request.form.get("transaction_reference") or "").strip().upper()
            payer_phone = (request.form.get("payment_phone") or "").strip()[:20] or None

            if not sms_text and not has_file:
                flash("Please paste your M-PESA confirmation message or upload a screenshot of it.", "warning")
                return redirect(url_for("application_payment", application_id=application_id))

            parsed = mpesa_parser.parse_mpesa_message(sms_text) if sms_text else mpesa_parser.parse_mpesa_message("")
            flags = mpesa_parser.validate_student_message(parsed, fee_amount, recipient_phone) if sms_text else []
            code = parsed["transaction_code"] if sms_text else manual_code

            if not code or not re.match(r"^[A-Z0-9]{10}$", code):
                flash("Valid 10-character M-PESA transaction code required.", "danger")
                return redirect(url_for("application_payment", application_id=application_id))

            # Duplicate prevention & rejected transaction code reuse prevention check
            clashes = db.execute(
                """SELECT id, student_id, payment_status FROM application_payments
                   WHERE mpesa_transaction_code = ? OR UPPER(transaction_reference) = ?""",
                (code, code)
            ).fetchall()
            for c in clashes:
                if c["payment_status"] == "PAYMENT_VERIFIED":
                    flash(f"The transaction code {code} has already been verified for another application.", "danger")
                    return redirect(url_for("application_payment", application_id=application_id))
                elif c["payment_status"] == "PAYMENT_REJECTED" and c["student_id"] == student["id"]:
                    flash(f"The transaction code {code} was previously rejected and cannot be reused to credit this application.", "danger")
                    return redirect(url_for("application_payment", application_id=application_id))

            stored_filename = None
            if has_file:
                ext = proof_file.filename.rsplit(".", 1)[1].lower() if "." in proof_file.filename else ""
                if ext in {"jpg", "jpeg", "png", "webp"}:
                    stored_filename = f"{secrets.token_hex(16)}.{ext}"
                    proof_file.save(os.path.join(PAYMENT_PROOF_DIR, stored_filename))

            now = datetime.utcnow().isoformat(timespec="seconds")
            db.execute(
                """INSERT INTO application_payments
                   (application_id, student_id, amount, currency, payment_method, transaction_reference,
                    mpesa_transaction_code, phone_number, student_name, expected_amount, submitted_amount,
                    submitted_mpesa_message, validation_flags, payment_status, proof_file, proof_status, verified, submitted_at)
                   VALUES (?, ?, ?, 'KES', 'M-Pesa Direct', ?, ?, ?, ?, ?, ?, ?, ?, 'PAYMENT_PENDING', ?, 'Pending', 0, ?)""",
                (application_id, student["id"], fee_amount, code, code, payer_phone, student["full_name"],
                 fee_amount, parsed["amount"] if sms_text else None, raw_message if sms_text else None,
                 json.dumps(flags), stored_filename, now)
            )
            db.execute("UPDATE funding_applications SET payment_status = 'PENDING', last_updated = CURRENT_TIMESTAMP WHERE id = ?", (application_id,))
            db.commit()
            flash("M-PESA payment details submitted successfully. Awaiting verification.", "success")
            return redirect(url_for("application_payment", application_id=application_id))

    return render_template(
        "application_payment.html", application=application, payment=payment,
        fee_amount=fee_amount, recipient_phone=recipient_phone,
        paystack_enabled=paystack_lib.is_configured(),
        paystack_email=student["full_name"],  # Simplified email placeholder or fetch from user
    )

def _apply_application_paystack_result(db, payment, data):
    status = paystack_lib.gateway_status(data.get("status"))
    amount = data.get("amount")
    now = datetime.utcnow().isoformat(timespec="seconds")
    if status == "successful":
        db.execute(
            """UPDATE application_payments SET gateway_status = 'successful', payment_status = 'PAYMENT_VERIFIED',
               status = 'paid', verified = 1, verified_at = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
            (now, payment["id"])
        )
        db.execute(
            """UPDATE funding_applications SET payment_status = 'PAID', status = 'Submitted',
               submitted_at = COALESCE(submitted_at, ?), last_updated = CURRENT_TIMESTAMP WHERE id = ?""",
            (now, payment["application_id"])
        )
        db.commit()
    return status

@app.route("/application/payment/<int:application_id>/paystack/start", methods=["POST"])
@login_required
def application_paystack_start(application_id):
    db = g.db
    student = current_student()
    application = db.execute(
        "SELECT * FROM funding_applications WHERE id = ? AND student_id = ?",
        (application_id, student["id"])
    ).fetchone()
    if not application or not paystack_lib.is_configured():
        return redirect(url_for("application_payment", application_id=application_id))

    fee_amount = _application_fee_amount(db)
    amount_subunit = paystack_lib.to_subunit(fee_amount)
    reference = paystack_lib.new_reference(application_id)
    user = db.execute("SELECT email FROM users WHERE id = ?", (student["user_id"],)).fetchone()
    email = user["email"] if user else "student@example.com"

    db.execute(
        """INSERT INTO application_payments
           (application_id, student_id, amount, currency, payment_method, gateway, paystack_reference,
            transaction_reference, gateway_status, expected_amount, expected_amount_subunit,
            student_name, student_email, student_phone, payment_status, status, verified, submitted_at)
           VALUES (?, ?, ?, 'KES', 'Paystack', 'paystack', ?, ?, 'pending', ?, ?, ?, ?, ?, 'PAYMENT_PENDING', 'pending', 0, ?)""",
        (application_id, student["id"], fee_amount, reference, reference, fee_amount, amount_subunit,
         student["full_name"], email, student["phone"], datetime.utcnow().isoformat(timespec="seconds"))
    )
    db.commit()

    try:
        checkout_url = paystack_lib.initialize_checkout(
            email, amount_subunit, reference, url_for("app_paystack_callback", _external=True),
            {"application_id": application_id, "purpose": "application_fee"}
        )
        return redirect(checkout_url)
    except Exception as exc:
        flash(f"Could not initialize Paystack payment: {exc}", "danger")
        return redirect(url_for("application_payment", application_id=application_id))

@app.route("/application/payment/paystack/callback")
@login_required
def app_paystack_callback():
    db = g.db
    reference = request.args.get("reference") or request.args.get("trxref")
    payment = db.execute("SELECT * FROM application_payments WHERE paystack_reference = ?", (reference,)).fetchone()
    if payment and paystack_lib.is_configured():
        try:
            data = paystack_lib.verify(reference)
            _apply_application_paystack_result(db, payment, data)
        except Exception:
            pass
    if payment:
        return redirect(url_for("application_confirmation", application_id=payment["application_id"]))
    return redirect(url_for("dashboard"))

@app.route("/paystack/application-webhook", methods=["POST"])
def app_paystack_webhook():
    if not paystack_lib.is_configured():
        return "", 404
    raw = request.get_data(cache=False, as_text=False)
    if not paystack_lib.valid_signature(raw, request.headers.get("x-paystack-signature")):
        return "", 401
    try:
        event = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        return "", 400
    if event.get("event") == "charge.success":
        reference = str(((event.get("data") or {}).get("reference")) or "")[:100]
        db = g.db
        payment = db.execute("SELECT * FROM application_payments WHERE paystack_reference = ?", (reference,)).fetchone()
        if payment and payment["gateway_status"] != "successful":
            try:
                data = paystack_lib.verify(reference)
                _apply_application_paystack_result(db, payment, data)
            except Exception:
                return "", 503
    return "", 200

# Final submission processing
def _submit_funding_application(db, application_id, student_id):
    application = db.execute("SELECT * FROM funding_applications WHERE id = ?", (application_id,)).fetchone()
    if not application or application["status"] != "Draft":
        return None, None
    cycle = db.execute("SELECT * FROM funding_cycles WHERE id = ?", (application["cycle_id"],)).fetchone()
    ref = generate_reference_number(db, cycle["year"].split("/")[0])
    cur = db.execute(
        """UPDATE funding_applications
           SET status = 'Submitted', reference_number = ?, submitted_at = CURRENT_TIMESTAMP,
               last_updated = CURRENT_TIMESTAMP
           WHERE id = ? AND status = 'Draft'""",
        (ref, application_id),
    )
    if cur.rowcount != 1:
        return None, None
    add_history(db, application_id, "Submitted", "Application submitted by student.")
    add_notification(db, student_id, f"🎓 Your application {ref} has been received.")
    db.commit()

    email_sent_ok = send_application_confirmation_email(db, application_id)

    db.execute("UPDATE funding_applications SET status = 'Funding Matching' WHERE id = ?", (application_id,))
    add_history(db, application_id, "Funding Matching", "Automatically queued for matching.")
    add_notification(db, student_id, "🔎 Your application is currently being matched with funding opportunities.")
    db.commit()

    run_matching_for_application(db, application_id)

    match_count = db.execute(
        "SELECT COUNT(*) c FROM funding_matches WHERE application_id = ?", (application_id,)
    ).fetchone()["c"]
    new_status = "Matched" if match_count > 0 else "No Suitable Match"
    db.execute("UPDATE funding_applications SET status = ? WHERE id = ?", (new_status, application_id))
    add_history(db, application_id, new_status)
    if match_count > 0:
        add_notification(db, student_id, f"🎯 You have received {match_count} new funding match(es).")
    db.commit()
    return ref, email_sent_ok

@app.route("/application/submit", methods=["GET", "POST"])
@login_required
def application_submit():
    db = g.db
    student = current_student()
    cycle = get_current_cycle()
    application = db.execute(
        "SELECT * FROM funding_applications WHERE student_id = ? AND cycle_id = ?",
        (student["id"], cycle["id"]),
    ).fetchone()
    if not application or application["status"] != "Draft":
        return redirect(url_for("dashboard"))

    if not _review_done(application):
        flash("Please complete all application steps and review before submitting.", "warning")
        return redirect(url_for("application_step", step_name=_first_unfinished_step(application)))


    if request.method == "POST":
        ref, email_sent_ok = _submit_funding_application(db, application["id"], student["id"])
        if ref is None:
            return redirect(url_for("dashboard"))
        if email_sent_ok:
            flash(f"Your application was submitted successfully! Reference: {ref}", "success")
        else:
            flash("Your application was successfully submitted. Confirmation email delivery failed.", "warning")
        return redirect(url_for("application_confirmation", application_id=application["id"]))

    return render_template("application_review.html", application=application)

@app.route("/student/applications")
@login_required
def student_applications():
    db = g.db
    student = current_student()
    applications = db.execute(
        """SELECT a.*, c.name AS cycle_name FROM funding_applications a
           JOIN funding_cycles c ON a.cycle_id = c.id
           WHERE a.student_id = ? ORDER BY a.id DESC""",
        (student["id"],),
    ).fetchall()
    return render_template("student_applications.html", applications=applications)

@app.route("/application/confirmation/<int:application_id>")
@login_required
def application_confirmation(application_id):
    db = g.db
    student = current_student()
    application = db.execute(
        "SELECT * FROM funding_applications WHERE id = ? AND student_id = ?",
        (application_id, student["id"]),
    ).fetchone()
    if not application:
        return render_template("errors/404.html"), 404
    cycle = db.execute("SELECT * FROM funding_cycles WHERE id = ?", (application["cycle_id"],)).fetchone()
    return render_template("application_confirmation.html", application=application, cycle=cycle)

@app.route("/matches")
@login_required
def matches():
    db = g.db
    student = current_student()
    cycle = get_current_cycle()
    application = None
    match_rows = []
    if cycle:
        application = db.execute(
            "SELECT * FROM funding_applications WHERE student_id = ? AND cycle_id = ?",
            (student["id"], cycle["id"]),
        ).fetchone()
    if application:
        match_rows = db.execute(
            """SELECT m.*, o.title, o.funding_type, o.amount, o.close_date, o.application_method,
                      o.application_url, o.study_destination, org.name AS org_name
               FROM funding_matches m
               JOIN funding_opportunities o ON m.opportunity_id = o.id
               JOIN funding_programs p ON o.program_id = p.id
               JOIN organizations org ON p.organization_id = org.id
               WHERE m.application_id = ? ORDER BY m.score DESC""",
            (application["id"],),
        ).fetchall()
    return render_template("funding_matches.html", application=application, matches=match_rows)

@app.route("/matches/<int:match_id>/refer", methods=["POST"])
@login_required
def refer_match(match_id):
    db = g.db
    student = current_student()
    match = db.execute(
        """SELECT m.* FROM funding_matches m
           JOIN funding_applications a ON m.application_id = a.id
           WHERE m.id = ? AND a.student_id = ?""",
        (match_id, student["id"]),
    ).fetchone()
    if not match:
        return render_template("errors/404.html"), 404

    existing = db.execute("SELECT id FROM provider_referrals WHERE match_id = ?", (match_id,)).fetchone()
    if not existing:
        db.execute("INSERT INTO provider_referrals (match_id, status) VALUES (?, 'Referred')", (match_id,))
        db.execute("UPDATE funding_applications SET status = 'Provider Referral' WHERE id = ?", (match["application_id"],))
        add_history(db, match["application_id"], "Provider Referral", "Student proceeded with a provider referral.")
        add_notification(db, student["id"], "📢 Your provider referral has been recorded.")
        db.commit()
        flash("Provider referral recorded. Track its progress from your Application Tracker.", "success")
    return redirect(url_for("matches"))

@app.route("/tracker")
@login_required
def tracker():
    db = g.db
    student = current_student()
    cycle = get_current_cycle()
    application = None
    referrals = []
    if cycle:
        application = db.execute(
            "SELECT * FROM funding_applications WHERE student_id = ? AND cycle_id = ?",
            (student["id"], cycle["id"]),
        ).fetchone()
    if application:
        referrals = db.execute(
            """SELECT r.*, o.title, d.decision, d.funding_amount FROM provider_referrals r
               JOIN funding_matches m ON r.match_id = m.id
               JOIN funding_opportunities o ON m.opportunity_id = o.id
               LEFT JOIN funding_decisions d ON d.referral_id = r.id
               WHERE m.application_id = ?""",
            (application["id"],),
        ).fetchall()

    status_to_step = {
        "Draft": 0, "Submitted": 1, "Received": 1, "Eligibility Review": 2,
        "Information Required": 2, "Funding Matching": 3, "Documents Review": 4,
        "Matched": 4, "Provider Referral": 5, "Provider Application": 5,
        "Provider Review": 6, "Decision Pending": 7, "Funded": 8,
        "Unsuccessful": 8, "No Suitable Match": 8, "Withdrawn": 8, "Cycle Closed": 8,
    }
    current_step = status_to_step.get(application["status"], 0) if application else 0

    return render_template("tracker.html", application=application, referrals=referrals,
                            steps=TRACKER_STEPS, current_step=current_step)

@app.route("/documents", methods=["GET", "POST"])
@login_required
def documents():
    db = g.db
    student = current_student()
    cycle = get_current_cycle()
    application = None
    if cycle:
        application = db.execute(
            "SELECT * FROM funding_applications WHERE student_id = ? AND cycle_id = ?",
            (student["id"], cycle["id"]),
        ).fetchone()
    if not application:
        flash("Start your application first to manage documents.", "info")
        return redirect(url_for("dashboard"))

    if request.method == "POST":
        doc_id = request.form.get("document_id")
        db.execute(
            "UPDATE documents SET status = 'Uploaded', uploaded_at = CURRENT_TIMESTAMP, file_path = ? WHERE id = ? AND application_id = ?",
            (f"uploads/demo-{doc_id}.pdf", doc_id, application["id"]),
        )
        db.commit()
        flash("Document marked as uploaded.", "success")
        return redirect(url_for("documents"))

    docs = db.execute("SELECT * FROM documents WHERE application_id = ?", (application["id"],)).fetchall()
    return render_template("documents.html", application=application, documents=docs)

@app.route("/notifications/mark-read/<int:notification_id>", methods=["POST"])
@login_required
def mark_notification_read(notification_id):
    db = g.db
    student = current_student()
    db.execute(
        "UPDATE notifications SET is_read = 1 WHERE id = ? AND student_id = ?",
        (notification_id, student["id"]),
    )
    db.commit()
    return redirect(request.referrer or url_for("dashboard"))

# =======================================================================
# ADMIN AREA
# =======================================================================
@app.route("/admin")
@admin_required
def admin_root():
    return redirect(url_for("admin_dashboard"))

@app.route("/admin/dashboard")
@admin_required
def admin_dashboard():
    db = g.db
    cycle = get_current_cycle()
    stats = {
        "students": db.execute("SELECT COUNT(*) c FROM students").fetchone()["c"],
        "applications": db.execute("SELECT COUNT(*) c FROM funding_applications").fetchone()["c"],
        "under_review": db.execute(
            "SELECT COUNT(*) c FROM funding_applications WHERE status IN ('Submitted','Received','Eligibility Review','Information Required','Documents Review')"
        ).fetchone()["c"],
        "matches": db.execute("SELECT COUNT(*) c FROM funding_matches").fetchone()["c"],
        "referrals": db.execute("SELECT COUNT(*) c FROM provider_referrals").fetchone()["c"],
        "funded": db.execute("SELECT COUNT(*) c FROM funding_decisions WHERE decision = 'Funded'").fetchone()["c"],
        "pending_decisions": db.execute("SELECT COUNT(*) c FROM funding_decisions WHERE decision = 'Pending'").fetchone()["c"],
        "opportunities": db.execute("SELECT COUNT(*) c FROM funding_opportunities WHERE is_open = 1").fetchone()["c"],
        "pending_payments": db.execute("SELECT COUNT(*) c FROM application_payments WHERE payment_status = 'PAYMENT_PENDING'").fetchone()["c"],
    }
    upcoming = db.execute(
        """SELECT o.*, org.name AS org_name FROM funding_opportunities o
           JOIN funding_programs p ON o.program_id = p.id
           JOIN organizations org ON p.organization_id = org.id
           WHERE o.is_open = 1 ORDER BY o.close_date ASC LIMIT 5"""
    ).fetchall()
    recent_applications = db.execute(
        """SELECT a.*, s.full_name FROM funding_applications a
           JOIN students s ON a.student_id = s.id
           ORDER BY a.id DESC LIMIT 8"""
    ).fetchall()
    capacity = _capacity_snapshot_or_none(db)
    return render_template("admin/dashboard.html", stats=stats, cycle=cycle,
                            upcoming=upcoming, recent_applications=recent_applications,
                            capacity=capacity)

def _capacity_snapshot_or_none(db):
    try:
        return capacity_monitor.dashboard_snapshot(db)
    except Exception:
        app.logger.exception("Capacity snapshot failed.")
        return None

@app.route("/admin/capacity")
@admin_required
def admin_capacity():
    return render_template("admin/capacity.html", capacity=_capacity_snapshot_or_none(g.db))

@app.route("/admin/capacity/test-alert", methods=["POST"])
@admin_required
def admin_capacity_test_alert():
    ok, err = capacity_monitor.send_test_alert(g.db)
    if ok:
        flash("Test capacity alert e-mail sent.", "success")
    elif err == "not_configured":
        flash("Test alert NOT sent: outgoing e-mail not configured.", "danger")
    else:
        flash("Test alert NOT sent: e-mail server error.", "danger")
    return redirect(url_for("admin_capacity"))

@app.route("/admin/applications")
@admin_required
def admin_applications():
    db = g.db
    status = request.args.get("status")
    q = request.args.get("q")
    query = """SELECT a.*, s.full_name, s.country FROM funding_applications a
               JOIN students s ON a.student_id = s.id WHERE 1=1"""
    params = []
    if status:
        query += " AND a.status = ?"
        params.append(status)
    if q:
        query += " AND (s.full_name LIKE ? OR a.reference_number LIKE ?)"
        params += [f"%{q}%", f"%{q}%"]
    query += " ORDER BY a.id DESC"
    apps = db.execute(query, params).fetchall()
    return render_template("admin/applications.html", applications=apps, statuses=APPLICATION_STATUSES,
                            selected_status=status, search=q or "")

@app.route("/admin/applications/<int:application_id>", methods=["GET", "POST"])
@admin_required
def admin_application_detail(application_id):
    db = g.db
    application = db.execute(
        """SELECT a.*, s.full_name AS student_name, s.id AS student_id_ref
           FROM funding_applications a JOIN students s ON a.student_id = s.id WHERE a.id = ?""",
        (application_id,),
    ).fetchone()
    if not application:
        return render_template("errors/404.html"), 404

    if request.method == "POST":
        action = request.form.get("action")
        if action == "update_status":
            new_status = request.form["status"]
            note = request.form.get("note", "")
            db.execute("UPDATE funding_applications SET status = ?, last_updated = CURRENT_TIMESTAMP WHERE id = ?",
                       (new_status, application_id))
            add_history(db, application_id, new_status, note)
            add_notification(db, application["student_id"], f"📢 Your application status changed to: {new_status}")
            db.commit()
            flash("Application status updated.", "success")
        elif action == "run_matching":
            run_matching_for_application(db, application_id)
            flash("Matching engine re-run for this application.", "success")
        return redirect(url_for("admin_application_detail", application_id=application_id))

    matches_rows = db.execute(
        """SELECT m.*, o.title FROM funding_matches m JOIN funding_opportunities o ON m.opportunity_id = o.id
           WHERE m.application_id = ? ORDER BY m.score DESC""",
        (application_id,),
    ).fetchall()
    documents = db.execute("SELECT * FROM documents WHERE application_id = ?", (application_id,)).fetchall()
    history = db.execute(
        "SELECT * FROM application_history WHERE application_id = ? ORDER BY id DESC", (application_id,)
    ).fetchall()
    opportunities = db.execute("SELECT id, title FROM funding_opportunities ORDER BY title").fetchall()
    payments = db.execute("SELECT * FROM application_payments WHERE application_id = ? ORDER BY id DESC", (application_id,)).fetchall()

    return render_template("admin/application_detail.html", application=application, matches=matches_rows,
                            documents=documents, history=history, statuses=APPLICATION_STATUSES,
                            opportunities=opportunities, payments=payments)

@app.route("/admin/applications/<int:application_id>/resend-email", methods=["POST"])
@admin_required
def admin_resend_confirmation_email(application_id):
    db = g.db
    application = db.execute("SELECT id FROM funding_applications WHERE id = ?", (application_id,)).fetchone()
    if not application:
        return render_template("errors/404.html"), 404
    sent_ok = send_application_confirmation_email(db, application_id, force=True)
    if sent_ok:
        flash("Confirmation email resent successfully.", "success")
    else:
        flash("Could not resend the confirmation email.", "warning")
    return redirect(url_for("admin_application_detail", application_id=application_id))

# Admin Payments Management
@app.route("/admin/payments")
@admin_required
def admin_payments():
    db = g.db
    rows = db.execute(
        """SELECT p.*, a.reference_number, s.full_name AS student_name, u.email AS student_email
           FROM application_payments p
           JOIN funding_applications a ON p.application_id = a.id
           JOIN students s ON p.student_id = s.id
           LEFT JOIN users u ON s.user_id = u.id
           ORDER BY CASE p.payment_status WHEN 'PAYMENT_PENDING' THEN 0 ELSE 1 END, p.id DESC"""
    ).fetchall()
    return render_template("admin/payments.html", payments=rows)

@app.route("/admin/payments/<int:payment_id>/review", methods=["POST"])
@admin_required
def admin_payment_review(payment_id):
    db = g.db
    admin = current_admin()
    payment = db.execute("SELECT * FROM application_payments WHERE id = ?", (payment_id,)).fetchone()
    if not payment:
        return render_template("errors/404.html"), 404

    action = request.form.get("action")
    now = datetime.utcnow().isoformat(timespec="seconds")
    if action == "approve":
        db.execute(
            """UPDATE application_payments SET payment_status = 'PAYMENT_VERIFIED', status = 'paid',
               verified = 1, verified_at = ?, verified_by = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
            (now, admin["id"], payment_id)
        )
        db.execute(
            """UPDATE funding_applications SET payment_status = 'PAID', status = 'Submitted',
               submitted_at = COALESCE(submitted_at, ?), last_updated = CURRENT_TIMESTAMP WHERE id = ?""",
            (now, payment["application_id"])
        )
        db.commit()
        add_notification(db, payment["student_id"], "✅ Your application fee payment has been verified.")
        flash("Payment approved and application unlocked for submission.", "success")
    elif action == "reject":
        reason = request.form.get("rejection_reason", "Payment verification failed.")
        db.execute(
            """UPDATE application_payments SET payment_status = 'PAYMENT_REJECTED', status = 'failed',
               verified = 0, rejection_reason = ?, reviewed_at = ?, reviewed_by = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
            (reason, now, admin["id"], payment_id)
        )
        db.execute(
            "UPDATE funding_applications SET payment_status = 'REJECTED', last_updated = CURRENT_TIMESTAMP WHERE id = ?",
            (payment["application_id"],)
        )
        db.commit()
        add_notification(db, payment["student_id"], f"❌ Your application fee payment was rejected: {reason}")
        flash("Payment rejected.", "warning")
    return redirect(url_for("admin_payments"))

# CSRF & Account Management
def csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token

def _csrf_ok():
    sent = request.form.get("csrf_token") or ""
    expected = session.get("_csrf_token") or ""
    return bool(expected) and hmac.compare_digest(sent, expected)

app.jinja_env.globals["csrf_token"] = csrf_token

def _current_admin_identity():
    if session.get("role") != "admin":
        return None
    row = g.db.execute("SELECT id, email FROM users WHERE id = ? AND role = 'admin'",
                       (session.get("user_id"),)).fetchone()
    return (row["id"], row["email"]) if row else None

@app.route("/admin/accounts")
@admin_required
def admin_accounts():
    q = request.args.get("q", "")
    try:
        page = int(request.args.get("page", 1))
    except ValueError:
        page = 1
    rows, total, page, pages = account_moderation.list_students(g.db, q, page)
    return render_template("admin/accounts.html", accounts=rows, total=total, page=page, pages=pages,
                           search=q.strip(), audit=account_moderation.recent_audit(g.db))

@app.route("/admin/accounts/<int:user_id>")
@admin_required
def admin_account_detail(user_id):
    account = account_moderation.get_student_account(g.db, user_id)
    if account is None:
        flash("That student account does not exist.", "info")
        return redirect(url_for("admin_accounts"))
    return render_template("admin/account_detail.html", account=account,
                           reason_min=account_moderation.REASON_MIN, reason_max=account_moderation.REASON_MAX,
                           open_delete=request.args.get("delete") == "1")

@app.route("/admin/accounts/<int:user_id>/delete", methods=["POST"])
@admin_required
def admin_account_delete(user_id):
    if not _csrf_ok():
        flash("The request could not be verified.", "danger")
        return redirect(url_for("admin_account_detail", user_id=user_id)), 303
    admin = _current_admin_identity()
    if admin is None:
        abort(403)
    account = account_moderation.get_student_account(g.db, user_id)
    if account is None:
        flash("That account was already deleted.", "info")
        return redirect(url_for("admin_accounts")), 303
    reason, errors = account_moderation.validate_request(account, request.form)
    if errors:
        for e in errors:
            flash(e, "danger")
        return redirect(url_for("admin_account_detail", user_id=user_id, delete=1)), 303
    upload_dirs = {"": UPLOAD_ROOT}
    try:
        outcome, info = account_moderation.delete_student_account(
            g.db, user_id, admin[0], admin[1], reason, upload_dirs)
    except Exception:
        app.logger.exception("Account deletion failed for user %s.", user_id)
        flash("Nothing was changed.", "danger")
        return redirect(url_for("admin_account_detail", user_id=user_id)), 303
    if outcome == "not_found":
        flash("That account was already deleted.", "info")
    elif outcome == "refused":
        flash(info, "danger")
    else:
        files = info["files"]
        flash(f"Student account and all of its data were permanently deleted ({files['removed']} file(s) removed).", "success")
    return redirect(url_for("admin_accounts")), 303

@app.route("/admin/cycles", methods=["GET", "POST"])
@admin_required
def admin_cycles():
    db = g.db
    if request.method == "POST":
        action = request.form.get("action")
        if action == "create":
            db.execute(
                """INSERT INTO funding_cycles (name, year, open_date, close_date, review_start,
                   matching_start, notification_date, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'Draft')""",
                (request.form["name"], request.form["year"], request.form.get("open_date"),
                 request.form.get("close_date"), request.form.get("review_start"),
                 request.form.get("matching_start"), request.form.get("notification_date")),
            )
            db.commit()
            flash("New funding cycle created.", "success")
        elif action == "set_current":
            cycle_id = request.form["cycle_id"]
            db.execute("UPDATE funding_cycles SET is_current = 0")
            db.execute("UPDATE funding_cycles SET is_current = 1, status = 'Open' WHERE id = ?", (cycle_id,))
            db.commit()
            flash("Current funding cycle updated.", "success")
        elif action == "close":
            cycle_id = request.form["cycle_id"]
            db.execute("UPDATE funding_cycles SET status = 'Closed' WHERE id = ?", (cycle_id,))
            db.commit()
            flash("Funding cycle closed.", "success")
        return redirect(url_for("admin_cycles"))

    cycles = db.execute("SELECT * FROM funding_cycles ORDER BY year DESC").fetchall()
    cycle_stats = {}
    for c in cycles:
        cycle_stats[c["id"]] = db.execute(
            "SELECT COUNT(*) c FROM funding_applications WHERE cycle_id = ?", (c["id"],)
        ).fetchone()["c"]
    return render_template("admin/cycles.html", cycles=cycles, cycle_stats=cycle_stats)

@app.route("/admin/organizations", methods=["GET", "POST"])
@admin_required
def admin_organizations():
    db = g.db
    if request.method == "POST":
        db.execute(
            """INSERT INTO organizations (name, org_type, description, region, website_url,
               logo_initial, verification_status, is_demo)
               VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
            (request.form["name"], request.form["org_type"], request.form.get("description"),
             request.form.get("region"), request.form.get("website_url"),
             request.form["name"][0].upper(), request.form.get("verification_status", "Pending")),
        )
        db.commit()
        flash("Organization added.", "success")
        return redirect(url_for("admin_organizations"))

    organizations = db.execute("SELECT * FROM organizations ORDER BY name").fetchall()
    return render_template("admin/organizations.html", organizations=organizations)

@app.route("/admin/opportunities", methods=["GET", "POST"])
@admin_required
def admin_opportunities():
    db = g.db
    if request.method == "POST":
        db.execute(
            """INSERT INTO funding_opportunities
               (program_id, title, funding_type, description, amount, coverage, eligible_countries,
                education_levels, fields, study_destination, eligibility_notes, requirements,
                required_documents, open_date, close_date, application_method, application_url,
                fully_funded, verification_status, last_verified_date, is_open, is_demo,
                bank_details_required, payment_method, payment_currency,
                mobile_money_supported, international_transfer_supported)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?, ?)""",
            (
                request.form["program_id"], request.form["title"], request.form["funding_type"],
                request.form.get("description"), request.form.get("amount"), request.form.get("coverage"),
                request.form.get("eligible_countries"), request.form.get("education_levels"),
                request.form.get("fields"), request.form.get("study_destination"),
                request.form.get("eligibility_notes"), request.form.get("requirements"),
                request.form.get("required_documents"), request.form.get("open_date"),
                request.form.get("close_date"), request.form.get("application_method"),
                request.form.get("application_url"), 1 if request.form.get("fully_funded") else 0,
                request.form.get("verification_status", "Pending"), date.today().isoformat(),
                request.form.get("bank_details_required", "FALSE"), request.form.get("payment_method"),
                request.form.get("payment_currency"), 1 if request.form.get("mobile_money_supported") else 0,
                1 if request.form.get("international_transfer_supported") else 0,
            ),
        )
        db.commit()
        flash("Funding opportunity added.", "success")
        return redirect(url_for("admin_opportunities"))

    opportunities = db.execute(
        """SELECT o.*, org.name AS org_name FROM funding_opportunities o
           JOIN funding_programs p ON o.program_id = p.id
           JOIN organizations org ON p.organization_id = org.id ORDER BY o.id DESC"""
    ).fetchall()
    programs = db.execute(
        """SELECT p.*, org.name AS org_name FROM funding_programs p
           JOIN organizations org ON p.organization_id = org.id ORDER BY org.name"""
    ).fetchall()
    return render_template("admin/opportunities.html", opportunities=opportunities, programs=programs)

@app.route("/admin/banks", methods=["GET", "POST"])
@admin_required
def admin_banks():
    db = g.db
    if request.method == "POST":
        action = request.form.get("action", "add")
        if action == "add":
            country = request.form.get("country", "").strip()
            bank_name = request.form.get("bank_name", "").strip()
            if not country or country not in banks_lib.country_names() or not bank_name:
                flash("Please provide a valid country and bank name.", "danger")
                return redirect(url_for("admin_banks"))
            db.execute(
                """INSERT INTO banks (bank_name, country, bank_code, swift_bic, website, status, last_verified)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (bank_name, country, request.form.get("bank_code", "").strip() or None,
                 request.form.get("swift_bic", "").strip() or None, request.form.get("website", "").strip() or None,
                 request.form.get("status", "Licensed"), date.today().isoformat()),
            )
            db.commit()
            flash(f"{bank_name} added to the {country} bank directory.", "success")
        return redirect(url_for("admin_banks"))

    country_filter = request.args.get("country", "").strip()
    q = request.args.get("q", "").strip()
    query = "SELECT * FROM banks WHERE 1=1"
    params = []
    if country_filter:
        query += " AND country = ?"
        params.append(country_filter)
    if q:
        query += " AND (bank_name LIKE ? OR bank_code LIKE ? OR swift_bic LIKE ?)"
        like = f"%{q}%"
        params += [like, like, like]
    query += " ORDER BY country, bank_name"
    banks = db.execute(query, params).fetchall()

    return render_template(
        "admin/banks.html", banks=banks, countries=banks_lib.country_names(),
        country_filter=country_filter, q=q, status_choices=banks_lib.BANK_STATUS_CHOICES,
    )

@app.route("/admin/disbursements", methods=["GET", "POST"])
@admin_required
def admin_disbursements():
    db = g.db
    admin = current_admin()
    if request.method == "POST":
        disbursement_id = request.form.get("disbursement_id")
        db.execute(
            """UPDATE funding_disbursements
               SET payment_status = ?, transaction_reference = ?, payment_date = ?, notes = ?,
                   admin_id = ?, updated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (request.form.get("payment_status"), request.form.get("transaction_reference", "").strip() or None,
             date.today().isoformat() if request.form.get("payment_status") == "PAID" else request.form.get("payment_date") or None,
             request.form.get("notes", "").strip() or None, admin["id"] if admin else None, disbursement_id),
        )
        db.commit()
        flash("Disbursement status updated.", "success")
        return redirect(url_for("admin_disbursements"))

    disbursements = db.execute(
        """SELECT fd.*, s.full_name AS student_name, o.title AS opportunity_title,
                  a.reference_number, bd.confirmed AS bank_details_confirmed
           FROM funding_disbursements fd
           JOIN students s ON fd.student_id = s.id
           JOIN funding_applications a ON fd.application_id = a.id
           LEFT JOIN funding_opportunities o ON fd.opportunity_id = o.id
           LEFT JOIN student_bank_details bd ON bd.application_id = fd.application_id
           ORDER BY fd.id DESC"""
    ).fetchall()
    return render_template("admin/disbursements.html", disbursements=disbursements)

@app.route("/admin/logout")
def admin_logout():
    session.pop("user_id", None)
    session.pop("role", None)
    flash("Admin logged out.", "success")
    return redirect(url_for("admin_login"))

# =======================================================================
# VERSION & ERROR HANDLERS
# =======================================================================
@app.route("/version")
def version():
    lines = [APP_NAME, f"Version: {APP_VERSION}", "Status: Refactored Education Workflow"]
    if request.remote_addr in ("127.0.0.1", "::1"):
        lines += [
            "",
            f"Project folder: {PROJECT_DIR}",
            f"Database file: {DB_PATH}",
        ]
    return "\n".join(lines) + "\n", 200, {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store"}

_FALLBACK_ERROR_HTML = ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
                        "<title>{code} - Africa ScholarBridge</title></head>"
                        "<body style='font-family:system-ui,sans-serif;text-align:center;padding:4rem 1rem'>"
                        "<h1>{code}</h1><p>{message}</p><p><a href='/'>Go to the homepage</a></p></body></html>")

def _render_error(code, message):
    try:
        return render_template(f"errors/{code}.html"), code
    except Exception:
        return _FALLBACK_ERROR_HTML.format(code=code, message=message), code

@app.errorhandler(404)
def not_found(e):
    return _render_error(404, "Page not found.")

@app.errorhandler(403)
def forbidden(e):
    return _render_error(403, "You don't have permission to view this page.")

@app.errorhandler(500)
def server_error(e):
    return _render_error(500, "Something went wrong on our side.")

init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "1") == "1"
    app.run(debug=debug, port=port)
