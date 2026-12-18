"""Application pathways, the selection-based academic form, conditional document
requirements and component (admission / funding) statuses.

Pure functions only - no Flask or database access - so the rules can be unit tested.

Database pathway codes are unchanged for backward compatibility:
    'international' -> University Admission   (the earlier "International Studies" pathway)
    'funding'       -> Education Funding
    'both'          -> University Admission + Education Funding
"""
import re
from datetime import date

PATHWAYS = {
    "international": {
        "slug": "admission", "title": "Apply for University Admission", "short": "University Admission",
        "description": "Choose a university anywhere in the world and apply for an undergraduate, master's or PhD place.",
        "admission": True, "funding": False,
    },
    "funding": {
        "slug": "funding", "title": "Apply for Education Funding", "short": "Education Funding",
        "description": "Request support with tuition, accommodation, learning materials and other education costs. Students already enrolled at a university can apply too.",
        "admission": False, "funding": True,
    },
    "both": {
        "slug": "both", "title": "Apply for Both", "short": "University Admission + Education Funding",
        "description": "Apply to study at your preferred university and request education funding through one connected application process.",
        "admission": True, "funding": True,
    },
}
SLUG_TO_CODE = {v["slug"]: k for k, v in PATHWAYS.items()}
PATHWAY_ORDER = ("international", "funding", "both")


def has_admission(pathway):
    return PATHWAYS.get(pathway, {}).get("admission", False)


def has_funding(pathway):
    return PATHWAYS.get(pathway, {}).get("funding", False)


def pathway_label(pathway):
    return PATHWAYS.get(pathway, {}).get("short", pathway or "")


# ---------------------------------------------------------------------------
# Steps
# ---------------------------------------------------------------------------
STEP_TITLES = {
    "personal": "Personal Information",
    "academic": "Academic Background",
    "choices": "University and Programme Preferences",
    "funding": "Funding Requirements",
    "documents": "Supporting Documents",
    "disbursement": "Bank or Mobile Money Details",
    "review": "Review and Submission",
}
# v16: applicants see at most six stages. The payment-details page belongs to the Funding Requirements stage.
STAGE_PARENT = {"disbursement": "funding"}


def steps_for(pathway):
    """Ordered list of (key, title) of the application pages for a pathway.

    Only the pages that apply are included: university questions never appear in a funding-only application
    and funding questions never appear in an admission-only application.
    """
    keys = ["personal", "academic"]
    if has_admission(pathway):
        keys.append("choices")
    if has_funding(pathway):
        keys += ["funding", "disbursement"]
    keys += ["documents", "review"]
    return [(k, STEP_TITLES[k]) for k in keys]


def stage_of(step_key):
    return STAGE_PARENT.get(step_key, step_key)


def stages_for(pathway):
    """The stages shown to the applicant: Both = 6, University Admission = 5, Education Funding = 5."""
    return [(k, t) for k, t in steps_for(pathway) if k not in STAGE_PARENT]


# ---------------------------------------------------------------------------
# Academic Background (v8): eight current education levels, each with its own questions
# ---------------------------------------------------------------------------
EDUCATION_LEVELS = ["Secondary School Completed", "Certificate", "Diploma", "Undergraduate Degree",
                    "Postgraduate Diploma", "Master's Degree", "Doctorate (PhD)", "Other"]
# Unambiguous renames of levels saved by earlier releases. "High School" and "Vocational / Technical"
# are deliberately NOT mapped (they could mean several v8 levels); the applicant re-selects.
LEGACY_LEVEL_MAP = {
    "Undergraduate/Bachelor's": "Undergraduate Degree",
    "Undergraduate / Bachelor's Degree": "Undergraduate Degree",
    "Master's": "Master's Degree",
    "PhD/Doctorate": "Doctorate (PhD)",
    "PhD / Doctorate": "Doctorate (PhD)",
}

YES_NO_AWAITING_CERT = ["Yes", "No", "Awaiting certificate"]
STUDY_STATUS = ["Currently studying", "Completed", "Temporarily withdrawn", "Discontinued"]
STUDY_STATUS_NOT_ENROLLED = ["Currently studying", "Completed", "Not yet enrolled", "Temporarily withdrawn"]

