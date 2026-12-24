"""v27.7: a staff member changes their own sign-in email, only after the new mailbox confirms it.

Only users.email changes. The account id, role, password hash, two-step login and sessions are left alone.
The link carries a random 256-bit token; only its SHA-256 digest is stored. A link works once, for 30 minutes,
and a newer request replaces an older one.
"""
import hashlib
import re
import secrets
import time

LINK_MINUTES = 30
REQUESTS_PER_HOUR = 3
EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS admin_email_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    new_email TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    requested_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used_at REAL,
    cancelled_at REAL
)"""


def migrate(cur):
    """Adds one table and one index. Nothing existing is changed; safe to run on every start."""
    cur.execute(SCHEMA)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_admin_email_changes_user ON admin_email_changes(user_id, requested_at)")


def digest(token):
    return hashlib.sha256((token or "").encode("utf-8")).hexdigest()


def normalize(email):
    return (email or "").strip().lower()


def email_problem(email):
    """None when the address can be used as a sign-in email, otherwise a short reason."""
    if not email or len(email) > 254 or not EMAIL_RE.match(email) or ".." in email:
        return "Enter a valid email address, for example name@example.com."
    return None


def address_taken(db, email, user_id):
    """True when any other account (staff or student) already uses this address."""
    return db.execute("SELECT 1 FROM users WHERE lower(email)=? AND id<>?", (email, user_id)).fetchone() is not None


def recent_requests(db, user_id, now=None):
    now = now or time.time()
    return db.execute("SELECT COUNT(*) FROM admin_email_changes WHERE user_id=? AND requested_at>?", (user_id, now - 3600)).fetchone()[0]


def pending(db, user_id, now=None):
    """The open request of this user, or None."""
    return db.execute("""SELECT * FROM admin_email_changes WHERE user_id=? AND used_at IS NULL AND cancelled_at IS NULL
                         AND expires_at>? ORDER BY id DESC LIMIT 1""", (user_id, now or time.time())).fetchone()


def cancel(db, user_id, now=None):
    db.execute("UPDATE admin_email_changes SET cancelled_at=? WHERE user_id=? AND used_at IS NULL AND cancelled_at IS NULL",
               (now or time.time(), user_id))


def create(db, user_id, new_email, now=None):
    """Replace any open request with a new one. Returns the token, which is never stored."""
    now = now or time.time()
    cancel(db, user_id, now)
    token = secrets.token_urlsafe(32)
    db.execute("""INSERT INTO admin_email_changes (user_id, new_email, token_hash, requested_at, expires_at)
                  VALUES (?, ?, ?, ?, ?)""", (user_id, new_email, digest(token), now, now + LINK_MINUTES * 60))
    return token


def find(db, token, now=None):
    """The open request for this link, or None when it is unknown, expired, used or replaced. Does not use it up."""
    if not token or len(token) > 200:
        return None
    return db.execute("""SELECT c.*, u.email AS old_email FROM admin_email_changes c JOIN users u ON u.id=c.user_id
                         WHERE c.token_hash=? AND c.used_at IS NULL AND c.cancelled_at IS NULL AND c.expires_at>?
                         AND u.role='admin'""", (digest(token), now or time.time())).fetchone()


def use(db, token, now=None):
    """Use the link up and change the sign-in email, in the caller's transaction.

    Returns (request row, None) on success, or (None, reason) with reason "invalid" or "taken"."""
    now = now or time.time()
    entry = find(db, token, now)
    if entry is None:
        return None, "invalid"
    # Using the link up first makes a second, simultaneous click fail here.
    if db.execute("UPDATE admin_email_changes SET used_at=? WHERE id=? AND used_at IS NULL AND cancelled_at IS NULL AND expires_at>?",
                  (now, entry["id"], now)).rowcount != 1:
        return None, "invalid"
    if address_taken(db, entry["new_email"], entry["user_id"]):
        return None, "taken"
    if db.execute("UPDATE users SET email=? WHERE id=? AND role='admin'", (entry["new_email"], entry["user_id"])).rowcount != 1:
        return None, "invalid"
    cancel(db, entry["user_id"], now)  # any other open request of this account
    return entry, None
