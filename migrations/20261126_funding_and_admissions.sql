-- Africa ScholarBridge v11 (2026-11-26): fund allocation, provider contributions, university admissions.
-- REFERENCE ONLY. database.py applies these changes automatically and idempotently on start-up
-- (`_v11_funding_and_admissions_migration`). Additive: no table is dropped or recreated, no row is deleted.
-- The only removal is the old one-active-allocation UNIQUE index (an index, not data), replaced by a plain
-- index so an applicant can receive top-up allocations from later contributions.

-- New columns (added with ALTER TABLE ... ADD COLUMN when missing):
--   student_applications: funding_requested_cents, funding_currency, funding_approved_cents, funding_approved_at, funding_approved_by_user_id
--   funding_pools: cycle_id, allow_partial
--   provider_contributions: contribution_reference, evidence_stored_name, evidence_original_name, verification_status,
--                           verified_by_user_id, verified_at, verification_note
--   funding_allocations: batch_id
--   application_disbursements: evidence_stored_name, evidence_original_name, payment_outcome, outcome_reason, outcome_at, outcome_by_user_id
-- Backfills: requested amount from each applicant's own 'Amount Requested' answer; contributions already
--   recorded as Received before v11 are marked Verified once, with a note, so existing balances do not change.

DROP INDEX IF EXISTS uq_active_allocation_per_application;
CREATE INDEX IF NOT EXISTS idx_allocations_application ON funding_allocations(application_id, status);

CREATE TABLE IF NOT EXISTS contribution_adjustments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        contribution_id INTEGER NOT NULL REFERENCES provider_contributions(id) ON DELETE RESTRICT,
        amount_delta_cents INTEGER NOT NULL CHECK (amount_delta_cents <> 0),
        reason TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Approved', 'Rejected')),
        created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        decided_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        decided_at TEXT
    );

CREATE TABLE IF NOT EXISTS allocation_batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        pool_id INTEGER NOT NULL REFERENCES funding_pools(id) ON DELETE RESTRICT,
        status TEXT NOT NULL DEFAULT 'Prepared' CHECK (status IN ('Prepared', 'Approved', 'Cancelled', 'Out of date')),
        available_cents INTEGER NOT NULL,
        total_cents INTEGER NOT NULL,
        allow_partial INTEGER NOT NULL,
        prepared_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        prepared_at TEXT DEFAULT CURRENT_TIMESTAMP,
        decided_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        decided_at TEXT,
        note TEXT
    );

CREATE TABLE IF NOT EXISTS allocation_batch_lines (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_id INTEGER NOT NULL REFERENCES allocation_batches(id) ON DELETE CASCADE,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE RESTRICT,
        queue_position INTEGER NOT NULL,
        approved_cents INTEGER NOT NULL,
        previously_allocated_cents INTEGER NOT NULL,
        proposed_cents INTEGER NOT NULL CHECK (proposed_cents >= 0),
        result TEXT NOT NULL CHECK (result IN ('Full', 'Partial', 'Waiting'))
    );

CREATE TABLE IF NOT EXISTS university_admission_decisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE RESTRICT,
        decision TEXT NOT NULL CHECK (decision IN ('Accepted by University', 'Rejected by University')),
        university_reference TEXT NOT NULL,
        decision_date TEXT NOT NULL,
        conditions TEXT,
        programme_start_date TEXT,
        evidence_stored_name TEXT,
        evidence_original_name TEXT,
        recorded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );

CREATE TABLE IF NOT EXISTS university_document_templates (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        university_id INTEGER NOT NULL UNIQUE REFERENCES universities(id) ON DELETE RESTRICT,
        address TEXT,
        contact TEXT,
        letterhead TEXT,
        signatory_name TEXT,
        signatory_title TEXT,
        wording TEXT,
        logo_stored_name TEXT,
        signature_stored_name TEXT,
        authorization_status TEXT NOT NULL DEFAULT 'Not authorized'
            CHECK (authorization_status IN ('Not authorized', 'Authorized', 'Withdrawn')),
        authorization_reference TEXT,
        authorization_date TEXT,
        authorization_evidence_stored_name TEXT,
        authorization_evidence_original_name TEXT,
        updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    );

CREATE TABLE IF NOT EXISTS admission_documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE RESTRICT,
        university_id INTEGER REFERENCES universities(id) ON DELETE RESTRICT,
        template_id INTEGER REFERENCES university_document_templates(id) ON DELETE RESTRICT,
        decision_id INTEGER REFERENCES university_admission_decisions(id) ON DELETE RESTRICT,
        document_type TEXT NOT NULL CHECK (document_type IN ('Admission Status Notice', 'Authorized University Admission Letter')),
        reference TEXT NOT NULL UNIQUE,
        verification_code TEXT NOT NULL UNIQUE,
        version INTEGER NOT NULL DEFAULT 1,
        supersedes_id INTEGER REFERENCES admission_documents(id) ON DELETE RESTRICT,
        status TEXT NOT NULL DEFAULT 'Draft' CHECK (status IN ('Draft', 'Issued', 'Rejected', 'Revoked', 'Superseded')),
        content_json TEXT NOT NULL,
        pdf_stored_name TEXT,
        prepared_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        prepared_at TEXT DEFAULT CURRENT_TIMESTAMP,
        issued_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        issued_at TEXT,
        status_reason TEXT,
        status_changed_at TEXT,
        status_changed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL
    );

CREATE TABLE IF NOT EXISTS admission_document_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        document_id INTEGER NOT NULL REFERENCES admission_documents(id) ON DELETE CASCADE,
        action TEXT NOT NULL,
        reason TEXT,
        actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );

CREATE UNIQUE INDEX IF NOT EXISTS idx_contrib_reference
    ON provider_contributions(contribution_reference) WHERE contribution_reference IS NOT NULL;
