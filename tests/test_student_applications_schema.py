"""Regression tests for the additive student application schema."""
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path

class StudentApplicationSchemaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["DATABASE_PATH"] = str(Path(self.tmp.name) / "test.sqlite")
        import database
        database.DB_PATH = os.environ["DATABASE_PATH"]
        database.init_db()
        self.db = database.get_db()
        user = self.db.execute(
            "INSERT INTO users(email,password_hash,role) VALUES(?,?,?)",
            ("schema-test@example.org", "hash", "student")).lastrowid
        self.student = self.db.execute(
            "INSERT INTO students(user_id,full_name) VALUES(?,?)",
            (user, "Schema Test")).lastrowid
        self.db.commit()

    def tearDown(self):
        self.db.close()
        self.tmp.cleanup()
        os.environ.pop("DATABASE_PATH", None)

    def test_three_supported_pathways_and_unique_student_application(self):
        for pathway in ("funding", "international", "both"):
            self.db.execute("DELETE FROM student_applications WHERE student_id=?", (self.student,))
            self.db.execute(
                "INSERT INTO student_applications(student_id,reference,pathway) VALUES(?,?,?)",
                (self.student, "REF-" + pathway, pathway))
        self.db.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO student_applications(student_id,reference,pathway) VALUES(?,?,?)",
                (self.student, "REF-DUP", "funding"))

    def test_invalid_pathway_is_rejected(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "INSERT INTO student_applications(student_id,reference,pathway) VALUES(?,?,?)",
                (self.student, "REF-BAD", "visa"))

    def test_document_and_audit_tables_exist(self):
        names={r[0] for r in self.db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        self.assertTrue({"student_applications","application_documents",
                         "application_status_history","application_admin_notes","application_audit_log"} <= names)

if __name__ == "__main__":
    unittest.main()
