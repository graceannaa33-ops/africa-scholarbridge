"""Emails that must be sent once: the welcome email and the admission letter notice.

Each message has one row in ``email_deliveries`` and one row per try in ``email_attempts``.

Waiting   nothing was handed to the mail server yet
Sending   a process is working on it; ``phase`` says how far it got
Sent      the mail server accepted it
Failed    with a reason. Two reasons mean that nobody can know: "uncertain" (the connection broke after the message was
          handed over) and "interrupted" (the website stopped at that moment). Those are never repeated automatically,
          because the person may already have the message. Staff can decide to send them again.

A message is sent only by the process that moved the row to Sending. A refresh, a repeated request or a second process
finds nothing to move and sends nothing. Every try of one message carries the same Message-ID, so the mail provider's
log shows whether an uncertain one arrived, and many mail programs show two copies as one.
"""
import hashlib
import logging
import threading
import time

import email_lib

WAITING, SENDING, SENT, FAILED = "Waiting", "Sending", "Sent", "Failed"
CONNECTING, HANDED_OVER = "connecting", "handed over"
UNCERTAIN = ("uncertain", "interrupted")
STALE_MINUTES = 10      # one try takes two minutes at most, so a longer "Sending" was interrupted
AUTOMATIC_TRIES = 3     # tries without a person; staff can always try again
_log = logging.getLogger(__name__)

SCHEMA = ("""CREATE TABLE IF NOT EXISTS email_deliveries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'Waiting' CHECK(status IN ('Waiting','Sending','Sent','Failed')),
    error TEXT, attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP, sent_at TEXT,
    UNIQUE(kind, student_id))""",
          """CREATE TABLE IF NOT EXISTS email_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_id INTEGER NOT NULL REFERENCES email_deliveries(id) ON DELETE CASCADE,
    number INTEGER NOT NULL, result TEXT NOT NULL DEFAULT 'started',
    started_at TEXT DEFAULT CURRENT_TIMESTAMP, finished_at TEXT)""",
          "CREATE INDEX IF NOT EXISTS idx_email_attempts ON email_attempts(delivery_id)")


class NotNeeded(Exception):
    """Raised by ``compose`` when the message must not be sent any more. The text is a key of email_lib.ERRORS."""


def migrate(cur):
    for statement in SCHEMA:
        cur.execute(statement)
    if "phase" not in {r[1] for r in cur.execute("PRAGMA table_info(email_deliveries)").fetchall()}:
        cur.execute("ALTER TABLE email_deliveries ADD COLUMN phase TEXT")


def prepare(db, kind, student_id):
    """Call inside the transaction of the event itself. Returns False when this message already exists."""
    return db.execute("INSERT OR IGNORE INTO email_deliveries(kind, student_id) VALUES(?,?)", (kind, student_id)).rowcount == 1


def _finish(db, delivery, number, ok, error):
    result = SENT if ok else error
    db.execute("UPDATE email_attempts SET result=?, finished_at=CURRENT_TIMESTAMP WHERE delivery_id=? AND number=?", (result, delivery, number))
    # "number" makes sure that a very late process never overwrites the result of a newer try.
    db.execute("""UPDATE email_deliveries SET status=?, error=?, phase=NULL, updated_at=CURRENT_TIMESTAMP,
                  sent_at=CASE WHEN ? THEN CURRENT_TIMESTAMP ELSE sent_at END WHERE id=? AND attempts=? AND status<>'Sent'""",
               (SENT if ok else FAILED, None if ok else error, 1 if ok else 0, delivery, number))
    db.commit()


