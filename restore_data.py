"""Bring back a backup made by backup_data.py: an encrypted .asb file, or a .zip file from before version 27.

    python restore_data.py FILE --test     a complete trial restore in a temporary folder; the live data is not touched
    python restore_data.py FILE            checks the backup and says what would happen
    python restore_data.py FILE --yes      restores it

STOP THE SITE before --yes. Nothing is deleted: the current database and uploads are renamed to "….replaced-<time>" next to
the restored ones, so you can go back. An encrypted backup needs its key (see backup_crypto.py).
"""
import argparse
import os
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from datetime import datetime

import backup_data
from backup_data import DATABASE, KEY_FILES, MANIFEST, UPLOAD_ROOT
from database import DB_PATH

_ALLOWED = {DATABASE, MANIFEST, *("database/" + k for k in KEY_FILES)}


def _names(archive):
    """Only the files that backup_data.py writes are accepted."""
    names = [n for n in archive.namelist() if not n.endswith("/")]
    for name in names:
        parts = name.split("/")
        if "\\" in name or ".." in parts or not (name in _ALLOWED or (parts[0] == "uploads" and len(parts) > 1 and all(parts))):
            raise RuntimeError(f"This is not an Africa ScholarBridge backup (unexpected file: {name}).")
    if DATABASE not in names:
        raise RuntimeError("The backup contains no database.")
    return names


def check(path):
    """Names in the backup, or an error when it is damaged, incomplete, needs another key or is something else."""
    with tempfile.TemporaryDirectory() as work:
        with zipfile.ZipFile(backup_data.open_backup(path, work)) as archive:
            names = _names(archive)
    backup_data.verify(path)
    return names


def _extract(path, work):
    with zipfile.ZipFile(backup_data.open_backup(path, work)) as archive:
        names = _names(archive)
        archive.extractall(work, names)
    for leftover in ("backup.zip",):  # do not keep an unencrypted copy longer than needed
        if os.path.exists(os.path.join(work, leftover)):
            os.remove(os.path.join(work, leftover))
    return os.path.join(work, *DATABASE.split("/"))


def trial(path):
    """Restore everything into a temporary folder and look at the result. Returns lines for the person."""
    names = check(path)
    with tempfile.TemporaryDirectory() as work:
        fresh = _extract(path, work)
        rows = backup_data.check_database(fresh)
        conn = sqlite3.connect(fresh)
        try:
            broken = len(conn.execute("PRAGMA foreign_key_check").fetchall())
            uploads = {f for _d, _s, files in os.walk(os.path.join(work, "uploads")) for f in files}
            missing = backup_data.missing_uploads(conn, uploads)
            secret = conn.execute("SELECT account_number FROM student_bank_details WHERE account_number LIKE 'enc:v1:%' LIMIT 1").fetchone() if "student_bank_details" in rows else None
        finally:
            conn.close()
        out = [f"Database: sound, {sum(rows.values())} records in {len(rows)} tables, {rows.get('students', 0)} students, {rows.get('student_applications', 0)} applications.",
               f"Uploaded files: {sum(1 for n in names if n.startswith('uploads/'))} restored and compared, {missing} missing."]
        if broken:
            out.append(f"Warning: {broken} record(s) point to something that does not exist.")
        if secret:
            key_file = os.path.join(work, "database", ".bank_data_key")
            out.append("Bank details: can be read with " + ("the key in the backup." if _readable(secret[0], key_file) else "the key of this computer.")
                       if _readable(secret[0], key_file) or _readable(secret[0], None)
                       else "Warning: bank details CANNOT be read with the keys available here. You also need the right BANK_DATA_ENCRYPTION_KEY.")
        return out


def _readable(value, key_file):
    """Whether the stored value opens with a key. The value itself is never shown."""
    from cryptography.fernet import Fernet, InvalidToken
    try:
        if key_file:
            with open(key_file, "rb") as fh:
                key = fh.read().strip()
        else:
            key = (os.environ.get("BANK_DATA_ENCRYPTION_KEY") or "").encode()
            if not key:
                with open(os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), ".bank_data_key"), "rb") as fh:
                    key = fh.read().strip()
        Fernet(key).decrypt(value[len("enc:v1:"):].encode())
        return True
    except (OSError, ValueError, InvalidToken):
        return False


def restore(path):
    check(path)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    db_dir = os.path.dirname(os.path.abspath(DB_PATH))
    os.makedirs(db_dir, exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(UPLOAD_ROOT)), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=db_dir) as work:
        fresh = _extract(path, work)
        backup_data.check_database(fresh)
        for suffix in ("", "-journal", "-wal", "-shm"):
            if os.path.exists(DB_PATH + suffix):
                os.replace(DB_PATH + suffix, f"{DB_PATH}.replaced-{stamp}{suffix}")
        shutil.move(fresh, DB_PATH)
        for key in KEY_FILES:
            source, target = os.path.join(work, "database", key), os.path.join(db_dir, key)
            if os.path.exists(source):
                if os.path.exists(target):
                    os.replace(target, f"{target}.replaced-{stamp}")
                shutil.move(source, target)
                os.chmod(target, 0o600)
        uploads = os.path.join(work, "uploads")
        if os.path.isdir(UPLOAD_ROOT):
            os.replace(UPLOAD_ROOT, f"{UPLOAD_ROOT.rstrip(os.sep)}.replaced-{stamp}")
        if os.path.isdir(uploads):
            shutil.move(uploads, UPLOAD_ROOT)
        else:
            os.makedirs(UPLOAD_ROOT, mode=0o700)
    return stamp


def main(argv=None):
    parser = argparse.ArgumentParser(description="Restore an Africa ScholarBridge backup.")
    parser.add_argument("backup")
    parser.add_argument("--test", action="store_true", help="try the complete restore in a temporary folder")
    parser.add_argument("--yes", action="store_true", help="replace the current database and uploads")
    args = parser.parse_args(argv)
    try:
        if args.test:
            print("Trial restore succeeded. The live data was not touched.\n  " + "\n  ".join(trial(args.backup)))
            return 0
        names = check(args.backup)
        files = sum(1 for n in names if n.startswith("uploads/"))
        if not args.yes:
            print(f"The backup is complete: 1 database and {files} uploaded file(s).")
            print(f"It would replace {DB_PATH} and {UPLOAD_ROOT}. Stop the site, then run the command again with --yes.")
            return 1
        stamp = restore(args.backup)
    except (OSError, RuntimeError, sqlite3.Error, zipfile.BadZipFile) as exc:
        print(f"Not restored: {exc}", file=sys.stderr)
        return 1
    print(f"Restored 1 database and {files} uploaded file(s). The earlier ones are kept with the ending .replaced-{stamp}. Start the site now.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
