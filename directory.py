"""Worldwide university directory and verified international scholarships (v16).

Two parts:
* small helpers shared by the routes (filters, degree levels, eligibility text);
* ``migrate(cur)``: an additive, repeatable database migration. It only adds columns, tables and rows,
  and fills fields that are still empty. Text entered by an administrator is never overwritten, a
  university hidden by an administrator stays hidden, and nothing is deleted.

Data files (see docs/UNIVERSITY_DATA_SOURCES.md):
    data/universities_worldwide.json     7,370 institutions from official and curated registers
    data/scholarships_verified.json      scholarships checked on the providers' official websites
"""
import json
import os
import re
import unicodedata

import countries_lib
import scholarships_lib

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
UNIVERSITY_FILE = os.path.join(DATA_DIR, "universities_worldwide.json")
SCHOLARSHIP_FILE = os.path.join(DATA_DIR, "scholarships_verified.json")

DEGREE_LEVELS = ("Undergraduate", "Master's", "PhD / Doctorate")
# What counts as each level inside the free-text "education levels" field (staff may type their own wording).
DEGREE_PATTERNS = {
    "Undergraduate": ("%undergraduate%", "%bachelor%"),
    "Master's": ("%master%", "%postgraduate%"),
    "PhD / Doctorate": ("%phd%", "%doctor%"),
}
SUBJECT_AREAS = (
    "Agriculture, Forestry & Veterinary", "Arts & Humanities", "Business, Administration & Law",
    "Computing & ICT", "Education", "Engineering, Manufacturing & Construction", "Health & Welfare",
    "Natural Sciences, Mathematics & Statistics", "Social Sciences, Journalism & Information",
    "Hospitality, Transport & Services",
)
CONTINENTS = ("Africa", "Asia", "Europe", "North America", "Oceania", "South America")

SOURCE_NAMES = {
    "r": "Research Organization Registry (ROR)", "h": "University Domains List",
    "g": "German Rectors' Conference register (Hochschulkompass)", "e": "European Tertiary Education Register (ETER)",
    "c": "Australian Government CRICOS register", "i": "US Department of Education (IPEDS)",
    "d": "restricted national academic web domain", "w": "Wikipedia reference held by ROR",
}

# First page of the directory: well-known universities from many countries, so it never starts with one
# country only. This is a display order, not a ranking or a recommendation.
SHOWCASE = (
    ("University of Cape Town", "South Africa"), ("University of Toronto", "Canada"), ("University of Oxford", "United Kingdom"),
    ("University of Nairobi", "Kenya"), ("National University of Singapore", "Singapore"), ("Harvard University", "United States of America"),
    ("Makerere University", "Uganda"), ("Heidelberg University", "Germany"), ("University of Melbourne", "Australia"),
    ("University of Ghana", "Ghana"), ("University of Amsterdam", "Netherlands"), ("University of Tokyo", "Japan"),
    ("Cairo University", "Egypt"), ("Sorbonne University", "France"), ("Seoul National University", "South Korea"),
    ("University of Lagos", "Nigeria"), ("Lund University", "Sweden"), ("Tsinghua University", "China"),
    ("University of Rwanda", "Rwanda"), ("University of Auckland", "New Zealand"), ("University of Bologna", "Italy"),
    ("Mohammed V University", "Morocco"), ("Trinity College Dublin", "Ireland"), ("Istanbul University", "Turkey"),
    ("Addis Ababa University", "Ethiopia"), ("University of Zurich", "Switzerland"), ("University of Hong Kong", "Hong Kong"),
    ("University of Dar es Salaam", "Tanzania"), ("University of Barcelona", "Spain"), ("University of Malaya", "Malaysia"),
    ("University of Zambia", "Zambia"), ("University of Helsinki", "Finland"), ("King Saud University", "Saudi Arabia"),
    ("University of Botswana", "Botswana"), ("Ghent University", "Belgium"), ("University of Delhi", "India"),
)

EXTERNAL_METHOD = "Official External Application"
SCHOLARSHIP_CATEGORIES = (
    "Undergraduate scholarship", "Master's scholarship", "PhD scholarship", "Master's and PhD scholarship",
    "Undergraduate, master's and PhD scholarship", "Research grant", "Education sponsorship",
    "Tuition assistance", "International funding opportunity",
)


