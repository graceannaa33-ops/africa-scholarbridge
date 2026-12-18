"""Student registration rules (v18): African countries with calling codes, phone numbers, names and passwords.

Calling codes and number formats come from the ``phonenumbers`` library (Google's public numbering data), so
they are never typed in by hand. Which countries may register is stored in ``eligible_countries`` and can be
changed by administrators; existing accounts are never affected by a change.
"""
import re

import phonenumbers

import countries_lib

MIN_PASSWORD = 8
_COMMON_PASSWORDS = {"password1", "password123", "12345678a", "qwerty123", "abc12345", "abcd1234", "passw0rd", "letmein1",
                     "iloveyou1", "admin123", "welcome1", "welcome123", "kenya123", "nigeria123", "student123", "scholar123"}
_NAME = re.compile(r"^[^\W\d_](?:[^\W\d_]|[ .'’\-])*$")


def calling_code(country):
    """'+254' for Kenya; None for an unknown country."""
    iso = countries_lib.iso_code(country)
    code = phonenumbers.country_code_for_region(iso) if iso else 0
    return f"+{code}" if code else None


def country_choices(db):
    """Countries a student can register from: dicts with name, iso and code, in alphabetical order."""
    return [dict(name=r[0], iso=r[1], code=r[2]) for r in db.execute(
        "SELECT country, iso, calling_code FROM eligible_countries WHERE is_eligible=1 ORDER BY country COLLATE NOCASE")]


def parse_phone(text, country):
    """(number in international form, error). v19 (owner's decision): the number is not checked against the
    country's numbering plan; only an empty or clearly incomplete number is refused."""
    text = (text or "").strip()
    code = calling_code(country) or ""
    digits = re.sub(r"\D", "", text)
    if not 5 <= len(digits) <= 15:
        return None, "Enter your phone number."
    try:
        number = phonenumbers.parse(text, countries_lib.iso_code(country))
        return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164), None
    except phonenumbers.NumberParseException:
        pass
    if text.startswith("+") or digits.startswith("00"):
        return "+" + digits.lstrip("0"), None
    return code + digits.lstrip("0"), None


def parse_any_phone(text, country=None):
    """The contact number in the application, or None when it is empty, incomplete or has no country code."""
    number, error = parse_phone(text, country or "")
    return number if not error and number.startswith("+") else None


def display_phone(text):
    """'+254 712 345678'. Numbers saved by earlier versions that cannot be read are shown unchanged."""
    try:
        number = phonenumbers.parse(text or "", None)
    except phonenumbers.NumberParseException:
        return text or ""
    return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.INTERNATIONAL)


def clean_name(text):
    return " ".join((text or "").split())


def name_error(value, label, required=True):
    if not value:
        return f"Enter your {label}." if required else None
    if len(value) > 60 or not _NAME.match(value):
        return f"Enter your {label} using letters only."
    return None


def password_error(password, email=""):
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters in your password."
    if len(password) > 200:
        return "Use a password of 200 characters or fewer."
    if not re.search(r"[^\W\d_]", password) or not re.search(r"\d", password):
        return "Use at least one letter and one number in your password."
    local = (email or "").split("@")[0].lower()
    if password.lower() in _COMMON_PASSWORDS or (len(local) >= 5 and password.lower() in (local, local + "1", local + "123")):
        return "This password is easy to guess. Please choose another one."
    return None


STUDENT_COLUMNS = {"first_name": "TEXT", "middle_name": "TEXT", "last_name": "TEXT",
                   "registration_country": "TEXT", "country_iso": "TEXT", "calling_code": "TEXT"}
SCHEMA = """CREATE TABLE IF NOT EXISTS eligible_countries (
    country TEXT PRIMARY KEY, iso TEXT NOT NULL, calling_code TEXT NOT NULL,
    is_eligible INTEGER NOT NULL DEFAULT 1,
    updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)"""


def migrate(cur):
    """v18: adds columns and the country table. Fills only the new, empty columns of existing students, and only
    where the country they already gave is African. Names, phone numbers and passwords are not touched."""
    cur.execute(SCHEMA)
    existing = {r[1] for r in cur.execute("PRAGMA table_info(students)").fetchall()}
    for name, definition in STUDENT_COLUMNS.items():
        if name not in existing:
            cur.execute(f"ALTER TABLE students ADD COLUMN {name} {definition}")
    for country in countries_lib.african_countries():
        iso, code = countries_lib.iso_code(country), calling_code(country)
        cur.execute("INSERT OR IGNORE INTO eligible_countries(country, iso, calling_code) VALUES(?,?,?)", (country, iso, code))
        cur.execute("""UPDATE students SET registration_country=?, country_iso=?, calling_code=?
                       WHERE registration_country IS NULL AND country=?""", (country, iso, code, country))
