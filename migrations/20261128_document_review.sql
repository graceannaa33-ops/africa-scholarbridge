-- Africa ScholarBridge v13 (2026-11-28): national ID front/back, document review history.
-- REFERENCE ONLY. database.py applies this automatically and idempotently (`_v13_document_review_migration`).
-- Additive: one new column, one new table, two indexes. Nothing is dropped or deleted.
ALTER TABLE application_documents ADD COLUMN reviewed_by_user_id INTEGER REFERENCES users(id);  -- only if missing
CREATE TABLE IF NOT EXISTS application_document_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    application_id INTEGER NOT NULL REFERENCES student_applications(id),
    document_key TEXT NOT NULL,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    status TEXT NOT NULL,
    rejection_reason TEXT,
    uploaded_at TEXT,
    reviewed_at TEXT,
    reviewed_by_user_id INTEGER REFERENCES users(id),
    archived_reason TEXT NOT NULL,
    archived_at TEXT DEFAULT CURRENT_TIMESTAMP,
    archived_by_user_id INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_doc_history_app ON application_document_history(application_id, document_key);
CREATE INDEX IF NOT EXISTS idx_app_docs_status ON application_documents(status, document_key);