def normalise_name(text):
    """Comparison key for spotting the same university written slightly differently."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).lower().replace("&", "and")
    text = re.sub(r"\(.*?\)", " ", text)
    text = re.sub(r"[^\w ]", " ", text)
    text = re.sub(r"\b(the|of|at|in|for|and|de|la|di|der|von)\b", " ", text)
    return " ".join(text.split())


# v27.5: a university "has study details" when at least one of these is recorded. The sitemap lists only these, and a
# country gets its own page when it has at least COUNTRY_PAGE_MIN of them.
DETAILED_SQL = "(COALESCE(programmes,'')<>'' OR COALESCE(subject_areas,'')<>'' OR COALESCE(education_levels,'')<>'')"
COUNTRY_PAGE_MIN = 10


def country_slug(name):
    """Address part of a country page: "Côte d'Ivoire" -> "cote-d-ivoire". Stable for a given country name."""
    plain = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")


def split_levels(value):
    """Recorded degree levels as a list. The field is free text, usually "Undergraduate, Master's, PhD / Doctorate"."""
    return [x.strip() for x in re.split(r"[;,]", value or "") if x.strip()]


def split_areas(value):
    return [a for a in (value or "").split("|") if a]


def degree_clause(level):
    """(sql, params) matching universities whose recorded levels include ``level``."""
    patterns = DEGREE_PATTERNS[level]
    return "(" + " OR ".join(["LOWER(education_levels) LIKE ?"] * len(patterns)) + ")", list(patterns)


# ---- scholarships ----------------------------------------------------------------------------------
_COUNTRY_ALIASES = {
    "Congo, Democratic Republic of the": ("democratic republic of the congo", "drc"),
    "Congo, Republic of the": ("republic of the congo", "congo-brazzaville"),
    "Cote d'Ivoire": ("cote d'ivoire", "côte d'ivoire", "ivory coast"),
    "Turkey": ("turkey", "türkiye"), "Cabo Verde": ("cabo verde", "cape verde"),
    "Gambia": ("gambia", "the gambia"), "Vietnam": ("vietnam", "viet nam"),
}


def eligibility_for(eligible_text, country):
    """'listed', 'open' (all / all African countries), 'check' (official list needed) or 'not_listed'.

    Never claims that a person qualifies: it only reads the country wording of the listing."""
    text = " ".join((eligible_text or "").lower().replace("’", "'").split())
    if not text or text in ("all", "any", "worldwide"):
        return "open"
    if country:
        names = _COUNTRY_ALIASES.get(country, (country.lower(),))
        tokens = {t.strip(" .") for t in re.split(r"[,;—]| and | including ", text)}
        if any(n in tokens for n in names):
            return "listed"
    african = country in countries_lib.african_countries() if country else False
    left_out = re.match(r"all countries except (.+)$", text)
    if left_out and country and country.lower() in re.split(r", | and ", left_out.group(1)):
        return "not_listed"
    if country and "latin american and caribbean" in text and not _latin_america(country):
        return "not_listed"
    if text.startswith("latin american and caribbean countries"):
        return "check"
    if text.startswith("all countries") or (african and "african countries" in text):
        return "open"
    if any(k in text for k in ("check the official", "eligible countries", "countries with", "own rules")):
        return "check"
    return "not_listed" if country else "check"


def _latin_america(country):
    iso = countries_lib.iso_code(country)
    return iso in countries_lib.CONTINENTS["South America"] or (
        iso in countries_lib.CONTINENTS["North America"] and iso not in ("US", "CA", "GL", "BM", "PM"))


# ---- migration -------------------------------------------------------------------------------------
def _ensure_columns(cur, table, columns):
    import database
    database._ensure_columns(cur, table, columns)


def _description(u, location, country):
    kind = {"Public": "Public university", "Private (not-for-profit)": "Private not-for-profit university",
            "Private": "Private university", "Private (state-recognised)": "Private, state-recognised university",
            "Church-run (state-recognised)": "Church-run, state-recognised university"}.get(u.get("t"), "University")
    text = f"{kind} in {location}, {country}" if location != country else f"{kind} in {country}"
    return text + (f", founded in {u['y']}." if u.get("y") else ".")


def _international_info(u, levels, programme_count):
    if u.get("i"):
        return (f"{u['i']:,} bachelor's, master's and doctoral awards went to international students in 2023–24 "
                "(US Department of Education, IPEDS).")
    if "c" in u["src"] and levels:
        return ("Registered on the Australian Government's CRICOS register to teach international students"
                + (f"; {programme_count} single-degree courses are listed below." if programme_count else "."))
    return None


def migrate(cur):
    _ensure_columns(cur, "universities", {
        "continent": "TEXT", "admission_url": "TEXT", "scholarship_url": "TEXT", "international_info": "TEXT",
        "subject_areas": "TEXT", "founded_year": "INTEGER", "institution_type": "TEXT", "data_sources": "TEXT",
        "verified_on": "TEXT", "image_path": "TEXT", "registry_id": "TEXT", "display_rank": "INTEGER",
    })
    cur.execute("CREATE INDEX IF NOT EXISTS idx_universities_continent ON universities(continent, is_active)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_universities_active_name ON universities(is_active, name COLLATE NOCASE)")
    _ensure_columns(cur, "funding_opportunities", {"seed_key": "TEXT", "timing_note": "TEXT"})
    cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_opportunity_seed_key
                   ON funding_opportunities(seed_key) WHERE seed_key IS NOT NULL""")
    # Email verification. Accounts created before v16 are not required to verify (required = 0).
    _ensure_columns(cur, "users", {"email_verified_at": "TEXT", "email_verification_required": "INTEGER NOT NULL DEFAULT 0"})
    cur.execute("""CREATE TABLE IF NOT EXISTS admin_broadcasts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        audience TEXT NOT NULL,
        message TEXT NOT NULL,
        recipients INTEGER NOT NULL DEFAULT 0,
        created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    _import_universities(cur)
    scholarships_lib.migrate_columns(cur)
    _import_scholarships(cur)
    scholarships_lib.fill_provider_details(cur)
    # Continent for any record that does not have one yet (including universities added by staff).
    for (country,) in cur.execute("SELECT DISTINCT country FROM universities WHERE continent IS NULL OR continent=''").fetchall():
        cur.execute("UPDATE universities SET continent=? WHERE country=? AND (continent IS NULL OR continent='')",
                    (countries_lib.continent_for(country), country))


def _marker(cur, key):
    row = cur.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _set_marker(cur, key, value):
    cur.execute("""INSERT INTO app_settings(key, value) VALUES(?, ?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP""", (key, value))


def _file_version(path):
    """Read the version from the start of the file, so an already imported file is not parsed on every start."""
    with open(path, "r", encoding="utf-8") as handle:
        match = re.search(r'"version"\s*:\s*"([^"]+)"', handle.read(200))
    return match.group(1) if match else ""


FILL_COLUMNS = ("official_website", "admission_url", "scholarship_url", "description", "education_levels",
                "programmes", "international_info", "subject_areas", "founded_year", "institution_type",
                "data_sources", "verified_on", "registry_id", "continent")


def _import_universities(cur):
    if not os.path.exists(UNIVERSITY_FILE):
        return
    version = _file_version(UNIVERSITY_FILE)
    if _marker(cur, "v16_worldwide_directory") == version:
        return
    with open(UNIVERSITY_FILE, "r", encoding="utf-8") as handle:
        seed = json.load(handle)
    existing = {}
    for row in cur.execute("SELECT id, name, country FROM universities ORDER BY id").fetchall():
        existing.setdefault((row[2], normalise_name(row[1])), row[0])
    levels_list, areas_list, titles = seed["levels"], seed["areas"], seed["programmes"]
    new_rows = []
    for u in seed["universities"]:
        levels = [levels_list[i] for i in u.get("v", [])]
        programmes = [titles[i] for i in u.get("p", [])]
        values = {
            "official_website": u.get("w"), "admission_url": u.get("a"), "scholarship_url": u.get("s"),
            "description": _description(u, u["l"], u["c"]), "education_levels": ", ".join(levels) or None,
            "programmes": "\n".join(programmes) or None,
            "international_info": _international_info(u, levels, len(programmes)),
            "subject_areas": "|".join(areas_list[i] for i in sorted(u.get("f", []))) or None,
            "founded_year": u.get("y"), "institution_type": u.get("t"), "data_sources": u["src"],
            "verified_on": seed["released"], "registry_id": u.get("id"),
            "continent": countries_lib.continent_for(u["c"]),
        }
        key = (u["c"], normalise_name(u["n"]))
        if key in existing:
            sets = ", ".join(f"{c}=CASE WHEN {c} IS NULL OR {c}='' THEN ? ELSE {c} END" for c in FILL_COLUMNS)
            cur.execute(f"UPDATE universities SET {sets} WHERE id=?",
                        [values[c] for c in FILL_COLUMNS] + [existing[key]])
        else:
            existing[key] = None
            new_rows.append((u["n"], u["c"], u["l"]) + tuple(values[c] for c in FILL_COLUMNS))
    cur.executemany(
        f"""INSERT OR IGNORE INTO universities (name, country, location, {', '.join(FILL_COLUMNS)}, is_active)
            VALUES (?, ?, ?, {', '.join('?' * len(FILL_COLUMNS))}, 1)""", new_rows)
    for rank, (name, country) in enumerate(SHOWCASE, start=1):
        cur.execute("UPDATE universities SET display_rank=? WHERE name=? AND country=?", (rank, name, country))
    _restore_system_hidden(cur)
    _note_adelaide_merger(cur)
    _set_marker(cur, "v16_worldwide_directory", version)


def _restore_system_hidden(cur):
    """Seven African universities were hidden by the v6 migration (not by a person) to keep the directory
    at 120 entries. The worldwide directory includes them again."""
    try:
        hidden = json.loads(_marker(cur, "v6_university_directory") or "{}").get("hidden", [])
    except ValueError:
        hidden = []
    if _marker(cur, "v16_worldwide_directory") is None:
        for item in hidden:
            cur.execute("UPDATE universities SET is_active=1, updated_at=CURRENT_TIMESTAMP WHERE id=? AND name=?",
                        (item.get("id"), item.get("name")))


def _note_adelaide_merger(cur):
    """The University of Adelaide and the University of South Australia merged into Adelaide University (ROR).
    The old record is kept; it is taken off the public list only if no application refers to it."""
    row = cur.execute("""SELECT id, description, is_active FROM universities
                         WHERE name='University of Adelaide' AND country='Australia'""").fetchone()
    if not row or row[1]:
        return
    cur.execute("UPDATE universities SET description=?, continent='Oceania', official_website=COALESCE(official_website, ?) WHERE id=?",
                ("Now part of Adelaide University, created by the merger of the University of Adelaide and the "
                 "University of South Australia. New applicants should choose Adelaide University.",
                 "https://adelaide.edu.au", row[0]))
    if not cur.execute("SELECT 1 FROM student_applications WHERE university_id=? LIMIT 1", (row[0],)).fetchone():
        cur.execute("UPDATE universities SET is_active=0, updated_at=CURRENT_TIMESTAMP WHERE id=?", (row[0],))


def _import_drafts(cur, drafts):
    """Programmes for staff to check. They are Pending, with no dates, and students do not see them."""
    for d in drafts:
        if cur.execute("SELECT 1 FROM funding_opportunities WHERE seed_key=?", (d["key"],)).fetchone():
            continue
        org = cur.execute("SELECT id FROM organizations WHERE lower(trim(name))=lower(trim(?))", (d["provider"],)).fetchone()
        org_id = org[0] if org else cur.execute(
            """INSERT INTO organizations (name, org_type, logo_initial, verification_status, is_demo, relationship_category)
               VALUES (?, 'Scholarship provider', ?, 'Pending', 0, 'Pending Classification')""", (d["provider"], d["provider"][0])).lastrowid
        cur.execute("""INSERT INTO funding_opportunities (program_id, title, funding_type, study_destination, application_method,
                           verification_status, is_open, is_demo, seed_key, funding_level)
                       VALUES (?, ?, 'International funding opportunity', ?, ?, 'Pending', 1, 0, ?, ?)""",
                    (scholarships_lib.scholarship_programme(cur, org_id), d["title"], d["destination"], EXTERNAL_METHOD, d["key"],
                     scholarships_lib.UNCONFIRMED))


def _import_scholarships(cur):
    if not os.path.exists(SCHOLARSHIP_FILE):
        return
    version = _file_version(SCHOLARSHIP_FILE)
    if _marker(cur, "v16_verified_scholarships") == version:
        return
    with open(SCHOLARSHIP_FILE, "r", encoding="utf-8") as handle:
        seed = json.load(handle)
    for s in seed["scholarships"]:
        if cur.execute("SELECT 1 FROM funding_opportunities WHERE seed_key=?", (s["key"],)).fetchone():
            continue  # already listed: staff may have updated it, so it is left alone
        org = cur.execute("SELECT id FROM organizations WHERE lower(trim(name))=lower(trim(?))", (s["provider"],)).fetchone()
        if org:
            org_id = org[0]
            # The provider's official website was checked together with its scholarship. Filled in only while the
            # record is still the untouched, pending directory entry.
            cur.execute("""UPDATE organizations SET website_url=?, verification_status='Verified', verification_date=?,
                               verification_source=?, verification_notes='Official website checked for the scholarship listing .'
                           WHERE id=? AND verification_status='Pending' AND website_url IS NULL AND verification_date IS NULL""",
                        (s["url"], s.get("checked_on") or seed["checked_on"], s["source"], org_id))
        else:
            cur.execute("""INSERT INTO organizations (name, org_type, description, website_url, logo_initial,
                               verification_status, is_demo, relationship_category, verification_date, verification_source)
                           VALUES (?, ?, ?, ?, ?, 'Verified', 0, 'Pending Classification', ?, ?)""",
                        (s["provider"], s.get("provider_type", "Scholarship provider"),
                         "Organization listed in the Africa ScholarBridge funding directory. Check the provider profile "
                         "and official channels for current programme information.", s["url"], s["provider"][0],
                         seed["checked_on"], s["source"]))
            org_id = cur.lastrowid
        program = cur.execute("SELECT id FROM funding_programs WHERE organization_id=? AND name='International scholarships'",
                              (org_id,)).fetchone()
        if program:
            program_id = program[0]
        else:
            cur.execute("INSERT INTO funding_programs (organization_id, name, description) VALUES (?, 'International scholarships', ?)",
                        (org_id, "Scholarships that students apply for on the provider's own website."))
            program_id = cur.lastrowid
        checked = s.get("checked_on") or seed["checked_on"]
        cur.execute("""INSERT INTO funding_opportunities
                       (program_id, title, funding_type, description, coverage, eligible_countries, education_levels,
                        study_destination, requirements, open_date, close_date, application_method,
                        application_url, fully_funded, verification_status, last_verified_date, verification_source,
                        is_open, is_demo, seed_key, timing_note, fields, funding_level, required_documents,
                        application_instructions, application_state, state_confirmed_on)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,'Verified',?,?,1,0,?,?,?,?,?,?,?,?)""",
                    (program_id, s["title"], s["category"], s["description"], s["coverage"], s["countries"], s["levels"],
                     s["destination"], s["requirements"], s["open_date"], s["close_date"], EXTERNAL_METHOD, s["url"],
                     int(s["fully_funded"]), checked, s["source"], s["key"], s["timing"], s.get("fields", "All"),
                     s.get("funding_level"), s.get("documents"), s.get("instructions"), s.get("state"), checked if s.get("state") else None))
    _import_drafts(cur, seed.get("drafts", []))
    for key, state in seed.get("states_for_existing", {}).items():
        cur.execute("""UPDATE funding_opportunities SET application_state=?, state_confirmed_on=?
                       WHERE seed_key=? AND application_state IS NULL AND close_date IS NULL AND last_verified_date=?""",
                    (state, seed["checked_on"], key, seed["checked_on"]))
    _set_marker(cur, "v16_verified_scholarships", version)
