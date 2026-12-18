-- v18 reference (applied automatically by database.init_db).
-- Adds columns and tables. Only the dates of current and future cycles that still had the earlier standard dates are changed.
ALTER TABLE students ADD COLUMN first_name TEXT;
ALTER TABLE students ADD COLUMN middle_name TEXT;
ALTER TABLE students ADD COLUMN last_name TEXT;
ALTER TABLE students ADD COLUMN registration_country TEXT;
ALTER TABLE students ADD COLUMN country_iso TEXT;
ALTER TABLE students ADD COLUMN calling_code TEXT;
CREATE TABLE IF NOT EXISTS eligible_countries (
    country TEXT PRIMARY KEY, iso TEXT NOT NULL, calling_code TEXT NOT NULL,
    is_eligible INTEGER NOT NULL DEFAULT 1,
    updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
-- eligible_countries is filled with the African countries of countries_lib.py; registration_country, country_iso and
-- calling_code are filled for existing students whose country is African (student_accounts.migrate).
ALTER TABLE student_applications ADD COLUMN travel_requested_at TEXT;
ALTER TABLE student_applications ADD COLUMN document_rules INTEGER;
ALTER TABLE student_travel_status ADD COLUMN answer TEXT;
-- Cycle dates: see cycles.migrate. Example for the first cycle of 2027:
UPDATE application_cycles SET opens_on='2026-11-01', closes_on='2027-01-31', disbursement_from='2027-02-01', disbursement_to='2027-04-30',
    admission_letters_from='2027-02-01', admission_letters_to='2027-04-30'
 WHERE cycle_type='January' AND year=2027 AND opens_on='2026-10-01' AND closes_on='2026-12-31'
   AND disbursement_from='2027-01-01' AND disbursement_to='2027-03-31';
