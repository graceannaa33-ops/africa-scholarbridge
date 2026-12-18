"""Chronological funding allocation (v11).

Approved funding applications are funded strictly in the order they were originally submitted
(``submitted_at``, then application id as a stable tie-breaker). Money comes only from a pool's
verified, received contributions. Allocations are prepared as a batch, previewed, then approved
by a different administrator; approval re-checks every figure inside one database transaction.
All amounts are integer cents.
"""
import funding

ELIGIBLE_FUNDING_STATUSES = ("Approved", "Disbursement Pending", "Disbursed")
CLOSED_APPLICATION_STATUSES = ("Withdrawn", "Closed", "Draft")


def application_money(db, application_id):
    """Allocated, disbursed and pending cents for one application (all pools)."""
    allocated = db.execute("SELECT COALESCE(SUM(amount_cents),0) FROM funding_allocations WHERE application_id=? AND status='Allocated'",
                           (application_id,)).fetchone()[0]
    disbursed = db.execute("SELECT COALESCE(SUM(amount_cents),0) FROM application_disbursements WHERE application_id=? AND status='Disbursed'",
                           (application_id,)).fetchone()[0]
    pending = db.execute("SELECT COALESCE(SUM(amount_cents),0) FROM application_disbursements WHERE application_id=? AND status='Disbursement Pending'",
                         (application_id,)).fetchone()[0]
    return {"allocated": allocated, "disbursed": disbursed, "pending": pending}


def queue(db, pool):
    """Approved applications that can draw on this pool, in original submission order."""
    sql = """SELECT a.id, a.reference, a.submitted_at, a.funding_status, a.funding_approved_cents, a.funding_currency,
                    a.cycle_id, s.full_name,
                    (SELECT COALESCE(SUM(amount_cents),0) FROM funding_allocations f
                      WHERE f.application_id=a.id AND f.status='Allocated') AS allocated_cents
             FROM student_applications a JOIN students s ON s.id=a.student_id
             WHERE a.funding_status IN ({}) AND a.status NOT IN ({})
               AND a.funding_approved_cents IS NOT NULL AND a.funding_approved_cents > 0
               AND a.funding_currency=? AND a.submitted_at IS NOT NULL""".format(
        ",".join("?" * len(ELIGIBLE_FUNDING_STATUSES)), ",".join("?" * len(CLOSED_APPLICATION_STATUSES)))
    args = list(ELIGIBLE_FUNDING_STATUSES) + list(CLOSED_APPLICATION_STATUSES) + [pool["currency"]]
    if pool["cycle_id"]:
        sql += " AND a.cycle_id=?"
        args.append(pool["cycle_id"])
    rows = db.execute(sql + " ORDER BY a.submitted_at ASC, a.id ASC", args).fetchall()
    return [r for r in rows if r["allocated_cents"] < r["funding_approved_cents"]]


def preview(db, pool):
    """Proposed allocation for this pool. Nothing is written."""
    available = funding.pool_balance(db, pool["id"])["available"]
    remaining = max(0, available)
    allow_partial = bool(pool["allow_partial"])
    lines, stopped = [], False
    for position, row in enumerate(queue(db, pool), start=1):
        outstanding = row["funding_approved_cents"] - row["allocated_cents"]
        if stopped or remaining <= 0:
            proposed, result = 0, "Waiting"
        elif remaining >= outstanding:
            proposed, result = outstanding, "Full"
        elif allow_partial:
            proposed, result = remaining, "Partial"
        else:
            # Partial allocation disabled: this applicant keeps their place and waits; nobody behind
            # them is funded first, so the queue order is never broken.
            proposed, result, stopped = 0, "Waiting", True
        remaining -= proposed
        lines.append({"application_id": row["id"], "reference": row["reference"], "full_name": row["full_name"],
                      "submitted_at": row["submitted_at"], "queue_position": position,
                      "approved_cents": row["funding_approved_cents"], "previously_allocated_cents": row["allocated_cents"],
                      "outstanding_cents": outstanding, "proposed_cents": proposed, "result": result})
    total = sum(l["proposed_cents"] for l in lines)
    return {"available_cents": available, "lines": lines, "total_cents": total, "balance_after_cents": available - total,
            "allow_partial": allow_partial, "currency": pool["currency"],
            "full": sum(1 for l in lines if l["result"] == "Full"),
            "partial": sum(1 for l in lines if l["result"] == "Partial"),
            "waiting": sum(1 for l in lines if l["result"] == "Waiting"),
            "exhausted": bool(lines) and total >= available}


def fingerprint(available_cents, lines):
    return (available_cents, tuple((l["application_id"], l["previously_allocated_cents"], l["proposed_cents"]) for l in lines))


def student_funding_status(application, money, bank_verified=False):
    """The single funding status shown to an applicant (spec v11)."""
    status = application["funding_status"]
    if status in (None, "Draft"):
        return None
    if status == "Declined":
        return "Not Approved"
    if status not in ELIGIBLE_FUNDING_STATUSES:
        return "Under Review" if status in ("Under Review", "Eligible") else "Submitted"
    approved = application["funding_approved_cents"] or 0
    if money["disbursed"] > 0:
        return "Fully Disbursed" if approved and money["disbursed"] >= approved else "Partially Disbursed"
    if money["allocated"] <= 0:
        return "Awaiting Funding" if approved else "Approved"
    if approved and money["allocated"] < approved:
        return "Partially Allocated"
    return "Ready for Disbursement" if bank_verified else "Fully Allocated"
