# Snapshot of database.py from the v4 (admission & funding pathways) release, used only by
# the v5 migration test to build a pre-upgrade database. Do not import from application code.
"""
database.py
------------
All database setup lives here. We use SQLite because it needs no server -
the whole database is a single file (database/scholarbridge.db).

Every function in this file opens its own connection and closes it again,
which keeps things simple for a beginner project (no connection pooling
to worry about).
"""

import sqlite3
import os

# Local default: database/scholarbridge.db inside the project.
# Production (Render): set DATABASE_PATH=/var/data/scholarbridge.db so the
# database lives on the persistent disk and survives redeploys.
DB_PATH = os.environ.get("DATABASE_PATH") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "database", "scholarbridge.db")


def get_db():
    """Open a connection to the database.

    row_factory = sqlite3.Row lets us access columns by name, e.g. row["email"],
    instead of only by numeric index - much easier to read in templates and code.
    """
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    # timeout: several gunicorn workers may touch the file at the same time.
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level="DEFERRED")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    # Overwrite freed space with zeros on EVERY write, not only during an
    # account deletion: an UPDATE that moves a row (e.g. a form saved step
    # by step) otherwise leaves the old copy of the row - personal data -
    # in the file's free space, where a later deletion can't reach it.
    conn.execute("PRAGMA secure_delete = ON")
    return conn


