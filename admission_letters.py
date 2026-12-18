"""Admission letters received from universities (v27): comparison with the application, records, and visa progress.

The letter is never changed: the stored file is the received one, byte for byte, and its SHA-256 is kept to prove it.
The comparison only informs staff. It never changes the student's details and never issues anything.
"""
import difflib
import re
import unicodedata
from datetime import date

MATCH, PARTLY, DIFFERENT, NOT_FOUND = "Match", "Partly", "Different", "Not in the letter"
NOT_GIVEN = "Not in the application"
CHECKED, ISSUED, REPLACED, DISCARDED = "Waiting for confirmation", "Issued", "Replaced", "Discarded"
# A difference in one of these can mean that the letter belongs to somebody else.
IDENTITY = ("name", "born", "reference", "university")

VISA_RECEIVED, VISA_LETTER_ISSUED, VISA_GUIDANCE = "Admission letter received", "Admission letter issued to student", "Visa application guidance provided"
VISA_IN_PROGRESS, VISA_SUBMITTED, VISA_PENDING = "Visa application in progress", "Visa application submitted", "Visa decision pending"
VISA_APPROVED, VISA_REFUSED = "Visa approved", "Visa refused"
VISA_STAGES = (VISA_RECEIVED, VISA_LETTER_ISSUED, VISA_GUIDANCE, VISA_IN_PROGRESS, VISA_SUBMITTED, VISA_PENDING, VISA_APPROVED, VISA_REFUSED)
VISA_BY_STUDENT = VISA_STAGES[3:]   # what a student can report
VISA_BY_STAFF = VISA_STAGES[2:]     # the first two are recorded by the letter itself
VISA_EXPLAINED = {
    VISA_RECEIVED: "Africa ScholarBridge has your admission letter.",
    VISA_LETTER_ISSUED: "Your admission letter is on your dashboard. Next: prepare your student visa application.",
    VISA_GUIDANCE: "You have opened the visa application guidance. Follow the official procedure of your destination country.",
    VISA_IN_PROGRESS: "You are preparing your application to the immigration authority.",
    VISA_SUBMITTED: "Your application is with the immigration authority.",
    VISA_PENDING: "The immigration authority is considering your application.",
    VISA_APPROVED: "The immigration authority has granted your visa. Check the name, dates and conditions on it.",
    VISA_REFUSED: "The immigration authority did not grant the visa. Read its letter: it explains the reasons and whether you can appeal or apply again.",
}