# Question kinds: text, country, year, select. Keys are shared across levels where the meaning is the
# same (institution name, country, programme...), so answers stay with the applicant's profile.
# Each question: (key, label, kind, options, required)
_INST, _COUNTRY, _PROG = "Current or Previous Institution", "Current Institution Country", "Current Course or Programme"
LEVEL_QUESTIONS = {
    "Secondary School Completed": [
        (_INST, "Name of secondary school", "text", None, True),
        (_COUNTRY, "Country where you studied", "country", None, True),
        ("Secondary School Qualifications", "Secondary school qualification", "select",
         ["KCSE", "IGCSE", "GCSE", "WAEC", "WASSCE", "Other"], True),
        ("Year Completed", "Year completed", "year", None, True),
        ("Overall Grade", "Overall grade/result", "text", None, False),
        ("Certificate Available", "Do you have your examination certificate?", "select", YES_NO_AWAITING_CERT, True),
        ("Results Available", "Are your results available?", "select", ["Yes", "No", "Awaiting results"], True),
    ],
    "Certificate": [
        (_PROG, "Certificate programme/course", "text", None, True),
        (_INST, "Institution name", "text", None, True),
        (_COUNTRY, "Country of institution", "country", None, True),
        ("Year Started", "Year started", "year", None, True),
        ("Programme Completed", "Have you completed the programme?", "select", ["Yes", "No", "Currently studying"], True),
        ("Completion Year", "Year completed or expected completion", "year", None, True),
        ("Certificate Available", "Do you have your certificate?", "select", YES_NO_AWAITING_CERT, True),
    ],
    "Diploma": [
        (_PROG, "Diploma programme/course", "text", None, True),
        (_INST, "Institution name", "text", None, True),
        (_COUNTRY, "Country of institution", "country", None, True),
        ("Current Year of Study", "Current year of study", "select",
         ["Year 1", "Year 2", "Year 3", "Year 4", "Other", "Not applicable"], True),
        ("Year Started", "Year started", "year", None, True),
        ("Study Status", "Study status", "select", STUDY_STATUS, True),
        ("Completion Year", "Expected or actual completion year", "year", None, True),
        ("Certificate Available", "Do you have your diploma certificate?", "select",
         YES_NO_AWAITING_CERT + ["Not applicable"], True),
    ],
    "Undergraduate Degree": [
        (_PROG, "Degree programme/course", "text", None, True),
        (_INST, "Institution/university name", "text", None, True),
        (_COUNTRY, "Country of institution", "country", None, True),
        ("Current Year of Study", "Current year of study", "select",
         ["Year 1", "Year 2", "Year 3", "Year 4", "Year 5", "Other", "Not applicable"], True),
        ("Year Started", "Year started", "year", None, True),
        ("Study Status", "Study status", "select", STUDY_STATUS, True),
        ("Completion Year", "Expected or actual graduation year", "year", None, True),
        ("Previous Qualification", "Previous qualification", "select",
         ["KCSE", "IGCSE/GCSE", "WAEC/WASSCE", "Certificate", "Diploma", "Other"], True),
    ],
    "Postgraduate Diploma": [
        (_PROG, "Postgraduate diploma programme", "text", None, True),
        (_INST, "Institution/university name", "text", None, True),
        (_COUNTRY, "Country of institution", "country", None, True),
        ("Previous Qualification", "Previous undergraduate qualification", "select",
         ["Bachelor's Degree", "Equivalent professional qualification", "Other"], True),
        ("Previous Degree Programme", "Previous degree programme", "text", None, True),
        ("Previous Degree University", "University that awarded the previous degree", "text", None, True),
        ("Previous Degree Year", "Year previous degree was completed", "year", None, True),
        ("Study Status", "Current study status", "select", STUDY_STATUS_NOT_ENROLLED, True),
        ("Completion Year", "Expected or actual completion year", "year", None, True),
    ],
    "Master's Degree": [
        (_PROG, "Master's programme/course", "text", None, True),
        (_INST, "Institution/university name", "text", None, True),
        (_COUNTRY, "Country of institution", "country", None, True),
        ("Previous Degree Programme", "Previous undergraduate degree", "text", None, True),
        ("Previous Degree University", "University that awarded the undergraduate degree", "text", None, True),
        ("Previous Degree Year", "Year undergraduate degree was completed", "year", None, True),
        ("Current Year of Study", "Current year of study", "select",
         ["Year 1", "Year 2", "Year 3", "Other", "Not applicable"], True),
        ("Study Status", "Study status", "select", STUDY_STATUS_NOT_ENROLLED, True),
        ("Completion Year", "Expected or actual graduation year", "year", None, True),
    ],
    "Doctorate (PhD)": [
        ("Research / Study Focus", "Research field", "text", None, True),
        (_PROG, "PhD programme/title", "text", None, True),
        (_INST, "Institution/university name", "text", None, True),
        (_COUNTRY, "Country of institution", "country", None, True),
        ("Previous Degree Programme", "Previous Master's qualification", "text", None, True),
        ("Previous Degree University", "University that awarded the Master's degree", "text", None, True),
        ("Previous Degree Year", "Year Master's degree was completed", "year", None, True),
        ("Research Status", "Research status", "select",
         ["Not yet started", "Coursework", "Research in progress", "Thesis submitted", "Completed"], True),
        ("Completion Year", "Expected or actual completion year", "year", None, True),
    ],
    "Other": [
        ("Other Education Level", "Specify your education level", "text", None, True),
        (_PROG, "Qualification or programme", "text", None, True),
        (_INST, "Institution name", "text", None, True),
        (_COUNTRY, "Country of institution", "country", None, True),
        ("Study Status", "Study status", "select", STUDY_STATUS + ["Not yet enrolled"], True),
        ("Year Started", "Year started", "year", None, True),
        ("Completion Year", "Expected or actual completion year", "year", None, True),
    ],
}
# Every key the v8 academic form can write (used to clear answers of other levels on save).
ACADEMIC_KEYS = sorted({q[0] for qs in LEVEL_QUESTIONS.values() for q in qs})
ACADEMIC_FIELDS = ["Education Level"] + ACADEMIC_KEYS
# Answers saved by earlier releases' academic forms; kept on record and shown as earlier answers.
RETIRED_ACADEMIC_FIELDS = ("Institution Status", "Current Institution Campus", "Field of Study",
                           "Expected Graduation Year", "Admission Status", "Institution Not Listed")
