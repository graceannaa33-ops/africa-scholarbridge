"""Global scholarship directory (v21): statuses, regions, filters, provider details and the database migration.

Owner's rules:
* Everything is read on Africa ScholarBridge. No provider web address is ever handed to a student page: the source
  links are for staff only, and ``for_students`` removes them from the record and from any text typed by staff.
* OPEN is shown only while a recorded application period is running, or while staff have recently confirmed that the
  provider is accepting applications. A confirmation without dates stops counting after ``CONFIRMATION_DAYS``.
* "Express Interest" is the student's own note. It is never an application to the provider.
"""
import json
import os
import re
from datetime import date

import countries_lib

OPEN, SOON, CLOSED, NOT_ANNOUNCED = STATUSES = ("OPEN", "OPENING SOON", "CLOSED", "DATES NOT ANNOUNCED")
STATUS_ORDER = {OPEN: 0, SOON: 1, NOT_ANNOUNCED: 2, CLOSED: 3}
CONFIRMABLE = (OPEN, SOON, CLOSED)
CONFIRMATION_DAYS = 45

FULL, PARTIAL, UNCONFIRMED = FUNDING_LEVELS = ("Fully funded", "Partially funded", "Not confirmed")
FUNDING_FILTERS = {"full": FULL, "partial": PARTIAL, "unconfirmed": UNCONFIRMED}

INTERNATIONAL = "International"
REGIONS = ("Africa", "Asia", "Europe", "Middle East", "North America", "Oceania", "South America", INTERNATIONAL)
_MIDDLE_EAST = set("AE BH IL IQ IR JO KW LB OM PS QA SA SY TR YE".split())

PROVIDER_CATEGORIES = ("Government", "International organisation", "Foundation", "University", "Company", "Company foundation",
                       "Non-profit organisation", "Research organisation", "Education organisation")
LEVELS = ("Undergraduate", "Master's", "PhD / Doctorate", "Postdoctoral or research", "Diploma, certificate or short course")
_LEVEL_WORDS = {"Undergraduate": ("undergraduate", "bachelor"), "Master's": ("master", "postgraduate"),
                "PhD / Doctorate": ("phd", "doctor"), "Postdoctoral or research": ("postdoctoral", "research"),
                "Diploma, certificate or short course": ("diploma", "certificate", "short course")}
SORTS = (("", "Open first"), ("deadline", "Closing date"), ("opening", "Opening date"), ("name", "Name"))

# The student's own record of an opportunity.
INTEREST_STATUSES = ("Interested", "Preparing my documents", "I applied to the provider", "Not going ahead")

COMMON_DOCUMENTS = ("Academic certificates and transcripts", "Passport or national ID", "CV", "Personal statement or motivation letter",
                    "Recommendation letters", "Proof of language skills, where needed")
GENERAL_INSTRUCTIONS = ("Read the eligibility rules and requirements on this page, then prepare your documents.",
                        "Apply the way the provider asks, once applications are open. Use only its own official channels, or ask its "
                        "embassy or office in your country.",
                        "Do not pay anyone to apply for you or to promise you a place.")

