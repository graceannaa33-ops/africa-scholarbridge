-- Africa ScholarBridge — two annual application/disbursement cycles (v5, 2026-11-25)
-- ---------------------------------------------------------------------------
-- REFERENCE ONLY. Applied automatically and idempotently by database.init_db()
-- (_application_cycles_migration) at start-up, or with:  python database.py
-- Additive: no table, column or row is dropped, reset or rewritten.
-- Back up the database, the uploads folder and the key files first.

CREATE TABLE IF NOT EXISTS application_cycles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL UNIQUE,                 -- e.g. 2027-JAN, 2027-JUN
    name TEXT NOT NULL,
    cycle_type TEXT NOT NULL CHECK (cycle_type IN ('January', 'June')),
    year INTEGER NOT NULL,
    opens_on TEXT, closes_on TEXT,             -- ISO dates; NULL = not set (never invented)
    disbursement_from TEXT, disbursement_to TEXT,
    accepts_funding INTEGER NOT NULL DEFAULT 1,
    accepts_admission INTEGER NOT NULL DEFAULT 1,
    is_open INTEGER NOT NULL DEFAULT 1,        -- administrators open/close applications
    notes TEXT,
    updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (cycle_type, year)
);

-- Single-use, audit-logged authorisation to submit when no cycle is accepting submissions.
CREATE TABLE IF NOT EXISTS application_cycle_exceptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES application_cycles(id) ON DELETE RESTRICT,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    reason TEXT NOT NULL,
    granted_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    expires_on TEXT, revoked_at TEXT, used_at TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS application_cycle_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cycle_id INTEGER NOT NULL REFERENCES application_cycles(id) ON DELETE CASCADE,
    action TEXT NOT NULL, details TEXT,
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

-- Seeds (INSERT OR IGNORE: never overwrites an administrator's later changes)
INSERT OR IGNORE INTO application_cycles (code, name, cycle_type, year, opens_on, closes_on, disbursement_from, disbursement_to, notes)
VALUES ('2027-JAN', 'January 2027 Funding Cycle', 'January', 2027, NULL, '2026-12-31', '2027-01-01', '2027-01-31',
        'Seeded by the v5 migration. Set the opening date if required.');
INSERT OR IGNORE INTO application_cycles (code, name, cycle_type, year, opens_on, closes_on, disbursement_from, disbursement_to, notes)
VALUES ('2027-JUN', 'June 2027 Funding Cycle', 'June', 2027, '2027-06-01', NULL, NULL, NULL,
        'Seeded by the v5 migration. Closing and disbursement dates must be set by an administrator.');

-- Applications: cycle association and staff verification (columns added only when missing)
ALTER TABLE student_applications ADD COLUMN cycle_id INTEGER REFERENCES application_cycles(id) ON DELETE RESTRICT;
ALTER TABLE student_applications ADD COLUMN verification_status TEXT NOT NULL DEFAULT 'Not Started';
ALTER TABLE student_applications ADD COLUMN verification_note TEXT;
CREATE INDEX IF NOT EXISTS idx_student_apps_cycle ON student_applications(cycle_id);

-- Backfill (done row by row in Python): applications submitted on or after 2026-11-01 - the date
-- the earlier release's own "2027 Cycle 1" (funded from January 2027) opened - are associated with
-- the cycle whose window contains their submission date. Older applications are NOT guessed: they
-- keep cycle_id NULL, are listed under "Not yet associated", and staff with the manage_cycles
-- permission can associate each one from its application page (audit-logged).
-- The legacy funding_cycles table and its records are left untouched.
