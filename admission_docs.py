"""Admission document PDFs (v11).

Two document types:

* **Admission Status Notice** - always available. Issued by Africa ScholarBridge in its own name.
  It states plainly that it is NOT an admission letter from the university and reports only the
  recorded processing status and, where recorded, the university's own decision and reference.
* **Authorized University Admission Letter** - only when (a) the university's template is marked
  Authorized with a recorded written-authorization reference, date and evidence, and (b) the
  university's acceptance has been recorded with its reference and date. The letter always states
  that it was prepared through Africa ScholarBridge under that authorization, and can be checked
  on the verification page.

Every PDF carries a unique reference, issue date, issuing organization, status, version and a
verification code + QR code. Drafts are watermarked "DRAFT - NOT VALID".
"""
import os
import secrets
import string
from datetime import date
from io import BytesIO

STATUS_NOTICE = "Admission Status Notice"
OFFICIAL_LETTER = "Authorized University Admission Letter"
DOCUMENT_TYPES = (STATUS_NOTICE, OFFICIAL_LETTER)
ISSUER = "Africa ScholarBridge"

DEFAULT_WORDING = ("We are pleased to confirm that {university} has offered {student_name} admission to "
                   "{programme} ({qualification}) for the {intake} intake.")
PLACEHOLDERS = ("student_name", "reference", "university", "programme", "qualification", "intake",
                "decision_date", "university_reference", "start_date")
_CODE_ALPHABET = string.ascii_uppercase.replace("O", "").replace("I", "") + "23456789"


def new_verification_code():
    return "-".join("".join(secrets.choice(_CODE_ALPHABET) for _ in range(4)) for _ in range(3))


def new_reference(application_reference, version):
    return f"ADM-{application_reference.replace('ASB-', '')}-V{version}-{secrets.token_hex(2).upper()}"


def official_letter_allowed(template, decision):
    """Return (allowed, reason). An official letter needs written authorization AND a recorded acceptance."""
    if template is None:
        return False, "This university has no document template."
    if template["authorization_status"] != "Authorized" or not template["authorization_reference"] \
            or not template["authorization_date"] or not template["authorization_evidence_stored_name"]:
        return False, ("Africa ScholarBridge has no recorded written authorization from this university to issue "
                       "admission letters. Only an Admission Status Notice can be prepared.")
    if decision is None or decision["decision"] != "Accepted by University":
        return False, "The university's acceptance (with its reference and date) must be recorded first."
    return True, ""


def render_wording(text, content):
    values = {k: (content.get(k) or "") for k in PLACEHOLDERS}
    out = text or DEFAULT_WORDING
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out


