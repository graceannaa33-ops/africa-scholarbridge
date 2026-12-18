-- Africa ScholarBridge — centralized funding workflow (2026-11-25)
-- ---------------------------------------------------------------------------
-- REFERENCE ONLY. This migration is applied automatically and idempotently by
-- database.init_db() (see _centralized_workflow_migration) when the app starts,
-- or manually with:  python database.py
-- It is additive: no table, column or row is dropped. Back up the database,
-- the uploads folder and the key files before upgrading.

-- Universities
ALTER TABLE universities ADD COLUMN programmes TEXT;
-- + idempotent INSERT OR IGNORE of university_directory_africa_seed.json

-- Providers: public partner display is opt-in and evidence-gated in the app
ALTER TABLE organizations ADD COLUMN is_platform INTEGER NOT NULL DEFAULT 0;
ALTER TABLE organizations ADD COLUMN partner_visible INTEGER NOT NULL DEFAULT 0;
ALTER TABLE organizations ADD COLUMN area_of_support TEXT;
ALTER TABLE organizations ADD COLUMN contact_email TEXT;
ALTER TABLE organizations ADD COLUMN contact_phone TEXT;
-- + one 'Africa ScholarBridge' platform organization (is_platform=1) and its
--   'Africa ScholarBridge Central Funding Programme' funding_programs row.

-- Centralized applications
ALTER TABLE student_applications ADD COLUMN university_id INTEGER REFERENCES universities(id) ON DELETE SET NULL;
ALTER TABLE student_applications ADD COLUMN opportunity_id INTEGER REFERENCES funding_opportunities(id) ON DELETE SET NULL;
ALTER TABLE student_applications ADD COLUMN status_reason TEXT;
ALTER TABLE student_applications ADD COLUMN decision_at TEXT;
ALTER TABLE student_applications ADD COLUMN withdrawn_at TEXT;
ALTER TABLE student_applications ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
CREATE TABLE IF NOT EXISTS application_revisions (id INTEGER PRIMARY KEY AUTOINCREMENT,
  application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
  revision INTEGER NOT NULL, status TEXT NOT NULL, data_json TEXT NOT NULL, note TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(application_id, revision));

-- Bank details (existing table reused; account_number now stores 'enc:v1:<token>')
ALTER TABLE student_bank_details ADD COLUMN student_application_id INTEGER REFERENCES student_applications(id) ON DELETE CASCADE;
ALTER TABLE student_bank_details ADD COLUMN account_last4 TEXT;
ALTER TABLE student_bank_details ADD COLUMN branch_code TEXT;
ALTER TABLE student_bank_details ADD COLUMN ownership_confirmed_at TEXT;
ALTER TABLE student_bank_details ADD COLUMN review_status TEXT NOT NULL DEFAULT 'Not Yet Verified';
ALTER TABLE student_bank_details ADD COLUMN review_reason TEXT;
ALTER TABLE student_bank_details ADD COLUMN verified_at TEXT;
ALTER TABLE student_bank_details ADD COLUMN verified_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_bank_details_student_application
  ON student_bank_details(student_application_id) WHERE student_application_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS bank_detail_audit (id INTEGER PRIMARY KEY AUTOINCREMENT, bank_detail_id INTEGER,
  student_application_id INTEGER, actor_user_id INTEGER, actor_role TEXT NOT NULL, action TEXT NOT NULL,
  details TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
-- + existing plaintext account numbers are encrypted in place (bank_security.encrypt_legacy_rows).

-- Staff roles: Reviewer, Support, Manager, Admin, Super Admin
ALTER TABLE admins ADD COLUMN admin_role TEXT NOT NULL DEFAULT 'Admin';
-- + the earliest admin is promoted to 'Super Admin' if none exists.
CREATE TABLE IF NOT EXISTS admin_notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT NOT NULL,
  link TEXT, is_read INTEGER NOT NULL DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP);

-- Funding: pools, provider contributions, allocations, disbursements
-- (full DDL with CHECK constraints in database.py)
--   funding_pools, provider_contributions, funding_allocations
--   (unique active allocation per application), application_disbursements
--   (Disbursed requires transaction_reference + disbursement_date; unique
--   transaction_reference), disbursement_history.

-- ROLLBACK
-- The schema change is additive, so the previous release keeps working against an
-- upgraded database for everything except bank account numbers, which are now
-- encrypted. To roll back fully, restore the pre-upgrade database backup.
-- The new tables can be removed with DROP TABLE <name>; added columns are ignored
-- by the previous release.
