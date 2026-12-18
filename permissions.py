"""Role-based permissions for Africa ScholarBridge staff accounts.

Students are a separate login role (users.role = 'student'). Staff accounts
have users.role = 'admin' and an ``admins.admin_role`` from ADMIN_ROLES.
"""

ADMIN_ROLES = ("Reviewer", "Support", "Manager", "Admin", "Super Admin")

_ALL = set(ADMIN_ROLES)
_REVIEW = {"Reviewer", "Manager", "Admin", "Super Admin"}
_FINANCE = {"Manager", "Admin", "Super Admin"}
_SENIOR = {"Admin", "Super Admin"}

PERMISSIONS = {
    # Read access to student applications and documents.
    "view_applications": _ALL,
    # v17: read and answer messages from students.
    "message_students": _ALL,
    # Change application status, review documents, request corrections, approve/reject.
    "review_applications": _REVIEW,
    # See bank details (masked) and the bank verification queue.
    "view_bank_details": _FINANCE,
    # Reveal a full account number (audit-logged) and verify bank details.
    "reveal_bank_details": _FINANCE,
    "verify_bank_details": _FINANCE,
    # Funding pools, provider contributions and allocations.
    "manage_funding": _FINANCE,
    # Create, complete and correct disbursement records.
    "record_disbursements": _SENIOR,
    # Universities, providers, opportunities, bank directory.
    "manage_content": _FINANCE,
    # Reports and exports.
    "view_reports": _FINANCE,
    "export_reports": _FINANCE,
    # Audit logs.
    "view_audit_logs": _SENIOR | {"Manager"},
    # Student account moderation, cycles, capacity.
    "manage_accounts": _SENIOR,
    "manage_settings": _SENIOR,
    # v11 university admissions: processing statuses and recording university decisions; preparing
    # admission documents; issuing/revoking them (a different person); university templates.
    "manage_admissions": _REVIEW,
    "manage_allocation_policy": _SENIOR,
    "issue_admission_documents": _SENIOR,
    "manage_admission_templates": _SENIOR,
    # Application/disbursement cycles (v5): dates, open/close; late-submission exceptions.
    "manage_cycles": _FINANCE,
    "grant_cycle_exceptions": _SENIOR,
    # v18: homepage and About information, and the countries students can register from.
    "manage_site_content": _SENIOR,
    "manage_eligibility": _SENIOR,
    # Staff role management.
    "manage_team": {"Super Admin"},
}


def has_permission(role, permission):
    return role in PERMISSIONS.get(permission, set())


def permissions_for(role):
    return {name for name, roles in PERMISSIONS.items() if role in roles}
