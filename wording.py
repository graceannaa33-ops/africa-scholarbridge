"""Student-facing wording (v16): respectful, constructive and accurate.

Only the words shown to students change. The stored statuses, the staff screens, the audit logs and every
rule that depends on a status are untouched, and an outcome is never made to sound like an approval.
"""

STATUS_WORDS = {
    # Whole application
    "Rejected": "Not selected for this round",
    "Not Eligible": "Eligibility requirements not yet met",
    "Incomplete": "Awaiting completion",
    "Draft": "Awaiting completion",
    "Documents Required": "Documents awaiting submission",
    "Submitted": "Application received",
    "Under Review": "Application under review",
    "Additional Information Required": "More information requested",
    # University admission (the university's own decision)
    "Preparing University Application": "Application processing",
    "Submitted to University": "Sent to the university",
    "University Decision Pending": "Awaiting the university's decision",
    "Accepted by University": "Admission Offer Received",
    "Admission Approved": "Admission Offer Received",
    "Applicant Withdrawn": "Withdrawn",
    "Rejected by University": "Not offered a place by the university",
    "Admission Declined": "Not offered a place in this round",
    # Education funding
    "Eligible": "Funding assessment",
    "Disbursement Pending": "Funding approved, payment in process",
    "Disbursed": "Funding paid",
    "Declined": "Funding not awarded in this round",
    "Not Approved": "Funding not awarded in this round",
    # Verification and documents
    "Issues Found": "Verification needs more information",
    "Verification Required": "Correction requested",
    "Not Yet Verified": "Verification to be completed",
    "Failed": "Payment not completed — our team is following up",
    "Reversed": "Payment returned — our team is following up",
}

NEXT_STEPS = {
    "funding": ("Funding was not awarded in this round. This is a decision on one application round, not on your "
                "ability. You can explore international scholarships now and apply again in a later cycle."),
    "admission": ("The university did not offer a place this time. You can look at other programmes or universities, "
                  "check their entry requirements and apply again in a later cycle."),
}


def student_status(value):
    """Wording shown to a student for a stored status; unknown values are shown unchanged."""
    return STATUS_WORDS.get(value, value)
