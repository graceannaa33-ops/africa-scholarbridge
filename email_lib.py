"""Small SMTP adapter for account, application and capacity-monitor e-mails.

The application remains fully usable when mail is not configured; callers get
(False, "not_configured") rather than an exception. Configure MAIL_* values
through the environment (never commit credentials).
"""
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid, parseaddr
import logging
import os
import smtplib
import ssl
from concurrent.futures import ThreadPoolExecutor

SENDER_NAME = "Africa ScholarBridge"
VARIABLES = ("MAIL_SERVER", "MAIL_PORT", "MAIL_USERNAME", "MAIL_PASSWORD", "MAIL_DEFAULT_SENDER", "MAIL_USE_TLS")
# What each result means, for the administrators' Email page. No server text is shown or stored.
ERRORS = {
    "not_configured": "Email is not set up. Add MAIL_SERVER and MAIL_DEFAULT_SENDER.",
    "invalid_configuration": "MAIL_PORT is not a number, or MAIL_DEFAULT_SENDER is not an email address.",
    "invalid_recipient": "The address is not a valid email address.",
    "login_failed": "The mail server refused MAIL_USERNAME or MAIL_PASSWORD.",
    "insecure": "The mail server's security certificate or TLS could not be used, so nothing was sent.",
    "recipient_refused": "The mail server refused this address.",
    "connection_failed": "The mail server could not be reached. Check MAIL_SERVER and MAIL_PORT.",
    "send_failed": "The mail server did not accept the message.",
    "withdrawn": "Not sent: the letter is no longer available to the student.",
    "uncertain": "Not certain: the connection broke while the message was handed over. It may have arrived.",
    "interrupted": "Not certain: the website stopped while the message was handed over. It may have arrived.",
}
_log = logging.getLogger(__name__)
_queue = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mail")


def _env(name):
    return (os.environ.get(name) or "").strip()


def _tls():
    return (_env("MAIL_USE_TLS") or "1").lower() in ("1", "true", "yes", "on")


def is_configured():
    """True when a mail server and a sender address are set."""
    return bool(_env("MAIL_SERVER") and (_env("MAIL_DEFAULT_SENDER") or _env("MAIL_USERNAME")))


def settings_view():
    """[(variable, is set)] for staff. Values are never returned."""
    return [(name, bool(_env(name))) for name in VARIABLES]


def send_email(to, subject, body, html=None, message_key=None, on_handover=None):
    """Send one message to one person. (True, None), or (False, a key of ERRORS). Never raises.

    ``message_key`` gives every try of the same message the same Message-ID. ``on_handover`` is called just before the
    message is handed to the mail server: after that moment a broken connection means that the result is uncertain."""
    ok, error = _send(to, subject, body, html, message_key, on_handover)
    if not ok and error != "not_configured":
        _log.warning("An email could not be sent (%s).", error)  # no address, subject or server text
    return ok, error


def _send(to, subject, body, html, message_key=None, on_handover=None):
    recipient = (to or "").strip()
    if not recipient or parseaddr(recipient)[1] != recipient or "@" not in recipient or any(c in recipient for c in "\r\n,;"):
        return False, "invalid_recipient"
    server, username, password = _env("MAIL_SERVER"), _env("MAIL_USERNAME"), os.environ.get("MAIL_PASSWORD") or ""
    name, sender = parseaddr(_env("MAIL_DEFAULT_SENDER") or username)
    if not server or not (_env("MAIL_DEFAULT_SENDER") or username):
        return False, "not_configured"
    use_tls = _tls()
    try:
        port = int(_env("MAIL_PORT") or (587 if use_tls else 25))
    except ValueError:
        return False, "invalid_configuration"
    if "@" not in sender:
        return False, "invalid_configuration"

    message = EmailMessage()
    message["Subject"] = " ".join(str(subject or "").split())
    message["From"] = formataddr((name or SENDER_NAME, sender))
    message["To"] = recipient
    message["Date"] = formatdate()
    domain = sender.rsplit("@", 1)[1]
    message["Message-ID"] = f"<asb-{message_key}@{domain}>" if message_key else make_msgid(domain=domain)
    message.set_content(str(body or ""))
    if html:
        message.add_alternative(html, subtype="html")
    handed_over = accepted = False
    try:
        # Port 465 is encrypted from the start; every other port is encrypted with STARTTLS when MAIL_USE_TLS is on.
        secure = ssl.create_default_context()
        with (smtplib.SMTP_SSL(server, port, timeout=15, context=secure) if port == 465 else smtplib.SMTP(server, port, timeout=15)) as smtp:
            smtp.ehlo()
            if use_tls and port != 465:
                smtp.starttls(context=secure)
                smtp.ehlo()
            if username:
                smtp.login(username, password)
            if on_handover:
                on_handover()
            handed_over = True
            smtp.send_message(message)
            accepted = True
        return True, None
    except smtplib.SMTPAuthenticationError:
        return False, "login_failed"
    except smtplib.SMTPRecipientsRefused:
        return False, "recipient_refused"
    except smtplib.SMTPNotSupportedError:
        return False, "insecure"
    except (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError):
        broken = "connection_failed"
    except smtplib.SMTPException:  # a clear "no" from the server
        return (True, None) if accepted else (False, "send_failed")
    except ssl.SSLError:
        broken = "insecure"
    except OSError:
        broken = "connection_failed"
    # The connection broke. Once the server accepted the message, only the goodbye failed. While it was being handed
    # over, nobody can tell whether the server kept it.
    return (True, None) if accepted else (False, "uncertain" if handed_over else broken)


def send_later(to, subject, body, direct=False):
    """Send without making the visitor wait for the mail server. ``direct`` sends at once (used by the tests)."""
    if not is_configured() and not direct:
        return
    if direct:
        send_email(to, subject, body)
    else:
        _queue.submit(send_email, to, subject, body)


def run_later(task, *args, direct=False):
    """Run an email task after the page was answered, in the same single queue."""
    if direct:
        task(*args)
    else:
        _queue.submit(task, *args)
