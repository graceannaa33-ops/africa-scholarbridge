"""Two-step login for staff (v27): a six-digit code from an authenticator app (TOTP, RFC 6238) after the password.

* Works with Google Authenticator, Microsoft Authenticator, Authy, 1Password and similar apps.
* The secret is stored encrypted with the bank-data key. Recovery codes are stored as hashes and work once.
* A code works once, so one that was read over somebody's shoulder cannot be used again.

Lost phone and recovery codes: a Super Admin switches it off for the person under Staff and Roles, or, on the server:
    python admin_mfa.py reset name@example.org
"""
import base64
import hashlib
import hmac
import json
import secrets
import struct
import sys
import time
from urllib.parse import quote

import bank_security

ISSUER, DIGITS, PERIOD = "Africa ScholarBridge", 6, 30
RECOVERY_CODES = 10

SCHEMA = """CREATE TABLE IF NOT EXISTS admin_mfa (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    secret TEXT NOT NULL, confirmed_at TEXT, last_step INTEGER NOT NULL DEFAULT 0,
    recovery_json TEXT NOT NULL DEFAULT '[]', created_at TEXT DEFAULT CURRENT_TIMESTAMP)"""


def migrate(cur):
    cur.execute(SCHEMA)


def code_at(secret, step):
    """The six digits for one 30-second step (RFC 4226 section 5.3)."""
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    start = digest[-1] & 15
    return str((struct.unpack(">I", digest[start:start + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS).zfill(DIGITS)


def row(db, user_id):
    return db.execute("SELECT * FROM admin_mfa WHERE user_id=?", (user_id,)).fetchone()


def is_on(db, user_id):
    return db.execute("SELECT 1 FROM admin_mfa WHERE user_id=? AND confirmed_at IS NOT NULL", (user_id,)).fetchone() is not None


def _secret(entry):
    return bank_security.decrypt_account_number(entry["secret"])


def begin(db, user_id):
    """A new secret that does nothing until it is confirmed with a code. Opening the page again shows the same one."""
    entry = row(db, user_id)
    if entry is None:
        secret = base64.b32encode(secrets.token_bytes(20)).decode()
        db.execute("INSERT INTO admin_mfa(user_id, secret) VALUES(?,?)", (user_id, bank_security.encrypt_account_number(secret)))
        return secret
    return None if entry["confirmed_at"] else _secret(entry)


def _hash(code):
    return hashlib.sha256(("asb-recovery|" + code.replace("-", "").replace(" ", "").lower()).encode()).hexdigest()


def new_recovery_codes(db, user_id):
    """Ten codes of 50 random bits each. They are shown once; only their hashes are kept."""
    alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
    codes = ["-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(2)) for _ in range(RECOVERY_CODES)]
    db.execute("UPDATE admin_mfa SET recovery_json=? WHERE user_id=?", (json.dumps([_hash(c) for c in codes]), user_id))
    return codes


def check(db, user_id, text, now=None, confirm=False):
    """"app", "recovery" or None. The clock of the phone may be 30 seconds off in either direction."""
    entry = row(db, user_id)
    if entry is None or bool(entry["confirmed_at"]) == confirm:
        return None
    text = "".join((text or "").split())
    if text.isascii() and text.isdigit() and len(text) == DIGITS:
        secret, step = _secret(entry), int((now if now is not None else time.time()) // PERIOD)
        for candidate in (step, step - 1, step + 1):
            if hmac.compare_digest(code_at(secret, candidate), text):
                used = db.execute("UPDATE admin_mfa SET last_step=?, confirmed_at=COALESCE(confirmed_at, CURRENT_TIMESTAMP) WHERE user_id=? AND last_step<?",
                                  (candidate, user_id, candidate)).rowcount
                return "app" if used == 1 else None
        return None
    if confirm:
        return None
    left, wanted = json.loads(entry["recovery_json"]), _hash(text)
    if wanted in left:
        changed = db.execute("UPDATE admin_mfa SET recovery_json=? WHERE user_id=? AND recovery_json=?",
                             (json.dumps([c for c in left if c != wanted]), user_id, entry["recovery_json"])).rowcount
        return "recovery" if changed == 1 else None
    return None


def recovery_left(db, user_id):
    entry = row(db, user_id)
    return len(json.loads(entry["recovery_json"])) if entry else 0


def switch_off(db, user_id):
    return db.execute("DELETE FROM admin_mfa WHERE user_id=?", (user_id,)).rowcount == 1


def app_link(secret, email):
    return f"otpauth://totp/{quote(ISSUER)}:{quote(email)}?secret={secret}&issuer={quote(ISSUER)}&digits={DIGITS}&period={PERIOD}"


def qr_svg(text):
    """The link as a QR code drawn on this server, so that the secret is never sent to another website."""
    from reportlab.graphics.barcode.qr import QrCodeWidget
    widget = QrCodeWidget(text, barLevel="M")
    widget.qr.make()
    modules = widget.qr.modules
    size = len(modules) + 8
    squares = "".join(f"M{x + 4} {y + 4}h1v1h-1z" for y, line in enumerate(modules) for x, dark in enumerate(line) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" width="220" height="220" role="img" aria-label="QR code for your authenticator app" '
            f'shape-rendering="crispEdges"><path fill="#fff" d="M0 0h{size}v{size}H0z"/><path fill="#000" d="{squares}"/></svg>')


def main(argv):
    if len(argv) != 2 or argv[0] != "reset":
        print("Use: python admin_mfa.py reset name@example.org")
        return 1
    from database import get_db, init_db
    init_db()
    db = get_db()
    try:
        user = db.execute("SELECT id, email FROM users WHERE lower(email)=lower(?) AND role='admin'", (argv[1],)).fetchone()
        if not user:
            print("There is no staff account with this email.")
            return 1
        off = switch_off(db, user["id"])
        db.execute("""INSERT INTO admin_audit_log(admin_user_id, admin_email, action, target_label, reason, details)
                      VALUES(NULL, 'server command line', 'two_step_login_reset', ?, 'Reset with admin_mfa.py', '{}')""", (user["email"],))
        db.commit()
    finally:
        db.close()
    print("Two-step login is off for this account. The person sets it up again after the next login." if off else "Two-step login was not set up for this account.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