INTAKE_MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                 "November", "December", "Flexible / Not decided"]
_LEVEL_SLUGS = {level: re.sub(r"[^a-z0-9]+", "-", level.lower()).strip("-") for level in EDUCATION_LEVELS}


def normalise_level(value):
    return LEGACY_LEVEL_MAP.get(value, value)


def level_slug(level):
    return _LEVEL_SLUGS.get(level, "")


def year_options(today=None):
    """Years for academic year dropdowns: the next 8 years down to 1960 (newest first)."""
    year = (today or date.today()).year
    return [str(y) for y in range(year + 8, 1959, -1)]


def intake_year_options(today=None):
    year = (today or date.today()).year
    return [str(y) for y in range(year, year + 4)]


def level_questions(level):
    return LEVEL_QUESTIONS.get(normalise_level(level or ""), [])


def relevant_academic_fields(level):
    return ["Education Level"] + [q[0] for q in level_questions(level)]


def required_academic_fields(data, pathway=None):
    if normalise_level(data.get("Education Level") or "") not in EDUCATION_LEVELS:
        return ["Education Level"]
    return ["Education Level"] + [q[0] for q in level_questions(data.get("Education Level")) if q[4]]


def academic_rows(data):
    """(label, value) pairs of the current academic answers for review screens."""
    level = normalise_level(data.get("Education Level") or "")
    rows = [("Current level of education", level)]
    return rows + [(label, data.get(key, "")) for key, label, _k, _o, _r in level_questions(level)]


def academic_label(level, key):
    for q in level_questions(level):
        if q[0] == key:
            return q[1]
    return key


def validate_academic(data, today=None, countries=None):
    """User-facing errors for the selected level's answers (only visible questions are checked)."""
    errors = []
    level = normalise_level(data.get("Education Level") or "")
    years = set(year_options(today))
    this_year = (today or date.today()).year
    for key, label, kind, options, _required in level_questions(level):
        value = data.get(key)
        if not value:
            continue
        if kind == "select" and value not in options:
            errors.append(f"Select a valid option for “{label}”.")
        elif kind == "year" and value not in years:
            errors.append(f"Select a valid year for “{label}”.")
        elif kind == "country" and countries is not None and value not in countries:
            errors.append(f"Select a valid country for “{label}”.")
    def year(key):
        v = data.get(key)
        return int(v) if v and v.isdigit() and key in relevant_academic_fields(level) else None
    started, completed = year("Year Started"), year("Completion Year")
    if started and completed and completed < started:
        errors.append("The completion year cannot be before the year you started.")
    if started and started > this_year:
        errors.append("The year you started cannot be in the future.")
    for key in ("Year Completed", "Previous Degree Year"):
        y = year(key)
        if y and y > this_year:
            errors.append(f"“{academic_label(level, key)}” cannot be in the future.")
    status = data.get("Study Status") or data.get("Programme Completed")
    if completed and status in ("Completed", "Yes") and completed > this_year:
        errors.append("You selected Completed, so the completion year cannot be in the future.")
    return errors


