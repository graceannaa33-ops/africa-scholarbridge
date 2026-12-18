"""Encryption at rest for student bank account numbers.

Account numbers are stored as ``enc:v1:<Fernet token>``. Fernet provides
authenticated AES-128-CBC + HMAC-SHA256 encryption (``cryptography`` package).

Key management
--------------
* Production (APP_ENV=production): ``BANK_DATA_ENCRYPTION_KEY`` MUST be set to a
  Fernet key. Generate one with::

      python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

  Store it in the hosting provider's secret settings and back it up separately
  from the database. Losing the key makes stored account numbers unreadable.
* Development/testing: when the variable is not set, a key file named
  ``.bank_data_key`` is created next to the SQLite database (permissions 0600).

Never log, flash, put in a URL, or render a decrypted account number except on
the restricted administrator reveal action, which is audit-logged.
"""
import os

from cryptography.fernet import Fernet, InvalidToken

PREFIX = "enc:v1:"
_fernet_cache = {}


class BankDataKeyError(RuntimeError):
    pass


def _production():
    return os.environ.get("APP_ENV", os.environ.get("FLASK_ENV", "")).lower() == "production"


def _key_file_path():
    import database  # local import keeps this module free of import cycles
    return os.path.join(os.path.dirname(database.DB_PATH), ".bank_data_key")


def _load_key():
    env_key = (os.environ.get("BANK_DATA_ENCRYPTION_KEY") or "").strip()
    if env_key:
        return env_key.encode("ascii")
    if _production():
        raise BankDataKeyError(
            "BANK_DATA_ENCRYPTION_KEY must be set in production to store bank account numbers securely.")
    path = _key_file_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(Fernet.generate_key())
    except FileExistsError:
        pass
    with open(path, "rb") as fh:
        return fh.read().strip()


def _fernet():
    key = _load_key()
    cached = _fernet_cache.get(key)
    if cached is None:
        try:
            cached = Fernet(key)
        except (ValueError, TypeError) as exc:
            raise BankDataKeyError("BANK_DATA_ENCRYPTION_KEY is not a valid Fernet key.") from exc
        _fernet_cache.clear()
        _fernet_cache[key] = cached
    return cached


def is_encrypted(value):
    return isinstance(value, str) and value.startswith(PREFIX)


def encrypt_account_number(plaintext):
    if plaintext is None or plaintext == "":
        raise ValueError("An account number is required.")
    token = _fernet().encrypt(str(plaintext).encode("utf-8")).decode("ascii")
    return PREFIX + token


def decrypt_account_number(stored):
    """Return the plaintext number. Legacy plaintext rows are returned unchanged."""
    if not stored:
        return ""
    if not is_encrypted(stored):
        return stored
    try:
        return _fernet().decrypt(stored[len(PREFIX):].encode("ascii")).decode("utf-8")
    except InvalidToken as exc:
        raise BankDataKeyError("Stored bank data cannot be decrypted with the configured key.") from exc


def last4(plaintext):
    digits = "".join(ch for ch in str(plaintext or "") if ch.isalnum())
    return digits[-4:] if digits else ""


def masked(last_four):
    return ("•••• •••• " + last_four) if last_four else "—"


def encrypt_legacy_rows(cur):
    """Encrypt any plaintext account numbers left by earlier releases (idempotent).

    Called from database initialization. The last four characters are kept in
    ``account_last4`` so ordinary screens can show a masked value without
    decrypting.
    """
    rows = cur.execute(
        "SELECT id, account_number FROM student_bank_details "
        "WHERE account_number<>'' AND account_number NOT LIKE 'enc:v1:%'"  # empty: paid by mobile money on the earlier website
    ).fetchall()
    for row in rows:
        plain = row[1]
        cur.execute(
            "UPDATE student_bank_details SET account_number=?, account_last4=? WHERE id=?",
            (encrypt_account_number(plain), last4(plain), row[0]),
        )
    return len(rows)
