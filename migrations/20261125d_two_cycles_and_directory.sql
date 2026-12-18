-- Africa ScholarBridge — two-cycle calendar and original university directory (v6, 2026-11-25)
-- ---------------------------------------------------------------------------
-- REFERENCE ONLY. Applied automatically and idempotently by database.init_db()
-- (_v6_two_cycles_and_directory_migration) at start-up, or with:  python database.py
-- Additive: nothing is dropped or deleted. Back up the database, uploads and key files first.

-- 1. New columns
ALTER TABLE application_cycles ADD COLUMN admission_letters_from TEXT;
ALTER TABLE application_cycles ADD COLUMN admission_letters_to TEXT;
ALTER TABLE application_disbursements ADD COLUMN payment_method TEXT;  -- e.g. 'Mobile Money — M-PESA'

-- 2. Move the two v5 seed cycles to the v6 calendar ONLY while they still hold the exact v5 seed values
UPDATE application_cycles SET name='First Cycle 2026–2027', opens_on='2026-10-01', disbursement_to='2027-03-31',
       admission_letters_from='2027-01-01', admission_letters_to='2027-03-31'
 WHERE code='2027-JAN' AND name='January 2027 Funding Cycle' AND opens_on IS NULL AND closes_on='2026-12-31'
   AND disbursement_from='2027-01-01' AND disbursement_to='2027-01-31';
UPDATE application_cycles SET name='Second Cycle 2027', opens_on='2027-04-01', closes_on='2027-06-30',
       disbursement_from='2027-07-01', disbursement_to='2027-08-31',
       admission_letters_from='2027-07-01', admission_letters_to='2027-08-31'
 WHERE code='2027-JUN' AND name='June 2027 Funding Cycle' AND opens_on='2027-06-01'
   AND closes_on IS NULL AND disbursement_from IS NULL AND disbursement_to IS NULL;
-- Later cycles are created by the application from the standard calendar (only current/upcoming
-- ones, at most one first and one second cycle per year); cycle_type keeps its stored values:
-- 'January' = first cycle, 'June' = second cycle.

-- 3. Original 120-university directory (runs once; recorded in app_settings 'v6_university_directory').
-- The seven universities inserted by the v3 release (no source_number) are HIDDEN, never deleted:
--   University of Nairobi, Kenyatta University, Strathmore University (Kenya); Makerere University,
--   Uganda Christian University (Uganda); University of Ghana, Kwame Nkrumah University of Science and
--   Technology (Ghana)
-- and only when the record is unchanged since v3 (no description, website, logo or programmes)
-- and no application references it. Otherwise it is kept active and listed for review:
-- UPDATE universities SET is_active = 0 WHERE name = ? AND country = ? AND source_number IS NULL
--   AND description IS NULL AND official_website IS NULL AND logo_path IS NULL AND programmes IS NULL
--   AND id NOT IN (SELECT university_id FROM student_applications WHERE university_id IS NOT NULL);
-- To show one again: Admin -> Universities -> activate.
