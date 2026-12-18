"""Student journey (v17): passport and visa status, the journey tracker, and the v17 database migration.

The rules are pure functions (no Flask); ``migrate`` is the only part that touches the database.

* Every application: a passport is uploaded before it is submitted. A student visa is optional and follows the offer (v26.1).
* Both: they are needed before the university part is prepared or sent; the funding part never waits for them (v25).
* Education Funding: never asked (v25).
* Passport and visa answers belong to the student, not to the application form, so they can be updated
  at any time, including after submission.
* A stage is shown as done only when something was actually recorded. A student's own answer never turns
  into an approval: the travel stage is complete only after staff accept the uploaded copies.
"""
from datetime import date

# The only address used wherever passport or visa assistance is offered.
TRAVEL_SERVICE_URL = "https://globaltraveldocumentation.co.ke/"

PASSPORT_VALID, PASSPORT_IN_PROGRESS, PASSPORT_NONE = "I have a valid passport", "My passport application is in progress", \
    "I do not have a valid passport yet"
PASSPORT_STATUSES = (PASSPORT_VALID, PASSPORT_IN_PROGRESS, PASSPORT_NONE)
VISA_ISSUED, VISA_IN_PROGRESS, VISA_NONE, VISA_NOT_NEEDED = "I have a student visa", "My student visa application is in progress", \
    "I do not have a student visa yet", "I do not need a visa for my study destination"
VISA_STATUSES = (VISA_ISSUED, VISA_IN_PROGRESS, VISA_NONE, VISA_NOT_NEEDED)

# v18: the one question students answer. Each answer sets both statuses; "later" keeps what is already known.
ANSWERS = (("both", "Yes, I have both."), ("passport_only", "I have a passport but not a student visa."),
           ("visa_only", "I have a student visa but need a passport."), ("need_both", "I need assistance with both."),
           ("later", "I will provide the documents later."))
ANSWER_STATUSES = {"both": (PASSPORT_VALID, VISA_ISSUED), "passport_only": (PASSPORT_VALID, VISA_NONE),
                   "visa_only": (PASSPORT_NONE, VISA_ISSUED), "need_both": (PASSPORT_NONE, VISA_NONE)}

FINAL_PREPARATION, FINAL_COMPLETED = "Preparation for International Study", "Application Completed"
FINAL_STAGES = (FINAL_PREPARATION, FINAL_COMPLETED)

SUBMISSION_CHANNELS = ("University online application portal", "Email to the admissions office", "National or central admissions system",
                       "Authorized representative of the university", "Courier or in person")
COMMUNICATION_CHANNELS = ("Email", "Phone", "Online portal", "Letter", "Meeting")
ASSESSMENT_ITEMS = (("qualifications", "Academic qualifications reviewed"), ("requirements", "Programme requirements checked"),
                    ("documents", "Supporting documents checked"), ("suitability", "University suits the student's profile"),
                    ("materials", "Application materials prepared"))
ASSESSMENT_VALUES = ("Not checked", "Yes", "Needs attention")


def passport_expired(expiry, today=None):
    try:
        return date.fromisoformat(expiry or "") < (today or date.today())
    except ValueError:
        return False


def travel_view(row, document_keys=(), today=None):
    """What the pages need to know. An uploaded copy counts as "has one" when the question is unanswered."""
    passport = (row["passport_status"] if row else None) or (PASSPORT_VALID if "passport" in document_keys else None)
    visa = (row["visa_status"] if row else None) or (VISA_ISSUED if "student_visa" in document_keys else None)
    expiry = row["passport_expiry"] if row else None
    expired = passport == PASSPORT_VALID and passport_expired(expiry, today)
    need_passport = passport == PASSPORT_NONE or expired
    need_visa = visa == VISA_NONE
    answer = (row["answer"] if row else None) or {
        (True, True): "both", (True, False): "passport_only", (False, True): "visa_only", (False, False): "need_both",
    }.get((passport == PASSPORT_VALID, visa == VISA_ISSUED)) if passport and visa and visa != VISA_NOT_NEEDED else (row["answer"] if row else None)
    later = answer == "later" and not (need_passport or need_visa)
    return {"passport": passport, "visa": visa, "passport_expiry": expiry, "expired": expired,
            "passport_country": row["passport_country"] if row else None,
            "visa_country": row["visa_country"] if row else None, "visa_expiry": row["visa_expiry"] if row else None,
            "case": "both" if need_passport and need_visa else "passport" if need_passport else "visa" if need_visa else "later" if later else None,
            "answer": answer, "has_passport": passport == PASSPORT_VALID, "has_visa": visa == VISA_ISSUED,
            "answered": bool(answer or (passport and visa)), "updated_at": row["updated_at"] if row else None}


