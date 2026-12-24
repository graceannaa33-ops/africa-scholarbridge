"""Africa ScholarBridge: university placement, education funding and scholarship discovery.

Historical academic documents and funding records from earlier releases remain preserved.
Run with: python app.py
"""

import os
import re
import secrets
import sqlite3
import hmac
import uuid
import time
import hashlib
import json
from urllib.parse import urlparse
from datetime import datetime, date, timedelta, timezone
from zoneinfo import ZoneInfo
from functools import wraps

from flask import (
    Flask, render_template, request, redirect, url_for, session, flash, g, send_from_directory, abort
)
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

from database import get_db, init_db, DB_PATH
import banks_lib
import capacity_monitor
import account_moderation
import earlier_records
import email_lib
import banking
import bank_security
import countries_lib
import currency_limits
import admin_mfa
import admin_email_change
import admission_letters
import letter_reader
import outbox
import reading_queue
import seo
import travel_check
import welcome_email
import work_steps
import scholarships_lib
import funding
import permissions
import pathways
import cycles as cycles_lib
import allocation as allocation_lib
import admission_docs
import mobile_money
import directory
import wording
import journey
import site_content
import student_accounts
from application_documents import (
    ALLOWED_APPLICATION_EXTENSIONS, APPLICATION_MAX_FILE, APPLICATION_DOCUMENT_HELP,
    application_docs as _application_docs,
    missing_required_application_documents as _missing_required_application_documents,
    validate_application_upload as _application_upload_validation,
)

app = Flask(__name__)
_application_upload_validation = reading_queue.one_by_one(_application_upload_validation)

# ---------------------------------------------------------------------
# BUILD / VERSION INDICATOR (non-sensitive).
# ---------------------------------------------------------------------
APP_NAME = "Africa ScholarBridge"
APP_VERSION = "v27.5 (2026-12)"
PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))

def _load_secret_key():
    env_key = os.environ.get("SECRET_KEY", "").strip()
    if env_key and env_key != "change-me-to-a-long-random-string" and len(env_key) >= 32:
        return env_key
    production = os.environ.get("APP_ENV", os.environ.get("FLASK_ENV", "")).lower() == "production"
    if production:
        raise RuntimeError("A strong SECRET_KEY (at least 32 characters) is required in production.")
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
        time.sleep(0.05)
    raise RuntimeError(f"Could not read the session key file {key_file}")


app.config.update(
    SECRET_KEY=_load_secret_key(),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=(os.environ.get("APP_ENV", os.environ.get("FLASK_ENV", "")).lower() == "production"),
    SESSION_REFRESH_EACH_REQUEST=False,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
)

# ---------------------------------------------------------------------
# ---------------------------------------------------------------------
UPLOAD_ROOT = os.environ.get("UPLOAD_ROOT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")

MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB max request
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
# v25: pictures uploaded by staff are kept with the other uploads, so a redeploy never removes them. Pictures uploaded
# earlier (static/images/...) keep working where they are. See media_url().
PUBLIC_IMAGE_ROOT = os.path.join(UPLOAD_ROOT, "public_images")
PROVIDER_IMAGE_DIR = os.path.join(PUBLIC_IMAGE_ROOT, "providers")
PARTNERSHIP_EVIDENCE_DIR = os.path.join(UPLOAD_ROOT, "partnership_evidence")
OPPORTUNITY_IMAGE_DIR = os.path.join(PUBLIC_IMAGE_ROOT, "opportunities")
MAX_PROVIDER_IMAGE_BYTES = 2 * 1024 * 1024
MAX_PARTNERSHIP_EVIDENCE_BYTES = 5 * 1024 * 1024
os.makedirs(PARTNERSHIP_EVIDENCE_DIR, exist_ok=True)
PROVIDER_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
PARTNERSHIP_EVIDENCE_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg"}

from werkzeug.middleware.proxy_fix import ProxyFix  # noqa: E402
# Trust forwarded headers only for explicitly configured trusted proxy hops.
_proxy_hops = max(0, min(3, int(os.environ.get("TRUSTED_PROXY_HOPS", "0") or 0)))
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=_proxy_hops, x_proto=_proxy_hops,
                        x_host=0, x_port=0, x_prefix=0)

capacity_monitor.init_app(app)
app.jinja_env.filters["student_status"] = wording.student_status


def _from_json(text):
    try:
        return json.loads(text or "[]")
    except ValueError:
        return []


app.jinja_env.filters["from_json"] = _from_json

# Education applications are free to submit. Legacy application-fee routes are disabled.


def _production():
    return os.environ.get("APP_ENV", os.environ.get("FLASK_ENV", "")).lower() == "production"


def _host_allowed(host):
    """The public domain and its subdomains, the address Render gives the service, and anything in ALLOWED_HOSTS."""
    name = re.sub(r":\d+$", "", (host or "").lower()).rstrip(".")
    own = re.sub(r"^www\.", "", seo.site_host() or "")
    extra = {h.strip().lower() for h in (os.environ.get("ALLOWED_HOSTS") or "").split(",") if h.strip()}
    extra.add((os.environ.get("RENDER_EXTERNAL_HOSTNAME") or "").lower())
    return bool(name) and (name == own or name.endswith("." + own) or name in extra)


@app.before_request
def refuse_unknown_hosts():
    """v26: in production a request that names another website is refused, so it can never end up in a link we send."""
    if _production() and request.endpoint != "healthz" and not _host_allowed(request.host):
        abort(400, description="This address is not served here.")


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


@app.before_request
def enforce_csrf_for_state_changes():
    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        expected = session.get("_csrf_token") or ""
        supplied = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            abort(400, description="The form security token is missing or expired. Reload the page and try again.")


def _csp_nonce():
    """Only scripts that carry this one-time value run; an injected script does not."""
    if "csp_nonce" not in g:
        g.csp_nonce = secrets.token_urlsafe(16)
    return g.csp_nonce


app.jinja_env.globals["csp_nonce"] = _csp_nonce


@app.after_request
def apply_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    if response.mimetype == "text/html":
        if session.get("user_id"):  # pages of a signed-in person are never kept by a browser or proxy
            response.headers.setdefault("Cache-Control", "private, no-store")
        # One address per page in search results: private pages and copies on another host name are left out.
        public = seo.SAME_AS.get(request.endpoint, request.endpoint) in seo.PAGES or request.endpoint in seo.DETAIL_PAGES
        if not public or _production() and request.host.split(":")[0].lower() != seo.site_host():
            response.headers.setdefault("X-Robots-Tag", "noindex")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; connect-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; "
        "form-action 'self'; img-src 'self' data:; font-src 'self' data:; "
        f"style-src 'self' 'unsafe-inline'; script-src 'self' 'nonce-{_csp_nonce()}'"
    )
    if _production() and request.is_secure:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000")
    return response


# Database-backed login throttling is shared across Gunicorn workers/restarts.
_LOGIN_WINDOW_SECONDS = 15 * 60
_LOGIN_ACCOUNT_LIMIT = 5
_LOGIN_IP_LIMIT = 20


def _login_rate_buckets(email):
    peer = request.remote_addr or "unknown"
    normalized = (email or "").strip().lower()[:254]
    secret = app.config["SECRET_KEY"].encode("utf-8")
    account_digest = hmac.new(secret, (peer + "|" + normalized).encode("utf-8"), hashlib.sha256).hexdigest()
    peer_digest = hmac.new(secret, peer.encode("utf-8"), hashlib.sha256).hexdigest()
    return "account:" + account_digest, "peer:" + peer_digest


def _login_is_limited(email):
    """Check shared rate-limit buckets in a short, isolated transaction.

    Authentication checks may run concurrently in separate Flask clients and
    workers. Keeping the cleanup/read transaction off the request connection
    avoids holding a write lock while the rest of the login handler runs.
    """
    now = time.time()
    account_key, peer_key = _login_rate_buckets(email)
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM login_rate_limit_attempts WHERE attempted_at < ?",
                   (now - _LOGIN_WINDOW_SECONDS,))
        account_count = db.execute(
            "SELECT COUNT(*) FROM login_rate_limit_attempts WHERE bucket_key=? AND attempted_at>=?",
            (account_key, now - _LOGIN_WINDOW_SECONDS),
        ).fetchone()[0]
        peer_count = db.execute(
            "SELECT COUNT(*) FROM login_rate_limit_attempts WHERE bucket_key=? AND attempted_at>=?",
            (peer_key, now - _LOGIN_WINDOW_SECONDS),
        ).fetchone()[0]
        db.commit()
        return account_count >= _LOGIN_ACCOUNT_LIMIT or peer_count >= _LOGIN_IP_LIMIT
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _record_login_failure(email):
    """Persist both account and peer failures atomically on a short-lived connection."""
    now = time.time()
    account_key, peer_key = _login_rate_buckets(email)
    db = get_db()
    try:
        db.execute("BEGIN IMMEDIATE")
        db.executemany(
            "INSERT INTO login_rate_limit_attempts (bucket_key, attempted_at) VALUES (?, ?)",
            ((account_key, now), (peer_key, now)),
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# ---------------------------------------------------------------------
# Authentication Helpers
# ---------------------------------------------------------------------
def current_user():
    if "user_id" not in session:
        return None
    return g.db.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()


def _session_is_current():
    """v25: a session opened before the password was changed no longer works. Sessions from earlier versions carry no
    mark and simply run out (8 hours)."""
    mark = session.get("pw")
    if not mark:
        return True
    row = g.db.execute("SELECT password_hash FROM users WHERE id=?", (session.get("user_id"),)).fetchone()
    return row is not None and hmac.compare_digest(mark, _password_fingerprint(row[0]))


@app.before_request
def end_outdated_session():
    if "user_id" in session and not _session_is_current():
        session.clear()
        flash("Your password was changed. Please log in again.", "info")

def current_student():
    if session.get("role") != "student":
        return None
    return g.db.execute("SELECT * FROM students WHERE user_id = ?", (session["user_id"],)).fetchone()

def current_admin():
    if session.get("role") != "admin" or not session.get("user_id"):
        return None
    # An admin session is valid only while both the shared login identity and
    # its administrator profile still exist. This makes revocation immediate.
    admin = g.db.execute(
        """SELECT a.* FROM admins a
           JOIN users u ON u.id = a.user_id
           WHERE a.user_id = ? AND u.role = 'admin' AND COALESCE(a.is_active, 1) = 1""",
        (session["user_id"],),
    ).fetchone()
    # v27: once two-step login is on, a session that did not pass it (an older one, for example) is not a staff session.
    if admin is not None and not session.get("two_step") and admin_mfa.is_on(g.db, session["user_id"]):
        return None
    return admin

def _safe_local_redirect(target, fallback_endpoint="opportunities"):
    """Allow only relative same-site paths; never redirect to an external host."""
    if not target:
        return redirect(url_for(fallback_endpoint))
    parsed = urlparse(target)
    base = urlparse(request.host_url)
    if parsed.scheme or parsed.netloc:
        if (parsed.scheme not in {"http", "https"} or
                parsed.netloc.lower() != base.netloc.lower() or
                parsed.username is not None or parsed.password is not None):
            return redirect(url_for(fallback_endpoint))
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        if parsed.fragment:
            target += "#" + parsed.fragment
    elif not target.startswith("/") or target.startswith("//") or "\\\\" in target:
        return redirect(url_for(fallback_endpoint))
    return redirect(target)

def get_current_cycle():
    """Return the active funding cycle without deleting historical records.

    The first cycle accepts applications from the preceding November and funds
    the January-June period. The second cycle covers July-December. The pair is
    created idempotently. Automatically managed cycles advance with the calendar;
    a Main Admin's later manual selection of a non-managed cycle is respected.
    """
    db = g.db
    today = _nairobi_today()
    if today.month >= 11:
        cycle_year = today.year + 1
        current_cycle_number = 1
    elif today.month >= 7:
        cycle_year = today.year
        current_cycle_number = 2
    else:
        cycle_year = today.year
        current_cycle_number = 1

    specs = [
        {
            "number": 1,
            "name": f"Annual Funding Cycle {cycle_year} — Cycle 1 (January-June)",
            "open_date": f"{cycle_year - 1}-11-01",
            "close_date": f"{cycle_year}-06-30",
            "review_start": f"{cycle_year}-01-01",
            "matching_start": f"{cycle_year}-01-01",
        },
        {
            "number": 2,
            "name": f"Annual Funding Cycle {cycle_year} — Cycle 2 (July-December)",
            "open_date": f"{cycle_year}-07-01",
            "close_date": f"{cycle_year}-12-31",
            "review_start": f"{cycle_year}-07-01",
            "matching_start": f"{cycle_year}-07-01",
        },
    ]
    marker = db.execute(
        "SELECT value FROM app_settings WHERE key = 'annual_cycles_bootstrapped_v1'"
    ).fetchone()
    current = db.execute(
        "SELECT * FROM funding_cycles WHERE is_current = 1 ORDER BY id DESC LIMIT 1"
    ).fetchone()
    target_name = specs[current_cycle_number - 1]["name"]

    # Bootstrap once even when an older release left a different cycle current.
    # After bootstrap, advance automatically only while the current cycle is one
    # of the generated annual cycles. Manual admin-selected cycles are respected.
    should_select_target = (
        not marker
        or current is None
        or (
            current["name"].startswith("Annual Funding Cycle ")
            and current["name"] != target_name
        )
    )

    if should_select_target:
        cycle_ids = {}
        for spec in specs:
            opens = date.fromisoformat(spec["open_date"])
            closes = date.fromisoformat(spec["close_date"])
            if today < opens:
                cycle_status = "Draft"
            elif today > closes:
                cycle_status = "Closed"
            else:
                cycle_status = "Open"

            existing = db.execute(
                "SELECT id FROM funding_cycles WHERE name = ? AND year = ?",
                (spec["name"], str(cycle_year)),
            ).fetchone()
            if existing:
                cycle_id = existing["id"]
                db.execute(
                    "UPDATE funding_cycles SET status = ? WHERE id = ?",
                    (cycle_status, cycle_id),
                )
            else:
                cur = db.execute(
                    """INSERT INTO funding_cycles
                       (name, year, open_date, close_date, review_start, matching_start,
                        status, is_current)
                       VALUES (?, ?, ?, ?, ?, ?, ?, 0)""",
                    (spec["name"], str(cycle_year), spec["open_date"], spec["close_date"],
                     spec["review_start"], spec["matching_start"], cycle_status),
                )
                cycle_id = cur.lastrowid
            cycle_ids[spec["number"]] = cycle_id

        target_id = cycle_ids[current_cycle_number]
        db.execute("UPDATE funding_cycles SET is_current = 0")
        db.execute(
            "UPDATE funding_cycles SET is_current = 1, status = 'Open' WHERE id = ?",
            (target_id,),
        )
        db.execute(
            """INSERT INTO app_settings (key, value)
               VALUES ('annual_cycles_bootstrapped_v1', ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                   updated_at = CURRENT_TIMESTAMP""",
            (f"{cycle_year}-cycle-{current_cycle_number}",),
        )
        db.commit()
        current = db.execute(
            "SELECT * FROM funding_cycles WHERE id = ?", (target_id,)
        ).fetchone()

    return current

def _travel_menu(student):
    """Menu name of the travel documents page. None when the application needs neither document."""
    current = _current_application_id(student["id"], changing=False) if student else None
    row = g.db.execute("SELECT pathway, status, document_rules FROM student_applications WHERE id=?", (current,)).fetchone() if current else None
    if not row:
        return None
    return "Passport and Visa" if pathways.has_admission(row["pathway"]) else "Passport" if _travel_required(row) else None


def _eligibility_country(student):
    """The African country chosen at registration decides which opportunities fit; earlier accounts use their profile."""
    return student["registration_country"] or student["citizenship"] or student["country"] or ""


@app.context_processor
def inject_globals():
    has_db = g.get("db") is not None
    student = current_student() if has_db else None
    unread = unread_messages = 0
    if student is not None:
        unread_messages = g.db.execute("""SELECT COUNT(*) FROM student_messages WHERE student_id=? AND sender='staff'
                                          AND read_at IS NULL""", (student["id"],)).fetchone()[0]
        unread = g.db.execute("SELECT COUNT(*) FROM notifications WHERE student_id=? AND is_read=0",
                              (student["id"],)).fetchone()[0]
    return {
        "seo_meta": lambda page=None: {"public": False} if g.get("missing_page") else seo.metadata(request, url_for, page),
        "structured_data": seo.structured_data,
        "site_verification": [(name, (os.environ.get(key) or "").strip()) for name, key in (
            ("google-site-verification", "GOOGLE_SITE_VERIFICATION"), ("msvalidate.01", "BING_SITE_VERIFICATION")) if (os.environ.get(key) or "").strip()],
        "logged_in_student": student,
        "logged_in_admin": current_admin() if has_db else None,
        "current_cycle": get_current_cycle() if has_db else None,
        "now": datetime.utcnow(),
        "app_version": APP_VERSION,
        "can": can if has_db else (lambda _p: False),
        "admin_role": admin_role() if has_db else None,
        "unread_notifications": unread,
        "unread_messages": unread_messages,
        "travel_service_url": journey.TRAVEL_SERVICE_URL,
        "format_amount": funding.format_amount,
        "cycle_info": _cycle_info() if has_db else None,
        "show_travel": _travel_menu(student),
        "phone_display": student_accounts.display_phone,
        "african_country_count": g.db.execute("SELECT COUNT(*) FROM eligible_countries WHERE is_eligible=1").fetchone()[0] if has_db else 0,
        "site_content": site_content.load(g.db) if has_db else site_content.DEFAULTS,
        "site_pictures": site_content.pictures(g.db) if has_db else {},
    }


# ---- v5 application / disbursement cycles ------------------------------------
def _ensure_standard_cycles():
    """Create the current/next standard cycle rows (never past ones) so the calendar rolls forward
    by itself each year. Existing rows - including administrator edits - are never changed."""
    created = False
    for cycle_type, year in cycles_lib.cycles_to_ensure(_nairobi_today()):
        if g.db.execute("SELECT 1 FROM application_cycles WHERE cycle_type=? AND year=?", (cycle_type, year)).fetchone():
            continue
        d = cycles_lib.default_dates(cycle_type, year)
        g.db.execute("""INSERT OR IGNORE INTO application_cycles(code, name, cycle_type, year, opens_on, closes_on,
                        disbursement_from, disbursement_to, admission_letters_from, admission_letters_to, notes)
                        VALUES(?,?,?,?,?,?,?,?,?,?, 'Created automatically from the standard two-cycle calendar.')""",
                     (cycles_lib.default_code(cycle_type, year), cycles_lib.default_name(cycle_type, year), cycle_type,
                      year, d["opens_on"], d["closes_on"], d["disbursement_from"], d["disbursement_to"],
                      d["admission_letters_from"], d["admission_letters_to"]))
        created = True
    if created:
        g.db.commit()


def _all_cycles():
    if "_asb_cycles" not in g:
        _ensure_standard_cycles()
        g._asb_cycles = g.db.execute("SELECT * FROM application_cycles ORDER BY year, cycle_type").fetchall()
    return g._asb_cycles


def _cycle_by_id(cycle_id):
    return next((c for c in _all_cycles() if c["id"] == cycle_id), None) if cycle_id else None


def _cycle_info():
    """Single source for every public cycle notice so dates stay consistent across pages."""
    today = _nairobi_today()
    all_rows = _all_cycles()
    active = cycles_lib.active_cycle(all_rows, today)
    nxt = cycles_lib.next_cycle(all_rows, today)
    return {
        "today": today, "active": active, "next": nxt,
        "cycles": cycles_lib.upcoming_cycles(all_rows, today), "year": cycles_lib.year_view(cycles_lib.upcoming_cycles(all_rows, today)),
        "fmt": cycles_lib.fmt, "application_label": cycles_lib.application_label,
        "disbursement_label": cycles_lib.disbursement_label, "letters_label": cycles_lib.letters_label,
        "type_label": cycles_lib.type_label,
    }


def _submission_cycle(student_id, pathway, application_id):
    """(cycle, exception) for a new submission now, or (None, None) when no cycle accepts it."""
    component = "funding" if pathways.has_funding(pathway) else "admission"
    cycle = cycles_lib.active_cycle(_all_cycles(), _nairobi_today(), component)
    if cycle is not None:
        return cycle, None
    exception = g.db.execute(
        """SELECT * FROM application_cycle_exceptions WHERE student_id=? AND (application_id IS NULL OR application_id=?) AND revoked_at IS NULL AND used_at IS NULL
           AND (expires_on IS NULL OR expires_on >= ?) ORDER BY id DESC LIMIT 1""",
        (student_id, application_id, _nairobi_today().isoformat())).fetchone()
    if exception is not None:
        return _cycle_by_id(exception["cycle_id"]), exception
    return None, None

def admin_role():
    admin = current_admin()
    if admin is None:
        return None
    return admin["admin_role"] if "admin_role" in admin.keys() else "Admin"


def can(permission):
    """True when the signed-in staff member's role grants ``permission``."""
    role = admin_role()
    return bool(role) and permissions.has_permission(role, permission)


def permission_required(permission):
    """Require an administrator session whose role grants ``permission``."""
    def decorator(f):
        @wraps(f)
        def wrapper(*args, **kwargs):
            if session.get("role") != "admin" or current_admin() is None:
                session.pop("user_id", None)
                session.pop("role", None)
                flash("Admin login required. Please sign in again.", "warning")
                return redirect(url_for("admin_login"))
            if not can(permission):
                abort(403)
            return f(*args, **kwargs)
        wrapper.needs_permission = permission
        return wrapper
    return decorator


_FORM_LIMITS = {"register": 40, "contact": 10, "scam": 10}  # requests per hour from one address (schools share one)


def _form_is_limited(form_name):
    """Shared hourly limit for forms that anyone can send. Uses the login throttle table; stores no address."""
    if app.testing and not app.config.get("TEST_FORM_LIMITS"):
        return False
    secret = app.config["SECRET_KEY"].encode("utf-8")
    key = form_name + ":" + hmac.new(secret, (request.remote_addr or "unknown").encode("utf-8"), hashlib.sha256).hexdigest()
    now = time.time()
    # Rows older than the 15-minute login window are cleared by the login check, so each one is dated ahead.
    count = g.db.execute("SELECT COUNT(*) FROM login_rate_limit_attempts WHERE bucket_key=? AND attempted_at>?", (key, now)).fetchone()[0]
    if count >= _FORM_LIMITS[form_name]:
        return True
    g.db.execute("INSERT INTO login_rate_limit_attempts (bucket_key, attempted_at) VALUES (?, ?)", (key, now + 3600))
    g.db.commit()
    return False


def add_admin_notification(db, message, link=None):
    db.execute("INSERT INTO admin_notifications (message, link) VALUES (?, ?)", (message[:500], link))


def audit_admin_action(db, action, target_label, reason, details=None):
    """Record an administrative action in admin_audit_log (never include full bank numbers)."""
    actor = current_user()
    db.execute(
        """INSERT INTO admin_audit_log (admin_user_id, admin_email, action, target_label, reason, details)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (session.get("user_id"), actor["email"] if actor else "unknown", action, target_label,
         (reason or "")[:2000] or action, json.dumps(details or {}, default=str)),
    )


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
        # A signed session can outlive an administrator record being revoked.
        # Re-check the database on every protected request so deleted or
        # deactivated admin identities cannot continue using a stale session.
        if session.get("role") != "admin" or current_admin() is None:
            session.pop("user_id", None)
            session.pop("role", None)
            flash("Admin login required. Please sign in again.", "warning")
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return wrapper

def add_notification(db, student_id, message):
    db.execute(
        "INSERT INTO notifications (student_id, message) VALUES (?, ?)",
        (student_id, message),
    )


def _valid_http_url(value):
    try:
        parsed = urlparse((value or "").strip())
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except Exception:
        return False


def _store_provider_upload(upload, directory, allowed_extensions, max_bytes, validate_image=False, validate_evidence=False):
    """Store a validated upload under a random server-generated filename."""
    if not upload or not upload.filename:
        return None
    original = secure_filename(upload.filename)
    extension = os.path.splitext(original)[1].lower()
    if extension not in allowed_extensions:
        raise ValueError("Unsupported file type.")
    payload = upload.read(max_bytes + 1)
    upload.stream.seek(0)
    if not payload or len(payload) > max_bytes:
        raise ValueError("The uploaded file is empty or exceeds the size limit.")
    if validate_image:
        try:
            from PIL import Image, ImageOps
            import io
            image_file = Image.open(io.BytesIO(payload))
            if image_file.format not in {"PNG", "JPEG", "WEBP"}:
                raise ValueError("Please upload a PNG, JPEG or WebP image.")
            image_file = ImageOps.exif_transpose(image_file)
            image_file.thumbnail((1600, 1600))
            if image_file.mode not in ("RGB", "RGBA"):
                image_file = image_file.convert("RGBA")
            stored_name = uuid.uuid4().hex + ".webp"
            os.makedirs(directory, exist_ok=True)
            image_file.save(os.path.join(directory, stored_name), "WEBP", quality=86, method=6)
            return stored_name
        except ImportError:
            # Pillow is a project dependency; fail closed if image decoding is unavailable.
            raise ValueError("Image processing is unavailable. Install Pillow before uploading logos.")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("The provider logo is not a valid image.") from exc
    if validate_evidence:
        if extension == ".pdf":
            if not payload.startswith(b"%PDF-"):
                raise ValueError("The partnership evidence file is not a valid PDF.")
        elif extension in {".png", ".jpg", ".jpeg"}:
            try:
                from PIL import Image
                import io
                with Image.open(io.BytesIO(payload)) as image_file:
                    if image_file.format not in {"PNG", "JPEG"}:
                        raise ValueError("The partnership evidence image format is not supported.")
                    image_file.verify()
            except ImportError as exc:
                raise ValueError("Image validation is unavailable. Install Pillow before uploading evidence.") from exc
            except ValueError:
                raise
            except Exception as exc:
                raise ValueError("The partnership evidence image is invalid.") from exc
    stored_name = uuid.uuid4().hex + extension
    os.makedirs(directory, mode=0o700, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    with open(os.path.join(directory, stored_name), "xb") as output:
        output.write(payload)
    return stored_name


# All public opportunity status calculations use the Africa/Nairobi calendar date.
def _nairobi_today():
    return datetime.now(ZoneInfo("Africa/Nairobi")).date()


# =======================================================================
# PUBLIC PAGES
# =======================================================================
PUBLIC_PARTNER_SQL = """SELECT * FROM organizations
    WHERE COALESCE(is_platform, 0) = 0 AND partner_visible = 1 ORDER BY name COLLATE NOCASE"""


def _home_numbers():
    row = g.db.execute("SELECT COUNT(*), COUNT(DISTINCT country) FROM universities WHERE is_active=1").fetchone()
    return {"universities": row[0], "countries": row[1]}


def media_url(path):
    """Address of a public picture: new uploads live in UPLOAD_ROOT/public_images, earlier ones in static/."""
    if path.startswith("media/"):
        return url_for("public_image", kind=path.split("/")[1], name=path.split("/")[-1])
    return url_for("static", filename=path)


app.jinja_env.globals["media_url"] = media_url


@app.route("/media/<any(universities, providers, opportunities, site):kind>/<name>")
def public_image(kind, name):
    """Only re-encoded WebP pictures chosen by staff for public pages. Student files are never stored here."""
    if not re.fullmatch(r"[0-9a-f]{32}\.webp", name):
        abort(404)
    return send_from_directory(os.path.join(PUBLIC_IMAGE_ROOT, kind), name, mimetype="image/webp", max_age=604800)


@app.route("/")
def index():
    current = _open_scholarships()
    featured = g.db.execute("""SELECT * FROM universities WHERE is_active=1 AND display_rank IS NOT NULL
                               ORDER BY display_rank LIMIT 8""").fetchall()
    provider_count = len(_provider_rows())
    destinations = sorted(_country_pages().values(), key=lambda c: (-c["detailed"], c["country"]))[:12]
    return render_template("index.html", numbers=_home_numbers(), scholarships=current[:3], continents=directory.CONTINENTS, destinations=destinations,
                           featured=featured, open_count=len(current), provider_count=provider_count,
                           max_kes=MAX_AMOUNT_REQUESTED, split_areas=lambda t: [x for x in (t or "").split(";") if x.strip()])

@app.route("/about")
def about():
    return render_template("about.html")

@app.route("/how-it-works")
def how_it_works():
    return render_template("how_it_works.html", placement_statuses=journey.PLACEMENT_STATUSES)


@app.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        # Honeypot field: bots commonly fill every input; discard silently.
        if request.form.get("website", "").strip():
            flash("Thank you - your message has been received.", "success")
            return redirect(url_for("contact"))

        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        category = request.form.get("category", "General Question").strip()
        subject = request.form.get("subject", "").strip()
        message = request.form.get("message", "").strip()
        allowed_categories = {
            "General Question", "Application Help", "Funding Opportunity",
            "Technical Problem", "Scam Report", "Partnership Inquiry",
        }
        email_valid = bool(re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email))
        if not name or len(name) > 120 or not email_valid or len(email) > 254:
            flash("Enter your name and a valid email address (maximum 254 characters).", "danger")
        elif category not in allowed_categories or len(subject) > 160 or not message or len(message) > 5000:
            flash("Check the enquiry category, subject (maximum 160 characters), and message (1–5,000 characters).", "danger")
        elif _form_is_limited("contact"):
            flash("You have sent several messages. Please try again in an hour.", "warning")
        else:
            g.db.execute(
                """INSERT INTO contact_messages (name, email, category, subject, message)
                   VALUES (?, ?, ?, ?, ?)""",
                (name, email, category, subject or None, message),
            )
            add_admin_notification(g.db, f"New support request: {category}.", url_for("admin_support"))
            g.db.commit()
            _staff_email("New support request", "A new support request is waiting in the administrator area (Support Requests).")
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
    return redirect(url_for("opportunities"))

@app.route("/scam-alerts", methods=["GET", "POST"])
def scam_alerts():
    if request.method == "POST":
        name, email, about, text = ((request.form.get(k) or "").strip() for k in ("reporter_name", "reporter_email", "opportunity_name", "description"))
        if not text or len(text) > 5000 or len(name) > 120 or len(email) > 254 or len(about) > 200:
            flash("Describe what happened in up to 5,000 characters.", "danger")
        elif _form_is_limited("scam"):
            flash("You have sent several reports. Please try again in an hour.", "warning")
        else:
            g.db.execute("INSERT INTO scam_reports (reporter_name, reporter_email, opportunity_name, description) VALUES (?, ?, ?, ?)",
                         (name or None, email or None, about or None, text))
            add_admin_notification(g.db, "New scam report.", url_for("admin_support", kind="scam"))
            g.db.commit()
            _staff_email("New scam report", "A new scam report is waiting in the administrator area (Support Requests).")
            flash("Thank you for the report - our team will review it.", "success")
        return redirect(url_for("scam_alerts"))
    return render_template("scam_alerts.html")


# ---------------------------------------------------------------------
# UNIVERSITY DIRECTORY - records are independent from funding providers.
# ---------------------------------------------------------------------
# Any recognised country may be used; the directory is database-driven.
UNIVERSITY_COUNTRIES = tuple(countries_lib.country_names())
UNIVERSITY_LOGO_DIR = os.path.join(PUBLIC_IMAGE_ROOT, "universities")


UNIVERSITY_PAGE_SIZE = 24
UNIVERSITY_SORTS = {"": "Featured first", "name": "Name A–Z", "country": "Country A–Z"}
# A selection from many countries, then the original directory (countries in turn), then the records with the
# most confirmed details, then by name.
_UNIVERSITY_COMPLETENESS = """COALESCE(display_rank, 999), (CASE WHEN source_number IS NOT NULL THEN 0 ELSE 1 END), COALESCE((source_number - 1) % 24, 0),
    ((admission_url IS NOT NULL) + (programmes IS NOT NULL) + (education_levels IS NOT NULL)
     + (subject_areas IS NOT NULL)) DESC, name COLLATE NOCASE, id"""


def _page_number(pages):
    """The ?page= number asked for, 1 when none (or no number) is given, None when that page does not exist."""
    asked = request.args.get("page", 1, type=int)
    return asked if 1 <= asked <= pages else None


def _missing_page():
    """404 for an address of a public list that does not exist (a page number too high, an unknown country). Never indexed."""
    g.missing_page = True
    return render_template("errors/404.html"), 404, {"X-Robots-Tag": "noindex"}


def _country_pages():
    """v27.5: countries with a page of their own: enough universities with published study details. Cached per request."""
    if "country_pages" not in g:
        rows = g.db.execute(f"""SELECT country, MAX(continent) AS continent, COUNT(*) AS total, SUM({directory.DETAILED_SQL}) AS detailed,
                                       MAX(updated_at) AS changed FROM universities WHERE is_active=1 GROUP BY country
                                HAVING SUM({directory.DETAILED_SQL}) >= ? ORDER BY country COLLATE NOCASE""",
                            (directory.COUNTRY_PAGE_MIN,)).fetchall()
        g.country_pages = {r["country"]: dict(r, slug=directory.country_slug(r["country"])) for r in rows}
    return g.country_pages


def country_link(country):
    """Where a country name links to: its own page when it has one, otherwise the directory filtered on it."""
    page = _country_pages().get(country)
    return url_for("university_country", slug=page["slug"]) if page else url_for("universities", country=country)


app.jinja_env.globals["country_link"] = country_link


def _page_window(page, pages):
    """Page numbers to show: first, last and the pages around the current one (None = a gap)."""
    wanted = sorted({1, pages, *range(max(1, page - 2), min(pages, page + 2) + 1)})
    window = []
    for n in wanted:
        if window and n - window[-1] > 1:
            window.append(None)
        window.append(n)
    return window


def _like(text):
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _university_filters(args):
    """(filters, where, params) from the query string. Unknown values are ignored."""
    f = {"q": args.get("q", "").strip()[:120], "country": args.get("country", "").strip()[:80],
         "continent": args.get("continent", "").strip(), "degree": args.get("degree", "").strip(),
         "area": args.get("area", "").strip(), "programme": args.get("programme", "").strip()[:120],
         "sort": args.get("sort", "").strip()}
    if f["continent"] not in directory.CONTINENTS:
        f["continent"] = ""
    if f["degree"] not in directory.DEGREE_LEVELS:
        f["degree"] = ""
    if f["area"] not in directory.SUBJECT_AREAS:
        f["area"] = ""
    if f["sort"] not in UNIVERSITY_SORTS:
        f["sort"] = ""
    where, params = ["is_active = 1"], []
    for word in f["q"].split()[:6]:
        where.append("(name LIKE ? ESCAPE '\\' OR location LIKE ? ESCAPE '\\' OR country LIKE ? ESCAPE '\\')")
        params += [_like(word)] * 3
    if f["country"]:
        where.append("country = ?")
        params.append(f["country"])
    if f["continent"]:
        where.append("continent = ?")
        params.append(f["continent"])
    if f["programme"]:
        where.append("programmes LIKE ? ESCAPE '\\'")
        params.append(_like(f["programme"]))
    return f, where, params


@app.route("/universities")
def universities():
    """Worldwide directory: search plus continent, country, degree, subject-area and programme filters."""
    db = g.db
    f, where, params = _university_filters(request.args)
    base_where, base_params = list(where), list(params)
    if f["degree"]:
        clause, values = directory.degree_clause(f["degree"])
        where.append(clause)
        params += values
    if f["area"]:
        where.append("('|' || subject_areas || '|') LIKE ?")
        params.append(f"%|{f['area']}|%")
    clause = " WHERE " + " AND ".join(where)
    total = db.execute("SELECT COUNT(*) FROM universities" + clause, params).fetchone()[0]
    pages = max(1, (total + UNIVERSITY_PAGE_SIZE - 1) // UNIVERSITY_PAGE_SIZE)
    page = _page_number(pages)
    if page is None:  # v27.5: a page number beyond the list is not a page
        return _missing_page()
    order = {"name": "name COLLATE NOCASE, id", "country": "country COLLATE NOCASE, name COLLATE NOCASE, id"}.get(
        f["sort"], _UNIVERSITY_COMPLETENESS)
    rows = db.execute(
        "SELECT * FROM universities" + clause + " ORDER BY " + order + " LIMIT ? OFFSET ?",
        params + [UNIVERSITY_PAGE_SIZE, (page - 1) * UNIVERSITY_PAGE_SIZE]).fetchall()
    # Universities that fit the other filters but whose degree levels / subjects are not confirmed yet.
    unconfirmed = 0
    if f["degree"] or f["area"]:
        missing = []
        if f["degree"]:
            missing.append("(education_levels IS NULL OR education_levels = '')")
        if f["area"]:
            missing.append("(subject_areas IS NULL OR subject_areas = '')")
        unconfirmed = db.execute("SELECT COUNT(*) FROM universities WHERE " + " AND ".join(
            base_where + ["(" + " OR ".join(missing) + ")"]), base_params).fetchone()[0]
    country_counts = db.execute(
        """SELECT country, continent, COUNT(*) AS n FROM universities WHERE is_active=1
           GROUP BY country ORDER BY country COLLATE NOCASE""").fetchall()
    continents = {}
    for row in country_counts:
        if row["continent"]:
            continents[row["continent"]] = continents.get(row["continent"], 0) + row["n"]
    select_slug = request.args.get("select", "")
    if select_slug in ("admission", "both"):
        selection = dict(session.get("pending_selection") or {})
        selection.update(pathway=pathways.SLUG_TO_CODE[select_slug], select=True)
        session["pending_selection"] = selection
    elif select_slug == "cancel":
        session.pop("pending_selection", None)
        select_slug = ""
    else:
        pending = session.get("pending_selection") or {}
        select_slug = pathways.PATHWAYS[pending["pathway"]]["slug"] if pending.get("select") and \
            pending.get("pathway") in ("international", "both") else ""
    link_args = {k: v for k, v in f.items() if v}
    return render_template(
        "universities.html", universities=rows, f=f, link_args=link_args, select_slug=select_slug,
        country_counts=country_counts, continents=sorted(continents.items()), degree_levels=directory.DEGREE_LEVELS,
        subject_areas=directory.SUBJECT_AREAS, sorts=UNIVERSITY_SORTS, unconfirmed=unconfirmed, total=total,
        page=page, total_pages=pages, page_window=_page_window(page, pages), split_areas=directory.split_areas,
        destinations=sorted(_country_pages().values(), key=lambda c: (-c["detailed"], c["country"])),
        country_page=_country_pages().get(f["country"]), min_details=directory.COUNTRY_PAGE_MIN)


COUNTRY_PAGE_SIZE = 48


def _pages_of(total, size):
    return max(1, (total + size - 1) // size)


def _counted(values, limit=None):
    """[(value, how many)], most frequent first, then alphabetically."""
    counts = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    ranked = sorted(counts.items(), key=lambda x: (-x[1], x[0].lower()))
    return ranked[:limit] if limit else ranked


def _open_scholarships_for(country):
    return [s for s in _open_scholarships() if (s["study_destination"] or "") == country
            or (country == "United States of America" and s["study_destination"] == "United States")]


def _fitting_sentences(*sentences, limit=160):
    """Whole sentences, in order, as long as they fit: a description is never cut in the middle of a word."""
    text = ""
    for sentence in filter(None, sentences):
        if not text or len(text) + 1 + len(sentence) <= limit:
            text = f"{text} {sentence}".strip()
    return text


def _university_facts(u, programmes, areas):
    """v27.5 "At a glance": only what is recorded for this university, each line from its own record."""
    facts = [("Location", u["location"]), ("Country", u["country"])]
    if u["institution_type"]:
        facts.append(("Type", u["institution_type"]))
    if u["founded_year"]:
        facts.append(("Founded", str(u["founded_year"])))
    if u["education_levels"]:
        facts.append(("Degree levels", ", ".join(directory.split_levels(u["education_levels"]))))
    if programmes:
        facts.append(("Programmes listed", f"{len(programmes):,}"))
    if areas:
        facts.append(("Subject areas", ", ".join(areas)))
    return facts


@app.route("/universities/countries")
def university_countries():
    """v27.5: the study destinations with a page of their own, by continent."""
    by_continent = {}
    for c in _country_pages().values():
        by_continent.setdefault(c["continent"] or "Other", []).append(c)
    others = g.db.execute("SELECT COUNT(DISTINCT country) FROM universities WHERE is_active=1").fetchone()[0] - len(_country_pages())
    return render_template("university_countries.html", by_continent=sorted(by_continent.items()), others=others,
                           continents=directory.CONTINENTS, min_details=directory.COUNTRY_PAGE_MIN)


@app.route("/universities/country/<slug>")
def university_country(slug):
    """v27.5: one country's universities, with a summary built only from the recorded data."""
    country = next((c for c in _country_pages().values() if c["slug"] == slug), None)
    if not country:
        return _missing_page()
    name = country["country"]
    pages = _pages_of(country["total"], COUNTRY_PAGE_SIZE)
    page = _page_number(pages)
    if page is None:
        return _missing_page()
    rows = g.db.execute("SELECT * FROM universities WHERE is_active=1 AND country=? ORDER BY " + _UNIVERSITY_COMPLETENESS + " LIMIT ? OFFSET ?",
                        (name, COUNTRY_PAGE_SIZE, (page - 1) * COUNTRY_PAGE_SIZE)).fetchall()
    every = g.db.execute("""SELECT location, education_levels, subject_areas, institution_type, programmes IS NOT NULL AND programmes<>'' AS listed
                            FROM universities WHERE is_active=1 AND country=?""", (name,)).fetchall()
    levels = _counted(lv for r in every for lv in {_level_name(x) for x in directory.split_levels(r["education_levels"])} if lv)
    summary = {"cities": _counted((r["location"] or "").split(",")[0].strip() for r in every if r["location"]),
               "levels": levels, "areas": _counted(a for r in every for a in directory.split_areas(r["subject_areas"])),
               "types": _counted(r["institution_type"] for r in every if r["institution_type"]),
               "with_programmes": sum(r["listed"] for r in every)}
    short = f"Universities in {name}"
    page_meta = {"name": short + " for African Students", "short": short, "crumb": name, "title": seo.fit_title(short + " for African Students", short),
                 "description": seo.shorten(f"{country['total']:,} universities in {name}, {country['detailed']:,} with published degree levels, subjects or programmes. "
                                            "Compare them and apply through Africa ScholarBridge.", 160)}
    return render_template("university_country.html", page_meta=page_meta, country=country, universities=rows, summary=summary,
                           scholarships=_open_scholarships_for(name)[:6], page=page, total_pages=pages,
                           page_window=list(range(1, pages + 1)), split_areas=directory.split_areas, select_slug="")


def _level_name(text):
    """One of the three standard levels for a recorded level, or None when it is something else."""
    low = text.lower()
    return next((level for level, patterns in directory.DEGREE_PATTERNS.items() if any(p.strip("%") in low for p in patterns)), None)


@app.route("/universities/<int:university_id>")
def university_detail(university_id):
    university = g.db.execute(
        "SELECT * FROM universities WHERE id=? AND is_active=1", (university_id,)
    ).fetchone()
    if not university:
        return render_template("errors/404.html"), 404
    programmes = [p.strip() for p in (university["programmes"] or "").splitlines() if p.strip()]
    pending = session.get("pending_selection") or {}
    select_slug = pathways.PATHWAYS[pending["pathway"]]["slug"] if pending.get("select") and \
        pending.get("pathway") in ("international", "both") else ""
    same_place = g.db.execute("""SELECT id, name, location FROM universities WHERE is_active=1 AND country=? AND id<>?
                                 ORDER BY (location=?) DESC, (source_number IS NULL), name COLLATE NOCASE LIMIT 5""",
                              (university["country"], university_id, university["location"])).fetchall()
    scholarships = _open_scholarships_for(university["country"])[:4]
    levels = university["education_levels"] or ""
    areas = directory.split_areas(university["subject_areas"])
    kind = university["institution_type"] or ""
    page_meta = {"name": university["name"], "title": seo.fit_title(f"{university['name']}, {university['country']}", university["name"]),
                 "description": _fitting_sentences(
                     f"{university['name']}: {(kind.lower() + ' university') if kind else 'university'} in {(university['location'] or '').split(',')[0]}, {university['country']}.",
                     f"Subjects include {', '.join(areas[:2])}." if areas else "", f"{len(programmes):,} programme{'s' if len(programmes) != 1 else ''} listed." if programmes else "",
                     f"Levels: {levels.replace(';', ', ')}." if levels else "", "How African students can apply.")}
    country_page = _country_pages().get(university["country"])
    if country_page:
        page_meta["parents"] = [(university["country"], url_for("university_country", slug=country_page["slug"]))]
    facts = _university_facts(university, programmes, areas)
    return render_template("university_detail.html", page_meta=page_meta, university=university, programmes=programmes, select_slug=select_slug,
                           areas=areas, same_place=same_place, facts=facts, country_page=country_page,
                           scholarships=scholarships, alternative=_alternative_option(university_id),
                           sources=[directory.SOURCE_NAMES[c] for c in (university["data_sources"] or "")
                                    if c in directory.SOURCE_NAMES])


@app.route("/universities/<int:university_id>/select", methods=["POST"])
def university_select(university_id):
    """Select This University: saves the university (and programme, when chosen) and opens the application."""
    university = g.db.execute("SELECT id, name, programmes FROM universities WHERE id=? AND is_active=1",
                              (university_id,)).fetchone()
    if not university:
        abort(404)
    slug = request.form.get("pathway") or pathways.PATHWAYS.get((session.get("pending_selection") or {}).get("pathway"), {}).get("slug")
    pathway = pathways.SLUG_TO_CODE.get(slug or "", "funding")
    student = current_student() if session.get("role") == "student" else None
    if pathway == "funding":  # no choice was made: an open university application, else a new one
        drafts = [a["pathway"] for a in _student_applications(student["id"]) if pathways.has_admission(a["pathway"]) and a["status"] == funding.STATUS_DRAFT] if student else []
        pathway = drafts[0] if drafts else "international"
    programme = " ".join((request.form.get("programme") or "").split())[:200]
    listed = [p.strip() for p in (university["programmes"] or "").splitlines() if p.strip()]
    selection = {"pathway": pathway, "university_id": university["id"], "direct": True}
    if programme and programme in listed:
        selection["programme"] = programme
    record = _application_for(student, pathway)
    if record is not None and record["status"] != funding.STATUS_DRAFT:
        session.pop("pending_selection", None)
        return _already_applied(record)
    session["pending_selection"] = selection
    if student is None:
        flash(f"{university['name']} selected. Create a free account (or log in) and your application opens straight away.", "info")
        return redirect(url_for("register"))
    return redirect(url_for("application_start"))


@app.route("/universities/<int:university_id>/apply")
def university_apply(university_id):
    """Entry point: Apply for Funding at This University."""
    university = g.db.execute("SELECT id FROM universities WHERE id=? AND is_active=1",
                              (university_id,)).fetchone()
    if not university:
        abort(404)
    selection = dict(session.get("pending_selection") or {})
    selection["university_id"] = university_id
    selection.pop("pathway", None)
    session["pending_selection"] = selection
    return redirect(url_for("apply_pathway"))


@app.route("/api/universities")
def api_universities():
    country = request.args.get("country", "").strip()
    rows = g.db.execute(
        "SELECT id, name FROM universities WHERE is_active=1 AND country=? ORDER BY name COLLATE NOCASE",
        (country,)).fetchall() if country else []
    return {"universities": [{"id": r["id"], "name": r["name"]} for r in rows]}


def _store_university_logo(upload):
    return _store_provider_upload(upload, UNIVERSITY_LOGO_DIR, PROVIDER_IMAGE_EXTENSIONS,
                                  MAX_PROVIDER_IMAGE_BYTES, validate_image=True)

UNIVERSITY_URL_FIELDS = {"official_website": "Official website", "admission_url": "Admission page",
                         "scholarship_url": "Scholarship page"}
UNIVERSITY_TEXT_LIMITS = {"name": 200, "location": 200, "description": 3000, "education_levels": 500,
                          "admission_info": 4000, "international_info": 4000, "institution_type": 80}
UNIVERSITY_EDIT_COLUMNS = ("name", "country", "location", "description", "official_website", "admission_url",
                           "scholarship_url", "programmes", "education_levels", "admission_info",
                           "international_info", "subject_areas", "institution_type", "founded_year")
MAX_PROGRAMMES_CHARS = 60000


def _university_values(form, areas):
    """(values, error) for the add/edit form and the CSV import. ``areas`` is a list of subject areas."""
    values = {}
    for field, limit in UNIVERSITY_TEXT_LIMITS.items():
        values[field] = (form.get(field) or "").strip()[:limit] or None
    values["country"] = (form.get("country") or "").strip()
    programmes = [" ".join(line.split()) for line in (form.get("programmes") or "").splitlines()]
    values["programmes"] = "\n".join(dict.fromkeys(p for p in programmes if p)) or None
    if values["programmes"] and len(values["programmes"]) > MAX_PROGRAMMES_CHARS:
        return values, "The programme list is too long."
    if not values["name"] or not values["location"] or values["country"] not in UNIVERSITY_COUNTRIES:
        return values, "Enter a university name, a supported country and a location."
    for field, label in UNIVERSITY_URL_FIELDS.items():
        values[field] = (form.get(field) or "").strip()[:500] or None
        if values[field] and not _valid_http_url(values[field]):
            return values, f"{label} must be a full web address starting with http:// or https://."
    unknown = [a for a in areas if a not in directory.SUBJECT_AREAS]
    if unknown:
        return values, "Choose subject areas from the list. Not recognised: " + ", ".join(unknown)[:200]
    values["subject_areas"] = "|".join(a for a in directory.SUBJECT_AREAS if a in areas) or None
    year = (form.get("founded_year") or "").strip()
    if year and not (year.isdigit() and 800 <= int(year) <= _nairobi_today().year):
        return values, "Enter a valid founding year, or leave it blank."
    values["founded_year"] = int(year) if year else None
    return values, None


def _find_university(name, country, exclude_id=None):
    """An existing record for the same institution, also when the name is written slightly differently."""
    key = directory.normalise_name(name)
    for row in g.db.execute("SELECT * FROM universities WHERE country=?", (country,)).fetchall():
        if row["id"] != exclude_id and directory.normalise_name(row["name"]) == key:
            return row
    return None


def _store_university_images(current=None):
    """New logo and campus picture from the form, or the ones already stored. Raises ValueError."""
    logo = _store_university_logo(request.files.get("logo"))
    image = _store_university_logo(request.files.get("image"))
    return (("media/universities/" + logo) if logo else (current["logo_path"] if current else None),
            ("media/universities/" + image) if image else (current["image_path"] if current else None))


@app.route("/admin/universities", methods=["GET", "POST"])
@permission_required("manage_content")
def admin_universities():
    db = g.db
    if request.method == "POST":
        values, error = _university_values(request.form, request.form.getlist("subject_areas"))
        if not error and _find_university(values["name"], values["country"]):
            error = "That university already exists in this country."
        if not error:
            try:
                logo_path, image_path = _store_university_images()
            except ValueError as exc:
                error = str(exc)
        if error:
            flash(error, "danger")
            return redirect(url_for("admin_universities"))
        cur = db.execute(
            f"""INSERT INTO universities({','.join(UNIVERSITY_EDIT_COLUMNS)}, logo_path, image_path, continent, is_active)
                VALUES({','.join('?' * len(UNIVERSITY_EDIT_COLUMNS))},?,?,?,1)""",
            [values[c] for c in UNIVERSITY_EDIT_COLUMNS] + [logo_path, image_path, countries_lib.continent_for(values["country"])])
        audit_admin_action(db, "university_added", values["name"], "University added", {"id": cur.lastrowid, "country": values["country"]})
        db.commit()
        flash("University added.", "success")
        return redirect(url_for("admin_universities", q=values["name"]))
    q = request.args.get("q", "").strip()[:120]
    country = request.args.get("country", "").strip()
    show = request.args.get("show", "")
    where, params = ["1=1"], []
    if q:
        where.append("(name LIKE ? ESCAPE '\\' OR location LIKE ? ESCAPE '\\')")
        params += [_like(q)] * 2
    if country in UNIVERSITY_COUNTRIES:
        where.append("country=?")
        params.append(country)
    conditions = {"no_admission": "is_active=1 AND admission_url IS NULL", "no_scholarship": "is_active=1 AND scholarship_url IS NULL",
                  "no_levels": "is_active=1 AND education_levels IS NULL", "hidden": "is_active=0"}
    if show in conditions:
        where.append(conditions[show])
    else:
        show = ""
    clause = " WHERE " + " AND ".join(where)
    matches = db.execute("SELECT COUNT(*) FROM universities" + clause, params).fetchone()[0]
    pages = max(1, (matches + 49) // 50)
    page = min(max(1, request.args.get("page", 1, type=int)), pages)
    rows = db.execute("""SELECT id, name, country, location, is_active, admission_url, scholarship_url, education_levels,
                                programmes IS NOT NULL AS has_programmes FROM universities""" + clause +
                      " ORDER BY country COLLATE NOCASE, name COLLATE NOCASE LIMIT 50 OFFSET ?", params + [(page - 1) * 50]).fetchall()
    stats = db.execute("""SELECT COUNT(*) AS total, SUM(is_active) AS active, COUNT(DISTINCT country) AS countries,
                                 SUM(admission_url IS NOT NULL) AS admission, SUM(scholarship_url IS NOT NULL) AS scholarship,
                                 SUM(education_levels IS NOT NULL) AS levels, SUM(programmes IS NOT NULL) AS programmes
                          FROM universities""").fetchone()
    return render_template("admin/universities.html", universities=rows, q=q, country=country, show=show, matches=matches,
                           countries=UNIVERSITY_COUNTRIES, stats=stats, page=page, total_pages=pages,
                           page_window=_page_window(page, pages), subject_areas=directory.SUBJECT_AREAS)


@app.route("/admin/universities/export.csv")
@permission_required("manage_content")
def admin_universities_export():
    country = request.args.get("country", "").strip()
    sql, args = "SELECT * FROM universities", []
    if country in UNIVERSITY_COUNTRIES:
        sql, args = sql + " WHERE country=?", [country]
    rows = g.db.execute(sql + " ORDER BY country, name", args).fetchall()
    return _csv_response("universities.csv", list(UNIVERSITY_EDIT_COLUMNS) + ["is_active"],
                         [[(r[c] or "").replace("\n", " | ") if c == "programmes" else r[c] for c in UNIVERSITY_EDIT_COLUMNS]
                          + [r["is_active"]] for r in rows])


@app.route("/admin/universities/import", methods=["POST"])
@permission_required("manage_content")
def admin_universities_import():
    """Add or complete many records from a CSV file. Blank cells never erase existing information, and the
    whole file is refused if any row has a problem, so an import is never half finished."""
    import csv
    import io
    upload = request.files.get("file")
    raw = upload.read(4 * 1024 * 1024 + 1) if upload and upload.filename else b""
    back = redirect(url_for("admin_universities"))
    if not raw or len(raw) > 4 * 1024 * 1024:
        flash("Choose a CSV file of up to 4 MB.", "warning")
        return back
    try:
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    except (UnicodeDecodeError, csv.Error):
        flash("The file could not be read. Save it as CSV UTF-8 and try again.", "danger")
        return back
    if not rows or not {"name", "country"} <= set(rows[0]):
        flash("The first line must contain the column names, including name and country.", "danger")
        return back
    db, added, updated, errors = g.db, 0, 0, []
    known = {}
    for u in db.execute("SELECT * FROM universities").fetchall():
        known.setdefault((u["country"], directory.normalise_name(u["name"])), u)
    for number, row in enumerate(rows, start=2):
        row = {k: (v or "").strip().lstrip("'") for k, v in row.items() if k and isinstance(v, (str, type(None)))}
        if not any(row.values()):
            continue
        row["programmes"] = row.get("programmes", "").replace("|", "\n")
        areas = [a.strip() for a in row.get("subject_areas", "").split("|") if a.strip()]
        key = (row.get("country", ""), directory.normalise_name(row.get("name", "")))
        current = known.get(key)
        if current is not None and not row.get("location"):
            row["location"] = current["location"]
        values, error = _university_values(row, areas)
        if error:
            errors.append(f"Line {number}: {error}")
            continue
        if current is not None:
            changed = {c: values[c] for c in UNIVERSITY_EDIT_COLUMNS
                       if c not in ("name", "country") and values[c] is not None and values[c] != current[c]}
            if changed:
                db.execute(f"UPDATE universities SET {', '.join(c + '=?' for c in changed)}, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                           list(changed.values()) + [current["id"]])
                updated += 1
        else:
            cur = db.execute(
                f"""INSERT INTO universities({','.join(UNIVERSITY_EDIT_COLUMNS)}, continent, is_active)
                    VALUES({','.join('?' * len(UNIVERSITY_EDIT_COLUMNS))},?,1)""",
                [values[c] for c in UNIVERSITY_EDIT_COLUMNS] + [countries_lib.continent_for(values["country"])])
            known[key] = db.execute("SELECT * FROM universities WHERE id=?", (cur.lastrowid,)).fetchone()
            added += 1
    if errors:
        db.rollback()
        flash("Nothing was imported. " + " ".join(errors[:5]) + (f" …and {len(errors) - 5} more." if len(errors) > 5 else ""), "danger")
        return back
    audit_admin_action(db, "universities_imported", "CSV import", "University CSV import", {"added": added, "updated": updated})
    db.commit()
    flash(f"Import finished: {added} added, {updated} updated.", "success")
    return back


@app.route("/admin/universities/<int:university_id>/edit", methods=["GET", "POST"])
@permission_required("manage_content")
def admin_edit_university(university_id):
    db = g.db
    university = db.execute("SELECT * FROM universities WHERE id=?", (university_id,)).fetchone()
    if not university:
        abort(404)
    if request.method == "POST":
        values, error = _university_values(request.form, request.form.getlist("subject_areas"))
        if not error and _find_university(values["name"], values["country"], exclude_id=university_id):
            error = "Another record for that university already exists in this country."
        if not error:
            try:
                logo_path, image_path = _store_university_images(university)
            except ValueError as exc:
                error = str(exc)
        if error:
            flash(error, "danger")
            return redirect(url_for("admin_edit_university", university_id=university_id))
        changed = [c for c in UNIVERSITY_EDIT_COLUMNS if values[c] != university[c]]
        db.execute(
            f"""UPDATE universities SET {', '.join(c + '=?' for c in UNIVERSITY_EDIT_COLUMNS)}, logo_path=?, image_path=?,
                continent=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
            [values[c] for c in UNIVERSITY_EDIT_COLUMNS] +
            [logo_path, image_path, countries_lib.continent_for(values["country"]), university_id])
        audit_admin_action(db, "university_updated", values["name"], "University updated", {"id": university_id, "changed": changed})
        db.commit()
        flash("University updated.", "success")
        return redirect(url_for("admin_universities", q=values["name"]))
    return render_template("admin/university_edit.html", university=university, countries=UNIVERSITY_COUNTRIES,
                           subject_areas=directory.SUBJECT_AREAS, chosen_areas=directory.split_areas(university["subject_areas"]))

@app.route("/admin/universities/<int:university_id>/toggle", methods=["POST"])
@permission_required("manage_content")
def admin_toggle_university(university_id):
    db = g.db
    row = db.execute("SELECT is_active, name FROM universities WHERE id=?", (university_id,)).fetchone()
    if not row:
        abort(404)
    db.execute("UPDATE universities SET is_active=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
               (0 if row["is_active"] else 1, university_id))
    audit_admin_action(db, "university_hidden" if row["is_active"] else "university_shown", row["name"],
                       "Listing status changed", {"id": university_id})
    db.commit()
    flash("University listing status updated.", "success")
    return redirect(url_for("admin_universities", q=row["name"]))


def _provider_list(search, page, per_page=60):
    sql = "SELECT id, name FROM organizations WHERE COALESCE(is_platform, 0) = 0"
    args = []
    if search:
        sql += " AND name LIKE ?"
        args.append(f"%{search}%")
    rows = g.db.execute(sql + " ORDER BY name COLLATE NOCASE", args).fetchall()
    pages = max(1, (len(rows) + per_page - 1) // per_page)
    page = min(max(1, page), pages)
    return rows[(page - 1) * per_page: page * per_page], page, pages


@app.route("/providers")
def providers():
    """v7: the provider list is shown on the Funding page; old links land on that list."""
    args = {k: v for k, v in (("pq", request.args.get("q", "").strip()[:120]),
                              ("ppage", request.args.get("page", ""))) if v}
    return redirect(url_for("opportunities", **args) + "#providers", code=301)


@app.route("/providers/<int:org_id>")
def provider_detail(org_id):
    """Provider profiles were removed in v6; old links go to the directory."""
    return redirect(url_for("opportunities") + "#providers", code=301)


def _apply_annual_opportunity_cycle(row, today=None):
    """Calculate status from this explicitly recorded cycle only.

    Historical dates are never rolled forward into a new year. A new cycle
    must be entered by an administrator when reliable dates are available.
    """
    today = today or _nairobi_today()
    item = dict(row)
    item["cycle_open_date"] = item.get("open_date")
    item["cycle_close_date"] = item.get("close_date")
    item["next_open_date"] = None
    item["next_close_date"] = None

    def parse_date(value):
        try:
            return datetime.strptime(value, "%Y-%m-%d").date() if value else None
        except (TypeError, ValueError):
            return None

    opens = parse_date(item.get("open_date"))
    closes = parse_date(item.get("close_date"))
    archived = bool(item.get("archived_at"))
    if archived or (closes and today >= closes):
        status = "Closed"
    elif opens and today < opens:
        status = "Upcoming"
    elif item.get("is_open") == 0:
        status = "Closed"
    else:
        status = "Open"

    days_left = (closes - today).days if closes else None
    item["days_remaining"] = days_left
    if status == "Open" and days_left is not None and 0 <= days_left <= 14:
        status = "Closing Soon"
    item["display_application_status"] = status
    item["cycle_is_open"] = 1 if status in ("Open", "Closing Soon") else 0
    # Only the currently recorded dates are shown; future cycles are not guessed.
    return item


FUNDING_CATEGORIES = (
    "Undergraduate Education Funding", "Postgraduate Education Funding", "University Tuition Support",
    "Bursary Support", "Research Funding", "Technical and Vocational Education Funding",
    "General Education Grant", "Scholarship", "Bursary", "Grant", "Fellowship",
)


@app.route("/opportunities")
@app.route("/funding", endpoint="funding")
def opportunities():
    """Education Funding (v6): the two cycles, disbursement periods and how approved funding is paid.
    Information only - no programme or provider is selected."""
    search = request.args.get("pq", "").strip()[:120]
    provider_rows, page, pages = _provider_list(search, request.args.get("ppage", 1, type=int))
    return render_template("opportunities.html", providers=provider_rows, provider_search=search,
                           provider_page=page, provider_pages=pages)


def _scholarship_rows(include_id=None):
    """Verified scholarships as students may see them: no provider web address is in these rows."""
    sql = """SELECT o.*, org.name AS org_name, org.id AS org_id, org.provider_category, org.country AS provider_country
             FROM funding_opportunities o
             JOIN funding_programs p ON p.id=o.program_id JOIN organizations org ON org.id=p.organization_id
             WHERE o.archived_at IS NULL AND o.is_demo=0 AND o.verification_status='Verified' AND o.is_open=1
               AND o.application_method=?"""
    args = [directory.EXTERNAL_METHOD]
    if include_id:
        sql += " AND o.id=?"
        args.append(include_id)
    today = _nairobi_today()
    return scholarships_lib.sort_rows([scholarships_lib.for_students(r, today) for r in g.db.execute(sql, args).fetchall()])


def _open_scholarships():
    """v25.1 (owner's decision): students are shown only scholarships that really accept applications today. Others stay
    in the staff area and appear here by themselves on the day they open."""
    return [s for s in _scholarship_rows() if s["shown_status"] == scholarships_lib.OPEN]


def _saved_ids():
    student = current_student() if session.get("role") == "student" else None
    if not student:
        return set()
    return {r[0] for r in g.db.execute("SELECT opportunity_id FROM saved_opportunities WHERE student_id=?", (student["id"],))}


def _interests(student_id):
    return {r["opportunity_id"]: dict(r) for r in g.db.execute(
        "SELECT * FROM scholarship_interests WHERE student_id=? ORDER BY updated_at DESC, id DESC", (student_id,))}


@app.route("/scholarships/all")
@app.route("/scholarships")
def scholarships():
    student = current_student() if session.get("role") == "student" else None
    args, lib = request.args, scholarships_lib

    def pick(name, allowed):
        value = args.get(name, "")
        return value if value in allowed else ""

    if args.get("saved") == "1":  # earlier address of the student's own list
        return redirect(url_for("my_scholarships"))
    nationality = args.get("country")
    if nationality is None and student is not None:
        nationality = _eligibility_country(student)
    names = countries_lib.country_names()
    f = {"country": nationality if nationality in names else "", "q": args.get("q", "").strip()[:120],
         "region": pick("region", lib.REGIONS), "level": pick("level", lib.LEVELS)}
    shown = []
    for s in _open_scholarships():
        everything = " ".join(str(s[k] or "") for k in ("title", "org_name", "description", "study_destination", "fields")).lower()
        if (f["country"] and directory.eligibility_for(s["eligible_countries"], f["country"]) == "not_listed"
                or f["region"] and f["region"] not in s["regions"] or f["level"] and not lib.level_matches(s["education_levels"], f["level"])
                or not all(w in everything for w in f["q"].lower().split())):
            continue
        shown.append(s)
    return render_template("scholarships.html", scholarships=shown, f=f, regions=lib.REGIONS, levels=lib.LEVELS,
                           provider_count=len(_provider_rows()), countries=countries_lib.african_countries(), all_countries=names,
                           active_filters=sum(1 for k in ("country", "region", "level") if f[k]))


@app.route("/scholarships/<int:opp_id>")
def scholarship_detail(opp_id):
    rows = _scholarship_rows(opp_id)
    if not rows:
        return render_template("errors/404.html"), 404
    student = current_student() if session.get("role") == "student" else None
    country = _eligibility_country(student) if student else ""
    s = rows[0]
    page_meta = {"name": s["title"], "title": seo.fit_title(s["title"]),
                 "description": f"{s['title']} from {s['org_name']}" + (f", for study in {s['study_destination']}" if s["study_destination"] else "")
                                + (f" ({s['education_levels']})" if s["education_levels"] else "") + ". See who can apply, what it covers and the documents African students need."}
    return render_template("scholarship_detail.html", page_meta=page_meta, s=rows[0], saved=opp_id in _saved_ids(), country=country,
                           interest=_interests(student["id"]).get(opp_id) if student else None,
                           common_documents=scholarships_lib.COMMON_DOCUMENTS, instructions=scholarships_lib.GENERAL_INSTRUCTIONS,
                           match=directory.eligibility_for(rows[0]["eligible_countries"], country) if country else None)


def _provider_rows():
    """Scholarship providers with the number of scholarships students can read here."""
    counts, recorded, funding_info, today = {}, {}, {}, _nairobi_today()
    for s in _scholarship_rows():
        recorded.setdefault(s["org_id"], []).append(s["education_levels"])
        if s["funding_label"] != scholarships_lib.UNCONFIRMED:
            funding_info.setdefault(s["org_id"], set()).add(s["funding_label"])
        if s["shown_status"] == scholarships_lib.OPEN:
            counts.setdefault(s["org_id"], []).append(s)
    funders = {r[0] for r in g.db.execute("""SELECT DISTINCT organization_id FROM provider_contributions
                                            WHERE status='Received' AND verification_status='Verified'""")}
    funding_open = cycles_lib.active_cycle(_all_cycles(), _nairobi_today(), "funding") is not None
    rows = []
    for r in g.db.execute("""SELECT id, name, provider_category, country, education_levels, staff_open, staff_open_on, staff_open_until, staff_open_levels
                             FROM organizations WHERE COALESCE(is_platform,0)=0 AND is_demo=0 ORDER BY name COLLATE NOCASE"""):
        listed = counts.get(r["id"], [])
        by_staff = scholarships_lib.staff_says_open(r, today)
        levels = ([s["education_levels"] for s in listed]
                  + ([r["education_levels"]] if r["education_levels"] else [])
                  + ([r["staff_open_levels"]] if by_staff else []))
        rows.append({**dict(r), "category": r["provider_category"] or "Other", "scholarships": listed,
                     "funds_us": r["id"] in funders, "by_staff": by_staff,
                     "funding_info": " and ".join(sorted(funding_info.get(r["id"], ()))).replace(" and P", " and p"),
                     "is_open": bool(listed) or by_staff or (r["id"] in funders and funding_open),
                     "levels": scholarships_lib.join_levels(levels if any(levels) else recorded.get(r["id"], [])),
                     "region": scholarships_lib.region_of_country(r["country"]) or scholarships_lib.INTERNATIONAL})
    return rows


@app.route("/scholarships/providers")
def scholarship_providers():
    lib, args = scholarships_lib, request.args
    q = args.get("q", "").strip()[:120]
    region = args.get("region") if args.get("region") in lib.REGIONS else ""
    category = args.get("category") if args.get("category") in lib.PROVIDER_CATEGORIES + ("Other",) else ""
    listed_only = args.get("listed") == "1"
    everyone = _provider_rows()
    rows = [r for r in everyone if (not region or r["region"] == region) and (not category or r["category"] == category)
            and (not listed_only or r["is_open"]) and all(w in r["name"].lower() for w in q.lower().split())]
    rows.sort(key=lambda r: (not r["is_open"], not r["funds_us"], -len(r["scholarships"]), r["name"].lower()))
    return render_template("scholarship_providers.html", providers=rows, count=len(rows), q=q, region=region, category=category, listed_only=listed_only,
                           regions=lib.REGIONS, categories=[c for c in lib.PROVIDER_CATEGORIES + ("Other",)
                                                            if any(r["category"] == c for r in everyone)])


@app.route("/scholarships/providers/<int:org_id>")
def scholarship_provider(org_id):
    row = next((r for r in _provider_rows() if r["id"] == org_id), None)
    if row is None:
        return render_template("errors/404.html"), 404
    page_meta = {"name": row["name"], "title": seo.fit_title(f"{row['name']}: Scholarships", row["name"]),
                 "description": f"Scholarships and funding from {row['name']}" + (f" ({row['country']})" if row["country"] else "") +
                                " for African students: what is open, study levels, usual documents and how to apply."}
    return render_template("scholarship_provider.html", page_meta=page_meta, provider=row, funds_us=row["funds_us"],
                           common_documents=scholarships_lib.COMMON_DOCUMENTS, instructions=scholarships_lib.GENERAL_INSTRUCTIONS)


# ---- the student's own scholarship list -------------------------------------------------------------
@app.route("/scholarships/<int:opp_id>/interest", methods=["GET", "POST"])
@login_required
def scholarship_interest(opp_id):
    """Express Interest: the student reviews the rules and keeps the scholarship in a personal list.
    Nothing is sent to the provider."""
    db, student = g.db, current_student()
    rows = _scholarship_rows(opp_id)
    if not rows:
        return render_template("errors/404.html"), 404
    current = _interests(student["id"]).get(opp_id)
    if request.method == "POST":
        if request.form.get("understood") != "yes":
            flash("Please confirm that this is not an application to the provider.", "warning")
            return redirect(url_for("scholarship_interest", opp_id=opp_id))
        note = (request.form.get("note") or "").strip()[:500] or None
        db.execute("""INSERT INTO scholarship_interests(student_id, opportunity_id, note) VALUES(?,?,?)
                      ON CONFLICT(student_id, opportunity_id) DO UPDATE SET note=excluded.note, updated_at=CURRENT_TIMESTAMP""",
                   (student["id"], opp_id, note))
        db.execute("INSERT OR IGNORE INTO saved_opportunities(student_id, opportunity_id) VALUES(?,?)", (student["id"], opp_id))
        db.commit()
        flash("Your interest is saved in My Scholarships. No application was sent to the provider.", "success")
        return redirect(url_for("my_scholarships"))
    country = _eligibility_country(student)
    profile = _student_profile(student)
    return render_template("scholarship_interest.html", s=rows[0], interest=current, country=country,
                           match=directory.eligibility_for(rows[0]["eligible_countries"], country) if country else None,
                           education=profile.get("Education Level"), common_documents=scholarships_lib.COMMON_DOCUMENTS)


def _my_scholarships(student_id):
    """Saved scholarships and interests, newest first. One that is no longer listed stays visible by name."""
    interests = _interests(student_id)
    saved = [r[0] for r in g.db.execute("SELECT opportunity_id FROM saved_opportunities WHERE student_id=? ORDER BY id DESC", (student_id,))]
    listed = {s["id"]: s for s in _scholarship_rows()}
    items = []
    for opp_id in list(interests) + [i for i in saved if i not in interests]:
        s = listed.get(opp_id)
        if s is None:
            row = g.db.execute("""SELECT o.title, org.name AS org_name FROM funding_opportunities o JOIN funding_programs p ON p.id=o.program_id
                                  JOIN organizations org ON org.id=p.organization_id WHERE o.id=?""", (opp_id,)).fetchone()
            s = {"id": opp_id, "title": scholarships_lib.without_links(row["title"]), "org_name": row["org_name"], "shown_status": None}
        items.append({"s": s, "interest": interests.get(opp_id)})
    return items


@app.route("/my-scholarships")
@login_required
def my_scholarships():
    return render_template("my_scholarships.html", items=_my_scholarships(current_student()["id"]),
                           statuses=scholarships_lib.INTEREST_STATUSES)


@app.route("/my-scholarships/<int:opp_id>", methods=["POST"])
@login_required
def my_scholarship_update(opp_id):
    db, student = g.db, current_student()
    if request.form.get("action") == "remove":
        db.execute("DELETE FROM scholarship_interests WHERE student_id=? AND opportunity_id=?", (student["id"], opp_id))
        db.execute("DELETE FROM saved_opportunities WHERE student_id=? AND opportunity_id=?", (student["id"], opp_id))
        db.commit()
        flash("Removed from My Scholarships.", "info")
        return redirect(url_for("my_scholarships"))
    status = request.form.get("status")
    if status not in scholarships_lib.INTEREST_STATUSES:
        abort(400)
    changed = db.execute("""UPDATE scholarship_interests SET status=?, note=?, updated_at=CURRENT_TIMESTAMP
                            WHERE student_id=? AND opportunity_id=?""",
                         (status, (request.form.get("note") or "").strip()[:500] or None, student["id"], opp_id)).rowcount
    db.commit()
    if not changed:
        abort(404)
    flash("Your own record is updated.", "success")
    return redirect(url_for("my_scholarships"))


@app.route("/opportunities/<int:opp_id>")
def opportunity_detail(opp_id):
    opp = g.db.execute(
        """SELECT o.*, org.name AS org_name, org.id AS org_id, COALESCE(org.is_platform,0) AS org_is_platform
           FROM funding_opportunities o JOIN funding_programs p ON p.id=o.program_id
           JOIN organizations org ON org.id=p.organization_id
           WHERE o.id = ? AND o.archived_at IS NULL""", (opp_id,)).fetchone()
    if not opp:
        return render_template("errors/404.html"), 404
    if opp["application_method"] == directory.EXTERNAL_METHOD and _scholarship_rows(opp_id):
        return redirect(url_for("scholarship_detail", opp_id=opp_id))
    opp = _apply_annual_opportunity_cycle(opp)
    return render_template("opportunity_detail.html", opp=opp, days_left=opp.get("days_remaining"))


@app.route("/opportunities/<int:opp_id>/apply")
def opportunity_apply(opp_id):
    """Entry point: Apply for Funding from a funding programme (central application)."""
    opp = g.db.execute("SELECT id FROM funding_opportunities WHERE id=? AND archived_at IS NULL",
                       (opp_id,)).fetchone()
    if not opp:
        abort(404)
    # v5: programmes and providers are informational; nothing is preselected.
    return redirect(url_for("apply_education_funding"))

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
        if db.execute("SELECT 1 FROM scholarship_interests WHERE student_id=? AND opportunity_id=?", (student["id"], opp_id)).fetchone():
            flash("You expressed interest in this scholarship. You can remove it in My Scholarships.", "info")
            return redirect(url_for("my_scholarships"))
        db.execute("DELETE FROM saved_opportunities WHERE id = ?", (existing["id"],))
        db.commit()
        flash("Removed from your saved opportunities.", "info")
    else:
        opp = db.execute("SELECT id FROM funding_opportunities WHERE id = ? AND archived_at IS NULL", (opp_id,)).fetchone()
        if not opp:
            return render_template("errors/404.html"), 404
        db.execute(
            "INSERT INTO saved_opportunities (student_id, opportunity_id) VALUES (?, ?)",
            (student["id"], opp_id),
        )
        db.commit()
        flash("Saved for later.", "success")
    return _safe_local_redirect(request.referrer, "opportunities")

# =======================================================================
# AUTHENTICATION
# =======================================================================


def _student_post_login_redirect():
    if session.get("pending_selection"):
        return redirect(url_for("application_start"))
    return redirect(url_for("my_dashboard"))


def _start_student_session(user_id):
    pending = session.get("pending_selection")
    session.clear()
    session["user_id"] = user_id
    session["role"] = "student"
    session["pw"] = _password_fingerprint(g.db.execute("SELECT password_hash FROM users WHERE id=?", (user_id,)).fetchone()[0])
    session.permanent = True
    if pending:
        session["pending_selection"] = pending


@app.route("/register", methods=["GET", "POST"])
def register():
    """Student registration: names, African country, phone, email and password. The account opens straight away."""
    db = g.db
    countries = student_accounts.country_choices(db)
    if request.method == "GET":
        return render_template("register.html", countries=countries, form_data={}, errors={})
    if _form_is_limited("register"):
        flash("Too many accounts were created from this connection. Please try again in an hour.", "warning")
        return render_template("register.html", countries=countries, form_data={}, errors={}), 429
    form = request.form
    first, middle, last = (student_accounts.clean_name(form.get(k)) for k in ("first_name", "middle_name", "last_name"))
    email = (form.get("email") or "").strip().lower()
    country = (form.get("country") or "").strip()
    password = form.get("password") or ""
    chosen = next((c for c in countries if c["name"] == country), None)
    errors = {"first_name": student_accounts.name_error(first, "first name"),
              "middle_name": student_accounts.name_error(middle, "middle name", required=False),
              "last_name": student_accounts.name_error(last, "last name")}
    phone = None
    if chosen is None:
        errors["country"] = "Select your country from the list."
    else:
        phone, errors["phone"] = student_accounts.parse_phone(form.get("phone"), country)
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
        errors["email"] = "Enter a valid email address, for example name@example.com."
    elif db.execute("SELECT 1 FROM users WHERE lower(email)=? AND role='student'", (email,)).fetchone():
        errors["email"] = "A student account with this email already exists. Please log in instead."
    errors["password"] = student_accounts.password_error(password, email)
    if not errors["password"] and password != (form.get("confirm_password") or ""):
        errors["confirm_password"] = "The two passwords are not the same."
    errors = {k: v for k, v in errors.items() if v}
    if not errors:
        try:
            user_id = db.execute("INSERT INTO users (email, password_hash, role) VALUES (?, ?, 'student')",
                                 (email, generate_password_hash(password))).lastrowid
        except sqlite3.IntegrityError:  # the same address was registered a moment ago
            db.rollback()
            errors["email"] = "A student account with this email already exists. Please log in instead."
    if errors:
        return render_template("register.html", form_data=form, countries=countries, errors=errors), 400
    student_id = db.execute(
        """INSERT INTO students (user_id, full_name, first_name, middle_name, last_name, country, registration_country,
                                 country_iso, calling_code, phone) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (user_id, " ".join(x for x in (first, middle, last) if x), first, middle or None, last, country, country,
         chosen["iso"], chosen["code"], phone)).lastrowid
    add_notification(db, student_id, "Welcome to Africa ScholarBridge! Your account was created successfully.")
    add_admin_notification(db, "New student registration.", url_for("admin_accounts"))
    welcome_email.prepare(db, student_id)
    db.commit()
    _start_student_session(user_id)
    _send_welcome_email(student_id)  # after the account is saved: an email problem can never undo or repeat it
    flash("Welcome to Africa ScholarBridge! Your account has been created.", "success")
    # v15.1: a new account always opens the applicant dashboard first. A university chosen before
    # registering is kept there, with a button to start that application.
    return redirect(url_for("my_dashboard", welcome=1))


_NO_ACCOUNT_HASH = generate_password_hash(secrets.token_hex(16))


def _password_matches(user, password):
    """The same work is done for unknown addresses, so response time does not show which accounts exist."""
    return check_password_hash(user["password_hash"] if user else _NO_ACCOUNT_HASH, password) and user is not None


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        db = g.db
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        if _login_is_limited(email):
            flash("Too many login attempts. Please wait 15 minutes and try again.", "warning")
            return redirect(url_for("login")), 429
        user = db.execute("SELECT * FROM users WHERE email = ? AND role = 'student'", (email,)).fetchone()
        if _password_matches(user, password):
            _start_student_session(user["id"])
            flash("Logged in successfully.", "success")
            return _student_post_login_redirect()
        _record_login_failure(email)
        flash("That email address and password do not match our records. Please check them and try again, or reset your password.", "danger")
        return redirect(url_for("login"))
    return render_template("login.html")


# ---------------------------------------------------------------------
# Password reset (stateless signed token; invalid once the password changes)
# ---------------------------------------------------------------------
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired  # noqa: E402

PASSWORD_RESET_MAX_AGE = 60 * 60


def _reset_serializer():
    return URLSafeTimedSerializer(app.config["SECRET_KEY"], salt="asb-password-reset")


def _password_fingerprint(password_hash):
    return hashlib.sha256(password_hash.encode("utf-8")).hexdigest()[:16]


def make_password_reset_token(user):
    return _reset_serializer().dumps({"uid": user["id"], "fp": _password_fingerprint(user["password_hash"])})


def _user_from_reset_token(token):
    try:
        data = _reset_serializer().loads(token, max_age=PASSWORD_RESET_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    user = g.db.execute("SELECT * FROM users WHERE id=? AND role='student'", (data.get("uid"),)).fetchone()
    if not user or not hmac.compare_digest(_password_fingerprint(user["password_hash"]), str(data.get("fp", ""))):
        return None
    return user


@app.route("/verify-email/<token>")
def verify_email(token):
    """v18: email verification was removed. Links in earlier emails lead to the dashboard."""
    return redirect(url_for("my_dashboard"))


@app.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        if _login_is_limited(email):
            flash("Too many requests. Please wait 15 minutes and try again.", "warning")
            return redirect(url_for("forgot_password")), 429
        _record_login_failure(email)  # counts towards throttling; never reveals whether the email exists
        user = g.db.execute("SELECT * FROM users WHERE lower(email)=? AND role='student'", (email,)).fetchone()
        if user:
            path = url_for("reset_password", token=make_password_reset_token(user))
            link = (seo.site_url() if _production() else request.host_url.rstrip("/")) + path  # never from the request in production
            sent, error = email_lib.send_email(
                user["email"], "Reset your Africa ScholarBridge password",
                "Use this link within one hour to choose a new password:\n\n" + link +
                "\n\nIf you did not request this, you can ignore this message.")
            if not sent and os.environ.get("APP_ENV", "development").lower() != "production":
                app.logger.warning("Email is not configured; development password reset link: %s", link)
        flash("If an account exists for that email address, a password reset link has been sent.", "info")
        return redirect(url_for("login"))
    return render_template("forgot_password.html")


@app.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    user = _user_from_reset_token(token)
    if not user:
        flash("This password reset link is invalid or has expired. Request a new one.", "warning")
        return redirect(url_for("forgot_password"))
    if request.method == "POST":
        password = request.form.get("password") or ""
        problem = student_accounts.password_error(password, user["email"])
        if problem:
            flash(problem, "danger")
        elif password != (request.form.get("confirm_password") or ""):
            flash("Passwords do not match.", "danger")
        else:
            g.db.execute("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(password), user["id"]))
            g.db.commit()
            session.clear()
            flash("Your password has been changed. Please log in.", "success")
            return redirect(url_for("login"))
    return render_template("reset_password.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        db = g.db
        email = (request.form.get("email") or "").strip().lower()
        password = request.form.get("password") or ""
        if _login_is_limited(email):
            flash("Too many login attempts. Please wait 15 minutes and try again.", "warning")
            return redirect(url_for("admin_login")), 429
        user = db.execute("SELECT * FROM users WHERE email = ? AND role = 'admin'", (email,)).fetchone()
        if _password_matches(user, password) and current_admin_for(user["id"]):
            session.clear()
            if admin_mfa.is_on(db, user["id"]):  # the password alone opens nothing
                session["two_step_for"] = {"user": user["id"], "at": int(time.time()), "pw": _password_fingerprint(user["password_hash"])}
                return redirect(url_for("admin_login_code"))
            _start_admin_session(user)
            flash("Welcome back, admin.", "success")
            return redirect(url_for("admin_dashboard"))
        _record_login_failure(email)
        flash("Invalid admin credentials.", "danger")
        return redirect(url_for("admin_login"))
    return render_template("admin_login.html")


def _start_admin_session(user, two_step=False):
    session.clear()
    session["user_id"] = user["id"]
    session["role"] = "admin"
    session["pw"] = _password_fingerprint(user["password_hash"])
    session["two_step"] = two_step
    session.permanent = True


TWO_STEP_SECONDS = 5 * 60


@app.route("/admin/backups", methods=["GET", "POST"])
@permission_required("manage_team")
def admin_backups():
    """Super Admin: what is backed up, make one now, check one, and download one to keep somewhere else."""
    import backup_crypto
    import backup_data
    db, folder = g.db, backup_data.default_dir()
    rows = backup_data.listing(folder)
    if request.method == "POST":
        action, name = request.form.get("action"), request.form.get("name", "")
        chosen = next((r for r in rows if r[0] == name), None)  # only names from the list, never a path from the form
        if action == "create":
            path, error = backup_data.make_one(app.logger, max(backup_data.auto_keep(), 3))
            audit_admin_action(db, "backup_created", "Backups", os.path.basename(path) if path else error)
            db.commit()
            flash("The backup is made and checked. Download it and keep it somewhere else." if path else error, "success" if path else "danger")
        elif action == "verify" and chosen:
            try:
                found = backup_data.verify(os.path.join(folder, chosen[0]))
                flash(f"The backup is sound: {sum(found['rows'].values())} records and {sum(1 for n in found['files'] if n.startswith('uploads/'))} uploaded files were compared.", "success")
            except Exception as exc:
                app.logger.error("Backup check failed: %s", type(exc).__name__)
                flash("This backup did not pass its check. " + (str(exc) if isinstance(exc, RuntimeError) else ""), "danger")
        elif action == "download" and chosen:
            bucket = "backup:" + current_user()["email"]
            if not chosen[3]:
                flash("This older backup is not encrypted, so it is not sent through the browser. Make a new one.", "warning")
            elif _login_is_limited(bucket):
                flash("Too many attempts. Please wait 15 minutes and try again.", "warning")
            elif not check_password_hash(current_user()["password_hash"], request.form.get("current_password") or ""):
                _record_login_failure(bucket)
                flash("Your current password is incorrect.", "danger")
            else:
                from flask import send_file
                audit_admin_action(db, "backup_downloaded", "Backups", chosen[0])
                db.commit()
                response = send_file(os.path.join(folder, chosen[0]), mimetype="application/octet-stream", as_attachment=True, download_name=chosen[0])
                response.headers["Cache-Control"] = "private, no-store"
                return response
        return redirect(url_for("admin_backups"))
    try:
        key, source = backup_crypto.load_key()
        key = backup_crypto.fingerprint(key)
    except (backup_crypto.BackupKeyError, OSError) as exc:
        key, source = None, str(exc)
    return render_template("admin/backups.html", rows=[(*r[:2], datetime.fromtimestamp(r[2], timezone.utc).strftime("%Y-%m-%d %H:%M"), r[3]) for r in rows], key=key, source=source,
                           own_key=source == backup_crypto.OWN_KEY, daily=os.environ.get("AUTO_BACKUP") == "1", late=backup_data.backup_is_due(folder, hours=36),
                           last_download=db.execute("SELECT created_at FROM admin_audit_log WHERE action='backup_downloaded' ORDER BY id DESC LIMIT 1").fetchone())


@app.route("/admin/login/code", methods=["GET", "POST"])
def admin_login_code():
    """The second step: a code from the authenticator app, or one of the recovery codes."""
    waiting, db = session.get("two_step_for") or {}, g.db
    user = db.execute("SELECT * FROM users WHERE id=? AND role='admin'", (waiting.get("user"),)).fetchone()
    if not user or time.time() - waiting.get("at", 0) > TWO_STEP_SECONDS or not current_admin_for(user["id"]) \
            or not hmac.compare_digest(waiting.get("pw", ""), _password_fingerprint(user["password_hash"])):
        session.pop("two_step_for", None)
        flash("Please log in again.", "info")
        return redirect(url_for("admin_login"))
    if request.method == "POST":
        bucket = "two-step:" + user["email"]
        if _login_is_limited(bucket):
            session.pop("two_step_for", None)
            flash("Too many attempts. Please wait 15 minutes and try again.", "warning")
            return redirect(url_for("admin_login")), 429
        how = admin_mfa.check(db, user["id"], request.form.get("code"))
        if how:
            db.commit()
            _start_admin_session(user, two_step=True)
            if how == "recovery":
                left = admin_mfa.recovery_left(db, user["id"])
                audit_admin_action(db, "recovery_code_used", user["email"], f"{left} left")
                db.commit()
                flash(f"You used a recovery code. {left} left. Make new ones under My account if your phone is lost.", "warning")
            else:
                flash("Welcome back, admin.", "success")
            return redirect(url_for("admin_dashboard"))
        db.rollback()
        _record_login_failure(bucket)
        flash("That code is not right, or it was already used. Wait for the next one and try again.", "danger")
        return redirect(url_for("admin_login_code"))
    return render_template("admin_login_code.html")


def _two_step_required():
    return os.environ.get("ADMIN_MFA_REQUIRED", "").strip().lower() in ("1", "true", "yes", "on")


@app.before_request
def ask_for_two_step_set_up():
    """ADMIN_MFA_REQUIRED=1: staff without two-step login can open only the page that sets it up."""
    if (request.path + "/").startswith("/admin/") and request.endpoint not in ("admin_login", "admin_login_code", "admin_logout", "admin_two_step", "admin_my_account") \
            and _two_step_required() and session.get("role") == "admin" and current_admin() is not None and not admin_mfa.is_on(g.db, session["user_id"]):
        flash("Set up two-step login first. It protects the students' private records.", "warning")
        return redirect(url_for("admin_two_step"))


@app.route("/admin/two-step-login", methods=["GET", "POST"])
@admin_required
def admin_two_step():
    """Every staff member: set up two-step login, make new recovery codes, or switch it off with the password."""
    db, user = g.db, current_user()
    on = admin_mfa.is_on(db, user["id"])
    if request.method == "POST":
        action, codes = request.form.get("action"), None
        bucket = "two-step:" + user["email"]
        if _login_is_limited(bucket):
            flash("Too many attempts. Please wait 15 minutes and try again.", "warning")
            return redirect(url_for("admin_two_step"))
        if action == "confirm" and not on:
            if admin_mfa.check(db, user["id"], request.form.get("code"), confirm=True):
                codes = admin_mfa.new_recovery_codes(db, user["id"])
                audit_admin_action(db, "two_step_login_on", user["email"], "Two-step login switched on")
                session["two_step"] = True
            else:
                db.rollback()
                _record_login_failure(bucket)
                flash("That code is not right. Check that the time on your phone is set automatically, then enter the code shown now.", "danger")
        elif on and not check_password_hash(user["password_hash"], request.form.get("current_password") or ""):
            _record_login_failure(bucket)
            flash("Your current password is incorrect.", "danger")
        elif on and action == "codes":
            codes = admin_mfa.new_recovery_codes(db, user["id"])
            audit_admin_action(db, "recovery_codes_renewed", user["email"], "New recovery codes")
        elif on and action == "off":
            if _two_step_required():
                flash("Two-step login is compulsory on this site. A Super Admin can reset it if you change your phone.", "warning")
            else:
                admin_mfa.switch_off(db, user["id"])
                audit_admin_action(db, "two_step_login_off", user["email"], "Two-step login switched off")
                flash("Two-step login is switched off.", "info")
        db.commit()
        if codes:
            return render_template("admin/two_step.html", on=True, codes=codes, left=len(codes), required=_two_step_required())
        return redirect(url_for("admin_two_step"))
    secret = None if on else admin_mfa.begin(db, user["id"])
    db.commit()
    return render_template("admin/two_step.html", on=on, codes=None, left=admin_mfa.recovery_left(db, user["id"]), secret=secret, required=_two_step_required(),
                           qr=admin_mfa.qr_svg(admin_mfa.app_link(secret, user["email"])) if secret else None)


def current_admin_for(user_id):
    return g.db.execute("SELECT id FROM admins WHERE user_id = ? AND COALESCE(is_active, 1) = 1", (user_id,)).fetchone()


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout():
    session.clear()
    flash("Admin logged out.", "success")
    return redirect(url_for("admin_login"))


@app.route("/notifications")
@login_required
def notifications_page():
    student = current_student()
    rows = g.db.execute("SELECT * FROM notifications WHERE student_id=? ORDER BY id DESC LIMIT 200",
                        (student["id"],)).fetchall()
    return render_template("notifications.html", notifications=rows)


@app.route("/notifications/mark-all-read", methods=["POST"])
@login_required
def notifications_mark_all_read():
    student = current_student()
    g.db.execute("UPDATE notifications SET is_read=1 WHERE student_id=?", (student["id"],))
    g.db.commit()
    return redirect(url_for("notifications_page"))


@app.route("/help")
def help_page():
    return redirect(url_for("guides"))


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
    return _safe_local_redirect(request.referrer, "dashboard")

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
    """v27.2: what needs attention, which applications to open, what is finished. Only this person's work is shown.
    With ?part=live only the changing part is returned; the page asks for it every minute (static/js/app.js)."""
    db = g.db
    count = lambda sql, *a: db.execute(sql, a).fetchone()[0]
    money_by_currency = lambda rows: [(r[0] or "KES", r[1] or 0) for r in rows if r[1]]
    awaiting_review = count("""SELECT COUNT(*) FROM student_applications WHERE status IN ('Submitted','Under Review')
                               AND COALESCE(verification_status,'Not Started') <> 'Verified'""")
    approved = db.execute("""SELECT COALESCE(funding_currency,'KES'), SUM(funding_approved_cents) FROM student_applications
                             WHERE funding_status IN ('Approved','Disbursement Pending','Disbursed') AND funding_approved_cents IS NOT NULL
                             GROUP BY 1""").fetchall()
    available = {}
    for pool in db.execute("SELECT id, currency FROM funding_pools").fetchall():
        available[pool["currency"]] = available.get(pool["currency"], 0) + funding.pool_balance(db, pool["id"])["available"]
    awaiting_payment = count(_AWAITING_PAYMENT_SQL)
    admissions_waiting = count("""SELECT COUNT(*) FROM student_applications WHERE pathway IN ('international','both')
                                  AND status NOT IN ('Draft','Withdrawn') AND admission_status IN ('Submitted','Under Review')""")
    docs_waiting = count(f"""SELECT COUNT(*) FROM application_documents d JOIN student_applications a ON a.id=d.application_id
                              WHERE d.status='Pending Review' AND a.status NOT IN {_CLOSED_FOR_REVIEW}""")
    today = _nairobi_today()
    figures = [
        ("Registered students", count("SELECT COUNT(*) FROM students"), url_for("admin_accounts") if can("manage_accounts") else None),
        ("Education Funding applications", count("SELECT COUNT(*) FROM student_applications WHERE status<>'Draft' AND pathway='funding'"), url_for("admin_applications", pathway="funding")),
        ("University applications", count("SELECT COUNT(*) FROM student_applications WHERE status<>'Draft' AND pathway='international'"), url_for("admin_applications", pathway="international")),
        ("Combined applications", count("SELECT COUNT(*) FROM student_applications WHERE status<>'Draft' AND pathway='both'"), url_for("admin_applications", pathway="both")),
        ("Approved funding applications", count("SELECT COUNT(*) FROM student_applications WHERE funding_status IN ('Approved','Disbursement Pending','Disbursed')"), url_for("admin_applications", funding="Approved")),
        ("Pending university decisions", count("SELECT COUNT(*) FROM student_applications WHERE admission_status IN ('Submitted to University','University Decision Pending')"), url_for("admin_admission_decisions")),
        ("Completed disbursements", count("SELECT COUNT(*) FROM application_disbursements WHERE status='Disbursed'"), url_for("admin_funding_disbursements") if can("manage_funding") else None),
        ("Open scholarships", len(_open_scholarships()), url_for("admin_opportunities", show="OPEN") if can("manage_content") else None),
    ]
    weeks = []
    for n in range(7, -1, -1):
        start = today - timedelta(days=today.weekday() + 7 * n)
        weeks.append((start, count("SELECT COUNT(*) FROM student_applications WHERE submitted_at>=? AND submitted_at<?",
                                   start.isoformat(), (start + timedelta(days=7)).isoformat())))
    cards = [c for c in [
        ("Total Applications", count("SELECT COUNT(*) FROM student_applications WHERE status <> 'Draft'"), None,
         url_for("admin_applications") if can("view_applications") else None),
        ("Applications Awaiting Review", awaiting_review, None,
         url_for("admin_applications", status="awaiting_review") if can("view_applications") else None),
        ("Documents Awaiting Review", docs_waiting, None,
         url_for("admin_review_queues") if can("review_applications") else None),
        ("Funding Available", None, [(c, v) for c, v in sorted(available.items()) if v],
         url_for("admin_allocate_funding") if can("manage_funding") else None),
        ("Funding Awaiting Disbursement", awaiting_payment, None,
         url_for("admin_funding_disbursements", show="awaiting") if can("manage_funding") else None),
        ("University Admissions Awaiting Review", admissions_waiting, None,
         url_for("admin_admissions", status="awaiting") if can("view_applications") else None),
    ] if can("manage_funding") or not c[0].startswith("Funding")]  # v27.2: money is shown only to roles that work with it
    tasks = []
    def task(perm, n, text, link, action="View", since=None):
        if n and (perm is None or can(perm)):
            days = work_steps.days_since(since)
            tasks.append({"count": n, "text": text, "link": link, "action": action, "days": days, "overdue": days > work_steps.OVERDUE_DAYS})
    oldest = lambda sql: db.execute(sql).fetchone()[0]
    queue_tasks = {"personal": "applicants' personal information to verify", "id_front": "National ID front sides to review",
                   "id_back": "National ID back sides to review", "documents": "other documents to review",
                   "funding": "funding applications to decide", "admission": "university admission applications to review"}
    for key, text in queue_tasks.items():
        items = _queue_items(key) if can(REVIEW_QUEUES[key]["perm"]) else []
        task(REVIEW_QUEUES[key]["perm"], len(items), text, url_for("admin_review_queue", queue=key, start=1),
             "Start review", items[0]["submitted"] if items else None)
    task("manage_funding", count("""SELECT COUNT(*) FROM provider_contributions WHERE status='Received'
                                    AND verification_status='Unverified'"""),
         "provider contributions to verify", url_for("admin_contributions"), "Review")
    task("manage_funding", count("SELECT COUNT(*) FROM allocation_batches WHERE status='Prepared'"),
         "funding allocations awaiting confirmation", url_for("admin_allocate_funding"), "Review")
    waiting_funds = count("""SELECT COUNT(*) FROM student_applications a WHERE a.funding_status='Approved'
                             AND a.funding_approved_cents > (SELECT COALESCE(SUM(f.amount_cents),0) FROM funding_allocations f
                                                             WHERE f.application_id=a.id AND f.status='Allocated')""")
    if available and any(available.values()):
        task("manage_funding", waiting_funds, "approved students waiting for funds (money is available)",
             url_for("admin_allocate_funding"), "Allocate")
    task("view_bank_details", count("""SELECT COUNT(*) FROM student_bank_details b JOIN student_applications a
                                       ON a.id=b.student_application_id WHERE a.status <> 'Draft' AND b.review_status <> 'Verified'
                                       AND a.funding_status IN ('Approved','Disbursement Pending')"""),
         "bank / mobile money details to verify", url_for("admin_bank_verification"))
    task("manage_funding", count("""SELECT COUNT(*) FROM application_disbursements WHERE status='Disbursement Pending'
                                    AND approved_by_user_id IS NULL"""),
         "payments awaiting second approval", url_for("admin_funding_disbursements", show="awaiting"))
    task("manage_funding", count("""SELECT COUNT(*) FROM application_disbursements WHERE status='Disbursement Pending'
                                    AND approved_by_user_id IS NOT NULL"""),
         "approved payments to record as paid", url_for("admin_funding_disbursements", show="awaiting"), "Record Payment")
    # v27.2: these three are offered only to roles that can do them.
    task("manage_admissions", count("""SELECT COUNT(*) FROM student_applications WHERE pathway IN ('international','both')
                                       AND admission_status IN ('Submitted to University','University Decision Pending')"""),
         "university decisions pending", url_for("admin_admission_decisions"), "Review")
    task("issue_admission_documents", count("SELECT COUNT(*) FROM admission_documents WHERE status='Draft'"),
         "admission documents awaiting issue", url_for("admin_admission_documents", status="Draft"), "Review")
    task("manage_admissions", count("SELECT COUNT(*) FROM student_applications WHERE admission_status='Preparing University Application'"),
         "applications to send to universities", url_for("admin_admissions", status="Preparing University Application", show="all"), "Open")
    task("message_students", count("SELECT COUNT(DISTINCT student_id) FROM student_messages WHERE sender='student' AND read_at IS NULL"),
         "students with unread messages", url_for("admin_messages"), "Read",
         oldest("SELECT MIN(created_at) FROM student_messages WHERE sender='student' AND read_at IS NULL"))
    task("message_students", _support_waiting(db, "contact"), "support requests to answer", url_for("admin_support"), "Open")
    task("message_students", _support_waiting(db, "scam"), "scam reports to check", url_for("admin_support", kind="scam"), "Open")
    tasks.sort(key=lambda t: (not t["overdue"], -t["days"] if t["overdue"] else 0))  # overdue first, then the usual order
    unread_rows = _visible_notifications()
    notifications, unread = unread_rows[:5], len(unread_rows)
    cycle = cycles_lib.active_cycle(_all_cycles(), _nairobi_today())
    mine = work_steps.allowed(can)
    to_open, to_open_total = _applications_to_open(mine)
    standing = dict(db.execute(f"SELECT step, COUNT(*) FROM (SELECT {work_steps.NEXT_SQL} AS step FROM student_applications a) GROUP BY step").fetchall())
    group = lambda g_: sum(standing.get(k, 0) for k in work_steps.keys(g_))
    live = request.args.get("part") == "live"
    page = render_template("admin/_dashboard_live.html" if live else "admin/dashboard.html", cards=cards, figures=figures, weeks=weeks, busiest=max(n for _w, n in weeks), tasks=tasks, notifications=notifications, unread=unread,
                           active_cycle=cycle, next_cycle=cycles_lib.next_cycle(_all_cycles(), _nairobi_today()),
                           fmt=cycles_lib.fmt, to_open=to_open, to_open_total=to_open_total, steps=work_steps.STEPS, waited=work_steps.waited,
                           overdue_days=work_steps.OVERDUE_DAYS, standing=[
                               ("Needs action by staff", group(work_steps.ACTION), "action"), ("Waiting for others", group(work_steps.WAITING), "waiting"),
                               ("Completed", group(work_steps.FINISHED), "finished")],
                           done=_recent_work(), abilities=[text for perm, text in work_steps.ABILITIES if can(perm)],
                           not_allowed=[text for perm, text in work_steps.ABILITIES if not can(perm)])
    response = app.make_response(page)
    response.headers["Cache-Control"] = "private, no-store"
    if live:
        response.headers["X-Dashboard"] = "live"  # tells the page that this is not the login form
    return response


def _applications_to_open(steps, limit=8):
    """(the applications that wait longest for a step in ``steps``, how many there are)."""
    if not steps:
        return [], 0
    inside = f"""SELECT a.id, a.reference, a.pathway, s.full_name, {work_steps.NEXT_SQL} AS step, {work_steps.SINCE_SQL} AS since
                 FROM student_applications a JOIN students s ON s.id=a.student_id"""
    marks = ",".join("?" * len(steps))
    total = g.db.execute(f"SELECT COUNT(*) FROM ({inside}) WHERE step IN ({marks})", steps).fetchone()[0]
    rows = g.db.execute(f"SELECT * FROM ({inside}) WHERE step IN ({marks}) ORDER BY since, id LIMIT ?", (*steps, limit)).fetchall()
    return [dict(r, type=pathways.pathway_label(r["pathway"]), link=_step_link(r["id"], r["step"]), days=work_steps.days_since(r["since"])) for r in rows], total


def _step_link(application_id, step):
    where = work_steps.STEPS[step][5] or ""
    if where == "admission":
        return url_for("admin_admission_detail", application_id=application_id)
    return url_for("admin_application_detail", application_id=application_id) + where


WORK_WORDS = {"document_reviewed": "Document reviewed", "verification_status_changed": "Verification recorded", "funding_status_changed": "Funding decision recorded",
              "admission_status_changed": "Admission step recorded", "status_changed": "Application status changed", "university_submission_recorded": "Sent to the university",
              "university_letter_uploaded": "Admission letter uploaded", "admission_assessment": "Admission assessed", "visa_progress": "Visa progress recorded",
              "admin_note_added": "Note added", "funding_allocated": "Funding allocated", "travel_status_updated": "Passport and visa progress recorded"}


def _recent_work(days=7):
    """What the signed-in person did in the last days: (number, the latest five). Nobody sees the work of others here."""
    marks = ",".join("?" * len(WORK_WORDS))
    inside = f"""FROM application_audit_log l JOIN student_applications a ON a.id=l.application_id
                 WHERE l.actor_user_id=? AND l.created_at>=datetime('now',?) AND l.action IN ({marks})"""
    args = (session["user_id"], f"-{days} days", *WORK_WORDS)
    rows = g.db.execute(f"SELECT l.action, l.created_at, a.id, a.reference {inside} ORDER BY l.id DESC LIMIT 5", args).fetchall()
    return {"count": g.db.execute(f"SELECT COUNT(*) {inside}", args).fetchone()[0], "rows": [dict(r, text=WORK_WORDS[r["action"]]) for r in rows]}


def _may_open(link):
    """Whether the signed-in role may open one of our own addresses."""
    if not link:
        return True
    path = link.split("#")[0].split("?")[0]
    try:
        endpoint = app.url_map.bind("").match(path, method="GET")[0]
    except Exception:
        return False
    needed = getattr(app.view_functions[endpoint], "needs_permission", None)
    return needed is None or can(needed)


def _visible_notifications():
    """Unread notifications about pages that the signed-in role may open, the newest first."""
    rows = g.db.execute("SELECT * FROM admin_notifications WHERE is_read=0 ORDER BY id DESC LIMIT 500").fetchall()
    allowed = {}
    return [r for r in rows if allowed.setdefault((r["link"] or "").split("#")[0], _may_open(r["link"]))]


# Applications with allocated money that has not yet been paid (paid = Disbursed; failed/reversed are not paid).
_AWAITING_PAYMENT_SQL = """SELECT COUNT(*) FROM student_applications a
    WHERE (SELECT COALESCE(SUM(f.amount_cents),0) FROM funding_allocations f WHERE f.application_id=a.id AND f.status='Allocated')
        > (SELECT COALESCE(SUM(d.amount_cents),0) FROM application_disbursements d WHERE d.application_id=a.id AND d.status='Disbursed')"""


def _capacity_snapshot_or_none(db):
    try:
        return capacity_monitor.dashboard_snapshot(db)
    except Exception:
        app.logger.exception("Capacity snapshot failed.")
        return None

@app.route("/admin/capacity")
@permission_required("manage_settings")
def admin_capacity():
    return render_template("admin/capacity.html", capacity=_capacity_snapshot_or_none(g.db))

@app.route("/admin/email", methods=["GET", "POST"])
@permission_required("manage_settings")
def admin_email():
    """v26: is email set up, does it work, and which welcome emails were not sent."""
    db = g.db
    if request.method == "POST":
        if request.form.get("action") == "test":
            to = db.execute("SELECT email FROM users WHERE id=?", (session["user_id"],)).fetchone()[0]
            ok, error, provider = email_lib.send_email_detailed(to, "Africa ScholarBridge: test email", "This is a test. Outgoing email from Africa ScholarBridge works.")
            via = {"brevo": "Brevo", "mail": "the MAIL_* server"}.get(provider, "the mail server")
            audit_admin_action(db, "email_test", "Email delivery", f"Accepted by {via}" if ok else error)
            db.commit()
            fallback = " Brevo did not take it, so it went through the MAIL_* server." if ok and provider == "mail" and email_lib.brevo_configured() else ""
            flash(f"The mail server accepted a test message for {to} (sent through {via}).{fallback} Check that it arrived, also in the spam folder." if ok
                  else "The test email was NOT sent. " + email_lib.ERRORS.get(error, "Unknown problem."), "success" if ok else "danger")
        elif request.form.get("action") == "repeat":  # one uncertain message, after a person looked at it
            number = request.form.get("delivery_id", "")
            row = db.execute("SELECT * FROM email_deliveries WHERE id=? AND status=? AND error IN (?,?)",
                             (int(number) if number.isdigit() else 0, outbox.FAILED, *outbox.UNCERTAIN)).fetchone()
            if row is None:
                flash("This message does not need a decision any more.", "info")
            elif not email_lib.is_configured():
                flash("Nothing was sent. " + email_lib.ERRORS["not_configured"], "danger")
            else:
                _queue_email(row["kind"], row["student_id"], True)
                audit_admin_action(db, "uncertain_email_repeated", "Email delivery", row["kind"].split(":")[0], {"delivery_id": row["id"]})
                db.commit()
                flash("The message is being sent again. Reload this page in a minute to see the result.", "info")
        elif request.form.get("action") == "resend":
            waiting = outbox.unsent(db)
            if not email_lib.is_configured():
                flash("Nothing was sent. " + email_lib.ERRORS["not_configured"], "danger")
            elif not waiting:
                flash("There are no unsent emails that can be repeated safely.", "info")
            else:
                for kind, student_id in waiting:
                    _queue_email(kind, student_id)
                audit_admin_action(db, "welcome_emails_retried", "Email delivery", f"{len(waiting)} queued")
                db.commit()
                flash(f"Trying {len(waiting)} email{'' if len(waiting) == 1 else 's'} again. Reload this page in a minute to see the result.", "info")
        return redirect(url_for("admin_email"))
    outbox.recover(db)  # tries that were cut off are shown as what they are
    counts = {r[0]: r[1] for r in db.execute("""SELECT CASE WHEN status='Failed' AND error IN ('uncertain','interrupted') THEN 'Not certain' ELSE status END, COUNT(*)
                                                FROM email_deliveries GROUP BY 1""")}
    rows = db.execute("""SELECT d.*, s.full_name, u.id AS user_id FROM email_deliveries d JOIN students s ON s.id=d.student_id JOIN users u ON u.id=s.user_id
                         ORDER BY CASE WHEN d.status='Failed' THEN 0 ELSE 1 END, d.id DESC LIMIT 50""").fetchall()
    tries = {}
    for t in db.execute("SELECT * FROM email_attempts WHERE delivery_id IN (%s) ORDER BY id" % ",".join("?" * len(rows)), [r["id"] for r in rows]) if rows else ():
        tries.setdefault(t["delivery_id"], []).append(t)
    return render_template("admin/email.html", configured=email_lib.is_configured(), settings=email_lib.settings_view(), counts=counts, rows=rows,
                           errors=email_lib.ERRORS, unsent=len(outbox.unsent(db)), tries=tries, uncertain=outbox.UNCERTAIN)


@app.route("/admin/capacity/test-alert", methods=["POST"])
@permission_required("manage_settings")
def admin_capacity_test_alert():
    ok, err = capacity_monitor.send_test_alert(g.db)
    if ok:
        flash("Test capacity alert e-mail sent.", "success")
    elif err == "not_configured":
        flash("Test alert NOT sent: outgoing e-mail not configured.", "danger")
    else:
        flash("Test alert NOT sent: e-mail server error.", "danger")
    return redirect(url_for("admin_capacity"))


@app.route("/admin/earlier-records")
@permission_required("view_bank_details")
def admin_earlier_records():
    """Students of the website that was online before version 5. Read only."""
    search = (request.args.get("q") or "").strip()[:100]
    return render_template("admin/earlier_records.html", rows=earlier_records.students(g.db, search), q=search, student=None)


@app.route("/admin/earlier-records/<int:student_id>")
@permission_required("view_bank_details")
def admin_earlier_record(student_id):
    student = g.db.execute("SELECT s.id, s.full_name, u.email, u.id AS user_id FROM students s JOIN users u ON u.id=s.user_id WHERE s.id=?", (student_id,)).fetchone()
    if not student:
        abort(404)
    return render_template("admin/earlier_records.html", student=student, **earlier_records.detail(g.db, student_id, UPLOAD_ROOT))


@app.route("/admin/earlier-records/<int:student_id>/file/<kind>/<int:record_id>")
@permission_required("view_bank_details")
def admin_earlier_file(student_id, kind, record_id):
    """One uploaded file. Only files that a record of this student names can be opened, and each opening is recorded."""
    from flask import send_file
    chosen = next((f for f in earlier_records.files(g.db, student_id) if (f["kind"], f["id"]) == (kind, record_id)), None)
    path = os.path.join(UPLOAD_ROOT, chosen["folder"], chosen["name"]) if chosen else ""
    if not chosen or not os.path.isfile(path):
        abort(404)
    audit_admin_action(g.db, "earlier_file_opened", f"Student {student_id}", chosen["title"], {"kind": kind, "record_id": record_id})
    g.db.commit()
    response = send_file(path, as_attachment=True, download_name=secure_filename(chosen["title"]) + os.path.splitext(chosen["name"])[1])
    response.headers["Cache-Control"] = "private, no-store"
    return response


# Historical application-fee records, if present, are not used by this application.
# No student application-fee review or collection route is registered.

# CSRF & Account Management
def csrf_token():
    token = session.get("_csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token

app.jinja_env.globals["csrf_token"] = csrf_token

def _current_admin_identity():
    if session.get("role") != "admin":
        return None
    row = g.db.execute("SELECT id, email FROM users WHERE id = ? AND role = 'admin'",
                       (session.get("user_id"),)).fetchone()
    return (row["id"], row["email"]) if row else None

def _save_site_picture(db):
    """Add, replace or remove one homepage photograph."""
    slot = request.form.get("slot", "")
    if slot not in site_content.PICTURES:
        abort(400)
    back = redirect(url_for("admin_site_content") + "#pictures")
    if request.form.get("remove") == "yes":
        site_content.save_picture(db, slot, None)
        audit_admin_action(db, "site_picture_removed", site_content.PICTURES[slot], "Picture removed")
        db.commit()
        flash("Picture removed.", "info")
        return back
    alt = " ".join((request.form.get("alt") or "").split())[:200]
    if len(alt) < 5 or request.form.get("rights") != "yes":
        flash("Describe the picture and confirm that you may use it.", "danger")
        return back
    try:
        name = _store_provider_upload(request.files.get("picture"), os.path.join(PUBLIC_IMAGE_ROOT, "site"), PROVIDER_IMAGE_EXTENSIONS,
                                      6 * 1024 * 1024, validate_image=True)
    except ValueError:
        name = None
    if not name:
        flash("Choose a PNG, JPG or WebP picture of up to 6 MB.", "danger")
        return back
    site_content.save_picture(db, slot, {"path": "media/site/" + name, "alt": alt})
    audit_admin_action(db, "site_picture_saved", site_content.PICTURES[slot], alt)
    db.commit()
    flash("Picture saved. It is now on the website.", "success")
    return back


@app.route("/admin/site-content", methods=["GET", "POST"])
@permission_required("manage_site_content")
def admin_site_content():
    """Homepage and About information. The beneficiary figure needs a record of its evidence before it is shown."""
    db = g.db
    content = site_content.load(db)
    if request.method == "POST" and request.form.get("action") == "picture":
        return _save_site_picture(db)
    if request.method == "POST":
        form = request.form
        year, number = (form.get("founded_year") or "").strip(), (form.get("beneficiaries") or "").replace(",", "").strip()
        statement = " ".join((form.get("statement") or "").split())
        label = " ".join((form.get("beneficiaries_label") or "").split())
        evidence = " ".join((form.get("evidence") or "").split())[:1000]
        publish = form.get("publish") == "yes"
        error = None
        if not year.isdigit() or not 1900 <= int(year) <= _nairobi_today().year:
            error = "Enter a valid founding year."
        elif not 20 <= len(statement) <= 400:
            error = "Write an introduction of 20 to 400 characters."
        elif not number.isdigit() or not 0 < int(number) <= 100_000_000 or not 3 <= len(label) <= 80:
            error = "Enter the beneficiary figure as a whole number, and its label."
        elif publish and (len(evidence) < 10 or form.get("confirm_evidence") != "yes"):
            error = "To show the figure, describe the records that support it and tick the confirmation."
        if error:
            flash(error, "danger")
            return render_template("admin/site_content.html", c={**content, **form.to_dict()}, picture_slots=site_content.PICTURES), 400
        new = {"founded_year": year, "statement": statement, "beneficiaries": int(number), "beneficiaries_label": label,
               "beneficiaries_published": publish, "evidence": evidence,
               "confirmed_by": _current_admin_identity()[1] if publish else "", "confirmed_at": _nairobi_today().isoformat() if publish else ""}
        site_content.save(db, new)
        audit_admin_action(db, "site_content_updated", "Homepage and About", evidence if publish else "Information updated",
                           {k: [content[k], new[k]] for k in new if content[k] != new[k]})
        db.commit()
        flash("Homepage and About information saved.", "success")
        return redirect(url_for("admin_site_content"))
    return render_template("admin/site_content.html", c=content, picture_slots=site_content.PICTURES)


@app.route("/admin/eligibility", methods=["GET", "POST"])
@permission_required("manage_eligibility")
def admin_eligibility():
    """Countries students can register from. Existing accounts are not affected."""
    db = g.db
    rows = db.execute("""SELECT e.*, (SELECT COUNT(*) FROM students s WHERE s.registration_country=e.country) AS students
                         FROM eligible_countries e ORDER BY e.country COLLATE NOCASE""").fetchall()
    if request.method == "POST":
        chosen = set(request.form.getlist("country"))
        reason = (request.form.get("reason") or "").strip()[:500]
        changes = [(r["country"], int(r["country"] in chosen)) for r in rows if bool(r["is_eligible"]) != (r["country"] in chosen)]
        if not changes:
            flash("Nothing was changed.", "info")
        elif not any(r["country"] in chosen for r in rows):
            flash("Keep at least one country open for registration.", "warning")
        elif not reason:
            flash("Enter the reason for this change.", "warning")
        else:
            for country, value in changes:
                db.execute("UPDATE eligible_countries SET is_eligible=?, updated_by_user_id=?, updated_at=CURRENT_TIMESTAMP WHERE country=?",
                           (value, session["user_id"], country))
            audit_admin_action(db, "eligibility_updated", "Countries for registration", reason, {c: "open" if v else "closed" for c, v in changes})
            db.commit()
            flash("Countries for registration saved.", "success")
        return redirect(url_for("admin_eligibility"))
    return render_template("admin/eligibility.html", rows=rows)


@app.route("/admin/accounts")
@permission_required("manage_accounts")
def admin_accounts():
    q = request.args.get("q", "")
    try:
        page = int(request.args.get("page", 1))
    except ValueError:
        page = 1
    pathway = request.args.get("pathway", "")
    pathway = pathway if pathway in pathways.PATHWAYS or pathway == "none" else ""
    country = request.args.get("country", "")
    rows, total, page, pages = account_moderation.list_students(g.db, q, page, pathway=pathway, country=country)
    used = [r[0] for r in g.db.execute("SELECT DISTINCT COALESCE(registration_country, country) FROM students WHERE COALESCE(registration_country, country) <> '' ORDER BY 1")]
    return render_template("admin/accounts.html", accounts=rows, total=total, page=page, pages=pages,
                           search=q.strip(), pathway=pathway, country=country, used_countries=used, pathway_label=pathways.pathway_label,
                           pathway_options=[(c, pathways.PATHWAYS[c]["short"]) for c in pathways.PATHWAY_ORDER], audit=account_moderation.recent_audit(g.db))

@app.route("/admin/accounts/<int:user_id>")
@permission_required("manage_accounts")
def admin_account_detail(user_id):
    account = account_moderation.get_student_account(g.db, user_id)
    if account is None:
        flash("That student account does not exist.", "info")
        return redirect(url_for("admin_accounts"))
    return render_template("admin/account_detail.html", account=account, pathway_label=pathways.pathway_label,
                           reason_min=account_moderation.REASON_MIN, reason_max=account_moderation.REASON_MAX,
                           open_delete=request.args.get("delete") == "1")

@app.route("/admin/accounts/<int:user_id>/delete", methods=["POST"])
@permission_required("manage_accounts")
def admin_account_delete(user_id):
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
    upload_dirs = {"": UPLOAD_ROOT, "applications": APPLICATION_UPLOAD_DIR,
                   "admission_evidence": ADMISSION_EVIDENCE_DIR, "admission_documents": ADMISSION_DOC_DIR,
                   **{folder: os.path.join(UPLOAD_ROOT, folder) for _t, _c, folder, _w in earlier_records.FILES.values()}}
    try:
        outcome, info = account_moderation.delete_student_account(
            g.db, user_id, admin[0], admin[1], reason, upload_dirs)
    except Exception:
        app.logger.exception("Account deletion failed for user %s.", user_id)
        # delete_student_account rolls back every database mutation before
        # propagating an error. Use POST/Redirect/GET so the administrator
        # receives the same safe failure notice without resubmitting the form.
        flash("Account deletion failed. Nothing was changed; please try again.", "danger")
        return redirect(url_for("admin_account_detail", user_id=user_id, delete=1)), 303
    if outcome == "not_found":
        flash("That account was already deleted.", "info")
    elif outcome == "refused":
        flash(info, "danger")
    else:
        files = info["files"]
        flash(f"Student account and all of its data were permanently deleted ({files['removed']} file(s) removed).", "success")
    return redirect(url_for("admin_accounts")), 303

@app.route("/admin/cycles", methods=["GET", "POST"])
@permission_required("manage_settings")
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

# ---- v5 application / disbursement cycle management ---------------------------
def _cycle_history(cycle_id, action, details):
    g.db.execute("INSERT INTO application_cycle_history(cycle_id, action, details, actor_user_id) VALUES(?,?,?,?)",
                 (cycle_id, action, details, session.get("user_id")))


def _cycle_form_values(form):
    def date_or_none(name):
        value = (form.get(name) or "").strip()
        return value or None
    return {
        "cycle_type": form.get("cycle_type", ""), "year": (form.get("year") or "").strip(),
        "opens_on": date_or_none("opens_on"), "closes_on": date_or_none("closes_on"),
        "disbursement_from": date_or_none("disbursement_from"), "disbursement_to": date_or_none("disbursement_to"),
        "admission_letters_from": date_or_none("admission_letters_from"),
        "admission_letters_to": date_or_none("admission_letters_to"),
        "accepts_funding": 1 if form.get("accepts_funding") == "1" else 0,
        "accepts_admission": 1 if form.get("accepts_admission") == "1" else 0,
        "notes": (form.get("notes") or "").strip()[:1000] or None,
    }


@app.route("/admin/application-cycles", methods=["GET", "POST"])
@permission_required("view_applications")
def admin_application_cycles():
    """Create and manage the January and June application/disbursement cycles.

    Cycle records are never deleted; closing a cycle only stops new submissions.
    """
    db = g.db
    if request.method == "POST":
        action = request.form.get("action", "")
        back = redirect(url_for("admin_application_cycles"))
        if action in ("create", "update", "open", "close") and not can("manage_cycles"):
            abort(403)
        if action in ("grant_exception", "revoke_exception") and not can("grant_cycle_exceptions"):
            abort(403)
        if action in ("create", "update"):
            v = _cycle_form_values(request.form)
            if action == "create" and v["cycle_type"] in cycles_lib.CYCLE_TYPES and str(v["year"]).isdigit():
                for key, value in cycles_lib.default_dates(v["cycle_type"], int(v["year"])).items():
                    v[key] = v[key] or value  # blank fields take the standard calendar dates
            errors = cycles_lib.validate_cycle(v["cycle_type"], v["year"], v["opens_on"], v["closes_on"],
                                               v["disbursement_from"], v["disbursement_to"],
                                               v["admission_letters_from"], v["admission_letters_to"])
            if not (v["accepts_funding"] or v["accepts_admission"]):
                errors.append("A cycle must accept funding applications, admission applications, or both.")
            if errors:
                for e in errors:
                    flash(e, "danger")
                return back
            year = int(v["year"])
            if action == "create":
                if db.execute("SELECT 1 FROM application_cycles WHERE cycle_type=? AND year=?",
                              (v["cycle_type"], year)).fetchone():
                    flash(f"{cycles_lib.default_name(v['cycle_type'], year)} already exists. Edit it instead.", "warning")
                    return back
                cur = db.execute(
                    """INSERT INTO application_cycles(code, name, cycle_type, year, opens_on, closes_on, disbursement_from,
                       disbursement_to, admission_letters_from, admission_letters_to, accepts_funding, accepts_admission,
                       notes, updated_by_user_id)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (cycles_lib.default_code(v["cycle_type"], year), cycles_lib.default_name(v["cycle_type"], year),
                     v["cycle_type"], year, v["opens_on"], v["closes_on"], v["disbursement_from"], v["disbursement_to"],
                     v["admission_letters_from"], v["admission_letters_to"],
                     v["accepts_funding"], v["accepts_admission"], v["notes"], session.get("user_id")))
                _cycle_history(cur.lastrowid, "created", json.dumps({k: v[k] for k in v if k != "notes"}))
                audit_admin_action(db, "cycle_created", f"{v['cycle_type']} {year} cycle", "Cycle created", v)
                flash(f"{cycles_lib.default_name(v['cycle_type'], year)} created.", "success")
            else:
                cycle_id = request.form.get("cycle_id", "")
                cycle = db.execute("SELECT * FROM application_cycles WHERE id=?",
                                   (int(cycle_id) if cycle_id.isdigit() else 0,)).fetchone()
                if not cycle:
                    abort(404)
                if (cycle["cycle_type"], cycle["year"]) != (v["cycle_type"], year):
                    flash("The cycle type and year cannot be changed. Create a new cycle instead.", "danger")
                    return back
                db.execute("""UPDATE application_cycles SET opens_on=?, closes_on=?, disbursement_from=?, disbursement_to=?,
                              admission_letters_from=?, admission_letters_to=?,
                              accepts_funding=?, accepts_admission=?, notes=?, updated_by_user_id=?,
                              updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                           (v["opens_on"], v["closes_on"], v["disbursement_from"], v["disbursement_to"],
                            v["admission_letters_from"], v["admission_letters_to"],
                            v["accepts_funding"], v["accepts_admission"], v["notes"], session.get("user_id"), cycle["id"]))
                changes = {k: [cycle[k], v[k]] for k in ("opens_on", "closes_on", "disbursement_from", "disbursement_to",
                                                          "admission_letters_from", "admission_letters_to",
                                                          "accepts_funding", "accepts_admission") if cycle[k] != v[k]}
                _cycle_history(cycle["id"], "dates_updated", json.dumps(changes))
                audit_admin_action(db, "cycle_updated", cycle["name"], "Cycle settings updated", changes)
                flash(f"{cycle['name']} updated.", "success")
        elif action in ("open", "close"):
            cycle_id = request.form.get("cycle_id", "")
            reason = (request.form.get("reason") or "").strip()[:500]
            cycle = db.execute("SELECT * FROM application_cycles WHERE id=?",
                               (int(cycle_id) if cycle_id.isdigit() else 0,)).fetchone()
            if not cycle:
                abort(404)
            if not reason:
                flash("Enter a reason for opening or closing applications.", "danger")
                return back
            db.execute("UPDATE application_cycles SET is_open=?, updated_by_user_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                       (1 if action == "open" else 0, session.get("user_id"), cycle["id"]))
            _cycle_history(cycle["id"], "applications_" + ("opened" if action == "open" else "closed"), reason)
            audit_admin_action(db, "cycle_" + action, cycle["name"], reason)
            flash(f"Applications {'opened' if action == 'open' else 'closed'} for {cycle['name']}.", "success")
        elif action == "grant_exception":
            ref = (request.form.get("reference") or "").strip()
            reason = (request.form.get("reason") or "").strip()[:500]
            cycle_id = request.form.get("cycle_id", "")
            expires = (request.form.get("expires_on") or "").strip() or None
            app_row = db.execute("SELECT id, student_id, status, reference FROM student_applications WHERE reference=?",
                                 (ref,)).fetchone()
            cycle = db.execute("SELECT * FROM application_cycles WHERE id=?",
                               (int(cycle_id) if cycle_id.isdigit() else 0,)).fetchone()
            if not app_row or not cycle:
                flash("Enter an existing application reference and choose a cycle.", "danger")
                return back
            if app_row["status"] != funding.STATUS_DRAFT:
                flash("Exceptions apply only to draft applications that have not yet been submitted.", "warning")
                return back
            if not reason:
                flash("Record why this late submission is authorized.", "danger")
                return back
            if expires:
                try:
                    if date.fromisoformat(expires) < _nairobi_today():
                        raise ValueError
                except ValueError:
                    flash("Enter a valid expiry date that is not in the past.", "danger")
                    return back
            db.execute("""INSERT INTO application_cycle_exceptions(cycle_id, student_id, reason, granted_by_user_id, expires_on, application_id)
                          VALUES(?,?,?,?,?,?)""", (cycle["id"], app_row["student_id"], reason, session.get("user_id"), expires, app_row["id"]))
            _cycle_history(cycle["id"], "exception_granted", f"{app_row['reference']}: {reason}")
            audit_admin_action(db, "cycle_exception_granted", app_row["reference"], reason, {"cycle": cycle["name"]})
            _log_application(app_row["id"], "cycle_exception_granted", f"Late submission authorized for {cycle['name']}")
            add_notification(db, app_row["student_id"],
                             f"You have been authorized to submit your application for the {cycle['name']}.")
            flash(f"Exception granted for {app_row['reference']}.", "success")
        elif action == "revoke_exception":
            exc_id = request.form.get("exception_id", "")
            exc = db.execute("SELECT * FROM application_cycle_exceptions WHERE id=? AND revoked_at IS NULL AND used_at IS NULL",
                             (int(exc_id) if exc_id.isdigit() else 0,)).fetchone()
            if not exc:
                flash("That exception cannot be revoked (already used or revoked).", "warning")
                return back
            db.execute("UPDATE application_cycle_exceptions SET revoked_at=CURRENT_TIMESTAMP WHERE id=?", (exc["id"],))
            _cycle_history(exc["cycle_id"], "exception_revoked", f"Exception #{exc['id']}")
            audit_admin_action(db, "cycle_exception_revoked", f"Exception #{exc['id']}", "Revoked")
            flash("Exception revoked.", "success")
        else:
            abort(400)
        db.commit()
        return back

    today = _nairobi_today()
    _ensure_standard_cycles()
    rows = db.execute("SELECT * FROM application_cycles ORDER BY COALESCE(opens_on, '9999') DESC, id DESC").fetchall()
    stats = {}
    for c in rows:
        def count(where, args=()):
            return db.execute("SELECT COUNT(*) FROM student_applications WHERE cycle_id=? AND " + where,
                              (c["id"],) + tuple(args)).fetchone()[0]
        stats[c["id"]] = {
            "total": count("1=1"),
            "awaiting_review": count("status IN ('Submitted','Under Review') AND COALESCE(verification_status,'Not Started')<>'Verified'"),
            "verified": count("verification_status='Verified'"),
            "approved_awaiting": count("funding_status='Approved'"),
            "pending": count("funding_status='Disbursement Pending'"),
            "disbursed": count("funding_status='Disbursed'"),
            "declined": count("funding_status='Declined'"),
            "accepting": cycles_lib.is_accepting(c, today),
            "disbursed_totals": db.execute(
                """SELECT d.currency, SUM(d.amount_cents) AS total FROM application_disbursements d
                   JOIN student_applications a ON a.id=d.application_id
                   WHERE a.cycle_id=? AND d.status='Disbursed' GROUP BY d.currency""", (c["id"],)).fetchall(),
        }
    exceptions = db.execute(
        """SELECT e.*, c.name AS cycle_name, a.reference, s.full_name, u.email AS granted_by
           FROM application_cycle_exceptions e JOIN application_cycles c ON c.id=e.cycle_id
           JOIN students s ON s.id=e.student_id LEFT JOIN student_applications a ON a.id=COALESCE(e.application_id,
                (SELECT MIN(x.id) FROM student_applications x WHERE x.student_id=e.student_id))
           LEFT JOIN users u ON u.id=e.granted_by_user_id ORDER BY e.id DESC LIMIT 100""").fetchall()
    history = db.execute(
        """SELECT h.*, c.name AS cycle_name, u.email FROM application_cycle_history h
           JOIN application_cycles c ON c.id=h.cycle_id LEFT JOIN users u ON u.id=h.actor_user_id
           ORDER BY h.id DESC LIMIT 100""").fetchall()
    unassigned = db.execute("SELECT COUNT(*) FROM student_applications WHERE cycle_id IS NULL AND status<>'Draft'").fetchone()[0]
    note = db.execute("SELECT value FROM app_settings WHERE key='v18_cycle_schedule'").fetchone()
    kept_codes = json.loads(note[0])["kept"] if note else []
    kept = [c["name"] for c in rows if c["code"] in kept_codes and c["closes_on"] and c["closes_on"] >= today.isoformat()
            and c["closes_on"] != cycles_lib.default_dates(c["cycle_type"], c["year"])["closes_on"]]
    return render_template("admin/application_cycles.html", kept=kept, cycles=rows, stats=stats, exceptions=exceptions,
                           history=history, unassigned=unassigned, active=cycles_lib.active_cycle(rows, today),
                           fmt=cycles_lib.fmt, disbursement_label=cycles_lib.disbursement_label,
                           letters_label=cycles_lib.letters_label, type_labels=cycles_lib.TYPE_LABELS,
                           cycle_types=cycles_lib.CYCLE_TYPES, today=today)


def _provider_place(form):
    """(category, country) chosen by staff; None when not chosen."""
    category, country = form.get("provider_category", ""), form.get("country", "")
    return (category if category in scholarships_lib.PROVIDER_CATEGORIES else None,
            country if countries_lib.is_country(country) else None)


@app.route("/admin/organizations", methods=["GET", "POST"])
@permission_required("manage_content")
def admin_organizations():
    db = g.db
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        org_type = request.form.get("org_type", "Other").strip()
        if not name:
            flash("Organization name is required.", "danger")
            return redirect(url_for("admin_organizations"))
        duplicate = db.execute("SELECT id FROM organizations WHERE lower(trim(name)) = lower(trim(?))", (name,)).fetchone()
        if duplicate:
            flash("An organization with that name already exists. Edit the existing record instead.", "warning")
            return redirect(url_for("admin_organization_edit", org_id=duplicate["id"]))
        website = request.form.get("website_url", "").strip() or None
        if website and not _valid_http_url(website):
            flash("Enter a valid http:// or https:// website URL.", "danger")
            return redirect(url_for("admin_organizations"))
        db.execute(
            """INSERT INTO organizations (name, org_type, description, region, website_url,
               logo_initial, verification_status, is_demo, relationship_category, provider_category, country)
               VALUES (?, ?, ?, ?, ?, ?, 'Pending', 0, 'Pending Classification', ?, ?)""",
            (name, org_type, request.form.get("description", "").strip() or None,
             request.form.get("region", "").strip() or None, website, name[0].upper(), *_provider_place(request.form)),
        )
        db.commit()
        flash("Organization added as Pending verification. Check its official information before marking it Verified.", "success")
        return redirect(url_for("admin_organizations"))

    organizations = db.execute("SELECT * FROM organizations WHERE COALESCE(is_platform,0)=0 ORDER BY name").fetchall()
    return render_template("admin/organizations.html", organizations=organizations, countries=countries_lib.country_names(),
                           provider_categories=scholarships_lib.PROVIDER_CATEGORIES)


@app.route("/admin/open-providers")
@permission_required("manage_content")
def admin_open_providers():
    """v25.4: every provider with what students see on its card, and a button to change it."""
    q, show = request.args.get("q", "").strip()[:120], request.args.get("show", "")
    everyone = _provider_rows()
    rows = [r for r in everyone if all(w in r["name"].lower() for w in q.lower().split())
            and (show not in ("open", "not") or r["is_open"] == (show == "open"))]
    return render_template("admin/open_providers.html", providers=rows, q=q, show=show, total=len(everyone),
                           open_count=sum(1 for r in everyone if r["is_open"]))


@app.route("/admin/open-providers/<int:org_id>", methods=["GET", "POST"])
@permission_required("manage_content")
def admin_open_provider(org_id):
    db, lib = g.db, scholarships_lib
    org = db.execute("SELECT * FROM organizations WHERE id=? AND COALESCE(is_platform,0)=0 AND is_demo=0", (org_id,)).fetchone()
    if not org:
        abort(404)
    today = _nairobi_today()
    form = {"open": lib.staff_says_open(org, today), "levels": (org["staff_open_levels"] or "").split(", "),
            "until": org["staff_open_until"] or "", "source": org["staff_open_source"] or org["website_url"] or ""}
    if request.method == "POST":
        form = {"open": request.form.get("state") == "open", "levels": [x for x in lib.PROVIDER_LEVELS if x in request.form.getlist("levels")],
                "until": request.form.get("until", "").strip(), "source": request.form.get("source", "").strip()[:500]}
        error = None
        if form["open"]:
            try:
                closes = date.fromisoformat(form["until"]) if form["until"] else None
            except ValueError:
                closes, error = None, "Enter a valid closing date."
            if closes and closes < today:
                error = "The closing date has passed, so this provider is not open."
            elif not error and not _valid_http_url(form["source"]):
                error = "Add the provider's page where you checked this. Only staff can see it."
        if error:
            flash(error, "danger")
        else:
            if form["open"]:
                db.execute("""UPDATE organizations SET staff_open=1, staff_open_on=?, staff_open_until=?, staff_open_levels=?, staff_open_source=?
                              WHERE id=?""", (today.isoformat(), form["until"] or None, ", ".join(form["levels"]) or None, form["source"], org_id))
            else:
                db.execute("UPDATE organizations SET staff_open=0 WHERE id=?", (org_id,))
            audit_admin_action(db, "provider_open_status", org["name"], "Marked open" if form["open"] else "Open mark removed",
                               {"closes": form["until"], "levels": form["levels"], "source": form["source"]} if form["open"] else None)
            db.commit()
            flash(f"{org['name']}: saved.", "success")
            return redirect(url_for("admin_open_providers"))
    row = next(r for r in _provider_rows() if r["id"] == org_id)
    return render_template("admin/open_provider_edit.html", org=org, form=form, row=row, levels=lib.PROVIDER_LEVELS,
                           today=today.isoformat(), days=lib.CONFIRMATION_DAYS)


@app.route("/admin/organizations/<int:org_id>/edit", methods=["GET", "POST"])
@permission_required("manage_content")
def admin_organization_edit(org_id):
    db = g.db
    org = db.execute("SELECT * FROM organizations WHERE id = ? AND COALESCE(is_platform,0)=0", (org_id,)).fetchone()
    if not org:
        abort(404)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        website = request.form.get("website_url", "").strip()
        source = request.form.get("verification_source", "").strip()
        relationship = request.form.get("relationship_category", "Pending Classification").strip()
        status = request.form.get("verification_status", "Pending")
        allowed_relationships = {"Official Partner", "Authorized Representative", "Funding Provider", "Verified Scholarship Source", "Pending Classification"}
        if not name or relationship not in allowed_relationships or status not in {"Verified", "Pending", "Unverified"}:
            flash("Please check the required fields and selections.", "danger")
            return redirect(url_for("admin_organization_edit", org_id=org_id))
        duplicate = db.execute("SELECT id FROM organizations WHERE lower(trim(name)) = lower(trim(?)) AND id != ?", (name, org_id)).fetchone()
        if duplicate:
            flash("Another provider already uses that name.", "danger")
            return redirect(url_for("admin_organization_edit", org_id=org_id))
        if website and not _valid_http_url(website):
            flash("Enter a valid official website URL.", "danger")
            return redirect(url_for("admin_organization_edit", org_id=org_id))

        logo_path = org["logo_path"]
        evidence_path = org["partnership_evidence_path"]
        new_logo = None
        new_evidence = None

        def discard_staged_uploads():
            for directory, filename in ((PROVIDER_IMAGE_DIR, new_logo),
                                        (PARTNERSHIP_EVIDENCE_DIR, new_evidence)):
                if filename:
                    try:
                        os.remove(os.path.join(directory, filename))
                    except FileNotFoundError:
                        pass

        try:
            uploaded_logo = request.files.get("logo")
            new_logo = _store_provider_upload(uploaded_logo, PROVIDER_IMAGE_DIR, PROVIDER_IMAGE_EXTENSIONS,
                                              MAX_PROVIDER_IMAGE_BYTES, validate_image=True)
            if new_logo:
                logo_path = "media/providers/" + new_logo
            evidence = request.files.get("partnership_evidence")
            new_evidence = _store_provider_upload(evidence, PARTNERSHIP_EVIDENCE_DIR,
                                                   PARTNERSHIP_EVIDENCE_EXTENSIONS,
                                                   MAX_PARTNERSHIP_EVIDENCE_BYTES,
                                                   validate_evidence=True)
            if new_evidence:
                evidence_path = new_evidence
        except ValueError as exc:
            discard_staged_uploads()
            flash(str(exc), "danger")
            return redirect(url_for("admin_organization_edit", org_id=org_id))

        verification_date = org["verification_date"]
        partnership_date = request.form.get("partnership_confirmed_at", "").strip() or None
        if status == "Verified":
            if not _valid_http_url(website) or not _valid_http_url(source):
                discard_staged_uploads()
                flash("To verify a provider, supply its official website and a URL to the official verification source.", "danger")
                return redirect(url_for("admin_organization_edit", org_id=org_id))
            if not request.form.get("identity_confirmed") or not request.form.get("programmes_confirmed"):
                discard_staged_uploads()
                flash("Confirm the organization identity and its relevant programme information before verification.", "danger")
                return redirect(url_for("admin_organization_edit", org_id=org_id))
            verification_date = date.today().isoformat()
        else:
            verification_date = None
        if relationship in {"Official Partner", "Authorized Representative"}:
            if not evidence_path or not partnership_date:
                discard_staged_uploads()
                flash("A confirmed partnership or authorization requires uploaded evidence and a confirmation date.", "danger")
                return redirect(url_for("admin_organization_edit", org_id=org_id))
        partner_visible = 1 if request.form.get("partner_visible") else 0
        if partner_visible:
            confirmed_partnership = (relationship in {"Official Partner", "Authorized Representative"}
                                     and evidence_path and partnership_date)
            received = db.execute("SELECT 1 FROM provider_contributions WHERE organization_id=? AND status='Received' LIMIT 1",
                                  (org_id,)).fetchone()
            if not (confirmed_partnership or received):
                discard_staged_uploads()
                flash("Only show an organization as a Funding Partner after recording partnership evidence "
                      "or a received contribution.", "danger")
                return redirect(url_for("admin_organization_edit", org_id=org_id))
        contact_email = request.form.get("contact_email", "").strip()[:254] or None
        if contact_email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", contact_email):
            discard_staged_uploads()
            flash("Enter a valid contact email address.", "danger")
            return redirect(url_for("admin_organization_edit", org_id=org_id))

        db.execute(
            """UPDATE organizations SET name=?, org_type=?, description=?, region=?, website_url=?,
               relationship_category=?, logo_path=?, logo_alt=?, supported_countries=?, education_levels=?,
               funding_categories=?, scholarship_programmes=?, verification_status=?, verification_source=?,
               verification_date=?, verification_notes=?, partnership_confirmed_at=?, partnership_evidence_path=?,
               partner_visible=?, area_of_support=?, contact_email=?, contact_phone=?, provider_category=?, country=?
               WHERE id=?""",
            (name, request.form.get("org_type", "Other").strip(), request.form.get("description", "").strip() or None,
             request.form.get("region", "").strip() or None, website or None, relationship, logo_path,
             request.form.get("logo_alt", "").strip() or (name + " official logo"),
             request.form.get("supported_countries", "").strip() or None,
             request.form.get("education_levels", "").strip() or None,
             request.form.get("funding_categories", "").strip() or None,
             request.form.get("scholarship_programmes", "").strip() or None,
             status, source or None, verification_date,
             request.form.get("verification_notes", "").strip() or None,
             partnership_date, evidence_path, partner_visible,
             request.form.get("area_of_support", "").strip()[:500] or None, contact_email,
             request.form.get("contact_phone", "").strip()[:40] or None,
             *(_provider_place(request.form) if "provider_category" in request.form else (org["provider_category"], org["country"])), org_id),
        )
        audit_admin_action(db, "update_provider", name, "Provider profile updated",
                           {"partner_visible": partner_visible, "relationship": relationship})
        if status != org["verification_status"] or source:
            db.execute(
                """INSERT INTO provider_verification_history
                   (organization_id, action, verification_source, notes, performed_by)
                   VALUES (?, ?, ?, ?, ?)""",
                (org_id, "Status set to " + status, source or None,
                 request.form.get("verification_notes", "").strip() or None, session.get("user_id")),
            )
        db.commit()
        flash("Provider profile updated.", "success")
        return redirect(url_for("admin_organization_edit", org_id=org_id))

    history = db.execute("SELECT * FROM provider_verification_history WHERE organization_id=? ORDER BY performed_at DESC", (org_id,)).fetchall()
    contributions = db.execute("""SELECT c.*, p.name AS pool_name FROM provider_contributions c
                                  LEFT JOIN funding_pools p ON p.id=c.pool_id WHERE c.organization_id=? ORDER BY c.id DESC""",
                               (org_id,)).fetchall()
    return render_template("admin/provider_edit.html", org=org, history=history, contributions=contributions,
                           countries=countries_lib.country_names(), provider_categories=scholarships_lib.PROVIDER_CATEGORIES)


@app.route("/admin/organizations/evidence/<int:org_id>")
@permission_required("manage_content")
def admin_provider_evidence(org_id):
    org = g.db.execute("SELECT partnership_evidence_path FROM organizations WHERE id=?", (org_id,)).fetchone()
    if not org or not org["partnership_evidence_path"]:
        abort(404)
    filename = os.path.basename(org["partnership_evidence_path"])
    if filename != org["partnership_evidence_path"]:
        abort(404)
    return send_from_directory(PARTNERSHIP_EVIDENCE_DIR, filename, as_attachment=True)

@app.route("/admin/opportunities", methods=["GET", "POST"])
@permission_required("manage_content")
def admin_opportunities():
    db = g.db
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()[:200]
        funding_type = (request.form.get("funding_type") or "").strip()[:80]
        program_raw = request.form.get("program_id", "")
        provider_raw = request.form.get("organization_id", "")
        if provider_raw.isdigit() and db.execute("SELECT 1 FROM organizations WHERE id=?", (int(provider_raw),)).fetchone():
            program_raw = str(scholarships_lib.scholarship_programme(db, int(provider_raw)))
        program = db.execute("SELECT id FROM funding_programs WHERE id=?",
                             (int(program_raw) if program_raw.isdigit() else 0,)).fetchone()
        if program is None:
            program = db.execute("""SELECT p.id FROM funding_programs p JOIN organizations o ON o.id=p.organization_id
                                    WHERE o.is_platform=1 ORDER BY p.id LIMIT 1""").fetchone()
        open_date = request.form.get("open_date") or None
        close_date = request.form.get("close_date") or None
        try:
            for value in (open_date, close_date):
                if value:
                    date.fromisoformat(value)
        except ValueError:
            flash("Enter valid opening and closing dates.", "danger")
            return redirect(url_for("admin_opportunities"))
        if not title or not funding_type or program is None:
            flash("Enter a programme title and funding category.", "danger")
            return redirect(url_for("admin_opportunities"))
        method = request.form.get("application_method") or "Funding Match"
        if method not in ("Partner Application", "Official External Application", "Funding Match"):
            method = "Funding Match"
        official_url = (request.form.get("application_url") or "").strip()
        if official_url and not _valid_http_url(official_url):
            flash("The official application link must start with http:// or https://.", "danger")
            return redirect(url_for("admin_opportunities"))
        if method == directory.EXTERNAL_METHOD and not official_url:
            flash("Add the official application link for a scholarship that students apply for on another website.", "danger")
            return redirect(url_for("admin_opportunities"))
        if open_date and close_date and close_date < open_date:
            flash("The closing date cannot be before the opening date.", "danger")
            return redirect(url_for("admin_opportunities"))
        twin = scholarships_lib.find_duplicate(db, db.execute("SELECT organization_id FROM funding_programs WHERE id=?", (program["id"],)).fetchone()[0], title)
        if twin and method == directory.EXTERNAL_METHOD:
            flash(f"This provider already has “{twin['title']}”. Update its dates instead of adding it again.", "warning")
            return redirect(url_for("admin_edit_opportunity", opp_id=twin["id"]))
        state = request.form.get("application_state")
        state = state if state in scholarships_lib.CONFIRMABLE else None
        level = request.form.get("funding_level") if request.form.get("funding_level") in scholarships_lib.FUNDING_LEVELS else None
        new_id = db.execute(
            """INSERT INTO funding_opportunities
               (program_id, title, funding_type, description, amount, coverage, eligible_countries,
                education_levels, fields, study_destination, eligibility_notes, requirements,
                required_documents, open_date, close_date, application_method, application_url,
                fully_funded, verification_status, last_verified_date, is_open, is_demo,
                bank_details_required, payment_method, payment_currency,
                mobile_money_supported, international_transfer_supported)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?, ?, ?, ?, ?)""",
            (
                program["id"], title, funding_type,
                request.form.get("description"), request.form.get("amount"), request.form.get("coverage"),
                request.form.get("eligible_countries"), request.form.get("education_levels"),
                request.form.get("fields"), request.form.get("study_destination"),
                request.form.get("eligibility_notes"), request.form.get("requirements"),
                request.form.get("required_documents"), open_date, close_date, method,
                official_url or None, 1 if (level == scholarships_lib.FULL or (not level and request.form.get("fully_funded"))) else 0,
                "Pending", None,
                "TRUE", request.form.get("payment_method") or "Bank transfer",
                request.form.get("payment_currency"), 0,
                1 if request.form.get("international_transfer_supported") else 0,
            ),
        ).lastrowid
        db.execute("""UPDATE funding_opportunities SET funding_level=?, application_state=?, state_confirmed_on=?, application_instructions=?,
                             timing_note=? WHERE id=?""",
                   (level, state, _nairobi_today().isoformat() if state else None, request.form.get("application_instructions", "").strip()[:2000] or None,
                    request.form.get("timing_note", "").strip()[:500] or None, new_id))
        audit_admin_action(db, "opportunity_added", title, "Funding opportunity added", {"method": method})
        db.commit()
        flash("Funding opportunity added. Students see it after you verify it against the official source.", "success")
        return redirect(url_for("admin_opportunities"))

    opportunities = db.execute(
        """SELECT o.*, org.name AS org_name,
                  CASE WHEN o.verification_status='Verified' AND o.last_verified_date IS NOT NULL
                       AND o.verification_source IS NOT NULL AND org.verification_status='Verified'
                       AND org.verification_date IS NOT NULL AND org.verification_source IS NOT NULL
                       THEN 'Verified' ELSE 'Pending' END AS display_verification_status,
                  (SELECT COUNT(*) FROM scholarship_interests i WHERE i.opportunity_id=o.id) AS interested
           FROM funding_opportunities o JOIN funding_programs p ON o.program_id = p.id
           JOIN organizations org ON p.organization_id = org.id ORDER BY o.id DESC"""
    ).fetchall()
    programs = db.execute(
        """SELECT p.*, org.name AS org_name FROM funding_programs p
           JOIN organizations org ON p.organization_id = org.id ORDER BY org.name"""
    ).fetchall()
    today = _nairobi_today()
    records = [{**dict(o), "shown_status": scholarships_lib.status_for(dict(o), today)} for o in opportunities]
    counts = {s: sum(1 for o in records if o["shown_status"] == s and not o["archived_at"] and o["verification_status"] == "Verified")
              for s in scholarships_lib.STATUSES}
    q, show = request.args.get("q", "").strip()[:120], request.args.get("show", "")
    tests = {"pending": lambda o: o["verification_status"] != "Verified" and not o["archived_at"], "archived": lambda o: o["archived_at"],
             "check": lambda o: not o["archived_at"] and o["verification_status"] == "Verified"
             and (o["last_verified_date"] or "") < (today - timedelta(days=scholarships_lib.CONFIRMATION_DAYS)).isoformat(),
             **{s: (lambda o, s=s: o["shown_status"] == s and not o["archived_at"] and o["verification_status"] == "Verified") for s in scholarships_lib.STATUSES}}
    records = [o for o in records if (show not in tests or tests[show](o)) and all(w in f"{o['title']} {o['org_name']}".lower() for w in q.lower().split())]
    providers = db.execute("SELECT id, name FROM organizations WHERE COALESCE(is_platform,0)=0 ORDER BY name COLLATE NOCASE").fetchall()
    return render_template("admin/opportunities.html", opportunities=records, programs=programs, providers=providers, counts=counts, q=q, show=show,
                           statuses=scholarships_lib.STATUSES, states=scholarships_lib.CONFIRMABLE, funding_levels=scholarships_lib.FUNDING_LEVELS,
                           confirmation_days=scholarships_lib.CONFIRMATION_DAYS,
                           categories=directory.SCHOLARSHIP_CATEGORIES + FUNDING_CATEGORIES)

SCHOLARSHIP_CSV = ("provider", "title", "funding_type", "study_destination", "eligible_countries", "education_levels", "fields", "funding_level",
                   "amount", "coverage", "open_date", "close_date", "description", "requirements", "eligibility_notes", "required_documents",
                   "application_instructions", "application_url")
_SCHOLARSHIP_LIMITS = {"title": 200, "funding_type": 80, "application_url": 500}


@app.route("/admin/opportunities/export.csv")
@permission_required("export_reports")
def admin_opportunities_export():
    rows = g.db.execute("""SELECT o.*, org.name AS provider FROM funding_opportunities o JOIN funding_programs p ON p.id=o.program_id
                           JOIN organizations org ON org.id=p.organization_id WHERE o.is_demo=0 ORDER BY org.name, o.title""").fetchall()
    today = _nairobi_today()
    audit_admin_action(g.db, "scholarships_exported", "CSV export", f"{len(rows)} records")
    g.db.commit()
    return _csv_response("scholarships.csv", list(SCHOLARSHIP_CSV) + ["status_today", "verification", "checked_on", "source", "archived"],
                         [[r[c] for c in SCHOLARSHIP_CSV] + [scholarships_lib.status_for(dict(r), today), r["verification_status"],
                          r["last_verified_date"], r["verification_source"], "yes" if r["archived_at"] else ""] for r in rows])


@app.route("/admin/opportunities/import", methods=["POST"])
@permission_required("manage_content")
def admin_opportunities_import():
    """Add scholarships, or complete existing ones, from a CSV file. Every added or changed record waits for verification, so
    nothing from a file reaches students unchecked. The whole file is refused when one line has a problem."""
    import csv
    import io
    back = redirect(url_for("admin_opportunities"))
    upload = request.files.get("file")
    raw = upload.read(2 * 1024 * 1024 + 1) if upload and upload.filename else b""
    if not raw or len(raw) > 2 * 1024 * 1024:
        flash("Choose a CSV file of up to 2 MB.", "warning")
        return back
    try:
        rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    except (UnicodeDecodeError, csv.Error):
        flash("The file could not be read. Save it as CSV UTF-8 and try again.", "danger")
        return back
    if not rows or not {"provider", "title"} <= set(rows[0]):
        flash("The first line must contain the column names, including provider and title.", "danger")
        return back
    db, added, updated, errors = g.db, 0, 0, []
    providers_by_name = {r["name"].strip().lower(): r["id"] for r in db.execute("SELECT id, name FROM organizations WHERE COALESCE(is_platform,0)=0")}
    for number, row in enumerate(rows, start=2):
        row = {k: (v or "").strip().lstrip("'") for k, v in row.items() if k in SCHOLARSHIP_CSV and isinstance(v, (str, type(None)))}
        if not any(row.values()):
            continue
        org_id, title = providers_by_name.get(row.get("provider", "").lower()), row.get("title", "")
        problem = None
        if org_id is None:
            problem = "the provider is not in the directory; add it first"
        elif not title:
            problem = "the title is missing"
        elif any(len(v) > _SCHOLARSHIP_LIMITS.get(k, 4000) for k, v in row.items()):
            problem = "a cell is too long"
        elif row.get("funding_level") and row["funding_level"] not in scholarships_lib.FUNDING_LEVELS:
            problem = "funding_level must be " + ", ".join(scholarships_lib.FUNDING_LEVELS)
        elif row.get("application_url") and not _valid_http_url(row["application_url"]):
            problem = "application_url must start with http:// or https://"
        else:
            try:
                opens, closes = (date.fromisoformat(row[k]) if row.get(k) else None for k in ("open_date", "close_date"))
                if opens and closes and closes < opens:
                    problem = "the closing date is before the opening date"
            except ValueError:
                problem = "dates must look like 2027-01-31"
        if problem:
            errors.append(f"Line {number}: {problem}.")
            continue
        values = {k: row[k] for k in SCHOLARSHIP_CSV[2:] if row.get(k)}
        twin = scholarships_lib.find_duplicate(db, org_id, title)
        if twin:
            current = db.execute("SELECT * FROM funding_opportunities WHERE id=?", (twin["id"],)).fetchone()
            changed = {k: v for k, v in values.items() if v != (current[k] or "")}
            if changed:
                db.execute(f"""UPDATE funding_opportunities SET {', '.join(k + '=?' for k in changed)}, verification_status='Pending',
                               last_verified_date=NULL, verification_source=NULL WHERE id=?""", [*changed.values(), twin["id"]])
                updated += 1
            continue
        values.setdefault("funding_type", "Scholarship")
        values.update(program_id=scholarships_lib.scholarship_programme(db, org_id), title=title, application_method=directory.EXTERNAL_METHOD,
                      fully_funded=1 if values.get("funding_level") == scholarships_lib.FULL else 0, verification_status="Pending", is_open=1, is_demo=0)
        db.execute(f"INSERT INTO funding_opportunities({','.join(values)}) VALUES({','.join('?' * len(values))})", list(values.values()))
        added += 1
    if errors:
        db.rollback()
        flash("Nothing was imported. " + " ".join(errors[:5]) + (f" …and {len(errors) - 5} more." if len(errors) > 5 else ""), "danger")
        return back
    audit_admin_action(db, "scholarships_imported", "CSV import", "Scholarship CSV import", {"added": added, "updated": updated})
    db.commit()
    flash(f"Import finished: {added} added, {updated} updated. Verify them before students can see them.", "success")
    return redirect(url_for("admin_opportunities", show="pending"))


@app.route("/admin/scholarship-interest")
@permission_required("view_applications")
def admin_scholarship_interest():
    """Who is following which scholarship. A student's own record; never an application."""
    q = request.args.get("q", "").strip()[:120]
    status = request.args.get("status") if request.args.get("status") in scholarships_lib.INTEREST_STATUSES else ""
    rows = [dict(r) for r in g.db.execute(
        """SELECT i.status, i.created_at, i.updated_at, o.id AS opp_id, o.title, org.name AS org_name, s.id AS student_id, s.full_name,
                  COALESCE(s.registration_country, s.country) AS country, u.email
           FROM scholarship_interests i JOIN funding_opportunities o ON o.id=i.opportunity_id JOIN funding_programs p ON p.id=o.program_id
           JOIN organizations org ON org.id=p.organization_id JOIN students s ON s.id=i.student_id JOIN users u ON u.id=s.user_id
           ORDER BY i.updated_at DESC LIMIT 1000""")]
    top = g.db.execute("""SELECT o.title, COUNT(*) AS n FROM scholarship_interests i JOIN funding_opportunities o ON o.id=i.opportunity_id
                          GROUP BY o.id ORDER BY n DESC, o.title LIMIT 5""").fetchall()
    rows = [r for r in rows if (not status or r["status"] == status)
            and all(w in f"{r['title']} {r['org_name']} {r['full_name']} {r['email']}".lower() for w in q.lower().split())]
    return render_template("admin/scholarship_interest.html", rows=rows, q=q, status=status, statuses=scholarships_lib.INTEREST_STATUSES, top=top)


@app.route("/admin/organizations/<int:org_id>/programs", methods=["POST"])
@permission_required("manage_content")
def admin_add_program(org_id):
    name = request.form.get("name", "").strip()
    org = g.db.execute("SELECT id FROM organizations WHERE id=?", (org_id,)).fetchone()
    if not org or not name:
        abort(404)
    exists = g.db.execute("SELECT id FROM funding_programs WHERE organization_id=? AND lower(name)=lower(?)", (org_id, name)).fetchone()
    if exists:
        flash("That programme is already listed for this organization.", "warning")
    else:
        g.db.execute("INSERT INTO funding_programs (organization_id, name, description) VALUES (?, ?, ?)",
                     (org_id, name, request.form.get("description", "").strip() or None))
        g.db.commit()
        flash("Funding programme added. Add an opportunity only after checking its official details.", "success")
    return redirect(url_for("admin_organizations"))


@app.route("/admin/opportunities/<int:opp_id>/edit", methods=["GET", "POST"])
@permission_required("manage_content")
def admin_edit_opportunity(opp_id):
    db = g.db
    opp = db.execute("SELECT * FROM funding_opportunities WHERE id=?", (opp_id,)).fetchone()
    if not opp:
        abort(404)
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        application_url = request.form.get("application_url", "").strip()
        if not title or (application_url and not _valid_http_url(application_url)):
            flash("A title and valid official application URL are required.", "danger")
            return redirect(url_for("admin_edit_opportunity", opp_id=opp_id))
        method = request.form.get("application_method") or opp["application_method"]
        if method not in ("Partner Application", directory.EXTERNAL_METHOD, "Funding Match"):
            method = opp["application_method"]
        opens, closes = (request.form.get(k, "").strip() for k in ("open_date", "close_date"))
        try:
            for value in filter(None, (opens, closes)):
                date.fromisoformat(value)
        except ValueError:
            flash("Enter valid opening and closing dates.", "danger")
            return redirect(url_for("admin_edit_opportunity", opp_id=opp_id))
        if (opens and closes and closes < opens) or (method == directory.EXTERNAL_METHOD and not application_url):
            flash("Check the dates, and add the official application link for a scholarship on another website.", "danger")
            return redirect(url_for("admin_edit_opportunity", opp_id=opp_id))
        org_id = db.execute("SELECT organization_id FROM funding_programs WHERE id=?", (opp["program_id"],)).fetchone()[0]
        twin = scholarships_lib.find_duplicate(db, org_id, title, opp_id)
        if twin and scholarships_lib.same_title(title) != scholarships_lib.same_title(opp["title"]):
            flash(f"This provider already has “{twin['title']}”.", "warning")
            return redirect(url_for("admin_edit_opportunity", opp_id=opp_id))
        level = request.form.get("funding_level") if request.form.get("funding_level") in scholarships_lib.FUNDING_LEVELS else None
        image_path = opp["image_path"]
        try:
            uploaded = request.files.get("image")
            new_image = _store_provider_upload(uploaded, OPPORTUNITY_IMAGE_DIR,
                                               PROVIDER_IMAGE_EXTENSIONS, MAX_PROVIDER_IMAGE_BYTES,
                                               validate_image=True)
            if new_image:
                image_path = "media/opportunities/" + new_image
        except ValueError as exc:
            flash(str(exc), "danger")
            return redirect(url_for("admin_edit_opportunity", opp_id=opp_id))
        db.execute(
            """UPDATE funding_opportunities SET title=?, funding_type=?, description=?, amount=?, coverage=?,
               eligible_countries=?, education_levels=?, fields=?, study_destination=?, eligibility_notes=?,
               requirements=?, required_documents=?, open_date=?, close_date=?, application_url=?, image_path=?,
               is_featured=?, application_method=?, fully_funded=?, timing_note=?, funding_level=?, application_instructions=?,
               verification_status='Pending', last_verified_date=NULL, verification_source=NULL
               WHERE id=?""",
            (title, request.form.get("funding_type", "Scholarship").strip(),
             request.form.get("description", "").strip() or None, request.form.get("amount", "").strip() or None,
             request.form.get("coverage", "").strip() or None, request.form.get("eligible_countries", "").strip() or None,
             request.form.get("education_levels", "").strip() or None, request.form.get("fields", "").strip() or None,
             request.form.get("study_destination", "").strip() or None, request.form.get("eligibility_notes", "").strip() or None,
             request.form.get("requirements", "").strip() or None, request.form.get("required_documents", "").strip() or None,
             request.form.get("open_date", "").strip() or None, request.form.get("close_date", "").strip() or None,
             application_url or None, image_path, 1 if request.form.get("is_featured") else 0, method,
             1 if (level == scholarships_lib.FULL or (not level and request.form.get("fully_funded"))) else 0,
             request.form.get("timing_note", "").strip()[:500] or None, level,
             (request.form.get("application_instructions", opp["application_instructions"] or "")).strip()[:2000] or None, opp_id),
        )
        audit_admin_action(db, "opportunity_updated", title, "Funding opportunity updated", {"id": opp_id})
        db.commit()
        flash("Opportunity updated and returned to Pending Verification because its details changed.", "success")
        return redirect(url_for("admin_opportunities"))
    return render_template("admin/opportunity_edit.html", opp=opp, states=scholarships_lib.CONFIRMABLE, funding_levels=scholarships_lib.FUNDING_LEVELS,
                           confirmation_days=scholarships_lib.CONFIRMATION_DAYS, shown_status=scholarships_lib.status_for(dict(opp), _nairobi_today()),
                           interested=db.execute("SELECT status, COUNT(*) AS n FROM scholarship_interests WHERE opportunity_id=? GROUP BY status", (opp_id,)).fetchall(),
                           categories=directory.SCHOLARSHIP_CATEGORIES + FUNDING_CATEGORIES)


@app.route("/admin/opportunities/<int:opp_id>/dates", methods=["POST"])
@permission_required("manage_content")
def admin_opportunity_dates(opp_id):
    """New dates or status for a scholarship, checked against the provider's own information today. The record keeps its
    verification; everything else is changed on the full form."""
    db = g.db
    opp = db.execute("SELECT * FROM funding_opportunities WHERE id=?", (opp_id,)).fetchone()
    if not opp:
        abort(404)
    back = redirect(url_for("admin_edit_opportunity", opp_id=opp_id))
    opens, closes = (request.form.get(k, "").strip() for k in ("open_date", "close_date"))
    state, source = request.form.get("application_state", ""), request.form.get("verification_source", "").strip()
    try:
        for value in filter(None, (opens, closes)):
            date.fromisoformat(value)
    except ValueError:
        flash("Enter valid opening and closing dates.", "danger")
        return back
    today = _nairobi_today().isoformat()
    if opens and closes and closes < opens:
        flash("The closing date cannot be before the opening date.", "danger")
    elif state and state not in scholarships_lib.CONFIRMABLE:
        abort(400)
    elif not _valid_http_url(source):
        flash("Add the provider's page where you checked this. Only staff can see it.", "danger")
    elif state == scholarships_lib.OPEN and (closes and closes < today or opens and opens > today):
        flash("These dates do not match OPEN. Correct the dates or the status.", "danger")
    else:
        db.execute("""UPDATE funding_opportunities SET open_date=?, close_date=?, application_state=?, state_confirmed_on=?, timing_note=?,
                             verification_source=?, last_verified_date=CASE WHEN verification_status='Verified' THEN ? ELSE last_verified_date END WHERE id=?""",
                   (opens or None, closes or None, state or None, today if state else None, request.form.get("timing_note", "").strip()[:500] or None,
                    source, today, opp_id))
        audit_admin_action(db, "opportunity_dates_updated", opp["title"], "Dates and status checked",
                           {"opens": opens, "closes": closes, "status": state or "from dates", "source": source})
        db.commit()
        flash("Dates and status saved.", "success")
    return back


@app.route("/admin/opportunities/<int:opp_id>/restore", methods=["POST"])
@permission_required("manage_content")
def admin_restore_opportunity(opp_id):
    """An archived record comes back as Pending, so it is checked again before students see it."""
    row = g.db.execute("SELECT title FROM funding_opportunities WHERE id=? AND archived_at IS NOT NULL", (opp_id,)).fetchone()
    if not row:
        abort(404)
    g.db.execute("""UPDATE funding_opportunities SET archived_at=NULL, is_open=1, verification_status='Pending', last_verified_date=NULL,
                           verification_source=NULL WHERE id=?""", (opp_id,))
    audit_admin_action(g.db, "opportunity_restored", row["title"], "Restored for checking")
    g.db.commit()
    flash("Restored as Pending. Verify it before students can see it.", "success")
    return redirect(url_for("admin_opportunities", show="pending"))


@app.route("/admin/opportunities/<int:opp_id>/toggle", methods=["POST"])
@permission_required("manage_content")
def admin_toggle_opportunity(opp_id):
    row = g.db.execute("SELECT id, is_open, archived_at FROM funding_opportunities WHERE id=?", (opp_id,)).fetchone()
    if not row:
        abort(404)
    if row["archived_at"]:
        flash("Archived opportunities cannot be reopened. Restore them through an administrator review.", "warning")
    else:
        g.db.execute("UPDATE funding_opportunities SET is_open=? WHERE id=?", (0 if row["is_open"] else 1, opp_id))
        g.db.commit()
        flash("Opportunity status updated.", "success")
    return redirect(url_for("admin_opportunities"))


@app.route("/admin/opportunities/<int:opp_id>/verify", methods=["POST"])
@permission_required("manage_content")
def admin_verify_opportunity(opp_id):
    row = g.db.execute("""SELECT o.id, o.application_url, org.verification_status AS provider_status,
                                  org.verification_date, org.verification_source, org.website_url
                           FROM funding_opportunities o JOIN funding_programs p ON p.id=o.program_id
                           JOIN organizations org ON org.id=p.organization_id WHERE o.id=?""", (opp_id,)).fetchone()
    source = request.form.get("verification_source", "").strip()
    if not row:
        abort(404)
    if (row["provider_status"] != "Verified" or not row["verification_date"] or
            not _valid_http_url(row["website_url"]) or not _valid_http_url(row["verification_source"]) or
            not _valid_http_url(row["application_url"]) or not _valid_http_url(source)):
        flash("Verify the provider first and supply valid official opportunity and verification-source URLs.", "danger")
    else:
        g.db.execute("UPDATE funding_opportunities SET verification_status='Verified', last_verified_date=?, verification_source=? WHERE id=?",
                     (date.today().isoformat(), source, opp_id))
        audit_admin_action(g.db, "opportunity_verified", str(opp_id), "Checked against the official source", {"source": source})
        g.db.commit()
        flash("Opportunity verification date and official source recorded.", "success")
    return redirect(url_for("admin_opportunities"))


@app.route("/admin/opportunities/<int:opp_id>/archive", methods=["POST"])
@permission_required("manage_content")
def admin_archive_opportunity(opp_id):
    row = g.db.execute("SELECT id FROM funding_opportunities WHERE id=?", (opp_id,)).fetchone()
    if not row:
        abort(404)
    g.db.execute("UPDATE funding_opportunities SET is_open=0, archived_at=CURRENT_TIMESTAMP WHERE id=?", (opp_id,))
    audit_admin_action(g.db, "opportunity_archived", str(opp_id), "Funding opportunity archived")
    g.db.commit()
    flash("Opportunity archived.", "success")
    return redirect(url_for("admin_opportunities"))


@app.route("/admin/banks", methods=["GET", "POST"])
@permission_required("manage_content")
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


# =======================================================================
# VERSION & ERROR HANDLERS
# =======================================================================
@app.route("/healthz")
def healthz():
    """For the hosting platform: the site, its database and its private storage work. Shows no details."""
    try:
        g.db.execute("SELECT 1 FROM app_settings LIMIT 1").fetchone()
        ok = os.access(UPLOAD_ROOT, os.W_OK)
    except sqlite3.Error:
        ok = False
    return {"status": "ok" if ok else "unavailable"}, 200 if ok else 503, {"Cache-Control": "no-store"}


@app.route("/robots.txt")
def robots_txt():
    return seo.robots(), 200, {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "public, max-age=3600"}


@app.route("/sitemap.xml")
def sitemap_xml():
    """Public pages only. Universities are listed when there is more to read than a name and a website."""
    entries = [(url_for(e), None) for e in seo.PAGES if e != "compare_applications"]
    entries += [(url_for("compare_applications", slug=pathways.PATHWAYS[c]["slug"]), None) for c in pathways.PATHWAY_ORDER]
    entries += [(url_for("scholarship_detail", opp_id=s["id"]), None) for s in _open_scholarships()]
    entries += [(url_for("scholarship_provider", org_id=r["id"]), None) for r in _provider_rows() if r["scholarships"] or r["levels"]]
    for c in _country_pages().values():  # every page of each country list, so each listed university is a few links away
        address = url_for("university_country", slug=c["slug"])
        entries += [(address + (f"?page={n}" if n > 1 else ""), c["changed"]) for n in range(1, _pages_of(c["total"], COUNTRY_PAGE_SIZE) + 1)]
    entries += [(url_for("university_detail", university_id=r["id"]), r["updated_at"]) for r in g.db.execute(
        f"""SELECT id, updated_at FROM universities WHERE is_active=1 AND {directory.DETAILED_SQL} ORDER BY id LIMIT 45000""")]
    return seo.sitemap(entries), 200, {"Content-Type": "application/xml; charset=utf-8", "Cache-Control": "public, max-age=3600"}


@app.route("/version")
def version():
    lines = [APP_NAME, f"Version: {APP_VERSION}", "Status: Running"]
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


# ---------------------------------------------------------------------
# Student applications: University Admission, Education Funding, or Both -
# one application for each opportunity, with a shared personal/academic profile.
# ---------------------------------------------------------------------
APPLICATION_UPLOAD_DIR = os.path.join(UPLOAD_ROOT, "student_applications")
os.makedirs(APPLICATION_UPLOAD_DIR, mode=0o700, exist_ok=True)

# Field-name catalogue. Keys from earlier releases are kept so that existing
# answers stay attached to the same questions; inactive keys are never deleted
# from stored applications.
APP_FIELDS = {
 "personal": ["Full Legal Name","National ID Number","Date of Birth","Country of Birth","Citizenship","Country of Residence","Phone Number with Country Code","Email Address","Residential Address","Gender (optional)"],
 "education_funding": ["Current or Previous Institution","Country of Institution","University Selection","Education Level","Secondary School Qualifications","Course/Programme","Field of Study","Current Year of Study","Expected Graduation Year"],
 "funding_requirements": ["Tuition Fees","Accommodation","Living Expenses","Books and Learning Materials","Transportation","Research Expenses","Technology and Equipment","Other Educational Expenses","Estimated Total Education Cost","Amount Requested","Currency","Other Funding Requirements"],
 "financial": ["Household Financial Situation","Main Source of Financial Support","Parent/Guardian Occupation (optional)","Number of Household Dependants","Annual Household Income (optional)","Funding Already Received","Existing Scholarships or Sponsorships"],
 "funding_preferences": ["Education Preferences (select all that apply)","Funding Types (select all that apply)","Preferred Regions (select all that apply)"],
 "international_academic": ["Current/Previous School or Institution","Country of Institution","University Selection","Highest Education Level","Secondary School Qualifications","Current Course or Programme","Field of Study","Expected Graduation Year"],
 "study_plans": ["Intended Country of Study","Preferred University/Institution","Alternative University (optional)","Other Preferred Universities","Intended Course","Field of Study","Intended Intake","Intended Start Year","Study Duration","Mode of Study","Admission Status"],
 "study_finances": ["Estimated Tuition Fees","Estimated Accommodation Costs","Estimated Living Expenses","Estimated Transportation Costs","Total Estimated Study Cost","Available Financial Support","Sponsorship Status","Accommodation Arrangements","Currency"],
 "readiness": ["Do you have a valid passport?","Passport Expiry Date","English Language Proficiency","IELTS Status","TOEFL Status","Other Language Qualifications","Previous International Study Experience","Accommodation Status","Additional Information"],
 "funding_statement": ["Personal Statement / Education and Funding Goals"],
 "international_statement": ["International Study Goals and Personal Statement"]
}
APP_FIELDS["combined_academic"] = [
 "Current or Previous Institution","Country of Institution","University Selection","Education Level",
 "Secondary School Qualifications","Course/Programme","Field of Study","Current Year of Study",
 "Expected Graduation Year"]
APP_FIELDS["step_choices"] = ["Country of Institution","University Selection","Course/Programme","Intended Study Level","Mode of Study","Intended Intake Month","Intended Intake Year"]
APP_FIELDS["step_personal"] = ["Full Legal Name","National ID Number","Date of Birth","Gender (optional)","Citizenship","Country of Residence","Phone Number with Country Code","Email Address","Residential Address"]
APP_FIELDS["step_academic"] = ["Current Education Status"] + list(pathways.ACADEMIC_FIELDS)
APP_FIELDS["step_funding"] = ["Type of Financial Assistance Requested","Other Funding Purpose","Preferred Study Level","Study Destination","Amount Requested","Currency","Household Financial Situation","Main Source of Financial Support","Parent/Guardian Occupation (optional)","Number of Household Dependants","Annual Household Income (optional)","Funding Already Received","Existing Scholarships or Sponsorships"]

FIELD_LABELS = {
    "Course/Programme": "Intended Programme / Course",
    "Citizenship": "Nationality",
    "Country of Institution": "Country of the University",
    "University Selection": "University",
    "Current or Previous Institution": "Current / Most Recent Institution",
    "Current Institution Country": "Country of Current Institution",
    "Current Institution Campus": "Campus / Location",
    "Current Course or Programme": "Current Course / Programme",
    "Current Year of Study": "Current Academic Year",
    "Type of Financial Assistance Requested": "What you need funding for",
    "Other Funding Purpose": "Other purpose",
    "Study Destination": "Country where you study or want to study",
    "Education Level": "Current Level of Education",
}
PERSONAL_REQUIRED = ["Full Legal Name","National ID Number","Date of Birth","Citizenship","Country of Residence",
                     "Phone Number with Country Code","Email Address","Residential Address"]
STUDY_LEVELS = pathways.STUDY_LEVELS
STUDY_MODES = ["Full-time","Part-time","Online","Hybrid"]
RETIRED_FIELDS = ("Academic Performance/GPA", "Grading System", "University Education History",
                  "Additional Academic Information", "Explanation of Financial Need")
# Profile keys stored in dedicated students columns; everything else goes to students.profile_json.
PROFILE_COLUMNS = {"Full Legal Name": "full_name", "Phone Number with Country Code": "phone",
                   "Country of Residence": "country", "Citizenship": "citizenship", "Date of Birth": "date_of_birth",
                   "Gender (optional)": "gender", "Education Level": "education_level",
                   "Current or Previous Institution": "institution", "Field of Study": "field_of_study",
                   "Current Year of Study": "year_of_study"}
PROFILE_KEYS = APP_FIELDS["step_personal"] + APP_FIELDS["step_academic"] + ["Institution Not Listed"]


def _application_email(student_id, subject, message):
    """Send a minimal non-submission notification; never include private application contents."""
    row=g.db.execute("SELECT u.email FROM users u JOIN students s ON s.user_id=u.id WHERE s.id=?",
                     (student_id,)).fetchone()
    if row and row["email"]:
        try:
            email_lib.send_later(row["email"], subject, message, direct=app.testing)
        except Exception:
            app.logger.warning("Application notification email could not be sent.")


def _compose_application_confirmation_email(db, kind, student_id):
    """Compose a minimal confirmation for one saved application submission revision."""
    parts = kind.split(":")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        raise ValueError("Invalid application confirmation identity")
    row = db.execute("""SELECT u.email FROM student_applications a
                        JOIN students s ON s.id=a.student_id JOIN users u ON u.id=s.user_id
                        WHERE a.id=? AND a.student_id=?""", (int(parts[1]), student_id)).fetchone()
    if row is None or not row["email"]:
        raise ValueError("Application confirmation recipient is unavailable")
    subject = "Africa ScholarBridge application received"
    message = "Your application has been received. Sign in to your Africa ScholarBridge dashboard to review its status."
    return row["email"], subject, message, None


def _deliver_email(kind, student_id, again=False):
    """Send one message that is recorded in the outbox. Runs in the email queue, outside a request."""
    if kind == welcome_email.KIND:
        return welcome_email.deliver(get_db, app.jinja_env, seo.site_url(), student_id, again=again)
    if kind.startswith("admission_letter:"):
        return outbox.deliver(get_db, kind, student_id, lambda db: _compose_letter_email(db, kind, student_id), again=again)
    if kind.startswith("application_confirmation:"):
        return outbox.deliver(get_db, kind, student_id,
                              lambda db: _compose_application_confirmation_email(db, kind, student_id), again=again)
    return False


def _queue_email(kind, student_id, again=False):
    email_lib.run_later(_deliver_email, kind, student_id, again, direct=app.testing)


def _send_welcome_email(student_id):
    _queue_email(welcome_email.KIND, student_id)


LETTER_EMAIL_SUBJECT = "Congratulations! Your University Admission Letter Is Available"


def _compose_letter_email(db, kind, student_id):
    """The letter itself is never attached: the student opens it after logging in."""
    row = db.execute("""SELECT u.email, s.full_name, un.name FROM university_admission_letters l JOIN student_applications a ON a.id=l.application_id
                        JOIN students s ON s.id=a.student_id JOIN users u ON u.id=s.user_id LEFT JOIN universities un ON un.id=l.university_id
                        WHERE l.id=? AND l.status='Active' AND s.id=?""", (int(kind.split(":")[1]), student_id)).fetchone()
    if row is None:
        raise outbox.NotNeeded("withdrawn")
    values = {"name": row[1], "university": row[2] or "your university", "site_url": seo.site_url()}
    return (row[0], LETTER_EMAIL_SUBJECT, app.jinja_env.get_template("email/admission_letter.txt").render(values),
            app.jinja_env.get_template("email/admission_letter.html").render(values))


def _staff_email(subject, message):
    """Tell the team by email that something waits for them. Never includes student details."""
    to = (os.environ.get("STAFF_NOTIFICATION_EMAIL") or os.environ.get("ADMIN_EMAIL") or "").strip()
    if to and email_lib.is_configured():
        email_lib.send_later(to, "Africa ScholarBridge: " + subject, message, direct=app.testing)


# Pages about one application. Their addresses always name it (?application=<id>), so a form can only ever change the
# application it was opened for, also with several browser tabs open.
_APPLICATION_PAGES = {"dashboard", "application", "application_form", "application_autosave", "application_documents_step", "application_upload",
                      "application_document_remove", "application_bank", "application_review", "application_submit", "application_withdraw",
                      "application_restart", "application_dashboard", "travel_documents", "my_admission", "my_admission_acknowledge",
                      "visa_guidance", "my_visa_progress", "university_add_alternative"}


@app.url_defaults
def _name_the_application(endpoint, values):
    if endpoint in _APPLICATION_PAGES and g.get("application_id"):
        values.setdefault("application", g.application_id)


def _student_applications(student_id):
    """Every application of this student (at most one for each opportunity), the one used last first."""
    return g.db.execute("SELECT id, reference, pathway, status, submitted_at FROM student_applications WHERE student_id=? ORDER BY updated_at DESC, id DESC",
                        (student_id,)).fetchall()


def _use_application(application_id):
    """The application this request, and the next pages without one in their address, are about."""
    g.application_id = application_id
    if session.get("application_id") != application_id:
        session["application_id"] = application_id


def _current_application_id(student_id, changing=None):
    """The application named in the address (only the student's own), else the only one, else the one opened last.
    A change without a named application is refused when the student has several: it is never guessed."""
    ids = [a["id"] for a in _student_applications(student_id)]
    asked = request.args.get("application", "")
    if g.get("application_id") in ids:
        return g.application_id
    if asked and request.endpoint in _APPLICATION_PAGES | {"my_dashboard"}:
        if not asked.isdigit() or int(asked) not in ids:
            abort(404)
        _use_application(int(asked))
        return g.application_id
    if not ids:
        return None
    if changing is None:
        changing = request.method == "POST" and request.endpoint in _APPLICATION_PAGES
    if changing and len(ids) > 1:
        flash("You have more than one application. Open the one you want to change.", "warning")
        abort(redirect(url_for("my_dashboard")))
    g.application_id = session["application_id"] if session.get("application_id") in ids else ids[0]
    return g.application_id


def _get_student_application(student_id):
    """The application this page is about, or None when the student has none."""
    current = _current_application_id(student_id)
    return _application_row(current) if current else None


def _application_for(student, pathway):
    """The student's application for one opportunity, or None. Applications for other opportunities never matter."""
    row = g.db.execute("SELECT id FROM student_applications WHERE student_id=? AND pathway=?", (student["id"], pathway)).fetchone() if student else None
    return _application_row(row["id"]) if row else None


def _already_applied(record):
    """Asked for an opportunity the student has already applied for: show that application."""
    _use_application(record["id"])
    flash(f"You have already applied for {pathways.pathway_label(record['pathway'])} ({record['reference']}). Its status is shown below. "
          "You can still apply for the other opportunities.", "info")
    return redirect(url_for("dashboard"))


def _opportunities(student):
    """The three opportunities for the dashboard, each with the student's own application, if there is one."""
    cards = []
    for code in pathways.PATHWAY_ORDER:
        info, record = pathways.PATHWAYS[code], _application_for(student, code)
        card = dict(slug=info["slug"], name=info["short"], title=info["title"], text=info["description"], application=record,
                    url=url_for("apply_education_funding") if code == "funding" else url_for("apply_start_direct", slug=info["slug"]), button="Start application", status="Not started", tone="light border", open=False)
        if record is not None:
            documents = g.db.execute("SELECT * FROM application_documents WHERE application_id=?", (record["id"],)).fetchall()
            summary = _applicant_summary(record, documents)
            card.update(status="Withdrawn" if record["status"] == funding.STATUS_WITHDRAWN else summary["simple_status"],
                        tone="secondary" if record["status"] == funding.STATUS_WITHDRAWN else summary["status_tone"], open=_student_can_edit(record),
                        view_url=url_for("dashboard", application=record["id"]),
                        url=_resume_url(record) if _student_can_edit(record) else
                        url_for("application_dashboard" if record["status"] == funding.STATUS_WITHDRAWN else "dashboard", application=record["id"]),
                        button="Continue application" if record["status"] == funding.STATUS_DRAFT else "Update application" if _student_can_edit(record)
                        else "View or reopen" if record["status"] == funding.STATUS_WITHDRAWN else "View application")
        cards.append(card)
    return cards


def _application_row(application_id):
    return g.db.execute(
        """SELECT a.*, u.name AS university_name, u.country AS university_country, u.programmes AS university_programmes,
                  o.title AS opportunity_title
           FROM student_applications a
           LEFT JOIN universities u ON u.id = a.university_id
           LEFT JOIN funding_opportunities o ON o.id = a.opportunity_id
           WHERE a.id=?""", (application_id,)).fetchone()


def _clean_application_payload(raw_json):
    """Drop only the explicitly retired education/financial fields from legacy drafts."""
    payload = json.loads(raw_json or "{}")
    for retired_field in RETIRED_FIELDS:
        payload.pop(retired_field, None)
    if payload.get("Intended Study Level") in pathways.LEGACY_STUDY_LEVELS:
        payload["Intended Study Level"] = pathways.LEGACY_STUDY_LEVELS[payload["Intended Study Level"]]
    if payload.get("Education Level"):
        payload["Education Level"] = pathways.normalise_level(payload["Education Level"])
    return payload


# ---- shared applicant profile ---------------------------------------------
def _student_profile(student):
    try:
        extra = json.loads(student["profile_json"] or "{}")
    except (ValueError, TypeError):
        extra = {}
    profile = dict(extra)
    for key, column in PROFILE_COLUMNS.items():
        if student[column]:
            profile[key] = student[column]
    user = g.db.execute("SELECT email FROM users WHERE id=?", (student["user_id"],)).fetchone()
    if user and not profile.get("Email Address"):
        profile["Email Address"] = user["email"]
    if profile.get("Education Level"):
        profile["Education Level"] = pathways.normalise_level(profile["Education Level"])
    return profile


def _save_profile(student_id, values):
    """Write shared personal/academic answers to the applicant's profile."""
    row = g.db.execute("SELECT profile_json FROM students WHERE id=?", (student_id,)).fetchone()
    try:
        extra = json.loads((row["profile_json"] if row else None) or "{}")
    except ValueError:
        extra = {}
    sets, args = [], []
    for key, value in values.items():
        if key not in PROFILE_KEYS:
            continue
        column = PROFILE_COLUMNS.get(key)
        if column:
            if column == "full_name" and not value:
                continue
            sets.append(f"{column}=?")
            args.append(value or None)
        else:
            extra[key] = value
    sets.append("profile_json=?")
    args.append(json.dumps(extra, ensure_ascii=False))
    g.db.execute(f"UPDATE students SET {', '.join(sets)} WHERE id=?", args + [student_id])


def _prefill_from_profile(student, data):
    for key, value in _student_profile(student).items():
        if value and not data.get(key):
            data[key] = value
    return data


# ---- application state -----------------------------------------------------
def _bank_row(application_id):
    return g.db.execute("SELECT * FROM student_bank_details WHERE student_application_id=?",
                        (application_id,)).fetchone()


def _uploaded_document_keys(application_id):
    rows = g.db.execute("SELECT document_key, stored_name FROM application_documents WHERE application_id=?",
                        (application_id,)).fetchall()
    return {r["document_key"] for r in rows
            if r["stored_name"] and os.path.isfile(os.path.join(APPLICATION_UPLOAD_DIR, r["stored_name"]))}


def _funding_choices(application_id):
    rows = g.db.execute(
        """SELECT o.*, org.name AS org_name FROM application_funding_choices c
           JOIN funding_opportunities o ON o.id=c.opportunity_id
           JOIN funding_programs p ON p.id=o.program_id JOIN organizations org ON org.id=p.organization_id
           WHERE c.application_id=? ORDER BY c.id""", (application_id,)).fetchall()
    return [_apply_annual_opportunity_cycle(r) for r in rows]


def _doc_requirements(record, data=None):
    data = data if data is not None else _clean_application_payload(record["data_json"])
    rules = _rules(record)
    if not pathways.has_admission(record["pathway"]):
        return pathways.document_requirements(record["pathway"], data, earlier_rules=_earlier_rules(record), rules=rules)
    travel = _travel_row(record["student_id"])
    return pathways.document_requirements(record["pathway"], data, travel_stage=_travel_stage(record),
                                          visa_needed=not travel or travel["visa_status"] != journey.VISA_NOT_NEEDED,
                                          earlier_rules=_earlier_rules(record), travel_required=_travel_rules(record), rules=rules)


def _rules(record):
    """The document rules this application follows: the current ones while it is a draft, afterwards the ones it was
    submitted under (0 before v18)."""
    return pathways.DOCUMENT_RULES if record["status"] == funding.STATUS_DRAFT else record["document_rules"] or 0


def _travel_required(record):
    """Passport and visa uploads that must be there before this application can be submitted (pathways.TRAVEL_RULES)."""
    return pathways.travel_documents_for(record["pathway"], _rules(record))


def _travel_rules(record):
    """True when the university part of this application needs a passport (submitted since v20)."""
    return pathways.has_admission(record["pathway"]) and (
        record["status"] == funding.STATUS_DRAFT or (record["document_rules"] or 0) >= 20)


def _placement_waits(record):
    """Combined applications submitted under the v20 to v25 rules: only the university part waits for passport and visa."""
    return record["pathway"] == "both" and _travel_rules(record) and not _travel_required(record)


def _placement_blocked(record):
    """v25: labels of the passport and visa copies the placement still needs before it is prepared for or sent to a
    university. The funding part of a combined application is never affected."""
    if not _travel_rules(record):
        return []
    rows = {r["document_key"]: r["status"] for r in g.db.execute(
        "SELECT document_key, status FROM application_documents WHERE application_id=?", (record["id"],))}
    # v26.1: a student visa never holds up the university part; it follows the offer.
    return [pathways.DOCUMENT_CATALOGUE["passport"][0]] if rows.get("passport", "Rejected") == "Rejected" else []


def _travel_documents_missing(record):
    """Labels of the passport and visa copies that still block this application."""
    unusable = _unusable_documents(record)
    uploaded = _uploaded_document_keys(record["id"])
    return [pathways.DOCUMENT_CATALOGUE[k][0] for k in _travel_required(record) if k not in uploaded or k in unusable]


def _unusable_documents(record, data=None):
    """{document key: what to do} for uploads that cannot be used to submit: rejected by staff, expired since the
    upload, or checked against a name or date of birth that was changed afterwards."""
    data = data if data is not None else _clean_application_payload(record["data_json"])
    today, problems = _nairobi_today().isoformat(), {}
    for d in g.db.execute("SELECT * FROM application_documents WHERE application_id=?", (record["id"],)):
        label = pathways.DOCUMENT_CATALOGUE.get(d["document_key"], (d["document_key"],))[0]
        if d["status"] == "Rejected":
            problems[d["document_key"]] = f"{label}: our staff asked for a new copy. Replace it"
        elif d["document_key"] not in pathways.TRAVEL_DOCUMENTS:
            continue
        elif d["record_expires"] and d["record_expires"] < today:
            problems[d["document_key"]] = f"{label}: the document you uploaded has expired. Upload a current one"
        elif d["checked_holder"] and d["status"] != "Verified" and d["checked_holder"] != _holder(data):
            problems[d["document_key"]] = (f"{label}: your name or date of birth changed after you uploaded it. "
                                           "Upload it again so we can check it")
    return problems


def _holder(data):
    """Who an uploaded passport or visa was checked against, as one value that only tells whether something changed."""
    text = "|".join(" ".join(sorted((data.get(k) or "").lower().split())) for k in ("Full Legal Name", "Date of Birth"))
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _earlier_rules(record):
    """Applications submitted before v18 are never asked again for documents that were optional then."""
    return record["status"] != funding.STATUS_DRAFT and record["document_rules"] is None


def _travel_stage(record):
    """Passport and visa are needed after the admission offer, or earlier when staff ask for them."""
    return pathways.has_admission(record["pathway"]) and (
        record["admission_status"] in pathways.ADMISSION_ACCEPTED or bool(record["travel_requested_at"]))


def _doc_checklist(record, data=None):
    """(key, label, requirement) - shape used by templates."""
    return [(k, label, req) for k, label, _h, req in _doc_requirements(record, data)]


def _application_steps(record):
    return pathways.steps_for(record["pathway"])


# Owner's decision: the largest amount a student can request, in Kenya shillings. In any other currency the limit
# is what KES 100,000 is worth (v20, see currency_limits.py).
MAX_AMOUNT_REQUESTED = 100_000


def _amount_limits():
    """{currency: largest amount}, for every currency that has an exchange rate."""
    return currency_limits.limits(MAX_AMOUNT_REQUESTED, currency_limits.load(g.db)[0])


def _amount_error(text, currency):
    """Message for a requested amount that cannot be used, or None."""
    try:
        cents = funding.parse_amount(str(text).replace(",", ""))
    except ValueError:
        return "Requested amount must be a number, for example 50000."
    if not currency:
        return "Choose the currency of the amount you are requesting."
    highest = _amount_limits().get(currency)
    if highest is None:
        return "Choose another currency for the amount you are requesting."
    if cents > highest * 100:
        return f"The most you can request is KES {MAX_AMOUNT_REQUESTED:,}" + (
            "." if currency == "KES" else f", which is {currency} {highest:,}.")
    return None


def _application_problems(record, data=None):
    """Everything still missing before final submission, keyed by step key."""
    data = data if data is not None else _clean_application_payload(record["data_json"])
    pathway = record["pathway"]
    problems = {}
    choice_problems = []
    if pathways.has_admission(pathway):
        if not record["university_id"]:
            choice_problems.append("Select the university you want to study at.")
        if not data.get("Course/Programme"):
            choice_problems.append("Select or enter your intended programme / course.")
        if not data.get("Intended Study Level"):
            choice_problems.append("Select your intended level of study.")
    if choice_problems:
        problems["choices"] = choice_problems
    missing = [FIELD_LABELS.get(n, n) for n in PERSONAL_REQUIRED if not data.get(n)]
    if missing:
        problems["personal"] = ["Complete: " + ", ".join(missing)]
    level = data.get("Education Level")
    academic = ["Current level of education" if n == "Education Level" else pathways.academic_label(level, n)
                for n in pathways.required_academic_fields(data, pathway) if not data.get(n)]
    academic_errors = pathways.validate_academic(data, _nairobi_today(), countries_lib.country_names())
    if academic or academic_errors:
        problems["academic"] = (["Complete: " + ", ".join(academic)] if academic else []) + academic_errors
    if pathways.has_funding(pathway):
        missing = [FIELD_LABELS.get(n, n) for n in pathways.FUNDING_REQUIRED if not data.get(n)]
        funding_problems = ["Complete: " + ", ".join(missing)] if missing else []
        amount_error = data.get("Amount Requested") and _amount_error(data["Amount Requested"], data.get("Currency"))
        if amount_error:
            funding_problems.append(amount_error)
        if funding_problems:
            problems["funding"] = funding_problems
    uploaded = _uploaded_document_keys(record["id"])
    requirements = _doc_requirements(record, data)
    missing_docs = pathways.missing_required_documents(requirements, uploaded)
    missing_docs += [pathways.DOCUMENT_CATALOGUE[k][0] for k in _travel_required(record)
                     if k not in uploaded and pathways.DOCUMENT_CATALOGUE[k][0] not in missing_docs]
    doc_problems = ["Upload: " + ", ".join(missing_docs)] if missing_docs else []
    needed = {k for k, _l, _h, req in requirements if req == pathways.REQUIRED} | set(_travel_required(record))
    doc_problems += [text for key, text in _unusable_documents(record, data).items() if key in needed and key in uploaded]
    if doc_problems:
        problems["documents"] = doc_problems
    if pathways.has_funding(pathway) and not banking.is_complete(_bank_row(record["id"])):
        problems["disbursement"] = ["Provide bank or mobile money details and confirm account ownership."]
    return problems


def _application_completion(record):
    steps = [k for k, _t in _application_steps(record) if k != "review"]
    problems = _application_problems(record)
    return round(100 * sum(1 for k in steps if k not in problems) / len(steps))


def _application_overview(record):
    bank = _bank_row(record["id"])
    allocation = funding.active_allocation(g.db, record["id"])
    disbursements = g.db.execute(
        "SELECT * FROM application_disbursements WHERE application_id=? AND status<>'Cancelled' ORDER BY id DESC",
        (record["id"],)).fetchall()
    latest = disbursements[0] if disbursements else None
    return {
        "completion": _application_completion(record),
        "data": _clean_application_payload(record["data_json"]),
        "bank": bank,
        "allocation": allocation,
        "disbursements": disbursements,
        "funding_status": funding.student_funding_status(bank, latest)
        if record["funding_status"] in pathways.FUNDING_ALLOCATABLE else None,
        "choices": _funding_choices(record["id"]),
        "cycle": _cycle_by_id(record["cycle_id"]),
        "next_cycle": None if record["cycle_id"] else (
            cycles_lib.active_cycle(_all_cycles(), _nairobi_today(), "funding" if pathways.has_funding(record["pathway"]) else "admission")
            or cycles_lib.next_cycle(_all_cycles(), _nairobi_today())),
        "progress": pathways.funding_progress(record),
        "progress_labels": pathways.FUNDING_PROGRESS,
        "disbursement_label": cycles_lib.disbursement_label,
        "letters_label": cycles_lib.letters_label,
    }


def _student_can_edit(record):
    return record is not None and record["status"] in funding.STUDENT_EDITABLE_STATUSES


def _bank_editable(record, bank):
    if record is None or record["status"] in (funding.STATUS_WITHDRAWN, funding.STATUS_REJECTED,
                                               funding.STATUS_CLOSED):
        return False
    if g.db.execute("SELECT 1 FROM application_disbursements WHERE application_id=? AND status<>'Cancelled' LIMIT 1",
                    (record["id"],)).fetchone():
        return False
    if bank is not None and bank["review_status"] == banking.REVIEW_VERIFIED:
        return False
    if bank is not None and bank["review_status"] == banking.REVIEW_CORRECTION:
        return True
    return _student_can_edit(record)


def _set_application_university(record_id, university_id, data):
    uni = g.db.execute("SELECT id, name, country FROM universities WHERE id=? AND is_active=1",
                       (university_id,)).fetchone()
    if not uni:
        return False
    data["Country of Institution"] = uni["country"]
    data["University Selection"] = uni["name"]
    g.db.execute("UPDATE student_applications SET university_id=?, data_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                 (uni["id"], json.dumps(data, ensure_ascii=False), record_id))
    return True


def _open_programme_options():
    return g.db.execute(
        """SELECT id, title FROM funding_opportunities WHERE archived_at IS NULL AND is_open=1
           ORDER BY title COLLATE NOCASE""").fetchall()


def _first_step_url(pathway):
    """v14: the first step after Application Type (the type is already chosen)."""
    return url_for("application_form", step="personal")


def _resume_url(record):
    """Continue Application: the first step that still needs something, else Review and Submit."""
    if record is None:
        return url_for("application_form", step="type")
    if not _student_can_edit(record):
        return url_for("dashboard", application=record["id"])
    problems = _application_problems(record)
    for key, _title in _application_steps(record):
        if key in problems:
            return url_for("application_form", step=key, application=record["id"])
    return url_for("application_review", application=record["id"])


def _component_defaults(pathway, status="Draft"):
    return (status if pathways.has_admission(pathway) else None,
            status if pathways.has_funding(pathway) else None)


def _record_history(application_id, status, note, component=None):
    g.db.execute("INSERT INTO application_status_history(application_id,status,note,actor_user_id,component) VALUES(?,?,?,?,?)",
                 (application_id, status, note or "", session.get("user_id"), component))


# ---- pathway selection -----------------------------------------------------
@app.route("/apply", methods=["GET", "POST"])
def apply_pathway():
    """v15 entry point with three options, each with its own workflow:
    University Admission and Both -> browse and select a university first; Education Funding -> straight
    to the funding application. v27.4.1: a student can apply for all three; each has its own application."""
    selection = dict(session.get("pending_selection") or {})
    student = current_student() if session.get("role") == "student" else None
    if request.method == "POST":
        slug = request.form.get("pathway", "")
        if slug not in pathways.SLUG_TO_CODE:
            flash("Choose what you would like to apply for.", "warning")
            return redirect(url_for("apply_pathway"))
        return _begin_pathway(pathways.SLUG_TO_CODE[slug], student, selection,
                              keep_university=request.form.get("keep_university") == "yes")
    university = g.db.execute("SELECT id, name, country FROM universities WHERE id=? AND is_active=1",
                              (selection.get("university_id"),)).fetchone() if selection.get("university_id") else None
    return render_template("applications/type_step.html", university=university,
                           mine={c["slug"]: c for c in _opportunities(student) if c["application"]} if student else {},
                           code_to_slug={v: k for k, v in pathways.SLUG_TO_CODE.items()})


# What each stage asks for, in the words of the form.
_STAGE_NEEDS = {
    "personal": "Full name, national ID number, date of birth, nationality, phone number, email and address.",
    "academic": "Your education level, school or university, year completed and results.",
    "choices": "The university and the course you want to study.",
    "funding": "What you need money for, the amount, and your bank or mobile money details for receiving it.",
    "documents": "Upload the documents listed above. Passports and visas are checked, and our staff review every copy.",
    "review": "Check your answers and submit.",
}


@app.route("/applications/compare")
@app.route("/applications/compare/<slug>")
def compare_applications(slug=None):
    """v23: read what each of the three applications needs and move between them. Looking changes nothing:
    a draft is started or changed only with the button on the page."""
    student = current_student() if session.get("role") == "student" else None
    if slug is None:
        latest = _get_student_application(student["id"]) if student else None
        slug = pathways.PATHWAYS[latest["pathway"]]["slug"] if latest is not None else "admission"
    if slug not in pathways.SLUG_TO_CODE:
        abort(404)
    pathway = pathways.SLUG_TO_CODE[slug]
    record = _application_for(student, pathway)
    uploaded = _uploaded_document_keys(record["id"]) if record is not None else set()
    data = _clean_application_payload(record["data_json"]) if record is not None else {}
    documents = [dict(key=k, label=label, help=text, required=req == pathways.REQUIRED, placement=req == pathways.FOR_PLACEMENT, have=k in uploaded)
                 for k, label, text, req in pathways.document_requirements(pathway, data) if req != pathways.NOT_APPLICABLE]
    slugs = [pathways.PATHWAYS[c]["slug"] for c in pathways.PATHWAY_ORDER]
    place = slugs.index(slug)
    titles = {pathways.PATHWAYS[c]["slug"]: pathways.PATHWAYS[c]["title"] for c in pathways.PATHWAY_ORDER}
    return render_template("applications/compare.html", slug=slug, info=pathways.PATHWAYS[pathway], application=record,
                           titles=titles,
                           is_draft=record is not None and record["status"] == funding.STATUS_DRAFT,
                           resume_url=_resume_url(record) if record is not None else None,
                           stages=[(t, _STAGE_NEEDS[k]) for k, t in pathways.stages_for(pathway)],
                           why_travel=pathways.WHY_TRAVEL[pathway], travel_labels=[pathways.DOCUMENT_CATALOGUE[k][0] for k in pathways.travel_documents_for(pathway)],
                           documents=sorted(documents, key=lambda d: (not d["required"], not d["placement"])), max_kes=MAX_AMOUNT_REQUESTED,
                           previous=slugs[place - 1] if place else None, next=slugs[place + 1] if place + 1 < len(slugs) else None)


def _begin_pathway(pathway, student, selection, keep_university=False):
    """Start one of the three workflows, or continue it (also used by the homepage buttons)."""
    record = _application_for(student, pathway)
    if record is not None and record["status"] != funding.STATUS_DRAFT:
        return _already_applied(record)
    selection = dict(selection, pathway=pathway, direct=True)
    if pathway == "funding":
        if not keep_university:
            selection.pop("university_id", None)
            selection.pop("programme", None)
    else:
        if not selection.get("university_id") and record is not None and record["university_id"]:
            selection["university_id"] = record["university_id"]  # already chosen: never asked again
        if not selection.get("university_id"):
            selection["select"] = True
            session["pending_selection"] = selection
            return redirect(url_for("universities", select=pathways.PATHWAYS[pathway]["slug"]))
    session["pending_selection"] = selection
    if student is None:
        flash("Create a free account (or log in). Your application then opens straight away.", "info")
        return redirect(url_for("register"))
    return redirect(url_for("application_start"))


@app.route("/application", methods=["GET", "POST"])
@login_required
def application():
    return redirect(_resume_url(_get_student_application(current_student()["id"])))


def _create_or_update_draft(student, record, pathway, university, opportunity, selection):
    """Create the draft for this opportunity (or add the chosen university to it) and keep it at Step 1."""
    db = g.db
    if record is None:
        ref = "ASB-" + datetime.utcnow().strftime("%Y%m") + "-" + secrets.token_hex(4).upper()
        data = _prefill_from_profile(student, {})
        admission_status, funding_status = _component_defaults(pathway)
        # One application for each opportunity: a second press of the button finds the first one.
        cur = db.execute(
            """INSERT INTO student_applications(student_id,reference,pathway,data_json,admission_status,funding_status)
               VALUES(?,?,?,?,?,?) ON CONFLICT(student_id, pathway) DO NOTHING""",
            (student["id"], ref, pathway, json.dumps(data, ensure_ascii=False), admission_status, funding_status))
        if cur.rowcount != 1:
            db.commit()
            session.pop("pending_selection", None)
            record_id = _application_for(student, pathway)["id"]
            _use_application(record_id)
            return record_id
        record_id = cur.lastrowid
        _record_history(record_id, "Draft", "Application draft created: " + pathways.pathway_label(pathway))
        add_notification(db, student["id"], f"Your {pathways.pathway_label(pathway)} application {ref} has been started and saved as a draft.")
    else:
        record_id = record["id"]
        data = _clean_application_payload(record["data_json"])
    if university and (pathways.has_admission(pathway) or selection.get("university_id")):
        if record is not None and record["university_id"] != university["id"]:
            data.pop("Course/Programme", None)
        if selection.get("programme"):
            data["Course/Programme"] = selection["programme"]
        _set_application_university(record_id, university["id"], data)
    db.commit()
    session.pop("pending_selection", None)
    _use_application(record_id)
    return record_id


def _apply_direct(pathway):
    """Homepage / dashboard buttons for the three options (University Admission, Education Funding, Both)."""
    student = current_student() if session.get("role") == "student" else None
    record = _application_for(student, pathway)
    if record is not None:  # continue it, or see its status after submission
        return redirect(_resume_url(record))
    return _begin_pathway(pathway, student, dict(session.get("pending_selection") or {}))


@app.route("/apply/start/<slug>")
def apply_start_direct(slug):
    if slug not in pathways.SLUG_TO_CODE:
        abort(404)
    return _apply_direct(pathways.SLUG_TO_CODE[slug])


@app.route("/apply/education-funding")
def apply_education_funding():
    """'Apply for Education Funding': opens the centralized application directly at Step 1.
    No provider or programme is selected."""
    return _apply_direct("funding")


@app.route("/application/start", methods=["GET", "POST"])
@login_required
def application_start():
    """Creates the application for the chosen opportunity, or adds the chosen university to its draft."""
    db = g.db
    student = current_student()
    selection = session.get("pending_selection") or {}
    pathway = selection.get("pathway")
    if pathway not in pathways.PATHWAYS:
        return redirect(url_for("my_dashboard" if _student_applications(student["id"]) else "apply_pathway"))
    record = _application_for(student, pathway)
    if pathways.has_admission(pathway) and not selection.get("university_id") and not (record and record["university_id"]):
        return redirect(url_for("universities", select=pathways.PATHWAYS[pathway]["slug"]))
    university = db.execute("SELECT * FROM universities WHERE id=? AND is_active=1",
                            (selection.get("university_id"),)).fetchone() if selection.get("university_id") else None
    opportunity = db.execute("SELECT * FROM funding_opportunities WHERE id=? AND archived_at IS NULL",
                             (selection.get("opportunity_id"),)).fetchone() if selection.get("opportunity_id") else None

    if record is not None and record["status"] != funding.STATUS_DRAFT:
        session.pop("pending_selection", None)
        return _already_applied(record)

    if request.method == "POST" or selection.get("direct"):
        _create_or_update_draft(student, record, pathway, university, opportunity, selection)
        return redirect(_first_step_url(pathway))
    return render_template("applications/start.html", application=record, university=university,
                           opportunity=opportunity, pathway=pathways.PATHWAYS[pathway])


# ---- steps -------------------------------------------------------------------
def _application_type_step(student, record):
    """Earlier "Application Type" step URL (v14). v15 chooses the type before the application starts,
    so this hands over to the three options on /apply."""
    if request.method == "POST":
        slug = request.form.get("pathway", "")
        if slug not in pathways.SLUG_TO_CODE:
            return redirect(url_for("apply_pathway"))
        return _begin_pathway(pathways.SLUG_TO_CODE[slug], student, dict(session.get("pending_selection") or {}))
    return redirect(url_for("apply_pathway"))


def _step_context(record, step_key):
    """Position of a page in the application. The applicant sees up to six stages; the payment-details page
    is the second part of the Funding Requirements stage."""
    steps = _application_steps(record)
    keys = [k for k, _t in steps]
    index = keys.index(step_key)
    stages = pathways.stages_for(record["pathway"])
    stage_key = pathways.stage_of(step_key)
    stage_index = [k for k, _t in stages].index(stage_key)
    return {"steps": steps, "step": step_key, "stages": stages, "stage": stage_key,
            "step_number": stage_index + 1, "step_total": len(stages), "step_title": stages[stage_index][1],
            "step_part": {"funding": "Part 1 of 2: the support you need",
                          "disbursement": "Part 2 of 2: where approved funding would be sent"}.get(step_key),
            "prev_step": keys[index - 1] if index else None,
            "next_step": keys[index + 1] if index + 1 < len(keys) else None,
            "pathway_info": pathways.PATHWAYS[record["pathway"]]}


def _resolve_step(record, raw):
    keys = [k for k, _t in _application_steps(record)]
    stages = [k for k, _t in pathways.stages_for(record["pathway"])]
    if raw and raw.isdigit() and 1 <= int(raw) <= len(stages):
        return stages[int(raw) - 1]
    return raw if raw in keys else keys[0]


@app.route("/application/form", methods=["GET", "POST"])
@login_required
def application_form():
    student = current_student()
    record = _get_student_application(student["id"])
    if not record or request.args.get("step") == "type":
        return _application_type_step(student, record)
    step = _resolve_step(record, request.args.get("step", ""))
    if step == "type":
        return _application_type_step(student, record)
    redirects = {"documents": "application_documents_step", "disbursement": "application_bank",
                 "review": "application_review"}
    if step in redirects:
        return redirect(url_for(redirects[step]))
    if not _student_can_edit(record):
        flash("This application is read-only in its current status.", "info")
        return redirect(url_for("application_dashboard"))
    data = _clean_application_payload(record["data_json"])
    ctx = _step_context(record, step)
    if request.method == "POST":
        errors = _save_step(student, record, data, step)
        g.db.commit()
        if errors:
            for e in errors:
                flash(e, "danger")
            return redirect(url_for("application_form", step=step))
        flash("Your progress has been saved.", "success")
        if request.form.get("action") == "exit":
            return redirect(url_for("dashboard"))
        if request.form.get("action") == "continue" and ctx["next_step"]:
            return redirect(url_for("application_form", step=ctx["next_step"]))
        return redirect(url_for("application_form", step=step))

    if step in ("personal", "academic"):
        _prefill_from_profile(student, data)
    record = _get_student_application(student["id"])
    return render_template("applications/step.html", application=record, data=data, labels=FIELD_LABELS,
                           problems=_application_problems(record, data), **ctx, **_step_options(record, data, step))


def _save_step(student, record, data, step):
    """Save one form page (used by the buttons and by automatic saving). Returns the messages to show."""
    errors = []
    if step == "choices":
        errors = _save_choices_step(record, data)
        if pathways.has_admission(record["pathway"]) and not errors:
            errors += _save_alternatives(record, request.form)
    elif step == "personal":
        errors = _save_personal(data, request.form)
    elif step == "academic":
        errors = _save_academic(data, request.form)
    elif step == "funding":
        for field in pathways.funding_fields_for(record["pathway"], _eligibility_country(student)):
            if field == "Type of Financial Assistance Requested":
                data[field] = ", ".join(pathways.purposes(request.form.getlist(field)))
                continue
            value = (request.form.get(field) or "").strip()[:200]
            if value and field in pathways.FUNDING_CHOICES and value not in pathways.FUNDING_CHOICES[field]:
                errors.append(f"Select a valid option for {field}.")
                value = ""
            data[field] = value
        if "Other" not in pathways.purposes(data.get("Type of Financial Assistance Requested")):
            data["Other Funding Purpose"] = ""
        if data.get("Study Destination") and data["Study Destination"] not in countries_lib.country_names():
            errors.append("Select a valid study destination.")
            data["Study Destination"] = ""
        if data.get("Currency") and data["Currency"] not in countries_lib.currency_codes():
            errors.append("Select a valid currency.")
            data["Currency"] = ""
        if data.get("Amount Requested"):
            error = _amount_error(data["Amount Requested"], data["Currency"])
            if error:
                errors.append(error)
                data["Amount Requested"] = ""
    g.db.execute("UPDATE student_applications SET data_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                 (json.dumps(data, ensure_ascii=False), record["id"]))
    if step in ("personal", "academic"):
        _save_profile(student["id"], {k: data.get(k, "") for k in PROFILE_KEYS if k in data or (step == "academic" and k in pathways.ACADEMIC_KEYS)})
    return errors


@app.route("/application/autosave", methods=["POST"])
@login_required
def application_autosave():
    """Automatic saving of the open form page. A change that would clear other answers (a different education
    level) waits for the student to press Save."""
    student = current_student()
    record = _get_student_application(student["id"])
    step = request.args.get("step", "")
    if not record or not _student_can_edit(record) or step not in ("personal", "academic", "choices", "funding") \
            or step not in dict(_application_steps(record)):
        return {"saved": False}, 409
    data = _clean_application_payload(record["data_json"])
    if step == "academic" and data.get("Education Level") and request.form.get("Education Level") != data["Education Level"]:
        return {"saved": False, "message": "Press Save and Continue to change your education level."}
    errors = _save_step(student, record, data, step)
    g.db.commit()
    return {"saved": True, "message": errors[0] if errors else None}


# ---- alternative universities (second and third choice) ----------------------
def _alternatives(application_id):
    return g.db.execute("""SELECT p.*, u.name, u.country, u.is_active FROM application_university_preferences p
                           JOIN universities u ON u.id=p.university_id WHERE p.application_id=? ORDER BY p.rank""",
                        (application_id,)).fetchall()


def _set_alternatives(application_id, choices):
    """choices: [(university_id, programme)], in order of preference, at most two."""
    g.db.execute("DELETE FROM application_university_preferences WHERE application_id=?", (application_id,))
    for rank, (university_id, programme) in enumerate(choices[:2], 2):
        g.db.execute("""INSERT INTO application_university_preferences(application_id, rank, university_id, programme)
                        VALUES(?,?,?,?)""", (application_id, rank, university_id, (programme or "")[:200] or None))


def _save_alternatives(record, form):
    if "alternatives_shown" not in form:
        return []
    first = g.db.execute("SELECT university_id FROM student_applications WHERE id=?", (record["id"],)).fetchone()[0]
    errors, choices = [], []
    for n in ("2", "3"):
        uid = form.get(f"alt_university_{n}", "")
        if not uid.isdigit():
            continue
        uid = int(uid)
        if uid == first or uid in [c[0] for c in choices]:
            errors.append("Choose a different university for each preference.")
        elif g.db.execute("SELECT 1 FROM universities WHERE id=? AND is_active=1", (uid,)).fetchone():
            choices.append((uid, " ".join((form.get(f"alt_programme_{n}") or "").split())))
    _set_alternatives(record["id"], choices)
    return errors


def _alternative_option(university_id):
    """Whether the signed-in student can add this university as another choice: None, "add" or "chosen"."""
    student = current_student()
    record = _admission_application(student["id"]) if student else None
    if not record or not _student_can_edit(record) or not pathways.has_admission(record["pathway"]) or not record["university_id"]:
        return None
    others = [a["university_id"] for a in _alternatives(record["id"])]
    if university_id == record["university_id"] or university_id in others:
        return "chosen"
    return "add" if len(others) < 2 else None


@app.route("/universities/<int:university_id>/add-alternative", methods=["POST"])
@login_required
def university_add_alternative(university_id):
    if _alternative_option(university_id) != "add" or not g.db.execute(
            "SELECT 1 FROM universities WHERE id=? AND is_active=1", (university_id,)).fetchone():
        flash("This university cannot be added. You can have one first choice and two alternatives.", "info")
        return redirect(url_for("university_detail", university_id=university_id))
    record = _admission_application(current_student()["id"])
    _set_alternatives(record["id"], [(a["university_id"], a["programme"]) for a in _alternatives(record["id"])] + [(university_id, "")])
    g.db.commit()
    flash("Added as an alternative choice. You can enter the programme here.", "success")
    return redirect(url_for("application_form", step="choices") + "#alternatives")


# ---- passport and visa status ------------------------------------------------
_TRAVEL_FIELDS = ("answer", "passport_status", "passport_country", "passport_expiry", "visa_status", "visa_country", "visa_expiry")


def _travel_row(student_id):
    return g.db.execute("SELECT * FROM student_travel_status WHERE student_id=?", (student_id,)).fetchone()


def _travel(student_id, document_keys=(), application_id=None):
    return journey.travel_view(_travel_row(student_id), set(document_keys) - _temporary_keys(application_id), _nairobi_today())


def _save_travel(student_id, values, note="", actor_user_id=None):
    """Store passport and visa answers and keep a history of what changed. Returns True when something changed."""
    row = _travel_row(student_id)
    before = {k: (row[k] if row else None) for k in _TRAVEL_FIELDS}
    after = {**before, **values}
    if after["passport_status"] != journey.PASSPORT_VALID:
        after["passport_country"] = after["passport_expiry"] = None
    if after["visa_status"] != journey.VISA_ISSUED:
        after["visa_country"] = after["visa_expiry"] = None
    changed = [k for k in _TRAVEL_FIELDS if after[k] != before[k]]
    if not changed:
        return False
    g.db.execute("""INSERT INTO student_travel_status(student_id, answer, passport_status, passport_country, passport_expiry,
                        visa_status, visa_country, visa_expiry) VALUES(?,?,?,?,?,?,?,?)
                    ON CONFLICT(student_id) DO UPDATE SET answer=excluded.answer, passport_status=excluded.passport_status,
                        passport_country=excluded.passport_country, passport_expiry=excluded.passport_expiry,
                        visa_status=excluded.visa_status, visa_country=excluded.visa_country,
                        visa_expiry=excluded.visa_expiry, updated_at=CURRENT_TIMESTAMP""",
                 (student_id, *[after[k] for k in _TRAVEL_FIELDS]))
    text = "; ".join(f"{k.replace('_', ' ').capitalize()}: {after[k] or 'cleared'}" for k in changed)
    g.db.execute("INSERT INTO student_travel_history(student_id, change, note, actor_user_id) VALUES(?,?,?,?)",
                 (student_id, text, note or None, actor_user_id or session.get("user_id")))
    return True


def _travel_values(form):
    """(values, errors) from the passport and visa form."""
    values, errors = {}, []
    if "answer" in form:
        answer = form["answer"]
        if answer not in dict(journey.ANSWERS):
            return values, ["Choose the answer that fits you."]
        values["answer"] = answer
        if answer in journey.ANSWER_STATUSES:
            values["passport_status"], values["visa_status"] = journey.ANSWER_STATUSES[answer]
        return values, errors
    values["answer"] = None  # the detailed form: the short answer is worked out from the two statuses
    passport, visa = form.get("passport_status", ""), form.get("visa_status", "")
    if passport not in journey.PASSPORT_STATUSES or visa not in journey.VISA_STATUSES:
        errors.append("Choose the answer that fits you for both the passport and the visa.")
    values.update(passport_status=passport, visa_status=visa)
    names = countries_lib.country_names()
    for part, label in (("passport", "passport"), ("visa", "visa")):
        country = form.get(f"{part}_country", "").strip()
        values[f"{part}_country"] = country if country in names else None
        expiry = form.get(f"{part}_expiry", "").strip()
        try:
            values[f"{part}_expiry"] = date.fromisoformat(expiry).isoformat() if expiry else None
        except ValueError:
            errors.append(f"Enter a valid {label} expiry date.")
    return values, errors


@app.route("/travel-documents", methods=["GET", "POST"])
@login_required
def travel_documents():
    """Passport and Visa: the student's own status, uploads and the link to the separate assistance service."""
    student = current_student()
    record = _get_student_application(student["id"])
    if not record:
        return redirect(url_for("my_dashboard"))
    if not pathways.has_admission(record["pathway"]) and not _travel_required(record):  # submitted before v26
        flash("This application does not need a passport or visa.", "info")
        return redirect(url_for("my_dashboard"))
    if request.method == "POST":
        back = url_for("application_documents_step") + "#travel" if request.form.get("next") == "documents" else url_for("travel_documents")
        values, errors = _travel_values(request.form)
        if errors:
            for e in errors:
                flash(e, "warning")
            return redirect(back)
        if _save_travel(student["id"], values) and _travel_stage(record):
            add_admin_notification(g.db, f"Passport and visa progress updated for {record['reference']}.",
                                   url_for("admin_admission_detail", application_id=record["id"]) + "#travel")
        g.db.commit()
        flash("Your passport and visa details are saved. You can update them at any time.", "success")
        return redirect(back)
    docs, can_upload = {}, {}
    if record:  # always true here
        docs = {d["document_key"]: d for d in g.db.execute("SELECT * FROM application_documents WHERE application_id=?", (record["id"],))}
        requirements = {k: req for k, _l, _h, req in _doc_requirements(record)}
        can_upload = {k: requirements[k] != pathways.NOT_APPLICABLE and _student_can_upload(record, k, docs.get(k))
                      for k in pathways.TRAVEL_DOCUMENTS}
    return render_template("travel_documents.html", application=record, docs=docs, can_upload=can_upload,
                           travel=_travel(student["id"], docs, record["id"]), catalogue=pathways.DOCUMENT_CATALOGUE,
                           status_labels=pathways.DOCUMENT_STATUS_LABELS, travel_blocked=_travel_documents_missing(record),
                           travel_keys=pathways.TRAVEL_DOCUMENTS if pathways.has_admission(record["pathway"]) else _travel_required(record),
                           pathway_info=pathways.PATHWAYS[record["pathway"]],
                           offer=record["admission_status"] in pathways.ADMISSION_ACCEPTED, travel_stage=_travel_stage(record),
                           **_travel_form_options(record))


def _travel_form_options(record):
    return {"travel_answers": journey.ANSWERS, "travel_required": _travel_required(record), "why_travel": pathways.WHY_TRAVEL[record["pathway"]],
            "placement_waits": _placement_waits(record), "passport_statuses": journey.PASSPORT_STATUSES, "visa_statuses": journey.VISA_STATUSES,
            "passport_valid": journey.PASSPORT_VALID, "visa_issued": journey.VISA_ISSUED,
            "passport_none": journey.PASSPORT_NONE, "visa_none": journey.VISA_NONE,
            "travel_countries": countries_lib.country_names()}


# ---- messages between a student and the team -----------------------------------
MESSAGE_MAX, MESSAGES_PER_DAY = 3000, 20


def _message_body(form):
    return (form.get("body") or "").replace("\r\n", "\n").strip()


@app.route("/messages", methods=["GET", "POST"])
@login_required
def messages_page():
    db = g.db
    student = current_student()
    if request.method == "POST":
        body = _message_body(request.form)
        today = db.execute("""SELECT COUNT(*) FROM student_messages WHERE student_id=? AND sender='student'
                              AND created_at > datetime('now','-1 day')""", (student["id"],)).fetchone()[0]
        if not body or len(body) > MESSAGE_MAX:
            flash(f"Write a message of up to {MESSAGE_MAX:,} characters.", "warning")
        elif today >= MESSAGES_PER_DAY:
            flash("You have reached today's message limit. Our team will reply to your earlier messages.", "info")
        else:
            db.execute("INSERT INTO student_messages(student_id, sender, sender_user_id, body) VALUES(?,'student',?,?)",
                       (student["id"], session["user_id"], body))
            add_admin_notification(db, f"New message from {student['full_name']}.",
                                   url_for("admin_message_thread", student_id=student["id"]))
            db.commit()
            flash("Your message has been sent. We reply here and let you know by notification.", "success")
        return redirect(url_for("messages_page"))
    rows = db.execute("SELECT * FROM student_messages WHERE student_id=? ORDER BY id DESC LIMIT 200", (student["id"],)).fetchall()
    db.execute("UPDATE student_messages SET read_at=CURRENT_TIMESTAMP WHERE student_id=? AND sender='staff' AND read_at IS NULL",
               (student["id"],))
    db.commit()
    return render_template("messages.html", messages=rows[::-1], message_max=MESSAGE_MAX)


@app.route("/admin/messages")
@permission_required("message_students")
def admin_messages():
    rows = g.db.execute("""SELECT s.id, s.full_name, u.email, MAX(m.id) AS last_id, MAX(m.created_at) AS last_at,
                                  SUM(m.sender='student' AND m.read_at IS NULL) AS unread,
                                  (SELECT body FROM student_messages x WHERE x.student_id=s.id ORDER BY x.id DESC LIMIT 1) AS last_body,
                                  (SELECT sender FROM student_messages x WHERE x.student_id=s.id ORDER BY x.id DESC LIMIT 1) AS last_sender
                           FROM student_messages m JOIN students s ON s.id=m.student_id JOIN users u ON u.id=s.user_id
                           GROUP BY s.id ORDER BY unread > 0 DESC, last_id DESC LIMIT 300""").fetchall()
    return render_template("admin/messages.html", rows=rows)


@app.route("/admin/messages/<int:student_id>", methods=["GET", "POST"])
@permission_required("message_students")
def admin_message_thread(student_id):
    db = g.db
    student = db.execute("SELECT s.*, u.email FROM students s JOIN users u ON u.id=s.user_id WHERE s.id=?", (student_id,)).fetchone()
    if not student:
        abort(404)
    if request.method == "POST":
        body = _message_body(request.form)
        if not body or len(body) > MESSAGE_MAX:
            flash(f"Write a message of up to {MESSAGE_MAX:,} characters.", "warning")
            return redirect(url_for("admin_message_thread", student_id=student_id))
        db.execute("INSERT INTO student_messages(student_id, sender, sender_user_id, body) VALUES(?,'staff',?,?)",
                   (student_id, session["user_id"], body))
        add_notification(db, student_id, "You have a new message from the Africa ScholarBridge team. Open Messages to read it.")
        audit_admin_action(db, "student_message_sent", f"Student #{student_id}", "Message sent to student")
        db.commit()
        _application_email(student_id, "New message from Africa ScholarBridge",
                           "You have a new message from our team. Sign in and open Messages to read it.")
        flash("Message sent.", "success")
        return redirect(url_for("admin_message_thread", student_id=student_id))
    rows = db.execute("""SELECT m.*, a.full_name AS staff_name FROM student_messages m LEFT JOIN admins a ON a.user_id=m.sender_user_id
                         WHERE m.student_id=? ORDER BY m.id DESC LIMIT 200""", (student_id,)).fetchall()
    db.execute("UPDATE student_messages SET read_at=CURRENT_TIMESTAMP WHERE student_id=? AND sender='student' AND read_at IS NULL",
               (student_id,))
    db.commit()
    return render_template("admin/message_thread.html", student=student, messages=rows[::-1], records=_student_applications(student_id), pathway_label=pathways.pathway_label, message_max=MESSAGE_MAX)


def _step_options(record, data, step):
    if step == "choices":
        country_options = [r["country"] for r in g.db.execute(
            "SELECT DISTINCT country FROM universities WHERE is_active=1 ORDER BY country COLLATE NOCASE").fetchall()]
        country = data.get("Country of Institution") or ""
        university_options = [r["name"] for r in g.db.execute(
            "SELECT name FROM universities WHERE is_active=1 AND country=? ORDER BY name COLLATE NOCASE",
            (country,)).fetchall()] if country else []
        uni_programmes = [p.strip() for p in (record["university_programmes"] or "").splitlines() if p.strip()]
        chosen = {a["rank"]: a for a in _alternatives(record["id"])}
        alternatives = []
        for n in (2, 3):
            row = chosen.get(n)
            alternatives.append({"n": n, "row": row, "options": g.db.execute(
                "SELECT id, name FROM universities WHERE country=? AND (is_active=1 OR id=?) ORDER BY name COLLATE NOCASE",
                (row["country"], row["university_id"])).fetchall() if row else []})
        return {"alternatives": alternatives, "country_options": country_options, "university_options": university_options,
                "university_programmes": uni_programmes, "study_levels": STUDY_LEVELS, "study_modes": STUDY_MODES,
                "intake_months": pathways.INTAKE_MONTHS, "intake_years": pathways.intake_year_options(_nairobi_today())}
    if step == "personal":
        return {"all_countries": countries_lib.country_names()}
    if step == "academic":
        return {"academic": _academic_form_context(data)}
    if step == "funding":
        return {"funding_fields": pathways.funding_fields_for(record["pathway"], _eligibility_country(current_student())),
                "purposes": pathways.FUNDING_PURPOSES, "chosen_purposes": pathways.purposes(data.get("Type of Financial Assistance Requested")),
                "kes_limit": MAX_AMOUNT_REQUESTED, "amount_limits": _amount_limits(), "default_currency": countries_lib.currency_for(_eligibility_country(current_student())),
                "all_countries": countries_lib.country_names(), "funding_choices": pathways.FUNDING_CHOICES,
                "funding_required": pathways.FUNDING_REQUIRED, "currencies": [c for c in countries_lib.currency_codes() if c in _amount_limits()]}
    return {}


def _academic_form_context(data):
    level = pathways.normalise_level(data.get("Education Level") or "")
    return {"levels": pathways.EDUCATION_LEVELS, "questions": pathways.LEVEL_QUESTIONS,
            "slugs": {lv: pathways.level_slug(lv) for lv in pathways.EDUCATION_LEVELS},
            "years": pathways.year_options(_nairobi_today()), "countries": countries_lib.country_names(),
            "data": data, "statuses": pathways.EDUCATION_STATUS, "current": level if level in pathways.EDUCATION_LEVELS else ""}


def _save_choices_step(record, data):
    if record["status"] != funding.STATUS_DRAFT and (record["admission_status"] in pathways.ADMISSION_ACCEPTED or _sent_to_university(record)):
        return ["Your application has already been sent to the university. Send us a message to change your choices."]
    errors = []
    pathway = record["pathway"]
    country = (request.form.get("Country of Institution") or "").strip()
    uni_name = (request.form.get("University Selection") or "").strip()
    university_id = record["university_id"]
    if country or uni_name:
        uni = g.db.execute("SELECT id, name, country FROM universities WHERE is_active=1 AND country=? AND name=?",
                           (country, uni_name)).fetchone() if uni_name else None
        if uni_name and not uni:
            errors.append("Select a university listed for the selected country.")
        elif uni:
            if uni["id"] != record["university_id"]:
                data.pop("Course/Programme", None)
            university_id = uni["id"]
            data["Country of Institution"], data["University Selection"] = uni["country"], uni["name"]
        else:
            data["Country of Institution"], data["University Selection"] = country, ""
            university_id = None
    elif not pathways.has_admission(pathway):
        university_id = None
        data["Country of Institution"] = data["University Selection"] = ""
    if pathways.has_admission(pathway) or university_id:
        choice = request.form.get("Course/Programme")
        other = " ".join((request.form.get("Course/Programme Other") or "").split())
        programme = other if choice in (None, "__other__") else choice.strip()
        if "Course/Programme" in request.form or "Course/Programme Other" in request.form:
            data["Course/Programme"] = programme[:200]
        level = request.form.get("Intended Study Level", "")
        level = pathways.LEGACY_STUDY_LEVELS.get(level, level)
        if level in STUDY_LEVELS or level != data.get("Intended Study Level"):  # an earlier option is kept until changed
            data["Intended Study Level"] = level if level in STUDY_LEVELS else ""
        mode = request.form.get("Mode of Study", "")
        data["Mode of Study"] = mode if mode in STUDY_MODES else ""
        month = request.form.get("Intended Intake Month", "")
        data["Intended Intake Month"] = month if month in pathways.INTAKE_MONTHS else ""
        year = request.form.get("Intended Intake Year", "")
        data["Intended Intake Year"] = year if year in pathways.intake_year_options(_nairobi_today()) else ""
    g.db.execute("UPDATE student_applications SET university_id=? WHERE id=?", (university_id, record["id"]))
    return errors


def _save_personal(data, form):
    errors = []
    countries = countries_lib.country_names()
    for field in APP_FIELDS["step_personal"]:
        data[field] = " ".join((form.get(field) or "").split())[:300] if field != "Residential Address" \
            else (form.get(field) or "").strip()[:500]
    if data.get("National ID Number"):
        number = data["National ID Number"].upper()
        if re.fullmatch(r"(?=.*\d)[A-Z0-9][A-Z0-9 /.-]{2,38}[A-Z0-9]", number):
            data["National ID Number"] = number
        else:
            errors.append("Enter your national ID number as it appears on the card, for example 12345678.")
            data["National ID Number"] = ""
    if data.get("Email Address") and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", data["Email Address"]):
        errors.append("Enter a valid email address.")
    if data.get("Phone Number with Country Code"):
        student = current_student()
        number = student_accounts.parse_any_phone(data["Phone Number with Country Code"], student["registration_country"] if student else None)
        if number:
            data["Phone Number with Country Code"] = number
        else:
            errors.append("Enter a valid phone number including the country code, for example +254 712 345678.")
    for field in ("Citizenship", "Country of Residence"):
        if data.get(field) and data[field] not in countries:
            errors.append(f"Select a valid {FIELD_LABELS.get(field, field).lower()}.")
            data[field] = ""
    if data.get("Gender (optional)") and data["Gender (optional)"] not in ("Prefer not to say", "Female", "Male", "Other"):
        data["Gender (optional)"] = ""
    if data.get("Date of Birth"):
        try:
            dob = date.fromisoformat(data["Date of Birth"])
            if dob >= _nairobi_today() or dob.year < 1900:
                raise ValueError
        except ValueError:
            errors.append("Enter a valid date of birth.")
            data["Date of Birth"] = ""
    return errors


def _save_academic(data, form):
    """Save only the selected education level's answers (v8).

    Inputs are named "<level-slug>__<key>", so hidden questions of other levels are never read.
    Answers to the v8 questions that do not belong to the selected level are cleared, so they are
    not kept as current academic details. Answers from earlier form versions are left untouched.
    Incomplete answers are saved; required questions are checked again before submission.
    """
    level = form.get("Education Level", "")
    if "Current Education Status" in form:
        status = form["Current Education Status"]
        data["Current Education Status"] = status if status in pathways.EDUCATION_STATUS else ""
    if level not in pathways.EDUCATION_LEVELS:
        return ["Select your current level of education."]
    data["Education Level"] = level
    slug = pathways.level_slug(level)
    keys = {q[0] for q in pathways.level_questions(level)}
    for key in pathways.ACADEMIC_KEYS:
        if key not in keys:
            data.pop(key, None)
    errors = []
    for key, label, kind, options, _required in pathways.level_questions(level):
        raw = form.get(f"{slug}__{key}")
        if raw is None:
            continue  # question not on the submitted form: keep the saved answer
        value = " ".join(raw.split())[:200]
        if kind == "text" and value and not re.search(r"[A-Za-z0-9]", value):
            errors.append(f"Enter a valid answer for “{label}”.")
            value = ""
        data[key] = value
    errors += pathways.validate_academic(data, _nairobi_today(), countries_lib.country_names())
    for key, _label, kind, options, _r in pathways.level_questions(level):
        value = data.get(key)
        if not value:
            continue
        if (kind == "select" and value not in options) or \
                (kind == "year" and value not in pathways.year_options(_nairobi_today())) or \
                (kind == "country" and value not in countries_lib.country_names()):
            data[key] = ""
    return errors


# ---- documents ---------------------------------------------------------------
@app.route("/application/documents-step")
@login_required
def application_documents_step():
    student = current_student()
    record = _get_student_application(student["id"])
    if not record:
        return redirect(url_for("apply_pathway"))
    uploaded = g.db.execute("SELECT * FROM application_documents WHERE application_id=? ORDER BY document_key",
                            (record["id"],)).fetchall()
    data = _clean_application_payload(record["data_json"])
    requirements = _doc_requirements(record, data)
    by_key = {d["document_key"]: d for d in uploaded}
    can_upload = {key: _student_can_upload(record, key, by_key.get(key)) for key, _l, _h, req in requirements
                  if req != pathways.NOT_APPLICABLE}
    return render_template("applications/documents_step.html", application=record, requirements=requirements,
                           uploaded_documents=uploaded, editable=_student_can_edit(record), can_upload=can_upload,
                           status_labels=pathways.DOCUMENT_STATUS_LABELS, travel=_travel(student["id"], by_key, record["id"]),
                           problems=_application_problems(record), **_travel_form_options(record), **_step_context(record, "documents"),
                           travel_blocked=_travel_documents_missing(record), unusable=_unusable_documents(record, data))


def _upload_answer(view):
    """The upload bar (app.js) sends the file itself and needs the next address instead of a redirect, so that the
    message for the student is shown on the next page. Without JavaScript the ordinary redirect is used."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        response = app.make_response(view(*args, **kwargs))
        if request.headers.get("X-Upload") == "1" and response.status_code == 302:
            return {"next": response.headers["Location"]}
        return response
    return wrapper


@app.route("/application/documents", methods=["POST"])
@login_required
@_upload_answer
def application_upload():
    student=current_student(); record=_get_student_application(student["id"])
    if not record: abort(403)
    key=request.form.get("document_key","")
    allowed={k for k, _l, _h, req in _doc_requirements(record) if req != pathways.NOT_APPLICABLE}
    if key not in allowed: abort(400)
    existing = g.db.execute("SELECT * FROM application_documents WHERE application_id=? AND document_key=?",
                            (record["id"], key)).fetchone()
    if not _student_can_upload(record, key, existing):
        flash("Documents cannot be changed in the application's current status.", "warning")
        return redirect(url_for("application_dashboard"))
    back = url_for("travel_documents") if request.form.get("next") == "travel" else url_for("application_documents_step")
    upload=request.files.get("document")
    if not upload or not upload.filename:
        flash("Choose a document before uploading.", "warning")
        return redirect(back)
    original=secure_filename(upload.filename)
    ext=os.path.splitext(original)[1].lower()
    raw=upload.stream.read(APPLICATION_MAX_FILE+1)
    validation_error = _application_upload_validation(original, raw)
    if validation_error:
        flash(validation_error, "danger")
        return redirect(back)
    found = {"kind": None, "reference": None, "expires": None, "verify": None}
    if key in pathways.TRAVEL_DOCUMENTS:
        try:
            found = _check_travel_upload(record, student, key, raw, ext, existing)
        except travel_check.Refused as refused:
            g.db.execute("INSERT INTO application_audit_log(application_id,actor_user_id,action,details) VALUES(?,?,?,?)",
                         (record["id"], session["user_id"], "document_refused", key))
            g.db.commit()
            flash(f"Not accepted. {refused}", "danger")
            return redirect(back)
    digest = hashlib.sha256(raw).hexdigest()
    if key in pathways.TRAVEL_DOCUMENTS:
        found["holder"] = _holder(_clean_application_payload(record["data_json"]))
        if g.db.execute("""SELECT 1 FROM application_documents d JOIN student_applications a ON a.id=d.application_id
                           WHERE d.file_digest=? AND d.document_key IN ('passport','student_visa') AND NOT (a.student_id=? AND d.document_key=?)""",
                        (digest, student["id"], key)).fetchone():
            found["notes"] = list(found.get("notes") or []) + ["The same file was also uploaded for another document or application."]
    stored=secrets.token_hex(24)+ext
    target=os.path.join(APPLICATION_UPLOAD_DIR,stored)
    with open(target,"xb") as fh: fh.write(raw)
    mime={".pdf":"application/pdf",".jpg":"image/jpeg",".jpeg":"image/jpeg",".png":"image/png"}[ext]
    if existing:
        _archive_document(existing, "Replaced by applicant")
    g.db.execute("""INSERT INTO application_documents(application_id,document_key,original_name,stored_name,mime_type,size_bytes,status,
                        document_kind,record_reference,record_expires,record_verification,record_gtdc_reference,record_issued,check_notes,checked_holder,file_digest)
                    VALUES(?,?,?,?,?,?,'Pending Review',?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(application_id,document_key) DO UPDATE SET original_name=excluded.original_name,
                    stored_name=excluded.stored_name,mime_type=excluded.mime_type,size_bytes=excluded.size_bytes,
                    status='Pending Review',rejection_reason=NULL,uploaded_at=CURRENT_TIMESTAMP,reviewed_at=NULL,
                    reviewed_by_user_id=NULL,document_kind=excluded.document_kind,record_reference=excluded.record_reference,
                    record_expires=excluded.record_expires,record_verification=excluded.record_verification,
                    record_gtdc_reference=excluded.record_gtdc_reference,record_issued=excluded.record_issued,check_notes=excluded.check_notes,
                    checked_holder=excluded.checked_holder,file_digest=excluded.file_digest,
                    confirmed_with_gtdc_at=NULL,confirmed_with_gtdc_by=NULL""",
                 (record["id"],key,original,stored,mime,len(raw),found["kind"],found["reference"],found["expires"],found["verify"],
                  found.get("gtdc_reference"),found.get("issued"),json.dumps(found.get("notes") or []),found.get("holder"),digest))
    g.db.execute("INSERT INTO application_audit_log(application_id,actor_user_id,action,details) VALUES(?,?,?,?)",
                 (record["id"], session["user_id"], "document_uploaded", key))
    if record["status"] != funding.STATUS_DRAFT:
        add_admin_notification(g.db, (f"Passport or visa copy uploaded for {record['reference']}." if key in pathways.TRAVEL_DOCUMENTS
                                      else f"Student corrections submitted: replacement document for {record['reference']}."),
                               url_for("admin_application_detail", application_id=record["id"]))
    g.db.commit()
    label = pathways.DOCUMENT_CATALOGUE.get(key, (key,))[0]
    if found["kind"] in travel_check.TEMPORARY.values():
        flash(f"Temporary assistance record uploaded. You can continue while our staff check it with GTDC. Upload your real {label.lower()} here when you receive it.", "success")
    elif found["kind"] == travel_check.UNCHECKED:
        flash(f"{label}: {original} uploaded. Our reader could not confirm it, so a member of staff will check it. You can continue.", "info")
    else:
        flash(f"{label}: {original} uploaded.", "success")
    return redirect(back)


def _check_travel_upload(record, student, key, raw, ext, existing):
    """v24: only the applicant's passport or visa, or a GTDC temporary record, is stored. Raises travel_check.Refused."""
    data = _clean_application_payload(record["data_json"])
    try:
        born = date.fromisoformat(data.get("Date of Birth") or student["date_of_birth"] or "")
    except ValueError:
        born = None
    try:
        with reading_queue.turn():
            found = travel_check.check(key, raw, ext, {"name": data.get("Full Legal Name") or student["full_name"], "born": born,
                                                       "id_number": data.get("National ID Number")}, _nairobi_today())
    except reading_queue.Busy as busy:
        raise travel_check.Refused(str(busy)) from None
    if found["kind"] in travel_check.TEMPORARY.values():
        if existing is not None and existing["status"] != "Rejected" and existing["document_kind"] in (travel_check.PASSPORT, travel_check.VISA):
            raise travel_check.Refused("You have already uploaded the real document, so a temporary record is not needed.")
        if g.db.execute("""SELECT 1 FROM application_documents d JOIN student_applications a ON a.id=d.application_id
                           WHERE d.record_reference=? AND a.student_id<>?""", (found["reference"], student["id"])).fetchone():
            raise travel_check.Refused("This temporary record is already used by another applicant.")
    return found


def _temporary_keys(application_id):
    """Travel documents for which only a GTDC temporary record was uploaded: the real document is still needed."""
    return {r[0] for r in g.db.execute("""SELECT document_key FROM application_documents
                                          WHERE application_id=? AND document_kind IN (?,?)""", (application_id, *travel_check.TEMPORARY.values()))}


def _student_can_upload(record, key, existing):
    """Draft/correction stages: any document. Afterwards: replace a rejected document, or add a required
    document that is still missing (for example the national ID back side). Never when closed."""
    if record["status"] in (funding.STATUS_WITHDRAWN, funding.STATUS_CLOSED, funding.STATUS_REJECTED):
        return False
    if _student_can_edit(record):
        return True
    if key in pathways.TRAVEL_DOCUMENTS and (pathways.has_admission(record["pathway"]) or key in _travel_required(record)):
        return True  # v17: travel documents are added or renewed at any time; earlier copies stay in the history
    if existing is not None:
        return existing["status"] == "Rejected"
    return any(k == key and req == pathways.REQUIRED for k, _l, _h, req in _doc_requirements(record))


def _archive_document(row, reason, actor_user_id=None):
    """Keep the earlier version of a document (and its file) in the document history."""
    g.db.execute("""INSERT INTO application_document_history(application_id, document_key, original_name, stored_name,
                    mime_type, size_bytes, status, rejection_reason, uploaded_at, reviewed_at, reviewed_by_user_id,
                    archived_reason, archived_by_user_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                 (row["application_id"], row["document_key"], row["original_name"], row["stored_name"], row["mime_type"],
                  row["size_bytes"], row["status"], row["rejection_reason"], row["uploaded_at"], row["reviewed_at"],
                  row["reviewed_by_user_id"] if "reviewed_by_user_id" in row.keys() else None, reason,
                  actor_user_id or session.get("user_id")))


@app.route("/application/documents/<int:document_id>/remove", methods=["POST"])
@login_required
def application_document_remove(document_id):
    """Remove an uploaded document before final submission (the file is kept in the private history)."""
    student = current_student(); record = _get_student_application(student["id"])
    if not record or not _student_can_edit(record):
        abort(403)
    doc = g.db.execute("SELECT * FROM application_documents WHERE id=? AND application_id=?",
                       (document_id, record["id"])).fetchone()
    if not doc:
        abort(404)
    if doc["status"] == "Verified":
        flash("An accepted document cannot be removed.", "warning")
        return redirect(url_for("application_documents_step"))
    _archive_document(doc, "Removed by applicant")
    g.db.execute("DELETE FROM application_documents WHERE id=?", (doc["id"],))
    g.db.execute("INSERT INTO application_audit_log(application_id,actor_user_id,action,details) VALUES(?,?,?,?)",
                 (record["id"], session["user_id"], "document_removed", doc["document_key"]))
    g.db.commit()
    flash(pathways.DOCUMENT_CATALOGUE.get(doc["document_key"], (doc["document_key"],))[0] + " removed.", "success")
    return redirect(url_for("application_documents_step"))


# ---- disbursement details (bank account or mobile money) -------------------
def _bank_lookup(country, bank_id):
    return g.db.execute("SELECT id, bank_name, swift_bic FROM banks WHERE id=? AND country=? AND is_active=1",
                        (bank_id, country)).fetchone()


def _bank_audit(bank_id, application_id, action, details=None):
    g.db.execute(
        """INSERT INTO bank_detail_audit (bank_detail_id, student_application_id, actor_user_id, actor_role, action, details)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (bank_id, application_id, session.get("user_id"),
         ("student" if session.get("role") == "student" else (admin_role() or "admin")),
         action, json.dumps(details or {}, default=str)))


@app.route("/api/banks")
@login_required
def api_banks():
    country = request.args.get("country", "").strip()
    rows = g.db.execute("SELECT id, bank_name, swift_bic FROM banks WHERE country=? AND is_active=1 ORDER BY bank_name",
                        (country,)).fetchall() if country else []
    return {"banks": [{"id": r["id"], "name": r["bank_name"], "swift": r["swift_bic"] or ""} for r in rows],
            "requirements": banking.requirements_for(country) if country else None,
            "currency": countries_lib.currency_for(country) or ""}


def _store_disbursement_details(record, student, bank, method, form):
    """Validate and save bank or mobile money details. Returns an errors dict."""
    db = g.db
    if method == "Mobile Money":
        cleaned, errors = mobile_money.validate(form)
        if form.get("ownership_confirmed") != "yes":
            errors["ownership_confirmed"] = "You must confirm that you own or are authorized to use this account."
        if errors:
            return errors
        values = {"country": cleaned["country"], "bank_id": None, "bank_name": cleaned["provider"],
                  "account_holder_name": cleaned["holder"],
                  "account_number": bank_security.encrypt_account_number(cleaned["number"]),
                  "account_last4": bank_security.last4(cleaned["number"]), "account_type": "Other",
                  "branch": None, "branch_code": None, "swift_bic": None, "routing_number": None,
                  "currency": cleaned["currency"], "verification_status": "MANUAL_REVIEW",
                  "mobile_money_provider": cleaned["provider"], "mobile_money_number": None,
                  "disbursement_method": "Mobile Money", "account_ownership": cleaned["ownership"]}
    else:
        form = dict(form)
        keep_existing_number = (bank is not None and bank["disbursement_method"] == "Bank Account"
                                and not (form.get("account_number") or "").strip())
        if keep_existing_number:
            form["account_number"] = "KEEP0000"  # placeholder for validation only; never stored
        cleaned, errors = banking.validate(form, _bank_lookup)
        if not cleaned["ownership_confirmed"]:
            errors["ownership_confirmed"] = "You must confirm that you own or are authorized to use this account."
        if errors:
            return errors
        if keep_existing_number:
            stored_number, last_four = bank["account_number"], bank["account_last4"]
        else:
            stored_number = bank_security.encrypt_account_number(cleaned["account_number"])
            last_four = bank_security.last4(cleaned["account_number"])
        values = {"country": cleaned["country"], "bank_id": cleaned["bank_id"], "bank_name": cleaned["bank_name"],
                  "account_holder_name": cleaned["account_holder_name"], "account_number": stored_number,
                  "account_last4": last_four, "account_type": cleaned["account_type"],
                  "branch": bank["branch"] if bank is not None and bank["disbursement_method"] == "Bank Account" else None,
                  "branch_code": cleaned["branch_code"], "swift_bic": cleaned["swift_bic"],
                  "routing_number": cleaned["routing_number"], "currency": cleaned["currency"],
                  "verification_status": "MANUAL_REVIEW" if cleaned["manual_entry"] else "DIRECTORY_MATCH",
                  "mobile_money_provider": None, "mobile_money_number": None,
                  "disbursement_method": "Bank Account", "account_ownership": None}
    columns = list(values)
    if bank is None:
        cur = db.execute(
            f"""INSERT INTO student_bank_details ({', '.join(columns)}, student_id, student_application_id, confirmed,
                    ownership_confirmed_at, review_status)
                VALUES ({', '.join('?' for _ in columns)}, ?, ?, 1, CURRENT_TIMESTAMP, 'Not Yet Verified')""",
            [values[c] for c in columns] + [student["id"], record["id"]])
        bank_id, action, changed = cur.lastrowid, "disbursement_details_created", []
    else:
        changed = [c for c in columns if bank[c] != values[c] and c not in ("account_last4",)]
        db.execute(f"""UPDATE student_bank_details SET {', '.join(c + '=?' for c in columns)}, confirmed=1,
                       ownership_confirmed_at=CURRENT_TIMESTAMP, review_status='Not Yet Verified',
                       updated_at=CURRENT_TIMESTAMP WHERE id=?""", [values[c] for c in columns] + [bank["id"]])
        bank_id, action = bank["id"], "disbursement_details_updated"
    _bank_audit(bank_id, record["id"], action, {"method": values["disbursement_method"], "changed_fields": changed})
    if record["status"] != funding.STATUS_DRAFT:
        add_admin_notification(db, f"Disbursement details requiring verification: {record['reference']}.",
                               url_for("admin_application_detail", application_id=record["id"]))
    return {}


@app.route("/application/bank-details", methods=["GET", "POST"])
@login_required
def application_bank():
    """Disbursement step: bank account or mobile money, used only to send approved funding."""
    db = g.db
    student = current_student()
    record = _get_student_application(student["id"])
    if not record:
        return redirect(url_for("apply_pathway"))
    if not pathways.has_funding(record["pathway"]):
        flash("Disbursement details are only needed for education funding applications.", "info")
        return redirect(url_for("application_review"))
    bank = _bank_row(record["id"])
    editable = _bank_editable(record, bank)
    errors = {}
    form_values = {}
    if request.method == "POST":
        if not editable:
            flash("Your disbursement details cannot be changed at this stage. Contact support if they are wrong.", "warning")
            return redirect(url_for("application_bank"))
        method = request.form.get("disbursement_method", "")
        if method not in banking.DISBURSEMENT_METHODS:
            errors = {"disbursement_method": "Choose how you would like to receive approved funding."}
        else:
            errors = _store_disbursement_details(record, student, bank, method, request.form.to_dict())
        if not errors:
            db.commit()
            flash("Your disbursement details have been saved securely.", "success")
            if request.form.get("action") == "continue":
                return redirect(url_for("application_documents_step"))
            return redirect(url_for("application_bank"))
        form_values = {k: v for k, v in request.form.items()
                       if k not in ("account_number", "mobile_number", "csrf_token")}
        for message in errors.values():
            flash(message, "danger")
    current = None
    if bank is not None:
        is_mobile = bank["disbursement_method"] == "Mobile Money"
        provider_choice = bank["mobile_money_provider"] if bank["mobile_money_provider"] in mobile_money.PROVIDERS else "Other"
        current = {"disbursement_method": bank["disbursement_method"],
                   "bank_country": "" if is_mobile else bank["country"],
                   "bank_id": "" if is_mobile else (str(bank["bank_id"]) if bank["bank_id"] else "manual"),
                   "bank_name_manual": "" if is_mobile or bank["bank_id"] else bank["bank_name"],
                   "account_holder_name": "" if is_mobile else bank["account_holder_name"],
                   "branch_code": bank["branch_code"] or "", "swift_bic": bank["swift_bic"] or "",
                   "routing_number": bank["routing_number"] or "", "currency": bank["currency"] or "",
                   "account_type": bank["account_type"],
                   "mobile_provider": provider_choice if is_mobile else "",
                   "mobile_provider_other": bank["mobile_money_provider"] if is_mobile and provider_choice == "Other" else "",
                   "mobile_holder_name": bank["account_holder_name"] if is_mobile else "",
                   "mobile_country": bank["country"] if is_mobile else "",
                   "account_ownership": bank["account_ownership"] or ""}
    profile = _student_profile(student)
    values = form_values or current or {"disbursement_method": "",
                                        "account_holder_name": student["full_name"],
                                        "mobile_holder_name": student["full_name"],
                                        "bank_country": student["country"] or "",
                                        "mobile_country": student["country"] or "",
                                        "currency": countries_lib.currency_for(student["country"] or "") or ""}
    selected_country = values.get("bank_country", "")
    bank_options = db.execute("SELECT id, bank_name FROM banks WHERE country=? AND is_active=1 ORDER BY bank_name",
                              (selected_country,)).fetchall() if selected_country else []
    return render_template("applications/bank.html", application=record, bank=bank, editable=editable,
                           values=values, errors=errors, countries=countries_lib.country_names(),
                           currencies=countries_lib.currency_codes(), bank_options=bank_options,
                           requirements=banking.requirements_for(selected_country),
                           all_requirements=banking.all_requirements(), account_types=banking.ACCOUNT_TYPE_LABELS,
                           ownership_text=banking.OWNERSHIP_CONFIRMATION,
                           mobile_ownership_text=mobile_money.OWNERSHIP_CONFIRMATION,
                           mobile_providers=mobile_money.PROVIDER_LABELS, ownership_options=mobile_money.OWNERSHIP,
                           masked_number=bank_security.masked(bank["account_last4"]) if bank else None,
                           problems=_application_problems(record), profile=profile,
                           **_step_context(record, "disbursement"))


# ---- review, submission, tracking -----------------------------------------
def _grouped_answers(data, pathway=None):
    """Answers grouped by step for review screens, followed by answers from earlier formats."""
    used = set(RETIRED_FIELDS) | set(pathways.RETIRED_FUNDING_FIELDS) | {"Institution Not Listed", "Consider for any suitable programme"}
    groups = []
    sections = [("personal", "Personal Information", APP_FIELDS["step_personal"]),
                ("academic", "Academic Background", None),
                ("choices", "University and Programme Preferences", APP_FIELDS["step_choices"]),
                ("funding", "Funding Requirements", pathways.FUNDING_FIELDS)]
    for key, title, fields in sections:
        if pathway and key == "funding" and not pathways.has_funding(pathway):
            used.update(fields)
            continue
        if pathway and key == "choices" and not pathways.has_admission(pathway) and not data.get("University Selection"):
            used.update(fields)
            continue
        if key == "academic":
            status = [("Current education status", data["Current Education Status"])] if data.get("Current Education Status") else []
            groups.append((key, title, status + pathways.academic_rows(data)))
            continue
        rows = []
        for field in fields:
            used.add(field)
            value = data.get(field)
            if isinstance(value, list):
                value = ", ".join(value)
            if field in ("Other Funding Purpose", "Preferred Study Level", "Study Destination", "Annual Household Income (optional)") and not value:
                continue  # only asked when it applies
            if field == "Phone Number with Country Code":
                value = student_accounts.display_phone(value)
            rows.append((FIELD_LABELS.get(field, field), value or ""))
        groups.append((key, title, rows))
    used.update(APP_FIELDS["step_academic"])
    extra = [(k, ", ".join(v) if isinstance(v, list) else v) for k, v in data.items() if k not in used and v]
    return groups, extra


def _historical_answers(data):
    """Retired essay answers kept in the record (shown read-only, never required)."""
    return [(k, data[k]) for k in pathways.RETIRED_FUNDING_FIELDS if data.get(k)]


@app.route("/application/review")
@login_required
def application_review():
    student=current_student(); record=_get_student_application(student["id"])
    if not record: return redirect(url_for("apply_pathway"))
    if not _student_can_edit(record):
        return redirect(url_for("application_dashboard"))
    blocked = _travel_documents_missing(record)
    if blocked:  # v20: the applicant cannot continue without both
        flash("Upload your " + " and ".join(blocked).lower() + " to continue.", "warning")
        return redirect(url_for("application_documents_step") + "#travel")
    data=_clean_application_payload(record["data_json"])
    groups, extra = _grouped_answers(data, record["pathway"])
    docs=g.db.execute("SELECT * FROM application_documents WHERE application_id=? ORDER BY document_key",
                      (record["id"],)).fetchall()
    bank = _bank_row(record["id"])
    return render_template("applications/review.html", application=record, groups=groups, extra=extra,
                           historical=_historical_answers(data), documents=docs, checklist=_doc_checklist(record, data),
                           bank=bank, masked_number=bank_security.masked(bank["account_last4"]) if bank else None, status_labels=pathways.DOCUMENT_STATUS_LABELS,
                           account_types=banking.ACCOUNT_TYPE_LABELS, choices=_funding_choices(record["id"]),
                           consider_any=data.get("Consider for any suitable programme") == "Yes",
                           travel_answers=journey.ANSWERS, travel=_travel(student["id"], [d["document_key"] for d in docs], record["id"]), alternatives=_alternatives(record["id"]),
                           submission_cycle=None if record["cycle_id"] else _submission_cycle(student["id"], record["pathway"], record["id"])[0],
                           problems=_application_problems(record, data), **_step_context(record, "review"))


@app.route("/application/submit", methods=["POST"])
@login_required
def application_submit():
    student=current_student(); record=_get_student_application(student["id"])
    if not record: abort(403)
    if record["status"] == funding.STATUS_SUBMITTED:  # the button was pressed twice: nothing is sent again
        flash(f"This application was already submitted. Reference: {record['reference']}", "info")
        return redirect(url_for("dashboard"))
    if not _student_can_edit(record): abort(403)
    data=_clean_application_payload(record["data_json"])
    problems = _application_problems(record, data)
    if not all(request.form.get(x)=="yes" for x in ("declaration_accuracy","declaration_guarantee","declaration_consent")):
        problems.setdefault("review", []).append("Accept all applicant declarations.")
    if problems:
        flash("Please complete the remaining items before submitting: " +
              "; ".join(p for items in problems.values() for p in items), "warning")
        return redirect(url_for("application_review"))
    resubmission = record["status"] != funding.STATUS_DRAFT
    cycle_id, exception = record["cycle_id"], None
    if not resubmission or not cycle_id:
        cycle, exception = _submission_cycle(student["id"], record["pathway"], record["id"])
        if cycle is None and resubmission:
            cycle = {"id": None}  # corrections requested by staff are never blocked by cycle dates
        elif cycle is None:
            flash("Applications are not being accepted at the moment because the current cycle has closed. "
                  "Your draft is saved; you can submit it when the next cycle opens.", "warning")
            return redirect(url_for("application_review"))
        cycle_id = cycle["id"]
    revision = (record["revision"] or 1) + (1 if resubmission else 0)
    pathway = record["pathway"]
    admission_status, funding_status = record["admission_status"], record["funding_status"]
    if pathways.has_admission(pathway) and admission_status in (None, "Draft", "Additional Information Required"):
        admission_status = "Submitted"
    if pathways.has_funding(pathway) and funding_status in (None, "Draft"):
        funding_status = "Submitted"
    g.db.execute("INSERT OR IGNORE INTO application_revisions(application_id,revision,status,data_json,note) VALUES(?,?,?,?,?)",
                 (record["id"], revision, "Submitted", json.dumps(data, ensure_ascii=False),
                  "Corrections resubmitted" if resubmission else "Initial submission"))
    g.db.execute(f"""UPDATE student_applications SET data_json=?, status='Submitted', revision=?, admission_status=?,
                    funding_status=?, cycle_id=?, document_rules=CASE WHEN status='Draft' OR submitted_at IS NULL THEN {pathways.DOCUMENT_RULES} ELSE document_rules END, submitted_at=COALESCE(submitted_at, CURRENT_TIMESTAMP),
                    updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                 (json.dumps(data, ensure_ascii=False), revision, admission_status, funding_status, cycle_id, record["id"]))
    if pathways.has_funding(pathway):
        # v11: keep the requested amount as integer cents (from the applicant's own answer).
        requested = None
        try:
            requested = funding.parse_amount(str(data.get("Amount Requested") or "").replace(",", ""))
        except ValueError:
            pass
        currency = str(data.get("Currency") or "").strip().upper()[:3] or None
        if requested and not record["funding_approved_cents"]:
            g.db.execute("UPDATE student_applications SET funding_requested_cents=?, funding_currency=COALESCE(?, funding_currency) WHERE id=?",
                         (requested, currency, record["id"]))
    if exception is not None:
        g.db.execute("UPDATE application_cycle_exceptions SET used_at=CURRENT_TIMESTAMP WHERE id=?", (exception["id"],))
        _record_history(record["id"], "Submitted", "Submitted under an administrator-authorized cycle exception")
    note = "Student resubmitted the application with corrections" if resubmission else \
        "Student submitted application: " + pathways.pathway_label(pathway)
    _record_history(record["id"], "Submitted", note)
    add_notification(g.db,student["id"],
                     f"Your {pathways.pathway_label(pathway)} application {record['reference']} has been received.")
    add_admin_notification(g.db, ("Student corrections submitted: " if resubmission else "New application submission: ")
                           + record["reference"] + " (" + pathways.pathway_label(pathway) + ")",
                           url_for("admin_application_detail", application_id=record["id"]))
    # Prepare the confirmation in the same transaction as the submission. It is queued only after commit,
    # so the email worker can never announce an application that was not saved.
    confirmation_kind = f"application_confirmation:{record['id']}:{revision}"
    if outbox.prepare(g.db, confirmation_kind, student["id"]):
        g.setdefault("emails_after_commit", []).append((confirmation_kind, student["id"], False))
    g.db.commit()
    _send_after_commit()
    _staff_email("new application", "An application was submitted and is waiting for review in the administrator area.")
    flash("Your application has been submitted successfully. Reference: " + record["reference"], "success")
    session["just_submitted"] = record["id"]
    return redirect(url_for("dashboard"))  # v15: track the application on the dashboard


@app.route("/application/withdraw", methods=["POST"])
@login_required
def application_withdraw():
    student = current_student(); record = _get_student_application(student["id"])
    if not record or record["status"] not in funding.STUDENT_WITHDRAWABLE_STATUSES:
        abort(403)
    if request.form.get("confirm") != "yes":
        flash("Tick the confirmation box to withdraw your application.", "warning")
        return redirect(url_for("application_dashboard"))
    g.db.execute("UPDATE student_applications SET status='Withdrawn', withdrawn_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                 (record["id"],))
    _record_history(record["id"], "Withdrawn", "Student withdrew the application")
    add_notification(g.db, student["id"], f"Your application {record['reference']} has been withdrawn.")
    g.db.commit()
    flash("Your application has been withdrawn. You can reopen it later if you change your mind.", "info")
    return redirect(url_for("application_dashboard"))


@app.route("/application/restart", methods=["POST"])
@login_required
def application_restart():
    student = current_student(); record = _get_student_application(student["id"])
    if not record or record["status"] != funding.STATUS_WITHDRAWN:
        abort(403)
    admission_status, funding_status = _component_defaults(record["pathway"])
    g.db.execute("""UPDATE student_applications SET status='Draft', status_reason=NULL, admission_status=?, funding_status=?,
                    updated_at=CURRENT_TIMESTAMP WHERE id=?""", (admission_status, funding_status, record["id"]))
    _record_history(record["id"], "Draft", "Student reopened the withdrawn application as a draft")
    g.db.commit()
    flash("Your application has been reopened as a draft. Your earlier answers were kept.", "success")
    return redirect(_first_step_url(record["pathway"]))


@app.route("/application/dashboard")
@login_required
def application_dashboard():
    """My Applications: start, continue, track and correct the connected application."""
    student=current_student(); record=_get_student_application(student["id"])
    docs=[]; history=[]; overview=None
    if record:
        docs=g.db.execute("SELECT * FROM application_documents WHERE application_id=? ORDER BY document_key",(record["id"],)).fetchall()
        history=g.db.execute("SELECT * FROM application_status_history WHERE application_id=? ORDER BY id DESC",(record["id"],)).fetchall()
        overview = _application_overview(record)
    return render_template("applications/dashboard.html", application=record, documents=docs, history=history,
                           overview=overview, checklist=_doc_checklist(record) if record else [],
                           status_labels=pathways.DOCUMENT_STATUS_LABELS,
                           editable=_student_can_edit(record),
                           withdrawable=bool(record) and record["status"] in funding.STUDENT_WITHDRAWABLE_STATUSES,
                           problems=_application_problems(record) if record else {},
                           pathway_info=pathways.PATHWAYS.get(record["pathway"]) if record else None,
                           steps=pathways.steps_for(record["pathway"]) if record else [],
                           masked_number=bank_security.masked(overview["bank"]["account_last4"])
                           if overview and overview["bank"] else None)


@app.route("/application/documents/<int:document_id>")
@login_required
def student_application_document(document_id):
    from flask import send_file
    student=current_student()
    doc=g.db.execute("""SELECT d.* FROM application_documents d JOIN student_applications a
        ON a.id=d.application_id WHERE d.id=? AND a.student_id=?""",
        (document_id,student["id"])).fetchone()
    if not doc: abort(404)
    return _send_application_file(doc)


def _allow_same_site_preview(response, mime_type):
    """Previews may be shown inside this site's own review pages (never framed by other sites)."""
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    if mime_type == "application/pdf":
        response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
    else:
        response.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; frame-ancestors 'self'"


def _send_application_file(doc):
    """Private document download; ?view=1 shows images and PDFs in the browser (still behind login)."""
    from flask import send_file
    path = os.path.join(APPLICATION_UPLOAD_DIR, os.path.basename(doc["stored_name"]))
    if not os.path.isfile(path):
        abort(404)
    inline = request.args.get("view") == "1" and doc["mime_type"] in ("application/pdf", "image/jpeg", "image/png")
    response = send_file(path, mimetype=doc["mime_type"], as_attachment=not inline, download_name=doc["original_name"],
                         conditional=True)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    if inline:
        _allow_same_site_preview(response, doc["mime_type"])
    return response


# ---- integrated applicant dashboard (Dashboard + My Profile) -----------------
@app.route("/dashboard")
@login_required
def dashboard():
    """My Applications: the full admission and funding details of the applicant's application."""
    context = _account_context()
    just_submitted = context["application"] is not None and session.pop("just_submitted", None) == context["application"]["id"]
    return render_template("dashboard.html", pending_choice=_pending_choice(context["application"]),
                           just_submitted=just_submitted, **context)


def _pending_choice(application):
    """A pathway (and university) chosen before registering, not yet started."""
    pending = session.get("pending_selection") or {}
    if pending.get("pathway") not in pathways.PATHWAYS or (application and _application_for(current_student(), pending["pathway"])):
        return None
    uni = g.db.execute("SELECT id, name, country FROM universities WHERE id=? AND is_active=1",
                       (pending.get("university_id"),)).fetchone() if pending.get("university_id") else None
    return dict(title=pathways.PATHWAYS[pending["pathway"]]["title"], university=uni, programme=pending.get("programme"))


@app.route("/my-dashboard")
@login_required
def my_dashboard():
    """v15.2 My Dashboard: the applicant's home page — status at a glance, what to do next, documents,
    profile, notifications and quick links. Full details stay on My Applications (/dashboard)."""
    context = _account_context()
    application = context["application"]
    docs = {"required": 0, "uploaded": 0, "accepted": 0, "rejected": 0}
    if application:
        by_key = {d["document_key"]: d for d in context["documents"]}
        for key, _label, _h, req in _doc_requirements(application):
            if req != pathways.REQUIRED:
                continue
            docs["required"] += 1
            d = by_key.get(key)
            if d:
                docs["uploaded"] += 1
                docs["accepted"] += d["status"] == "Verified"
                docs["rejected"] += d["status"] == "Rejected"
    joined = g.db.execute("SELECT created_at FROM users WHERE id=?", (context["user"]["id"],)).fetchone()
    unread = g.db.execute("SELECT COUNT(*) FROM notifications WHERE student_id=? AND is_read=0",
                          (context["student"]["id"],)).fetchone()[0]
    return render_template("my_dashboard.html", pending_choice=_pending_choice(application), doc_counts=docs,
                           welcome=request.args.get("welcome") == "1", joined=(joined[0] or "")[:10] if joined else "",
                           unread_count=unread, pathway_title=pathways.PATHWAYS[application["pathway"]]["title"] if application else None,
                           can_edit=_student_can_edit(application) if application else False,
                           suggested=_suggested_scholarships(context["student"], context["profile"], application),
                           my_scholarships=_my_scholarships(context["student"]["id"]), **context)


def _suggested_scholarships(student, profile, application, limit=3):
    """Verified scholarships whose listed countries and levels fit the applicant's own answers. A suggestion
    only: the provider decides eligibility."""
    country = _eligibility_country(student)
    intended = ""
    if application:
        answers = _clean_application_payload(application["data_json"])
        intended = answers.get("Intended Study Level") or answers.get("Preferred Study Level") or ""
    wanted = {"Bachelor's Degree": "undergraduate", "Master's Degree": "master", "Doctoral Degree": "phd"}.get(intended, "")
    picks = []
    for s in _open_scholarships():
        if s["shown_status"] == scholarships_lib.CLOSED:
            continue
        match = directory.eligibility_for(s["eligible_countries"], country)
        if match == "not_listed" or (wanted and wanted not in (s["education_levels"] or "").lower()):
            continue
        picks.append(({"listed": 0, "open": 1, "check": 2}[match], s))
    picks.sort(key=lambda x: x[0])
    return [s for _rank, s in picks[:limit]]


def _account_context():
    """Shared data for My Dashboard and My Profile."""
    db = g.db
    student = current_student()
    user = current_user()
    profile = _student_profile(student)
    application = _get_student_application(student["id"])
    overview = _application_overview(application) if application else None
    notifications = db.execute("SELECT * FROM notifications WHERE student_id = ? ORDER BY id DESC LIMIT 10",
                               (student["id"],)).fetchall()
    documents = db.execute("SELECT * FROM application_documents WHERE application_id=? ORDER BY uploaded_at DESC",
                           (application["id"],)).fetchall() if application else []
    labels = {k: label for k, label, _h, _r in _doc_requirements(application)} if application else {}
    personal_done = sum(1 for k in PERSONAL_REQUIRED if profile.get(k))
    academic_required = pathways.required_academic_fields(profile, application["pathway"] if application else "funding")
    academic_done = sum(1 for k in academic_required if profile.get(k))
    profile_completion = round(100 * (personal_done + academic_done) / max(1, len(PERSONAL_REQUIRED) + len(academic_required)))
    return dict(
        opportunities=_opportunities(student),
        student=student, user=user, profile=profile, application=application, overview=overview,
        notifications=notifications, documents=documents, doc_labels=labels,
        status_labels=pathways.DOCUMENT_STATUS_LABELS, profile_completion=profile_completion,
        problems=_application_problems(application) if application else {},
        pathway_info=pathways.PATHWAYS.get(application["pathway"]) if application else None,
        academic=_academic_form_context(profile), countries=countries_lib.country_names(),
        masked_number=bank_security.masked(overview["bank"]["account_last4"]) if overview and overview["bank"] else None,
        labels=FIELD_LABELS,
        funding_view=_student_funding_view(application), admission_view=_student_admission_view(application),
        issued_admission_documents=_issued_admission_documents(application),
        placement_status=journey.placement_status(application, bool(application) and bool(_active_letters(application["id"]))),
        placement_statuses=journey.PLACEMENT_STATUSES,
        placement_blocked=_placement_blocked(application) if application else [],
        resume_url=_resume_url(application) if application else None,
        **_journey_context(student, application, profile_completion == 100, documents),
        **_applicant_summary(application, documents))


def _journey_context(student, application, profile_done, documents):
    """v17: the journey tracker, passport and visa view, letters, preferences, messages and the requirements list."""
    db = g.db
    keys = {d["document_key"] for d in documents}
    temporary = _temporary_keys(application["id"] if application else None)  # a GTDC record lets the student continue; the real document is still needed
    accepted = {d["document_key"] for d in documents if d["status"] == "Verified"} - temporary
    travel = _travel(student["id"], keys, application["id"] if application else None)
    pending = session.get("pending_selection") or {}
    pathway = application["pathway"] if application else pending.get("pathway")
    app_id = application["id"] if application else 0
    dates = {"account": db.execute("SELECT created_at FROM users WHERE id=?", (student["user_id"],)).fetchone()[0]}
    if application:
        dates.update(submitted=application["submitted_at"], final=application["final_stage_at"] if application["final_stage"] == journey.FINAL_COMPLETED else None)
        sent = db.execute("SELECT submitted_on FROM university_submissions WHERE application_id=? AND (university_id IS NULL OR university_id=?) ORDER BY id DESC LIMIT 1",
                          (app_id, application["university_id"])).fetchone()
        decision = _latest_decision(app_id)
        dates.update(processing=sent[0] if sent else None, offer=decision["decision_date"] if decision else None)
    items, funding_items = journey.stages(application, admission=pathways.has_admission(pathway), funding=pathways.has_funding(pathway),
                           profile_done=profile_done, university=application["university_name"] if application else None,
                           travel=travel, accepted_keys=accepted, dates=dates)
    requirements = []
    if application:
        problems = _application_problems(application)
        if application["status"] == funding.STATUS_DRAFT:
            for key, title in _application_steps(application):
                if key not in ("documents", "review"):
                    requirements.append(dict(label=title, done=key not in problems, note="" if key not in problems else "To complete",
                                             url=url_for("application_form", step=key)))
        by_key = {d["document_key"]: d for d in documents}
        for key, label, _h, req in _doc_requirements(application):
            doc = by_key.get(key)
            if not doc and req not in (pathways.REQUIRED, pathways.FOR_PLACEMENT, pathways.WHEN_AVAILABLE, pathways.AT_THIS_STAGE):
                continue
            requirements.append(dict(label=label, done=bool(doc) and doc["status"] != "Rejected",
                                     note=pathways.DOCUMENT_STATUS_LABELS.get(doc["status"], doc["status"]) if doc else "To be added",
                                     url=url_for("application_documents_step") + f"#doc-{key}"))
    return dict(journey_stages=items, journey_now=journey.current_stage(items), funding_stages=funding_items,
                funding_now=journey.current_stage(funding_items) if any(s["state"] != journey.NEXT for s in funding_items) else None, travel=travel, requirements_list=requirements,
                travel_stage=bool(application) and _travel_stage(application),
                travel_required=_travel_required(application) if application else (),
                travel_blocked=_travel_documents_missing(application) if application else [],
                placement_waits=bool(application) and _placement_waits(application),
                offer=bool(application) and application["admission_status"] in pathways.ADMISSION_ACCEPTED,
                visa=_visa_view(app_id), visa_next_step=VISA_NEXT_STEP,
                alternatives=_alternatives(app_id), university_letters=_active_letters(app_id),
                last_message=db.execute("SELECT * FROM student_messages WHERE student_id=? ORDER BY id DESC LIMIT 1",
                                        (student["id"],)).fetchone())


def _active_letters(application_id):
    """Official university letters the student may open (the latest first)."""
    return g.db.execute("""SELECT l.*, u.name AS university_name FROM university_admission_letters l
                           LEFT JOIN universities u ON u.id=l.university_id
                           WHERE l.application_id=? AND l.status='Active' ORDER BY l.id DESC""", (application_id,)).fetchall()


# v14 applicant wording for the funding component (allocation is never shown as payment).
_EDUCATION_FUNDING_LABELS = {"Submitted": "Funding Assessment", "Under Review": "Funding Assessment",
                             "Approved": "Funding Approved — Awaiting Allocation",
                             "Awaiting Funding": "Funding Approved — Awaiting Allocation", "Partially Allocated": "Partially Allocated",
                             "Fully Allocated": "Fully Allocated", "Ready for Disbursement": "Awaiting Disbursement",
                             "Partially Disbursed": "Partially Disbursed", "Fully Disbursed": "Fully Disbursed",
                             "Not Approved": wording.student_status("Not Approved")}


def _education_funding_label(status):
    return _EDUCATION_FUNDING_LABELS.get(status, status)


def _issued_admission_documents(application):
    if not application:
        return []
    return g.db.execute("""SELECT id, document_type, reference, issued_at FROM admission_documents
                           WHERE application_id=? AND status='Issued' ORDER BY id DESC""", (application["id"],)).fetchall()


_SIMPLE_STATUS_TONE = {"Application In Progress": "info", "Application Submitted": "primary", "Under Review": "primary",
                       "Admission Processing": "primary", "Funding Assessment": "primary",
                       "Additional Information Required": "warning", "Funding Approved": "success", "Funding Disbursement Processing": "success", "Outcome Available": "secondary", "Completed": "success",
                       "Admission Offer Received": "success", "Admission Letter Received": "success", "Preparation for International Study": "success"}


def _profile_status():
    """Status before an application exists."""
    profile = _student_profile(current_student())
    needed = PERSONAL_REQUIRED + pathways.required_academic_fields(profile)
    if all(profile.get(k) for k in needed):
        return "Profile Completed"
    return "Profile In Progress" if any(profile.get(k) for k in ("Date of Birth", "Citizenship", "Residential Address", "Education Level")) \
        else "Account Created"


def _applicant_summary(application, documents):
    """v13: one simple status, the missing documents and the applicant's next actions, worked out from stored data."""
    actions = []
    if not application:
        return dict(simple_status=_profile_status(), status_tone="secondary", missing_documents=[], outcome_notes=[], next_actions=[
            dict(title="Start your application", text="Choose university admission, funding, or both.",
                 url=url_for("apply_pathway"), button="Start application")])
    status = application["status"]
    requirements = _doc_requirements(application)
    by_key = {d["document_key"]: d for d in documents}
    labels = {k: label for k, label, _h, _r in requirements}
    missing = [(k, labels[k]) for k, _l, _h, req in requirements if req == pathways.REQUIRED and k not in by_key]
    rejected = [d for d in documents if d["status"] == "Rejected" and d["document_key"] in labels]
    closed = status in (funding.STATUS_WITHDRAWN, funding.STATUS_CLOSED, funding.STATUS_REJECTED)
    if not closed:
        for d in rejected:
            actions.append(dict(title=f"{labels[d['document_key']]}: please upload a new copy",
                                text=("What to improve: " + d["rejection_reason"].rstrip(".") + ". " if d["rejection_reason"] else "")
                                + "The rest of your application is safe.",
                                url=url_for("application_documents_step") + f"#doc-{d['document_key']}", button="Replace document"))
        if status == funding.STATUS_DRAFT and len(missing) > 2:
            # One clear step instead of a long list while the applicant is still filling in the form.
            actions.append(dict(title=f"Add your supporting documents ({len(missing)} to add)", text=", ".join(l for _k, l in missing) + ".",
                                url=url_for("application_documents_step"), button="Upload documents"))
        else:
            for key, label in missing:
                actions.append(dict(title=f"Add your {label}", text="Needed to complete your application.",
                                    url=url_for("application_documents_step") + f"#doc-{key}", button="Upload document"))
    if status in (funding.STATUS_INFO_REQUIRED, funding.STATUS_DOCS_REQUIRED):
        actions.append(dict(title="More information needed", text=application["status_reason"] or "Please update your application.",
                            url=url_for("application_dashboard"), button="Update application"))
    elif status == funding.STATUS_DRAFT:
        problems = {k: v for k, v in _application_problems(application).items() if k != "documents"}
        if problems:
            todo = list(dict.fromkeys(pathways.STEP_TITLES[pathways.stage_of(k)] for k, _t in _application_steps(application) if k in problems))
            actions.insert(0, dict(title="Continue your application", text="Still to complete: " + ", ".join(todo) + ".",
                                   url=_resume_url(application), button="Continue application"))
        elif not missing:
            actions.append(dict(title="Ready to submit", text="Check your answers and submit your application.",
                                url=url_for("application_review"), button="Review and submit"))
    if application["verification_status"] == "Issues Found" and application["verification_note"] and not closed:
        actions.append(dict(title="Please correct your details", text=application["verification_note"],
                            url=url_for("application_dashboard"), button="Open application"))
    if pathways.has_funding(application["pathway"]) and status != funding.STATUS_DRAFT and not closed and not _bank_row(application["id"]):
        actions.append(dict(title="Add your payment details", text="Add the bank account or mobile money number for your funding.",
                            url=url_for("application_bank"), button="Add details"))
    temporary = _temporary_keys(application["id"])
    if temporary and status != funding.STATUS_DRAFT and not closed:
        names = [pathways.DOCUMENT_CATALOGUE[k][0].lower() for k in pathways.TRAVEL_DOCUMENTS if k in temporary]
        actions.append(dict(title="Upload your real " + " and ".join(names) + " when ready", text="You used a temporary record to continue. The real document is still needed.",
                            url=url_for("travel_documents"), button="Passport and visa"))
    if pathways.has_admission(application["pathway"]) and not closed:
        keys = set(by_key) - temporary
        travel = _travel(application["student_id"], keys, application["id"])
        accepted_keys = {k for k, d in by_key.items() if d["status"] == "Verified"} - temporary
        if _travel_stage(application):
            if not journey.travel_ready(travel, accepted_keys) and not application["final_stage"] == journey.FINAL_COMPLETED:
                todo = [text for text, needed in (("passport", "passport" not in keys or travel["expired"]),
                                                  ("student visa", "student_visa" not in keys and travel["visa"] != journey.VISA_NOT_NEEDED)) if needed]
                if todo:
                    actions.append(dict(title="Prepare your " + " and ".join(todo), text="Update your progress and add a copy when you have it.",
                                        url=url_for("travel_documents"), button="Passport and visa"))
        elif not _travel_required(application):  # otherwise they are already in the list of missing documents
            todo = ["passport"] if "passport" not in keys else []
            if todo:
                actions.append(dict(title="Upload your " + " and ".join(todo), text=("Needed for the university part only. Your funding application continues without it." if application["pathway"] == "both" else
                                          "If you do not have one yet, open this page to tell us and get assistance."),
                                    url=url_for("travel_documents"), button="Passport and visa"))
    # One simple status for the whole application.
    if closed:
        simple = "Outcome Available" if status == funding.STATUS_REJECTED else "Completed"
    elif status == funding.STATUS_DRAFT:
        simple = "Application In Progress"
    elif rejected or missing or status in (funding.STATUS_INFO_REQUIRED, funding.STATUS_DOCS_REQUIRED) \
            or application["verification_status"] == "Issues Found":
        simple = "Additional Information Required"
    elif application["funding_status"] == "Disbursed" or application["admission_status"] in pathways.ADMISSION_ACCEPTED:
        # v17: an offer is not the end of the journey; "Completed" is recorded by staff at the final stage. A combined
        # application stays under review until the funding part is decided too.
        if application["admission_status"] not in pathways.ADMISSION_ACCEPTED:
            simple = "Under Review" if pathways.has_admission(application["pathway"]) else "Completed"
        elif application["final_stage"]:
            simple = "Completed" if application["final_stage"] == journey.FINAL_COMPLETED else application["final_stage"]
        elif pathways.has_funding(application["pathway"]) and application["funding_status"] not in pathways.FUNDING_ALLOCATABLE + ("Declined",):
            simple = "Under Review"
        else:
            simple = "Admission Letter Received"
    elif application["admission_status"] in ("Rejected by University", "Admission Declined") \
            and (not pathways.has_funding(application["pathway"]) or application["funding_status"] == "Declined"):
        simple = "Outcome Available"
    elif application["funding_status"] in ("Approved", "Disbursement Pending"):
        simple = "Funding Approved"
    elif application["funding_status"] == "Declined" and not pathways.has_admission(application["pathway"]):
        simple = "Outcome Available"
    elif status == funding.STATUS_SUBMITTED:
        simple = "Application Submitted"
    else:
        simple = "Under Review"
    if simple == "Under Review":
        if application["admission_status"] in ("Preparing University Application",) + pathways.ADMISSION_SENT:
            simple = "Admission Processing"
        elif not pathways.has_admission(application["pathway"]) and application["verification_status"] == "Verified":
            simple = "Funding Assessment"
    elif simple == "Funding Approved" and application["funding_status"] == "Disbursement Pending":
        simple = "Funding Disbursement Processing"
    required_keys = [k for k, _l, _h, req in requirements if req == pathways.REQUIRED]
    accepted = sum(1 for k in required_keys if k in by_key and by_key[k]["status"] == "Verified")
    if rejected:
        doc_status = "A new copy is requested"
    elif missing:
        doc_status = "Documents still to be added"
    elif required_keys and accepted == len(required_keys):
        doc_status = "All required documents accepted"
    else:
        doc_status = f"Under Review ({accepted} of {len(required_keys)} accepted)"
    decision = _latest_decision(application["id"])
    drafts = g.db.execute("SELECT COUNT(*) FROM admission_documents WHERE application_id=? AND status='Draft'",
                          (application["id"],)).fetchone()[0]
    outcome_notes = []
    if status != funding.STATUS_WITHDRAWN:
        if status == funding.STATUS_REJECTED or application["funding_status"] == "Declined":
            outcome_notes.append(wording.NEXT_STEPS["funding" if pathways.has_funding(application["pathway"]) else "admission"])
        if application["admission_status"] in ("Rejected by University", "Admission Declined"):
            outcome_notes.append(wording.NEXT_STEPS["admission"])
    return dict(outcome_notes=list(dict.fromkeys(outcome_notes)), simple_status=simple, status_tone=_SIMPLE_STATUS_TONE[simple], missing_documents=[l for _k, l in missing],
                next_actions=actions, document_verification=doc_status, admission_decision=decision,
                admission_document_pending=bool(drafts))


def _student_funding_view(application):
    """The applicant's own funding figures (v11). Only their own application; amounts in integer cents."""
    if not application or not pathways.has_funding(application["pathway"]) or application["status"] == "Draft":
        return None
    db = g.db
    money = allocation_lib.application_money(db, application["id"])
    bank = _bank_row(application["id"])
    approved = application["funding_approved_cents"] or 0
    alloc_date = db.execute("SELECT MAX(created_at) FROM funding_allocations WHERE application_id=? AND status='Allocated'",
                            (application["id"],)).fetchone()[0]
    paid_date = db.execute("SELECT MAX(disbursement_date) FROM application_disbursements WHERE application_id=? AND status='Disbursed'",
                           (application["id"],)).fetchone()[0]
    return dict(currency=application["funding_currency"] or "KES", requested=application["funding_requested_cents"],
                approved=approved or None, allocated=money["allocated"], disbursed=money["disbursed"],
                remaining=max(0, approved - money["disbursed"]) if approved else None,
                status=_education_funding_label(allocation_lib.student_funding_status(
                    application, money, bool(bank) and bank["review_status"] == "Verified")),
                paid_to=(f"{bank['bank_name']} · {bank_security.masked(bank['account_last4'])}" if bank else None),
                paid_to_verified=bool(bank) and bank["review_status"] == "Verified",
                allocation_date=(alloc_date or "")[:10] or None, disbursement_date=paid_date)


def _student_admission_view(application):
    if not application or not pathways.has_admission(application["pathway"]) or application["status"] == "Draft":
        return None
    issued = g.db.execute("SELECT COUNT(*) FROM admission_documents WHERE application_id=? AND status='Issued'",
                          (application["id"],)).fetchone()[0]
    return dict(status=application["admission_status"], issued=issued)


def _sync_profile_to_editable_application(student, values):
    for mine in _student_applications(student["id"]):  # every application that is still open for changes
        record = _application_row(mine["id"])
        if not _student_can_edit(record):
            continue
        data = _clean_application_payload(record["data_json"])
        data.update(values)
        g.db.execute("UPDATE student_applications SET data_json=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                     (json.dumps(data, ensure_ascii=False), record["id"]))


@app.route("/dashboard/personal", methods=["POST"])
@login_required
def dashboard_personal():
    student = current_student()
    data = _student_profile(student)
    errors = _save_personal(data, request.form)
    if not data.get("Full Legal Name"):
        errors.append("Please enter your full name.")
    if errors:
        for e in errors:
            flash(e, "danger")
        return redirect(url_for("profile") + "#personal")
    values = {k: data.get(k, "") for k in APP_FIELDS["step_personal"]}
    _save_profile(student["id"], values)
    _sync_profile_to_editable_application(student, values)
    g.db.commit()
    flash("Your personal information has been updated.", "success")
    return redirect(url_for("profile") + "#personal")


@app.route("/dashboard/academic", methods=["POST"])
@login_required
def dashboard_academic():
    student = current_student()
    data = _student_profile(student)
    errors = _save_academic(data, request.form)
    values = {k: data.get(k, "") for k in APP_FIELDS["step_academic"] + ["Institution Not Listed"]}
    _save_profile(student["id"], values)
    _sync_profile_to_editable_application(student, values)
    g.db.commit()
    for e in errors:
        flash(e, "danger")
    if not errors:
        flash("Your academic profile has been updated.", "success")
    return redirect(url_for("profile") + "#academic")


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    """My Profile: personal information, academic background and account settings (separate from My Dashboard)."""
    if request.method == "POST":
        student = current_student()
        full_name = " ".join((request.form.get("full_name") or "").split())
        phone = (request.form.get("phone") or "").strip()
        country = (request.form.get("country") or "").strip()
        phone = student_accounts.parse_any_phone(phone, current_student()["registration_country"])
        if not full_name or len(full_name) > 160 or not phone or country not in countries_lib.country_names():
            flash("Enter your full name, a valid phone number with country code and your country.", "danger")
        else:
            g.db.execute("UPDATE students SET full_name=?, phone=?, country=? WHERE id=?",
                         (full_name, phone, country, student["id"]))
            g.db.commit()
            flash("Your profile has been updated.", "success")
        return redirect(url_for("profile") + "#personal")
    return render_template("profile.html", **_account_context())


@app.route("/account/password", methods=["POST"])
@login_required
def change_password():
    user = current_user()
    current = request.form.get("current_password") or ""
    new = request.form.get("new_password") or ""
    if not check_password_hash(user["password_hash"], current):
        flash("Your current password is incorrect.", "danger")
    elif student_accounts.password_error(new, user["email"]):
        flash(student_accounts.password_error(new, user["email"]), "danger")
    elif new != (request.form.get("confirm_password") or ""):
        flash("The new passwords do not match.", "danger")
    else:
        hashed = generate_password_hash(new)
        g.db.execute("UPDATE users SET password_hash=? WHERE id=?", (hashed, user["id"]))
        g.db.commit()
        session["pw"] = _password_fingerprint(hashed)  # this device stays signed in; every other one is signed out
        flash("Your password has been changed.", "success")
    return redirect(url_for("profile") + "#settings")


# =======================================================================
# ADMIN: centralized application review, bank verification, funding pools,
# allocations, disbursements, reports, audit logs and staff roles.
# =======================================================================
APPLICATION_SORTS = {"changed": ("Changed last", "updated_at DESC, id DESC"), "waiting": ("Waiting longest", "since, id"),
                     "newest": ("Submitted last", "submitted_at DESC, id DESC"), "name": ("Student name", "full_name COLLATE NOCASE, id")}


@app.route("/admin/applications")
@permission_required("view_applications")
def admin_applications():
    a = request.args
    q = a.get("q", "").strip()[:120]
    status = a.get("status", "")
    country = a.get("country", "").strip()
    bank = a.get("bank", "")
    pathway = a.get("pathway", "")
    cycle_id = a.get("cycle", "")
    university_id = a.get("university", "")
    applicant_country = a.get("applicant_country", "").strip()
    verification = a.get("verification", "")
    funding_decision = a.get("funding", "")
    disbursement = a.get("disbursement", "")
    view, sort = a.get("view", ""), a.get("sort", "")
    sql = f"""SELECT a.*, {work_steps.NEXT_SQL} AS step, {work_steps.SINCE_SQL} AS since, s.full_name, s.country AS student_country, u.email, un.name AS university_name,
                    un.country AS university_country, b.review_status AS bank_review_status, c.name AS cycle_name
             FROM student_applications a JOIN students s ON s.id=a.student_id
             JOIN users u ON u.id=s.user_id
             LEFT JOIN universities un ON un.id=a.university_id
             LEFT JOIN application_cycles c ON c.id=a.cycle_id
             LEFT JOIN student_bank_details b ON b.student_application_id=a.id WHERE 1=1"""
    args = []
    if status in funding.APPLICATION_STATUSES or status in funding.LEGACY_STATUSES:
        sql += " AND a.status=?"; args.append(status)
    elif status == "corrections":
        sql += " AND a.status IN (?,?)"; args += [funding.STATUS_INFO_REQUIRED, funding.STATUS_DOCS_REQUIRED]
    elif status == "funding_decision":
        sql += " AND a.verification_status='Verified' AND a.funding_status IN ('Submitted','Under Review','Eligible')"
    elif status == "awaiting_review":
        sql += " AND a.status IN ('Submitted','Under Review') AND COALESCE(a.verification_status,'Not Started')<>'Verified'"
    if country:
        sql += " AND un.country=?"; args.append(country)
    if bank in banking.REVIEW_STATUSES:
        sql += " AND b.review_status=?"; args.append(bank)
    if pathway in pathways.PATHWAYS:
        sql += " AND a.pathway=?"; args.append(pathway)
    if cycle_id == "none":
        sql += " AND a.cycle_id IS NULL"
    elif cycle_id.isdigit():
        sql += " AND a.cycle_id=?"; args.append(int(cycle_id))
    if university_id.isdigit():
        sql += " AND a.university_id=?"; args.append(int(university_id))
    if applicant_country:
        sql += " AND s.country=?"; args.append(applicant_country)
    if verification in pathways.VERIFICATION_STATUSES:
        sql += " AND COALESCE(a.verification_status,'Not Started')=?"; args.append(verification)
    if funding_decision in pathways.FUNDING_STATUSES:
        sql += " AND a.funding_status=?"; args.append(funding_decision)
    if disbursement == "awaiting":
        sql += " AND a.funding_status='Approved'"
    elif disbursement in ("Disbursement Pending", "Disbursed"):
        sql += " AND a.funding_status=?"; args.append(disbursement)
    if q:
        sql += " AND (s.full_name LIKE ? OR a.reference LIKE ? OR u.email LIKE ?)"; args += [f"%{q}%"] * 3
    if view in (work_steps.ACTION, work_steps.WAITING, work_steps.FINISHED):
        chosen = work_steps.keys(view)
        sql = f"SELECT * FROM ({sql}) WHERE step IN ({','.join('?' * len(chosen))})"; args += chosen
    else:
        sql = f"SELECT * FROM ({sql})"
    if sort not in APPLICATION_SORTS:
        sort = "waiting" if view == work_steps.ACTION else "changed"
    rows = g.db.execute(f"{sql} ORDER BY {APPLICATION_SORTS[sort][1]} LIMIT 500", args).fetchall()
    rows = [dict(r, days=work_steps.days_since(r["since"])) for r in rows]
    countries = [r[0] for r in g.db.execute(
        "SELECT DISTINCT un.country FROM student_applications a JOIN universities un ON un.id=a.university_id ORDER BY 1")]
    applicant_countries = [r[0] for r in g.db.execute(
        """SELECT DISTINCT s.country FROM student_applications a JOIN students s ON s.id=a.student_id
           WHERE s.country IS NOT NULL AND s.country<>'' ORDER BY 1""")]
    universities_used = g.db.execute(
        """SELECT DISTINCT un.id, un.name FROM student_applications a JOIN universities un ON un.id=a.university_id
           ORDER BY un.name COLLATE NOCASE""").fetchall()
    return render_template("applications/admin_list.html", view=view, sort=sort, sorts=[(k, v[0]) for k, v in APPLICATION_SORTS.items()], steps=work_steps.STEPS,
                           waited=work_steps.waited, overdue_days=work_steps.OVERDUE_DAYS, applications=rows, q=q, status=status, country=country,
                           bank=bank, statuses=funding.APPLICATION_STATUSES, countries=countries,
                           bank_statuses=banking.REVIEW_STATUSES, pathway=pathway,
                           pathway_options=[(c, pathways.PATHWAYS[c]["short"]) for c in pathways.PATHWAY_ORDER],
                           pathway_label=pathways.pathway_label, cycles=_all_cycles(), cycle_id=cycle_id,
                           universities_used=universities_used, university_id=university_id,
                           applicant_countries=applicant_countries, applicant_country=applicant_country,
                           verification=verification, verification_statuses=pathways.VERIFICATION_STATUSES,
                           funding_decision=funding_decision, funding_statuses=pathways.FUNDING_STATUSES,
                           disbursement=disbursement,
                           cycle_options=[(c["id"], c["name"]) for c in _all_cycles()],
                           university_options=[(u["id"], u["name"]) for u in universities_used],
                           country_options=[(c, c) for c in countries],
                           applicant_country_options=[(c, c) for c in applicant_countries],
                           status_options=[(x, x) for x in funding.APPLICATION_STATUSES],
                           verification_options=[(x, x) for x in pathways.VERIFICATION_STATUSES],
                           funding_options=[(x, x) for x in pathways.FUNDING_STATUSES],
                           bank_options=[(x, x) for x in banking.REVIEW_STATUSES])


def _admin_application_record(application_id):
    return g.db.execute(f"""SELECT a.*, {work_steps.NEXT_SQL} AS step, s.full_name, s.phone AS student_phone, u.email,
                                  un.name AS university_name, un.country AS university_country,
                                  o.title AS opportunity_title
                           FROM student_applications a JOIN students s ON s.id=a.student_id
                           JOIN users u ON u.id=s.user_id
                           LEFT JOIN universities un ON un.id=a.university_id
                           LEFT JOIN funding_opportunities o ON o.id=a.opportunity_id
                           WHERE a.id=?""", (application_id,)).fetchone()


def _log_application(application_id, action, details):
    g.db.execute("INSERT INTO application_audit_log(application_id,actor_user_id,action,details) VALUES(?,?,?,?)",
                 (application_id, session["user_id"], action, (details or "")[:2000]))


def _sent_to_university(record):
    """True when the application was really sent to the university currently selected."""
    return record["admission_status"] in pathways.ADMISSION_SENT or g.db.execute(
        "SELECT 1 FROM university_submissions WHERE application_id=? AND university_id=?",
        (record["id"], record["university_id"])).fetchone() is not None


def _placement_message(record):
    return ("The university part waits for the student's " + " and ".join(_placement_blocked(record)).lower()
            + ". The funding part can continue." if pathways.has_funding(record["pathway"])
            else "The university part waits for the student's " + " and ".join(_placement_blocked(record)).lower() + ".")


def _set_component_status(record, component, status, note):
    """Independent admission / funding decision. Returns an error message or None."""
    db = g.db
    if record["status"] in (funding.STATUS_DRAFT, funding.STATUS_WITHDRAWN):
        return "Draft and withdrawn applications cannot be reviewed until the student submits them."
    if component == "verification":
        if status not in pathways.VERIFICATION_ADMIN_SETTABLE:
            return "Select a valid verification status."
        if status == "Issues Found" and not note:
            return "Describe the verification issues so the applicant knows what to correct."
        previous = record["verification_status"]
        if previous == "Verified" and status != "Verified" and record["funding_status"] in pathways.FUNDING_ALLOCATABLE:
            return "Verification cannot be reopened after funding approval; record a correction note instead."
        db.execute("UPDATE student_applications SET verification_status=?, verification_note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                   (status, note or None, record["id"]))
        text = {"In Progress": "Africa ScholarBridge staff have started verifying your application.",
                "Verified": "Your application information and documents have been verified.",
                "Issues Found": "Verification needs a little more information from you."}[status]
    elif component == "admission":
        if not pathways.has_admission(record["pathway"]):
            return "This application does not include university admission."
        if status not in pathways.ADMISSION_ADMIN_SETTABLE:
            return "Select a valid admission status."
        if status == "University Decision Pending" and not _sent_to_university(record):
            return "Record the submission to the university first (University Admissions)."
        if record["admission_status"] in pathways.ADMISSION_ACCEPTED and status != "Applicant Withdrawn":
            return "An admission offer is recorded, so the processing status can no longer go back."
        if status in pathways.ADMISSION_UNIVERSITY_DECISIONS:
            return ("Record the university's decision with its reference and date in University Admissions, "
                    "so the decision and its evidence are kept on record.")
        if status in pathways.ADMISSION_NOTE_REQUIRED and not note:
            return "Enter the information the applicant needs to provide."
        if status == "Preparing University Application" and _placement_blocked(record):
            return _placement_message(record)
        previous = record["admission_status"]
        db.execute("UPDATE student_applications SET admission_status=?, admission_note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                   (status, note or None, record["id"]))
        if status == "Additional Information Required":
            db.execute("UPDATE student_applications SET status='Additional Information Required', status_reason=? WHERE id=?",
                       (note, record["id"]))
        text = {"Under Review": "Your university admission application is under review.",
                "Additional Information Required": "More information is needed for your university admission application.",
                "Preparing University Application": "Our team has reviewed your application and is preparing it for the university. "
                                                    "We will tell you when it has been sent.",
                "University Decision Pending": "We are waiting for the university's decision on your admission application.",
                "Applicant Withdrawn": "Your university admission application has been recorded as withdrawn."}[status]
    else:
        if not pathways.has_funding(record["pathway"]):
            return "This application does not include education funding."
        if status not in pathways.FUNDING_ADMIN_SETTABLE:
            return "Select a valid funding status. Disbursement statuses are set by recorded disbursements."
        if status in pathways.FUNDING_NOTE_REQUIRED and not note:
            return "Record the reason for this funding decision."
        if status == "Approved" and record["verification_status"] != "Verified":
            return "Funding can be approved only after the application has been verified."
        previous = record["funding_status"]
        if previous in ("Disbursement Pending", "Disbursed"):
            return "Funding with recorded disbursements cannot change status here; correct the disbursement records instead."
        if previous == "Approved" and status != "Approved" and funding.active_allocation(db, record["id"]) is not None:
            return "Cancel the funding allocation before changing an approved funding decision."
        if status == "Approved":
            # v11: the administrator approves a specific amount; only approved applications enter the queue.
            try:
                approved_cents = funding.parse_amount(request.form.get("approved_amount"))
            except ValueError:
                return "Enter the approved funding amount."
            currency = (request.form.get("approved_currency") or record["funding_currency"] or "").strip().upper()
            if not funding.valid_currency(currency):
                return "Enter the currency of the approved amount (for example KES)."
            if record["funding_requested_cents"] and currency == (record["funding_currency"] or currency) \
                    and approved_cents > record["funding_requested_cents"]:
                return "The approved amount cannot be more than the amount the applicant requested."
            db.execute("""UPDATE student_applications SET funding_approved_cents=?, funding_currency=?,
                          funding_approved_at=CURRENT_TIMESTAMP, funding_approved_by_user_id=? WHERE id=?""",
                       (approved_cents, currency, session["user_id"], record["id"]))
            note = f"{note} (approved {funding.format_amount(approved_cents, currency)})"
            g.allocation_trigger = "funding approved"
        db.execute("UPDATE student_applications SET funding_status=?, funding_note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                   (status, note or None, record["id"]))
        text = {"Under Review": "Your funding application is under review.",
                "Eligible": "Your funding application has been assessed as eligible.",
                "Matched With Funding Opportunity": "Your funding application has been matched with a funding opportunity.",
                "Referred to Provider": "Your funding application has been referred to a funding provider.",
                "Provider Decision Pending": "A funding provider decision on your application is pending.",
                "Approved": "Your funding application has been approved. Disbursement is a separate step; "
                            "we will notify you as it progresses.",
                "Declined": "Funding was not awarded to your application in this round. You can explore other "
                            "scholarships now and apply again in a later cycle."}[status]
    if record["status"] == funding.STATUS_SUBMITTED:
        db.execute("UPDATE student_applications SET status='Under Review' WHERE id=?", (record["id"],))
    _record_history(record["id"], status, note, component)
    _log_application(record["id"], f"{component}_status_changed", f"{previous} -> {status}")
    audit_admin_action(db, f"{component}_decision", f"Application {record['reference']}", note or status,
                       {"previous": previous, "new": status})
    if note and status in ("Additional Information Required", "Declined", "Admission Declined", "Issues Found"):
        text += " Note: " + note[:500]
    add_notification(db, record["student_id"], text)
    _application_email(record["student_id"], "Africa ScholarBridge application update",
                       "Your application status has changed. Sign in to your dashboard for details.")
    return None


# ---- v13 review queues ----------------------------------------------------------------
# Each queue holds one kind of pending decision, oldest first. After a decision is saved the next
# pending item opens automatically; nothing is ever decided automatically.
ID_FRONT, ID_BACK = "national_id_front", "national_id_back"
REVIEW_QUEUES = {
    "personal": dict(title="Personal information", perm="review_applications", kind="application",
                     accept="Accept", reject="Reject", reject_hint="What must the applicant correct?"),
    "id_front": dict(title="National ID — front side", perm="review_applications", kind="document",
                     accept="Accept", reject="Reject", reject_hint="Why is the document not acceptable?"),
    "id_back": dict(title="National ID — back side", perm="review_applications", kind="document",
                    accept="Accept", reject="Reject", reject_hint="Why is the document not acceptable?"),
    "documents": dict(title="Passport, academic and other documents", perm="review_applications", kind="document",
                      accept="Accept", reject="Reject", reject_hint="Why is the document not acceptable?"),
    "funding": dict(title="Funding applications", perm="review_applications", kind="application",
                    accept="Approve funding", reject="Decline funding", reject_hint="Reason for declining"),
    "admission": dict(title="University admission", perm="manage_admissions", kind="application",
                      accept="Prepare university application", reject="Request more information",
                      reject_hint="What information does the applicant need to provide?"),
}
_CLOSED_FOR_REVIEW = "('Draft','Withdrawn','Closed','Rejected')"


def _queue_items(queue):
    """Pending items of one queue, oldest first (ties: lower record number first)."""
    db = g.db
    if REVIEW_QUEUES[queue]["kind"] == "document":
        if queue == "id_front":
            keys = (ID_FRONT,)
        elif queue == "id_back":
            keys = (ID_BACK,)
        else:
            keys = tuple(k for k in pathways.DOCUMENT_CATALOGUE if k not in (ID_FRONT, ID_BACK))
        rows = db.execute(f"""SELECT d.id, d.application_id, d.document_key, d.uploaded_at AS submitted, d.status,
                                     a.reference, s.full_name
                              FROM application_documents d JOIN student_applications a ON a.id=d.application_id
                              JOIN students s ON s.id=a.student_id
                              WHERE d.status='Pending Review' AND a.status NOT IN {_CLOSED_FOR_REVIEW}
                                AND d.document_key IN ({",".join("?" * len(keys))})
                              ORDER BY d.uploaded_at, d.id""", keys).fetchall()
        return [dict(r, type=pathways.DOCUMENT_CATALOGUE.get(r["document_key"], (r["document_key"],))[0],
                     status_label=pathways.DOCUMENT_REVIEW_LABELS.get(r["status"], r["status"])) for r in rows]
    where = {
        "personal": "a.status IN ('Submitted','Under Review') AND COALESCE(a.verification_status,'Not Started') IN ('Not Started','In Progress')",
        "funding": "a.pathway IN ('funding','both') AND a.verification_status='Verified' "
                   "AND a.funding_status IN ('Submitted','Under Review','Eligible')",
        "admission": "a.pathway IN ('international','both') AND a.admission_status IN ('Submitted','Under Review')",
    }[queue]
    status_col = {"personal": "verification_status", "funding": "funding_status", "admission": "admission_status"}[queue]
    rows = db.execute(f"""SELECT a.id, a.id AS application_id, a.reference, a.submitted_at AS submitted, a.pathway,
                                 COALESCE(a.{status_col}, 'Not Started') AS status, s.full_name
                          FROM student_applications a JOIN students s ON s.id=a.student_id
                          WHERE a.status NOT IN {_CLOSED_FOR_REVIEW} AND {where}
                          ORDER BY a.submitted_at, a.id""").fetchall()
    return [dict(r, type=REVIEW_QUEUES[queue]["title"] if queue != "personal" else "Personal information and application",
                 status_label=r["status"]) for r in rows]


def _review_document(record, doc, status, reason, expected_status=None, gtdc_confirmed=False):
    """Accept or reject one document (each ID side separately). Returns an error message or None."""
    db = g.db
    if status not in ("Verified", "Rejected", "Pending Review"):
        return "Choose Accept or Reject."
    if status == "Rejected" and not reason:
        return "Enter the reason for rejecting this document."
    temporary = doc["document_kind"] in travel_check.TEMPORARY.values()
    if status == "Verified" and doc["record_expires"] and doc["record_expires"] < _nairobi_today().isoformat():
        return f"This document expired on {doc['record_expires']}, so it cannot be accepted. Reject it and ask for a current one."
    if status == "Verified" and temporary and not gtdc_confirmed:
        return ("Open the GTDC verification page, check this record there, then tick “I checked this record with GTDC”. "
                "If GTDC does not confirm it, reject it.")
    sql = """UPDATE application_documents SET status=?, rejection_reason=?, reviewed_at=CURRENT_TIMESTAMP,
             reviewed_by_user_id=? WHERE id=?"""
    args = [status, reason if status == "Rejected" else None, session["user_id"], doc["id"]]
    if expected_status:
        sql += " AND status=?"; args.append(expected_status)
    if db.execute(sql, args).rowcount != 1:
        return "This document was already reviewed."
    if status == "Verified" and temporary:
        db.execute("UPDATE application_documents SET confirmed_with_gtdc_at=CURRENT_TIMESTAMP, confirmed_with_gtdc_by=? WHERE id=?",
                   (session["user_id"], doc["id"]))
    label = pathways.DOCUMENT_CATALOGUE.get(doc["document_key"], (doc["document_key"],))[0]
    _log_application(record["id"], "document_reviewed", f"{label}: {status}")
    audit_admin_action(db, "document_reviewed", f"Application {record['reference']}", reason or status,
                       {"document": doc["document_key"], "status": status, "document_id": doc["id"]})
    if status == "Rejected":
        add_notification(db, record["student_id"], f"Please upload a new copy of your {label}. What to improve: {reason}.")
    elif status == "Verified":
        add_notification(db, record["student_id"], f"Your temporary {'passport' if doc['document_key'] == 'passport' else 'visa'} assistance record has been accepted for your "
                         "application. It is not a passport or visa and is not valid for travel. Upload the real document when you receive it."
                         if temporary else f"Your {label} has been accepted.")
    return None


def _apply_review(queue, item, accept, form):
    db = g.db
    record = db.execute("SELECT * FROM student_applications WHERE id=?", (item["application_id"],)).fetchone()
    reason = (form.get("reason") or "").strip()[:1000]
    if REVIEW_QUEUES[queue]["kind"] == "document":
        doc = db.execute("SELECT * FROM application_documents WHERE id=?", (item["id"],)).fetchone()
        return _review_document(record, doc, "Verified" if accept else "Rejected", reason, expected_status="Pending Review",
                                gtdc_confirmed=form.get("gtdc_confirmed") == "yes")
    if not accept and not reason:
        return "Enter a reason before rejecting."
    if queue == "personal":
        return _set_component_status(record, "verification", "Verified" if accept else "Issues Found",
                                     reason if not accept else (form.get("note") or "").strip()[:1000])
    if queue == "funding":
        note = (form.get("note") or "").strip()[:1000] if accept else reason
        if accept and not note:
            return "Enter the reason for approving this funding request."
        return _set_component_status(record, "funding", "Approved" if accept else "Declined", note)
    return _set_component_status(record, "admission", "Preparing University Application" if accept else "Additional Information Required",
                                 reason if not accept else (form.get("note") or "").strip()[:1000])


def _queue_state(queue, reset=False):
    states = session.get("review_queues") or {}
    state = states.get(queue) if not reset else None
    return state or {"done": 0, "later": []}


def _save_queue_state(queue, state):
    states = dict(session.get("review_queues") or {})
    states[queue] = state
    session["review_queues"] = states


@app.route("/admin/review")
@admin_required
def admin_review_queues():
    """Document Verification: choose a review queue to work through."""
    queues = [dict(key=k, count=len(_queue_items(k)), **v) for k, v in REVIEW_QUEUES.items() if can(v["perm"])]
    return render_template("admin/review_queues.html", queues=queues)


@app.route("/admin/review/<queue>", methods=["GET", "POST"])
@admin_required
def admin_review_queue(queue):
    if queue not in REVIEW_QUEUES:
        abort(404)
    meta = REVIEW_QUEUES[queue]
    if not can(meta["perm"]):
        abort(403)
    state = _queue_state(queue, reset=request.args.get("start") == "1")
    items = _queue_items(queue)
    by_id = {i["id"]: i for i in items}
    error = None
    if request.method == "POST":
        item_id = request.form.get("item_id", "")
        decision = request.form.get("decision", "")
        item = by_id.get(int(item_id)) if item_id.isdigit() else None
        if item is None:
            flash("That item was already reviewed, so the next pending item is shown.", "info")
            return redirect(url_for("admin_review_queue", queue=queue))
        if decision == "later":
            state["later"] = [i for i in state["later"] if i != item["id"]] + [item["id"]]
            _save_queue_state(queue, state)
            return redirect(url_for("admin_review_queue", queue=queue))
        if decision not in ("accept", "reject"):
            abort(400)
        error = _apply_review(queue, item, decision == "accept", request.form)
        if error:
            g.db.rollback()  # keep nothing from a failed decision
        else:
            g.db.commit()
            _maybe_auto_allocate()
            state["done"] += 1
            state["later"] = [i for i in state["later"] if i != item["id"]]
            _save_queue_state(queue, state)
            flash(f"{'Accepted' if decision == 'accept' else 'Rejected'}: {item['full_name']} — {item['type']}. "
                  "Next item opened.", "success")
            return redirect(url_for("admin_review_queue", queue=queue))
        current = item  # show the same item again with the administrator's input kept
    else:
        requested = request.args.get("item", "")
        current = by_id.get(int(requested)) if requested.isdigit() else None
        if current is None:
            later = set(state["later"])
            current = next((i for i in items if i["id"] not in later), None)
            if current is None and items:
                current = items[0]
                state["later"] = []
                flash("Only the items you left for later remain.", "info")
        _save_queue_state(queue, state)
    if current is None:
        return render_template("admin/review_item.html", queue=queue, meta=meta, item=None, done=state["done"])
    context = _review_item_context(queue, current)
    return render_template("admin/review_item.html", queue=queue, meta=meta, item=current, error=error,
                           form=request.form if error else {}, position=state["done"] + 1,
                           total=state["done"] + len(items), done=state["done"], **context), (400 if error else 200)


def _review_item_context(queue, item):
    db = g.db
    record = db.execute("""SELECT a.*, un.name AS university_name FROM student_applications a
                           LEFT JOIN universities un ON un.id=a.university_id WHERE a.id=?""", (item["application_id"],)).fetchone()
    data = _clean_application_payload(record["data_json"])
    groups, _extra = _grouped_answers(data, record["pathway"])
    wanted = {"personal": ("personal", "academic", "choices"), "funding": ("funding", "personal"),
              "admission": ("choices", "academic", "personal")}.get(queue, ("personal",))
    groups = [grp for key in wanted for grp in groups if grp[0] == key]
    documents = db.execute("SELECT * FROM application_documents WHERE application_id=? ORDER BY document_key",
                           (record["id"],)).fetchall()
    doc = history = None
    if REVIEW_QUEUES[queue]["kind"] == "document":
        doc = db.execute("SELECT * FROM application_documents WHERE id=?", (item["id"],)).fetchone()
        history = db.execute("""SELECT h.*, u.email AS reviewed_by FROM application_document_history h
                                LEFT JOIN users u ON u.id=h.reviewed_by_user_id
                                WHERE h.application_id=? AND h.document_key=? ORDER BY h.id DESC""",
                             (record["id"], doc["document_key"])).fetchall()
    return dict(record=record, groups=groups, documents=documents, doc=doc, history=history,
                labels={k: v[0] for k, v in pathways.DOCUMENT_CATALOGUE.items()},
                doc_labels=pathways.DOCUMENT_REVIEW_LABELS)


def _recompute_funding_after_disbursement(application_id):
    """Funding status follows recorded disbursement events only (failed/reversed payments are 'Cancelled')."""
    rows = [r[0] for r in g.db.execute("SELECT status FROM application_disbursements WHERE application_id=?",
                                       (application_id,))]
    if "Disbursement Pending" in rows:
        new = "Disbursement Pending"
    elif "Disbursed" in rows:
        new = "Disbursed"
    else:
        new = "Approved"
    g.db.execute("UPDATE student_applications SET funding_status=? WHERE id=?", (new, application_id))


def _admin_set_status(record, status, reason):
    g.db.execute("""UPDATE student_applications SET status=?, status_reason=?, updated_at=CURRENT_TIMESTAMP,
                    decision_at=CASE WHEN ? IN ('Approved','Rejected') THEN CURRENT_TIMESTAMP ELSE decision_at END
                    WHERE id=?""", (status, reason or None, status, record["id"]))
    g.db.execute("INSERT INTO application_status_history(application_id,status,note,actor_user_id) VALUES(?,?,?,?)",
                 (record["id"], status, reason or "", session["user_id"]))
    _log_application(record["id"], "status_changed", f"{record['status']} -> {status}")
    messages = {
        funding.STATUS_UNDER_REVIEW: "Your application is now under review.",
        funding.STATUS_INFO_REQUIRED: "Additional information is required for your application.",
        funding.STATUS_DOCS_REQUIRED: "Documents are required for your application.",
        funding.STATUS_APPROVED: "Your application has been approved. Funding disbursement is a separate step; "
                                 "we will notify you as it progresses.",
        funding.STATUS_REJECTED: "Your application was not selected in this round. You can apply again in a later cycle.",
        funding.STATUS_CLOSED: "Your application has been closed.",
    }
    text = messages.get(status, "Your application status has been updated to: " + status)
    if reason:
        text += " Reason: " + reason[:500]
    add_notification(g.db, record["student_id"], text)
    _application_email(record["student_id"], "Africa ScholarBridge application update",
                       "Your application status has changed. Sign in to your dashboard for details.")


@app.route("/admin/applications/<int:application_id>", methods=["GET", "POST"])
@permission_required("view_applications")
def admin_application_detail(application_id):
    db = g.db
    record = _admin_application_record(application_id)
    if not record:
        abort(404)
    revealed_number = None
    if request.method == "POST":
        action = request.form.get("action")
        back = redirect(url_for("admin_application_detail", application_id=application_id))
        if action == "status":
            if not can("review_applications"):
                abort(403)
            status = request.form.get("status", "")
            reason = (request.form.get("note") or "").strip()[:1000]
            if status not in funding.ADMIN_SETTABLE_STATUSES:
                abort(400)
            if record["status"] in (funding.STATUS_DRAFT, funding.STATUS_WITHDRAWN):
                flash("Draft and withdrawn applications cannot be reviewed until the student submits them.", "warning")
                return back
            if status in funding.REASON_REQUIRED_STATUSES and not reason:
                flash("Enter a reason. It is shown to the student.", "danger")
                return back
            _admin_set_status(record, status, reason)
            if status in (funding.STATUS_INFO_REQUIRED, funding.STATUS_DOCS_REQUIRED) and \
                    record["admission_status"] in ("Submitted", "Under Review"):
                db.execute("UPDATE student_applications SET admission_status='Additional Information Required' WHERE id=?",
                           (application_id,))
                _record_history(application_id, "Additional Information Required", reason, "admission")
        elif action in ("admission_status", "funding_status", "verification_status"):
            if not can("review_applications"):
                abort(403)
            result = _set_component_status(record, action.split("_")[0], request.form.get("component_status", ""),
                                           (request.form.get("note") or "").strip()[:1000])
            if result:
                flash(result, "danger")
                return back
        elif action == "associate_cycle":
            if not can("manage_cycles"):
                abort(403)
            cycle_id = request.form.get("cycle_id", "")
            reason = (request.form.get("note") or "").strip()[:500]
            cycle = _cycle_by_id(int(cycle_id)) if cycle_id.isdigit() else None
            if record["cycle_id"] or record["status"] == funding.STATUS_DRAFT or cycle is None or not reason:
                flash("Choose a cycle and record why. Only submitted applications without a cycle can be associated.", "danger")
                return back
            db.execute("UPDATE student_applications SET cycle_id=? WHERE id=? AND cycle_id IS NULL", (cycle["id"], application_id))
            _log_application(application_id, "cycle_associated", f"{cycle['name']}: {reason}")
            audit_admin_action(db, "application_cycle_associated", record["reference"], reason, {"cycle": cycle["name"]})
        elif action == "note":
            note = (request.form.get("note") or "").strip()
            if not note:
                abort(400)
            db.execute("INSERT INTO application_admin_notes(application_id,admin_user_id,note) VALUES(?,?,?)",
                       (application_id, session["user_id"], note[:5000]))
            _log_application(application_id, "admin_note_added", "Internal note added")
        elif action == "document":
            if not can("review_applications"):
                abort(403)
            doc_id = request.form.get("document_id", "0")
            status = request.form.get("document_status", "")
            reason = (request.form.get("reason") or "").strip()[:1000]
            if not doc_id.isdigit() or status not in ("Verified", "Rejected", "Pending Review"):
                abort(400)
            if status == "Rejected" and not reason:
                flash("A rejection reason is required before rejecting a document.", "danger")
                return back
            doc = db.execute("SELECT * FROM application_documents WHERE id=? AND application_id=?",
                             (int(doc_id), application_id)).fetchone()
            if not doc:
                abort(404)
            error = _review_document(record, doc, status, reason, gtdc_confirmed=request.form.get("gtdc_confirmed") == "yes")
            if error:
                flash(error, "danger")
                return back
        elif action in ("bank_verify", "bank_correction"):
            if not can("verify_bank_details"):
                abort(403)
            bank = _bank_row(application_id)
            if not bank:
                flash("The student has not provided bank details yet.", "warning")
                return back
            reason = (request.form.get("reason") or "").strip()[:1000]
            if action == "bank_verify":
                if request.form.get("holder_checked") != "yes":
                    flash("Confirm that you checked the account-holder information before verifying.", "danger")
                    return back
                db.execute("""UPDATE student_bank_details SET review_status='Verified', review_reason=NULL,
                              verified_at=CURRENT_TIMESTAMP, verified_by_user_id=?, updated_at=CURRENT_TIMESTAMP
                              WHERE id=?""", (session["user_id"], bank["id"]))
                _bank_audit(bank["id"], application_id, "bank_verified", {"note": reason})
                add_notification(db, record["student_id"], "Your bank details have been verified.")
            else:
                if not reason:
                    flash("Enter the correction reason; it is shown to the student.", "danger")
                    return back
                db.execute("""UPDATE student_bank_details SET review_status='Verification Required', review_reason=?,
                              verified_at=NULL, verified_by_user_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                           (reason, session["user_id"], bank["id"]))
                _bank_audit(bank["id"], application_id, "bank_correction_requested", {"reason": reason})
                add_notification(db, record["student_id"],
                                 "Your bank details require correction: " + reason)
            _application_email(record["student_id"], "Africa ScholarBridge bank details update",
                               "There is an update about your bank details. Sign in to your dashboard for details.")
        elif action == "bank_reveal":
            if not can("reveal_bank_details"):
                abort(403)
            bank = _bank_row(application_id)
            if bank:
                try:
                    revealed_number = bank_security.decrypt_account_number(bank["account_number"])
                except bank_security.BankDataKeyError:
                    flash("The stored account number cannot be decrypted with the configured key.", "danger")
                _bank_audit(bank["id"], application_id, "account_number_revealed", {})
                db.commit()
            # Render directly so the number is never placed in a redirect URL, flash or session.
            return _render_admin_application(record, revealed_number)
        elif action == "allocate":
            flash("Funding is allocated in submission order from Funding Management → Allocate funding.", "info")
            return redirect(url_for("admin_allocate_funding"))
        elif action == "set_approved_amount":
            if not can("manage_funding"):
                abort(403)
            result = _set_approved_amount(record)
            if result:
                flash(result, "danger")
                return back
        elif action == "cancel_allocation":
            if not can("manage_funding"):
                abort(403)
            result = _cancel_allocation(record)
            if result:
                flash(result, "danger")
                return back
        elif action in ("disburse_create", "disburse_approve", "disburse_complete", "disburse_correct", "disburse_outcome"):
            if not can("record_disbursements"):
                abort(403)
            handler = {"disburse_create": _create_disbursement, "disburse_approve": _approve_disbursement,
                       "disburse_complete": _complete_disbursement, "disburse_correct": _correct_disbursement,
                       "disburse_outcome": _disbursement_outcome}[action]
            result = handler(record)
            if result:
                db.rollback()
                flash(result, "danger")
                return back
        else:
            abort(400)
        db.commit()
        flash("Application record updated.", "success")
        _maybe_auto_allocate()
        return back
    return _render_admin_application(record, revealed_number)


def _render_admin_application(record, revealed_number=None):
    db = g.db
    application_id = record["id"]
    data = _clean_application_payload(record["data_json"])
    groups, extra = _grouped_answers(data, record["pathway"])
    docs = db.execute("SELECT * FROM application_documents WHERE application_id=? ORDER BY document_key",
                      (application_id,)).fetchall()
    notes = db.execute("SELECT n.*,u.email FROM application_admin_notes n JOIN users u ON u.id=n.admin_user_id WHERE application_id=? ORDER BY n.id DESC",
                       (application_id,)).fetchall()
    audit = db.execute("SELECT l.*,u.email FROM application_audit_log l LEFT JOIN users u ON u.id=l.actor_user_id WHERE l.application_id=? ORDER BY l.id DESC LIMIT 100",
                       (application_id,)).fetchall()
    history = db.execute("SELECT * FROM application_status_history WHERE application_id=? ORDER BY id DESC",
                         (application_id,)).fetchall()
    revisions = db.execute("SELECT id, revision, status, note, created_at FROM application_revisions WHERE application_id=? ORDER BY revision DESC",
                           (application_id,)).fetchall()
    bank = _bank_row(application_id) if can("view_bank_details") else None
    bank_audit = db.execute("""SELECT b.*, u.email FROM bank_detail_audit b LEFT JOIN users u ON u.id=b.actor_user_id
                               WHERE b.student_application_id=? ORDER BY b.id DESC LIMIT 50""",
                            (application_id,)).fetchall() if can("view_bank_details") else []
    allocation = funding.active_allocation(db, application_id)
    disbursements = db.execute("""SELECT d.*, u1.email AS authorized_by, u2.email AS completed_by, u3.email AS approved_by
                                  FROM application_disbursements d
                                  LEFT JOIN users u1 ON u1.id=d.authorized_by_user_id
                                  LEFT JOIN users u2 ON u2.id=d.completed_by_user_id
                                  LEFT JOIN users u3 ON u3.id=d.approved_by_user_id
                                  WHERE d.application_id=? ORDER BY d.id DESC""", (application_id,)).fetchall()
    disb_history = db.execute("""SELECT h.*, u.email FROM disbursement_history h
                                 JOIN application_disbursements d ON d.id=h.disbursement_id
                                 LEFT JOIN users u ON u.id=h.actor_user_id
                                 WHERE d.application_id=? ORDER BY h.id DESC""", (application_id,)).fetchall()
    pools = []
    for p in db.execute("SELECT * FROM funding_pools WHERE status='Active' ORDER BY name").fetchall():
        pools.append(dict(p, **funding.pool_balance(db, p["id"])))
    committed = funding.allocation_committed(db, allocation["id"]) if allocation else 0
    money = allocation_lib.application_money(db, application_id)
    allocations = db.execute("""SELECT f.*, p.name AS pool_name, u.email AS approved_by FROM funding_allocations f
                                JOIN funding_pools p ON p.id=f.pool_id LEFT JOIN users u ON u.id=f.approved_by_user_id
                                WHERE f.application_id=? ORDER BY f.id""", (application_id,)).fetchall()
    document_history = db.execute("SELECT * FROM application_document_history WHERE application_id=? ORDER BY id DESC",
                                  (application_id,)).fetchall()
    return render_template(
        "applications/admin_detail.html", other_applications=_other_applications(record), pathway_label=pathways.pathway_label, next_step=work_steps.STEPS[record["step"]], next_link=_step_link(application_id, record["step"]), money=money, allocations=allocations, document_history=document_history,
        awaiting_cents=money["allocated"] - money["disbursed"] - money["pending"], application=record, groups=groups, extra=extra, documents=docs,
        notes=notes, audit=audit, history=history, revisions=revisions,
        checklist=_doc_checklist(record, data), bank=bank, bank_audit=bank_audit,
        historical=_historical_answers(data), choices=_funding_choices(application_id),
        consider_any=data.get("Consider for any suitable programme") == "Yes",
        pathway_info=pathways.PATHWAYS.get(record["pathway"], {}), status_labels=pathways.DOCUMENT_STATUS_LABELS,
        admission_settable=pathways.ADMISSION_ADMIN_SETTABLE, funding_settable=pathways.FUNDING_ADMIN_SETTABLE,
        masked_number=bank_security.masked(bank["account_last4"]) if bank else None,
        revealed_number=revealed_number, account_types=banking.ACCOUNT_TYPE_LABELS,
        allocation=allocation, committed=committed, disbursements=disbursements, disb_history=disb_history,
        pools=pools, prerequisites=funding.disbursement_prerequisites(record, bank or _bank_row(application_id), allocation),
        settable_statuses=funding.ADMIN_SETTABLE_STATUSES, reason_statuses=funding.REASON_REQUIRED_STATUSES,
        verification_settable=pathways.VERIFICATION_ADMIN_SETTABLE, cycle=_cycle_by_id(record["cycle_id"]),
        all_cycles=_all_cycles(),
        disbursement_label=cycles_lib.disbursement_label, today=_nairobi_today().isoformat())


def _set_approved_amount(record):
    """For approvals recorded before v11 (no amount): set the approved amount once, with a reason."""
    if record["funding_status"] not in allocation_lib.ELIGIBLE_FUNDING_STATUSES:
        return "Only approved funding applications have an approved amount."
    if record["funding_approved_cents"]:
        return "The approved amount is already recorded."
    reason = (request.form.get("reason") or "").strip()[:500]
    try:
        cents = funding.parse_amount(request.form.get("approved_amount"))
    except ValueError as exc:
        return str(exc)
    currency = (request.form.get("approved_currency") or record["funding_currency"] or "").strip().upper()
    if not funding.valid_currency(currency) or not reason:
        return "Enter the currency and the reason for setting the amount."
    g.db.execute("""UPDATE student_applications SET funding_approved_cents=?, funding_currency=?, funding_approved_at=CURRENT_TIMESTAMP,
                    funding_approved_by_user_id=? WHERE id=? AND funding_approved_cents IS NULL""",
                 (cents, currency, session["user_id"], record["id"]))
    audit_admin_action(g.db, "funding_approved_amount_set", f"Application {record['reference']}", reason,
                       {"approved_cents": cents, "currency": currency})
    g.allocation_trigger = "approved amount recorded"
    return None


def _cancel_allocation(record):
    db = g.db
    allocation = funding.active_allocation(db, record["id"])
    reason = (request.form.get("reason") or "").strip()[:1000]
    if not allocation:
        return "There is no active allocation to cancel."
    if not reason:
        return "Enter a reason for cancelling the allocation."
    if funding.allocation_committed(db, allocation["id"]):
        return "This allocation has pending or completed disbursements; correct those first."
    db.execute("""UPDATE funding_allocations SET status='Cancelled', cancelled_reason=?, updated_at=CURRENT_TIMESTAMP
                  WHERE id=?""", (reason, allocation["id"]))
    _log_application(record["id"], "allocation_cancelled", reason)
    audit_admin_action(db, "cancel_allocation", f"Application {record['reference']}", reason,
                       {"allocation_id": allocation["id"]})
    return None


FINANCE_EVIDENCE_DIR = os.path.join(UPLOAD_ROOT, "finance_evidence")


def _store_private_file(field, subdir=FINANCE_EVIDENCE_DIR, required=False, images_only=False):
    """Validate and store an uploaded evidence file privately (never under /static).

    Returns (stored_name, original_name, error)."""
    upload = request.files.get(field)
    if not upload or not upload.filename:
        return None, None, ("Attach the evidence file (PDF, JPG or PNG)." if required else None)
    raw = upload.read()
    error = _application_upload_validation(upload.filename, raw)
    if error:
        return None, None, error
    ext = os.path.splitext(upload.filename)[1].lower()
    if images_only and ext not in (".png", ".jpg", ".jpeg"):
        return None, None, "Upload a PNG or JPG image."
    os.makedirs(subdir, exist_ok=True)
    stored = secrets.token_hex(16) + ext
    with open(os.path.join(subdir, stored), "wb") as fh:
        fh.write(raw)
    return stored, os.path.basename(upload.filename)[:200], None


def _disbursement_history(disbursement_id, action, previous, new, reason):
    g.db.execute("""INSERT INTO disbursement_history (disbursement_id, action, previous_values, new_values, reason, actor_user_id)
                    VALUES (?,?,?,?,?,?)""",
                 (disbursement_id, action, json.dumps(previous or {}, default=str), json.dumps(new or {}, default=str),
                  reason, session["user_id"]))


def _valid_past_date(text):
    try:
        value = date.fromisoformat(text or "")
    except ValueError:
        return None
    return value if value <= _nairobi_today() else None


def _create_disbursement(record):
    db = g.db
    bank = _bank_row(record["id"])
    allocation = funding.active_allocation(db, record["id"])
    unmet = [label for label, met in funding.disbursement_prerequisites(record, bank, allocation) if not met]
    if unmet:
        return "Disbursement prerequisites not met: " + ", ".join(unmet) + "."
    if request.form.get("authorized") != "yes":
        return "Confirm that this disbursement is authorized."
    try:
        amount = funding.parse_amount(request.form.get("amount"))
    except ValueError as exc:
        return str(exc)
    currency = (request.form.get("currency") or "").strip().upper()
    if currency != allocation["currency"]:
        return f"The disbursement currency must match the allocation currency ({allocation['currency']})."
    db.commit()
    db.execute("BEGIN IMMEDIATE")  # serialise: no two payments can be prepared from the same balance
    if db.execute("SELECT 1 FROM application_disbursements WHERE application_id=? AND status='Disbursement Pending'",
                  (record["id"],)).fetchone():
        return "A payment for this applicant is already in progress. Complete it or record it as failed first."
    money = allocation_lib.application_money(db, record["id"])
    if amount + money["disbursed"] + money["pending"] > money["allocated"]:
        return ("The payment would exceed the funding allocated to this applicant. Awaiting payment: "
                + funding.format_amount(money["allocated"] - money["disbursed"] - money["pending"], currency))
    remarks = (request.form.get("remarks") or "").strip()[:1000] or None
    # The payment goes to the applicant's own verified account; record which method and provider.
    payment_method = f"{bank['disbursement_method'] or 'Bank Account'} — {bank['bank_name']}"[:200]
    cur = db.execute("""INSERT INTO application_disbursements
                        (application_id, allocation_id, amount_cents, currency, status, remarks, authorized_by_user_id,
                         payment_method)
                        VALUES (?,?,?,?,'Disbursement Pending',?,?,?)""",
                     (record["id"], allocation["id"], amount, currency, remarks, session["user_id"], payment_method))
    _disbursement_history(cur.lastrowid, "created", {}, {"amount_cents": amount, "currency": currency,
                                                          "status": funding.DISBURSEMENT_PENDING}, remarks)
    _recompute_funding_after_disbursement(record["id"])
    _record_history(record["id"], "Disbursement Pending", "Disbursement initiated; awaiting second-administrator approval", "funding")
    audit_admin_action(db, "authorize_disbursement", f"Application {record['reference']}", remarks or "Disbursement authorized",
                       {"disbursement_id": cur.lastrowid, "amount_cents": amount, "currency": currency})
    add_notification(db, record["student_id"], "Your approved funding is now pending disbursement.")
    _application_email(record["student_id"], "Africa ScholarBridge funding update",
                       "Your approved funding is pending disbursement. Sign in to your dashboard for details.")
    return None


def _disbursement_for(record):
    raw = request.form.get("disbursement_id", "")
    if not raw.isdigit():
        return None
    return g.db.execute("SELECT * FROM application_disbursements WHERE id=? AND application_id=?",
                        (int(raw), record["id"])).fetchone()


def _approve_disbursement(record):
    """Checker step: a different administrator must approve the initiated disbursement."""
    db = g.db
    d = _disbursement_for(record)
    if not d or d["status"] != funding.DISBURSEMENT_PENDING or d["approved_by_user_id"]:
        return "Only an initiated disbursement awaiting approval can be approved."
    if d["authorized_by_user_id"] == session["user_id"]:
        return "Maker-checker control: the administrator who initiated this disbursement cannot approve it."
    db.execute("UPDATE application_disbursements SET approved_by_user_id=?, approved_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?",
               (session["user_id"], d["id"]))
    _disbursement_history(d["id"], "approved", {}, {"approved_by_user_id": session["user_id"]}, request.form.get("remarks"))
    audit_admin_action(db, "approve_disbursement", f"Application {record['reference']}", "Disbursement approved (checker)",
                       {"disbursement_id": d["id"], "maker": d["authorized_by_user_id"]})
    return None


def _complete_disbursement(record):
    db = g.db
    d = _disbursement_for(record)
    if not d or d["status"] != funding.DISBURSEMENT_PENDING:
        return "Only a pending disbursement can be marked as disbursed."
    if not d["approved_by_user_id"]:
        return "A second administrator must approve this disbursement before it is recorded as paid."
    reference = (request.form.get("transaction_reference") or "").strip()[:120]
    when = _valid_past_date(request.form.get("disbursement_date"))
    if not reference:
        return "Enter the transaction reference from the completed transfer."
    if not when:
        return "Enter the disbursement date (today or earlier)."
    if db.execute("SELECT 1 FROM application_disbursements WHERE transaction_reference=? AND id<>?",
                  (reference, d["id"])).fetchone():
        return "That transaction reference is already recorded on another disbursement."
    try:
        paid = funding.parse_amount(request.form.get("amount_paid"))
    except ValueError:
        return "Enter the amount actually paid."
    if paid != d["amount_cents"]:
        return ("The amount paid must equal the authorized amount. If a different amount was paid, record this "
                "payment as failed and prepare a new payment for the correct amount.")
    stored, original, error = _store_private_file("evidence", required=True)
    if error:
        return "Payment evidence is required to confirm a payment: " + error
    db.execute("""UPDATE application_disbursements SET status='Disbursed', transaction_reference=?, disbursement_date=?,
                  completed_by_user_id=?, evidence_stored_name=?, evidence_original_name=?, updated_at=CURRENT_TIMESTAMP
                  WHERE id=? AND status='Disbursement Pending'""",
               (reference, when.isoformat(), session["user_id"], stored, original, d["id"]))
    _disbursement_history(d["id"], "completed", {"status": d["status"]},
                          {"status": funding.DISBURSEMENT_DONE, "transaction_reference": reference,
                           "disbursement_date": when.isoformat()}, request.form.get("remarks"))
    audit_admin_action(db, "record_disbursement", f"Application {record['reference']}", "Disbursement recorded",
                       {"disbursement_id": d["id"], "transaction_reference": reference})
    _recompute_funding_after_disbursement(record["id"])
    _record_history(record["id"], "Disbursed", f"Transaction reference {reference}", "funding")
    add_notification(db, record["student_id"],
                     f"Your funding of {funding.format_amount(d['amount_cents'], d['currency'])} was disbursed on {when.isoformat()}.")
    _application_email(record["student_id"], "Africa ScholarBridge funding disbursed",
                       "Your approved funding has been disbursed. Sign in to your dashboard for details.")
    return None


def _disbursement_outcome(record):
    """Record a failed (never paid) or reversed (paid, then returned) payment. The record is kept."""
    db = g.db
    d = _disbursement_for(record)
    outcome = request.form.get("outcome", "")
    reason = (request.form.get("reason") or "").strip()[:1000]
    if not d:
        return "Disbursement record not found."
    if not reason:
        return "Enter the reason (for example the bank's failure or reversal notice)."
    if outcome == "Failed" and d["status"] != funding.DISBURSEMENT_PENDING:
        return "Only a payment in progress can be recorded as failed."
    if outcome == "Reversed" and d["status"] != funding.DISBURSEMENT_DONE:
        return "Only a completed payment can be recorded as reversed."
    if outcome not in ("Failed", "Reversed"):
        return "Choose Failed or Reversed."
    stored, original, error = _store_private_file("evidence")
    if error:
        return error
    db.execute("""UPDATE application_disbursements SET status='Cancelled', payment_outcome=?, outcome_reason=?,
                  outcome_at=CURRENT_TIMESTAMP, outcome_by_user_id=?,
                  evidence_stored_name=COALESCE(?, evidence_stored_name), evidence_original_name=COALESCE(?, evidence_original_name),
                  updated_at=CURRENT_TIMESTAMP WHERE id=?""",
               (outcome, reason, session["user_id"], stored, original, d["id"]))
    _disbursement_history(d["id"], outcome.lower(), {"status": d["status"]}, {"status": "Cancelled", "payment_outcome": outcome}, reason)
    _recompute_funding_after_disbursement(record["id"])
    audit_admin_action(db, "disbursement_" + outcome.lower(), f"Application {record['reference']}", reason,
                       {"disbursement_id": d["id"], "amount_cents": d["amount_cents"]})
    add_notification(db, record["student_id"],
                     "A funding payment to you could not be completed. We will contact you." if outcome == "Failed"
                     else "A funding payment to you was reversed by the bank or provider. We will contact you.")
    return None


def _correct_disbursement(record):
    """Authorized correction of a disbursement record; every change is kept in disbursement_history."""
    db = g.db
    d = _disbursement_for(record)
    reason = (request.form.get("reason") or "").strip()[:1000]
    if not d:
        return "Disbursement record not found."
    if not reason:
        return "Enter the reason for the correction."
    new_status = request.form.get("status") or d["status"]
    if new_status not in funding.DISBURSEMENT_STATUSES:
        return "Select a valid disbursement status."
    try:
        amount = funding.parse_amount(request.form.get("amount")) if request.form.get("amount") else d["amount_cents"]
    except ValueError as exc:
        return str(exc)
    reference = (request.form.get("transaction_reference") or "").strip()[:120] or None
    when_text = (request.form.get("disbursement_date") or "").strip()
    when = _valid_past_date(when_text) if when_text else None
    if when_text and not when:
        return "Enter a valid disbursement date (today or earlier)."
    if new_status == funding.DISBURSEMENT_DONE and (not reference or not when):
        return "A disbursed record needs a transaction reference and date."
    if new_status == funding.DISBURSEMENT_DONE and not d["approved_by_user_id"]:
        return "A second administrator must approve this disbursement before it is recorded as paid."
    if new_status != funding.DISBURSEMENT_CANCELLED and (
            amount + funding.allocation_committed(db, d["allocation_id"], exclude_disbursement_id=d["id"])
            > db.execute("SELECT amount_cents FROM funding_allocations WHERE id=?", (d["allocation_id"],)).fetchone()[0]):
        return "The corrected amount would exceed the approved allocation."
    if reference and db.execute("SELECT 1 FROM application_disbursements WHERE transaction_reference=? AND id<>?",
                                (reference, d["id"])).fetchone():
        return "That transaction reference is already recorded on another disbursement."
    previous = {k: d[k] for k in ("amount_cents", "status", "transaction_reference", "disbursement_date")}
    new = {"amount_cents": amount, "status": new_status, "transaction_reference": reference,
           "disbursement_date": when.isoformat() if when else None}
    db.execute("""UPDATE application_disbursements SET amount_cents=?, status=?, transaction_reference=?,
                  disbursement_date=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
               (amount, new_status, reference, new["disbursement_date"], d["id"]))
    _disbursement_history(d["id"], "corrected", previous, new, reason)
    _recompute_funding_after_disbursement(record["id"])
    audit_admin_action(db, "correct_disbursement", f"Application {record['reference']}", reason,
                       {"disbursement_id": d["id"], "previous": previous, "new": new})
    add_notification(db, record["student_id"], "Your funding disbursement record has been updated.")
    return None


@app.route("/admin/applications/<int:application_id>/documents/<int:document_id>")
@permission_required("view_applications")
def admin_application_document(application_id,document_id):
    from flask import send_file
    doc=g.db.execute("SELECT * FROM application_documents WHERE id=? AND application_id=?",(document_id,application_id)).fetchone()
    if not doc: abort(404)
    return _send_application_file(doc)


@app.route("/admin/applications/<int:application_id>/document-history/<int:history_id>")
@permission_required("view_applications")
def admin_application_document_history(application_id, history_id):
    """An earlier (replaced or removed) version of an applicant's document."""
    doc = g.db.execute("SELECT * FROM application_document_history WHERE id=? AND application_id=?",
                       (history_id, application_id)).fetchone()
    if not doc:
        abort(404)
    return _send_application_file(doc)


@app.route("/admin/bank-verification")
@permission_required("view_bank_details")
def admin_bank_verification():
    status = request.args.get("status", banking.REVIEW_NOT_VERIFIED)
    sql = """SELECT b.id, b.country, b.bank_name, b.account_holder_name, b.account_last4, b.review_status,
                    b.review_reason, b.verification_status AS directory_status, b.updated_at,
                    a.id AS application_id, a.reference, a.status AS application_status, s.full_name
             FROM student_bank_details b JOIN student_applications a ON a.id=b.student_application_id
             JOIN students s ON s.id=a.student_id WHERE a.status <> 'Draft'"""
    args = []
    if status in banking.REVIEW_STATUSES:
        sql += " AND b.review_status=?"; args.append(status)
    rows = g.db.execute(sql + " ORDER BY b.updated_at DESC", args).fetchall()
    return render_template("admin/bank_verification.html", rows=rows, status=status,
                           statuses=banking.REVIEW_STATUSES, masked=bank_security.masked)


@app.route("/admin/funding-pools", methods=["GET", "POST"])
@permission_required("manage_funding")
def admin_funding_pools():
    db = g.db
    if request.method == "POST":
        action = request.form.get("action")
        if action == "create":
            name = (request.form.get("name") or "").strip()[:160]
            currency = (request.form.get("currency") or "").strip().upper()
            opp = request.form.get("opportunity_id", "")
            if not name or currency not in countries_lib.currency_codes():
                flash("Enter a pool name and select its currency.", "danger")
            elif db.execute("SELECT 1 FROM funding_pools WHERE lower(name)=lower(?)", (name,)).fetchone():
                flash("A funding pool with that name already exists.", "warning")
            else:
                cyc = request.form.get("cycle_id", "")
                db.execute("""INSERT INTO funding_pools (name, description, currency, opportunity_id, eligibility_rules, created_by_user_id,
                              cycle_id, allow_partial) VALUES (?,?,?,?,?,?,?,?)""",
                           (name, (request.form.get("description") or "").strip()[:2000] or None, currency,
                            int(opp) if opp.isdigit() else None,
                            (request.form.get("eligibility_rules") or "").strip()[:4000] or None, session["user_id"],
                            int(cyc) if cyc.isdigit() and _cycle_by_id(int(cyc)) else None,
                            0 if request.form.get("allow_partial") == "0" else 1))
                audit_admin_action(db, "create_funding_pool", name, "Funding pool created", {"currency": currency})
                db.commit()
                flash("Funding pool created. Assign received contributions to make funds available.", "success")
        elif action == "toggle":
            pool_id = request.form.get("pool_id", "")
            pool = db.execute("SELECT * FROM funding_pools WHERE id=?", (int(pool_id) if pool_id.isdigit() else 0,)).fetchone()
            if pool:
                new = "Closed" if pool["status"] == "Active" else "Active"
                db.execute("UPDATE funding_pools SET status=? WHERE id=?", (new, pool["id"]))
                audit_admin_action(db, "update_funding_pool", pool["name"], f"Pool set to {new}")
                db.commit()
                flash(f"Pool {pool['name']} is now {new}.", "success")
        return redirect(url_for("admin_funding_pools"))
    pools = [dict(p, **funding.pool_balance(db, p["id"])) for p in
             db.execute("""SELECT p.*, o.title AS opportunity_title FROM funding_pools p
                           LEFT JOIN funding_opportunities o ON o.id=p.opportunity_id ORDER BY p.status, p.name""").fetchall()]
    return render_template("admin/funding_pools.html", pools=pools, currencies=countries_lib.currency_codes(),
                           programmes=_open_programme_options(), cycles=_all_cycles())


@app.route("/admin/contributions", methods=["GET", "POST"])
@permission_required("manage_funding")
def admin_contributions():
    """Provider Contributions (v11). Records are never overwritten: received money counts only after a
    second administrator verifies it, and corrections are separate adjustments that also need approval."""
    db = g.db
    if request.method == "POST":
        action = request.form.get("action")
        error = _contribution_action(action)
        if error:
            db.rollback()
            flash(error, "danger")
        else:
            db.commit()
            if action in ("verify", "adjust_approve"):
                _flash_allocations(_run_auto_allocation("verified funds received"))
            flash({"create": "Contribution recorded. A second administrator must verify it before it counts as available funds.",
                   "verify": "Contribution verified. The available funding balance has been updated.",
                   "reject_verification": "Contribution marked as not verified; it does not count as funds.",
                   "receive": "Contribution marked as received. It must be verified before it counts.",
                   "assign": "Contribution assigned to the pool.",
                   "cancel": "Contribution cancelled. The record is kept.",
                   "adjust": "Adjustment recorded. A second administrator must approve it.",
                   "adjust_approve": "Adjustment approved.", "adjust_reject": "Adjustment rejected."}.get(action, "Updated."),
                  "success")
        if request.form.get("next") == "funding":
            return redirect(url_for("admin_funding_management") + ("#add-funding" if error else ""))
        return redirect(url_for("admin_contributions") + ("#record" if action == "create" and error else ""))
    rows = db.execute("""SELECT c.*, o.name AS org_name, p.name AS pool_name, cy.name AS cycle_name,
                                ru.email AS recorded_by, vu.email AS verified_by
                         FROM provider_contributions c JOIN organizations o ON o.id=c.organization_id
                         LEFT JOIN funding_pools p ON p.id=c.pool_id LEFT JOIN application_cycles cy ON cy.id=p.cycle_id
                         LEFT JOIN users ru ON ru.id=c.recorded_by_user_id LEFT JOIN users vu ON vu.id=c.verified_by_user_id
                         ORDER BY c.id DESC""").fetchall()
    adjustments = db.execute("""SELECT j.*, c.contribution_reference, o.name AS org_name, cu.email AS created_by
                                FROM contribution_adjustments j JOIN provider_contributions c ON c.id=j.contribution_id
                                JOIN organizations o ON o.id=c.organization_id LEFT JOIN users cu ON cu.id=j.created_by_user_id
                                ORDER BY j.id DESC LIMIT 200""").fetchall()
    counted = """c.status='Received' AND c.verification_status='Verified'"""
    adj = """COALESCE((SELECT SUM(amount_delta_cents) FROM contribution_adjustments j WHERE j.contribution_id=c.id AND j.status='Approved'),0)"""
    by_provider = db.execute(f"""SELECT o.name, c.currency, SUM(c.amount_cents + {adj}) AS total, COUNT(*) AS n
                                 FROM provider_contributions c JOIN organizations o ON o.id=c.organization_id
                                 WHERE {counted} GROUP BY o.name, c.currency ORDER BY total DESC""").fetchall()
    by_cycle = db.execute(f"""SELECT COALESCE(cy.name, 'General funding pool') AS cycle, c.currency, SUM(c.amount_cents + {adj}) AS total
                              FROM provider_contributions c LEFT JOIN funding_pools p ON p.id=c.pool_id
                              LEFT JOIN application_cycles cy ON cy.id=p.cycle_id
                              WHERE {counted} GROUP BY cycle, c.currency ORDER BY cycle""").fetchall()
    totals = db.execute(f"""SELECT c.currency, SUM(c.amount_cents + {adj}) AS total FROM provider_contributions c
                            WHERE {counted} GROUP BY c.currency""").fetchall()
    pending_totals = db.execute("""SELECT currency, SUM(amount_cents) AS total FROM provider_contributions
                                   WHERE status='Received' AND verification_status<>'Verified' GROUP BY currency""").fetchall()
    pools = db.execute("""SELECT p.*, cy.name AS cycle_name FROM funding_pools p LEFT JOIN application_cycles cy ON cy.id=p.cycle_id
                          ORDER BY p.name""").fetchall()
    available = [dict(name=p["name"], currency=p["currency"], cycle=p["cycle_name"] or "General",
                      **funding.pool_balance(db, p["id"])) for p in pools]
    orgs = db.execute("SELECT id, name FROM organizations WHERE COALESCE(is_platform,0)=0 ORDER BY name COLLATE NOCASE").fetchall()
    return render_template("admin/contributions.html", rows=rows, adjustments=adjustments, orgs=orgs, pools=pools,
                           by_provider=by_provider, by_cycle=by_cycle, totals=totals, pending_totals=pending_totals,
                           available=available, currencies=countries_lib.currency_codes(), today=_nairobi_today().isoformat())


def _general_pool(currency):
    """The general (not cycle-restricted) pool for a currency, created on first use."""
    db = g.db
    pool = db.execute("""SELECT * FROM funding_pools WHERE currency=? AND cycle_id IS NULL AND status='Active'
                         ORDER BY id LIMIT 1""", (currency,)).fetchone()
    if pool:
        return pool
    name = f"General pool ({currency})"
    while db.execute("SELECT 1 FROM funding_pools WHERE name=?", (name,)).fetchone():
        name += " *"
    cur = db.execute("""INSERT INTO funding_pools(name, currency, description, created_by_user_id, allow_partial)
                        VALUES(?,?,?,?,1)""", (name, currency, "Created automatically for available funding.", session.get("user_id")))
    audit_admin_action(db, "funding_pool_created", name, "General pool created automatically")
    return db.execute("SELECT * FROM funding_pools WHERE id=?", (cur.lastrowid,)).fetchone()


def _maybe_auto_allocate():
    """Run the automatic allocation when this request approved funding (after the decision was committed)."""
    trigger = g.pop("allocation_trigger", None)
    if trigger:
        _flash_allocations(_run_auto_allocation(trigger))


def _run_auto_allocation(trigger):
    """v14 automatic allocation. Runs after verified money arrives, after a funding approval and after a
    policy change. For every active pool: approved applicants in submission order, never above their
    approved amount or the verified balance, partial amounts only where the pool allows them. Each run is
    recorded as an allocation batch, with lines, allocations, notifications and an audit entry.
    Earlier allocations are never changed. Returns [(pool name, total cents, currency)]."""
    db = g.db
    db.commit()
    db.execute("BEGIN IMMEDIATE")  # one run at a time: the same money can never be allocated twice
    user = session.get("user_id")
    results = []
    try:
        for pool in db.execute("SELECT * FROM funding_pools WHERE status='Active' ORDER BY id").fetchall():
            if db.execute("SELECT 1 FROM allocation_batches WHERE pool_id=? AND status='Prepared'", (pool["id"],)).fetchone():
                continue  # an earlier two-person batch is still waiting; it is decided first
            p = allocation_lib.preview(db, pool)
            if p["total_cents"] <= 0 or p["total_cents"] > p["available_cents"]:
                continue
            batch = db.execute("""INSERT INTO allocation_batches(pool_id, available_cents, total_cents, allow_partial,
                                  prepared_by_user_id, note, status, decided_by_user_id, decided_at)
                                  VALUES(?,?,?,?,?,?, 'Approved', ?, CURRENT_TIMESTAMP)""",
                               (pool["id"], p["available_cents"], p["total_cents"], int(p["allow_partial"]), user,
                                "Automatic allocation: " + trigger, user)).lastrowid
            for l in p["lines"]:
                db.execute("""INSERT INTO allocation_batch_lines(batch_id, application_id, queue_position, approved_cents,
                              previously_allocated_cents, proposed_cents, result) VALUES(?,?,?,?,?,?,?)""",
                           (batch, l["application_id"], l["queue_position"], l["approved_cents"],
                            l["previously_allocated_cents"], l["proposed_cents"], l["result"]))
                if l["proposed_cents"] <= 0:
                    continue
                app_row = db.execute("SELECT student_id FROM student_applications WHERE id=?", (l["application_id"],)).fetchone()
                db.execute("""INSERT INTO funding_allocations (application_id, pool_id, amount_cents, currency, notes,
                              approved_by_user_id, batch_id) VALUES (?,?,?,?,?,?,?)""",
                           (l["application_id"], pool["id"], l["proposed_cents"], pool["currency"],
                            f"Automatic · batch #{batch} · queue position {l['queue_position']} · {l['result']}", user, batch))
                _log_application(l["application_id"], "funding_allocated",
                                 f"{funding.format_amount(l['proposed_cents'], pool['currency'])} from {pool['name']} (automatic, batch #{batch})")
                add_notification(db, app_row["student_id"],
                                 f"Funding of {funding.format_amount(l['proposed_cents'], pool['currency'])} has been allocated to you"
                                 + (" (part of your approved amount)." if l["result"] == "Partial" else ".")
                                 + " It will be paid once your payment details are verified and the payment is made.")
            audit_admin_action(db, "allocation_automatic", pool["name"], trigger,
                               {"batch_id": batch, "total_cents": p["total_cents"], "available_cents": p["available_cents"]})
            results.append((pool["name"], p["total_cents"], pool["currency"]))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return results


def _flash_allocations(results):
    for name, total, currency in results:
        flash(f"Automatic allocation: {funding.format_amount(total, currency)} allocated from {name} in submission order.", "success")


def _contribution_action(action):
    db = g.db
    user = session["user_id"]
    if action == "create":
        org_id = request.form.get("organization_id", "")
        org = db.execute("SELECT * FROM organizations WHERE id=? AND COALESCE(is_platform,0)=0",
                         (int(org_id) if org_id.isdigit() else 0,)).fetchone()
        currency = (request.form.get("currency") or "").strip().upper()
        status = request.form.get("status", "Received")
        pool_id = request.form.get("pool_id", "")
        pool = db.execute("SELECT * FROM funding_pools WHERE id=?", (int(pool_id),)).fetchone() if pool_id.isdigit() else None
        # v14 "Add Available Funding": the reference is generated when not given; the payment reference
        # is optional ("where available"); without a pool the money goes to the general pool of its currency.
        reference = " ".join((request.form.get("contribution_reference") or "").split())[:120] or \
            "FUND-" + _nairobi_today().strftime("%Y%m%d") + "-" + secrets.token_hex(3).upper()
        transfer = (request.form.get("receipt_reference") or "").strip()[:160] or None
        received = _valid_past_date(request.form.get("received_date")) if status == "Received" else None
        try:
            amount = funding.parse_amount(request.form.get("amount"))
        except ValueError as exc:
            return str(exc)
        if not org:
            return "Select the funding provider."
        if not reference:
            return "Enter the provider or contribution reference."
        if db.execute("SELECT 1 FROM provider_contributions WHERE lower(contribution_reference)=lower(?)", (reference,)).fetchone():
            return "A contribution with that reference is already recorded. Duplicate references are not allowed."
        if currency not in countries_lib.currency_codes():
            return "Select the contribution currency."
        if status not in ("Pledged", "Received"):
            return "Select whether the money was received or is only promised (pledged)."
        if status == "Received" and not received:
            return "Enter the date the money was actually received (today or earlier)."
        if pool is None and currency in countries_lib.currency_codes():
            pool = _general_pool(currency)
        if pool["currency"] != currency:
            return f"The pool currency is {pool['currency']}; the contribution must use the same currency."
        stored, original, err = _store_private_file("evidence")
        if err:
            return err
        cur = db.execute("""INSERT INTO provider_contributions (organization_id, pool_id, amount_cents, currency, status,
                            agreement_reference, received_date, receipt_reference, notes, recorded_by_user_id,
                            contribution_reference, evidence_stored_name, evidence_original_name, verification_status)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?, 'Unverified')""",
                         (org["id"], pool["id"], amount, currency, status,
                          (request.form.get("agreement_reference") or "").strip()[:160] or None,
                          received.isoformat() if received else None, transfer,
                          (request.form.get("notes") or "").strip()[:2000] or None, user, reference, stored, original))
        audit_admin_action(db, "record_contribution", org["name"], f"{status} contribution recorded",
                           {"contribution_id": cur.lastrowid, "reference": reference, "amount_cents": amount, "currency": currency})
        return None
    if action in ("adjust_approve", "adjust_reject"):
        aid = request.form.get("adjustment_id", "")
        j = db.execute("SELECT * FROM contribution_adjustments WHERE id=? AND status='Pending'",
                       (int(aid) if aid.isdigit() else 0,)).fetchone()
        if not j:
            return "That adjustment is not awaiting a decision."
        if j["created_by_user_id"] == user:
            return "Maker-checker control: the administrator who recorded an adjustment cannot approve or reject it."
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        c = db.execute("SELECT * FROM provider_contributions WHERE id=?", (j["contribution_id"],)).fetchone()
        if action == "adjust_approve" and j["amount_delta_cents"] < 0 and \
                funding.pool_balance(db, c["pool_id"])["available"] + j["amount_delta_cents"] < 0:
            return "This reduction is larger than the unallocated balance of the pool; the balance cannot go negative."
        db.execute("UPDATE contribution_adjustments SET status=?, decided_by_user_id=?, decided_at=CURRENT_TIMESTAMP WHERE id=?",
                   ("Approved" if action == "adjust_approve" else "Rejected", user, j["id"]))
        audit_admin_action(db, "contribution_adjustment_" + ("approved" if action == "adjust_approve" else "rejected"),
                           f"Contribution {c['contribution_reference'] or c['id']}", j["reason"], {"delta_cents": j["amount_delta_cents"]})
        return None
    cid = request.form.get("contribution_id", "")
    c = db.execute("SELECT * FROM provider_contributions WHERE id=?", (int(cid) if cid.isdigit() else 0,)).fetchone()
    if not c:
        return "Contribution not found."
    label = f"Contribution {c['contribution_reference'] or ('#' + str(c['id']))}"
    if action in ("verify", "reject_verification"):
        if c["status"] != "Received" or c["verification_status"] == "Verified":
            return "Only received, not-yet-verified contributions can be verified."
        if c["recorded_by_user_id"] == user:
            return "Maker-checker control: the administrator who recorded a contribution cannot verify it."
        note = (request.form.get("note") or "").strip()[:1000]
        if action == "reject_verification" and not note:
            return "Explain why the contribution could not be verified."
        db.execute("""UPDATE provider_contributions SET verification_status=?, verified_by_user_id=?, verified_at=CURRENT_TIMESTAMP,
                      verification_note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                   ("Verified" if action == "verify" else "Not Verified", user, note or None, c["id"]))
        audit_admin_action(db, "contribution_" + ("verified" if action == "verify" else "not_verified"), label, note or "Verified",
                           {"amount_cents": c["amount_cents"], "currency": c["currency"]})
        return None
    if action == "receive":
        received = _valid_past_date(request.form.get("received_date"))
        transfer = (request.form.get("receipt_reference") or "").strip()[:160]
        if c["status"] != "Pledged" or not received or not transfer:
            return "Only pledged contributions can be marked received, with the received date and transfer reference."
        db.execute("""UPDATE provider_contributions SET status='Received', received_date=?, receipt_reference=?,
                      verification_status='Unverified', updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                   (received.isoformat(), transfer, c["id"]))
        audit_admin_action(db, "contribution_received", label, "Funds received (awaiting verification)",
                           {"received_date": received.isoformat()})
        return None
    if action == "assign":
        pool_id = request.form.get("pool_id", "")
        pool = db.execute("SELECT * FROM funding_pools WHERE id=?", (int(pool_id) if pool_id.isdigit() else 0,)).fetchone()
        if c["verification_status"] == "Verified":
            return "Verified contributions cannot be moved; record an adjustment instead."
        if not pool or pool["currency"] != c["currency"]:
            return "Select a pool with the same currency as the contribution."
        db.execute("UPDATE provider_contributions SET pool_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?", (pool["id"], c["id"]))
        audit_admin_action(db, "assign_contribution", label, f"Assigned to {pool['name']}")
        return None
    if action == "cancel":
        reason = (request.form.get("reason") or "").strip()[:1000]
        if not reason:
            return "Enter a reason for cancelling the contribution."
        if c["verification_status"] == "Verified":
            return "Verified contributions cannot be cancelled; record a negative adjustment instead."
        db.execute("UPDATE provider_contributions SET status='Cancelled', notes=COALESCE(notes,'') || ?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                   ("\nCancelled: " + reason, c["id"]))
        audit_admin_action(db, "cancel_contribution", label, reason)
        return None
    if action == "adjust":
        reason = (request.form.get("reason") or "").strip()[:1000]
        direction = request.form.get("direction", "")
        if c["status"] != "Received" or c["verification_status"] != "Verified":
            return "Adjustments apply to verified contributions only."
        if direction not in ("increase", "decrease") or not reason:
            return "Choose increase or decrease and give the reason."
        try:
            cents = funding.parse_amount(request.form.get("amount"))
        except ValueError as exc:
            return str(exc)
        delta = cents if direction == "increase" else -cents
        db.execute("""INSERT INTO contribution_adjustments(contribution_id, amount_delta_cents, reason, created_by_user_id)
                      VALUES(?,?,?,?)""", (c["id"], delta, reason, user))
        audit_admin_action(db, "contribution_adjustment_recorded", label, reason, {"delta_cents": delta})
        return None
    return "Unknown action."


@app.route("/admin/finance-evidence/<kind>/<int:record_id>")
@permission_required("manage_funding")
def admin_finance_evidence(kind, record_id):
    """Private download of contribution receipts and payment evidence."""
    from flask import send_file
    table = {"contribution": "provider_contributions", "disbursement": "application_disbursements"}.get(kind)
    if not table:
        abort(404)
    row = g.db.execute(f"SELECT evidence_stored_name, evidence_original_name FROM {table} WHERE id=?", (record_id,)).fetchone()
    if not row or not row["evidence_stored_name"]:
        abort(404)
    path = os.path.join(FINANCE_EVIDENCE_DIR, os.path.basename(row["evidence_stored_name"]))
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=row["evidence_original_name"] or "evidence")


def _funding_summary(cycle_id=None):
    """All funding totals, per currency, using integer cents. Optionally for one cycle."""
    db = g.db
    cycle_sql, cargs = ("", [])
    if cycle_id:
        cycle_sql, cargs = " AND a.cycle_id=?", [cycle_id]
    apps = db.execute(f"""SELECT a.id, a.funding_status, a.status, a.funding_requested_cents, a.funding_approved_cents,
                                 COALESCE(a.funding_currency, 'KES') AS currency
                          FROM student_applications a
                          WHERE a.pathway IN ('funding','both') AND a.status <> 'Draft' AND a.submitted_at IS NOT NULL{cycle_sql}""",
                       cargs).fetchall()
    out = {}
    for a in apps:
        t = out.setdefault(a["currency"], dict(requested=0, approved=0, allocated=0, disbursed=0, applied=0,
                                               approved_n=0, allocated_n=0, awaiting_n=0, contributed=0, available=0))
        money = allocation_lib.application_money(db, a["id"])
        t["applied"] += 1
        t["requested"] += a["funding_requested_cents"] or 0
        t["allocated"] += money["allocated"]
        t["disbursed"] += money["disbursed"]
        if a["funding_status"] in allocation_lib.ELIGIBLE_FUNDING_STATUSES:
            t["approved_n"] += 1
            t["approved"] += a["funding_approved_cents"] or 0
            if money["allocated"] > 0:
                t["allocated_n"] += 1
            if (a["funding_approved_cents"] or 0) > money["allocated"]:
                t["awaiting_n"] += 1
    pools = db.execute("SELECT * FROM funding_pools" + (" WHERE cycle_id=? OR cycle_id IS NULL" if cycle_id else "")
                       , [cycle_id] if cycle_id else []).fetchall()
    for p in pools:
        b = funding.pool_balance(db, p["id"])
        t = out.setdefault(p["currency"], dict(requested=0, approved=0, allocated=0, disbursed=0, applied=0,
                                               approved_n=0, allocated_n=0, awaiting_n=0, contributed=0, available=0))
        t["contributed"] += b["received"]
        t["available"] += b["available"]
    for t in out.values():
        t["remaining"] = t["contributed"] - t["disbursed"] if not cycle_id else t["available"] + t["allocated"] - t["disbursed"]
        t["approved_not_allocated"] = max(0, t["approved"] - t["allocated"])
    return out


@app.route("/admin/funding")
@permission_required("manage_funding")
def admin_funding_management():
    """Funding Management: totals and every funding application with its queue position."""
    db = g.db
    cycle_id = request.args.get("cycle", "")
    cycle_id = int(cycle_id) if cycle_id.isdigit() else None
    status_filter = request.args.get("status", "")
    sql = """SELECT a.id, a.reference, a.submitted_at, a.funding_status, a.status, a.funding_requested_cents,
                    a.funding_approved_cents, COALESCE(a.funding_currency,'KES') AS currency, a.cycle_id, s.full_name,
                    c.name AS cycle_name
             FROM student_applications a JOIN students s ON s.id=a.student_id
             LEFT JOIN application_cycles c ON c.id=a.cycle_id
             WHERE a.pathway IN ('funding','both') AND a.status <> 'Draft' AND a.submitted_at IS NOT NULL"""
    args = []
    if cycle_id:
        sql += " AND a.cycle_id=?"; args.append(cycle_id)
    rows = db.execute(sql + " ORDER BY a.submitted_at ASC, a.id ASC", args).fetchall()
    table, position = [], 0
    for r in rows:
        money = allocation_lib.application_money(db, r["id"])
        bank = _bank_row(r["id"])
        status = allocation_lib.student_funding_status(r, money, bool(bank) and bank["review_status"] == "Verified")
        queue_position = None
        if r["funding_status"] in allocation_lib.ELIGIBLE_FUNDING_STATUSES and (r["funding_approved_cents"] or 0) > money["allocated"] \
                and r["status"] not in allocation_lib.CLOSED_APPLICATION_STATUSES:
            position += 1
            queue_position = position
        approved = r["funding_approved_cents"] or 0
        item = dict(r, **money, display_status=_education_funding_label(status), queue_position=queue_position,
                    remaining=max(0, approved - money["disbursed"]) if approved else None)
        if status_filter == "awaiting" and not queue_position:
            continue
        if status_filter == "approved" and r["funding_status"] not in allocation_lib.ELIGIBLE_FUNDING_STATUSES:
            continue
        if status_filter == "review" and r["funding_status"] in allocation_lib.ELIGIBLE_FUNDING_STATUSES + ("Declined",):
            continue
        table.append(item)
    orgs = db.execute("SELECT id, name FROM organizations WHERE COALESCE(is_platform,0)=0 ORDER BY name").fetchall()
    pools = db.execute("""SELECT p.id, p.name, p.currency, cy.name AS cycle_name FROM funding_pools p
                          LEFT JOIN application_cycles cy ON cy.id=p.cycle_id WHERE p.status='Active' ORDER BY p.name""").fetchall()
    unverified = db.execute("""SELECT COUNT(*) FROM provider_contributions WHERE status='Received'
                               AND verification_status='Unverified'""").fetchone()[0]
    return render_template("admin/funding_management.html", summary=_funding_summary(cycle_id), rows=table,
                           cycles=_all_cycles(), cycle_id=cycle_id, status_filter=status_filter, orgs=orgs, pools=pools,
                           currencies=countries_lib.currency_codes(), today=_nairobi_today().isoformat(), unverified=unverified)


@app.route("/admin/funding/allocate", methods=["GET", "POST"])
@permission_required("manage_funding")
def admin_allocate_funding():
    """Allocate Funding to Students: preview -> prepare batch -> a different administrator approves."""
    db = g.db
    pools = db.execute("""SELECT p.*, cy.name AS cycle_name FROM funding_pools p LEFT JOIN application_cycles cy ON cy.id=p.cycle_id
                          WHERE p.status='Active' ORDER BY p.name""").fetchall()
    if request.method == "POST":
        action = request.form.get("action")
        if action == "run":
            results = _run_auto_allocation("run by an administrator")
            _flash_allocations(results)
            if not results:
                flash("Nothing to allocate: no verified money is available, or no approved applicant is waiting.", "info")
            return redirect(url_for("admin_allocate_funding", pool=request.form.get("pool_id") or None))
        error, message = _allocation_action(action)
        if error:
            db.rollback()
            flash(error, "danger")
        else:
            db.commit()
            flash(message, "success")
            if action == "set_partial":
                _flash_allocations(_run_auto_allocation("partial-allocation rule changed"))
        return redirect(url_for("admin_allocate_funding", pool=request.form.get("pool_id") or None))
    pool_id = request.args.get("pool", "")
    pool = next((p for p in pools if str(p["id"]) == pool_id), pools[0] if len(pools) == 1 else None)
    preview = allocation_lib.preview(db, pool) if pool else None
    pending = db.execute("""SELECT b.*, p.name AS pool_name, p.currency, u.email AS prepared_by
                            FROM allocation_batches b JOIN funding_pools p ON p.id=b.pool_id
                            LEFT JOIN users u ON u.id=b.prepared_by_user_id WHERE b.status='Prepared' ORDER BY b.id""").fetchall()
    batch_lines = {b["id"]: db.execute("""SELECT l.*, a.reference, s.full_name FROM allocation_batch_lines l
                                          JOIN student_applications a ON a.id=l.application_id JOIN students s ON s.id=a.student_id
                                          WHERE l.batch_id=? ORDER BY l.queue_position""", (b["id"],)).fetchall() for b in pending}
    history = db.execute("""SELECT b.*, p.name AS pool_name, p.currency, pu.email AS prepared_by, du.email AS decided_by
                            FROM allocation_batches b JOIN funding_pools p ON p.id=b.pool_id
                            LEFT JOIN users pu ON pu.id=b.prepared_by_user_id LEFT JOIN users du ON du.id=b.decided_by_user_id
                            WHERE b.status<>'Prepared' ORDER BY b.id DESC LIMIT 30""").fetchall()
    return render_template("admin/allocate_funding.html", pools=pools, pool=pool, preview=preview, pending=pending,
                           batch_lines=batch_lines, history=history)


def _allocation_action(action):
    db = g.db
    user = session["user_id"]
    if action == "set_partial":
        if not can("manage_allocation_policy"):
            abort(403)
        pool = db.execute("SELECT * FROM funding_pools WHERE id=?", (request.form.get("pool_id", "0"),)).fetchone()
        if not pool:
            return "Pool not found.", None
        value = 1 if request.form.get("allow_partial") == "1" else 0
        db.execute("UPDATE funding_pools SET allow_partial=? WHERE id=?", (value, pool["id"]))
        audit_admin_action(db, "allocation_partial_policy", pool["name"], "Partial allocation " + ("allowed" if value else "disabled"))
        return None, "Partial-allocation policy updated."
    if action == "prepare":
        db.commit()
        db.execute("BEGIN IMMEDIATE")
        pool = db.execute("SELECT * FROM funding_pools WHERE id=? AND status='Active'", (request.form.get("pool_id", "0"),)).fetchone()
        if not pool:
            return "Choose an active funding pool.", None
        if db.execute("SELECT 1 FROM allocation_batches WHERE pool_id=? AND status='Prepared'", (pool["id"],)).fetchone():
            return "An allocation for this pool is already waiting for approval. Approve or cancel it first.", None
        p = allocation_lib.preview(db, pool)
        if p["total_cents"] <= 0:
            reason = ("no verified funds are available in this pool." if p["available_cents"] <= 0
                      else "no approved applicant is waiting for funding.")
            return "Nothing can be allocated: " + reason, None
        cur = db.execute("""INSERT INTO allocation_batches(pool_id, available_cents, total_cents, allow_partial, prepared_by_user_id, note)
                            VALUES(?,?,?,?,?,?)""", (pool["id"], p["available_cents"], p["total_cents"], int(p["allow_partial"]), user,
                                                     (request.form.get("note") or "").strip()[:500] or None))
        for l in p["lines"]:
            db.execute("""INSERT INTO allocation_batch_lines(batch_id, application_id, queue_position, approved_cents,
                          previously_allocated_cents, proposed_cents, result) VALUES(?,?,?,?,?,?,?)""",
                       (cur.lastrowid, l["application_id"], l["queue_position"], l["approved_cents"],
                        l["previously_allocated_cents"], l["proposed_cents"], l["result"]))
        audit_admin_action(db, "allocation_batch_prepared", pool["name"], f"Batch #{cur.lastrowid} prepared",
                           {"total_cents": p["total_cents"], "available_cents": p["available_cents"]})
        add_admin_notification(db, f"Funding allocation batch #{cur.lastrowid} is waiting for approval.", url_for("admin_allocate_funding"))
        return None, f"Allocation batch #{cur.lastrowid} prepared. A different administrator must approve it."
    if action in ("approve", "cancel"):
        db.commit()
        db.execute("BEGIN IMMEDIATE")  # one approval at a time: the same balance can never be allocated twice
        batch = db.execute("SELECT * FROM allocation_batches WHERE id=? AND status='Prepared'", (request.form.get("batch_id", "0"),)).fetchone()
        if not batch:
            return "That allocation batch is no longer waiting for approval.", None
        pool = db.execute("SELECT * FROM funding_pools WHERE id=?", (batch["pool_id"],)).fetchone()
        if action == "cancel":
            reason = (request.form.get("reason") or "").strip()[:500]
            if not reason:
                return "Enter the reason for cancelling the batch.", None
            db.execute("UPDATE allocation_batches SET status='Cancelled', decided_by_user_id=?, decided_at=CURRENT_TIMESTAMP, note=COALESCE(note,'') || ? WHERE id=?",
                       (user, " | Cancelled: " + reason, batch["id"]))
            audit_admin_action(db, "allocation_batch_cancelled", pool["name"], reason, {"batch_id": batch["id"]})
            return None, "Allocation batch cancelled. Nothing was allocated."
        if batch["prepared_by_user_id"] == user:
            return "Maker-checker control: the administrator who prepared an allocation cannot approve it.", None
        lines = db.execute("SELECT * FROM allocation_batch_lines WHERE batch_id=? ORDER BY queue_position", (batch["id"],)).fetchall()
        fresh = allocation_lib.preview(db, pool)
        stored = (batch["available_cents"], tuple((l["application_id"], l["previously_allocated_cents"], l["proposed_cents"]) for l in lines))
        if allocation_lib.fingerprint(fresh["available_cents"], fresh["lines"]) != stored:
            db.execute("UPDATE allocation_batches SET status='Out of date', decided_by_user_id=?, decided_at=CURRENT_TIMESTAMP WHERE id=?",
                       (user, batch["id"]))
            audit_admin_action(db, "allocation_batch_out_of_date", pool["name"], "Figures changed since preparation", {"batch_id": batch["id"]})
            db.commit()
            return "The balance or the queue changed since this batch was prepared, so nothing was allocated. Prepare a new allocation.", None
        if fresh["total_cents"] > fresh["available_cents"]:
            return "Allocation would exceed the verified available funds.", None
        for l in lines:
            if l["proposed_cents"] <= 0:
                continue
            app_row = db.execute("SELECT id, reference, student_id FROM student_applications WHERE id=?", (l["application_id"],)).fetchone()
            cur = db.execute("""INSERT INTO funding_allocations (application_id, pool_id, amount_cents, currency, notes, approved_by_user_id, batch_id)
                                VALUES (?,?,?,?,?,?,?)""",
                             (l["application_id"], pool["id"], l["proposed_cents"], pool["currency"],
                              f"Batch #{batch['id']} · queue position {l['queue_position']} · {l['result']}", user, batch["id"]))
            _log_application(l["application_id"], "funding_allocated",
                             f"{funding.format_amount(l['proposed_cents'], pool['currency'])} from {pool['name']} (batch #{batch['id']})")
            add_notification(db, app_row["student_id"],
                             f"Funding of {funding.format_amount(l['proposed_cents'], pool['currency'])} has been allocated to your application"
                             + (" (part of your approved amount)." if l["result"] == "Partial" else ".")
                             + " Payment follows once your bank or mobile money details are verified.")
        db.execute("UPDATE allocation_batches SET status='Approved', decided_by_user_id=?, decided_at=CURRENT_TIMESTAMP WHERE id=?",
                   (user, batch["id"]))
        audit_admin_action(db, "allocation_batch_approved", pool["name"], f"Batch #{batch['id']} approved",
                           {"batch_id": batch["id"], "total_cents": batch["total_cents"], "maker": batch["prepared_by_user_id"]})
        return None, f"Allocation batch #{batch['id']} approved: {funding.format_amount(batch['total_cents'], pool['currency'])} allocated."
    return "Unknown action.", None


# ---- v11 University Admissions --------------------------------------------------------
ADMISSION_DOC_DIR = os.path.join(UPLOAD_ROOT, "admission_documents")
ADMISSION_TEMPLATE_DIR = os.path.join(UPLOAD_ROOT, "admission_templates")
ADMISSION_EVIDENCE_DIR = os.path.join(UPLOAD_ROOT, "admission_evidence")


def _other_applications(record):
    """For staff: the same student's applications for the other opportunities. Each is reviewed on its own page."""
    return g.db.execute("SELECT id, reference, pathway, status FROM student_applications WHERE student_id=? AND id<>? ORDER BY id",
                        (record["student_id"], record["id"])).fetchall()


def _latest_decision(application_id):
    """The latest decision of the university currently applied to (older records do not name the university)."""
    return g.db.execute("""SELECT d.* FROM university_admission_decisions d JOIN student_applications a ON a.id=d.application_id
                           WHERE d.application_id=? AND (d.university_id IS NULL OR d.university_id=a.university_id)
                           ORDER BY d.id DESC LIMIT 1""", (application_id,)).fetchone()


def _admission_template(university_id):
    return g.db.execute("SELECT * FROM university_document_templates WHERE university_id=?", (university_id,)).fetchone() \
        if university_id else None


def _admission_record(application_id):
    return g.db.execute("""SELECT a.*, s.full_name, u.email, un.name AS university_name, un.country AS university_country,
                                  un.location AS university_location, c.name AS cycle_name
                           FROM student_applications a JOIN students s ON s.id=a.student_id JOIN users u ON u.id=s.user_id
                           LEFT JOIN universities un ON un.id=a.university_id LEFT JOIN application_cycles c ON c.id=a.cycle_id
                           WHERE a.id=? AND a.pathway IN ('international','both')""",
                        (application_id,)).fetchone()


def _verify_url(code):
    path = url_for("verify_document", code=code)
    return (seo.site_url() if _production() else request.host_url.rstrip("/")) + path  # printed in documents: always the public address


def _document_snapshot(record, decision, template, document_type):
    data = _clean_application_payload(record["data_json"])
    intake = " ".join(x for x in (data.get("Intended Intake Month"), data.get("Intended Intake Year")) if x and "Flexible" not in x)
    if not intake and record["cycle_id"]:
        cyc = _cycle_by_id(record["cycle_id"])
        intake = f"{cycles_lib.type_label(cyc)} ({cyc['name']})" if cyc else ""
    ident = ", ".join(x for x in ((f"Citizenship: {data.get('Citizenship')}" if data.get("Citizenship") else ""),
                                  (f"Date of birth: {data.get('Date of Birth')}" if data.get("Date of Birth") else "")) if x)
    content = {
        "student_name": data.get("Full Legal Name") or record["full_name"], "reference": record["reference"],
        "student_identification": ident, "university": record["university_name"] or data.get("University Selection"),
        "programme": data.get("Course/Programme"), "qualification": data.get("Intended Study Level"),
        "intake": intake, "admission_status": record["admission_status"],
    }
    if decision:
        content.update({"decision": decision["decision"], "university_reference": decision["university_reference"],
                        "decision_date": decision["decision_date"], "conditions": decision["conditions"],
                        "start_date": decision["programme_start_date"]})
    if document_type == admission_docs.OFFICIAL_LETTER and template:
        content.update({"university_address": template["address"], "university_contact": template["contact"],
                        "letterhead": template["letterhead"], "signatory_name": template["signatory_name"],
                        "signatory_title": template["signatory_title"], "wording": template["wording"],
                        "authorization_reference": template["authorization_reference"],
                        "authorization_date": template["authorization_date"]})
    return content


def _write_admission_pdf(document_id):
    db = g.db
    doc = db.execute("SELECT * FROM admission_documents WHERE id=?", (document_id,)).fetchone()
    content = json.loads(doc["content_json"])
    template = db.execute("SELECT * FROM university_document_templates WHERE id=?", (doc["template_id"],)).fetchone() \
        if doc["template_id"] else None
    logo = sig = None
    if doc["document_type"] == admission_docs.OFFICIAL_LETTER and template:
        logo = os.path.join(ADMISSION_TEMPLATE_DIR, template["logo_stored_name"]) if template["logo_stored_name"] else None
        sig = os.path.join(ADMISSION_TEMPLATE_DIR, template["signature_stored_name"]) if template["signature_stored_name"] else None
    pdf = admission_docs.build_pdf(content, doc, _verify_url(doc["verification_code"]), logo, sig)
    os.makedirs(ADMISSION_DOC_DIR, exist_ok=True)
    name = doc["pdf_stored_name"] or (secrets.token_hex(16) + ".pdf")
    with open(os.path.join(ADMISSION_DOC_DIR, name), "wb") as fh:
        fh.write(pdf)
    db.execute("UPDATE admission_documents SET pdf_stored_name=? WHERE id=?", (name, doc["id"]))


def _doc_history(document_id, action, reason=None):
    g.db.execute("INSERT INTO admission_document_history(document_id, action, reason, actor_user_id) VALUES(?,?,?,?)",
                 (document_id, action, reason, session.get("user_id")))


@app.route("/admin/admissions")
@permission_required("view_applications")
def admin_admissions():
    """University Admissions: applicants who chose University Admission or Both."""
    db = g.db
    a = request.args
    q = a.get("q", "").strip()[:120]
    sql = """SELECT a.id, a.reference, a.submitted_at, a.admission_status, a.data_json, a.cycle_id, s.full_name,
                    COALESCE(a.verification_status, 'Not Started') AS verification_status,
                    un.name AS university_name, c.name AS cycle_name,
                    (SELECT d.status || ' · ' || d.document_type FROM admission_documents d WHERE d.application_id=a.id
                      ORDER BY d.id DESC LIMIT 1) AS document_status
             FROM student_applications a JOIN students s ON s.id=a.student_id
             LEFT JOIN universities un ON un.id=a.university_id LEFT JOIN application_cycles c ON c.id=a.cycle_id
             WHERE a.pathway IN ('international','both') AND a.status <> 'Draft'"""
    args = []
    if a.get("show") != "all":
        sql += " AND a.verification_status='Verified'"  # v14: verified applicants by default
    if a.get("university", "").isdigit():
        sql += " AND a.university_id=?"; args.append(int(a["university"]))
    if a.get("cycle", "").isdigit():
        sql += " AND a.cycle_id=?"; args.append(int(a["cycle"]))
    status_groups = {"awaiting": ("Submitted", "Under Review"),
                     "decision_pending": ("Submitted to University", "University Decision Pending")}
    if a.get("status") in status_groups:
        group = status_groups[a["status"]]
        sql += " AND a.admission_status IN (%s)" % ",".join("?" * len(group)); args += list(group)
    elif a.get("status") in pathways.ADMISSION_STATUSES:
        sql += " AND a.admission_status=?"; args.append(a["status"])
    if q:
        sql += " AND (s.full_name LIKE ? OR a.reference LIKE ?)"; args += [f"%{q}%"] * 2
    rows = []
    programme_q = a.get("programme", "").strip().lower()[:120]
    for r in db.execute(sql + " ORDER BY a.submitted_at DESC LIMIT 500", args).fetchall():
        data = _clean_application_payload(r["data_json"])
        if programme_q and programme_q not in (data.get("Course/Programme") or "").lower():
            continue
        level = data.get("Education Level") or ""
        rows.append(dict(r, programme=data.get("Course/Programme"), qualification=data.get("Intended Study Level"),
                         academic=", ".join(x for x in (level, data.get("Current or Previous Institution")) if x)))
    universities = db.execute("""SELECT DISTINCT un.id, un.name FROM student_applications a JOIN universities un ON un.id=a.university_id
                                 WHERE a.pathway IN ('international','both') ORDER BY un.name""").fetchall()
    base = "FROM student_applications WHERE pathway IN ('international','both') AND status NOT IN ('Draft','Withdrawn')"
    n = lambda where, *x: db.execute(f"SELECT COUNT(*) {base} AND {where}", x).fetchone()[0]
    summary = [
        ("awaiting", "Awaiting review", n("admission_status IN ('Submitted','Under Review')")),
        ("Preparing University Application", "To send to university", n("admission_status='Preparing University Application'")),
        ("decision_pending", "University decision pending", n("admission_status IN ('Submitted to University','University Decision Pending')")),
        ("Accepted by University", "Admission offers received", n("admission_status='Accepted by University'")),
    ]
    docs = db.execute("SELECT status, COUNT(*) FROM admission_documents GROUP BY status").fetchall()
    doc_counts = {r[0]: r[1] for r in docs}
    return render_template("admin/admissions.html", rows=rows, universities=universities, cycles=_all_cycles(),
                           statuses=pathways.ADMISSION_STATUSES, args=a, summary=summary, doc_counts=doc_counts)


@app.route("/admin/admission-decisions")
@permission_required("view_applications")
def admin_admission_decisions():
    """Admission Decisions: applicants waiting for the university's decision, and decisions recorded recently."""
    db = g.db
    waiting = db.execute("""SELECT a.id, a.reference, a.admission_status, a.updated_at, s.full_name, un.name AS university_name
                            FROM student_applications a JOIN students s ON s.id=a.student_id
                            LEFT JOIN universities un ON un.id=a.university_id
                            WHERE a.pathway IN ('international','both') AND a.status NOT IN ('Draft','Withdrawn','Closed')
                              AND a.admission_status IN ('Submitted to University','University Decision Pending')
                            ORDER BY a.updated_at, a.id""").fetchall()
    recent = db.execute("""SELECT d.*, a.reference, s.full_name, un.name AS university_name FROM university_admission_decisions d
                           JOIN student_applications a ON a.id=d.application_id JOIN students s ON s.id=a.student_id
                           LEFT JOIN universities un ON un.id=a.university_id ORDER BY d.id DESC LIMIT 25""").fetchall()
    return render_template("admin/admission_decisions.html", waiting=waiting, recent=recent)


@app.route("/admin/admission-documents")
@permission_required("view_applications")
def admin_admission_documents():
    """Admission Documents: every generated document, drafts to review first."""
    status = request.args.get("status", "")
    sql = """SELECT d.*, a.reference AS application_reference, s.full_name, un.name AS university_name
             FROM admission_documents d JOIN student_applications a ON a.id=d.application_id
             JOIN students s ON s.id=a.student_id LEFT JOIN universities un ON un.id=d.university_id"""
    args = []
    if status in ("Draft", "Issued", "Revoked", "Superseded", "Rejected"):
        sql += " WHERE d.status=?"; args.append(status)
    rows = g.db.execute(sql + " ORDER BY CASE d.status WHEN 'Draft' THEN 0 ELSE 1 END, d.id DESC LIMIT 500", args).fetchall()
    counts = {r[0]: r[1] for r in g.db.execute("SELECT status, COUNT(*) FROM admission_documents GROUP BY status")}
    return render_template("admin/admission_documents.html", rows=rows, status=status, counts=counts)


@app.route("/admin/settings")
@admin_required
def admin_settings():
    """Administrator Settings: one place for the less frequent management pages (each only if permitted)."""
    items = [
        ("manage_site_content", "admin_site_content", "Homepage and About", "Founding year, introduction and the beneficiary figure."),
        ("manage_eligibility", "admin_eligibility", "Countries for registration", "African countries students can register from."),
        ("manage_team", "admin_team", "Staff and roles", "Administrator accounts and what each role may do."),
        ("manage_settings", "admin_currency_limits", "Amount limit and exchange rates", "What KES 100,000 is worth in each currency students can choose."),
        ("view_applications", "admin_application_cycles", "Application cycles", "Opening and closing dates of the two yearly cycles."),
        ("manage_funding", "admin_funding_pools", "Funding pools", "Cycle pools, the general pool and the partial-allocation rule."),
        ("view_applications", "admin_admission_templates", "Admission document templates", "University authorization, letterhead and signatory."),
        ("manage_content", "admin_banks", "Bank directory", "Banks and mobile money providers students can choose."),
        ("manage_accounts", "admin_send_notification", "Send notification", "Message one student or a group of students."),
        ("view_audit_logs", "admin_audit_logs", "Audit log", "Who did what, and when."),
        ("manage_settings", "admin_email", "Email delivery", "Whether email is set up and working, and messages that were not sent."),
        ("view_bank_details", "admin_earlier_records", "Earlier records", "Applications, documents, payments and visa requests from the earlier website. Read only."),
        ("manage_team", "admin_backups", "Backups", "Make, check and download encrypted copies of the database and the uploaded files."),
        ("manage_settings", "admin_capacity", "System capacity", "Server and database load."),
        ("manage_settings", "admin_cycles", "Earlier funding cycles", "Read-only records from before the two-cycle calendar."),
    ]
    visible = [dict(endpoint=e, title=t, text=x) for perm, e, t, x in items if can(perm)]
    return render_template("admin/settings.html", items=visible)


@app.route("/admin/settings/currency-limits", methods=["GET", "POST"])
@permission_required("manage_settings")
def admin_currency_limits():
    """Exchange rates behind the amount limit. Only changed rates are stored."""
    db = g.db
    rates, dates = currency_limits.load(db)
    codes = [c for c in countries_lib.currency_codes() if c in rates and c != "KES"]
    if request.method == "POST":
        changes, wrong = {}, []
        for code in codes:
            text = request.form.get(f"rate_{code}")
            if text is None or text.strip() == f"{rates[code]:.10g}":
                continue
            rate = currency_limits.parse_rate(text)
            if rate is None or currency_limits.limit(MAX_AMOUNT_REQUESTED, rate) < 1:
                wrong.append(code)
            else:
                changes[code] = rate
        if wrong:
            flash("Enter a number above zero for: " + ", ".join(wrong) + ". Nothing was saved.", "danger")
        elif not changes:
            flash("Nothing was changed.", "info")
        else:
            currency_limits.save(db, changes, _nairobi_today().isoformat())
            audit_admin_action(db, "currency_rates_updated", "Amount limit and exchange rates", "Exchange rates updated",
                               {c: f"{rates[c]:.10g} to {r:.10g}" for c, r in changes.items()})
            db.commit()
            flash("Exchange rates saved. The new limits apply now.", "success")
        return redirect(url_for("admin_currency_limits"))
    limits = currency_limits.limits(MAX_AMOUNT_REQUESTED, rates)
    return render_template("admin/currency_limits.html", kes_limit=MAX_AMOUNT_REQUESTED,
                           rows=[dict(code=c, rate=f"{rates[c]:.10g}", date=dates[c], limit=limits[c]) for c in codes])


@app.route("/admin/admissions/<int:application_id>", methods=["GET", "POST"])
@permission_required("view_applications")
def admin_admission_detail(application_id):
    db = g.db
    record = _admission_record(application_id)
    if not record:
        abort(404)
    if request.method == "POST":
        action = request.form.get("action", "")
        error = _admission_action(record, action)
        if error:
            db.rollback()
            g.pop("emails_after_commit", None)
            flash(error, "danger")
        else:
            db.commit()
            _send_after_commit()
            flash("Admission record updated.", "success")
        return redirect(url_for("admin_admission_detail", application_id=application_id))
    data = _clean_application_payload(record["data_json"])
    groups, _extra = _grouped_answers(data, record["pathway"])
    groups = [g_ for g_ in groups if g_[0] in ("choices", "personal", "academic")]
    docs = db.execute("SELECT * FROM application_documents WHERE application_id=? ORDER BY document_key", (application_id,)).fetchall()
    decisions = db.execute("""SELECT d.*, u.email AS recorded_by, un.name AS university_name FROM university_admission_decisions d
                              LEFT JOIN users u ON u.id=d.recorded_by_user_id LEFT JOIN universities un ON un.id=d.university_id
                              WHERE application_id=? ORDER BY d.id DESC""",
                           (application_id,)).fetchall()
    admission_docs_rows = db.execute("""SELECT d.*, pu.email AS prepared_by, iu.email AS issued_by FROM admission_documents d
                                        LEFT JOIN users pu ON pu.id=d.prepared_by_user_id LEFT JOIN users iu ON iu.id=d.issued_by_user_id
                                        WHERE application_id=? ORDER BY id DESC""", (application_id,)).fetchall()
    template = _admission_template(record["university_id"])
    allowed, why = admission_docs.official_letter_allowed(template, _latest_decision(application_id))
    history = db.execute("""SELECT h.*, u.email FROM admission_document_history h JOIN admission_documents d ON d.id=h.document_id
                            LEFT JOIN users u ON u.id=h.actor_user_id WHERE d.application_id=? ORDER BY h.id DESC LIMIT 50""",
                         (application_id,)).fetchall()
    return render_template("admin/admission_detail.html", record=record, other_applications=_other_applications(record), pathway_label=pathways.pathway_label, groups=groups, docs=docs, decisions=decisions,
                           admission_documents=admission_docs_rows, template=template, official_allowed=allowed,
                           **_admission_case(record), official_reason=why, processing_statuses=pathways.ADMISSION_PROCESSING_STATUSES,
                           history=history, labels={k: (v[0] if isinstance(v, (tuple, list)) else v) for k, v in pathways.DOCUMENT_CATALOGUE.items()}, today=_nairobi_today().isoformat())


def _admission_case(record):
    """v17 working records of one university application."""
    db, app_id = g.db, record["id"]
    by = lambda table, extra="": db.execute(f"""SELECT t.*, u.email AS recorded_by{extra} FROM {table} t
        LEFT JOIN users u ON u.id=t.recorded_by_user_id LEFT JOIN universities un ON un.id=t.university_id
        WHERE t.application_id=? ORDER BY t.id DESC""", (app_id,)).fetchall()
    assessment = db.execute("""SELECT a.*, u.email FROM admission_assessments a LEFT JOIN users u ON u.id=a.updated_by_user_id
                               WHERE a.application_id=?""", (app_id,)).fetchone()
    docs = {d["document_key"]: d["status"] + (" (temporary GTDC record only)" if d["document_kind"] in travel_check.TEMPORARY.values() else "")
            for d in db.execute("SELECT document_key, status, document_kind FROM application_documents WHERE application_id=?", (app_id,))}
    return dict(
        submissions=by("university_submissions", ", un.name AS university_name"),
        communications=db.execute("""SELECT c.*, u.email AS recorded_by FROM university_communications c
                                     LEFT JOIN users u ON u.id=c.recorded_by_user_id WHERE c.application_id=?
                                     ORDER BY c.happened_on DESC, c.id DESC""", (app_id,)).fetchall(),
        letters=db.execute("""SELECT l.*, u.email AS uploaded_by, un.name AS university_name FROM university_admission_letters l
                              LEFT JOIN users u ON u.id=l.uploaded_by_user_id LEFT JOIN universities un ON un.id=l.university_id
                              WHERE l.application_id=? ORDER BY l.id DESC""", (app_id,)).fetchall(),
        assessment=assessment, assessment_values=json.loads(assessment["items_json"]) if assessment else {},
        assessment_items=journey.ASSESSMENT_ITEMS, assessment_options=journey.ASSESSMENT_VALUES,
        submission_channels=journey.SUBMISSION_CHANNELS, communication_channels=journey.COMMUNICATION_CHANNELS,
        alternatives=_alternatives(app_id), travel=_travel(record["student_id"], docs, record["id"]), travel_docs=docs,
        travel_history=db.execute("""SELECT h.*, u.email, u.role FROM student_travel_history h LEFT JOIN users u ON u.id=h.actor_user_id
                                     WHERE h.student_id=? ORDER BY h.id DESC LIMIT 20""", (record["student_id"],)).fetchall(),
        sent=record["admission_status"] in pathways.ADMISSION_SENT, offer=record["admission_status"] in pathways.ADMISSION_ACCEPTED,
        visa=_visa_view(record["id"]), visa_steps=admission_letters.VISA_BY_STAFF, visa_history=db.execute(
            """SELECT h.*, u.email FROM student_visa_progress_history h LEFT JOIN users u ON u.id=h.actor_user_id WHERE h.application_id=? ORDER BY h.id DESC""",
            (app_id,)).fetchall(),
        letter_uploads=db.execute("""SELECT l.*, r.opened_at, r.downloaded_at, r.acknowledged_at, u.email AS uploaded_by FROM admission_letter_uploads l
                                     LEFT JOIN admission_letter_receipts r ON r.letter_id=l.letter_id LEFT JOIN users u ON u.id=l.uploaded_by_user_id
                                     WHERE l.application_id=? ORDER BY l.id DESC""", (app_id,)).fetchall(),
        travel_stage=_travel_stage(record), final_stages=journey.FINAL_STAGES, has_funding=pathways.has_funding(record["pathway"]), **_travel_form_options(record))


def _case_action(record, action):
    """v17 working steps of a university application. Returns an error message or None."""
    db, user = g.db, session["user_id"]
    label = f"Application {record['reference']}"
    if record["status"] in (funding.STATUS_DRAFT, funding.STATUS_WITHDRAWN):
        return "This application has not been submitted, so there is nothing to process yet."
    if action == "assessment":
        items = {key: request.form.get(key) for key, _l in journey.ASSESSMENT_ITEMS}
        if any(v not in journey.ASSESSMENT_VALUES for v in items.values()):
            return "Choose an answer for each check."
        note = (request.form.get("note") or "").strip()[:2000] or None
        db.execute("""INSERT INTO admission_assessments(application_id, items_json, note, updated_by_user_id) VALUES(?,?,?,?)
                      ON CONFLICT(application_id) DO UPDATE SET items_json=excluded.items_json, note=excluded.note,
                      updated_by_user_id=excluded.updated_by_user_id, updated_at=CURRENT_TIMESTAMP""",
                   (record["id"], json.dumps(items), note, user))
        _log_application(record["id"], "admission_assessment", "; ".join(f"{k}: {v}" for k, v in items.items()))
        audit_admin_action(db, "admission_assessment", label, note or "Assessment updated", items)
        return None
    if action == "communication":
        when = _valid_past_date(request.form.get("happened_on"))
        direction, channel = request.form.get("direction"), request.form.get("channel")
        summary = (request.form.get("summary") or "").strip()[:2000]
        if direction not in ("Sent", "Received") or channel not in journey.COMMUNICATION_CHANNELS or not when or not summary:
            return "Enter the date, whether it was sent or received, how, and a short summary."
        db.execute("""INSERT INTO university_communications(application_id, direction, channel, happened_on, summary, recorded_by_user_id)
                      VALUES(?,?,?,?,?,?)""", (record["id"], direction, channel, when.isoformat(), summary, user))
        _log_application(record["id"], "university_communication", f"{direction} by {channel}, {when}")
        audit_admin_action(db, "university_communication_recorded", label, f"{direction} by {channel}")
        return None
    if action == "university_submission":
        when = _valid_past_date(request.form.get("submitted_on"))
        channel = request.form.get("channel")
        if record["admission_status"] in pathways.ADMISSION_ACCEPTED:
            return "An admission offer is already recorded."
        if not record["university_id"]:
            return "The student has not selected a university."
        if _placement_blocked(record):
            return _placement_message(record)
        if request.form.get("confirm_sent") != "yes" or not when or channel not in journey.SUBMISSION_CHANNELS:
            return "Enter the date and how it was sent, and confirm that the application was really sent to the university."
        stored, original, err = _store_private_file("evidence", subdir=ADMISSION_EVIDENCE_DIR)
        if err:
            return err
        programme = _clean_application_payload(record["data_json"]).get("Course/Programme")
        reference = (request.form.get("university_reference") or "").strip()[:160] or None
        db.execute("""INSERT INTO university_submissions(application_id, university_id, programme, submitted_on, channel,
                      university_reference, note, evidence_stored_name, evidence_original_name, recorded_by_user_id)
                      VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (record["id"], record["university_id"], programme, when.isoformat(), channel, reference,
                    (request.form.get("note") or "").strip()[:1000] or None, stored, original, user))
        db.execute("""UPDATE student_applications SET admission_status='Submitted to University', admission_note=NULL,
                      status=CASE WHEN status='Submitted' THEN 'Under Review' ELSE status END, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                   (record["id"],))
        _record_history(record["id"], "Submitted to University", f"{record['university_name']}, {when.isoformat()}", "admission")
        _log_application(record["id"], "university_submission_recorded", f"{record['university_name']}: {channel}, {when}")
        audit_admin_action(db, "university_submission_recorded", label, channel,
                           {"university": record["university_name"], "submitted_on": when.isoformat(), "university_reference": reference})
        add_notification(db, record["student_id"], f"Your application has been sent to {record['university_name']}. "
                                                   "We will tell you as soon as the university makes its decision.")
        _application_email(record["student_id"], "Africa ScholarBridge application update",
                           "Your university application has moved forward. Sign in to your dashboard for details.")
        return None
    if action == "use_preference":
        rank, reason = request.form.get("rank", ""), (request.form.get("reason") or "").strip()[:500]
        row = next((a for a in _alternatives(record["id"]) if str(a["rank"]) == rank), None)
        if record["admission_status"] in pathways.ADMISSION_ACCEPTED + pathways.ADMISSION_SENT:
            return "Record the current university's decision before changing to another preference."
        if row is None or not row["is_active"]:
            return "Choose one of the student's alternative universities."
        if not reason:
            return "Enter why the application moves to this university. The student sees it."
        data = _clean_application_payload(record["data_json"])
        old = (record["university_id"], data.get("Course/Programme") or "")
        others = [(row["university_id"], row["programme"])] + [(a["university_id"], a["programme"]) for a in _alternatives(record["id"]) if a["rank"] != row["rank"]]
        data.update({"Country of Institution": row["country"], "University Selection": row["name"], "Course/Programme": row["programme"] or old[1]})
        db.execute("""UPDATE student_applications SET university_id=?, data_json=?, admission_status='Under Review', admission_note=NULL,
                      updated_at=CURRENT_TIMESTAMP WHERE id=?""", (row["university_id"], json.dumps(data, ensure_ascii=False), record["id"]))
        rest = others[1:]
        _set_alternatives(record["id"], rest + ([old] if old[0] and record["admission_status"] != "Rejected by University" else []))
        text = f"University changed from {record['university_name'] or 'none'} to {row['name']}: {reason}"
        _record_history(record["id"], "Under Review", text, "admission")
        _log_application(record["id"], "university_preference_used", text)
        audit_admin_action(db, "university_preference_used", label, reason, {"from": record["university_name"], "to": row["name"]})
        add_notification(db, record["student_id"], f"We are now working on your application to {row['name']}, one of your alternative choices. Reason: {reason}")
        return None
    if action == "withdraw_letter":
        if not can("issue_admission_documents"):
            abort(403)
        reason = (request.form.get("reason") or "").strip()[:500]
        lid = request.form.get("letter_id", "")
        if not reason or db.execute("UPDATE university_admission_letters SET status='Withdrawn', status_reason=? WHERE id=? AND application_id=? AND status='Active'",
                                    (reason, int(lid) if lid.isdigit() else 0, record["id"])).rowcount != 1:
            return "Choose a letter in use and enter the reason for withdrawing it."
        db.execute("UPDATE admission_letter_uploads SET status=?, status_reason=? WHERE letter_id=?", (admission_letters.DISCARDED, "Withdrawn: " + reason, int(lid)))
        admission_letters.log(db, record["id"], None, "Letter withdrawn from the student", reason, user)
        audit_admin_action(db, "university_letter_withdrawn", label, reason, {"letter_id": int(lid)})
        add_notification(db, record["student_id"], "The admission letter on your dashboard has been withdrawn while we check it. We will contact you.")
        return None
    if action == "letter":
        decision = _latest_decision(record["id"])
        if record["admission_status"] not in pathways.ADMISSION_ACCEPTED or decision is None or decision["decision"] != "Accepted by University":
            return "Record the university's admission offer first."
        if request.form.get("letter_checked") != "yes":
            return "Confirm that you checked that the letter is genuine and belongs to this student."
        return _store_university_letter(record, decision["id"], "letter") or add_notification(  # the email follows after the commit
            db, record["student_id"], "Your university admission letter is ready to view and download on your dashboard.")
    if action == "request_travel":
        if _travel_stage(record):
            return "Passport and visa are already requested for this application."
        reason = (request.form.get("reason") or "").strip()[:500]
        if not reason:
            return "Enter why the university needs them now. The student sees it."
        db.execute("UPDATE student_applications SET travel_requested_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?", (record["id"],))
        _log_application(record["id"], "travel_documents_requested", reason)
        audit_admin_action(db, "travel_documents_requested", label, reason)
        add_notification(db, record["student_id"], f"Your university placement now needs your passport and visa details: {reason} "
                                                   "Open Passport and Visa to add them. Your application continues meanwhile.")
        return None
    if action == "travel_status":
        values, errors = _travel_values(request.form)
        note = (request.form.get("note") or "").strip()[:500]
        if errors or not note:
            return errors[0] if errors else "Enter how you know about this change."
        if not _save_travel(record["student_id"], values, note):
            return "Nothing was changed."
        _log_application(record["id"], "travel_status_updated", note)
        audit_admin_action(db, "travel_status_updated", label, note)
        add_notification(db, record["student_id"], "Our team updated your passport and visa progress. Please check that it is correct.")
        return None
    if action == "visa_progress":
        status, note = request.form.get("visa_progress"), " ".join((request.form.get("note") or "").split())[:500]
        if not _active_letters(record["id"]):
            return "Issue the admission letter first."
        if status not in admission_letters.VISA_BY_STAFF or len(note) < 5:
            return "Choose the step and enter how you know about it."
        if not admission_letters.set_visa(db, record["id"], status, "Staff", note, user):
            return "Nothing was changed."
        _log_application(record["id"], "visa_progress", f"{status}: {note}")
        audit_admin_action(db, "visa_progress_updated", label, note, {"status": status})
        add_notification(db, record["student_id"], f"Your visa progress was updated: {status}. " + admission_letters.VISA_EXPLAINED[status])
        return None
    if action == "final_stage":
        stage = request.form.get("final_stage")
        if stage not in journey.FINAL_STAGES:
            return "Choose the final stage."
        if record["admission_status"] not in pathways.ADMISSION_ACCEPTED:
            return "Record the university's admission offer first."
        if stage == journey.FINAL_COMPLETED and pathways.has_funding(record["pathway"]) and record["funding_status"] not in ("Disbursed", "Declined"):
            return "The funding part is still open. Finish it before completing the application."
        db.execute("UPDATE student_applications SET final_stage=?, final_stage_at=CURRENT_TIMESTAMP, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                   (stage, record["id"]))
        _record_history(record["id"], stage, "", "admission")
        _log_application(record["id"], "final_stage", f"{record['final_stage'] or 'none'} -> {stage}")
        audit_admin_action(db, "final_stage_recorded", label, stage)
        add_notification(db, record["student_id"], "Your application is complete. We wish you success in your studies."
                         if stage == journey.FINAL_COMPLETED else "You are now in the final preparation stage before your studies.")
        return None
    return "Unknown action."


CASE_ACTIONS = ("visa_progress", "request_travel", "assessment", "communication", "university_submission", "use_preference", "letter", "withdraw_letter",
                "travel_status", "final_stage")


def _store_university_letter(record, decision_id, field):
    """Keep the university's own letter and make it available to the student. Returns an error or None."""
    stored, original, err = _store_private_file(field, subdir=ADMISSION_EVIDENCE_DIR, required=True)
    if err:
        return "Attach the official admission letter (PDF, JPG or PNG)." if "Attach" in err else err
    with open(os.path.join(ADMISSION_EVIDENCE_DIR, stored), "rb") as fh:
        raw = fh.read()
    try:
        upload_id, text = _record_letter_upload(record, raw, stored, original)
    except reading_queue.Busy as busy:
        os.unlink(os.path.join(ADMISSION_EVIDENCE_DIR, stored))
        return str(busy)
    upload = g.db.execute("SELECT * FROM admission_letter_uploads WHERE id=?", (upload_id,)).fetchone()
    different = admission_letters.differences(json.loads(upload["comparison_json"]))
    if different:
        os.unlink(os.path.join(ADMISSION_EVIDENCE_DIR, stored))
        return ("This letter shows other details than the application: " + ", ".join(different) + ". Use Upload University Admission Letter "
                "to compare them before anything is issued.")
    _issue_letter(record, upload, decision_id, "Newer letter uploaded")
    return None


# ---- admission letters received from universities (v27) -------------------------------------------------
def _letter_expected(record):
    """The student's own details, as already given. Nothing is asked again and nothing is changed."""
    data = _clean_application_payload(record["data_json"])
    student = g.db.execute("SELECT s.*, u.email FROM students s JOIN users u ON u.id=s.user_id WHERE s.id=?", (record["student_id"],)).fetchone()
    sent = g.db.execute("""SELECT university_reference FROM university_submissions WHERE application_id=? AND university_reference IS NOT NULL
                           ORDER BY id DESC LIMIT 1""", (record["id"],)).fetchone()
    return {"name": data.get("Full Legal Name") or student["full_name"], "born": data.get("Date of Birth") or student["date_of_birth"],
            "email": data.get("Email Address") or student["email"], "reference": record["reference"], "university": record["university_name"],
            "programme": data.get("Course/Programme"), "level": data.get("Intended Study Level"), "sent_reference": sent[0] if sent else None}


def _read_letter(raw, ext):
    with reading_queue.turn():
        return letter_reader.read(raw, ext)


def _compare_letter(record, text):
    others = [r[0] for r in g.db.execute("SELECT name FROM universities WHERE id<>? AND is_active=1", (record["university_id"] or 0,))] if text else []
    return admission_letters.compare(text, _letter_expected(record), others)


def _record_letter_upload(record, raw, stored, original, received_on=None, note=None, read=None):
    """Keep the received file as it is, compare it with the application and record who uploaded it. Returns (id, text)."""
    text, how = read or _read_letter(raw, os.path.splitext(stored)[1])
    cur = g.db.execute("""INSERT INTO admission_letter_uploads(application_id, university_id, stored_name, original_name, size_bytes, sha256, status, read_how,
                          comparison_json, suggestions_json, received_on, note, uploaded_by_user_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (record["id"], record["university_id"], stored, secure_filename(original) or "admission-letter", len(raw), hashlib.sha256(raw).hexdigest(),
                        admission_letters.CHECKED, how, json.dumps(_compare_letter(record, text), ensure_ascii=False),
                        json.dumps(admission_letters.suggestions(text) if text else {}), received_on, note, session["user_id"]))
    admission_letters.log(g.db, record["id"], cur.lastrowid, "Letter uploaded", original, session["user_id"])
    _log_application(record["id"], "university_letter_uploaded", original)
    audit_admin_action(g.db, "university_letter_uploaded", f"Application {record['reference']}", "Official admission letter", {"upload_id": cur.lastrowid})
    return cur.lastrowid, text


def _issue_letter(record, upload, decision_id, replace_reason=None, explained=None):
    """Make the original letter available to the student, guide them to the visa step and prepare the email. The caller
    commits; the email leaves only after that (see _send_after_commit)."""
    db, user = g.db, session["user_id"]
    if db.execute("UPDATE admission_letter_uploads SET status=?, issued_by_user_id=?, issued_at=CURRENT_TIMESTAMP, difference_explained=? WHERE id=? AND status=?",
                  (admission_letters.ISSUED, user, explained, upload["id"], admission_letters.CHECKED)).rowcount != 1:
        return False  # issued a moment ago by a second click or another person
    corrected = bool(_active_letters(record["id"]))
    for old in db.execute("SELECT id FROM admission_letter_uploads WHERE application_id=? AND status=? AND id<>?",
                          (record["id"], admission_letters.ISSUED, upload["id"])).fetchall():
        db.execute("UPDATE admission_letter_uploads SET status=?, status_reason=? WHERE id=?", (admission_letters.REPLACED, replace_reason, old["id"]))
        admission_letters.log(db, record["id"], old["id"], "Letter replaced", replace_reason, user)
    db.execute("UPDATE university_admission_letters SET status='Replaced', status_reason=? WHERE application_id=? AND status='Active'",
               (replace_reason or "Newer letter uploaded", record["id"]))
    letter_id = db.execute("""INSERT INTO university_admission_letters(application_id, decision_id, university_id, stored_name, original_name,
                              uploaded_by_user_id, uploaded_at) VALUES(?,?,?,?,?,?,?)""",
                           (record["id"], decision_id, record["university_id"], upload["stored_name"], upload["original_name"], upload["uploaded_by_user_id"],
                            upload["uploaded_at"])).lastrowid
    db.execute("UPDATE admission_letter_uploads SET letter_id=? WHERE id=?", (letter_id, upload["id"]))
    admission_letters.log(db, record["id"], upload["id"], "Letter issued to the student", explained and "Differences explained: " + explained, user)
    audit_admin_action(db, "university_letter_issued", f"Application {record['reference']}", explained or "Letter confirmed as genuine and issued",
                       {"letter_id": letter_id, "sha256": upload["sha256"]})
    if not corrected:  # a corrected letter does not set the visa steps back
        admission_letters.set_visa(db, record["id"], admission_letters.VISA_RECEIVED, "Staff", "Letter from the university uploaded", user)
        admission_letters.set_visa(db, record["id"], admission_letters.VISA_LETTER_ISSUED, "Staff", "Letter issued on the dashboard", user)
        add_notification(db, record["student_id"], VISA_NEXT_STEP)
    kind = f"admission_letter:{letter_id}"
    if outbox.prepare(db, kind, record["student_id"]):
        g.setdefault("emails_after_commit", []).append((kind, record["student_id"], False))
    return True


VISA_NEXT_STEP = ("Congratulations on your university admission! Your next step is to prepare for your student visa application. Review the admission letter "
                  "and the requirements of your destination country's immigration authority.")


def _send_after_commit():
    """Emails leave only when everything about the letter is saved."""
    for kind, student_id, again in g.pop("emails_after_commit", []):
        _queue_email(kind, student_id, again)


def _letter_emails(letter_id):
    """Every notice about one letter, the newest first."""
    return g.db.execute("""SELECT d.*, (SELECT MAX(started_at) FROM email_attempts t WHERE t.delivery_id=d.id) AS last_try FROM email_deliveries d
                           WHERE d.kind=? OR d.kind LIKE ? ORDER BY d.id DESC""", (f"admission_letter:{letter_id}", f"admission_letter:{letter_id}:%")).fetchall()


def _find_letter_application(text):
    """(application id, message) from the letter: our own reference, or a name and university that fit one applicant only."""
    for reference in admission_letters.own_references(text):
        row = g.db.execute("SELECT id FROM student_applications WHERE reference=? AND pathway IN ('international','both')", (reference,)).fetchone()
        if row:
            return row["id"], None
    normal, found = admission_letters.plain(text), []
    if normal:
        for row in _letter_candidates():
            names = [w for w in admission_letters.plain(row["full_name"]).split() if len(w) > 1]
            if names and all(re.search(rf"\b{re.escape(w)}\b", normal) for w in names) and admission_letters.plain(row["university_name"]) in normal:
                found.append(row)
    if len(found) == 1:
        return found[0]["id"], None
    return None, ("Several applicants fit this letter: " + ", ".join(f"{r['full_name']} ({r['reference']})" for r in found[:5]) + ". Choose the right one and upload it again."
                  if found else "The applicant could not be found from the letter. Choose the applicant and upload it again.")


def _letter_candidates():
    return g.db.execute("""SELECT a.id, a.reference, a.admission_status, s.full_name, u.name AS university_name FROM student_applications a
                           JOIN students s ON s.id=a.student_id LEFT JOIN universities u ON u.id=a.university_id
                           WHERE a.pathway IN ('international','both') AND a.status NOT IN ('Draft','Withdrawn','Closed','Rejected') AND a.university_id IS NOT NULL
                           ORDER BY s.full_name COLLATE NOCASE, a.id""").fetchall()


@app.route("/admin/admission-letters", methods=["GET", "POST"])
@permission_required("view_applications")
def admin_admission_letters():
    """Upload University Admission Letter, and every letter received so far."""
    db = g.db
    chosen = request.values.get("application_id", "")
    if request.method == "POST":
        if not can("manage_admissions"):
            abort(403)
        back = redirect(url_for("admin_admission_letters", application_id=chosen or None))
        file = request.files.get("letter")
        raw = file.read() if file and file.filename else b""
        error = _application_upload_validation(file.filename, raw) if raw else "Choose the admission letter (PDF, JPG or PNG)."
        received = request.form.get("received_on") or ""
        when = _valid_past_date(received) if received else None
        if not error and received and not when:
            error = "Enter the date on which the letter was received. It cannot be in the future."
        digest = hashlib.sha256(raw).hexdigest()
        if not error:
            same = db.execute("""SELECT a.reference, l.application_id, l.status FROM admission_letter_uploads l JOIN student_applications a ON a.id=l.application_id
                                 WHERE l.sha256=? AND l.status IN (?,?) LIMIT 1""", (digest, admission_letters.CHECKED, admission_letters.ISSUED)).fetchone()
            if same:
                error = f"This file was already uploaded for application {same['reference']} ({same['status'].lower()})."
        if error:
            flash(error, "danger")
            return back
        ext = os.path.splitext(file.filename)[1].lower()
        try:
            read = _read_letter(raw, ext)
        except reading_queue.Busy as busy:
            flash(str(busy), "warning")
            return back
        if not chosen.isdigit():
            found, error = _find_letter_application(read[0])
            if error:
                flash(error, "warning")
                return back
            chosen = str(found)
        record = _admission_record(int(chosen))
        error = _letter_allowed(record)
        if error:
            flash(error, "danger")
            return back
        os.makedirs(ADMISSION_EVIDENCE_DIR, exist_ok=True)
        stored = secrets.token_hex(16) + ext
        with open(os.path.join(ADMISSION_EVIDENCE_DIR, stored), "xb") as fh:
            fh.write(raw)
        upload_id, _text = _record_letter_upload(record, raw, stored, os.path.basename(file.filename)[:200], when.isoformat() if when else None,
                                                 (request.form.get("note") or "").strip()[:1000] or None, read)
        db.commit()
        flash("Letter uploaded. Compare it with the application, then issue it. The student does not see it yet.", "success")
        return redirect(url_for("admin_admission_letter", upload_id=upload_id))
    rows = db.execute("""SELECT l.*, a.reference, s.full_name, u.name AS university_name, r.acknowledged_at, r.opened_at, r.downloaded_at, v.status AS visa_status,
                                (SELECT d.status || COALESCE('|' || d.error, '') FROM email_deliveries d WHERE d.kind='admission_letter:' || l.letter_id
                                 OR d.kind LIKE 'admission_letter:' || l.letter_id || ':%' ORDER BY d.id DESC LIMIT 1) AS email_status
                         FROM admission_letter_uploads l JOIN student_applications a ON a.id=l.application_id JOIN students s ON s.id=a.student_id
                         LEFT JOIN universities u ON u.id=l.university_id LEFT JOIN admission_letter_receipts r ON r.letter_id=l.letter_id
                         LEFT JOIN student_visa_progress v ON v.application_id=l.application_id
                         ORDER BY CASE l.status WHEN ? THEN 0 ELSE 1 END, l.id DESC LIMIT 300""", (admission_letters.CHECKED,)).fetchall()
    return render_template("admin/admission_letters.html", rows=rows, candidates=_letter_candidates(), chosen=chosen, today=_nairobi_today().isoformat(),
                           uncertain=outbox.UNCERTAIN, email_errors=email_lib.ERRORS)


def _letter_allowed(record):
    """Reason why a letter cannot be received for this application, or None."""
    if not record or not pathways.has_admission(record["pathway"]):
        return "Choose an application for a university place."
    if record["status"] in (funding.STATUS_DRAFT, funding.STATUS_WITHDRAWN, funding.STATUS_CLOSED, funding.STATUS_REJECTED):
        return "This application is not in progress, so no letter can be added."
    if not record["university_id"]:
        return "The student has not selected a university."
    return None


@app.route("/admin/admission-letters/<int:upload_id>", methods=["GET", "POST"])
@permission_required("view_applications")
def admin_admission_letter(upload_id):
    """Compare one received letter with the application, put it with the right applicant, and issue it."""
    db = g.db
    upload = db.execute("SELECT * FROM admission_letter_uploads WHERE id=?", (upload_id,)).fetchone()
    if not upload:
        abort(404)
    record = _admission_record(upload["application_id"])
    if request.method == "POST":
        if not can("manage_admissions"):
            abort(403)
        error, message = _letter_action(upload, record, request.form.get("action", ""))
        if error:
            db.rollback()
            g.pop("emails_after_commit", None)
            flash(error, "danger")
        else:
            db.commit()
            _send_after_commit()
            flash(message, "success")
        return redirect(url_for("admin_admission_letter", upload_id=upload_id))
    decision = _latest_decision(record["id"])
    found = json.loads(upload["suggestions_json"])
    current = db.execute("SELECT * FROM admission_letter_uploads WHERE application_id=? AND status=? AND id<>?",
                         (record["id"], admission_letters.ISSUED, upload_id)).fetchone()
    rows = json.loads(upload["comparison_json"])
    return render_template("admin/admission_letter.html", upload=upload, record=record, rows=rows, different=admission_letters.differences(rows), found=found,
                           current=current, sent=_sent_to_university(record) or record["admission_status"] in pathways.ADMISSION_ACCEPTED,
                           decision=decision if decision and decision["decision"] == "Accepted by University" else None, expected=_letter_expected(record),
                           candidates=_letter_candidates(), today=_nairobi_today().isoformat(), people={r[0]: r[1] for r in db.execute("SELECT id, email FROM users WHERE role='admin'")},
                           receipt=db.execute("SELECT * FROM admission_letter_receipts WHERE letter_id=?", (upload["letter_id"],)).fetchone(),
                           emails=_letter_emails(upload["letter_id"]) if upload["letter_id"] else [], email_errors=email_lib.ERRORS,
                           history=db.execute("""SELECT h.*, u.email, u.role FROM admission_letter_history h LEFT JOIN users u ON u.id=h.actor_user_id
                                                 WHERE h.application_id=? ORDER BY h.id DESC""", (record["id"],)).fetchall(), states=admission_letters)


def _letter_file(stored_name):
    path = os.path.join(ADMISSION_EVIDENCE_DIR, os.path.basename(stored_name))
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as fh:
        return fh.read()


def _letter_action(upload, record, action):
    """(error, message) for one button on the letter page."""
    db, user, form = g.db, session["user_id"], request.form
    label = f"Application {record['reference']}"
    if action in ("move", "issue", "discard") and upload["status"] != admission_letters.CHECKED:
        return "This letter is no longer waiting for confirmation.", None
    if action == "move":
        target = _admission_record(int(form["application_id"])) if form.get("application_id", "").isdigit() else None
        error = _letter_allowed(target)
        if error or target["id"] == record["id"]:
            return error or "Choose another application.", None
        raw = _letter_file(upload["stored_name"])
        if raw is None:
            return "The file is missing. Upload the letter again.", None
        try:
            text, how = _read_letter(raw, os.path.splitext(upload["stored_name"])[1])
        except reading_queue.Busy:
            return "Many documents are being checked at this moment. Please try again in a minute.", None
        db.execute("UPDATE admission_letter_uploads SET application_id=?, university_id=?, comparison_json=?, read_how=? WHERE id=?",
                   (target["id"], target["university_id"], json.dumps(_compare_letter(target, text), ensure_ascii=False), how, upload["id"]))
        admission_letters.log(db, record["id"], None, "Letter moved to another application", target["reference"], user)
        admission_letters.log(db, target["id"], upload["id"], "Letter moved here", f"from {record['reference']}", user)
        audit_admin_action(db, "university_letter_moved", f"Application {target['reference']}", f"Moved from {record['reference']}", {"upload_id": upload["id"]})
        return None, f"The letter now belongs to {target['full_name']} ({target['reference']}) and was compared again."
    if action == "discard":
        reason = (form.get("reason") or "").strip()[:500]
        if len(reason) < 5:
            return "Enter why this letter is not used.", None
        db.execute("UPDATE admission_letter_uploads SET status=?, status_reason=? WHERE id=?", (admission_letters.DISCARDED, reason, upload["id"]))
        admission_letters.log(db, record["id"], upload["id"], "Letter not used", reason, user)
        audit_admin_action(db, "university_letter_discarded", label, reason, {"upload_id": upload["id"]})
        return None, "The letter is marked as not used. The file stays in the private record."
    if action == "issue":
        return _confirm_and_issue(upload, record)
    if action == "resend":
        letter = db.execute("SELECT * FROM university_admission_letters WHERE id=? AND status='Active'", (upload["letter_id"],)).fetchone()
        if not letter:
            return "Only a letter that the student can open can be announced.", None
        emails = _letter_emails(letter["id"])
        latest = emails[0] if emails else None
        if latest and latest["status"] in (outbox.WAITING, outbox.SENDING):
            return "The last notice is still being sent. Wait some minutes.", None
        if latest and latest["status"] == outbox.FAILED:
            kind = latest["kind"]  # try the same notice again, with the same Message-ID
        else:
            kind = f"admission_letter:{letter['id']}:{len(emails) + 1}"
            outbox.prepare(db, kind, record["student_id"])
        g.setdefault("emails_after_commit", []).append((kind, record["student_id"], True))
        admission_letters.log(db, record["id"], upload["id"], "Notice sent again", None, user)
        audit_admin_action(db, "admission_notice_resent", label, "Admission letter notice", {"letter_id": letter["id"]})
        return None, "The notice is being sent again. Reload this page in a minute to see the result."
    return "Unknown action.", None


def _confirm_and_issue(upload, record):
    db, form = g.db, request.form
    error = _letter_allowed(record)
    if error:
        return error, None
    accepted = record["admission_status"] in pathways.ADMISSION_ACCEPTED
    if not accepted and not _sent_to_university(record):
        return "Record the submission to the university first. An admission letter can only follow an application that was sent.", None
    if form.get("letter_genuine") != "yes" or form.get("letter_belongs") != "yes":
        return "Confirm that the letter is genuine and that it belongs to this student.", None
    reference, when = (form.get("university_reference") or "").strip()[:160], _valid_past_date(form.get("decision_date"))
    if not reference or not when:
        return "Enter the university's reference and the admission date as written in the letter.", None
    start = (form.get("programme_start_date") or "").strip() or None
    try:
        start and date.fromisoformat(start)
    except ValueError:
        return "Enter a valid programme start date.", None
    rows = json.loads(upload["comparison_json"])
    written = next((r["found"] for r in rows if r["key"] == "reference" and r["result"] == admission_letters.DIFFERENT), None)
    if written:
        other = db.execute("SELECT reference FROM student_applications WHERE reference IN (%s) AND id<>?" % ",".join("?" * len(admission_letters.own_references(written)) or "''"),
                           (*admission_letters.own_references(written), record["id"])).fetchone()
        if other:
            return f"The letter names application {other[0]}, which belongs to another student. Move it to that application.", None
    explained = " ".join((form.get("difference_explained") or "").split())[:1000]
    different = admission_letters.differences(rows)
    if different and len(explained) < 15:
        return "The letter shows a different " + ", ".join(d.lower() for d in different) + ". Explain in a sentence why it still belongs to this student, or move it.", None
    replaces = db.execute("SELECT 1 FROM university_admission_letters WHERE application_id=? AND status='Active'", (record["id"],)).fetchone() is not None
    reason = (form.get("replace_reason") or "").strip()[:500]
    if replaces and len(reason) < 5:
        return "The student already has a letter. Enter why this one replaces it.", None
    raw = _letter_file(upload["stored_name"])
    if raw is None or hashlib.sha256(raw).hexdigest() != upload["sha256"]:
        app.logger.error("Admission letter upload %s: the stored file is missing or is not the received one.", upload["id"])
        return "The stored file is missing or damaged, so nothing was issued. Upload the letter again.", None
    conditions = (form.get("conditions") or "").strip()[:1000] or None
    decision = _latest_decision(record["id"])
    same = (accepted and decision and decision["decision"] == "Accepted by University" and
            (decision["university_reference"], decision["decision_date"], decision["programme_start_date"], decision["conditions"]) == (reference, when.isoformat(), start, conditions))
    if same:
        decision_id = decision["id"]
    else:
        decision_id = db.execute("""INSERT INTO university_admission_decisions(application_id, university_id, decision, university_reference, decision_date, conditions,
                                    programme_start_date, recorded_by_user_id) VALUES(?,?,'Accepted by University',?,?,?,?,?)""",
                                 (record["id"], record["university_id"], reference, when.isoformat(), conditions, start, session["user_id"])).lastrowid
        audit_admin_action(db, "university_decision_recorded", f"Application {record['reference']}", "Accepted by University",
                           {"university_reference": reference, "decision_date": when.isoformat()})
    if not _issue_letter(record, upload, decision_id, reason or None, explained or None):
        return "This letter was already issued.", None
    db.execute("UPDATE student_applications SET admission_status='Accepted by University', admission_note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
               (f"University reference {reference}, {when.isoformat()}", record["id"]))
    _record_history(record["id"], "Accepted by University", f"Admission letter received: {reference}, {when.isoformat()}", "admission")
    add_notification(db, record["student_id"], f"Your admission letter from {record['university_name']} was replaced by a corrected one. Please open the new letter."
                     if replaces else f"Congratulations! Your admission letter from {record['university_name']} is available on your dashboard.")
    return None, "The letter is issued and is on the student's dashboard. The email notice is being sent: its result appears on this page."


@app.route("/admin/admission-letters/<int:upload_id>/file")
@permission_required("view_applications")
def admin_admission_letter_file(upload_id):
    upload = g.db.execute("SELECT * FROM admission_letter_uploads WHERE id=?", (upload_id,)).fetchone()
    if not upload:
        abort(404)
    return _send_university_letter(upload)


# ---- the student's side -----------------------------------------------------------------------------------
def _visa_view(application_id):
    """What the visa section shows. None while the student has no letter."""
    letters = _active_letters(application_id) if application_id else []
    if not letters:
        return None
    # Letters issued before v27 have no visa record yet: the letter itself is the last known step.
    row = admission_letters.visa_row(g.db, application_id) or {"status": admission_letters.VISA_LETTER_ISSUED, "reported_by": "Staff", "updated_at": letters[0]["uploaded_at"]}
    place = admission_letters.VISA_STAGES.index(row["status"])
    ended = row["status"] in (admission_letters.VISA_APPROVED, admission_letters.VISA_REFUSED)
    steps = []
    for n, name in enumerate(admission_letters.VISA_STAGES):
        if name in (admission_letters.VISA_APPROVED, admission_letters.VISA_REFUSED):
            if name != row["status"] and (ended or name == admission_letters.VISA_REFUSED):
                continue
            label = name if name == row["status"] else "Decision by the immigration authority"
        else:
            label = name
        steps.append({"title": label, "state": "now" if name == row["status"] else "done" if n < place else "next"})
    return {"status": row["status"], "text": admission_letters.VISA_EXPLAINED[row["status"]], "steps": steps, "reported_by": row["reported_by"], "updated_at": row["updated_at"],
            "choices": admission_letters.VISA_BY_STUDENT, "approved": row["status"] == admission_letters.VISA_APPROVED, "refused": row["status"] == admission_letters.VISA_REFUSED}


def _receipt(letter_id):
    return g.db.execute("SELECT * FROM admission_letter_receipts WHERE letter_id=?", (letter_id,)).fetchone()


def _mark_receipt(letter_id, column):
    """The first time only. ``column`` is one of the three fixed names below."""
    assert column in ("opened_at", "downloaded_at", "acknowledged_at")
    g.db.execute("INSERT OR IGNORE INTO admission_letter_receipts(letter_id) VALUES(?)", (letter_id,))
    return g.db.execute(f"UPDATE admission_letter_receipts SET {column}=CURRENT_TIMESTAMP WHERE letter_id=? AND {column} IS NULL", (letter_id,)).rowcount == 1


def _admission_application(student_id):
    """The university application to show: the current one, else the student's other one (with a letter first)."""
    record = _get_student_application(student_id)
    if record is None or pathways.has_admission(record["pathway"]) or request.method == "POST":
        return record
    others = [a["id"] for a in _student_applications(student_id) if pathways.has_admission(a["pathway"])]
    if others:
        _use_application(next((i for i in others if _active_letters(i)), others[0]))
    return _get_student_application(student_id)


def _own_admission():
    """(application, active letter) of the signed-in student, or 404."""
    record = _admission_application(current_student()["id"])
    letters = _active_letters(record["id"]) if record else []
    if not letters:
        abort(404)
    return record, letters[0]


@app.route("/my-admission/acknowledge", methods=["POST"])
@login_required
def my_admission_acknowledge():
    record, letter = _own_admission()
    if _mark_receipt(letter["id"], "acknowledged_at"):
        admission_letters.log(g.db, record["id"], None, "Student confirmed that the letter was received", None, session["user_id"])
        add_admin_notification(g.db, f"Admission letter received by the student: {record['reference']}.", url_for("admin_admission_detail", application_id=record["id"]) + "#official-letter")
        g.db.commit()
    flash("Thank you. We know now that you have your admission letter.", "success")
    return redirect(url_for("my_admission"))


@app.route("/my-admission/visa-guidance")
@login_required
def visa_guidance():
    """Proceed to Visa Application Guidance: how to prepare, and the official website of the destination country."""
    record, letter = _own_admission()
    row = admission_letters.visa_row(g.db, record["id"])
    if row is None or row["status"] == admission_letters.VISA_LETTER_ISSUED:
        admission_letters.set_visa(g.db, record["id"], admission_letters.VISA_GUIDANCE, "Student", "Opened the guidance page", session["user_id"])
        g.db.commit()
    country = record["university_country"]
    return render_template("visa_guidance.html", record=record, letter=letter, country=country, site=admission_letters.IMMIGRATION_SITES.get(country),
                           visa=_visa_view(record["id"]), decision=_latest_decision(record["id"]))


@app.route("/my-admission/visa-progress", methods=["POST"])
@login_required
def my_visa_progress():
    """The student's own report. It is always shown as reported by the student."""
    record, _letter = _own_admission()
    status = request.form.get("visa_progress", "")
    if status not in admission_letters.VISA_BY_STUDENT:
        flash("Choose the step that fits you.", "warning")
    elif admission_letters.set_visa(g.db, record["id"], status, "Student", None, session["user_id"]):
        add_admin_notification(g.db, f"Visa progress reported by the student: {record['reference']}, {status.lower()}.",
                               url_for("admin_admission_detail", application_id=record["id"]) + "#visa-progress")
        g.db.commit()
        flash("Your visa progress is saved.", "success")
    return redirect(url_for("my_admission") + "#visa-progress")


def _send_university_letter(letter):
    from flask import send_file
    path = os.path.join(ADMISSION_EVIDENCE_DIR, os.path.basename(letter["stored_name"]))
    if not os.path.isfile(path):
        abort(404)
    mime = {".pdf": "application/pdf", ".png": "image/png"}.get(os.path.splitext(path)[1], "image/jpeg")
    inline = request.args.get("view") == "1"
    response = send_file(path, mimetype=mime, as_attachment=not inline, download_name=letter["original_name"])
    response.headers["Cache-Control"] = "private, no-store"
    if inline:
        _allow_same_site_preview(response, mime)
    return response


@app.route("/my-admission/letters/<int:letter_id>")
@login_required
def my_university_letter(letter_id):
    letter = g.db.execute("""SELECT l.* FROM university_admission_letters l JOIN student_applications a ON a.id=l.application_id
                             WHERE l.id=? AND a.student_id=? AND l.status='Active'""", (letter_id, current_student()["id"])).fetchone()
    if not letter:
        abort(404)
    response = _send_university_letter(letter)
    if request.method == "GET" and response.status_code == 200:
        _mark_receipt(letter_id, "opened_at" if request.args.get("view") == "1" else "downloaded_at")
        g.db.commit()
    return response


@app.route("/admin/university-letters/<int:letter_id>")
@permission_required("view_applications")
def admin_university_letter(letter_id):
    letter = g.db.execute("SELECT * FROM university_admission_letters WHERE id=?", (letter_id,)).fetchone()
    if not letter:
        abort(404)
    return _send_university_letter(letter)


def _admission_action(record, action):
    db = g.db
    user = session["user_id"]
    if action in CASE_ACTIONS:
        if not can("manage_admissions"):
            abort(403)
        return _case_action(record, action)
    if action == "processing_status":
        if not can("manage_admissions"):
            abort(403)
        return _set_component_status(record, "admission", request.form.get("component_status", ""),
                                     (request.form.get("note") or "").strip()[:1000])
    if action == "decision":
        if not can("manage_admissions"):
            abort(403)
        decision = request.form.get("decision", "")
        reference = (request.form.get("university_reference") or "").strip()[:160]
        when = _valid_past_date(request.form.get("decision_date"))
        if decision not in pathways.ADMISSION_UNIVERSITY_DECISIONS:
            return "Choose the university's decision."
        if not reference or not when:
            return ("Enter the university's own decision reference and the decision date. Africa ScholarBridge only records "
                    "decisions actually made by the university.")
        if not _sent_to_university(record) and record["admission_status"] not in pathways.ADMISSION_UNIVERSITY_DECISIONS:
            return "Record the submission to the university first. A decision can only follow an application that was sent."
        accepted = decision == "Accepted by University"
        if accepted and request.form.get("letter_checked") != "yes":
            return "Confirm that you checked that the official admission letter is genuine and belongs to this student."
        start = (request.form.get("programme_start_date") or "").strip() or None
        if start:
            try:
                date.fromisoformat(start)
            except ValueError:
                return "Enter a valid programme start date."
        stored = original = None
        if not accepted:
            stored, original, err = _store_private_file("evidence", subdir=ADMISSION_EVIDENCE_DIR)
            if err:
                return err
        cur = db.execute("""INSERT INTO university_admission_decisions(application_id, university_id, decision, university_reference, decision_date,
                      conditions, programme_start_date, evidence_stored_name, evidence_original_name, recorded_by_user_id)
                      VALUES(?,?,?,?,?,?,?,?,?,?)""",
                   (record["id"], record["university_id"], decision, reference, when.isoformat(), (request.form.get("conditions") or "").strip()[:1000] or None,
                    start, stored, original, user))
        if accepted:
            # The official letter is required: without it, no offer is recorded (the caller rolls back).
            err = _store_university_letter(record, cur.lastrowid, "evidence")  # also prepares the email about the letter
            if err:
                return err
        else:
            db.execute("""UPDATE university_admission_letters SET status='Withdrawn', status_reason='Decision corrected'
                          WHERE application_id=? AND status='Active'""", (record["id"],))
        db.execute("UPDATE student_applications SET admission_status=?, admission_note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                   (decision, f"University reference {reference}, {when.isoformat()}", record["id"]))
        _record_history(record["id"], decision, f"University reference {reference}, {when.isoformat()}", "admission")
        audit_admin_action(db, "university_decision_recorded", f"Application {record['reference']}", decision,
                           {"university_reference": reference, "decision_date": when.isoformat()})
        add_notification(db, record["student_id"],
                         f"Congratulations! {record['university_name']} has offered you admission. Your admission letter is on your dashboard."
                         if accepted else f"{record['university_name']} did not offer a place this time. Your dashboard shows what you can do next.")
        if not accepted:
            _application_email(record["student_id"], "Africa ScholarBridge application update",
                               "There is a decision on your university application. Sign in to your dashboard for details.")
        return None
    if action == "prepare_document":
        if not can("manage_admissions"):
            abort(403)
        document_type = request.form.get("document_type", "auto")
        decision = _latest_decision(record["id"])
        template = _admission_template(record["university_id"])
        if record["verification_status"] != "Verified":
            return "Verify the applicant's information first (Document Verification → Personal information)."
        if document_type == "auto":
            # v14 "Issue Admission Letter": the official university letter when it is allowed, otherwise the
            # clearly labelled Admission Status Notice. The rule is never relaxed.
            allowed, _why = admission_docs.official_letter_allowed(template, decision)
            document_type = admission_docs.OFFICIAL_LETTER if allowed else admission_docs.STATUS_NOTICE
        if document_type not in admission_docs.DOCUMENT_TYPES:
            return "Choose the document type."
        if document_type == admission_docs.OFFICIAL_LETTER:
            allowed, why = admission_docs.official_letter_allowed(template, decision)
            if not allowed:
                return why
        if not record["university_name"]:
            return "The applicant has not selected a university."
        supersedes = request.form.get("supersedes_id", "")
        prior = db.execute("SELECT * FROM admission_documents WHERE id=? AND application_id=? AND status='Issued'",
                           (int(supersedes) if supersedes.isdigit() else 0, record["id"])).fetchone()
        if supersedes and not prior:
            return "Only an issued document can be corrected."
        if db.execute("SELECT 1 FROM admission_documents WHERE application_id=? AND status='Draft'", (record["id"],)).fetchone():
            return "A draft document is already waiting for review. Issue or reject it first."
        version = (db.execute("SELECT COALESCE(MAX(version),0) FROM admission_documents WHERE application_id=?",
                              (record["id"],)).fetchone()[0]) + 1
        content = _document_snapshot(record, decision, template, document_type)
        if prior:
            content["correction_note"] = (request.form.get("reason") or "").strip()[:500]
            if not content["correction_note"]:
                return "Enter the reason for the correction."
        cur = db.execute("""INSERT INTO admission_documents(application_id, university_id, template_id, decision_id, document_type, reference,
                            verification_code, version, supersedes_id, status, content_json, prepared_by_user_id)
                            VALUES(?,?,?,?,?,?,?,?,?, 'Draft', ?, ?)""",
                         (record["id"], record["university_id"], template["id"] if template else None, decision["id"] if decision else None,
                          document_type, admission_docs.new_reference(record["reference"], version), admission_docs.new_verification_code(),
                          version, prior["id"] if prior else None, json.dumps(content, ensure_ascii=False), user))
        _write_admission_pdf(cur.lastrowid)
        _doc_history(cur.lastrowid, "prepared", content.get("correction_note"))
        audit_admin_action(db, "admission_document_prepared", f"Application {record['reference']}", document_type,
                           {"document_id": cur.lastrowid, "version": version})
        return None
    doc_id = request.form.get("document_id", "")
    doc = db.execute("SELECT * FROM admission_documents WHERE id=? AND application_id=?",
                     (int(doc_id) if doc_id.isdigit() else 0, record["id"])).fetchone()
    if not doc:
        return "Document not found."
    if action in ("issue_document", "reject_document"):
        if not can("issue_admission_documents"):
            abort(403)
        if doc["status"] != "Draft":
            return "Only a draft document can be reviewed."
        if doc["prepared_by_user_id"] == user:
            return "Maker-checker control: the person who prepared a document cannot approve and issue it."
        if action == "reject_document":
            reason = (request.form.get("reason") or "").strip()[:500]
            if not reason:
                return "Enter the reason for rejecting the draft."
            db.execute("""UPDATE admission_documents SET status='Rejected', status_reason=?, status_changed_at=CURRENT_TIMESTAMP,
                          status_changed_by_user_id=? WHERE id=?""", (reason, user, doc["id"]))
            _doc_history(doc["id"], "rejected", reason)
            return None
        if request.form.get("reviewed") != "yes":
            return "Confirm that you reviewed the generated PDF and that its information is correct."
        if doc["document_type"] == admission_docs.OFFICIAL_LETTER:
            template = db.execute("SELECT * FROM university_document_templates WHERE id=?", (doc["template_id"],)).fetchone()
            allowed, why = admission_docs.official_letter_allowed(template, _latest_decision(record["id"]))
            if not allowed:
                return why
        content = json.loads(doc["content_json"])
        content["issue_date"] = _nairobi_today().isoformat()
        db.execute("""UPDATE admission_documents SET status='Issued', issued_by_user_id=?, issued_at=CURRENT_TIMESTAMP, content_json=?
                      WHERE id=? AND status='Draft'""", (user, json.dumps(content, ensure_ascii=False), doc["id"]))
        if doc["supersedes_id"]:
            db.execute("""UPDATE admission_documents SET status='Superseded', status_reason=?, status_changed_at=CURRENT_TIMESTAMP,
                          status_changed_by_user_id=? WHERE id=? AND status='Issued'""",
                       (f"Replaced by {doc['reference']}", user, doc["supersedes_id"]))
            _doc_history(doc["supersedes_id"], "superseded", f"Replaced by {doc['reference']}")
            _write_admission_pdf(doc["supersedes_id"])
        _write_admission_pdf(doc["id"])
        _doc_history(doc["id"], "issued")
        audit_admin_action(db, "admission_document_issued", f"Application {record['reference']}", doc["document_type"],
                           {"document_id": doc["id"], "reference": doc["reference"], "maker": doc["prepared_by_user_id"]})
        add_notification(db, record["student_id"], f"Your {doc['document_type'].lower()} is ready to download from My University Admission.")
        return None
    if action == "revoke_document":
        if not can("issue_admission_documents"):
            abort(403)
        reason = (request.form.get("reason") or "").strip()[:500]
        if doc["status"] != "Issued" or not reason:
            return "Only an issued document can be revoked, with a reason."
        db.execute("""UPDATE admission_documents SET status='Revoked', status_reason=?, status_changed_at=CURRENT_TIMESTAMP,
                      status_changed_by_user_id=? WHERE id=?""", (reason, user, doc["id"]))
        _write_admission_pdf(doc["id"])
        _doc_history(doc["id"], "revoked", reason)
        audit_admin_action(db, "admission_document_revoked", f"Application {record['reference']}", reason, {"document_id": doc["id"]})
        add_notification(db, record["student_id"], "An admission document issued to you has been withdrawn. Check My University Admission.")
        return None
    return "Unknown action."


@app.route("/admin/admission-documents/<int:document_id>.pdf")
@permission_required("view_applications")
def admin_admission_document_pdf(document_id):
    from flask import send_file
    doc = g.db.execute("SELECT * FROM admission_documents WHERE id=?", (document_id,)).fetchone()
    if not doc or not doc["pdf_stored_name"]:
        abort(404)
    response = send_file(os.path.join(ADMISSION_DOC_DIR, doc["pdf_stored_name"]), mimetype="application/pdf",
                         as_attachment=request.args.get("view") != "1", download_name=f"{doc['reference']}.pdf")
    response.headers["Cache-Control"] = "private, no-store"
    if request.args.get("view") == "1":
        _allow_same_site_preview(response, "application/pdf")
    return response


@app.route("/admin/admission-templates")
@permission_required("view_applications")
def admin_admission_templates():
    """Universities that have applicants or a template; any other university is found with the search box."""
    q = request.args.get("q", "").strip()[:120]
    extra, args = ("un.name LIKE ? ESCAPE '\\'", [_like(q)]) if q else (
        """(t.id IS NOT NULL OR un.id IN (SELECT university_id FROM student_applications
              WHERE university_id IS NOT NULL AND pathway IN ('international','both') AND status<>'Draft'))""", [])
    rows = g.db.execute(f"""SELECT un.id, un.name, un.country, t.authorization_status, t.updated_at,
                                  (SELECT COUNT(*) FROM student_applications a WHERE a.university_id=un.id
                                     AND a.pathway IN ('international','both') AND a.status<>'Draft') AS applicants
                           FROM universities un LEFT JOIN university_document_templates t ON t.university_id=un.id
                           WHERE un.is_active=1 AND {extra} ORDER BY applicants DESC, un.name LIMIT 100""", args).fetchall()
    return render_template("admin/admission_templates.html", rows=rows, q=q)


@app.route("/admin/admission-templates/<int:university_id>", methods=["GET", "POST"])
@permission_required("view_applications")
def admin_admission_template_edit(university_id):
    db = g.db
    university = db.execute("SELECT * FROM universities WHERE id=?", (university_id,)).fetchone()
    if not university:
        abort(404)
    template = _admission_template(university_id)
    if request.method == "POST":
        if not can("manage_admission_templates"):
            abort(403)
        f = request.form
        status = f.get("authorization_status", "Not authorized")
        if status not in ("Not authorized", "Authorized", "Withdrawn"):
            abort(400)
        logo, _o1, e1 = _store_private_file("logo", subdir=ADMISSION_TEMPLATE_DIR, images_only=True)
        signature, _o2, e2 = _store_private_file("signature", subdir=ADMISSION_TEMPLATE_DIR, images_only=True)
        ev, ev_name, e3 = _store_private_file("authorization_evidence", subdir=ADMISSION_EVIDENCE_DIR)
        error = e1 or e2 or e3
        auth_ref = (f.get("authorization_reference") or "").strip()[:160] or None
        auth_date = _valid_past_date(f.get("authorization_date")) if f.get("authorization_date") else None
        evidence = ev or (template["authorization_evidence_stored_name"] if template else None)
        if not error and status == "Authorized" and not (auth_ref and auth_date and evidence):
            error = ("To mark this university as authorized, record the written authorization reference, its date and "
                     "upload the authorization evidence (for example the signed agreement).")
        if (logo or signature) and status != "Authorized" and not error:
            error = "A university logo, signature or stamp can only be stored once the university's written authorization is recorded."
        if error:
            flash(error, "danger")
            return redirect(url_for("admin_admission_template_edit", university_id=university_id))
        values = dict(address=(f.get("address") or "").strip()[:500] or None, contact=(f.get("contact") or "").strip()[:300] or None,
                      letterhead=(f.get("letterhead") or "").strip()[:300] or None,
                      signatory_name=(f.get("signatory_name") or "").strip()[:160] or None,
                      signatory_title=(f.get("signatory_title") or "").strip()[:160] or None,
                      wording=(f.get("wording") or "").strip()[:3000] or None, authorization_status=status,
                      authorization_reference=auth_ref, authorization_date=auth_date.isoformat() if auth_date else None)
        if template:
            db.execute("""UPDATE university_document_templates SET address=?, contact=?, letterhead=?, signatory_name=?, signatory_title=?,
                          wording=?, authorization_status=?, authorization_reference=?, authorization_date=?,
                          logo_stored_name=COALESCE(?, logo_stored_name), signature_stored_name=COALESCE(?, signature_stored_name),
                          authorization_evidence_stored_name=COALESCE(?, authorization_evidence_stored_name),
                          authorization_evidence_original_name=COALESCE(?, authorization_evidence_original_name),
                          updated_by_user_id=?, updated_at=CURRENT_TIMESTAMP WHERE id=?""",
                       (*values.values(), logo, signature, ev, ev_name, session["user_id"], template["id"]))
        else:
            db.execute("""INSERT INTO university_document_templates(address, contact, letterhead, signatory_name, signatory_title, wording,
                          authorization_status, authorization_reference, authorization_date, logo_stored_name, signature_stored_name,
                          authorization_evidence_stored_name, authorization_evidence_original_name, updated_by_user_id, university_id)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (*values.values(), logo, signature, ev, ev_name, session["user_id"], university_id))
        audit_admin_action(db, "admission_template_saved", university["name"], f"Authorization: {status}",
                           {"authorization_reference": auth_ref})
        db.commit()
        flash("Template saved.", "success")
        return redirect(url_for("admin_admission_template_edit", university_id=university_id))
    return render_template("admin/admission_template_edit.html", university=university, template=template,
                           placeholders=admission_docs.PLACEHOLDERS, default_wording=admission_docs.DEFAULT_WORDING)


@app.route("/admin/admission-evidence/<kind>/<int:record_id>")
@permission_required("view_applications")
def admin_admission_evidence(kind, record_id):
    """Private download of university decision evidence and written authorization evidence."""
    from flask import send_file
    if kind == "decision":
        row = g.db.execute("SELECT evidence_stored_name AS s, evidence_original_name AS o FROM university_admission_decisions WHERE id=?",
                           (record_id,)).fetchone()
    elif kind == "submission":
        row = g.db.execute("SELECT evidence_stored_name AS s, evidence_original_name AS o FROM university_submissions WHERE id=?",
                           (record_id,)).fetchone()
    elif kind == "authorization":
        row = g.db.execute("""SELECT authorization_evidence_stored_name AS s, authorization_evidence_original_name AS o
                              FROM university_document_templates WHERE id=?""", (record_id,)).fetchone()
    else:
        abort(404)
    if not row or not row["s"]:
        abort(404)
    path = os.path.join(ADMISSION_EVIDENCE_DIR, os.path.basename(row["s"]))
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, as_attachment=True, download_name=row["o"] or "evidence")


@app.route("/verify-document")
def verify_document():
    """Public check of an admission document by its verification code (minimal details only)."""
    code = (request.args.get("code") or "").strip().upper()[:20]
    doc = None
    if code:
        doc = g.db.execute("""SELECT d.reference, d.document_type, d.status, d.issued_at, d.status_reason, d.version, d.content_json
                              FROM admission_documents d WHERE d.verification_code=? AND d.status IN ('Issued','Revoked','Superseded')""",
                           (code,)).fetchone()
    view = None
    if doc:
        content = json.loads(doc["content_json"])
        name = (content.get("student_name") or "").split()
        view = {"reference": doc["reference"], "document_type": doc["document_type"], "status": doc["status"],
                "issued": (doc["issued_at"] or "")[:10], "university": content.get("university"),
                "student": (name[0] + " " + name[-1][0] + ".") if len(name) > 1 else (name[0] if name else ""),
                "reason": doc["status_reason"] if doc["status"] != "Issued" else None, "version": doc["version"]}
    return render_template("verify_document.html", code=code, view=view)


@app.route("/my-admission")
@login_required
def my_admission():
    """My University Admission: the applicant's own admission status and issued documents only."""
    student = current_student()
    record = _admission_application(student["id"])
    if not record or not pathways.has_admission(record["pathway"]):
        return render_template("my_admission.html", record=None, documents=[], decision=None)
    data = _clean_application_payload(record["data_json"])
    documents = g.db.execute("""SELECT id, document_type, reference, status, issued_at, version, status_reason
                                FROM admission_documents WHERE application_id=? AND status IN ('Issued','Revoked','Superseded')
                                ORDER BY id DESC""", (record["id"],)).fetchall()
    drafts = g.db.execute("SELECT COUNT(*) FROM admission_documents WHERE application_id=? AND status='Draft'",
                          (record["id"],)).fetchone()[0]
    letters = _active_letters(record["id"])
    return render_template("my_admission.html", record=record, data=data, documents=documents, visa=_visa_view(record["id"]), visa_next_step=VISA_NEXT_STEP,
                           receipt=_receipt(letters[0]["id"]) if letters else None,
                           notifications=g.db.execute("SELECT * FROM notifications WHERE student_id=? ORDER BY id DESC LIMIT 5", (student["id"],)).fetchall(),
                           decision=_latest_decision(record["id"]), draft_pending=bool(drafts), letters=_active_letters(record["id"]),
                           offer=record["admission_status"] in pathways.ADMISSION_ACCEPTED)


@app.route("/my-admission/documents/<int:document_id>.pdf")
@login_required
def my_admission_document(document_id):
    from flask import send_file
    student = current_student()
    doc = g.db.execute("""SELECT d.* FROM admission_documents d JOIN student_applications a ON a.id=d.application_id
                          WHERE d.id=? AND a.student_id=? AND d.status='Issued'""", (document_id, student["id"])).fetchone()
    if not doc or not doc["pdf_stored_name"]:
        abort(404)
    return send_file(os.path.join(ADMISSION_DOC_DIR, doc["pdf_stored_name"]), mimetype="application/pdf",
                     as_attachment=True, download_name=f"{doc['reference']}.pdf")


@app.route("/admin/funding/disbursements")
@permission_required("manage_funding")
def admin_funding_disbursements():
    """Funding Disbursements: every applicant with allocated funds, what is awaiting payment and where it goes."""
    db = g.db
    rows = db.execute("""SELECT a.id, a.reference, s.full_name, a.funding_status, COALESCE(a.funding_currency,'KES') AS currency
                         FROM student_applications a JOIN students s ON s.id=a.student_id
                         WHERE EXISTS (SELECT 1 FROM funding_allocations f WHERE f.application_id=a.id AND f.status='Allocated')
                         ORDER BY a.submitted_at, a.id""").fetchall()
    items = []
    for r in rows:
        money = allocation_lib.application_money(db, r["id"])
        bank = _bank_row(r["id"])
        latest = db.execute("SELECT * FROM application_disbursements WHERE application_id=? ORDER BY id DESC LIMIT 1", (r["id"],)).fetchone()
        destination = None
        if bank:
            destination = f"{bank['disbursement_method'] or 'Bank Account'} — {bank['bank_name']} · {bank_security.masked(bank['account_last4'])}"
        items.append(dict(r, **money, awaiting=money["allocated"] - money["disbursed"] - money["pending"],
                          destination=destination, bank_status=bank["review_status"] if bank else "Not provided",
                          latest=latest))
    filter_ = request.args.get("show", "")
    if filter_ == "awaiting":
        items = [i for i in items if i["awaiting"] > 0 or i["pending"] > 0]
    recent = db.execute("""SELECT d.*, a.reference, s.full_name FROM application_disbursements d
                           JOIN student_applications a ON a.id=d.application_id JOIN students s ON s.id=a.student_id
                           ORDER BY d.id DESC LIMIT 40""").fetchall()
    bank_to_verify = db.execute("""SELECT COUNT(*) FROM student_bank_details b JOIN student_applications a
                                   ON a.id=b.student_application_id WHERE a.status <> 'Draft' AND b.review_status <> 'Verified'
                                   AND a.funding_status IN ('Approved','Disbursement Pending')""").fetchone()[0]
    return render_template("admin/funding_disbursements.html", items=items, recent=recent, show=filter_,
                           bank_to_verify=bank_to_verify)


@app.route("/admin/allocations")
@permission_required("manage_funding")
def admin_allocations():
    rows = g.db.execute("""SELECT f.*, p.name AS pool_name, a.reference, a.id AS application_id, s.full_name,
                                  (SELECT COALESCE(SUM(amount_cents),0) FROM application_disbursements d
                                   WHERE d.allocation_id=f.id AND d.status='Disbursed') AS disbursed_cents
                           FROM funding_allocations f JOIN funding_pools p ON p.id=f.pool_id
                           JOIN student_applications a ON a.id=f.application_id JOIN students s ON s.id=a.student_id
                           ORDER BY f.id DESC""").fetchall()
    return render_template("admin/allocations.html", rows=rows)


@app.route("/admin/disbursements")
@permission_required("manage_funding")
def admin_disbursements():
    db = g.db
    rows = db.execute("""SELECT d.*, a.reference, a.id AS application_id, s.full_name FROM application_disbursements d
                         JOIN student_applications a ON a.id=d.application_id JOIN students s ON s.id=a.student_id
                         ORDER BY d.id DESC""").fetchall()
    awaiting = db.execute("""SELECT a.id, a.reference, s.full_name, f.amount_cents, f.currency, b.review_status
                             FROM funding_allocations f JOIN student_applications a ON a.id=f.application_id
                             JOIN students s ON s.id=a.student_id
                             LEFT JOIN student_bank_details b ON b.student_application_id=a.id
                             WHERE f.status='Allocated' AND NOT EXISTS (
                                 SELECT 1 FROM application_disbursements d WHERE d.allocation_id=f.id AND d.status<>'Cancelled')
                             ORDER BY f.id""").fetchall()
    return render_template("admin/disbursements.html", rows=rows, awaiting=awaiting)


def _csv_cell(value):
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _csv_response(filename, header, rows):
    import csv
    import io
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_csv_cell(v) for v in row])
    audit_admin_action(g.db, "export_report", filename, "Report exported", {"rows": len(rows)})
    g.db.commit()
    return ("﻿" + buffer.getvalue(), 200, {
        "Content-Type": "text/csv; charset=utf-8",
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    })


@app.route("/admin/reports")
@permission_required("view_reports")
def admin_reports():
    db = g.db
    def grouped(sql):
        return db.execute(sql).fetchall()
    report = {
        "students": db.execute("SELECT COUNT(*) FROM students").fetchone()[0],
        "by_status": grouped("SELECT status AS label, COUNT(*) AS n FROM student_applications GROUP BY status ORDER BY n DESC"),
        "by_pathway": grouped("""SELECT CASE pathway WHEN 'international' THEN 'University Admission' WHEN 'funding' THEN 'Education Funding'
                                 ELSE 'Admission + Funding' END AS label, COUNT(*) AS n FROM student_applications GROUP BY pathway ORDER BY n DESC"""),
        "by_admission": grouped("SELECT admission_status AS label, COUNT(*) AS n FROM student_applications WHERE admission_status IS NOT NULL GROUP BY admission_status ORDER BY n DESC"),
        "by_funding": grouped("SELECT funding_status AS label, COUNT(*) AS n FROM student_applications WHERE funding_status IS NOT NULL GROUP BY funding_status ORDER BY n DESC"),
        "by_country": grouped("""SELECT COALESCE(u.country,'Not selected') AS label, COUNT(*) AS n FROM student_applications a
                                 LEFT JOIN universities u ON u.id=a.university_id GROUP BY label ORDER BY n DESC"""),
        "by_category": grouped("""SELECT COALESCE(NULLIF(json_extract(data_json,'$."Type of Financial Assistance Requested"'),''),'Not specified') AS label,
                                  COUNT(*) AS n FROM student_applications GROUP BY label ORDER BY n DESC"""),
        "by_level": grouped("""SELECT COALESCE(NULLIF(json_extract(data_json,'$."Intended Study Level"'),''),'Not specified') AS label,
                               COUNT(*) AS n FROM student_applications GROUP BY label ORDER BY n DESC"""),
        "bank": grouped("""SELECT b.review_status AS label, COUNT(*) AS n FROM student_bank_details b
                           WHERE b.student_application_id IS NOT NULL GROUP BY b.review_status"""),
        "allocated": grouped("SELECT currency AS label, SUM(amount_cents) AS n FROM funding_allocations WHERE status='Allocated' GROUP BY currency"),
        "disbursed": grouped("SELECT currency AS label, SUM(amount_cents) AS n FROM application_disbursements WHERE status='Disbursed' GROUP BY currency"),
        "pending": grouped("SELECT currency AS label, COUNT(*) AS c, SUM(amount_cents) AS n FROM application_disbursements WHERE status='Disbursement Pending' GROUP BY currency"),
        "received": grouped("SELECT currency AS label, SUM(amount_cents) AS n FROM provider_contributions WHERE status='Received' GROUP BY currency"),
        "pledged": grouped("SELECT currency AS label, SUM(amount_cents) AS n FROM provider_contributions WHERE status='Pledged' GROUP BY currency"),
    }
    return render_template("admin/reports.html", report=report)


@app.route("/admin/reports/<name>.csv")
@permission_required("export_reports")
def admin_report_export(name):
    db = g.db
    if name == "applications":
        rows = db.execute("""SELECT a.reference, CASE a.pathway WHEN 'international' THEN 'University Admission' WHEN 'funding' THEN 'Education Funding' ELSE 'Admission + Funding' END,
                                    a.admission_status, a.funding_status, s.full_name, s.country, u.name, u.country, a.status, a.submitted_at,
                                    json_extract(a.data_json,'$."Type of Financial Assistance Requested"'),
                                    json_extract(a.data_json,'$."Intended Study Level"'), b.review_status
                             FROM student_applications a JOIN students s ON s.id=a.student_id
                             LEFT JOIN universities u ON u.id=a.university_id
                             LEFT JOIN student_bank_details b ON b.student_application_id=a.id ORDER BY a.id""").fetchall()
        header = ["Reference", "Application type", "Admission status", "Funding status", "Student", "Residence",
                  "University", "University country", "Status", "Submitted",
                  "Funding category", "Study level", "Bank verification"]
    elif name == "disbursements":
        rows = db.execute("""SELECT a.reference, s.full_name, d.amount_cents/100.0, d.currency, d.status,
                                    d.disbursement_date, d.transaction_reference, '•••• ' || COALESCE(b.account_last4,'')
                             FROM application_disbursements d JOIN student_applications a ON a.id=d.application_id
                             JOIN students s ON s.id=a.student_id
                             LEFT JOIN student_bank_details b ON b.student_application_id=a.id ORDER BY d.id""").fetchall()
        header = ["Reference", "Student", "Amount", "Currency", "Status", "Date", "Transaction reference", "Account (masked)"]
    elif name == "allocations":
        rows = db.execute("""SELECT a.reference, s.full_name, p.name, f.amount_cents/100.0, f.currency, f.status, f.created_at
                             FROM funding_allocations f JOIN student_applications a ON a.id=f.application_id
                             JOIN students s ON s.id=a.student_id JOIN funding_pools p ON p.id=f.pool_id ORDER BY f.id""").fetchall()
        header = ["Reference", "Student", "Pool", "Amount", "Currency", "Status", "Created"]
    elif name == "contributions":
        rows = db.execute("""SELECT o.name, c.amount_cents/100.0, c.currency, c.status, c.received_date, p.name,
                                    c.agreement_reference, c.receipt_reference
                             FROM provider_contributions c JOIN organizations o ON o.id=c.organization_id
                             LEFT JOIN funding_pools p ON p.id=c.pool_id ORDER BY c.id""").fetchall()
        header = ["Provider", "Amount", "Currency", "Status", "Received date", "Pool", "Agreement ref", "Receipt ref"]
    elif name == "students":
        rows = db.execute("""SELECT s.full_name, s.country, s.created_at, a.reference, a.status FROM students s
                             LEFT JOIN student_applications a ON a.student_id=s.id ORDER BY s.id""").fetchall()
        header = ["Student", "Country", "Registered", "Application", "Status"]
    else:
        abort(404)
    return _csv_response(f"scholarbridge-{name}-{_nairobi_today().isoformat()}.csv", header, [tuple(r) for r in rows])


@app.route("/admin/audit-logs")
@permission_required("view_audit_logs")
def admin_audit_logs():
    db = g.db
    entries = []
    for r in db.execute("SELECT created_at, admin_email AS actor, action, target_label AS target, reason AS detail FROM admin_audit_log ORDER BY id DESC LIMIT 300"):
        entries.append(dict(r, source="Administration"))
    for r in db.execute("""SELECT l.created_at, u.email AS actor, l.action, a.reference AS target, l.details AS detail
                           FROM application_audit_log l LEFT JOIN users u ON u.id=l.actor_user_id
                           LEFT JOIN student_applications a ON a.id=l.application_id ORDER BY l.id DESC LIMIT 300"""):
        entries.append(dict(r, source="Applications"))
    for r in db.execute("""SELECT b.created_at, COALESCE(u.email, b.actor_role) AS actor, b.action, a.reference AS target, b.details AS detail
                           FROM bank_detail_audit b LEFT JOIN users u ON u.id=b.actor_user_id
                           LEFT JOIN student_applications a ON a.id=b.student_application_id ORDER BY b.id DESC LIMIT 300"""):
        entries.append(dict(r, source="Bank details"))
    for r in db.execute("""SELECT h.created_at, u.email AS actor, 'disbursement_' || h.action AS action,
                                  'Disbursement #' || h.disbursement_id AS target, h.reason AS detail
                           FROM disbursement_history h LEFT JOIN users u ON u.id=h.actor_user_id ORDER BY h.id DESC LIMIT 300"""):
        entries.append(dict(r, source="Disbursements"))
    source = request.args.get("source", "")
    if source:
        entries = [e for e in entries if e["source"] == source]
    entries.sort(key=lambda e: e["created_at"] or "", reverse=True)
    return render_template("admin/audit_logs.html", entries=entries[:500], source=source)


STAFF_PASSWORD_MIN = 12


def _add_staff(db):
    """A Super Admin adds a staff account. The new person changes the first password under My Account."""
    email = (request.form.get("email") or "").strip().lower()
    name = " ".join((request.form.get("full_name") or "").split())
    role, password = request.form.get("admin_role", ""), request.form.get("password") or ""
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254 or not 2 <= len(name) <= 120 or role not in permissions.ADMIN_ROLES:
        flash("Enter the person's name, email address and role.", "danger")
    elif len(password) < STAFF_PASSWORD_MIN:
        flash(f"The first password must have at least {STAFF_PASSWORD_MIN} characters.", "danger")
    elif db.execute("SELECT 1 FROM users WHERE lower(email)=? AND role='admin'", (email,)).fetchone():
        flash("A staff account with this email already exists.", "danger")
    else:
        try:
            user_id = db.execute("INSERT INTO users (email, password_hash, role) VALUES (?, ?, 'admin')",
                                 (email, generate_password_hash(password))).lastrowid
        except sqlite3.IntegrityError:
            db.rollback()
            flash("This email address cannot be used for a staff account.", "danger")
            return redirect(url_for("admin_team"))
        db.execute("INSERT INTO admins (user_id, full_name, admin_role) VALUES (?, ?, ?)", (user_id, name, role))
        audit_admin_action(db, "staff_account_added", email, f"Added as {role}")
        db.commit()
        flash(f"{name} can now log in as {role}. Give them the first password privately.", "success")
    return redirect(url_for("admin_team"))


@app.route("/admin/my-account", methods=["GET", "POST"])
@admin_required
def admin_my_account():
    """Every staff member can change their own password. Other devices are signed out.
    v27.7: and their own sign-in email, after the new mailbox confirms it."""
    user = current_user()
    if request.method == "POST" and request.form.get("action") in ("change_email", "cancel_email_change"):
        _staff_email_change(user)
        return redirect(url_for("admin_my_account"))
    if request.method == "POST":
        new = request.form.get("new_password") or ""
        if not check_password_hash(user["password_hash"], request.form.get("current_password") or ""):
            flash("Your current password is incorrect.", "danger")
        elif len(new) < STAFF_PASSWORD_MIN or new.lower() == user["email"].lower():
            flash(f"Use a password of at least {STAFF_PASSWORD_MIN} characters that is not your email address.", "danger")
        elif new != (request.form.get("confirm_password") or ""):
            flash("The new passwords do not match.", "danger")
        else:
            hashed = generate_password_hash(new)
            g.db.execute("UPDATE users SET password_hash=? WHERE id=?", (hashed, user["id"]))
            audit_admin_action(g.db, "staff_password_changed", user["email"], "Changed own password")
            g.db.commit()
            session["pw"] = _password_fingerprint(hashed)
            flash("Your password has been changed.", "success")
        return redirect(url_for("admin_my_account"))
    return render_template("admin/my_account.html", account=user, minimum=STAFF_PASSWORD_MIN, two_step=admin_mfa.is_on(g.db, user["id"]),
                           email_change=admin_email_change.pending(g.db, user["id"]), link_minutes=admin_email_change.LINK_MINUTES)


def _verification_link(path):
    """Links in emails always point to the official address over HTTPS in production, never to the request's host."""
    if not _production():
        return request.host_url.rstrip("/") + path
    base = seo.site_url()
    return ("https://" + base.split("://", 1)[1] if base.startswith("http://") else base) + path


def _staff_email_change(user):
    """v27.7: request (or cancel) a change of the signed-in staff member's own sign-in email."""
    db = g.db
    if request.form.get("action") == "cancel_email_change":
        admin_email_change.cancel(db, user["id"])
        audit_admin_action(db, "staff_email_change_cancelled", user["email"], "Cancelled a pending sign-in email change")
        db.commit()
        flash("The pending email change was cancelled. The old link no longer works.", "info")
        return
    # Wrong passwords here count for this staff account only, never for everyone on the same network address.
    bucket, now = f"email-change:{user['id']}", time.time()
    if db.execute("SELECT COUNT(*) FROM login_rate_limit_attempts WHERE bucket_key=? AND attempted_at>=?",
                  (bucket, now - _LOGIN_WINDOW_SECONDS)).fetchone()[0] >= _LOGIN_ACCOUNT_LIMIT:
        flash("Too many attempts. Please wait 15 minutes and try again.", "warning")
        return
    if not check_password_hash(user["password_hash"], request.form.get("current_password") or ""):
        db.execute("INSERT INTO login_rate_limit_attempts (bucket_key, attempted_at) VALUES (?, ?)", (bucket, now))
        db.commit()
        flash("Your current password is incorrect. Your email address was not changed.", "danger")
        return
    new_email = admin_email_change.normalize(request.form.get("new_email"))
    problem = admin_email_change.email_problem(new_email)
    if problem:
        flash(problem + " Your email address was not changed.", "danger")
        return
    if new_email == (user["email"] or "").lower():
        flash("That is already your sign-in email.", "info")
        return
    if admin_email_change.recent_requests(db, user["id"]) >= admin_email_change.REQUESTS_PER_HOUR:
        flash("You asked for several confirmation links in the last hour. Please wait before asking again.", "warning")
        return
    if admin_email_change.address_taken(db, new_email, user["id"]):  # deliberately says no more than this
        flash("That email address cannot be used for this account. Choose another one.", "danger")
        return
    token = admin_email_change.create(db, user["id"], new_email)
    link = _verification_link(url_for("admin_verify_email_change", token=token))
    sent, error = email_lib.send_email(
        new_email, "Confirm your new Africa ScholarBridge staff email",
        "Someone signed in as an Africa ScholarBridge staff member asked to use this address to sign in.\n\n"
        f"To confirm, open this link within {admin_email_change.LINK_MINUTES} minutes and press Confirm:\n\n{link}\n\n"
        "Until you confirm, the old sign-in email keeps working. If you did not ask for this, ignore this message "
        "and tell the site's administrator.")
    if not sent:
        admin_email_change.cancel(db, user["id"])
        db.commit()
        flash("The confirmation email could not be sent (" + email_lib.ERRORS.get(error, "unknown problem").rstrip(".")
              + "). Your email address was not changed.", "danger")
        return
    audit_admin_action(db, "staff_email_change_requested", user["email"], f"Confirmation link sent to {new_email}")
    db.commit()
    flash(f"A confirmation link was sent to {new_email}. It works once, for {admin_email_change.LINK_MINUTES} minutes. "
          "Your sign-in email changes only after you confirm.", "success")


@app.route("/staff-email-change/<token>", methods=["GET", "POST"])  # outside /admin/: it opens without a staff session
def admin_verify_email_change(token):
    """v27.7: the link from the confirmation email. Opening it changes nothing (mail scanners open links too);
    pressing Confirm does."""
    db = g.db
    entry = admin_email_change.find(db, token)
    if request.method == "GET":
        if entry is None:
            return render_template("admin/email_change_confirm.html", entry=None), 410
        return render_template("admin/email_change_confirm.html", entry=entry)
    done, reason = admin_email_change.use(db, token)
    if done is None:
        db.commit()  # a link that reached this point is used up either way
        if reason == "taken":
            flash("That email address is now used by another account, so it was not changed. Ask for a new link with another address.", "danger")
        else:
            flash("This confirmation link is invalid, has expired or was already used. Ask for a new one on My Account.", "danger")
        return redirect(url_for("admin_my_account") if current_admin() else url_for("admin_login"))
    db.execute("""INSERT INTO admin_audit_log (admin_user_id, admin_email, action, target_label, reason, details)
                  VALUES (?, ?, 'staff_email_changed', ?, ?, ?)""",
               (done["user_id"], done["new_email"], done["new_email"], f"Sign-in email changed from {done['old_email']} to {done['new_email']}",
                json.dumps({"confirmed_from_new_mailbox": True})))
    db.commit()
    email_lib.send_email(done["old_email"], "Your Africa ScholarBridge staff email was changed",  # best effort: tells the old mailbox
                         f"The sign-in email of your Africa ScholarBridge staff account is now {done['new_email']}.\n\n"
                         "If you did not do this, contact the site's administrator at once.")
    flash(f"Your sign-in email is now {done['new_email']}. Use it the next time you sign in.", "success")
    return redirect(url_for("admin_my_account") if current_admin() else url_for("admin_login"))


# ---- support requests from the Contact and Scam Alerts pages (v25) ------------------------------------
SUPPORT_STATUSES = ("New", "In progress", "Closed")


@app.route("/admin/support", methods=["GET", "POST"])
@permission_required("message_students")
def admin_support():
    db = g.db
    kind = "scam" if request.values.get("kind") == "scam" else "contact"
    table = "scam_reports" if kind == "scam" else "contact_messages"
    if request.method == "POST":
        raw, status = request.form.get("id", ""), request.form.get("status")
        if status not in SUPPORT_STATUSES or not raw.isdigit():
            abort(400)
        note = (request.form.get("staff_note") or "").strip()[:1000] or None
        if db.execute(f"UPDATE {table} SET status=?, staff_note=?, handled_by=?, handled_at=CURRENT_TIMESTAMP WHERE id=?",
                      (status, note, _current_admin_identity()[1], int(raw))).rowcount != 1:
            abort(404)
        audit_admin_action(db, "support_request_updated", f"{kind} {raw}", status)
        db.commit()
        flash("Support request updated.", "success")
        return redirect(url_for("admin_support", kind=kind, show=request.form.get("show") or None))
    show = request.args.get("show") if request.args.get("show") in SUPPORT_STATUSES + ("all",) else ""
    rows = [dict(x) for x in db.execute(f"SELECT * FROM {table} ORDER BY id DESC LIMIT 500")]
    for x in rows:
        x["state"] = x["status"] if x["status"] in SUPPORT_STATUSES else "New"
        if kind == "scam":
            x.update(name=x["reporter_name"], email=x["reporter_email"], subject=x["opportunity_name"], message=x["description"], category="Scam report")
    waiting = {k: _support_waiting(db, k) for k in ("contact", "scam")}
    rows = [x for x in rows if show == "all" or (x["state"] == show if show else x["state"] != "Closed")]
    return render_template("admin/support.html", rows=rows, kind=kind, show=show, statuses=SUPPORT_STATUSES, waiting=waiting)


def _support_waiting(db, kind):
    table = "scam_reports" if kind == "scam" else "contact_messages"
    return db.execute(f"SELECT COUNT(*) FROM {table} WHERE COALESCE(status,'New') NOT IN ('In progress','Closed')").fetchone()[0]


@app.route("/admin/team", methods=["GET", "POST"])
@permission_required("manage_team")
def admin_team():
    db = g.db
    if request.method == "POST":
        if request.form.get("action") == "add":
            return _add_staff(db)
        admin_id = request.form.get("admin_id", "")
        role = request.form.get("admin_role", "")
        target = db.execute("SELECT a.*, u.email FROM admins a JOIN users u ON u.id=a.user_id WHERE a.id=?",
                            (int(admin_id) if admin_id.isdigit() else 0,)).fetchone()
        if not target or role not in permissions.ADMIN_ROLES:
            abort(400)
        if request.form.get("action") == "reset_two_step":
            if target["user_id"] == session["user_id"]:
                flash("Change your own two-step login under My account.", "warning")
            elif admin_mfa.switch_off(db, target["user_id"]):
                audit_admin_action(db, "two_step_login_reset", target["email"], "Reset by a Super Admin, for example after a lost phone")
                db.commit()
                flash("Two-step login is reset. The person sets it up again after the next login.", "success")
            return redirect(url_for("admin_team"))
        active = request.form.get("access") in (None, "", "on")
        last_super = target["admin_role"] == "Super Admin" and db.execute(
            "SELECT COUNT(*) FROM admins WHERE admin_role='Super Admin' AND COALESCE(is_active,1)=1 AND id<>?", (target["id"],)).fetchone()[0] == 0
        if last_super and (role != "Super Admin" or not active):
            flash("At least one Super Admin must remain.", "danger")
        elif target["user_id"] == session["user_id"] and not active:
            flash("You cannot switch off your own access.", "danger")
        elif request.form.get("access"):
            db.execute("UPDATE admins SET is_active=? WHERE id=?", (1 if active else 0, target["id"]))
            audit_admin_action(db, "change_staff_access", target["email"], "Access switched on" if active else "Access switched off")
            db.commit()
            flash("Staff access updated.", "success")
        else:
            db.execute("UPDATE admins SET admin_role=? WHERE id=?", (role, target["id"]))
            audit_admin_action(db, "change_staff_role", target["email"], f"Role changed to {role}",
                               {"previous": target["admin_role"], "new": role})
            db.commit()
            flash("Staff role updated.", "success")
        return redirect(url_for("admin_team"))
    staff = db.execute("""SELECT a.id, a.user_id, a.full_name, a.admin_role, COALESCE(a.is_active,1) AS is_active, u.email, a.created_at,
                                  EXISTS(SELECT 1 FROM admin_mfa m WHERE m.user_id=a.user_id AND m.confirmed_at IS NOT NULL) AS two_step FROM admins a JOIN users u ON u.id=a.user_id ORDER BY a.id""").fetchall()
    return render_template("admin/team.html", staff=staff, roles=permissions.ADMIN_ROLES,
                           matrix=permissions.PERMISSIONS)


BROADCAST_AUDIENCES = {
    "all": ("All students", "SELECT id FROM students"),
    "no_application": ("Students who have not started an application",
                       "SELECT id FROM students WHERE id NOT IN (SELECT student_id FROM student_applications)"),
    "drafts": ("Students with an application awaiting completion",
               "SELECT student_id FROM student_applications WHERE status='Draft'"),
    "submitted": ("Students with a submitted application",
                  "SELECT student_id FROM student_applications WHERE status NOT IN ('Draft','Withdrawn')"),
    "admission": ("University placement applicants (submitted)",
                  "SELECT student_id FROM student_applications WHERE pathway IN ('international','both') AND status NOT IN ('Draft','Withdrawn')"),
    "funding": ("Education funding applicants (submitted)",
                "SELECT student_id FROM student_applications WHERE pathway IN ('funding','both') AND status NOT IN ('Draft','Withdrawn')"),
}


@app.route("/admin/send-notification", methods=["GET", "POST"])
@permission_required("manage_accounts")
def admin_send_notification():
    """Send one message to the notification page of a group of students, or of one student."""
    db = g.db
    audience, message, email = "", "", ""
    if request.method == "POST":
        audience = request.form.get("audience", "")
        message = " ".join((request.form.get("message") or "").split())
        email = (request.form.get("student_email") or "").strip().lower()
        label, ids, error = "", [], None
        if not 5 <= len(message) <= 500:
            error = "Write a message of 5 to 500 characters."
        elif audience == "one":
            row = db.execute("""SELECT s.id FROM students s JOIN users u ON u.id=s.user_id
                                WHERE lower(u.email)=? AND u.role='student'""", (email,)).fetchone()
            label, ids = "One student", [row["id"]] if row else []
            error = None if row else "No student account uses that email address."
        elif audience in BROADCAST_AUDIENCES:
            label, sql = BROADCAST_AUDIENCES[audience]
            ids = [r[0] for r in db.execute(sql).fetchall()]
            error = None if ids else "There are no students in that group at the moment."
        else:
            error = "Choose who should receive the message."
        if not error and db.execute("""SELECT 1 FROM admin_broadcasts WHERE message=? AND audience=?
                                       AND created_at > datetime('now','-2 minutes')""", (message, label)).fetchone() and audience != "one":
            error = "This message was already sent to that group a moment ago."
        if error:
            flash(error, "warning")
        else:
            db.executemany("INSERT INTO notifications (student_id, message) VALUES (?, ?)", [(i, message) for i in ids])
            db.execute("INSERT INTO admin_broadcasts(audience, message, recipients, created_by_user_id) VALUES(?,?,?,?)",
                       (label, message, len(ids), session["user_id"]))
            audit_admin_action(db, "notification_sent", label, "Notification sent to students", {"recipients": len(ids)})
            db.commit()
            flash(f"Notification sent to {len(ids)} student{'s' if len(ids) != 1 else ''}.", "success")
            return redirect(url_for("admin_send_notification"))
    counts = {key: db.execute(f"SELECT COUNT(*) FROM ({sql})").fetchone()[0] for key, (_l, sql) in BROADCAST_AUDIENCES.items()}
    history = db.execute("""SELECT b.*, a.full_name AS sender FROM admin_broadcasts b LEFT JOIN admins a ON a.user_id=b.created_by_user_id
                            ORDER BY b.id DESC LIMIT 20""").fetchall()
    return render_template("admin/send_notification.html", audiences=BROADCAST_AUDIENCES, counts=counts, history=history,
                           chosen=audience, message=message, email=email)


@app.route("/admin/notifications/mark-read", methods=["POST"])
@admin_required
def admin_notifications_mark_read():
    # v27.2: only the ones this person could see, so nobody clears the notifications of another role.
    g.db.executemany("UPDATE admin_notifications SET is_read=1 WHERE id=?", [(r["id"],) for r in _visible_notifications()])
    g.db.commit()
    return redirect(url_for("admin_dashboard"))


@app.errorhandler(404)
def not_found(e):
    return _render_error(404, "Page not found.")

@app.errorhandler(403)
def forbidden(e):
    return _render_error(403, "You don't have permission to view this page.")

@app.errorhandler(413)
def request_too_large(e):
    return _render_error(413, "The upload is too large. Each application document must be no larger than 8 MB.")

@app.errorhandler(500)
def server_error(e):
    g.error_reference = secrets.token_hex(4).upper()
    app.logger.error("Error reference %s: %s %s", g.error_reference, request.method, request.url_rule or "unknown address")  # the rule, not the address: a reset link is a secret
    return _render_error(500, "Something went wrong on our side.")


def _check_start_up():
    """Production starts only with its secrets; anything else that could lose data is written to the log."""
    if os.environ.get("APP_ENV", os.environ.get("FLASK_ENV", "")).lower() != "production":
        return
    bank_security._load_key()  # stops here with a clear message when the bank-data key is missing
    for name, path in (("DATABASE_PATH", DB_PATH), ("UPLOAD_ROOT", UPLOAD_ROOT)):
        if os.path.abspath(path).startswith(PROJECT_DIR + os.sep):
            app.logger.warning("%s is inside the code folder: a redeploy would delete it. Set it to the persistent disk.", name)
    if not email_lib.is_configured():
        app.logger.warning("Email is not set up (MAIL_*): nobody receives password reset links.")


_check_start_up()

init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    debug = os.environ.get("FLASK_DEBUG", "1") == "1"
    app.run(debug=debug, port=port)
