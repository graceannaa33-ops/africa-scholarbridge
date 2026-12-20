-- v27.4.1 reference (applied automatically by database._one_application_per_opportunity, once, in one transaction).
-- Before: student_applications.student_id was UNIQUE (one application per student). After: one per student and opportunity.
-- SQLite cannot drop a column rule, so the table is rebuilt. Every row and id is kept and compared before COMMIT.
-- A checked copy of the database is made first in before-upgrade/scholarbridge-before-v27.4.1.db.
--   PRAGMA foreign_keys = OFF;  BEGIN IMMEDIATE;
--   CREATE TABLE student_applications_new (... same columns, student_id without UNIQUE ...);
--   INSERT INTO student_applications_new SELECT * FROM student_applications;
--   DROP TABLE student_applications;  ALTER TABLE student_applications_new RENAME TO student_applications;
--   (its indexes are created again)
CREATE UNIQUE INDEX IF NOT EXISTS uq_student_apps_opportunity ON student_applications(student_id, pathway);
--   PRAGMA foreign_key_check;  COMMIT;
ALTER TABLE application_cycle_exceptions ADD COLUMN application_id INTEGER REFERENCES student_applications(id) ON DELETE CASCADE;
-- Going back to v27.4: put back the copy from before-upgrade. Applications started after the upgrade are then lost.
