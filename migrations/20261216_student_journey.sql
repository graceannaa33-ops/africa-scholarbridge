-- v17 reference (applied automatically by database.init_db through journey.migrate).
-- Additive only: no existing table, column or row is changed or removed.
CREATE TABLE IF NOT EXISTS student_travel_status (
        student_id INTEGER PRIMARY KEY REFERENCES students(id) ON DELETE CASCADE,
        passport_status TEXT, passport_country TEXT, passport_expiry TEXT,
        visa_status TEXT, visa_country TEXT, visa_expiry TEXT,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS student_travel_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        change TEXT NOT NULL, note TEXT, actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS application_university_preferences (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        rank INTEGER NOT NULL CHECK(rank IN (2,3)),
        university_id INTEGER NOT NULL REFERENCES universities(id),
        programme TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(application_id, rank), UNIQUE(application_id, university_id));
CREATE TABLE IF NOT EXISTS admission_assessments (
        application_id INTEGER PRIMARY KEY REFERENCES student_applications(id) ON DELETE CASCADE,
        items_json TEXT NOT NULL DEFAULT '{}', note TEXT,
        updated_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, updated_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS university_submissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        university_id INTEGER REFERENCES universities(id), programme TEXT,
        submitted_on TEXT NOT NULL, channel TEXT NOT NULL, university_reference TEXT, note TEXT,
        evidence_stored_name TEXT, evidence_original_name TEXT,
        recorded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS university_communications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        direction TEXT NOT NULL CHECK(direction IN ('Sent','Received')), channel TEXT NOT NULL,
        happened_on TEXT NOT NULL, summary TEXT NOT NULL,
        recorded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS university_admission_letters (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        decision_id INTEGER REFERENCES university_admission_decisions(id) ON DELETE CASCADE,
        university_id INTEGER REFERENCES universities(id),
        stored_name TEXT NOT NULL, original_name TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active','Replaced','Withdrawn')), status_reason TEXT,
        uploaded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS student_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        sender TEXT NOT NULL CHECK(sender IN ('student','staff')),
        sender_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        body TEXT NOT NULL, read_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE INDEX IF NOT EXISTS idx_student_messages ON student_messages(student_id, id);
CREATE INDEX IF NOT EXISTS idx_university_submissions ON university_submissions(application_id);
CREATE INDEX IF NOT EXISTS idx_university_letters ON university_admission_letters(application_id);
ALTER TABLE student_applications ADD COLUMN final_stage TEXT;
ALTER TABLE student_applications ADD COLUMN final_stage_at TEXT;
ALTER TABLE university_admission_decisions ADD COLUMN university_id INTEGER REFERENCES universities(id);
