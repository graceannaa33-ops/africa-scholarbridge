-- v16 reference (applied automatically by database.init_db / python database.py via directory.migrate).
-- Additive only: no table, column or row is dropped, and text entered by staff is never overwritten.
ALTER TABLE universities ADD COLUMN continent TEXT;
ALTER TABLE universities ADD COLUMN admission_url TEXT;
ALTER TABLE universities ADD COLUMN scholarship_url TEXT;
ALTER TABLE universities ADD COLUMN international_info TEXT;
ALTER TABLE universities ADD COLUMN subject_areas TEXT;       -- subject areas separated by |
ALTER TABLE universities ADD COLUMN founded_year INTEGER;
ALTER TABLE universities ADD COLUMN institution_type TEXT;
ALTER TABLE universities ADD COLUMN data_sources TEXT;        -- source codes, see directory.SOURCE_NAMES
ALTER TABLE universities ADD COLUMN verified_on TEXT;
ALTER TABLE universities ADD COLUMN image_path TEXT;
ALTER TABLE universities ADD COLUMN registry_id TEXT;         -- ROR identifier
ALTER TABLE universities ADD COLUMN display_rank INTEGER;     -- order of the first directory page
ALTER TABLE funding_opportunities ADD COLUMN seed_key TEXT;
ALTER TABLE funding_opportunities ADD COLUMN timing_note TEXT;
ALTER TABLE users ADD COLUMN email_verified_at TEXT;
ALTER TABLE users ADD COLUMN email_verification_required INTEGER NOT NULL DEFAULT 0;  -- 1 only for accounts created from v16
CREATE TABLE admin_broadcasts (id INTEGER PRIMARY KEY AUTOINCREMENT, audience TEXT NOT NULL, message TEXT NOT NULL,
    recipients INTEGER NOT NULL DEFAULT 0, created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP);
-- Rollback: restore the database backup taken before the upgrade. Earlier code also runs on the upgraded
-- database, because the extra columns and rows are ignored by it.
