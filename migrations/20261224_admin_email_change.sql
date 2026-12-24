-- v27.7: staff sign-in email changes, confirmed from the new mailbox.
-- Applied automatically at start-up by admin_email_change.migrate() (CREATE ... IF NOT EXISTS: safe to repeat).
-- Adds one table and one index. No existing table, column or row is changed.
CREATE TABLE IF NOT EXISTS admin_email_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    new_email TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,      -- SHA-256 of the link token; the token itself is never stored
    requested_at REAL NOT NULL,
    expires_at REAL NOT NULL,             -- requested_at + 30 minutes
    used_at REAL,
    cancelled_at REAL
);
CREATE INDEX IF NOT EXISTS idx_admin_email_changes_user ON admin_email_changes(user_id, requested_at);