# ---------------------------------------------------------------------------
# Funding information (structured; the two essay fields are retired)
# ---------------------------------------------------------------------------
FUNDING_FIELDS = ["Type of Financial Assistance Requested", "Other Funding Purpose", "Preferred Study Level",
                  "Study Destination", "Amount Requested", "Currency",
                  "Household Financial Situation", "Main Source of Financial Support",
                  "Parent/Guardian Occupation (optional)", "Number of Household Dependants",
                  "Annual Household Income (optional)", "Funding Already Received",
                  "Existing Scholarships or Sponsorships"]
FUNDING_REQUIRED = ["Type of Financial Assistance Requested", "Household Financial Situation"]
RETIRED_FUNDING_FIELDS = ("Reason for Requesting Funding", "Personal Statement / Education and Funding Goals")
# v18: the purpose is chosen with tick boxes and stored as a comma-separated list under the original key.
FUNDING_PURPOSES = ["Tuition fees", "Accommodation", "Learning materials", "Living expenses", "Full education support", "Other"]
LEGACY_PURPOSES = {"University Tuition Support": "Tuition fees", "Undergraduate Education Funding": "Tuition fees",
                   "Postgraduate Education Funding": "Tuition fees", "Technical and Vocational Education Funding": "Tuition fees",
                   "Accommodation Assistance": "Accommodation", "Books and Learning Materials": "Learning materials",
                   "Full Sponsorship": "Full education support", "Partial Sponsorship": "Other", "Bursary Support": "Other",
                   "Research Funding": "Other", "General Education Grant": "Other"}
STUDY_LEVELS = ["Certificate", "Diploma", "Bachelor's Degree", "Master's Degree", "Doctoral Degree", "Other"]
LEGACY_STUDY_LEVELS = {"Undergraduate / Bachelor's Degree": "Bachelor's Degree", "PhD / Doctorate": "Doctoral Degree"}
EDUCATION_STATUS = ["Secondary school student", "Completed secondary school", "College student", "University student",
                    "Graduated", "Other"]


def purposes(value):
    """Ticked purposes from a stored value or a list of submitted values."""
    values = value if isinstance(value, (list, tuple)) else (value or "").split(", ")
    chosen = {LEGACY_PURPOSES.get(v, v) for v in values}
    return [p for p in FUNDING_PURPOSES if p in chosen]


def funding_fields_for(pathway, country):
    """Only the questions that apply: level and destination are already known from a university choice, and the
    income bands are in Kenyan shillings."""
    hidden = set()
    if has_admission(pathway):
        hidden |= {"Preferred Study Level", "Study Destination"}
    if country != "Kenya":
        hidden.add("Annual Household Income (optional)")
    return [f for f in FUNDING_FIELDS if f not in hidden]


FUNDING_CHOICES = {
    "Preferred Study Level": STUDY_LEVELS,
    "Household Financial Situation": ["Very low income", "Low income", "Lower-middle income", "Middle income",
                                      "Upper-middle income", "High income", "Prefer not to say"],
    "Main Source of Financial Support": ["Parent(s)/Guardian(s)", "Personal employment income",
                                         "Self-employment/business", "Spouse/Partner", "Family members/Relatives",
                                         "Government assistance", "Scholarship/Bursary/Grant", "Employer sponsorship",
                                         "Other", "Prefer not to say"],
    "Parent/Guardian Occupation (optional)": ["Agriculture/Farming", "Business/Self-employed", "Formal employment",
                                              "Public service", "Education", "Healthcare", "Transport",
                                              "Skilled trade/Technical work", "Casual labour", "Unemployed", "Retired",
                                              "Other", "Prefer not to say"],
    "Number of Household Dependants": ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10 or more"],
    "Annual Household Income (optional)": ["Below KES 100,000", "KES 100,000–299,999", "KES 300,000–599,999",
                                           "KES 600,000–999,999", "KES 1,000,000–1,999,999", "KES 2,000,000 or more",
                                           "Prefer not to say"],
    "Funding Already Received": ["No funding received", "Partial funding received", "Full funding received",
                                 "Funding application pending"],
    "Existing Scholarships or Sponsorships": ["No existing scholarship or sponsorship", "Scholarship received",
                                              "Bursary received", "Grant received", "Employer sponsorship",
                                              "Government sponsorship", "Other sponsorship"],
}


