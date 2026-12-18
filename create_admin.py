"""Create an Africa ScholarBridge administrator account.

Run from the project directory with: python create_admin.py
This utility never prints or stores the plaintext password.
"""
import getpass
import re
import sys

from werkzeug.security import generate_password_hash

from database import get_db, init_db
from permissions import ADMIN_ROLES


def main():
    init_db()
    email = input("Administrator email: ").strip().lower()
    full_name = input("Administrator full name: ").strip()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254:
        print("Enter a valid email address.")
        return 1
    if not full_name or len(full_name) > 120:
        print("Enter a name between 1 and 120 characters.")
        return 1

    password = getpass.getpass("New administrator password (minimum 12 characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if len(password) < 12:
        print("Password must contain at least 12 characters.")
        return 1
    if password != confirmation:
        print("Passwords do not match.")
        return 1

    db = get_db()
    first_admin = db.execute("SELECT COUNT(*) FROM admins").fetchone()[0] == 0
    default_role = "Super Admin" if first_admin else "Admin"
    print("Roles: " + ", ".join(ADMIN_ROLES))
    role = input(f"Role [{default_role}]: ").strip() or default_role
    if role not in ADMIN_ROLES:
        print("Choose one of: " + ", ".join(ADMIN_ROLES))
        db.close()
        return 1
    try:
        existing = db.execute(
            "SELECT id FROM users WHERE lower(email)=lower(?) AND role='admin'",
            (email,),
        ).fetchone()
        if existing:
            print("An administrator account already exists for that email.")
            return 1
        cursor = db.execute(
            "INSERT INTO users (email, password_hash, role) VALUES (?, ?, 'admin')",
            (email, generate_password_hash(password)),
        )
        db.execute(
            "INSERT INTO admins (user_id, full_name, admin_role) VALUES (?, ?, ?)",
            (cursor.lastrowid, full_name, role),
        )
        db.commit()
        print(f"{role} account created. Keep the credentials private.")
        return 0
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
