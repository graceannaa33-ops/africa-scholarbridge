-- Africa ScholarBridge student application system
-- Additive migration: existing users, student profiles and legacy records are preserved.
-- The application also applies these CREATE TABLE statements automatically in database.init_db().
CREATE TABLE IF NOT EXISTS student_applications (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
 reference TEXT NOT NULL UNIQUE,
 pathway TEXT NOT NULL CHECK(pathway IN ('funding','international','both')),
 status TEXT NOT NULL DEFAULT 'Draft',
 data_json TEXT NOT NULL DEFAULT '{}',
 submitted_at TEXT,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS application_documents (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
 document_key TEXT NOT NULL, original_name TEXT NOT NULL, stored_name TEXT NOT NULL,
 mime_type TEXT NOT NULL, size_bytes INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'Pending Review', rejection_reason TEXT,
 uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP, reviewed_at TEXT,
 UNIQUE(application_id, document_key)
);
CREATE TABLE IF NOT EXISTS application_status_history (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
 status TEXT NOT NULL, note TEXT DEFAULT '', actor_user_id INTEGER REFERENCES users(id),
 created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS application_admin_notes (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
 admin_user_id INTEGER NOT NULL REFERENCES users(id), note TEXT NOT NULL,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_student_apps_status ON student_applications(status);
CREATE INDEX IF NOT EXISTS idx_app_docs_application ON application_documents(application_id);

CREATE TABLE IF NOT EXISTS application_audit_log (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
 actor_user_id INTEGER REFERENCES users(id), action TEXT NOT NULL,
 details TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
