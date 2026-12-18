"""Records of the website that was online before version 5: funding applications, visa requests, payments and uploads.

The services themselves were retired. Nothing is changed here: staff can look at the records and open the files.
A new installation does not have these tables, so every query checks first.
"""
import os

# (table, file column, folder under UPLOAD_ROOT, how the row belongs to a student)
_BY_APPLICATION = "application_id IN (SELECT id FROM funding_applications WHERE student_id=:s)"
_BY_REQUEST = "request_id IN (SELECT id FROM visa_requests WHERE student_id=:s)"
FILES = {
    "funding": ("documents", "file_path", "funding_documents", _BY_APPLICATION),
    "visa": ("visa_documents", "stored_file", "visa_application_documents", _BY_REQUEST),
    "payment": ("visa_payments", "proof_file", "payment_proofs", f"(student_id=:s OR {_BY_REQUEST})"),
    "academic": ("academic_documents", "storage_name", "academic_documents", _BY_APPLICATION),
    "academic-earlier": ("academic_document_versions", "storage_name", "academic_documents", f"document_id IN (SELECT id FROM academic_documents WHERE {_BY_APPLICATION})"),
    "visa-copy": ("funding_applications", "visa_document_path", "visa_documents", "student_id=:s"),
}
_REQUEST = ("request_number", "application_status", "payment_status", "country", "destination_country", "full_name", "passport_number", "us_institution", "program",
            "refund_status", "refund_reason", "created_at", "updated_at")
_PAYMENT = ("payment_status", "payment_method", "expected_amount", "submitted_amount", "amount", "currency", "mpesa_transaction_code", "paystack_reference", "gateway_status",
            "rejection_reason", "submitted_at", "verified_at", "created_at")


def _columns(db, table):
    return {r[1] for r in db.execute(f'PRAGMA table_info("{table}")')}


def _rows(db, table, wanted, where, args):
    have = _columns(db, table)
    names = [c for c in ("id", *wanted) if c in have]
    if "id" not in have:
        return []
    return [dict(zip(names, r)) for r in db.execute(f'SELECT {", ".join(names)} FROM "{table}" WHERE {where} ORDER BY id', args)]


def _stored(folder, value):
    """File name for a stored value, or None. Old "uploads/..." entries are placeholders without a file."""
    value = value or ""
    if value.startswith(folder + "/"):
        value = value[len(folder) + 1:]
    return value if value and "/" not in value and "\\" not in value and value not in (".", "..") else None


def students(db, search=""):
    """Students with a record from the earlier website, the latest first."""
    has_visa = "student_id" in _columns(db, "visa_requests")
    visa = "(SELECT COUNT(*) FROM visa_requests v WHERE v.student_id=s.id)" if has_visa else "0"
    paid = "(SELECT COUNT(*) FROM visa_requests v WHERE v.student_id=s.id AND v.payment_verified=1)" if has_visa and "payment_verified" in _columns(db, "visa_requests") else "0"
    return db.execute(f"""SELECT * FROM (SELECT s.id, s.full_name, u.email, (SELECT COUNT(*) FROM funding_applications f WHERE f.student_id=s.id) AS applications,
                                 {visa} AS visa_requests, {paid} AS paid_requests FROM students s JOIN users u ON u.id=s.user_id)
                          WHERE (applications>0 OR visa_requests>0) AND (full_name LIKE ? OR email LIKE ?) ORDER BY paid_requests DESC, id DESC LIMIT 300""",
                      (f"%{search}%", f"%{search}%")).fetchall()


def files(db, student_id):
    """[{kind, id, folder, name, title}] for every file that belongs to the student."""
    out = []
    for kind, (table, column, folder, where) in FILES.items():
        have = _columns(db, table)
        if column not in have:
            continue
        title = next((c for c in ("document_type", "document_label", "original_filename") if c in have and kind not in ("payment", "visa-copy")), None) \
            or {"payment": "'Proof of payment'", "visa-copy": "'Copy of visa'"}[kind]
        for row_id, value, label in db.execute(f'SELECT id, "{column}", {title} FROM "{table}" WHERE "{column}"<>\'\' AND {where} ORDER BY id', {"s": student_id}):
            name = _stored(folder, value)
            if name:
                out.append({"kind": kind, "id": row_id, "folder": folder, "name": name, "title": label})
    return out


def detail(db, student_id, upload_root):
    found = files(db, student_id)
    for f in found:
        f["there"] = os.path.isfile(os.path.join(upload_root, f["folder"], f["name"]))
    args = {"s": student_id}
    return {"files": found, "applications": _rows(db, "funding_applications", ("reference_number", "status", "created_at", "submitted_at"), "student_id=:s", args),
            "requests": _rows(db, "visa_requests", _REQUEST, "student_id=:s", args),
            "payments": _rows(db, "visa_payments", _PAYMENT, FILES["payment"][3], args) if "id" in _columns(db, "visa_payments") else [],
            "paid_out": _rows(db, "funding_disbursements", ("payment_status", "amount", "currency", "payment_method", "transaction_reference", "payment_date", "notes"), "student_id=:s", args),
            "money": _rows(db, "student_bank_details", ("payment_method", "bank_name", "account_last4", "mobile_money_provider", "mobile_money_number"), "student_id=:s AND application_id IS NOT NULL", args)}
