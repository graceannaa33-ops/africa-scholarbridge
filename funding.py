"""Centralized funding: money handling, pool balances, allocation and disbursement rules.

Amounts are stored as integer minor units (cents) to avoid floating-point
errors. Only RECEIVED provider contributions count towards a pool balance;
pledged contributions are recorded but never treated as available money.
Approving an application never creates or completes a disbursement.
"""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

CONTRIBUTION_STATUSES = ("Pledged", "Received", "Cancelled")
POOL_STATUSES = ("Active", "Closed")
ALLOCATION_ACTIVE = "Allocated"
ALLOCATION_CANCELLED = "Cancelled"
DISBURSEMENT_PENDING = "Disbursement Pending"
DISBURSEMENT_DONE = "Disbursed"
DISBURSEMENT_CANCELLED = "Cancelled"
DISBURSEMENT_STATUSES = (DISBURSEMENT_PENDING, DISBURSEMENT_DONE, DISBURSEMENT_CANCELLED)

# Application statuses used by the centralized workflow.
STATUS_DRAFT = "Draft"
STATUS_SUBMITTED = "Submitted"
STATUS_UNDER_REVIEW = "Under Review"
STATUS_INFO_REQUIRED = "Additional Information Required"
STATUS_DOCS_REQUIRED = "Documents Required"
STATUS_APPROVED = "Approved"
STATUS_REJECTED = "Rejected"
STATUS_WITHDRAWN = "Withdrawn"
STATUS_CLOSED = "Closed"
APPLICATION_STATUSES = (STATUS_DRAFT, STATUS_SUBMITTED, STATUS_UNDER_REVIEW, STATUS_INFO_REQUIRED,
                        STATUS_DOCS_REQUIRED, STATUS_APPROVED, STATUS_REJECTED, STATUS_WITHDRAWN,
                        STATUS_CLOSED)
# Application-level statuses an administrator may set (admission and funding
# decisions are recorded separately per component - see pathways.py).
ADMIN_SETTABLE_STATUSES = (STATUS_UNDER_REVIEW, STATUS_INFO_REQUIRED, STATUS_DOCS_REQUIRED, STATUS_CLOSED)
REASON_REQUIRED_STATUSES = (STATUS_INFO_REQUIRED, STATUS_DOCS_REQUIRED, STATUS_CLOSED)
# Statuses in which the student may edit permitted application information.
STUDENT_EDITABLE_STATUSES = (STATUS_DRAFT, STATUS_INFO_REQUIRED, STATUS_DOCS_REQUIRED)
STUDENT_WITHDRAWABLE_STATUSES = (STATUS_DRAFT, STATUS_SUBMITTED, STATUS_UNDER_REVIEW,
                                 STATUS_INFO_REQUIRED, STATUS_DOCS_REQUIRED)
# Statuses from earlier releases, still displayed for existing records.
LEGACY_STATUSES = ("Incomplete", "Eligible", "Not Eligible", "Completed")


def parse_amount(text):
    """Parse a positive amount like '12,500.50' into integer cents. Raises ValueError."""
    cleaned = (text or "").strip().replace(",", "")
    if not re.fullmatch(r"\d{1,13}(\.\d{1,2})?", cleaned):
        raise ValueError("Enter a positive amount with at most two decimal places.")
    try:
        value = Decimal(cleaned)
    except InvalidOperation as exc:
        raise ValueError("Enter a valid amount.") from exc
    cents = int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    if cents <= 0:
        raise ValueError("The amount must be greater than zero.")
    return cents


def format_amount(cents, currency=""):
    if cents is None:
        return "—"
    value = Decimal(int(cents)) / 100
    text = f"{value:,.2f}"
    return f"{currency} {text}".strip()


def valid_currency(code):
    return bool(re.fullmatch(r"[A-Z]{3}", code or ""))


def pool_balance(db, pool_id):
    """Return dict with received, allocated, disbursed and available cents for a pool."""
    # v11: only contributions that were received AND independently verified count, plus approved
    # correction adjustments. Pledged or unverified money is never available.
    received = db.execute(
        """SELECT COALESCE(SUM(amount_cents),0) FROM provider_contributions
           WHERE pool_id=? AND status='Received' AND verification_status='Verified'""",
        (pool_id,)).fetchone()[0]
    received += db.execute(
        """SELECT COALESCE(SUM(j.amount_delta_cents),0) FROM contribution_adjustments j
           JOIN provider_contributions c ON c.id=j.contribution_id
           WHERE c.pool_id=? AND j.status='Approved' AND c.status='Received' AND c.verification_status='Verified'""",
        (pool_id,)).fetchone()[0]
    allocated = db.execute(
        "SELECT COALESCE(SUM(amount_cents),0) FROM funding_allocations WHERE pool_id=? AND status=?",
        (pool_id, ALLOCATION_ACTIVE)).fetchone()[0]
    disbursed = db.execute(
        """SELECT COALESCE(SUM(d.amount_cents),0) FROM application_disbursements d
           JOIN funding_allocations a ON a.id=d.allocation_id
           WHERE a.pool_id=? AND d.status=?""", (pool_id, DISBURSEMENT_DONE)).fetchone()[0]
    return {"received": received, "allocated": allocated, "disbursed": disbursed,
            "available": received - allocated}


def active_allocation(db, application_id):
    return db.execute(
        """SELECT a.*, p.name AS pool_name FROM funding_allocations a
           JOIN funding_pools p ON p.id=a.pool_id
           WHERE a.application_id=? AND a.status=? ORDER BY a.id DESC LIMIT 1""",
        (application_id, ALLOCATION_ACTIVE)).fetchone()


def allocation_committed(db, allocation_id, exclude_disbursement_id=None):
    """Cents already pending or disbursed against an allocation."""
    sql = ("SELECT COALESCE(SUM(amount_cents),0) FROM application_disbursements "
           "WHERE allocation_id=? AND status IN (?,?)")
    args = [allocation_id, DISBURSEMENT_PENDING, DISBURSEMENT_DONE]
    if exclude_disbursement_id:
        sql += " AND id<>?"
        args.append(exclude_disbursement_id)
    return db.execute(sql, args).fetchone()[0]


def disbursement_prerequisites(application, bank_row, allocation):
    """Return a list of (label, met) tuples that must all be met before a disbursement is recorded."""
    return [
        ("Funding approved", bool(application) and application["funding_status"] in ("Approved", "Disbursement Pending", "Disbursed")),
        ("Funding allocated from a pool", allocation is not None),
        ("Disbursement details verified", bool(bank_row) and bank_row["review_status"] == "Verified"),
    ]


def student_funding_status(bank_row, latest_disbursement):
    """Single status shown to students, using the five disbursement-tracking labels."""
    if latest_disbursement is not None and latest_disbursement["status"] == DISBURSEMENT_DONE:
        return "Disbursed"
    if latest_disbursement is not None and latest_disbursement["status"] == DISBURSEMENT_PENDING:
        return "Disbursement Pending"
    if bank_row is None:
        return "Not Yet Verified"
    return bank_row["review_status"] or "Not Yet Verified"
