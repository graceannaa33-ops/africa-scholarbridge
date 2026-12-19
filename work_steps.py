"""What has to happen next with an application, and who can do it (v27.2).

One rule for the dashboard, the list of applications and the application page, so that they never disagree. It only
reads recorded facts. It decides nothing and changes nothing.
"""
from datetime import datetime

OVERDUE_DAYS = 3  # work that waits longer than this is shown as overdue

ACTION, WAITING, FINISHED = "action", "waiting", "finished"
_STUDENT, _DECISIONS, _ADMISSION = "", "#decisions", "admission"

# key: (group, permission needed, short text, full text, button, where)
STEPS = {
    "not_submitted": ("none", None, "Not submitted yet", "Nothing to do yet — the student has not submitted this application.", None, None),
    "student": (WAITING, None, "Waiting for the student", "Waiting for the student to send the corrections you requested.", None, None),
    "verify": (ACTION, "review_applications", "Check answers and documents", "Check the answers and documents, then record the staff verification.", "Check now", _DECISIONS),
    "funding": (ACTION, "review_applications", "Decide the funding request", "Record the funding decision (Approved or Declined, with a reason).", "Decide now", _DECISIONS),
    "bank": (ACTION, "verify_bank_details", "Verify the bank details", "Verify the bank or mobile money details.", "Verify now", "#bank"),
    "pay": (ACTION, "record_disbursements", "Start the payment", "Start the disbursement (a second administrator approves it).", "Open payment", "#funding"),
    "payment": (ACTION, "record_disbursements", "Finish the payment", "A payment is in progress: a second administrator approves it, then record the transaction reference.", "Open payment", "#funding"),
    "admission": (ACTION, "manage_admissions", "Review the university application", "Open University Admissions, assess the application and prepare it for the university.", "Review now", _ADMISSION),
    "send": (ACTION, "manage_admissions", "Send to the university", "Send the application to the university, then record the submission in University Admissions.", "Open", _ADMISSION),
    "documents": (ACTION, "review_applications", "Review uploaded documents", "Review the documents that are waiting below.", "Review now", "#documents"),
    "queue": (WAITING, None, "Waiting for funds", "Waiting in the funding queue. Funds are allocated in submission order from Funding & payments → Allocate funding.", None, None),
    "provider": (WAITING, None, "Waiting for the provider", "Waiting for the funding provider's decision. Record it here when it arrives.", None, _DECISIONS),
    "university": (WAITING, None, "Waiting for the university", "Open University Admissions to record the university's decision when it arrives.", None, _ADMISSION),
    "travel": (WAITING, None, "Student prepares travel", "Follow the student's passport and visa preparation in University Admissions.", None, _ADMISSION),
    "finished": (FINISHED, None, "Completed", "No action needed right now.", None, None),
}

_ALLOCATED = "EXISTS(SELECT 1 FROM funding_allocations f WHERE f.application_id=a.id AND f.status='Allocated')"

# For a query on student_applications with the alias ``a``. Work for staff comes before waiting for others, so a
# combined application that waits for money still shows its university work.
NEXT_SQL = f"""CASE
 WHEN a.status IN ('Draft','Withdrawn','Incomplete') THEN 'not_submitted'
 WHEN a.status IN ('Rejected','Closed','Not Eligible','Completed') THEN 'finished'
 WHEN a.status IN ('Additional Information Required','Documents Required') THEN 'student'
 WHEN COALESCE(a.verification_status,'Not Started')<>'Verified' THEN 'verify'
 WHEN a.pathway IN ('funding','both') AND a.funding_status IN ('Submitted','Under Review','Eligible') THEN 'funding'
 WHEN a.funding_status='Approved' AND {_ALLOCATED} AND EXISTS(SELECT 1 FROM student_bank_details b WHERE b.student_application_id=a.id AND b.review_status<>'Verified') THEN 'bank'
 WHEN a.funding_status='Approved' AND {_ALLOCATED} THEN 'pay'
 WHEN EXISTS(SELECT 1 FROM application_disbursements p WHERE p.application_id=a.id AND p.status='Disbursement Pending') THEN 'payment'
 WHEN a.pathway IN ('international','both') AND a.admission_status IN ('Submitted','Under Review') THEN 'admission'
 WHEN a.pathway IN ('international','both') AND a.admission_status='Preparing University Application' THEN 'send'
 WHEN EXISTS(SELECT 1 FROM application_documents w WHERE w.application_id=a.id AND w.status='Pending Review') THEN 'documents'
 WHEN a.pathway IN ('international','both') AND a.admission_status='Additional Information Required' THEN 'student'
 WHEN a.funding_status='Approved' THEN 'queue'
 WHEN a.funding_status IN ('Matched With Funding Opportunity','Referred to Provider','Provider Decision Pending') THEN 'provider'
 WHEN a.pathway IN ('international','both') AND a.admission_status IN ('Submitted to University','University Decision Pending') THEN 'university'
 WHEN a.pathway IN ('international','both') AND a.admission_status='Accepted by University' AND COALESCE(a.final_stage,'')<>'Application Completed' THEN 'travel'
 ELSE 'finished' END"""

# Since when the present step waits: new applications from their submission, later steps from the last change.
SINCE_SQL = "CASE WHEN COALESCE(a.verification_status,'Not Started')='Not Started' THEN COALESCE(a.submitted_at, a.updated_at) ELSE a.updated_at END"


def keys(group):
    return tuple(k for k, s in STEPS.items() if s[0] == group)


def allowed(can):
    """The steps that this member of staff may do."""
    return tuple(k for k, s in STEPS.items() if s[0] == ACTION and can(s[1]))


def days_since(text, now=None):
    """Whole days since a stored UTC time. 0 when it is not known."""
    try:
        then = datetime.fromisoformat((text or "")[:19].replace("T", " "))
    except ValueError:
        return 0
    return max(0, ((now or datetime.utcnow()) - then).days)


def waited(days):
    return "since today" if days == 0 else "since yesterday" if days == 1 else f"{days} days"


# What each role can do, in plain words, for the panel on the dashboard.
ABILITIES = (
    ("review_applications", "Check applications and documents, and decide funding requests"),
    ("manage_admissions", "Prepare university applications and upload admission letters"),
    ("message_students", "Answer students and support requests"),
    ("verify_bank_details", "Verify bank and mobile money details"),
    ("manage_funding", "Record contributions and allocate funding"),
    ("record_disbursements", "Record and approve payments"),
    ("manage_content", "Update universities, scholarships and providers"),
    ("view_reports", "See and export reports"),
    ("manage_accounts", "Manage student accounts"),
    ("manage_settings", "Change settings"),
    ("manage_team", "Manage staff and their roles"),
)