_URL = re.compile(r"(?:https?://|www\.)[^\s<>()]+|\b(?:(?:[a-z0-9-]+\.)+(?:org|com|net|edu|gov|int|info|eu|africa|ke|uk|za|ng|ug|tz|gh|rw|de|fr|cn|jp|au|nz|ca)"
                  r"|(?:[a-z0-9-]{2,}\.){2,}[a-z]{2})(?:/[^\s<>()]*)?(?=[\s,.;:)]|$)", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_TEXT_FIELDS = ("title", "description", "coverage", "amount", "eligible_countries", "education_levels", "fields", "study_destination",
                "eligibility_notes", "requirements", "required_documents", "timing_note", "application_instructions", "funding_type")
_STAFF_ONLY = ("application_url", "verification_source", "website_url")


def without_links(text):
    """Remove web and email addresses from text shown to students."""
    if not text:
        return text
    return _URL.sub("the provider's official channels", _EMAIL.sub("the provider's office", text))


def _day(value):
    try:
        return date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def status_for(item, today):
    """The status shown on a card. See the rules at the top of this file."""
    opens, closes = _day(item.get("open_date")), _day(item.get("close_date"))
    state, confirmed = item.get("application_state"), _day(item.get("state_confirmed_on"))
    if item.get("archived_at") or (closes and today > closes):
        return CLOSED
    if opens and today < opens:
        return SOON
    fresh = bool(confirmed and 0 <= (today - confirmed).days <= CONFIRMATION_DAYS)
    if state == CLOSED and (fresh or (opens and closes)):
        return CLOSED  # the provider closed early
    if opens and closes:
        return OPEN
    if state in CONFIRMABLE and fresh:
        return state
    return NOT_ANNOUNCED


def regions_for(destination):
    """Regions named by a study destination such as "Kenya", "Italy, India and South Africa" or "Several countries"."""
    text = destination or ""
    found = []
    for name in countries_lib.country_names():
        if re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", text):
            region = region_of_country(name)
            if region and region not in found:
                found.append(region)
    for region in REGIONS[:-1]:
        if region not in found and re.search(rf"\b{region}n?\b", text):
            found.append(region)
    if not found or re.search(r"several countries|worldwide", text, re.I) and not found:
        found.append(INTERNATIONAL)
    if re.search(r"worldwide", text, re.I) and INTERNATIONAL not in found:
        found.append(INTERNATIONAL)
    return found


def region_of_country(name):
    if not name:
        return None
    return "Middle East" if countries_lib.iso_code(name) in _MIDDLE_EAST else countries_lib.continent_for(name)


def funding_level(item):
    return item.get("funding_level") or (FULL if item.get("fully_funded") else PARTIAL)


def field_matches(fields, area):
    """"All" matches every area; otherwise one meaningful word of the area is enough ("Health & Welfare" -> health)."""
    text = (fields or "All").lower()
    if text.strip() in ("all", "any", ""):
        return True
    words = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", area) if w.lower() not in ("sciences", "administration", "services", "information")]
    if "natural" in words:
        words += ["natural sciences", "biotechnology"]
    if "computing" in words:
        words += ["technology"]
    if "health" in words:
        words += ["medicine"]
    return any(re.search(r"\b" + re.escape(w), text) for w in words)


def level_matches(levels, level):
    return any(w in (levels or "").lower() for w in _LEVEL_WORDS[level])


def for_students(row, today):
    """A scholarship as student pages may see it."""
    item = dict(row)
    for key in _STAFF_ONLY:
        item.pop(key, None)
    for key in _TEXT_FIELDS:
        item[key] = without_links(item.get(key))
    item["shown_status"] = status_for(item, today)
    item["funding_label"] = funding_level(item)
    item["regions"] = regions_for(item.get("study_destination"))
    closes = _day(item.get("close_date"))
    item["days_left"] = (closes - today).days if closes and item["shown_status"] == OPEN else None
    missing = []
    if item["shown_status"] == NOT_ANNOUNCED or not item.get("close_date"):
        missing.append("application dates")
    if item["funding_label"] == UNCONFIRMED:
        missing.append("funding level")
    if "check the" in (item.get("eligible_countries") or "").lower():
        missing.append("full list of eligible countries")
    if not item.get("required_documents"):
        missing.append("required documents")
    item["not_confirmed"] = missing
    return item


PROVIDER_LEVELS = ("Undergraduate", "Master's", "PhD / Doctorate", "Postdoctoral", "Research", "Diploma")


def staff_says_open(org, today):
    """v25.4: staff marked the provider as open after checking its own page. Lasts until the closing date, and at most
    CONFIRMATION_DAYS from the day it was checked."""
    checked, closes = _day(org["staff_open_on"]), _day(org["staff_open_until"])
    return bool(org["staff_open"] and checked and 0 <= (today - checked).days <= CONFIRMATION_DAYS and not (closes and today > closes))


def join_levels(values):
    found = {x.strip() for v in values for x in (v or "").split(",") if x.strip()}
    return ", ".join(sorted(found, key=lambda x: (PROVIDER_LEVELS.index(x) if x in PROVIDER_LEVELS else 9, x)))


def sort_rows(rows, sort=""):
    far = "9999"
    keys = {"deadline": lambda s: (s["shown_status"] == CLOSED, s["close_date"] or far, s["title"].lower()),
            "opening": lambda s: (s["shown_status"] == CLOSED, s["open_date"] or far, s["title"].lower()),
            "name": lambda s: s["title"].lower()}
    rows.sort(key=keys.get(sort, lambda s: (STATUS_ORDER[s["shown_status"]],
                                            (s["open_date"] if s["shown_status"] == SOON else s["close_date"]) or far, s["title"].lower())))
    return rows


def same_title(title):
    """Key for spotting the same programme under another year or spelling."""
    text = re.sub(r"\b(19|20)\d{2}\b|\b\d{2}\b", " ", (title or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", text.replace("scholarships", "scholarship").replace("fellowships", "fellowship")).strip()


def find_duplicate(db, organization_id, title, exclude_id=None):
    key = same_title(title)
    for row in db.execute("""SELECT o.id, o.title FROM funding_opportunities o JOIN funding_programs p ON p.id=o.program_id
                             WHERE p.organization_id=? AND o.archived_at IS NULL""", (organization_id,)):
        if row["id"] != exclude_id and same_title(row["title"]) == key:
            return row
    return None


def scholarship_programme(db, organization_id):
    """The provider's "International scholarships" programme, created when needed."""
    row = db.execute("SELECT id FROM funding_programs WHERE organization_id=? AND name='International scholarships'", (organization_id,)).fetchone()
    if row:
        return row[0]
    return db.execute("""INSERT INTO funding_programs (organization_id, name, description)
                         VALUES (?, 'International scholarships', 'Scholarships awarded by the provider.')""", (organization_id,)).lastrowid


# ---- migration (additive; safe to run on every start) -------------------------------------------------
META_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "providers_meta.json")


def migrate_columns(cur):
    import database
    database._ensure_columns(cur, "funding_opportunities", {"application_state": "TEXT", "state_confirmed_on": "TEXT",
                                                           "funding_level": "TEXT", "application_instructions": "TEXT"})
    database._ensure_columns(cur, "organizations", {"provider_category": "TEXT", "country": "TEXT", "staff_open": "INTEGER NOT NULL DEFAULT 0",
                                                   "staff_open_on": "TEXT", "staff_open_until": "TEXT", "staff_open_levels": "TEXT",
                                                   "staff_open_source": "TEXT"})
    cur.execute("""CREATE TABLE IF NOT EXISTS scholarship_interests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        opportunity_id INTEGER NOT NULL REFERENCES funding_opportunities(id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'Interested',
        note TEXT,
        understood_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(student_id, opportunity_id)
    )""")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_scholarship_interests_opp ON scholarship_interests(opportunity_id)")


def fill_provider_details(cur):
    """Category and country for the providers in the directory. Only empty values are filled in."""
    with open(META_FILE, "r", encoding="utf-8") as handle:
        meta = json.load(handle)
    done = cur.execute("SELECT value FROM app_settings WHERE key='v21_provider_details'").fetchone()
    if done and done[0] == meta["version"]:
        return
    for name, (country, category) in meta["providers"].items():
        cur.execute("""UPDATE organizations SET provider_category=COALESCE(provider_category, ?), country=COALESCE(country, ?)
                       WHERE lower(trim(name))=lower(trim(?))""", (category, country, name))
    cur.execute("""INSERT INTO app_settings(key, value) VALUES('v21_provider_details', ?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP""", (meta["version"],))
