"""Back up the database and the private uploads folder into one encrypted, checked file.

    python backup_data.py                 writes to the "backups" folder next to this file
    python backup_data.py D:\\ASB-backups  writes to another folder
    python backup_data.py --keep 30       keeps the newest 30 encrypted backups (default 14)
    python backup_data.py --verify FILE   opens a backup and checks every file in it
    python backup_data.py --encrypt-old   makes an encrypted copy of each older .zip backup; the .zip stays

Safe while the site is running: the database copy uses SQLite's online backup and is checked. Backups made before
version 27 are plain .zip files. They are never deleted by this program. The key is explained in backup_crypto.py.
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import zipfile
from datetime import datetime, timezone

import backup_crypto
from database import DB_PATH

PROJECT = os.path.dirname(os.path.abspath(__file__))
UPLOAD_ROOT = os.environ.get("UPLOAD_ROOT") or os.path.join(PROJECT, "uploads")
KEY_FILES = (".flask_secret_key", ".bank_data_key")
DATABASE, MANIFEST = "database/scholarbridge.db", "manifest.json"
PREFIX, EXT = "scholarbridge-backup-", ".asb"


def counts(conn):
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    return {t: conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0] for t in tables}


def check_database(path):
    """Row counts of a sound database, or an error."""
    conn = sqlite3.connect(path)
    try:
        if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("The database copy did not pass its integrity check.")
        return counts(conn)
    finally:
        conn.close()


def missing_uploads(conn, names):
    """Files that the database knows but that are not among ``names`` (file names without folders)."""
    missing = 0
    for table in counts(conn):
        for column in [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")') if r[1].endswith("stored_name") or r[1] in ("file_path", "stored_file", "proof_file")]:
            missing += sum(1 for r in conn.execute(f'SELECT DISTINCT "{column}" FROM "{table}" WHERE "{column}"<>\'\' AND "{column}" NOT LIKE \'uploads/%\'') if os.path.basename(r[0]) not in names)
    return missing


def _add(archive, source, name, files):
    digest, size = hashlib.sha256(), 0
    try:
        with open(source, "rb") as fh, archive.open(zipfile.ZipInfo.from_file(source, name), "w", force_zip64=True) as out:
            while block := fh.read(1024 * 1024):
                out.write(block); digest.update(block); size += len(block)
    except FileNotFoundError:  # deleted by the running site a moment ago
        return
    files[name] = [size, digest.hexdigest()]


def create_backup(target_dir, keep=14):
    """Create one verified, encrypted backup and return its path. Encrypted backups beyond ``keep`` are removed."""
    if not os.path.exists(DB_PATH):
        raise FileNotFoundError(f"No database found at {DB_PATH}")
    key = backup_crypto.load_key()[0]
    os.makedirs(target_dir, mode=0o700, exist_ok=True)
    path = os.path.join(target_dir, f"{PREFIX}{datetime.now():%Y%m%d-%H%M%S-%f}{EXT}")
    partial, files = path + ".partial", {}
    for name in os.listdir(target_dir):  # left behind when the server stopped during an earlier backup
        if name.startswith(PREFIX) and name.endswith(".partial") and time.time() - os.path.getmtime(os.path.join(target_dir, name)) > 86400:
            os.remove(os.path.join(target_dir, name))
    try:
        with tempfile.TemporaryDirectory() as work:
            copy = os.path.join(work, "scholarbridge.db")
            source, target = sqlite3.connect(DB_PATH, timeout=30), sqlite3.connect(copy)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
            rows = check_database(copy)
            with os.fdopen(os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as raw:
                sealed = backup_crypto.Writer(raw, key)
                with zipfile.ZipFile(sealed, "w", zipfile.ZIP_DEFLATED) as archive:
                    _add(archive, copy, DATABASE, files)
                    for name in KEY_FILES:  # only on a computer without the keys in its environment
                        key_path = os.path.join(os.path.dirname(DB_PATH), name)
                        if os.path.exists(key_path):
                            _add(archive, key_path, "database/" + name, files)
                    for folder, _dirs, items in os.walk(UPLOAD_ROOT):
                        for item in items:
                            full = os.path.join(folder, item)
                            _add(archive, full, "uploads/" + os.path.relpath(full, UPLOAD_ROOT).replace(os.sep, "/"), files)
                    conn = sqlite3.connect(copy)
                    try:
                        missing = missing_uploads(conn, {n.rsplit("/", 1)[-1] for n in files})
                    finally:
                        conn.close()
                    archive.writestr(MANIFEST, json.dumps({"made_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "rows": rows, "files": files,
                                                           "missing_uploads": missing}))
                sealed.close()
        verify(partial)  # read back from the disk, decrypted and compared, before it counts as a backup
        os.replace(partial, path)
    finally:
        if os.path.exists(partial):
            os.remove(partial)
    for old in sorted(f for f in os.listdir(target_dir) if f.startswith(PREFIX) and f.endswith(EXT))[:-max(1, keep)]:
        os.remove(os.path.join(target_dir, old))
    return path


def open_backup(path, work):
    """Path of the ZIP inside a backup. Plain .zip backups of earlier versions are returned as they are."""
    if not backup_crypto.is_encrypted(path):
        return path
    target = os.path.join(work, "backup.zip")
    backup_crypto.decrypt(path, target)
    return target


def verify(path):
    """Decrypt a backup and compare every file with the list inside it. Returns the list; raises when something is wrong."""
    with tempfile.TemporaryDirectory() as work:
        with zipfile.ZipFile(open_backup(path, work)) as archive:
            names = {n for n in archive.namelist() if not n.endswith("/")}
            if MANIFEST not in names:  # before version 27
                if archive.testzip() or DATABASE not in names:
                    raise RuntimeError("The backup is damaged.")
                archive.extract(DATABASE, work)
                return {"rows": check_database(os.path.join(work, DATABASE)), "files": {n: None for n in names}, "missing_uploads": None, "made_at": None}
            manifest = json.loads(archive.read(MANIFEST))
            if names - {MANIFEST} != set(manifest["files"]):
                raise RuntimeError("The files in the backup are not the ones in its list.")
            for name, (size, digest) in manifest["files"].items():
                found, read = hashlib.sha256(), 0
                with archive.open(name) as fh:
                    while block := fh.read(1024 * 1024):
                        found.update(block); read += len(block)
                if (read, found.hexdigest()) != (size, digest):
                    raise RuntimeError(f"A file in the backup is damaged ({name}).")
            archive.extract(DATABASE, work)
            if check_database(os.path.join(work, DATABASE)) != manifest["rows"]:
                raise RuntimeError("The database in the backup does not have the expected number of records.")
            return manifest


def encrypt_old(target_dir):
    """An encrypted copy next to each plain .zip backup. The .zip is never deleted here."""
    key, made = backup_crypto.load_key()[0], []
    for name in sorted(f for f in os.listdir(target_dir) if f.startswith(PREFIX) and f.endswith(".zip")):
        source = os.path.join(target_dir, name)
        path = source[:-4] + "-from-zip" + EXT + "x"  # not counted when old backups are removed
        if os.path.exists(path):
            continue
        with open(source, "rb") as fh, open(path + ".partial", "wb") as raw:
            sealed = backup_crypto.Writer(raw, key)
            shutil.copyfileobj(fh, sealed, 1024 * 1024)
            sealed.close()
        verify(path + ".partial")
        os.replace(path + ".partial", path)
        os.chmod(path, 0o600)
        made.append(os.path.basename(path))
    return made


def listing(target_dir):
    """[(name, bytes, time, encrypted)], the newest first."""
    out = []
    try:
        for name in os.listdir(target_dir):
            if name.startswith(PREFIX) and name.endswith((EXT, EXT + "x", ".zip")):
                info = os.stat(os.path.join(target_dir, name))
                out.append((name, info.st_size, info.st_mtime, not name.endswith(".zip")))
    except FileNotFoundError:
        pass
    return sorted(out, key=lambda r: r[2], reverse=True)


def backup_is_due(target_dir, now=None, hours=24):
    """True when the newest backup in the folder is older than ``hours`` (or there is none)."""
    now = now if now is not None else time.time()
    times = [r[2] for r in listing(target_dir) if not r[0].endswith("x")]
    return not times or now - max(times) >= hours * 3600


def default_dir():
    return os.environ.get("BACKUP_DIR") or os.path.join(PROJECT, "backups")


def enough_space(target_dir):
    size = sum(os.path.getsize(os.path.join(d, f)) for d, _s, files in os.walk(UPLOAD_ROOT) for f in files)
    return shutil.disk_usage(target_dir).free >= 1.5 * (os.path.getsize(DB_PATH) + size)


_one_at_a_time = threading.Lock()


def make_one(log, keep):
    """One backup for the live site. (path, None) or (None, reason). Never two at the same time."""
    target = default_dir()
    if not _one_at_a_time.acquire(blocking=False):
        return None, "A backup is being made at this moment."
    try:
        os.makedirs(target, mode=0o700, exist_ok=True)
        if not enough_space(target):
            log.error("Backup skipped: not enough free space in %s. Make the disk larger.", target)
            return None, "There is not enough free space on the disk."
        path = create_backup(target, keep)
        log.warning("Backup created and checked: %s", os.path.basename(path))
        return path, None
    except Exception as exc:
        log.exception("The backup failed.")
        return None, f"The backup failed ({type(exc).__name__}). The reason is in the server log."
    finally:
        _one_at_a_time.release()


def auto_keep():
    return int(os.environ.get("AUTO_BACKUP_KEEP") or 3)


def run_daily(log):
    """Daily backup inside the web service (Render cron jobs cannot read the service's disk). On only with
    AUTO_BACKUP=1. Keeps AUTO_BACKUP_KEEP files (default 3) and is skipped, with a log message, when space is short."""
    def loop():
        time.sleep(120)  # let the site start first
        while True:
            try:
                if backup_is_due(default_dir()):
                    make_one(log, auto_keep())
            except Exception:
                log.exception("Daily backup failed.")
            time.sleep(3600)
    threading.Thread(target=loop, name="daily-backup", daemon=True).start()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Back up the Africa ScholarBridge database and uploads.")
    parser.add_argument("target", nargs="?", default=default_dir())
    parser.add_argument("--keep", type=int, default=14)
    parser.add_argument("--verify", metavar="FILE")
    parser.add_argument("--encrypt-old", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.verify:
            found = verify(args.verify)
            print(f"The backup is sound: {sum(found['rows'].values())} records in {len(found['rows'])} tables, "
                  f"{sum(1 for n in found['files'] if n.startswith('uploads/'))} uploaded file(s).")
            return 0
        if args.encrypt_old:
            made = encrypt_old(args.target)
            print(f"{len(made)} encrypted copy/copies made and checked. The .zip files are still there and are NOT protected: "
                  "move them to a safe place or delete them yourself when you no longer need them.")
            return 0
        path = create_backup(args.target, args.keep)
        source = backup_crypto.load_key()[1]
    except (OSError, RuntimeError, sqlite3.Error, zipfile.BadZipFile) as exc:
        print(f"Backup was not completed: {exc}", file=sys.stderr)
        return 1
    print(f"Backup created, encrypted and checked: {path} ({os.path.getsize(path) / 1024 / 1024:.1f} MB)")
    if source == backup_crypto.FILE_KEY:
        print(f"Its key is in {backup_crypto.key_file()}. Copy that file to another safe place: without it the backup cannot be opened.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