# ---------------------------------------------------------------------------
# Conditional supporting documents
# ---------------------------------------------------------------------------
REQUIRED, OPTIONAL, NOT_APPLICABLE = "Required", "Optional", "Not applicable"
WHEN_AVAILABLE = "When available"  # passport and visa before the travel stage: never blocks submission
FOR_PLACEMENT = "For university placement"  # v25, Both: needed before the placement part moves on, never for funding
AT_THIS_STAGE = "Required at this stage"  # v18: passport and visa once the placement reaches the travel stage
DOCUMENT_CATALOGUE = {
    # v13: the national ID is uploaded as two separate documents, each reviewed on its own.
    "national_id_front": ("National Identity Card — Front Side",
                          "Upload a clear image or PDF of the front side of your national identity card. "
                          "No national ID yet? Upload your birth certificate here."),
    "national_id_back": ("National Identity Card — Back Side",
                         "Upload a clear image or PDF of the back side of your national identity card. "
                         "If you used a birth certificate, upload its second page or the same file again."),
    # Single-file national ID uploaded before v13: kept and shown, no longer requested.
    "national_id": ("National Identity Card (earlier single upload)", "Uploaded before front and back sides were separate."),
    "kcse_certificate": ("Academic Certificate",
                         "Your KCSE, WASSCE, IGCSE, diploma or degree certificate, or your results slip. "
                         "Combine several pages into one PDF."),
    "academic_transcript": ("Academic Transcript",
                            "Your marks or grades for each year or semester, from your college or university."),
    "admission_letter": ("Upload University Admission Letter",
                         "If you have already received an admission letter, upload it here. You can continue your "
                         "application without this document if you have not yet secured admission."),
    "passport": ("Passport", "A clear photo or scan of the whole page with your photograph, including the two lines at the bottom. "
                 "A Temporary Passport Assistance Record from GTDC is also accepted for review."),
    "photograph": ("Recent Photograph of Yourself",
                   "A clear photograph of your face, taken recently."),
    "student_visa": ("Student Visa", "Not needed to apply. Add it when you have one, usually after a university has offered you a place. A clear photo, scan or PDF of your whole student visa. "
                     "A Temporary Visa Assistance Record from GTDC is also accepted for review."),
    "other_supporting": ("Other Supporting Document", "Any additional supporting document (optional)."),
}
DOCUMENT_ORDER = list(DOCUMENT_CATALOGUE)


def applicant_age(data, today=None):
    try:
        dob = date.fromisoformat(data.get("Date of Birth") or "")
    except ValueError:
        return None
    today = today or date.today()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


# Owner's decisions. 2026-11-26: the admission-letter upload was removed in v9 (letters uploaded earlier stay
# stored and visible). 2026-12-16: the photograph is no longer requested (v19). Passport and student visa are
# required for University Admission, and an applicant without them cannot review or submit (v20). 2026-12-17 (v25):
# Education Funding asks for neither. In Both they belong to the placement part only: the application can be submitted
# and the funding part assessed without them, but the placement is not prepared or sent to a university until they are there.
# 2026-12-18 (v26) replaces this for new submissions: see TRAVEL_RULES below.
DOCUMENT_POLICY = {
    "national_id_front": REQUIRED, "national_id_back": REQUIRED, "national_id": NOT_APPLICABLE,
    "kcse_certificate": OPTIONAL, "academic_transcript": OPTIONAL, "admission_letter": NOT_APPLICABLE,
    "passport": REQUIRED, "photograph": NOT_APPLICABLE, "student_visa": REQUIRED, "other_supporting": OPTIONAL,
}
FUNDING_ONLY_POLICY = {"passport": NOT_APPLICABLE, "student_visa": NOT_APPLICABLE}
TRAVEL_DOCUMENTS = ("passport", "student_visa")

