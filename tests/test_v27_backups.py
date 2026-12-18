"""v27: encrypted backups, separate key, damage detection, trial restore, the Backups page."""
import glob
import io
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_platform_workflows import Client, _one, make_admin, register_student  # noqa: E402
from test_v21_global_scholarships import page  # noqa: E402
import backup_crypto  # noqa: E402
import backup_data  # noqa: E402


class CryptoTests(unittest.TestCase):
    def seal(self, data, key):
        path = os.path.join(self.tmp, "x.asb")
        with open(path, "wb") as fh:
            w = backup_crypto.Writer(fh, key)
            for i in range(0, len(data), 70001):
                w.write(data[i:i + 70001])
            w.close()
        return path

    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.tmp)

    def test_round_trip_at_the_block_limits(self):
        key, out = os.urandom(32), os.path.join(self.tmp, "out")
        for size in (0, 1, backup_crypto.BLOCK, backup_crypto.BLOCK + 1, 2 * backup_crypto.BLOCK, 2 * backup_crypto.BLOCK + 5):
            data = os.urandom(size)
            backup_crypto.decrypt(self.seal(data, key), out, key)
            self.assertEqual(Path(out).read_bytes(), data, size)

    def test_changes_are_noticed(self):
        key, out = os.urandom(32), os.path.join(self.tmp, "out")
        path = self.seal(os.urandom(3 * backup_crypto.BLOCK), key)
        raw = Path(path).read_bytes()
        block = backup_crypto.BLOCK + 20
        head = len(backup_crypto.MAGIC) + 8 + backup_crypto.SALT
        swapped = raw[:head] + raw[head + block:head + 2 * block] + raw[head:head + block] + raw[head + 2 * block:]
        for name, bad in {"cut in a block": raw[:-10], "last block missing": raw[:head + 2 * block], "one byte": raw[:5000] + bytes([raw[5000] ^ 1]) + raw[5001:],
                          "added": raw + b"x", "order": swapped, "empty": b""}.items():
            Path(path).write_bytes(bad)
            with self.assertRaises(RuntimeError, msg=name):
                backup_crypto.decrypt(path, out, key)
        Path(path).write_bytes(raw)
        with self.assertRaisesRegex(backup_crypto.BackupKeyError, "another key"):
            backup_crypto.decrypt(path, out, os.urandom(32))

    def test_where_the_key_comes_from(self):
        own = backup_crypto.new_key()
        clean = {"BACKUP_ENCRYPTION_KEY": "", "BANK_DATA_ENCRYPTION_KEY": "", "BACKUP_KEY_FILE": os.path.join(self.tmp, "k")}
        with mock.patch.dict(os.environ, {**clean, "APP_ENV": "production"}):
            self.assertRaises(backup_crypto.BackupKeyError, backup_crypto.load_key)
            os.environ["BANK_DATA_ENCRYPTION_KEY"] = own
            derived, source = backup_crypto.load_key()
            self.assertEqual(source, backup_crypto.SHARED_KEY)
            os.environ["BACKUP_ENCRYPTION_KEY"] = own
            self.assertNotEqual(backup_crypto.load_key()[0], derived, "never the same key for two purposes")
            os.environ["BACKUP_ENCRYPTION_KEY"] = "short"
            self.assertRaises(backup_crypto.BackupKeyError, backup_crypto.load_key)
        with mock.patch.dict(os.environ, {**clean, "APP_ENV": "development"}):
            self.assertRaises(backup_crypto.BackupKeyError, backup_crypto.load_key, create=False)
            self.assertEqual(backup_crypto.load_key(), backup_crypto.load_key())


