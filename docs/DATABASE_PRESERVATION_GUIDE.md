# Keep existing data safe

## What an upgrade does

The site uses one SQLite file. At each start `database.py` creates missing tables and adds missing columns. It never drops a table, and it never removes or resets accounts, password hashes, applications, documents, money records, decisions, staff, notifications or audit logs.

Changes in v25:

| Table | Added |
|---|---|
| `contact_messages` | `status`, `staff_note`, `handled_by`, `handled_at` |
| `scam_reports` | `staff_note`, `handled_by`, `handled_at` |
| `admins` | `is_active` (existing staff stay active) |
| `app_settings` | one row with the release name |

New applications store `document_rules = 25`. Earlier ones keep the rules they were submitted under. A passport uploaded earlier for a funding application stays on record and is no longer asked for.

## Tested

Copies of databases from v15 to v24.3 were upgraded twice. No existing row of any table was lost, the integrity check passed, old accounts logged in with their old passwords, and an encrypted bank number was readable. Your own live database was not available, so follow the steps below.

## Steps

1. Make a backup and check it: [BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md).
2. Try the new version on a **copy** on your computer first.
3. Compare the numbers in Administration → Dashboard before and after.
4. Open an older application, a document and a payment record.
5. Then upgrade the live site, and keep the backup for at least a month.

## Never

- Delete or replace the `database` or `uploads` folder of a live site.
- Run the tests with `DATABASE_PATH` set to a live database.
- Edit the database file by hand. Deleting one student also deletes that student's applications and documents.

## If the upgrade fails

The site does not start and the log shows why. The copy in `before-upgrade` is untouched. Put the earlier code back, restore the copy, and keep the failed file for checking.