def init_db():
    """Create/upgrade the schema. Serialised with a lock file on Linux so
    that several gunicorn workers starting at once (Render) don't race
    each other; on Windows (no fcntl) it simply runs."""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    try:
        import fcntl
    except ImportError:
        return _init_db()
    with open(DB_PATH + ".init.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _init_db()
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _init_db():
    """Create every table if it does not already exist.

    Running this multiple times is safe - `CREATE TABLE IF NOT EXISTS`
    only creates the table the first time.
    """
    conn = get_db()
    # WAL allows concurrent readers while a writer records login throttling or
    # ordinary application changes. SQLite may retain DELETE mode on filesystems
    # that do not support WAL; initialization remains compatible in that case.
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.DatabaseError:
        pass
    cur = conn.cursor()

    # ---------------------------------------------------------------
    # APPLICATION SETTINGS - editable by authorized admins.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # Persistent authentication throttling shared across application workers.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS login_rate_limit_attempts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bucket_key TEXT NOT NULL,
            attempted_at REAL NOT NULL
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_login_rate_attempts_bucket_time ON login_rate_limit_attempts(bucket_key, attempted_at)")
    # Legacy visa/application-fee tables and columns are retained for
    # backwards-compatible access to existing databases only. No fee
    # settings are seeded or used by the active application.

    # ---------------------------------------------------------------
    # USERS - shared login table for both students and admins.
    # `role` tells the app whether to treat this login as a student or admin.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('student', 'admin', 'super_admin')),
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            -- A composite uniqueness constraint (not a plain UNIQUE on email) is what lets
            -- the SAME email address (e.g. africascholarbridge@gmail.com) back two totally
            -- independent accounts: one row with role='admin' (Main Admin) and a separate
            -- row with role='visa_admin' (Visa Admin) - each with its own id, its own
            -- password hash, and its own session. Logging into one never touches the other.
            UNIQUE (email, role)
        )
    """)

    # ---------------------------------------------------------------
    # STUDENTS - profile information, one row per student user.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            full_name TEXT NOT NULL,
            phone TEXT,
            country TEXT,
            citizenship TEXT,
            education_level TEXT,
            institution TEXT,
            field_of_study TEXT,
            year_of_study TEXT,
            date_of_birth TEXT,
            gender TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # ADMINS - one row per admin user.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS admins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
            full_name TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # FUNDING CYCLES - e.g. "2026/2027 Funding Cycle"
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS funding_cycles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            year TEXT NOT NULL,
            open_date TEXT,
            close_date TEXT,
            review_start TEXT,
            matching_start TEXT,
            notification_date TEXT,
            status TEXT NOT NULL DEFAULT 'Open' CHECK (status IN ('Draft', 'Open', 'Closed', 'Archived')),
            is_current INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # ORGANIZATIONS - the funding providers (Mastercard Foundation, DAAD, etc.)
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS organizations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            org_type TEXT NOT NULL,
            description TEXT,
            region TEXT,
            website_url TEXT,
            logo_initial TEXT,
            verification_status TEXT NOT NULL DEFAULT 'Verified' CHECK (verification_status IN ('Verified', 'Pending', 'Unverified')),
            is_demo INTEGER NOT NULL DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Provider directory enrichment. Additive-only SQLite migration: existing
    # organizations and their funding-program relationships remain untouched.
    provider_columns = {
        "category_group": "TEXT",
        "relationship_category": "TEXT NOT NULL DEFAULT 'Pending Classification'",
        "logo_path": "TEXT",
        "logo_alt": "TEXT",
        "supported_countries": "TEXT",
        "education_levels": "TEXT",
        "funding_categories": "TEXT",
        "scholarship_programmes": "TEXT",
        "verification_source": "TEXT",
        "verification_date": "TEXT",
        "verification_notes": "TEXT",
        "partnership_confirmed_at": "TEXT",
        "partnership_evidence_path": "TEXT",
        "listing_approved": "INTEGER NOT NULL DEFAULT 0",
        "logo_display_approved": "INTEGER NOT NULL DEFAULT 0",
        "approval_basis": "TEXT",
        "approval_recorded_at": "TEXT",
    }
    existing_org_columns = {row[1] for row in cur.execute("PRAGMA table_info(organizations)").fetchall()}
    for column, definition in provider_columns.items():
        if column not in existing_org_columns:
            _add_column(cur, "organizations", column, definition)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_organizations_relationship ON organizations(relationship_category)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_organizations_verification ON organizations(verification_status)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS provider_verification_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            action TEXT NOT NULL,
            verification_source TEXT,
            notes TEXT,
            performed_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            performed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Insert the supplied names-only directory idempotently. These entries are
    # deliberately Pending until an administrator checks official evidence.
    seed_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "provider_directory_seed.json")
    if os.path.exists(seed_path):
        import json
        with open(seed_path, "r", encoding="utf-8") as seed_file:
            for entry in json.load(seed_file):
                exists = cur.execute("SELECT id FROM organizations WHERE lower(trim(name)) = lower(trim(?))", (entry["name"],)).fetchone()
                if exists:
                    # Preserve existing data; only fill the source category when blank.
                    cur.execute("UPDATE organizations SET category_group = ? WHERE id = ?",
                                (entry["category_group"], exists[0]))
                    continue
                cur.execute(
                    """INSERT INTO organizations
                       (name, org_type, description, region, website_url, logo_initial,
                        verification_status, is_demo, category_group, relationship_category)
                       VALUES (?, ?, ?, NULL, NULL, ?, 'Pending', 0, ?, 'Pending Classification')""",
                    (entry["name"], entry["category_label"],
                     "Organization listed in the Africa ScholarBridge funding directory. Check the provider profile and official channels for current programme information.",
                     entry["name"][0].upper(), entry["category_group"]),
                )

    # Replace the old placeholder copy on existing directory records without
    # overwriting descriptions that have been individually edited by an admin.
    cur.execute(
        """UPDATE organizations
           SET description = 'Organization listed in the Africa ScholarBridge funding directory. Check the provider profile and official channels for current programme information.'
           WHERE description = 'Listed in the supplied Africa ScholarBridge funding directory. Official programme details are awaiting review.'"""
    )

    # ---------------------------------------------------------------
    # FUNDING PROGRAMS - an organization can run several programs.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS funding_programs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            description TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # FUNDING OPPORTUNITIES - the actual scholarships/grants/fellowships
    # students can be matched against. Each belongs to one program.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS funding_opportunities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            program_id INTEGER NOT NULL REFERENCES funding_programs(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            funding_type TEXT NOT NULL,
            description TEXT,
            amount TEXT,
            coverage TEXT,
            eligible_countries TEXT,
            education_levels TEXT,
            fields TEXT,
            study_destination TEXT,
            eligibility_notes TEXT,
            requirements TEXT,
            required_documents TEXT,
            open_date TEXT,
            close_date TEXT,
            application_method TEXT NOT NULL DEFAULT 'Official External Application'
                CHECK (application_method IN ('Partner Application', 'Official External Application', 'Funding Match')),
            application_url TEXT,
            fully_funded INTEGER NOT NULL DEFAULT 0,
            verification_status TEXT NOT NULL DEFAULT 'Verified' CHECK (verification_status IN ('Verified', 'Pending', 'Unverified')),
            last_verified_date TEXT,
            is_open INTEGER NOT NULL DEFAULT 1,
            is_demo INTEGER NOT NULL DEFAULT 1,

            -- ---------------------------------------------------------
            -- 🏦 BANK / FUNDING PAYOUT REQUIREMENTS
            -- Whether THIS specific funding provider needs bank details
            -- from an awarded student in order to disburse/reimburse
            -- funding. Africa ScholarBridge never assumes a provider
            -- needs (or doesn't need) bank details - it is set per
            -- opportunity by the Main Admin, based on the real provider's
            -- own process. 'PROVIDER_SPECIFIC' means the requirement
            -- varies case by case and is confirmed by the provider later.
            -- ---------------------------------------------------------
            bank_details_required TEXT NOT NULL DEFAULT 'FALSE'
                CHECK (bank_details_required IN ('TRUE', 'FALSE', 'PROVIDER_SPECIFIC')),
            payment_method TEXT,          -- e.g. "Bank transfer", "Mobile money", free text set by the provider/admin
            payment_currency TEXT,        -- e.g. KES, USD - the currency the provider actually pays out in
            mobile_money_supported INTEGER NOT NULL DEFAULT 0,
            international_transfer_supported INTEGER NOT NULL DEFAULT 0,

            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # Opportunity metadata used by the provider directory and admin review tools.
    opportunity_columns = {
        "verification_source": "TEXT",
        "image_path": "TEXT",
        "is_featured": "INTEGER NOT NULL DEFAULT 0",
        "archived_at": "TEXT",
    }
    existing_opportunity_columns = {row[1] for row in cur.execute("PRAGMA table_info(funding_opportunities)").fetchall()}
    for column, definition in opportunity_columns.items():
        if column not in existing_opportunity_columns:
            _add_column(cur, "funding_opportunities", column, definition)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_funding_opportunities_featured ON funding_opportunities(is_featured, is_open)")

    # ---------------------------------------------------------------
    # LEGACY FUNDING APPLICATIONS — retained as historical records only.
    # Do not drop or rewrite this table during the application-workflow reset:
    # academic_document_* records, old uploaded files and payout records may
    # reference these rows. The retired student routes no longer create/update
    # application workflow records. A future replacement system needs its own
    # deliberate, separately reviewed migration.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS funding_applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            cycle_id INTEGER NOT NULL REFERENCES funding_cycles(id) ON DELETE CASCADE,
            reference_number TEXT UNIQUE,
            status TEXT NOT NULL DEFAULT 'Draft',
            current_step INTEGER NOT NULL DEFAULT 1,

            -- Step 1: Personal information
            full_name TEXT, date_of_birth TEXT, country TEXT, citizenship TEXT,
            phone TEXT, email TEXT, gender TEXT,

            -- Step 2: Education
            institution TEXT, education_level TEXT, course TEXT, field_of_study TEXT,
            year_of_study TEXT, academic_info TEXT, graduation_year TEXT,

            -- Step 3: Funding need
            funding_type_needed TEXT, tuition_need TEXT, accommodation_need TEXT,
            living_expenses_need TEXT, books_need TEXT, transport_need TEXT,
            technology_need TEXT, other_expenses TEXT,

            -- Step 4: Financial information
            household_situation TEXT, source_of_support TEXT,
            estimated_financial_need TEXT, funding_already_received TEXT,

            -- Step 5: Funding preferences (comma-separated values)
            preferences TEXT,

            -- Step 6: Personal statement
            personal_statement TEXT,

            -- ---------------------------------------------------------
            -- 🏦 BANK / FUNDING PAYOUT INFORMATION STEP
            -- Whether this application's "bank" step (see APPLICATION_STEPS
            -- in app.py) needs anything from the student, and whether
            -- that has been done. Computed lazily the first time the
            -- student reaches the step, by checking whether ANY of their
            -- currently-scoring funding opportunities requires bank
            -- details - a provider that doesn't require bank details
            -- never triggers this at all (NOT_REQUIRED, silently skipped).
            -- ---------------------------------------------------------
            bank_step_status TEXT NOT NULL DEFAULT 'NOT_STARTED'
                CHECK (bank_step_status IN ('NOT_STARTED', 'NOT_REQUIRED', 'ACTION_REQUIRED', 'COMPLETE')),

            -- ---------------------------------------------------------
            -- 📧 SUBMISSION CONFIRMATION EMAIL
            -- Sent once, only after the application is successfully
            -- saved as Submitted - never merely because the student
            -- clicked the button. confirmation_email_sent is the
            -- duplicate-send guard: once it is 1, application_submit()
            -- and refreshing the success page never send it again; only
            -- an explicit Main Admin "Resend Confirmation Email" action
            -- sends another one.
            -- ---------------------------------------------------------
            confirmation_email_status TEXT NOT NULL DEFAULT 'PENDING'
                CHECK (confirmation_email_status IN ('PENDING', 'SENT', 'FAILED')),
            confirmation_email_sent_at TEXT,
            confirmation_email_sent INTEGER NOT NULL DEFAULT 0,

            submitted_at TEXT,
            last_updated TEXT DEFAULT CURRENT_TIMESTAMP,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(student_id, cycle_id)
        )
    """)

    # ---------------------------------------------------------------
    # SAVED OPPORTUNITIES - a student's personal "Save for later" list
    # from the funding search/directory page. Purely a bookmark; it has
    # no bearing on matching, eligibility, or applications.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS saved_opportunities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            opportunity_id INTEGER NOT NULL REFERENCES funding_opportunities(id) ON DELETE CASCADE,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(student_id, opportunity_id)
        )
    """)

    # ---------------------------------------------------------------
    # FUNDING MATCHES - links an application to an opportunity with a score.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS funding_matches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL REFERENCES funding_applications(id) ON DELETE CASCADE,
            opportunity_id INTEGER NOT NULL REFERENCES funding_opportunities(id) ON DELETE CASCADE,
            score INTEGER NOT NULL,
            match_strength TEXT NOT NULL,
            match_type TEXT NOT NULL DEFAULT 'Potential Match'
                CHECK (match_type IN ('Eligible Match', 'Potential Match', 'Application Required', 'Partner Referral', 'Not Eligible')),
            reasons TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(application_id, opportunity_id)
        )
    """)

    # ---------------------------------------------------------------
    # PROVIDER REFERRALS - when a student proceeds to apply to a provider.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS provider_referrals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            match_id INTEGER NOT NULL REFERENCES funding_matches(id) ON DELETE CASCADE,
            status TEXT NOT NULL DEFAULT 'Referred'
                CHECK (status IN ('Referred', 'Application Started', 'Application Submitted', 'Provider Review', 'Closed')),
            referred_at TEXT DEFAULT CURRENT_TIMESTAMP,
            notes TEXT
        )
    """)

    # ---------------------------------------------------------------
    # FUNDING DECISIONS - the outcome of a provider referral.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS funding_decisions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            referral_id INTEGER NOT NULL REFERENCES provider_referrals(id) ON DELETE CASCADE,
            decision TEXT NOT NULL DEFAULT 'Pending'
                CHECK (decision IN ('Pending', 'Funded', 'Partially Funded', 'Waitlisted', 'Unsuccessful')),
            funding_amount TEXT,
            coverage TEXT,
            decision_date TEXT,
            provider_reference TEXT,
            notes TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # DOCUMENTS - checklist / uploads tied to a student's application.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL REFERENCES funding_applications(id) ON DELETE CASCADE,
            document_type TEXT NOT NULL,
            is_required INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'Missing' CHECK (status IN ('Missing', 'Uploaded', 'Verified')),
            file_path TEXT,
            uploaded_at TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # NOTIFICATIONS - in-app messages to a student.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            message TEXT NOT NULL,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # APPLICATION HISTORY - an audit trail of status changes.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS application_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL REFERENCES funding_applications(id) ON DELETE CASCADE,
            status TEXT NOT NULL,
            note TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # SCAM REPORTS - submissions from the Scam Alerts page.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS scam_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reporter_name TEXT,
            reporter_email TEXT,
            opportunity_name TEXT,
            description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'New' CHECK (status IN ('New', 'Reviewed', 'Confirmed', 'Dismissed')),
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # CONTACT MESSAGES - submissions from the Contact page.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS contact_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            category TEXT,
            subject TEXT,
            message TEXT NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # =================================================================
    # =================================================================
    # 🏦 AFRICAN BANK DIRECTORY & FUNDING PAYOUT INFORMATION
    # =================================================================

    # ---------------------------------------------------------------
    # COUNTRIES - the 54 internationally recognized African countries
    # (see banks_lib.AFRICAN_COUNTRIES for the seed data). `name` is
    # UNIQUE so `banks.country` can reference it by name, matching the
    # existing style used by visa_pricing.country elsewhere in this file.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS countries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            iso_code TEXT,
            currency TEXT,
            status TEXT NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Inactive')),
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # BANKS - the searchable bank directory, one row per licensed bank
    # per country. Only the Main Admin can add/edit/remove/verify these
    # (see /admin/banks) - students can only browse and select. Every
    # production row must be verified against the country's official
    # banking regulator before being shown as "Licensed" (see README).
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS banks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            bank_name TEXT NOT NULL,
            country TEXT NOT NULL REFERENCES countries(name) ON DELETE CASCADE,
            bank_code TEXT,
            swift_bic TEXT,
            website TEXT,
            status TEXT NOT NULL DEFAULT 'Licensed'
                CHECK (status IN ('Licensed', 'Not Currently Licensed', 'Under Review')),
            is_active INTEGER NOT NULL DEFAULT 1,
            last_verified TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # ---------------------------------------------------------------
    # STUDENT BANK DETAILS - the sensitive payout information a student
    # provides for ONE annual funding application, only ever collected
    # when a funding provider actually requires it. `account_number` is
    # stored in full (never truncated, so a legitimate provider can still
    # be paid), but every view in this app masks it before display -
    # see banks_lib.mask_account_number() and the security notes in the
    # README. verification_status = 'MANUAL_REVIEW' means the student's
    # bank wasn't in our directory and was typed in by hand - Africa
    # ScholarBridge does not claim to have verified that bank exists.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS student_bank_details (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            application_id INTEGER REFERENCES funding_applications(id) ON DELETE CASCADE,
            country TEXT NOT NULL,
            bank_id INTEGER REFERENCES banks(id) ON DELETE SET NULL,
            bank_name TEXT NOT NULL,
            account_holder_name TEXT NOT NULL,
            account_number TEXT NOT NULL,
            account_type TEXT NOT NULL DEFAULT 'Savings'
                CHECK (account_type IN ('Savings', 'Current', 'Other')),
            branch TEXT,
            bank_code TEXT,
            swift_bic TEXT,
            iban TEXT,
            routing_number TEXT,
            currency TEXT,
            mobile_money_provider TEXT,
            mobile_money_number TEXT,
            verification_status TEXT NOT NULL DEFAULT 'DIRECTORY_MATCH'
                CHECK (verification_status IN ('DIRECTORY_MATCH', 'MANUAL_REVIEW')),
            confirmed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(application_id)
        )
    """)

    # ---------------------------------------------------------------
    # FUNDING DISBURSEMENTS - the actual payout-tracking record for an
    # awarded student, one row per provider referral. Only an authorized
    # Main Admin can create or update these (see /admin/disbursements) -
    # never generated automatically as "PAID" without a real, authorized
    # payment process confirming it.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS funding_disbursements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            application_id INTEGER NOT NULL REFERENCES funding_applications(id) ON DELETE CASCADE,
            opportunity_id INTEGER REFERENCES funding_opportunities(id) ON DELETE SET NULL,
            referral_id INTEGER REFERENCES provider_referrals(id) ON DELETE SET NULL,
            amount TEXT,
            currency TEXT,
            payment_method TEXT,
            payment_status TEXT NOT NULL DEFAULT 'NOT_REQUIRED'
                CHECK (payment_status IN (
                    'NOT_REQUIRED', 'NOT_SUBMITTED', 'SUBMITTED', 'VERIFICATION_REQUIRED',
                    'APPROVED_FOR_PAYMENT', 'PROCESSING', 'PAID', 'FAILED'
                )),
            transaction_reference TEXT,
            payment_date TEXT,
            admin_id INTEGER REFERENCES admins(id) ON DELETE SET NULL,
            notes TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(referral_id)
        )
    """)

    # Existing legacy visa/payment tables and columns are deliberately
    # left untouched for non-destructive compatibility. No new legacy
    # tables, indexes, payment migrations or visa verification fields are created.

    # CAPACITY MONITORING (capacity_monitor.py). Small, self-pruning
    # tables; nothing here holds personal data beyond an internal
    # "role:user_id" key for the Recently Active Users count.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS capacity_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            host TEXT NOT NULL,
            worker TEXT NOT NULL,
            created_at REAL NOT NULL,          -- unix time
            data TEXT NOT NULL                 -- JSON: one worker's counters for one interval
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS ix_capacity_samples_created ON capacity_samples(created_at)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS capacity_active_users (
            user_key TEXT PRIMARY KEY,         -- e.g. 'student:12' (no names/emails)
            last_seen REAL NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS capacity_alert_state (
            metric TEXT PRIMARY KEY,
            level TEXT NOT NULL DEFAULT 'normal',
            pending_level TEXT,
            pending_count INTEGER NOT NULL DEFAULT 0,
            since REAL,
            last_value REAL,
            last_notified_level TEXT,
            last_notified_at REAL,
            last_attempt_at REAL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS capacity_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,          -- ISO 8601 UTC
            level TEXT NOT NULL,               -- warning / critical / recovered / info / test
            metric TEXT NOT NULL,
            value REAL,
            threshold REAL,
            message TEXT NOT NULL,
            notification_sent INTEGER NOT NULL DEFAULT 0,
            notification_error TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS ix_capacity_events_created ON capacity_events(created_at)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS capacity_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    # ---------------------------------------------------------------
    # ADMIN AUDIT LOG - one row per administrative action such as a
    # student account deletion (account_moderation.py). Deliberately has
    # NO foreign keys, so the record survives the deletion it describes.
    # Stores the student's ids and a masked e-mail only, not their data.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS admin_audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,   -- UTC
            admin_user_id INTEGER,
            admin_email TEXT NOT NULL,
            action TEXT NOT NULL,                                  -- e.g. 'delete_student_account'
            target_user_id INTEGER,
            target_student_id INTEGER,
            target_label TEXT,                                     -- masked e-mail, e.g. a***@gmail.com
            reason TEXT NOT NULL,
            details TEXT                                           -- JSON: what was removed
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS ix_admin_audit_log_created ON admin_audit_log(created_at)")

    # ---------------------------------------------------------------
    ensure_reference_data(cur)


    # Academic document preparation: additive schema; existing records are untouched.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS academic_document_preferences (
            application_id INTEGER PRIMARY KEY REFERENCES funding_applications(id) ON DELETE CASCADE,
            admission_stage TEXT NOT NULL DEFAULT 'not_applied',
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS academic_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL REFERENCES funding_applications(id) ON DELETE CASCADE,
            document_key TEXT NOT NULL,
            document_label TEXT NOT NULL,
            is_required INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'Not Started'
                CHECK (status IN ('Not Started','Prepared','Uploaded','Verified')),
            storage_name TEXT,
            original_filename TEXT,
            mime_type TEXT,
            uploaded_at TEXT,
            review_comment TEXT,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(application_id, document_key)
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_academic_documents_application ON academic_documents(application_id)")
    # Immutable metadata history for every uploaded/replaced file. Previous private
    # files remain available to authorized reviewers rather than being overwritten.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS academic_document_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            document_id INTEGER NOT NULL REFERENCES academic_documents(id) ON DELETE CASCADE,
            storage_name TEXT NOT NULL,
            original_filename TEXT NOT NULL,
            mime_type TEXT NOT NULL,
            uploaded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
            uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS academic_document_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL REFERENCES funding_applications(id) ON DELETE CASCADE,
            document_id INTEGER REFERENCES academic_documents(id) ON DELETE SET NULL,
            actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
            action TEXT NOT NULL,
            comment TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)


    # ---------------------------------------------------------------
    # UNIVERSITIES - independent from scholarship providers.
    # The names and locations are imported from the supplied 120-entry PDF.
    # Optional enrichment fields remain blank until verified by an admin.
    # ---------------------------------------------------------------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS universities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            country TEXT NOT NULL,
            location TEXT NOT NULL,
            description TEXT,
            official_website TEXT,
            logo_path TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            source_number INTEGER,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(name, country)
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_universities_country_name ON universities(country, name COLLATE NOCASE)")
    university_seed_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "university_directory_seed.json")
    if os.path.exists(university_seed_path):
        import json
        with open(university_seed_path, "r", encoding="utf-8") as seed_file:
            university_seed = json.load(seed_file)
        for entry in university_seed:
            cur.execute(
                """INSERT OR IGNORE INTO universities
                   (name, country, location, source_number, is_active)
                   VALUES (?, ?, ?, ?, 1)""",
                (entry["name"], entry["country"], entry["location"], entry["source_number"]),
            )


    # New student application system (additive; existing account/data tables preserved).
    cur.execute("""CREATE TABLE IF NOT EXISTS student_applications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
        reference TEXT NOT NULL UNIQUE,
        pathway TEXT NOT NULL CHECK(pathway IN ('funding','international','both')),
        status TEXT NOT NULL DEFAULT 'Draft',
        data_json TEXT NOT NULL DEFAULT '{}',
        submitted_at TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    cur.execute("""CREATE TABLE IF NOT EXISTS application_documents (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        document_key TEXT NOT NULL,
        original_name TEXT NOT NULL,
        stored_name TEXT NOT NULL,
        mime_type TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'Pending Review',
        rejection_reason TEXT,
        uploaded_at TEXT DEFAULT CURRENT_TIMESTAMP,
        reviewed_at TEXT,
        UNIQUE(application_id, document_key)
    )""")
    cur.execute("""CREATE TABLE IF NOT EXISTS application_status_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        status TEXT NOT NULL,
        note TEXT DEFAULT '',
        actor_user_id INTEGER REFERENCES users(id),
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    cur.execute("""CREATE TABLE IF NOT EXISTS application_admin_notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        admin_user_id INTEGER NOT NULL REFERENCES users(id),
        note TEXT NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    cur.execute("""CREATE TABLE IF NOT EXISTS application_audit_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        actor_user_id INTEGER REFERENCES users(id),
        action TEXT NOT NULL,
        details TEXT DEFAULT '',
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_student_apps_status ON student_applications(status)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_app_docs_application ON application_documents(application_id)")

    _centralized_workflow_migration(cur)
    _admission_and_funding_pathways_migration(cur)
    conn.commit()
    conn.close()


def _ensure_columns(cur, table, columns):
    existing = {row[1] for row in cur.execute(f"PRAGMA table_info({table})").fetchall()}
    for column, definition in columns.items():
        if column not in existing:
            _add_column(cur, table, column, definition)


def _centralized_workflow_migration(cur):
    """Additive schema for the centralized funding workflow (2026-11-25).

    Only CREATE TABLE IF NOT EXISTS, ADD COLUMN and CREATE INDEX IF NOT EXISTS
    are used, plus idempotent inserts of reference rows. No existing table,
    column or record is dropped or rewritten, except that any plaintext bank
    account numbers are encrypted in place (see bank_security.py).
    See migrations/20261125_centralized_workflow.sql for the reference DDL and
    the rollback notes.
    """
    import json

    # Universities: programme list for the public profile.
    _ensure_columns(cur, "universities", {"programmes": "TEXT"})

    # Seed the example African universities named in the workflow brief (names and
    # cities only; descriptions and websites stay blank until an admin verifies them).
    seed_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "university_directory_africa_seed.json")
    if os.path.exists(seed_path):
        with open(seed_path, "r", encoding="utf-8") as seed_file:
            for entry in json.load(seed_file):
                cur.execute(
                    "INSERT OR IGNORE INTO universities (name, country, location, is_active) VALUES (?, ?, ?, 1)",
                    (entry["name"], entry["country"], entry["location"]),
                )

    # Providers: display controls and contact details. partner_visible stays 0
    # until an administrator confirms a real partnership or a received contribution.
    _ensure_columns(cur, "organizations", {
        "is_platform": "INTEGER NOT NULL DEFAULT 0",
        "partner_visible": "INTEGER NOT NULL DEFAULT 0",
        "area_of_support": "TEXT",
        "contact_email": "TEXT",
        "contact_phone": "TEXT",
    })
    # Africa ScholarBridge's own programmes need an owning record because every
    # funding opportunity belongs to a funding programme. It is never listed as a provider.
    platform = cur.execute("SELECT id FROM organizations WHERE is_platform = 1 LIMIT 1").fetchone()
    if not platform:
        cur.execute(
            """INSERT INTO organizations (name, org_type, description, verification_status, is_demo,
                   relationship_category, is_platform, logo_initial)
               VALUES ('Africa ScholarBridge', 'Platform', 'Centralized education funding programmes administered by Africa ScholarBridge.',
                       'Pending', 0, 'Pending Classification', 1, 'A')""")
        platform_id = cur.lastrowid
    else:
        platform_id = platform[0]
    if not cur.execute("SELECT id FROM funding_programs WHERE organization_id = ? LIMIT 1", (platform_id,)).fetchone():
        cur.execute(
            "INSERT INTO funding_programs (organization_id, name, description) VALUES (?, ?, ?)",
            (platform_id, "Africa ScholarBridge Central Funding Programme",
             "Funding programmes administered centrally by Africa ScholarBridge."))

    # Student applications: relational links to the selected university and
    # funding programme, correction/withdrawal tracking and a revision counter.
    _ensure_columns(cur, "student_applications", {
        "university_id": "INTEGER REFERENCES universities(id) ON DELETE SET NULL",
        "opportunity_id": "INTEGER REFERENCES funding_opportunities(id) ON DELETE SET NULL",
        "status_reason": "TEXT",
        "decision_at": "TEXT",
        "withdrawn_at": "TEXT",
        "revision": "INTEGER NOT NULL DEFAULT 1",
    })
    cur.execute("CREATE INDEX IF NOT EXISTS idx_student_apps_university ON student_applications(university_id)")
    cur.execute("""CREATE TABLE IF NOT EXISTS application_revisions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL,
        status TEXT NOT NULL,
        data_json TEXT NOT NULL,
        note TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(application_id, revision)
    )""")

    # Bank details for funding disbursement (reuses student_bank_details).
    _ensure_columns(cur, "student_bank_details", {
        "student_application_id": "INTEGER REFERENCES student_applications(id) ON DELETE CASCADE",
        "account_last4": "TEXT",
        "branch_code": "TEXT",
        "ownership_confirmed_at": "TEXT",
        "review_status": "TEXT NOT NULL DEFAULT 'Not Yet Verified'",
        "review_reason": "TEXT",
        "verified_at": "TEXT",
        "verified_by_user_id": "INTEGER REFERENCES users(id) ON DELETE SET NULL",
    })
    # One active bank record per centralized application.
    cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_bank_details_student_application
                   ON student_bank_details(student_application_id) WHERE student_application_id IS NOT NULL""")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_bank_details_review ON student_bank_details(review_status)")
    cur.execute("""CREATE TABLE IF NOT EXISTS bank_detail_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        bank_detail_id INTEGER,
        student_application_id INTEGER,
        actor_user_id INTEGER,
        actor_role TEXT NOT NULL,
        action TEXT NOT NULL,
        details TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_bank_audit_app ON bank_detail_audit(student_application_id)")

    # Staff roles. Existing administrators keep full access ("Admin"); the
    # earliest administrator becomes "Super Admin" so staff roles can be managed.
    _ensure_columns(cur, "admins", {"admin_role": "TEXT NOT NULL DEFAULT 'Admin'"})
    if not cur.execute("SELECT 1 FROM admins WHERE admin_role = 'Super Admin' LIMIT 1").fetchone():
        first = cur.execute("SELECT id FROM admins ORDER BY id LIMIT 1").fetchone()
        if first:
            cur.execute("UPDATE admins SET admin_role = 'Super Admin' WHERE id = ?", (first[0],))

    cur.execute("""CREATE TABLE IF NOT EXISTS admin_notifications (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        message TEXT NOT NULL,
        link TEXT,
        is_read INTEGER NOT NULL DEFAULT 0,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")

    # Centralized funding: pools, provider contributions, allocations, disbursements.
    cur.execute("""CREATE TABLE IF NOT EXISTS funding_pools (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE,
        description TEXT,
        currency TEXT NOT NULL,
        opportunity_id INTEGER REFERENCES funding_opportunities(id) ON DELETE SET NULL,
        eligibility_rules TEXT,
        status TEXT NOT NULL DEFAULT 'Active' CHECK (status IN ('Active', 'Closed')),
        created_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    cur.execute("""CREATE TABLE IF NOT EXISTS provider_contributions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        organization_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE RESTRICT,
        pool_id INTEGER REFERENCES funding_pools(id) ON DELETE RESTRICT,
        amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
        currency TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Pledged' CHECK (status IN ('Pledged', 'Received', 'Cancelled')),
        agreement_reference TEXT,
        received_date TEXT,
        receipt_reference TEXT,
        notes TEXT,
        recorded_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
        CHECK (status <> 'Received' OR received_date IS NOT NULL)
    )""")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_contributions_pool ON provider_contributions(pool_id, status)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_contributions_org ON provider_contributions(organization_id)")
    cur.execute("""CREATE TABLE IF NOT EXISTS funding_allocations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE RESTRICT,
        pool_id INTEGER NOT NULL REFERENCES funding_pools(id) ON DELETE RESTRICT,
        amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
        currency TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Allocated' CHECK (status IN ('Allocated', 'Cancelled')),
        notes TEXT,
        approved_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        cancelled_reason TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")
    cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_active_allocation_per_application
                   ON funding_allocations(application_id) WHERE status = 'Allocated'""")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_allocations_pool ON funding_allocations(pool_id, status)")
    cur.execute("""CREATE TABLE IF NOT EXISTS application_disbursements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE RESTRICT,
        allocation_id INTEGER NOT NULL REFERENCES funding_allocations(id) ON DELETE RESTRICT,
        amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
        currency TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'Disbursement Pending'
            CHECK (status IN ('Disbursement Pending', 'Disbursed', 'Cancelled')),
        disbursement_date TEXT,
        transaction_reference TEXT,
        remarks TEXT,
        authorized_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        completed_by_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
        CHECK (status <> 'Disbursed' OR (transaction_reference IS NOT NULL AND disbursement_date IS NOT NULL))
    )""")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_app_disbursements_app ON application_disbursements(application_id)")
    cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_disbursement_transaction_reference
                   ON application_disbursements(transaction_reference) WHERE transaction_reference IS NOT NULL""")
    cur.execute("""CREATE TABLE IF NOT EXISTS disbursement_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        disbursement_id INTEGER NOT NULL REFERENCES application_disbursements(id) ON DELETE CASCADE,
        action TEXT NOT NULL,
        previous_values TEXT,
        new_values TEXT,
        reason TEXT,
        actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )""")

    # Encrypt any bank account numbers stored in plaintext by earlier releases.
    import bank_security
    bank_security.encrypt_legacy_rows(cur)


