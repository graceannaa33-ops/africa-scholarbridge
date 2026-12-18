"""The welcome email: one for each new student account, sent after the account was saved (see outbox.py for how a second
copy is prevented). Accounts created before v26 have no delivery record and get nothing."""
import outbox

KIND = "welcome"
SUBJECT = "Welcome to Africa ScholarBridge — Your Educational Journey Starts Here"
WAITING, SENDING, SENT, FAILED = outbox.WAITING, outbox.SENDING, outbox.SENT, outbox.FAILED


def migrate(cur):
    outbox.migrate(cur)


def prepare(db, student_id):
    """Call inside the transaction that creates the account."""
    return outbox.prepare(db, KIND, student_id)


def deliver(open_db, templates, site_url, student_id, again=False):
    def compose(db):
        row = db.execute("SELECT u.email, s.full_name FROM students s JOIN users u ON u.id=s.user_id WHERE s.id=?", (student_id,)).fetchone()
        values = {"name": row[1], "site_url": site_url}
        return row[0], SUBJECT, templates.get_template("email/welcome.txt").render(values), templates.get_template("email/welcome.html").render(values)
    return outbox.deliver(open_db, KIND, student_id, compose, again=again)


def unsent(db):
    """Students whose welcome email can be tried again without the risk of a second copy."""
    return [student_id for _kind, student_id in outbox.unsent(db, KIND)]