def build_pdf(content, document, verify_url, logo_path=None, signature_path=None):
    """Return PDF bytes for an admission document. `content` is the frozen snapshot."""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader, simpleSplit
    from reportlab.pdfgen import canvas

    buf = BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    width, height = A4
    left, right = 20 * mm, width - 20 * mm
    official = document["document_type"] == OFFICIAL_LETTER
    status = document["status"]
    c.setTitle(f"{document['document_type']} {document['reference']}")
    c.setAuthor(ISSUER)

    if status != "Issued":
        # Drafts, rejected, revoked and superseded documents are clearly marked as not valid.
        mark = {"Draft": "DRAFT - NOT ISSUED", "Revoked": "REVOKED - NOT VALID",
                "Superseded": "SUPERSEDED - NOT VALID", "Rejected": "REJECTED - NOT VALID"}.get(status, "NOT VALID")
        c.saveState()
        c.setFillColor(colors.HexColor("#d9d9d9"))
        c.setFont("Helvetica-Bold", 44)
        c.translate(width / 2, height / 2)
        c.rotate(35)
        c.drawCentredString(0, 0, mark)
        c.restoreState()

    y = height - 22 * mm
    if official and logo_path and os.path.isfile(logo_path):
        try:
            c.drawImage(ImageReader(logo_path), left, y - 14 * mm, width=28 * mm, height=18 * mm,
                        preserveAspectRatio=True, mask="auto")
        except Exception:
            pass
    c.setFillColor(colors.HexColor("#0b3d66"))
    c.setFont("Helvetica-Bold", 15)
    header = content.get("university") if official else ISSUER
    c.drawRightString(right, y, header or "")
    c.setFont("Helvetica", 9)
    c.setFillColor(colors.black)
    sub = []
    if official:
        sub = [x for x in (content.get("letterhead"), content.get("university_address"), content.get("university_contact")) if x]
    else:
        sub = ["Centralized university admission and education funding applications"]
    for line in sub:
        for part in simpleSplit(line, "Helvetica", 9, right - left - 40 * mm):
            y -= 4.5 * mm
            c.drawRightString(right, y, part)
    y -= 9 * mm
    c.setStrokeColor(colors.HexColor("#0b3d66"))
    c.setLineWidth(1.2)
    c.line(left, y, right, y)

    y -= 11 * mm
    c.setFont("Helvetica-Bold", 16)
    c.drawString(left, y, "University Admission Letter" if official else "University Admission Status Notice")
    y -= 6 * mm
    c.setFont("Helvetica-Oblique", 9)
    note = (f"Prepared and issued through {ISSUER} under the written authorization of {content.get('university')} "
            f"(authorization ref. {content.get('authorization_reference')}, {content.get('authorization_date')}).") if official else \
        (f"Issued by {ISSUER}. This is NOT an admission letter from {content.get('university') or 'the university'}. "
         "Only the university can admit a student; this notice reports the status recorded by Africa ScholarBridge.")
    for part in simpleSplit(note, "Helvetica-Oblique", 9, right - left):
        c.drawString(left, y, part)
        y -= 4.5 * mm

    def row(label, value):
        nonlocal y
        if not value:
            return
        c.setFont("Helvetica-Bold", 10)
        c.drawString(left, y, label)
        c.setFont("Helvetica", 10)
        parts = simpleSplit(str(value), "Helvetica", 10, right - left - 55 * mm)
        for i, part in enumerate(parts):
            c.drawString(left + 55 * mm, y, part)
            if i < len(parts) - 1:
                y -= 5 * mm
        y -= 6.5 * mm

    y -= 4 * mm
    row("Document reference", document["reference"])
    row("Document status", status + (" (version %d)" % document["version"]))
    row("Issue date", content.get("issue_date") or "Not issued (draft)")
    row("Issuing organization", (content.get("university") + " via " + ISSUER) if official else ISSUER)
    y -= 2 * mm
    row("Student", content.get("student_name"))
    row("Application reference", content.get("reference"))
    row("Identification", content.get("student_identification"))
    row("University", content.get("university"))
    row("Programme / course", content.get("programme"))
    row("Qualification level", content.get("qualification"))
    row("Intake", content.get("intake"))
    row("Admission status", content.get("admission_status"))
    if content.get("decision"):
        row("University decision", f"{content.get('decision')} — university reference {content.get('university_reference')}, "
                                   f"{content.get('decision_date')}")
    row("Expected start date", content.get("start_date"))
    row("Conditions", content.get("conditions"))

    if official:
        y -= 3 * mm
        c.setFont("Helvetica", 10.5)
        for part in simpleSplit(render_wording(content.get("wording"), content), "Helvetica", 10.5, right - left):
            c.drawString(left, y, part)
            y -= 5.5 * mm
        y -= 6 * mm
        if signature_path and os.path.isfile(signature_path) and status == "Issued":
            try:
                c.drawImage(ImageReader(signature_path), left, y - 14 * mm, width=40 * mm, height=16 * mm,
                            preserveAspectRatio=True, mask="auto")
            except Exception:
                pass
        y -= 18 * mm
        c.setFont("Helvetica-Bold", 10)
        c.drawString(left, y, content.get("signatory_name") or "")
        c.setFont("Helvetica", 9.5)
        c.drawString(left, y - 5 * mm, content.get("signatory_title") or "")
    else:
        y -= 3 * mm
        c.setFont("Helvetica", 9.5)
        for part in simpleSplit("Admission decisions are made only by the university. Funding, if applied for, is decided "
                                "separately. Check this notice is genuine using the code below.", "Helvetica", 9.5, right - left):
            c.drawString(left, y, part)
            y -= 5 * mm

    # Verification block
    qr = QrCodeWidget(verify_url)
    b = qr.getBounds()
    size = 28 * mm
    d = Drawing(size, size, transform=[size / (b[2] - b[0]), 0, 0, size / (b[3] - b[1]), 0, 0])
    d.add(qr)
    renderPDF.draw(d, c, right - size, 18 * mm)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(left, 36 * mm, "Verify this document")
    c.setFont("Helvetica", 9.5)
    c.drawString(left, 30 * mm, f"Verification code: {document['verification_code']}")
    c.drawString(left, 25 * mm, verify_url[:95])
    c.setFont("Helvetica", 7.5)
    c.drawString(left, 14 * mm, f"{ISSUER} · {document['reference']} · generated {date.today().isoformat()}")

    if status != "Issued":
        c.saveState()
        c.setFillColor(colors.Color(0.85, 0.1, 0.1, alpha=0.18))
        c.setFont("Helvetica-Bold", 54)
        c.translate(width / 2, height / 2)
        c.rotate(35)
        c.drawCentredString(0, 0, "DRAFT - NOT VALID" if status == "Draft" else status.upper() + " - NOT VALID")
        c.restoreState()
    c.showPage()
    c.save()
    return buf.getvalue()