def _add_column(cur, table, col, definition):
    """ALTER TABLE ... ADD COLUMN that tolerates another process (e.g. a
    second gunicorn worker) having just added the same column."""
    try:
        cur.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
    except sqlite3.OperationalError as exc:
        if "duplicate column" not in str(exc).lower():
            raise


# Reference data required for the bank directory and payout workflow.
def ensure_reference_data(cur):
    import banks_lib  # local import: banks_lib has no database dependency
    from datetime import date

    if cur.execute("SELECT COUNT(*) FROM countries").fetchone()[0] == 0:
        cur.executemany("INSERT INTO countries (name, iso_code, currency, status) VALUES (?, ?, ?, 'Active')",
                        banks_lib.AFRICAN_COUNTRIES)
    if cur.execute("SELECT COUNT(*) FROM banks").fetchone()[0] == 0:
        today = date.today().isoformat()
        cur.executemany(
            "INSERT INTO banks (bank_name, country, bank_code, swift_bic, status, last_verified) "
            "VALUES (?, 'Kenya', NULL, NULL, 'Licensed', ?)",
            [(name, today) for name in banks_lib.KENYA_CBK_LICENSED_BANKS])




def _admission_and_funding_pathways_migration(cur):
    """Admission + funding pathways, shared profile, mobile money, maker-checker (2026-11-25, v4).

    Additive only. Component statuses for existing applications are back-filled
    once with a faithful mapping (pathways.legacy_*_status); no admission decision
    is ever inferred from an earlier funding status.
    See migrations/20261125b_admission_funding_pathways.sql.
    """
    import pathways

    _ensure_columns(cur, "student_applications", {
        "admission_status": "TEXT",
        "funding_status": "TEXT",
        "admission_note": "TEXT",
        "funding_note": "TEXT",
    })
    _ensure_columns(cur, "application_status_history", {"component": "TEXT"})
    cur.execute("""CREATE TABLE IF NOT EXISTS application_funding_choices (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        application_id INTEGER NOT NULL REFERENCES student_applications(id) ON DELETE CASCADE,
        opportunity_id INTEGER NOT NULL REFERENCES funding_opportunities(id) ON DELETE CASCADE,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(application_id, opportunity_id)
    )""")
    cur.execute("""INSERT OR IGNORE INTO application_funding_choices (application_id, opportunity_id)
                   SELECT id, opportunity_id FROM student_applications WHERE opportunity_id IS NOT NULL""")
    _ensure_columns(cur, "students", {"profile_json": "TEXT"})
    _ensure_columns(cur, "student_bank_details", {
        "disbursement_method": "TEXT NOT NULL DEFAULT 'Bank Account'",
        "account_ownership": "TEXT",
    })
    _ensure_columns(cur, "application_disbursements", {
        "approved_by_user_id": "INTEGER REFERENCES users(id) ON DELETE SET NULL",
        "approved_at": "TEXT",
    })
    _ensure_columns(cur, "universities", {"education_levels": "TEXT", "admission_info": "TEXT"})

    rows = cur.execute("""SELECT id, pathway, status FROM student_applications
                          WHERE admission_status IS NULL AND funding_status IS NULL""").fetchall()
    for app_id, pathway, status in rows:
        admission = pathways.legacy_admission_status(status) if pathways.has_admission(pathway) else None
        fund = pathways.legacy_funding_status(status) if pathways.has_funding(pathway) else None
        if pathways.has_funding(pathway):
            done = cur.execute("SELECT status FROM application_disbursements WHERE application_id=? AND status<>'Cancelled' ORDER BY id DESC LIMIT 1",
                               (app_id,)).fetchone()
            if done:
                fund = done[0]
        if admission or fund:
            cur.execute("UPDATE student_applications SET admission_status=?, funding_status=? WHERE id=?",
                        (admission, fund, app_id))

if __name__ == "__main__":
    init_db()
    print("Database initialized at", DB_PATH)
