# Africa ScholarBridge — Mandatory Student Application Documents

> Superseded. The rules in force are in `TRAVEL_RULES` and `DOCUMENT_POLICY` (`pathways.py`) and are explained in [PASSPORT_VISA_AND_GTDC.md](PASSPORT_VISA_AND_GTDC.md). Kept for history.

All three application pathways (Education Funding, International Studies, and Both) use the same mandatory upload checklist. The previously listed generic upload titled “Academic record for your current or most recently completed level” has been removed. It is not part of this checklist and is not required for final submission.

The following five documents are required:

1. **Upload KCSE Certificate** — a clear copy of the KCSE certificate.
2. **Upload Current University Admission Letter** — a copy of the applicant’s current university admission letter.
3. **Passport** — a clear copy of the passport bio-data page.
4. **Passport Photographs** — passport-size photograph(s); multiple images may be combined into one PDF if necessary.
5. **Student Visa** — a copy of the student visa.

## Upload controls

- Accepted file extensions: PDF, JPG, JPEG, PNG.
- Maximum size: 8 MB per file.
- Server-side validation checks the extension, size, file signature, and decodability/readability.
- Files are stored in the private `UPLOAD_ROOT/student_applications` directory, outside public static assets.
- Each upload is associated with the student's application and its document key. Applicants can securely view/download their uploads and replace them where the application status permits.
- Administrators can securely download each upload, identify missing documents, mark documents Verified or Rejected, and must provide a reason when rejecting a document. Rejection reasons are visible to applicants for correction.
- Final submission is blocked only if one or more of the five required documents is missing or its private stored file is unavailable.

## Database and migration

No database migration is required. The existing `application_documents` table supports document keys, file metadata, review status, rejection reason, and timestamps. Existing accounts, applications, historical documents, and unrelated records are preserved. Previously uploaded academic-record files, if any, are not deleted; they simply no longer satisfy or appear as a mandatory checklist item.