class BackupTests(unittest.TestCase):
    """With the real programs in their own processes and a database of their own."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.tmp)
        p = lambda *a: os.path.join(self.tmp, *a)
        self.env = {"DATABASE_PATH": p("db", "site.db"), "UPLOAD_ROOT": p("up"), "BACKUP_DIR": p("bk"), "BACKUP_KEY_FILE": p("home", "backup.key"),
                    "BACKUP_ENCRYPTION_KEY": "", "BANK_DATA_ENCRYPTION_KEY": "", "APP_ENV": "development"}
        os.makedirs(p("up", "applications"))
        Path(p("up", "applications", "aa.pdf")).write_bytes(b"%PDF-PASSPORT-OF-A-STUDENT")
        self.py("import database as d, bank_security as b; d.init_db(); c=d.get_db();"
                "u=c.execute(\"INSERT INTO users(email,password_hash,role) VALUES('find-me@example.org','h','student')\").lastrowid;"
                "s=c.execute(\"INSERT INTO students(user_id,full_name) VALUES(?,'Find Me')\",(u,)).lastrowid;"
                "c.execute(\"INSERT INTO app_settings(key,value) VALUES('marker',?)\",(b.encrypt_account_number('123'),)); c.commit()")

    def py(self, code):
        r = subprocess.run([sys.executable, "-c", code], cwd=PROJECT, env={**os.environ, **self.env}, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def run_tool(self, *args):
        return subprocess.run([sys.executable, *args], cwd=PROJECT, env={**os.environ, **self.env}, capture_output=True, text=True, timeout=120)

    def backup(self):
        r = self.run_tool("backup_data.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        return sorted(glob.glob(os.path.join(self.env["BACKUP_DIR"], "*.asb")))[-1]

    def test_nothing_is_readable_and_the_key_is_elsewhere(self):
        path = self.backup()
        raw = Path(path).read_bytes()
        self.assertFalse(zipfile.is_zipfile(path))
        for words in (b"find-me", b"PASSPORT", b"SQLite", b".flask_secret_key", b"uploads/"):
            self.assertNotIn(words, raw)
        key = Path(self.env["BACKUP_KEY_FILE"])
        self.assertTrue(key.exists())
        self.assertNotIn(key.read_bytes(), raw)
        self.assertEqual(os.listdir(self.env["BACKUP_DIR"]), [os.path.basename(path)], "no key, no unfinished file")
        if os.name == "posix":
            self.assertEqual((os.stat(path).st_mode & 0o777, os.stat(key).st_mode & 0o777), (0o600, 0o600))

    def test_verify_trial_and_restore(self):
        path = self.backup()
        self.assertIn("is sound", self.run_tool("backup_data.py", "--verify", path).stdout)
        trial = self.run_tool("restore_data.py", path, "--test")
        self.assertEqual(trial.returncode, 0, trial.stderr)
        self.assertIn("1 students", trial.stdout)
        self.assertIn("1 restored and compared, 0 missing", trial.stdout)
        self.py("import database as d; c=d.get_db(); c.execute('DELETE FROM students'); c.execute('DELETE FROM users'); c.commit()")
        os.remove(os.path.join(self.env["UPLOAD_ROOT"], "applications", "aa.pdf"))
        r = self.run_tool("restore_data.py", path, "--yes")
        self.assertEqual(r.returncode, 0, r.stderr)
        conn = sqlite3.connect(self.env["DATABASE_PATH"])
        self.assertEqual(conn.execute("SELECT full_name FROM students").fetchall(), [("Find Me",)]); conn.close()
        self.assertEqual(Path(self.env["UPLOAD_ROOT"], "applications", "aa.pdf").read_bytes(), b"%PDF-PASSPORT-OF-A-STUDENT")
        self.assertEqual(glob.glob(os.path.join(self.tmp, "**", "backup.zip"), recursive=True), [], "no unencrypted copy is left")

    def test_damage_and_a_lost_key_change_nothing(self):
        path = self.backup()
        before = Path(self.env["DATABASE_PATH"]).read_bytes()
        raw = bytearray(Path(path).read_bytes()); raw[len(raw) // 2] ^= 1
        bad = os.path.join(self.tmp, "bad.asb"); Path(bad).write_bytes(raw)
        for args in ((bad, "--yes"), (bad, "--test")):
            self.assertIn("damaged", self.run_tool("restore_data.py", *args).stderr)
        os.rename(self.env["BACKUP_KEY_FILE"], self.env["BACKUP_KEY_FILE"] + ".away")
        self.assertIn("key was not found", self.run_tool("restore_data.py", path, "--yes").stderr)
        self.assertFalse(os.path.exists(self.env["BACKUP_KEY_FILE"]), "no new key is made while restoring")
        self.assertEqual(Path(self.env["DATABASE_PATH"]).read_bytes(), before)
        self.assertTrue(os.path.isdir(self.env["UPLOAD_ROOT"]))

    def old_zip(self):
        os.makedirs(self.env["BACKUP_DIR"], exist_ok=True)
        path = os.path.join(self.env["BACKUP_DIR"], "scholarbridge-backup-20260101-000000-000000.zip")
        conn, copy = sqlite3.connect(self.env["DATABASE_PATH"]), sqlite3.connect(os.path.join(self.tmp, "c.db"))
        conn.backup(copy); conn.close(); copy.close()
        with zipfile.ZipFile(path, "w") as z:
            z.write(os.path.join(self.tmp, "c.db"), "database/scholarbridge.db")
            z.writestr("uploads/applications/aa.pdf", b"%PDF-PASSPORT-OF-A-STUDENT")
        return path

    def test_older_zip_backups_stay_and_still_work(self):
        old = self.old_zip()
        self.assertEqual(self.run_tool("restore_data.py", old, "--test").returncode, 0)
        for _ in range(3):
            self.assertEqual(self.run_tool("backup_data.py", "--keep", "1").returncode, 0)
        self.assertEqual(len(glob.glob(os.path.join(self.env["BACKUP_DIR"], "*.asb"))), 1)
        self.assertTrue(os.path.exists(old), "never deleted by the program")
        self.assertIn("1 encrypted", self.run_tool("backup_data.py", "--encrypt-old").stdout)
        self.assertIn("0 encrypted", self.run_tool("backup_data.py", "--encrypt-old").stdout)
        self.assertTrue(os.path.exists(old))
        [sealed] = glob.glob(os.path.join(self.env["BACKUP_DIR"], "*.asbx"))
        self.assertEqual(self.run_tool("restore_data.py", sealed, "--test").returncode, 0)
        self.assertEqual(self.run_tool("restore_data.py", old, "--yes").returncode, 0)

    def test_a_zip_of_something_else_is_refused(self):
        path = os.path.join(self.tmp, "evil.zip")
        for name in ("../evil.py", "database/app.py", "templates/base.html"):
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("database/scholarbridge.db", b"x"); z.writestr(name, b"x")
            self.assertIn("unexpected file", self.run_tool("restore_data.py", path, "--yes").stderr)


class BackupPageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, self.tmp)
        p = mock.patch.dict(os.environ, {"BACKUP_DIR": self.tmp, "BACKUP_KEY_FILE": os.path.join(self.tmp, "k", "key")}); p.start(); self.addCleanup(p.stop)

    def test_only_a_super_admin(self):
        for role in ("Admin", "Reviewer", "Support"):
            self.assertEqual(make_admin(role).get("/admin/backups").status_code, 403, role)
        client, _e, _r = register_student()
        self.assertEqual((client.get("/admin/backups").status_code, Client().get("/admin/backups").status_code), (302, 302))

    def test_make_check_and_download(self):
        admin = make_admin()
        self.assertIn("data-backup-late", page("/admin/backups", admin))
        admin.post("/admin/backups", {"action": "create"})
        html = page("/admin/backups", admin)
        name = re.search(r'data-backup="([^"]+)"', html).group(1)
        self.assertNotIn("data-backup-late", html)
        admin.post("/admin/backups", {"action": "verify", "name": name})
        self.assertIn("The backup is sound", page("/admin/backups", admin))
        self.assertEqual(admin.post("/admin/backups", {"action": "download", "name": name, "current_password": "wrong"}).status_code, 302)
        r = admin.post("/admin/backups", {"action": "download", "name": name, "current_password": "admin-password-123"})
        self.assertEqual((r.status_code, r.data), (200, Path(self.tmp, name).read_bytes()))
        self.assertIsNotNone(_one("SELECT 1 FROM admin_audit_log WHERE action='backup_downloaded' AND reason=?", (name,)))
        for bad in ("../k/key", "/etc/passwd", "k/key"):
            self.assertEqual(admin.post("/admin/backups", {"action": "download", "name": bad, "current_password": "admin-password-123"}).status_code, 302)


if __name__ == "__main__":
    unittest.main()
