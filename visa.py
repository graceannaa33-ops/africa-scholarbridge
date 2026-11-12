"""Standalone helper library for U.S. Visa Assistance service pricing,
checklist, form fields, and status tracking.
"""

import os
from datetime import datetime, date

GENDERS = ["Female", "Male", "Other", "Prefer not to say"]
MARITAL_STATUSES = ["Single", "Married", "Divorced", "Widowed"]
PASSPORT_STATUSES = ["I currently hold a valid passport", "I do not currently have a passport", "Passport renewal in progress"]
PASSPORT_TYPES = ["Regular / Ordinary", "Official / Diplomatic", "Other"]
VISA_TYPES = ["F-1 Student Visa", "J-1 Exchange Visitor", "M-1 Vocational Student", "Other"]
CURRENT_STATUSES = ["High School Student", "University Undergraduate", "University Graduate / Working", "Other"]
TRIP_PAYERS = ["Self / Family", "Sponsor / Scholarship", "Employer", "Government", "Other"]
ACCOMMODATION_TYPES = ["University Dormitory", "Off-campus Apartment", "Homestay", "Other"]
YES_NO = ["Yes", "No"]
FUND_SOURCES = ["Personal / Family Savings", "Scholarship / Fellowship", "Employer Sponsorship", "Bank Loan", "Other"]
ASSISTANCE_OPTIONS = ["Form DS-160 Preparation", "Interview Coaching", "Document Review", "Fee Payment Guidance", "Other"]

DEFAULT_DESTINATION = "United States of America"
DEFAULT_VISA_TYPE = "Student Visa"
US_GOV_VISA_FEE_USD = 185.00
STUDENT_SERVICE_FEE_USD = 15.00

VISA_DOCUMENT_CHECKLIST = [
    ("Valid Passport", True),
    ("Passport-size Photograph", True),
    ("Admission Letter / I-20", True),
    ("Financial Proof", True),
    ("National ID", False),
]

VISA_APPLICATION_STEPS = [
    "personal", "passport", "visa_info", "education", "employment",
    "financial", "travel_history", "legal", "trip_details", "additional",
    "documents", "declaration",
]

VISA_STEP_TITLES = {
    "personal": "Personal Information",
    "passport": "Passport Details",
    "visa_info": "Visa & Travel Information",
    "education": "Education Background",
    "employment": "Employment History",
    "financial": "Financial Support",
    "travel_history": "Travel History",
    "legal": "Legal & Security",
    "trip_details": "Trip Details",
    "additional": "Additional Information",
    "documents": "Supporting Documents",
    "declaration": "Declaration & Submission",
}

VISA_STEP_FIELDS = {
    "personal": ["full_name", "surname", "given_names", "date_of_birth", "gender", "marital_status", "nationality", "phone", "email", "address"],
    "passport": ["passport_status", "passport_number", "passport_place_of_issue", "passport_issuing_country"],
    "visa_info": ["destination_country", "visa_category", "purpose_of_travel", "intended_arrival_date"],
    "education": ["current_status", "institution", "course", "completion_year"],
    "employment": ["employment_status", "employer_name", "job_title"],
    "financial": ["trip_payer", "annual_income", "sponsor_name"],
    "travel_history": ["travelled_before", "previous_application", "previous_visa_approved"],
    "legal": ["overstayed", "overstayed_explanation", "refused_entry", "refused_entry_explanation", "visa_refused", "visa_refused_explanation"],
    "trip_details": ["accommodation_type", "contact_in_us"],
    "additional": ["personal_statement"],
    "documents": [],
    "declaration": ["declaration_name", "declaration_confirmed"],
}

MULTI_FIELDS = {
    "funding_sources": FUND_SOURCES,
    "assistance_required": ASSISTANCE_OPTIONS,
}

def form_is_first(visa_request):
    return bool(visa_request and visa_request["form_first"] == 1)

def form_submitted(visa_request):
    return bool(visa_request and visa_request["form_submitted_at"] is not None)

def is_unlocked(visa_request):
    if not visa_request:
        return False
    return visa_request["payment_status"] == "paid" and visa_request["payment_verified"] == 1

def can_continue_application(visa_request):
    if not visa_request:
        return False
    return visa_request["payment_status"] == "paid" or visa_request["application_status"] in ("application_unlocked", "information_required")

def get_pricing_for_country(db, country):
    row = db.execute("SELECT * FROM visa_pricing WHERE lower(country) = lower(?)", (country,)).fetchone()
    if row:
        return row
    return db.execute("SELECT * FROM visa_pricing WHERE country = 'Kenya'").fetchone()