# v26.1 (owner's decision, 18 Dec 2026): a passport for every application. A student visa is optional: it can be added at any
# time and is asked for after the university's offer, when students can really apply for one. THE rule for passports and visas. Every page, the submission check and the
# upload route read it from here, so a change is made in this one place.
TRAVEL_RULES = {
    "funding": ("passport",),
    "international": ("passport",),
    "both": ("passport",),
}
# Stored with an application when it is submitted (student_applications.document_rules). An application keeps the rules
# it was submitted under; drafts always follow the current ones.
DOCUMENT_RULES = 26


def travel_documents_for(pathway, rules=DOCUMENT_RULES):
    """Passport and visa uploads that must be there before an application can be submitted."""
    if rules >= 26:
        return TRAVEL_RULES.get(pathway, ())
    return ("passport",) if rules >= 20 and pathway == "international" else ()


WHY_TRAVEL = {
    "funding": "We use your passport to confirm who you are before education funding is assessed and paid.",
    "international": "The university part of your application is for study abroad, so we check your passport before it goes further. You do not need a visa to apply.",
    "both": "Your application includes study abroad, so we check your passport before it goes further. You do not need a visa to apply.",
}


def certificate_applicable(data):
    """The applicant says they hold the certificate, or has finished a qualification."""
    data = data or {}
    return (data.get("Certificate Available") == "Yes" or data.get("Study Status") == "Completed"
            or data.get("Programme Completed") == "Yes" or data.get("Research Status") == "Completed"
            or normalise_level(data.get("Education Level") or "") in ("Postgraduate Diploma", "Master's Degree", "Doctorate (PhD)"))


def transcript_applicable(data):
    """After secondary school: finished studies, a second year or later, or an earlier degree."""
    data = data or {}
    level = normalise_level(data.get("Education Level") or "")
    if level in ("", "Secondary School Completed"):
        return False
    return (level in ("Postgraduate Diploma", "Master's Degree", "Doctorate (PhD)") or data.get("Study Status") == "Completed"
            or data.get("Programme Completed") == "Yes" or data.get("Current Year of Study") in ("Year 2", "Year 3", "Year 4", "Year 5"))


def document_requirements(pathway, data=None, university_country=None, today=None, travel_stage=False, visa_needed=True,
                          earlier_rules=False, travel_required=True, rules=DOCUMENT_RULES):
    """Return [(key, label, help, requirement)] for the pathway and the applicant's own answers.

    ``travel_stage``: the university placement has reached the passport and visa stage.
    ``earlier_rules``: submitted before v18, so academic documents are not asked for again.
    ``travel_required``: False for applications submitted before v20; passport and visa do not block them.
    ``rules``: the rules the application follows (see travel_documents_for). Combined applications submitted under
    rules 20 to 25 keep "For university placement", which never blocks submission or funding.
    """
    policy = dict(DOCUMENT_POLICY) if has_admission(pathway) else {**DOCUMENT_POLICY, **FUNDING_ONLY_POLICY}
    if not earlier_rules:
        if certificate_applicable(data):
            policy["kcse_certificate"] = REQUIRED
        if transcript_applicable(data):
            policy["academic_transcript"] = REQUIRED
    if rules >= 26:
        policy["passport"] = REQUIRED if "passport" in travel_documents_for(pathway, rules) else NOT_APPLICABLE
        policy["student_visa"] = (NOT_APPLICABLE if not has_admission(pathway) else REQUIRED if "student_visa" in travel_documents_for(pathway, rules)
                                  else AT_THIS_STAGE if travel_stage and visa_needed else OPTIONAL)
    elif pathway == "both":
        policy["passport"], policy["student_visa"] = FOR_PLACEMENT if travel_required else WHEN_AVAILABLE, OPTIONAL
    elif has_admission(pathway):
        policy["passport"], policy["student_visa"] = REQUIRED if travel_required else WHEN_AVAILABLE, OPTIONAL
    if travel_stage and has_admission(pathway) and rules < 26:
        policy["passport"] = AT_THIS_STAGE
        policy["student_visa"] = AT_THIS_STAGE if visa_needed else OPTIONAL
    return [(key, DOCUMENT_CATALOGUE[key][0], DOCUMENT_CATALOGUE[key][1], policy[key]) for key in DOCUMENT_ORDER]


def missing_required_documents(requirements, uploaded_keys):
    uploaded = set(uploaded_keys)
    return [label for key, label, _help, req in requirements if req == REQUIRED and key not in uploaded]


