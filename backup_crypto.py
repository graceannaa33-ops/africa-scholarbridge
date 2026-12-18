"""Encrypted backup files (.asb): AES-256-GCM in blocks of one megabyte, so a large backup needs little memory.

A wrong key, a changed byte, missing blocks and a file that was cut off are all noticed before anything is restored.

Where the key comes from, in this order:
1. BACKUP_ENCRYPTION_KEY, 32 random bytes as text:  python backup_crypto.py new-key
2. In production without it: worked out from BANK_DATA_ENCRYPTION_KEY, so a backup is never written unprotected.
3. On your own computer: a key file in your user folder, outside the project and outside the backups.

Keep the key away from the backups, for example in a password manager. Without it a backup cannot be opened by anyone.
"""
import base64
import hashlib
import os
import struct
import sys

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC, SALT, BLOCK = b"ASBBACKUP1\n", 16, 1024 * 1024
OWN_KEY, SHARED_KEY, FILE_KEY = "BACKUP_ENCRYPTION_KEY", "BANK_DATA_ENCRYPTION_KEY", "key file"


class BackupKeyError(RuntimeError):
    pass


def key_file():
    return os.environ.get("BACKUP_KEY_FILE") or os.path.join(os.path.expanduser("~"), ".africa-scholarbridge", "backup.key")


def new_key():
    return base64.urlsafe_b64encode(os.urandom(32)).decode()


def _decode(text, name):
    try:
        raw = base64.urlsafe_b64decode(text.strip())
    except ValueError:
        raw = b""
    if len(raw) != 32:
        raise BackupKeyError(f"{name} is not a valid key. Make one with: python backup_crypto.py new-key")
    return raw


def load_key(create=True):
    """(32 bytes, where it came from)."""
    own = (os.environ.get(OWN_KEY) or "").strip()
    if own:
        return _decode(own, OWN_KEY), OWN_KEY
    if os.environ.get("APP_ENV", os.environ.get("FLASK_ENV", "")).lower() == "production":
        shared = (os.environ.get(SHARED_KEY) or "").strip()
        if not shared:
            raise BackupKeyError("Set BACKUP_ENCRYPTION_KEY. Without a key no backup is written.")
        return HKDF(hashes.SHA256(), 32, None, b"africa-scholarbridge backup key").derive(shared.encode()), SHARED_KEY
    path = key_file()
    if create and not os.path.exists(path):
        os.makedirs(os.path.dirname(os.path.abspath(path)), mode=0o700, exist_ok=True)
        try:
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as fh:
                fh.write(new_key())
        except FileExistsError:
            pass
    if not os.path.exists(path):
        raise BackupKeyError(f"The backup key was not found. Set {OWN_KEY}, or put the key file back at {path}.")
    with open(path) as fh:
        return _decode(fh.read(), path), FILE_KEY


def fingerprint(key):
    """Eight characters that tell which key a file needs. They reveal nothing about the key."""
    return hashlib.sha256(b"backup key fingerprint|" + key).hexdigest()[:8]


def _file_key(key, salt):
    return AESGCM(HKDF(hashes.SHA256(), 32, salt, b"africa-scholarbridge backup file").derive(key))


def _nonce(number, last):
    return struct.pack(">IIIB", 0, 0, number, 1 if last else 0)[1:]


class Writer:
    """A file for zipfile to write to. Nothing unencrypted reaches the disk. Call close() at the end."""

    def __init__(self, fh, key):
        self.fh, self.buffer, self.number = fh, bytearray(), 0
        salt = os.urandom(SALT)
        self.head = MAGIC + fingerprint(key).encode() + salt
        self.cipher = _file_key(key, salt)
        fh.write(self.head)

    def write(self, data):
        self.buffer += data
        while len(self.buffer) > BLOCK:  # the last block is always written by close()
            self._block(bytes(self.buffer[:BLOCK]), False)
            del self.buffer[:BLOCK]
        return len(data)

    def _block(self, data, last):
        sealed = self.cipher.encrypt(_nonce(self.number, last), data, self.head)
        self.fh.write(struct.pack(">I", len(sealed)) + sealed)
        self.number += 1

    def flush(self):
        pass

    def close(self):
        self._block(bytes(self.buffer), True)
        self.fh.flush()
        os.fsync(self.fh.fileno())


def is_encrypted(path):
    with open(path, "rb") as fh:
        return fh.read(len(MAGIC)) == MAGIC


def decrypt(path, target, key=None):
    """Write the ZIP inside ``path`` to ``target``. Raises when the key is wrong or anything was changed."""
    key = key or load_key(create=False)[0]
    size = os.path.getsize(path)
    with open(path, "rb") as fh, open(target, "wb") as out:
        head = fh.read(len(MAGIC) + 8 + SALT)
        if len(head) < len(MAGIC) + 8 + SALT or not head.startswith(MAGIC):
            raise RuntimeError("This is not an encrypted Africa ScholarBridge backup.")
        needed = head[len(MAGIC):len(MAGIC) + 8].decode("ascii", "replace")
        if needed != fingerprint(key):
            raise BackupKeyError(f"This backup needs another key (fingerprint {needed}, yours is {fingerprint(key)}).")
        cipher, number = _file_key(key, head[-SALT:]), 0
        while True:
            length = fh.read(4)
            if len(length) != 4 or not 16 <= struct.unpack(">I", length)[0] <= BLOCK + 16:
                raise RuntimeError("The backup is damaged or was cut off.")
            sealed = fh.read(struct.unpack(">I", length)[0])
            last = fh.tell() == size
            try:
                out.write(cipher.decrypt(_nonce(number, last), sealed, head))
            except InvalidTag:
                raise RuntimeError("The backup is damaged or was cut off.") from None
            if last:
                return
            number += 1


if __name__ == "__main__":
    if sys.argv[1:] == ["new-key"]:
        print(new_key())
    else:
        print("Use: python backup_crypto.py new-key")
        sys.exit(1)
