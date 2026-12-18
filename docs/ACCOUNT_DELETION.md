# Student account deletion

The Main Admin can permanently delete student accounts through Account Management.

## What is removed

- The student login and profile.
- Funding applications, application history, uploaded application documents, academic-document records, matches, referrals, decisions, notifications and saved opportunities.
- Student bank details and funding-disbursement records linked to the account.
- Contact messages and scam reports associated with the student's email address.
- The student's activity-monitoring entry and application-managed files.

## What is not removed

- Accounts with funding allocations, payments, university decisions or issued admission documents. Those records must be kept, so the app refuses the deletion and says why.
- Other students' records or administrator accounts.
- Emails already sent, infrastructure backups, database snapshots or copies held by external providers.
- Legacy visa/application-fee tables from an older database. These tables are no longer used by the active application and are retained for non-destructive database compatibility; they are not part of the current account-management workflow.

Deletion is performed transactionally. The app verifies foreign-key cleanup before committing, then removes stored files and records an audit entry. Database compaction is best-effort and does not affect whether the deletion itself succeeded.

Before deploying schema updates, keep a verified backup of the existing database and uploads directory.

## Fresh registration and ZIP/postal codes

After deletion, the same e-mail address can be used for a new student
registration. Registration creates a new user row and student row with new
primary keys, a newly generated password hash, and a fresh creation timestamp.
The initial student profile intentionally leaves `phone` NULL and does not
copy any application/profile fields from the deleted account.

The current `students` schema and registration form do not contain a ZIP or
postal-code field. A submitted `zip_code` or `postal_code` value is therefore
not stored. If a ZIP/postal-code field is introduced in a future schema change,
its initial value must be NULL/blank and it must only be populated from a value
explicitly supplied during the new registration or profile update; it must
never be restored from deleted account data, an old application, or a cached
session.