# Official immigration websites of common study destinations. Others are asked to find the official site themselves.
IMMIGRATION_SITES = {
    "United Kingdom": ("GOV.UK: Student visa", "https://www.gov.uk/student-visa"),
    "United States of America": ("U.S. Department of State: visas", "https://travel.state.gov/"),
    "Canada": ("Government of Canada: immigration", "https://www.canada.ca/en/services/immigration-citizenship.html"),
    "Australia": ("Australian Department of Home Affairs", "https://immi.homeaffairs.gov.au/"),
    "New Zealand": ("Immigration New Zealand", "https://www.immigration.govt.nz/"),
    "Ireland": ("Irish Immigration Service", "https://www.irishimmigration.ie/"),
    "Germany": ("German Federal Foreign Office", "https://www.auswaertiges-amt.de/en"),
    "France": ("France-Visas", "https://france-visas.gouv.fr/"),
    "Netherlands": ("Dutch Immigration and Naturalisation Service", "https://ind.nl/en"),
    "South Africa": ("South African Department of Home Affairs", "https://www.dha.gov.za/"),
}

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS admission_letter_uploads (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        university_id INTEGER REFERENCES universities(id),
        stored_name TEXT NOT NULL, original_name TEXT NOT NULL, size_bytes INTEGER NOT NULL, sha256 TEXT NOT NULL,
        status TEXT NOT NULL, read_how TEXT, comparison_json TEXT NOT NULL DEFAULT '[]', suggestions_json TEXT NOT NULL DEFAULT '{}',
        received_on TEXT, note TEXT, difference_explained TEXT, status_reason TEXT,
        letter_id INTEGER REFERENCES university_admission_letters(id) ON DELETE SET NULL,
        uploaded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
        issued_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, issued_at TEXT)""",
    "CREATE INDEX IF NOT EXISTS idx_letter_uploads ON admission_letter_uploads(application_id, status)",
    """CREATE TABLE IF NOT EXISTS admission_letter_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        upload_id INTEGER REFERENCES admission_letter_uploads(id) ON DELETE SET NULL,
        action TEXT NOT NULL, detail TEXT,
        actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
    "CREATE INDEX IF NOT EXISTS idx_letter_history ON admission_letter_history(application_id)",
    """CREATE TABLE IF NOT EXISTS admission_letter_receipts (
        letter_id INTEGER PRIMARY KEY REFERENCES university_admission_letters(id) ON DELETE CASCADE,
        opened_at TEXT, downloaded_at TEXT, acknowledged_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS student_visa_progress (
        application_id INTEGER PRIMARY KEY REFERENCES student_applications(id) ON DELETE CASCADE,
        status TEXT NOT NULL, reported_by TEXT NOT NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS student_visa_progress_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        status TEXT NOT NULL, reported_by TEXT NOT NULL, note TEXT,
        actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
    "CREATE INDEX IF NOT EXISTS idx_visa_progress_history ON student_visa_progress_history(application_id)",
)


def migrate(cur):
    """v27: new tables only. No existing row is changed."""
    for statement in SCHEMA:
        cur.execute(statement)


# ---- reading details from the letter ------------------------------------------------------------------
_MONTHS = {m[:3].lower(): n for n, m in enumerate("January February March April May June July August September October November December".split(), 1)}
_DATE = (r"(?:\d{1,2}(?:st|nd|rd|th)?\s+(?:of\s+)?[A-Za-z]{3,9}\.?,?\s+\d{4}|[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}"
         r"|\d{4}-\d{2}-\d{2}|\d{1,2}[/.\-]\d{1,2}[/.\-]\d{4})")
_OWN_REFERENCE = re.compile(r"\bASB-?\s?\d{6}-?\s?[0-9A-F]{8}\b", re.I)
_TITLES = r"(?:(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof)\b\.?\s*)?"
_PERSON = r"([^\W\d_][\w'’\-]+(?:[ ,]+[^\W\d_][\w'’\-]*){1,5})"


def plain(text):
    """Lower case without accents and punctuation, so that 'Côte d’Ivoire' and 'Cote d Ivoire' compare equal."""
    text = unicodedata.normalize("NFKD", text or "")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", "".join(c for c in text if not unicodedata.combining(c)).lower()).split())


def dates(text):
    """Possible dates for one written date. 03/04/2000 can be read in two ways."""
    text = text.strip()
    try:
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
        if m:
            return [date(*map(int, m.groups()))]
        m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", text)
        if m:
            a, b, year = map(int, m.groups())
            found = []
            for day, month in {(a, b), (b, a)}:
                if month <= 12:
                    try:
                        found.append(date(year, month, day))
                    except ValueError:
                        pass
            return found
        day, month, year = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\b", text), re.search(r"[A-Za-z]{3,}", text.replace("of", "")), re.search(r"\d{4}", text)
        return [date(int(year.group(0)), _MONTHS[month.group(0)[:3].lower()], int(day.group(1)))]
    except (ValueError, KeyError, AttributeError):
        return []


def _labelled(text, labels, value, flags=re.I):
    """The value after a label: 'Date of birth: 1 May 2004', also when the value stands on the next line."""
    labels = labels.replace(r"\s+", r"\s*")  # text from a scan can miss spaces
    m = re.search(r"(?:^|[\s(])(?:" + labels + r")\s*[:\-–]?\s*\n?\s*(" + value + ")", text, flags | re.M)
    return m.group(1).strip() if m else None


def _has(words, text):
    return bool(words) and re.search(r"\b" + re.escape(words) + r"\b", text) is not None


def _name(text, registered):
    wanted = [w for w in plain(registered).split() if len(w) > 1]
    normal = plain(text)
    lines = [plain(l) for l in text.splitlines()]
    present = [w for w in wanted if any(w in l.split() for l in lines)]
    # The names must stand together (one line or two), otherwise two people in one letter could make up a match.
    near = max((sum(1 for w in wanted if w in (a + " " + b).split()) for a, b in zip(lines, lines[1:] + [""])), default=0)
    found = None
    for pattern in (r"(?:full\s+name|name\s+of\s+(?:applicant|student|candidate)|(?:applicant|student|candidate)(?:'s)?\s+name|name)\s*:\s*" + _TITLES + _PERSON,
                    r"dear\s+" + _TITLES + _PERSON + r"\s*[,:\n]"):
        m = re.search(pattern, text, re.I)
        if m and plain(m.group(1)) not in ("student", "applicant", "sir madam", "sir or madam", "candidate"):
            found = " ".join(m.group(1).split())
            break
    if wanted and near == len(wanted):
        return MATCH, found
    if found:
        other = plain(found).split()
        shared = sum(1 for w in wanted if w in other or any(difflib.SequenceMatcher(None, w, o).ratio() > .84 for o in other))
        return (PARTLY if shared >= min(2, len(wanted)) else DIFFERENT), found
    if near >= 2:
        return PARTLY, " ".join(w.capitalize() for w in wanted if w in present)
    return (NOT_FOUND, None) if normal else (NOT_FOUND, None)


def compare(text, expected, other_universities=()):
    """[{key, label, registered, found, result}] for the details the student already gave.

    ``expected``: name, born (ISO), email, reference, university, programme, level, sent_reference. ``other_universities``:
    names from the directory, used to notice a letter from a different university."""
    normal, rows = plain(text), []

    def row(key, label, registered, result, found=None):
        if found and not registered:
            result = NOT_GIVEN
        rows.append({"key": key, "label": label, "registered": registered or "", "found": (found or "")[:200], "result": result})

    result, found = _name(text, expected.get("name"))
    row("name", "Full name", expected.get("name"), result, found)

    written = _labelled(text, r"date\s+of\s+birth|d\.?o\.?b\.?|birth\s*date|born(?:\s+on)?", _DATE)
    options = [d.isoformat() for d in dates(written)] if written else []
    row("born", "Date of birth", expected.get("born"), NOT_FOUND if not options or not expected.get("born") else MATCH if expected["born"] in options else DIFFERENT, written)

    email = (expected.get("email") or "").lower()
    labelled = _labelled(text, r"(?:student|applicant|your)\s+e-?mail(?:\s+address)?", r"[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+")
    row("email", "Email address", email, MATCH if email and email in text.lower() else DIFFERENT if labelled else NOT_FOUND, labelled)

    own = plain(expected.get("reference")).replace(" ", "")
    references = [m.group(0) for m in _OWN_REFERENCE.finditer(text)]
    if references:
        ok = any(plain(r).replace(" ", "") == own for r in references)
        row("reference", "Our application reference", expected.get("reference"), MATCH if ok else DIFFERENT, references[0])
    else:
        row("reference", "Our application reference", expected.get("reference"), NOT_FOUND)
    if expected.get("sent_reference"):
        row("sent_reference", "University's reference when we applied", expected["sent_reference"],
            MATCH if _has(plain(expected["sent_reference"]), normal) else NOT_FOUND)

    university = plain(expected.get("university"))
    short = re.sub(r"^the ", "", university)
    glued = [plain(l).replace(" ", "") for l in text.splitlines()]
    if _has(short, normal) or len(short) > 12 and any(short.replace(" ", "") in l for l in glued):
        row("university", "University", expected.get("university"), MATCH, expected.get("university"))
    else:
        others = [n for n in other_universities if len(plain(n).split()) >= 2 and _has(re.sub(r"^the ", "", plain(n)), normal)]
        row("university", "University", expected.get("university"), DIFFERENT if others else NOT_FOUND, max(others, key=len) if others else None)

    programme = plain(expected.get("programme"))
    stated = _labelled(text, r"programme(?:\s+of\s+study)?|program(?:\s+of\s+study)?|course(?:\s+title)?|degree(?:\s+programme)?", r"[^\n]{4,120}", re.I) if re.search(r"(?:programme|program|course|degree)[^\n:]{0,20}:", text, re.I) else None
    core = [w for w in programme.split() if w not in ("bsc", "ba", "msc", "ma", "phd", "bachelor", "master", "of", "in", "and", "the", "degree", "hons", "science", "arts")] or programme.split()
    share = sum(1 for w in core if _has(w, plain(stated) if stated else normal)) / len(core) if core else 0
    row("programme", "Course or programme", expected.get("programme"),
        MATCH if programme and (_has(programme, normal) or stated and share == 1) else NOT_FOUND if not programme or not stated and share < 1 else PARTLY if share >= .5 or not stated else DIFFERENT, stated)
    return rows


def suggestions(text):
    """Admission details read from the letter. Staff see where each came from and can correct it; nothing is guessed."""
    found = {}
    for key, labels in (("decision_date", r"(?<![a-z] )date(?:\s+of\s+(?:issue|offer|letter))?|(?:letter|offer)\s+date|issued(?:\s+on)?"),
                        ("programme_start_date", r"(?:programme|program|course|semester|term|study)\s+(?:start|commencement|begins?|starts?)(?:\s+date)?(?:\s+on)?|start\s+date|commenc\w+\s+(?:on|date)|classes\s+begin(?:\s+on)?")):
        options = dates(_labelled(text, labels, _DATE) or "")
        if len(options) == 1:
            found[key] = options[0].isoformat()
    if "decision_date" not in found:  # letters usually carry their date alone on a line near the top
        for line in text.splitlines()[:25]:
            if re.fullmatch(_DATE, line.strip()):
                options = dates(line)
                if len(options) == 1:
                    found["decision_date"] = options[0].isoformat()
                break
    reference = _labelled(text, r"(?:our|your|offer|admission|letter)\s+(?:ref(?:erence)?|no|number)\.?(?:\s+(?:no|number)\.?)?|ref(?:erence)?(?:\s+(?:no|number))?\.?|(?:student|applicant|application)\s+(?:id|no|number)\.?",
                          r"[A-Z0-9][A-Z0-9/\-.]{3,40}")
    if reference and re.search(r"\d", reference) and not _OWN_REFERENCE.fullmatch(reference):
        found["university_reference"] = reference.rstrip(".")
    if re.search(r"\bconditional\s+(?:offer|admission)|subject\s+to\s+(?:the\s+following|receipt|meeting)|conditions?\s+of\s+(?:offer|admission)", text, re.I) and \
            not re.search(r"\bunconditional\b", text, re.I):
        found["conditional"] = True
    return found


def own_references(text):
    """Our own application references written in the letter, in their stored form."""
    out = []
    for m in _OWN_REFERENCE.finditer(text):
        digits = re.sub(r"[^0-9A-F]", "", m.group(0).upper()[3:])
        out.append(f"ASB-{digits[:6]}-{digits[6:]}")
    return list(dict.fromkeys(out))


def differences(rows):
    """Labels of identity details that are different in the letter. A readable letter without the student's name counts too."""
    readable = any(r["found"] or r["result"] == MATCH for r in rows)
    return [r["label"] for r in rows if r["key"] in IDENTITY and (r["result"] == DIFFERENT or r["key"] == "name" and r["result"] == NOT_FOUND and readable)]


# ---- visa progress ------------------------------------------------------------------------------------
def visa_row(db, application_id):
    return db.execute("SELECT * FROM student_visa_progress WHERE application_id=?", (application_id,)).fetchone()


def set_visa(db, application_id, status, reported_by, note=None, actor=None):
    """Record a step with who said so. Returns False when nothing changed."""
    current = visa_row(db, application_id)
    if current and current["status"] == status and current["reported_by"] == reported_by:
        return False
    db.execute("""INSERT INTO student_visa_progress(application_id, status, reported_by) VALUES(?,?,?)
                  ON CONFLICT(application_id) DO UPDATE SET status=excluded.status, reported_by=excluded.reported_by, updated_at=CURRENT_TIMESTAMP""",
               (application_id, status, reported_by))
    db.execute("INSERT INTO student_visa_progress_history(application_id, status, reported_by, note, actor_user_id) VALUES(?,?,?,?,?)",
               (application_id, status, reported_by, note, actor))
    return True


def log(db, application_id, upload_id, action, detail, actor):
    db.execute("INSERT INTO admission_letter_history(application_id, upload_id, action, detail, actor_user_id) VALUES(?,?,?,?,?)",
               (application_id, upload_id, action, (detail or "")[:1000], actor))
