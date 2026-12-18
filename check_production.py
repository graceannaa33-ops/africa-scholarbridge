"""Check the settings of a live server. Run it in the server's shell:  python check_production.py

Prints OK, WARNING or PROBLEM for each point and never prints a secret. Ends with code 1 when there is a PROBLEM.
"""
import os
import shutil
import sqlite3
import sys

PROJECT = os.path.dirname(os.path.abspath(__file__))


def checks():
    env = lambda k: (os.environ.get(k) or "").strip()
    inside = lambda p: os.path.abspath(p).startswith(PROJECT + os.sep)
    yield ("OK" if env("APP_ENV").lower() == "production" else "PROBLEM", "APP_ENV must be production (secure cookies, HTTPS rules, strict keys).")
    yield ("OK" if env("FLASK_DEBUG") in ("0", "") else "PROBLEM", "FLASK_DEBUG must be 0.")
    yield ("OK" if len(env("SECRET_KEY")) >= 32 else "PROBLEM", "SECRET_KEY needs at least 32 random characters.")
    try:
        from cryptography.fernet import Fernet
        Fernet(env("BANK_DATA_ENCRYPTION_KEY").encode())
        yield "OK", "BANK_DATA_ENCRYPTION_KEY is a valid key. Keep a copy somewhere safe, away from the backups."
    except Exception:
        yield "PROBLEM", "BANK_DATA_ENCRYPTION_KEY is missing or not valid."
    db, uploads = env("DATABASE_PATH"), env("UPLOAD_ROOT")
    yield ("OK" if db and not inside(db) else "PROBLEM", "DATABASE_PATH must be on the persistent disk, outside the code folder.")
    yield ("OK" if uploads and not inside(uploads) else "PROBLEM", "UPLOAD_ROOT must be on the persistent disk, outside the code folder.")
    for label, path in (("database", os.path.dirname(db) if db else ""), ("uploads", uploads)):
        if path and os.path.isdir(path):
            yield ("OK" if os.access(path, os.W_OK) else "PROBLEM", f"The {label} folder can be written.")
            free = shutil.disk_usage(path).free / 1024 ** 3
            yield ("OK" if free > 0.2 else "WARNING", f"Free space for the {label}: {free:.1f} GB.")
    if db and os.path.isfile(db):
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            yield ("OK" if conn.execute("PRAGMA quick_check").fetchone()[0] == "ok" else "PROBLEM", "The database passes its check.")
            n = conn.execute("SELECT COUNT(*) FROM admins WHERE admin_role='Super Admin'").fetchone()[0]
            yield ("OK" if n else "PROBLEM", "There is a Super Admin (python create_admin.py).")
            n = conn.execute("SELECT COUNT(*) FROM admins WHERE admin_role IN ('Manager','Admin','Super Admin')").fetchone()[0]
            yield ("OK" if n >= 2 else "WARNING", "Payments need two different staff members with a finance role.")
        except sqlite3.Error as exc:
            yield "PROBLEM", f"The database could not be read ({exc.__class__.__name__})."
        finally:
            conn.close()
    try:
        import backup_crypto
        source = backup_crypto.load_key(create=False)[1]
        yield ("OK" if source == backup_crypto.OWN_KEY else "WARNING", "BACKUP_ENCRYPTION_KEY is set. Keep a copy in a password manager, away from the backups."
               if source == backup_crypto.OWN_KEY else "BACKUP_ENCRYPTION_KEY is not set, so backups depend on BANK_DATA_ENCRYPTION_KEY. Make one: python backup_crypto.py new-key")
    except Exception:
        yield "PROBLEM", "No backup can be made: BACKUP_ENCRYPTION_KEY is missing or not valid."
    import backup_data
    yield ("OK" if env("AUTO_BACKUP") == "1" and env("BACKUP_DIR") and not inside(env("BACKUP_DIR")) else "PROBLEM", "AUTO_BACKUP is 1 and BACKUP_DIR is on the persistent disk.")
    yield ("WARNING" if backup_data.backup_is_due(backup_data.default_dir(), hours=36) else "OK", "The newest backup is less than 36 hours old.")
    plain = sum(1 for r in backup_data.listing(backup_data.default_dir()) if not r[3])
    yield ("WARNING" if plain else "OK", f"{plain} older backup(s) are not encrypted. See docs/BACKUP_AND_RECOVERY.md." if plain else "No unencrypted backups.")
    yield ("OK" if env("ADMIN_MFA_REQUIRED").lower() in ("1", "true", "yes", "on") else "WARNING", "ADMIN_MFA_REQUIRED is 1, so every staff member uses two-step login.")
    yield ("OK" if env("TRUSTED_PROXY_HOPS") == "1" else "WARNING", "TRUSTED_PROXY_HOPS is 1 on Render, so login limits see the real visitor address.")
    import seo
    yield ("OK" if seo.site_url().startswith("https://") else "PROBLEM", f"SITE_URL is the public HTTPS address ({seo.site_url()}).")
    import email_lib
    yield ("OK" if email_lib.is_configured() else "WARNING", "Email is set up. Without it nobody receives welcome emails or password reset links. Test it in Settings > Email delivery.")
    if email_lib.is_configured():
        yield ("PROBLEM" if (env("MAIL_PORT") or "587") == "25" else "OK", "MAIL_PORT is 587 or 465. Render blocks port 25.")
    try:
        import pypdfium2  # noqa: F401
        import cv2  # noqa: F401
        import rapidocr_onnxruntime  # noqa: F401
        yield "OK", "The passport and visa reader is installed. It needs about 350 MB of free memory while it reads a file."
    except Exception:
        yield "WARNING", "The passport and visa reader does not start; staff then check every passport and visa by hand. On a server without graphics libraries see docs/DEPLOYMENT.md."


def main():
    bad = 0
    for state, text in checks():
        bad += state == "PROBLEM"
        print(f"{state:8} {text}")
    print("\nReady." if not bad else f"\n{bad} problem(s) to fix before opening the site to students.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