def travel_ready(travel, accepted_keys):
    """True only when staff accepted the passport copy, and the visa copy where a visa is needed."""
    return ("passport" in accepted_keys and not travel["expired"]
            and ("student_visa" in accepted_keys or travel["visa"] == VISA_NOT_NEEDED))


# ---------------------------------------------------------------------------
# Journey tracker
# ---------------------------------------------------------------------------
DONE, NOW, NEXT, ENDED = "done", "now", "next", "ended"
_PREPARING = ("Preparing University Application", "Submitted to University", "University Decision Pending")
_ACCEPTED = ("Accepted by University", "Admission Approved")
_REFUSED = ("Rejected by University", "Admission Declined")
_FUNDING_DECIDED = ("Approved", "Declined", "Disbursement Pending", "Disbursed")


def stages(application, *, admission, funding, profile_done, university, travel=None, accepted_keys=(), dates=None):
    """(main, funding track). Each is an ordered list of dicts with key, title, state, text and date.

    University placement and Both: the main list is the placement. Both also has a separate funding track, so the
    two decisions are never mixed. Education Funding: one list, without any passport or visa stage.
    """
    dates = dates or {}

    def stage(key, title, state, text):
        return {"key": key, "title": title, "state": state, "text": text, "date": (dates.get(key) or "")[:10]}

    status = application["status"] if application else None
    submitted = status not in (None, "Draft")
    closed = status in ("Withdrawn", "Closed", "Rejected")
    adm = (application["admission_status"] if application else None) if admission else None
    fund = (application["funding_status"] if application else None) if funding else None
    final = application["final_stage"] if application else None
    offer, refused = adm in _ACCEPTED, adm in _REFUSED
    preparing = adm in _PREPARING
    waiting_for_student = status in ("Additional Information Required", "Documents Required")
    assessed = submitted and (fund in _FUNDING_DECIDED or fund == "Eligible" or application["verification_status"] == "Verified")
    track = _funding_track(stage, fund, assessed and not closed, admission) if funding else []

    out = [stage("account", "Account Created", DONE, "Your account is ready."),
           stage("profile", "Profile Completed", DONE if profile_done or submitted else NOW,
                 "Your personal and academic details are saved." if profile_done or submitted
                 else "Add your personal details and academic background.")]
    if admission:
        out.append(stage("university", "University Selected", DONE if university else NOW,
                         f"You chose {university}." if university else "Choose the university and programme you want."))
    out.append(stage("submitted", "Application Submitted", DONE if submitted else NEXT,
                     "Africa ScholarBridge has your application." if submitted
                     else "Complete the form and submit it to Africa ScholarBridge."))
    reviewed = (submitted and (preparing or offer or refused)) if admission else assessed
    out.append(stage("review", "Under Review", DONE if reviewed else (NOW if submitted and not closed else NEXT),
                     "Our team has reviewed your application." if reviewed
                     else "Our team needs something from you. See your next steps." if waiting_for_student
                     else "Our team checks your answers, qualifications and documents."))
    if admission:
        text = {"Preparing University Application": "We are preparing your application for the university. It has not been sent yet.",
                "Submitted to University": "Your application has been sent to the university.",
                "University Decision Pending": "The university has your application. We are waiting for its decision.",
                }.get(adm, "We prepared your application and sent it to the university." if offer or refused
                      else "After the review, we prepare your application and send it to the university.")
        out.append(stage("processing", "Admission Processing",
                         DONE if offer or refused else (NOW if preparing and not closed else NEXT), text))
        if refused:
            out.append(stage("offer", "University Decision Received", ENDED, "The university did not offer a place this time. See the options below."))
        elif adm == "Applicant Withdrawn":
            out.append(stage("offer", "University Application Withdrawn", ENDED, "This university application was withdrawn."))
        else:
            travel = travel or travel_view(None)
            ready = travel_ready(travel, accepted_keys)
            out += [stage("offer", "Admission Offer Received", DONE if offer else NEXT,
                          "The university has offered you a place." if offer
                          else "We tell you as soon as the university makes its decision."),
                    stage("travel", "Passport and Visa Preparation", DONE if offer and ready else (NOW if offer and not closed else NEXT),
                          "Your travel documents are on file." if offer and ready
                          else "Arrange your passport and student visa, and update your progress here." if offer
                          else "After an offer, you arrange your student visa and add a copy here."),
                    stage("final", "Completed", DONE if final == FINAL_COMPLETED else NOW if final == FINAL_PREPARATION else NEXT,
                          "Your application is complete. We wish you success in your studies." if final == FINAL_COMPLETED
                          else "Final arrangements before you travel and start your studies.")]
    else:
        out += track
        track = []
    for items in (out, track):
        if closed and final != FINAL_COMPLETED:
            for s in items:
                if s["state"] == NOW:
                    s["state"] = NEXT
    if not submitted:  # Before submission only the first open stage is the current one.
        seen = False
        for s in out:
            if s["state"] in (NOW, NEXT):
                s["state"] = NEXT if seen else NOW
                seen = True
    return out, track


