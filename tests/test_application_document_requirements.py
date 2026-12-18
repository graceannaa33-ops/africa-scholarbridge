"""Tests for the conditional application document checklist and upload validation."""
import os
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from PIL import Image
from pypdf import PdfWriter

from application_documents import (
    APPLICATION_MAX_FILE, application_docs, missing_required_application_documents,
    validate_application_upload,
)


class DocumentPolicyTests(unittest.TestCase):
    """v8 document policy: the same list for every pathway. The academic-record upload stays removed."""

    ADULT_KENYAN_KCSE = {"Secondary School Qualifications": "KCSE", "Date of Birth": "2000-01-01",
                         "Citizenship": "Kenya", "Country of Residence": "Kenya"}

    def test_catalogue_has_national_id_and_no_academic_record(self):
        for pathway in ("funding", "international", "both"):
            keys = {item[0] for item in application_docs(pathway)}
            self.assertTrue({"national_id_front", "national_id_back"} <= keys)
            self.assertFalse({"academic_record", "academic_records"} & keys)

    def test_policy_by_pathway(self):
        # v26 (owner's decision, 18 Dec 2026): a passport for every pathway. v26.1: a student visa is optional.
        visa = {"funding": "NOT APPLICABLE", "international": "OPTIONAL", "both": "OPTIONAL"}
        for pathway in ("funding", "international", "both"):
            docs = {k: req for k, _l, req in application_docs(pathway, self.ADULT_KENYAN_KCSE)}
            self.assertEqual(docs, {"national_id_front": "REQUIRED", "national_id_back": "REQUIRED", "national_id": "NOT APPLICABLE",
                                    "kcse_certificate": "OPTIONAL", "academic_transcript": "OPTIONAL", "admission_letter": "NOT APPLICABLE",
                                    "passport": "REQUIRED", "photograph": "NOT APPLICABLE",
                                    "student_visa": visa[pathway],
                                    "other_supporting": "OPTIONAL"})

    def test_missing_required_documents_block_until_uploaded(self):
        for pathway in ("funding", "international", "both"):
            required = {"national_id_front", "national_id_back", "passport"}
            for missing_key in required:
                missing = missing_required_application_documents(pathway, required - {missing_key}, self.ADULT_KENYAN_KCSE)
                self.assertEqual(len(missing), 1, (pathway, missing_key))
            self.assertEqual(missing_required_application_documents(pathway, required, self.ADULT_KENYAN_KCSE), [])

    def test_valid_pdf_is_accepted(self):
        writer = PdfWriter()
        writer.add_blank_page(width=72, height=72)
        buffer = BytesIO()
        writer.write(buffer)
        self.assertIsNone(validate_application_upload("academic-record.pdf", buffer.getvalue()))

    def test_valid_jpeg_and_png_are_accepted(self):
        for fmt, filename in (("JPEG", "photo.jpg"), ("PNG", "record.png")):
            buffer = BytesIO()
            Image.new("RGB", (2, 2), "white").save(buffer, format=fmt)
            self.assertIsNone(validate_application_upload(filename, buffer.getvalue()))

    def test_invalid_extension_is_rejected(self):
        error = validate_application_upload("record.docx", b"%PDF-1.7")
        self.assertIn("Invalid file type", error)

    def test_mismatched_file_signature_is_rejected(self):
        error = validate_application_upload("record.pdf", b"not a PDF")
        self.assertIn("do not match", error)

    def test_oversized_file_is_rejected(self):
        error = validate_application_upload(
            "record.pdf", b"%PDF-" + (b"x" * APPLICATION_MAX_FILE))
        self.assertIn("8 MB", error)


if __name__ == "__main__":
    unittest.main()
