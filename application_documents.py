"""Student application document policy and upload validation."""
import os
from io import BytesIO

ALLOWED_APPLICATION_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
APPLICATION_MAX_FILE = 8 * 1024 * 1024
APPLICATION_MAX_PAGES = 60
APPLICATION_MAX_PIXELS = 60_000_000

# Document requirements are conditional (2026-11): see pathways.document_requirements.
# The admission letter is optional, a National Identity Card was added, and the
# student visa is never universally mandatory. The academic-record upload stays removed.
import pathways

APPLICATION_DOCUMENT_HELP = {key: help_text for key, (_label, help_text) in pathways.DOCUMENT_CATALOGUE.items()}


def application_docs(pathway, data=None, university_country=None):
    """[(key, label, REQUIRED|OPTIONAL|NOT APPLICABLE)] for an applicant's situation."""
    if pathway not in pathways.PATHWAYS:
        return []
    return [(key, label, requirement.upper())
            for key, label, _help, requirement in pathways.document_requirements(pathway, data or {}, university_country)]


def missing_required_application_documents(pathway, uploaded_keys, data=None, university_country=None):
    uploaded = set(uploaded_keys)
    return [label for key, label, requirement in application_docs(pathway, data, university_country)
            if requirement == "REQUIRED" and key not in uploaded]


def _has_active_content(reader):
    """JavaScript, programs to start, or attached files in a PDF. Staff open these files, so they are refused."""
    root = reader.trailer["/Root"]
    names = root.get("/Names")
    names = names.get_object() if names is not None else {}
    if "/JavaScript" in names or "/EmbeddedFiles" in names:
        return True
    actions = [root.get("/OpenAction")] + [a for page in reader.pages for a in [page.get("/AA")]]
    for action in actions:
        action = action.get_object() if hasattr(action, "get_object") else action
        if isinstance(action, dict) and (action.get("/S") in ("/JavaScript", "/Launch") or "/JS" in action):
            return True
    return False


def validate_application_upload(filename, raw):
    """Return a user-safe validation error, or None when the file is acceptable."""
    safe_name = os.path.basename(filename or "")
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in ALLOWED_APPLICATION_EXTENSIONS:
        return "Invalid file type. Upload a PDF, JPG, JPEG or PNG document."
    if not raw:
        return "The selected document is empty."
    if len(raw) > APPLICATION_MAX_FILE:
        return "The document exceeds the 8 MB per-file limit."
    try:
        if ext == ".pdf":
            if not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-2048:]:
                return "The file contents do not match the selected file extension."
            from pypdf import PdfReader
            reader = PdfReader(BytesIO(raw), strict=True)
            if reader.is_encrypted:
                return "This PDF is locked with a password. Save a copy without a password and upload that."
            if len(reader.pages) < 1:
                return "The PDF does not contain a readable page."
            if len(reader.pages) > APPLICATION_MAX_PAGES:
                return f"The PDF has more than {APPLICATION_MAX_PAGES} pages. Upload only the pages we need."
            if _has_active_content(reader):
                return "This PDF contains scripts or attached files, which are not allowed. Print it to a new PDF and upload that."
        else:
            from PIL import Image
            with Image.open(BytesIO(raw)) as image:
                expected_format = "PNG" if ext == ".png" else "JPEG"
                if image.format != expected_format:
                    return "The file contents do not match the selected file extension."
                if image.width * image.height > APPLICATION_MAX_PIXELS:
                    return "The picture is too large. Take it again at a lower resolution."
                image.verify()
            with Image.open(BytesIO(raw)) as image:  # verify() does not notice a file that was cut off
                image.draft("RGB", (2400, 2400))
                image.load()
    except Exception:
        return "The file is damaged or its contents do not match the selected file type."
    return None