def generate_visa_request_number(db, year):
    prefix = f"ASB-VISA-{year}-"
    row = db.execute("SELECT request_number FROM visa_requests WHERE request_number LIKE ? ORDER BY id DESC LIMIT 1", (f"{prefix}%",)).fetchone()
    seq = 1
    if row and row["request_number"]:
        try:
            seq = int(row["request_number"].split("-")[-1]) + 1
        except ValueError:
            pass
    return f"{prefix}{seq:04d}"

def add_visa_history(db, request_id, status, note=""):
    db.execute("INSERT INTO visa_status_history (request_id, status, note) VALUES (?, ?, ?)", (request_id, status, note))
    db.commit()

def add_visa_note(db, request_id, note, admin_id=None, visible_to_student=True):
    db.execute("INSERT INTO visa_notes (request_id, note, admin_id, visible_to_student) VALUES (?, ?, ?, ?)",
               (request_id, note, admin_id, 1 if visible_to_student else 0))
    db.commit()

def update_fee_coverage_status(db, request_id, status, admin_id=None, note=""):
    db.execute("UPDATE visa_requests SET visa_fee_coverage_status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (status, request_id))
    add_visa_history(db, request_id, f"fee_coverage_{status}", note or f"Fee coverage status updated to {status}")
    db.commit()

def record_fee_coverage_payment(db, request_id, admin_id=None):
    db.execute("UPDATE visa_requests SET visa_fee_paid_by_asb = 1, visa_fee_coverage_status = 'PAID_BY_ASB', updated_at = CURRENT_TIMESTAMP WHERE id = ?", (request_id,))
    add_visa_history(db, request_id, "fee_coverage_paid", f"US${US_GOV_VISA_FEE_USD} U.S. visa fee paid by Africa ScholarBridge.")
    db.commit()

def refund_eligibility(visa_request):
    if not visa_request:
        return False, "No active visa request."
    if visa_request["payment_status"] != "paid":
        return False, "Payment has not been completed."
    if visa_request["application_status"] in ("completed", "rejected"):
        return False, "Request is already finalized."
    return True, "Eligible for refund review."

def processing_tracker(visa_request):
    if not visa_request:
        return None
    status = visa_request["application_status"]
    stages = [
        ("preparation", "Application Preparation"),
        ("document_review", "Document Review"),
        ("ds160_review", "DS-160 Review"),
        ("interview_coaching", "Interview Coaching"),
        ("completed", "Completed"),
    ]
    return {"status": status, "stages": stages}

def visa_display_status(application, visa_request, latest_payment):
    if not visa_request:
        return "Not Required Yet"
    if is_unlocked(visa_request):
        if visa_request["form_submitted_at"]:
            return "Under Review"
        return "Paid"
    if latest_payment and latest_payment["payment_status"] == "PAYMENT_PENDING":
        return "Awaiting Payment"
    return "Visa Assistance Required"

def format_price(amount):
    return f"KSh {amount:,.0f}"

def format_usd(amount):
    return f"US${amount:,.2f}"

def payment_ready(visa_request, documents):
    have = {d["document_type"] for d in documents if d["stored_file"]}
    for doc_type, required in VISA_DOCUMENT_CHECKLIST:
        if required and doc_type not in have:
            return False
    return True

def documents_complete(visa_request, documents):
    return payment_ready(visa_request, documents)

def missing_required_fields(visa_request):
    missing = []
    for step_name in VISA_APPLICATION_STEPS[:-2]:
        for field in VISA_STEP_FIELDS[step_name]:
            if not visa_request.get(field):
                missing.append((step_name, field))
                break
    return missing

def missing_required_documents(visa_request, documents):
    have = {d["document_type"] for d in documents if d["stored_file"]}
    missing = []
    for doc_type, required in VISA_DOCUMENT_CHECKLIST:
        if required and doc_type not in have:
            missing.append(doc_type)
    return missing

def required_document_types(visa_request):
    return [t for t, req in VISA_DOCUMENT_CHECKLIST if req]

def mark_fee_eligible(db, request_id):
    db.execute("UPDATE visa_requests SET visa_fee_coverage_status = 'PENDING' WHERE id = ?", (request_id,))
    db.commit()

VISA_FEE_COVERAGE_STATUSES = ["PENDING", "APPROVED", "PAID_BY_ASB", "REJECTED", "NOT_REQUESTED"]
VISA_FEE_COVERAGE_LABELS = {
    "PENDING": "Pending Review",
    "APPROVED": "Approved for Coverage",
    "PAID_BY_ASB": "Paid by Africa ScholarBridge",
    "REJECTED": "Not Eligible",
    "NOT_REQUESTED": "Not Requested",
}

VISA_PIPELINE_STAGES = [
    ("preparation", "Application Preparation"),
    ("document_review", "Document Review"),
    ("ds160_review", "DS-160 Review"),
    ("interview_coaching", "Interview Coaching"),
    ("completed", "Completed"),
]
