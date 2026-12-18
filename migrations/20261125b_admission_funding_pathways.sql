-- Africa ScholarBridge — admission & funding pathways (v4, 2026-11-25)
-- ---------------------------------------------------------------------------
-- REFERENCE ONLY. Applied automatically and idempotently by database.init_db()
-- (_admission_and_funding_pathways_migration) at start-up, or with:  python database.py
-- Additive: no table, column or row is dropped. Back up the database, uploads
-- folder and key files first.

-- Pathway codes are unchanged: 'international' = University Admission,
-- 'funding' = Education Funding, 'both' = Admission + Funding.

-- Independent component decisions
ALTER TABLE student_applications ADD COLUMN admission_status TEXT;
ALTER TABLE student_applications ADD COLUMN funding_status TEXT;
ALTER TABLE student_applications ADD COLUMN admission_note TEXT;
ALTER TABLE student_applications ADD COLUMN funding_note TEXT;
ALTER TABLE application_status_history ADD COLUMN component TEXT;   -- NULL = whole application

-- Several funding programmes per application (one connected application per applicant)
CREATE TABLE IF NOT EXISTS application_funding_choices (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
  opportunity_id INTEGER NOT NULL REFERENCES funding_opportunities(id) ON DELETE CASCADE,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  UNIQUE(application_id, opportunity_id));
INSERT OR IGNORE INTO application_funding_choices (application_id, opportunity_id)
  SELECT id, opportunity_id FROM student_applications WHERE opportunity_id IS NOT NULL;

-- Shared applicant profile (extra personal/academic answers; core ones use existing students columns)
ALTER TABLE students ADD COLUMN profile_json TEXT;

-- Mobile money (existing student_bank_details table; the number is encrypted in account_number)
ALTER TABLE student_bank_details ADD COLUMN disbursement_method TEXT NOT NULL DEFAULT 'Bank Account';
ALTER TABLE student_bank_details ADD COLUMN account_ownership TEXT;
-- Bank Branch is no longer collected; existing branch values are kept.

-- Maker-checker approval of disbursements
ALTER TABLE application_disbursements ADD COLUMN approved_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL;
ALTER TABLE application_disbursements ADD COLUMN approved_at TEXT;

-- University directory details (shown only when an administrator enters them)
ALTER TABLE universities ADD COLUMN education_levels TEXT;
ALTER TABLE universities ADD COLUMN admission_info TEXT;

-- One-time back-fill of component statuses for existing applications (only where both are NULL):
--   funding:   Approved->Approved, Rejected/Not Eligible->Declined, Eligible->Eligible,
--              Under Review->Under Review, Submitted/Incomplete/corrections->Submitted, Draft->Draft;
--              overridden by the latest non-cancelled disbursement status if one exists.
--   admission: never inferred from a funding decision - Draft, Under Review and
--              correction states map across; everything else becomes 'Submitted'.
-- Retired essay answers ("Reason for Requesting Funding", "Personal Statement / ...")
-- stay inside data_json and are shown read-only.

-- ROLLBACK: restore the pre-upgrade backup. The previous release ignores the new
-- columns/tables, but disbursements approved under maker-checker and mobile money
-- records would not be understood by it.
