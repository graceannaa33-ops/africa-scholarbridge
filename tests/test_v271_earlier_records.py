"""v27.1: the database of the website that was online before version 5 (payment choice, visa requests, uploads)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, _db, _one, make_admin, register_student  # noqa: E402
from test_v21_global_scholarships import page  # noqa: E402
import app as app_module  # noqa: E402
import bank_security  # noqa: E402
import database  # noqa: E402
import earlier_records  # noqa: E402

# The columns used here, as the earlier website made them.
OLD = """
CREATE TABLE IF NOT EXISTS visa_requests (id INTEGER PRIMARY KEY, request_number TEXT, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    payment_status TEXT, payment_verified INTEGER DEFAULT 0, passport_number TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS visa_documents (id INTEGER PRIMARY KEY, request_id INTEGER NOT NULL REFERENCES visa_requests(id) ON DELETE CASCADE, document_type TEXT, stored_file TEXT, file_path TEXT);
CREATE TABLE IF NOT EXISTS visa_payments (id INTEGER PRIMARY KEY, request_id INTEGER REFERENCES visa_requests(id) ON DELETE CASCADE,
    student_id INTEGER REFERENCES students(id) ON DELETE CASCADE, payment_status TEXT, submitted_amount TEXT, proof_file TEXT);
"""


def put(folder, name, data=b"%PDF-old"):
    path = os.path.join(app_module.UPLOAD_ROOT, folder, name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return path


class EarlierRecordsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        conn = _db(); conn.executescript(OLD)
        for table, column in (("student_bank_details", "payment_method"), ("funding_applications", "visa_document_path")):
            if column not in {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
        conn.commit(); conn.close()

    @classmethod
    def tearDownClass(cls):
        conn = _db()
        for table in ("visa_payments", "visa_documents", "visa_requests"):
            conn.execute(f"DROP TABLE {table}")
        conn.commit(); conn.close()

    def setUp(self):
        self.client, self.email, _r = register_student()
        conn = _db()
        self.sid = conn.execute("SELECT s.id FROM students s JOIN users u ON u.id=s.user_id WHERE u.email=?", (self.email,)).fetchone()[0]
        n = self.sid
        self.paths = [put("funding_documents", f"fund{n}.pdf"), put("visa_application_documents", f"visa{n}.pdf"), put("payment_proofs", f"proof{n}.jpg")]
        cycle = lambda k: conn.execute("INSERT INTO funding_cycles(name,year,open_date,close_date,status) VALUES(?,'2025','2025-01-01','2025-03-01','Closed')", (f"Old {n}-{k}",)).lastrowid
        f, self.other = [conn.execute("INSERT INTO funding_applications(student_id,cycle_id,status) VALUES(?,?,'Submitted')", (n, cycle(k))).lastrowid for k in (1, 2)]
        self.fid = f
        self.doc = conn.execute("INSERT INTO documents(application_id,document_type,file_path) VALUES(?,'CV',?)", (f, f"funding_documents/fund{n}.pdf")).lastrowid
        conn.execute("INSERT INTO documents(application_id,document_type,file_path) VALUES(?,'Old placeholder','uploads/doc-1.pdf')", (f,))
        v = conn.execute("INSERT INTO visa_requests(request_number,student_id,payment_status,payment_verified,passport_number) VALUES(?,?,'PAYMENT_VERIFIED',1,'AK1234567')", (f"VR-{n}", n)).lastrowid
        conn.execute("INSERT INTO visa_documents(request_id,document_type,stored_file) VALUES(?,'National ID',?)", (v, f"visa{n}.pdf"))
        conn.execute("INSERT INTO visa_payments(request_id,student_id,payment_status,submitted_amount,proof_file) VALUES(?,?,'PAYMENT_VERIFIED','1500',?)", (v, n, f"proof{n}.jpg"))
        conn.commit(); conn.close()

    def test_an_empty_account_number_does_not_stop_the_start(self):
        conn = _db()
        add = lambda fid, number, method, mobile: conn.execute("""INSERT INTO student_bank_details(student_id,application_id,country,bank_name,account_holder_name,account_number,payment_method,
                                          mobile_money_provider,mobile_money_number) VALUES(?,?,'','','',?,?,'M-PESA',?)""", (self.sid, fid, number, method, mobile)).lastrowid
        mobile, bank = add(self.fid, "", "mobile_money", "0712 345 678"), add(self.other, "00998877", "bank", None)
        conn.commit(); conn.close()
        for _ in range(2):
            database.init_db()
        row = _one("SELECT * FROM student_bank_details WHERE id=?", (mobile,))
        self.assertEqual((row["account_number"], row["mobile_money_number"], row["disbursement_method"]), ("", "0712 345 678", "Mobile Money"))
        row = _one("SELECT * FROM student_bank_details WHERE id=?", (bank,))
        self.assertEqual((bank_security.decrypt_account_number(row["account_number"]), row["disbursement_method"]), ("00998877", "Bank Account"))

    def test_staff_can_read_everything_and_open_the_files(self):
        admin = make_admin("Admin")
        self.assertIn("1 paid", page(f"/admin/earlier-records?q={self.email}", admin))
        html = page(f"/admin/earlier-records/{self.sid}", admin)
        for words in (f"VR-{self.sid}", "AK1234567", "1500", "CV", "National ID", "Proof of payment"):
            self.assertIn(words, html)
        self.assertEqual(html.count("data-earlier-file"), 3, "a placeholder is not a file")
        r = admin.get(f"/admin/earlier-records/{self.sid}/file/funding/{self.doc}")
        self.assertEqual((r.status_code, r.data), (200, b"%PDF-old"))
        self.assertIsNotNone(_one("SELECT 1 FROM admin_audit_log WHERE action='earlier_file_opened' AND target_label=?", (f"Student {self.sid}",)))

    def test_nobody_else(self):
        path = f"/admin/earlier-records/{self.sid}"
        for p in (path, "/admin/earlier-records", f"{path}/file/funding/{self.doc}"):
            self.assertEqual((make_admin("Reviewer").get(p).status_code, Client().get(p).status_code), (403, 302), p)
        admin = make_admin("Admin")
        self.assertEqual(admin.get(f"/admin/earlier-records/{self.sid + 1}/file/funding/{self.doc}").status_code, 404, "only through the right student")
        self.assertEqual(admin.get(f"{path}/file/other/{self.doc}").status_code, 404)

    def test_a_path_in_the_database_cannot_leave_the_folder(self):
        for value in ("../app.py", "funding_documents/../../app.py", "a\\b.pdf", "..", "/etc/passwd", "", None):
            self.assertIsNone(earlier_records._stored("funding_documents", value), value)
        self.assertEqual(earlier_records._stored("funding_documents", "funding_documents/a.pdf"), "a.pdf")

    def test_deleting_the_account_removes_the_earlier_files_too(self):
        import account_moderation
        conn = _db()
        uid = conn.execute("SELECT user_id FROM students WHERE id=?", (self.sid,)).fetchone()[0]
        dirs = {"": app_module.UPLOAD_ROOT, **{f: os.path.join(app_module.UPLOAD_ROOT, f) for _t, _c, f, _w in earlier_records.FILES.values()}}
        conn.commit(); conn.execute("PRAGMA foreign_keys = ON")  # as in the site
        outcome, info = account_moderation.delete_student_account(conn, uid, 1, "boss@example.org", "Asked by the student", dirs)
        conn.close()
        self.assertEqual((outcome, info["files"]["failed"]), ("deleted", 0))
        self.assertEqual([p for p in self.paths if os.path.exists(p)], [])
        self.assertIsNone(_one("SELECT 1 FROM visa_requests WHERE student_id=?", (self.sid,)))


if __name__ == "__main__":
    unittest.main()