def _funding_track(stage, fund, assessing, separate):
    items = [stage("assessment", "Funding Assessment", DONE if fund in _FUNDING_DECIDED else NOW if assessing else NEXT,
                   "We have assessed your funding request." if fund in _FUNDING_DECIDED
                   else "We are assessing your funding request." if assessing
                   else "We assess your funding request after checking your details." +
                        (" This is separate from the university's decision." if separate else ""))]
    if fund == "Declined":
        return items + [stage("funded", "Funding Decision Received", ENDED, "Funding was not awarded in this round.")]
    approved = fund in ("Approved", "Disbursement Pending", "Disbursed")
    return items + [
        stage("funded", "Funding Approved", DONE if approved else NEXT,
              "Your funding request is approved." if approved else "Shown only when funding has been approved for you."),
        stage("payment", "Funding Disbursement", DONE if fund == "Disbursed" else NOW if approved else NEXT,
              "Your funding has been paid." if fund == "Disbursed"
              else "Your payment is being processed." if fund == "Disbursement Pending"
              else "Your payment is arranged in the disbursement period, from funds received." if approved
              else "Approved funding is paid in the disbursement period of your cycle.")]


# v25: one plain status for the university part. Each one needs a recorded event; none is ever assumed.
PLACEMENT_STATUSES = ("Draft", "Submitted to Africa ScholarBridge", "Under Review", "Prepared for University", "Submitted to University",
                      "University Decision Received", "Admission Letter Verified", "Completed")


def placement_status(application, letter_verified=False):
    """Position in PLACEMENT_STATUSES, worked out from what staff recorded. None when there is no university part."""
    adm = application["admission_status"] if application else None
    if not adm:
        return None
    if application["status"] == "Draft":
        return "Draft"
    if adm == "Applicant Withdrawn" or application["status"] == "Withdrawn":
        return "Withdrawn"
    if application["final_stage"] == FINAL_COMPLETED:
        return "Completed"
    if adm in _ACCEPTED and letter_verified:
        return "Admission Letter Verified"
    if adm in _ACCEPTED + _REFUSED:
        return "University Decision Received"
    if adm in ("Submitted to University", "University Decision Pending"):
        return "Submitted to University"
    if adm == "Preparing University Application":
        return "Prepared for University"
    if adm == "Submitted" and application["status"] == "Submitted":
        return "Submitted to Africa ScholarBridge"
    return "Under Review"