DOCUMENT_STATUS_LABELS = {"Pending Review": "Uploaded — under review", "Verified": "Accepted",
                          "Rejected": "New copy requested"}
# Short labels for the review queues and admin pages.
DOCUMENT_REVIEW_LABELS = {"Pending Review": "Under review", "Verified": "Accepted", "Rejected": "Rejected"}


# ---------------------------------------------------------------------------
# Independent component statuses
# ---------------------------------------------------------------------------
# v11: Africa ScholarBridge processing statuses vs the university's own decision. "Admission Approved"
# and "Admission Declined" are earlier names kept for existing records.
ADMISSION_UNIVERSITY_DECISIONS = ("Accepted by University", "Rejected by University")
ADMISSION_STATUSES = ("Draft", "Submitted", "Under Review", "Additional Information Required",
                      "Preparing University Application", "Submitted to University", "University Decision Pending",
                      "Accepted by University",
                      "Rejected by University", "Applicant Withdrawn", "Admission Approved", "Admission Declined")
# v17: "Submitted to University" is set only by recording the actual submission (date and channel).
ADMISSION_PROCESSING_STATUSES = ("Under Review", "Additional Information Required", "Preparing University Application",
                                 "University Decision Pending", "Applicant Withdrawn")
ADMISSION_SENT = ("Submitted to University", "University Decision Pending")
ADMISSION_ADMIN_SETTABLE = ADMISSION_PROCESSING_STATUSES
ADMISSION_NOTE_REQUIRED = ("Additional Information Required", "Applicant Withdrawn")
ADMISSION_ACCEPTED = ("Accepted by University", "Admission Approved")

FUNDING_STATUSES = ("Draft", "Submitted", "Under Review", "Eligible", "Matched With Funding Opportunity",
                    "Referred to Provider", "Provider Decision Pending", "Approved", "Declined",
                    "Disbursement Pending", "Disbursed")
# Disbursement Pending / Disbursed are set only by recorded disbursement events.
# Centralized model (v5): applicants never apply to or are referred to individual providers.
# "Matched With Funding Opportunity", "Referred to Provider" and "Provider Decision Pending"
# remain valid for existing records but can no longer be set.
FUNDING_ADMIN_SETTABLE = ("Under Review", "Eligible", "Approved", "Declined")
FUNDING_NOTE_REQUIRED = ("Approved", "Declined")
VERIFICATION_STATUSES = ("Not Started", "In Progress", "Verified", "Issues Found")
VERIFICATION_ADMIN_SETTABLE = ("In Progress", "Verified", "Issues Found")
FUNDING_PROGRESS = ("Draft", "Submitted", "Under Review", "Verification", "Funding Decision", "Approved / Declined",
                    "Disbursement Pending", "Disbursed")


def funding_progress(application):
    """Index into FUNDING_PROGRESS for the applicant's tracker (never ahead of recorded events)."""
    if application is None or application["status"] == "Draft":
        return 0
    status = application["funding_status"]
    verification = application["verification_status"] if "verification_status" in application.keys() else None
    if status == "Disbursed":
        return 7
    if status == "Disbursement Pending":
        return 6
    if status in ("Approved", "Declined"):
        return 5
    if status in ("Eligible", "Matched With Funding Opportunity", "Referred to Provider", "Provider Decision Pending"):
        return 4
    if verification in ("In Progress", "Verified", "Issues Found"):
        return 3
    if status == "Under Review" or application["status"] == "Under Review":
        return 2
    return 1
FUNDING_ALLOCATABLE = ("Approved", "Disbursement Pending", "Disbursed")


def legacy_funding_status(status):
    """Faithful mapping of an earlier single status to the funding component (migration only)."""
    return {
        "Draft": "Draft", "Submitted": "Submitted", "Incomplete": "Submitted",
        "Additional Information Required": "Submitted", "Documents Required": "Submitted",
        "Under Review": "Under Review", "Eligible": "Eligible", "Approved": "Approved",
        "Rejected": "Declined", "Not Eligible": "Declined",
    }.get(status)


def legacy_admission_status(status):
    """Earlier releases never recorded admission decisions, so none are invented."""
    if status == "Draft":
        return "Draft"
    if status in ("Additional Information Required", "Documents Required"):
        return "Additional Information Required"
    if status == "Under Review":
        return "Under Review"
    if status in (None, "", "Withdrawn"):
        return None
    return "Submitted"