def deliver(open_db, kind, student_id, compose, again=False):
    """Send one message and record what happened. ``compose(db)`` returns (address, subject, text, html).
    ``again=True``: a member of staff decided to repeat an uncertain one. True only when the server accepted it."""
    db = open_db()
    try:
        allowed = f"(status='{WAITING}' OR (status='{FAILED}' AND (? OR COALESCE(error,'') NOT IN ('uncertain','interrupted'))))"
        claimed = db.execute(f"""UPDATE email_deliveries SET status=?, phase=?, attempts=attempts+1, updated_at=CURRENT_TIMESTAMP
                                 WHERE kind=? AND student_id=? AND {allowed}""", (SENDING, CONNECTING, kind, student_id, 1 if again else 0)).rowcount
        if claimed != 1:
            db.rollback()
            return False
        row = db.execute("SELECT id, attempts, created_at FROM email_deliveries WHERE kind=? AND student_id=?", (kind, student_id)).fetchone()
        delivery, number = row[0], row[1]
        key = f"{kind.replace(':', '-')}-{delivery}-" + hashlib.sha256(f"{student_id}|{row[2]}".encode()).hexdigest()[:12]
        db.execute("INSERT INTO email_attempts(delivery_id, number) VALUES(?,?)", (delivery, number))
        db.commit()

        def handing_over():
            db.execute("UPDATE email_deliveries SET phase=?, updated_at=CURRENT_TIMESTAMP WHERE id=? AND attempts=?", (HANDED_OVER, delivery, number))
            db.commit()
        ok, error = False, "send_failed"
        try:
            to, subject, text, html = compose(db)
            ok, error = email_lib.send_email(to, subject, text, html=html, message_key=key, on_handover=handing_over)
        except NotNeeded as reason:
            error = str(reason)
        except Exception as exc:
            _log.error("An email could not be prepared (%s).", type(exc).__name__)
        _finish(db, delivery, number, ok, error)
        return bool(ok)
    except Exception as exc:  # the event itself is saved already; an email problem must never reach the student
        _log.error("An email result could not be recorded (%s).", type(exc).__name__)
        return False
    finally:
        db.close()


def recover(db):
    """Sort out tries that were cut off, for example by a restart of the server. Nothing is sent here.

    Cut off before the message was handed over: back to Waiting, it is safe to try again.
    Cut off while it was handed over: "interrupted", a person decides. Returns (safe, uncertain)."""
    stale = f"status='{SENDING}' AND updated_at < datetime('now','-{STALE_MINUTES} minutes')"
    cut = "UPDATE email_attempts SET result=?, finished_at=CURRENT_TIMESTAMP WHERE result='started' AND delivery_id IN (SELECT id FROM email_deliveries WHERE {0} AND {1})"
    # Rows of v26.0 to v26.2 have no phase: how far they got is not known, so they count as uncertain.
    db.execute(cut.format(stale, f"phase='{CONNECTING}'"), ("stopped before sending",))
    safe = db.execute(f"UPDATE email_deliveries SET status='{WAITING}', phase=NULL, error=NULL WHERE {stale} AND phase='{CONNECTING}'").rowcount
    db.execute(cut.format(stale, "1=1"), ("interrupted",))
    unsure = db.execute(f"""UPDATE email_deliveries SET status='{FAILED}', error='interrupted', phase=NULL WHERE {stale}""").rowcount
    db.commit()
    return safe, unsure


def unsent(db, kind=None, automatic=False):
    """[(kind, student_id)] that can be tried again without the risk of a second copy."""
    where, args = "", []
    if kind:
        where, args = " AND kind=?", [kind]
    waiting = f"(status='{WAITING}' AND updated_at < datetime('now','-{STALE_MINUTES} minutes'))"
    failed = f"(status='{FAILED}' AND COALESCE(error,'') NOT IN ('uncertain','interrupted'))"
    if automatic:  # only passing problems, a few times, and only for recent messages
        failed = (f"(status='{FAILED}' AND error='connection_failed' AND updated_at < datetime('now','-{STALE_MINUTES} minutes'))")
        where += f" AND attempts < {AUTOMATIC_TRIES} AND created_at > datetime('now','-7 days')"
    return [(r[0], r[1]) for r in db.execute(f"SELECT kind, student_id FROM email_deliveries WHERE ({waiting} OR {failed}){where} ORDER BY id LIMIT 200", args)]


def run_recovery(open_db, send, log, every=900, first=60):
    """In the live site: sort out interrupted tries after each start, then every 15 minutes."""
    def loop():
        time.sleep(first)
        while True:
            try:
                db = open_db()
                try:
                    safe, unsure = recover(db)
                    todo = unsent(db, automatic=True) if email_lib.is_configured() else []
                finally:
                    db.close()
                if safe or unsure:
                    log.warning("Email: %s interrupted message(s) can be sent again, %s need a decision by staff.", safe, unsure)
                for kind, student_id in todo:
                    send(kind, student_id)
            except Exception:
                log.exception("Email recovery failed.")
            time.sleep(every)
    threading.Thread(target=loop, name="email-recovery", daemon=True).start()