# Heading of a stage the student still has to do, so that it never sounds finished.
TO_DO_TITLES = {"profile": "Complete your student profile", "university": "Choose your university",
                "submitted": "Submit your application"}


def current_stage(items):
    """The stage named in the heading: the earliest current one, otherwise the last completed or ended one."""
    for i, s in enumerate(items, 1):
        if s["state"] == NOW:
            return dict(s, number=i, title=TO_DO_TITLES.get(s["key"], s["title"]))
    past = [(i, s) for i, s in enumerate(items, 1) if s["state"] in (DONE, ENDED)]
    return dict(past[-1][1], number=past[-1][0])


# ---------------------------------------------------------------------------
# Database (additive and safe to run on every start)
# ---------------------------------------------------------------------------
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS student_travel_status (
        student_id INTEGER PRIMARY KEY REFERENCES students(id) ON DELETE CASCADE,
        passport_status TEXT, passport_country TEXT, passport_expiry TEXT,
        visa_status TEXT, visa_country TEXT, visa_expiry TEXT,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS student_travel_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        change TEXT NOT NULL, note TEXT, actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS application_university_preferences (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        rank INTEGER NOT NULL CHECK(rank IN (2,3)),
        university_id INTEGER NOT NULL REFERENCES universities(id),
        programme TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(application_id, rank), UNIQUE(application_id, university_id))""",
    """CREATE TABLE IF NOT EXISTS admission_assessments (
        application_id INTEGER PRIMARY KEY REFERENCES student_applications(id) ON DELETE CASCADE,
        items_json TEXT NOT NULL DEFAULT '{}', note TEXT,
        updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS university_submissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        university_id INTEGER REFERENCES universities(id), programme TEXT,
        submitted_on TEXT NOT NULL, channel TEXT NOT NULL, university_reference TEXT, note TEXT,
        evidence_stored_name TEXT, evidence_original_name TEXT,
        recorded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS university_communications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        direction TEXT NOT NULL CHECK(direction IN ('Sent','Received')), channel TEXT NOT NULL,
        happened_on TEXT NOT NULL, summary TEXT NOT NULL,
        recorded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS university_admission_letters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        decision_id INTEGER REFERENCES university_admission_decisions(id) ON DELETE CASCADE,
        university_id INTEGER REFERENCES universities(id),
        stored_name TEXT NOT NULL, original_name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active','Replaced','Withdrawn')), status_reason TEXT,
        uploaded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
    """CREATE TABLE IF NOT EXISTS student_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        sender TEXT NOT NULL CHECK(sender IN ('student','staff')),
        sender_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        body TEXT NOT NULL, read_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)""",
    "CREATE INDEX IF NOT EXISTS idx_student_messages ON student_messages(student_id, id)",
    "CREATE INDEX IF NOT EXISTS idx_university_submissions ON university_submissions(application_id)",
    "CREATE INDEX IF NOT EXISTS idx_university_letters ON university_admission_letters(application_id)",
)
COLUMNS = {"student_applications": {"final_stage": "TEXT", "final_stage_at": "TEXT",
                                    "travel_requested_at": "TEXT",  # v18: staff asked for passport and visa before an offer
                                    "document_rules": "INTEGER"},   # v18: rules in force when submitted (empty = earlier rules)
           "student_travel_status": {"answer": "TEXT"},
           "university_admission_decisions": {"university_id": "INTEGER REFERENCES universities(id)"}}


def migrate(cur):
    """v17: new tables and columns only. No existing row is changed."""
    for statement in SCHEMA:
        cur.execute(statement)
    for table, columns in COLUMNS.items():
        existing = {r[1] for r in cur.execute(f"PRAGMA table_info({table})").fetchall()}
        for name, definition in columns.items():
            if name not in existing:
                cur.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
