"""Small SMTP adapter for account, application and capacity-monitor e-mails.

The application remains fully usable when mail is not configured; callers get
(False, "not_configured") rather than an exception. Configure MAIL_* values
through the environment (never commit credentials).

v27.6: Brevo. When BREVO_SMTP_LOGIN and BREVO_SMTP_KEY are set, every message goes to Brevo first, from
"Africa ScholarBridge <welcome@mail.africascholarbridge.co.ke>". The MAIL_* server (Gmail) stays exactly as it was and
is used when Brevo is not set up, or when Brevo clearly did NOT take the message (login refused, not reachable before
the hand-over, a clear refusal). When the connection to Brevo broke while the message was being handed over, nobody
can tell whether Brevo kept it: then nothing is sent through Gmail and the result is "uncertain", as before.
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
BREVO_VARIABLES = ("BREVO_SMTP_SERVER", "BREVO_SMTP_PORT", "BREVO_SMTP_LOGIN", "BREVO_SMTP_KEY", "BREVO_SENDER")
BREVO_SERVER = "smtp-relay.brevo.com"
BREVO_SENDER = "Africa ScholarBridge <welcome@mail.africascholarbridge.co.ke>"
# Brevo clearly did not take the message: the same message may go to the MAIL_* server. Never "uncertain".
FALLBACK_AFTER = ("login_failed", "connection_failed", "insecure", "send_failed", "recipient_refused", "invalid_configuration")
PROVIDER_NAMES = {"brevo": "Brevo", "mail": "the MAIL_* server"}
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


def mail_configured():
    """True when the MAIL_* server (Gmail) and a sender address are set."""
    return bool(_env("MAIL_SERVER") and (_env("MAIL_DEFAULT_SENDER") or _env("MAIL_USERNAME")))


def brevo_configured():
    """True when the Brevo SMTP login and key are set. Server, port and sender have safe defaults."""
    return bool(_env("BREVO_SMTP_LOGIN") and os.environ.get("BREVO_SMTP_KEY"))


def is_configured():
    """True when at least one way of sending is set up."""
    return brevo_configured() or mail_configured()


def settings_view():
    """[(variable, is set)] for staff. Values are never returned."""
    return [(name, bool(_env(name))) for name in VARIABLES + BREVO_VARIABLES]


def _brevo():
    """The Brevo settings, or None when Brevo is not set up."""
    if not brevo_configured():
        return None
    return {"provider": "brevo", "server": _env("BREVO_SMTP_SERVER") or BREVO_SERVER, "port": _env("BREVO_SMTP_PORT") or "587",
            "username": _env("BREVO_SMTP_LOGIN"), "password": os.environ.get("BREVO_SMTP_KEY") or "", "use_tls": True,
            "sender": _env("BREVO_SENDER") or BREVO_SENDER,
            # replies reach the team's own mailbox, not the sending-only address
            "reply_to": parseaddr(_env("MAIL_DEFAULT_SENDER") or _env("MAIL_USERNAME"))[1]}


def _mail():
    """The MAIL_* settings (unchanged since v26), or None when they are not set up."""
    if not mail_configured():
        return None
    use_tls = _tls()
    return {"provider": "mail", "server": _env("MAIL_SERVER"), "port": _env("MAIL_PORT") or ("587" if use_tls else "25"),
            "username": _env("MAIL_USERNAME"), "password": os.environ.get("MAIL_PASSWORD") or "", "use_tls": use_tls,
            "sender": _env("MAIL_DEFAULT_SENDER") or _env("MAIL_USERNAME"), "reply_to": ""}


def send_email(to, subject, body, html=None, message_key=None, on_handover=None):
    """Send one message to one person. (True, None), or (False, a key of ERRORS). Never raises.

    ``message_key`` gives every try of the same message the same Message-ID. ``on_handover`` is called just before the
    message is handed to the mail server: after that moment a broken connection means that the result is uncertain."""
    ok, error, _provider = send_email_detailed(to, subject, body, html, message_key, on_handover)
    return ok, error


def send_email_detailed(to, subject, body, html=None, message_key=None, on_handover=None):
    """Like send_email, plus which provider took the message ("brevo", "mail" or None)."""
    recipient = (to or "").strip()
    if not recipient or parseaddr(recipient)[1] != recipient or "@" not in recipient or any(c in recipient for c in "\r\n,;"):
        _log.warning("An email could not be sent (invalid_recipient).")
        return False, "invalid_recipient", None
    providers = [p for p in (_brevo(), _mail()) if p]
    if not providers:
        return False, "not_configured", None
    # One Message-ID for every provider and every try of this message: copies show as one, and logs can be matched.
    first_domain = parseaddr(providers[0]["sender"])[1].rpartition("@")[2] or "africascholarbridge.co.ke"
    message_id = f"<asb-{message_key}@{first_domain}>" if message_key else make_msgid(domain=first_domain)
    error = "not_configured"
    for number, settings in enumerate(providers):
        ok, error = _send(settings, recipient, subject, body, html, message_id, on_handover)
        if ok:
            if number:
                _log.warning("An email was sent through %s after Brevo did not take it.", PROVIDER_NAMES[settings["provider"]])
            return True, None, settings["provider"]
        _log.warning("An email could not be sent through %s (%s).", PROVIDER_NAMES[settings["provider"]], error)  # no address or server text
        if error not in FALLBACK_AFTER:  # "uncertain": it may have arrived, so it is never sent a second way
            break
    return False, error, None


def _send(settings, recipient, subject, body, html, message_id, on_handover=None):
    server, username, password, use_tls = settings["server"], settings["username"], settings["password"], settings["use_tls"]
    name, sender = parseaddr(settings["sender"])
    try:
        port = int(settings["port"])
    except ValueError:
        return False, "invalid_configuration"
    if "@" not in sender:
        return False, "invalid_configuration"

    message = EmailMessage()
    message["Subject"] = " ".join(str(subject or "").split())
    message["From"] = formataddr((name or SENDER_NAME, sender))
    message["To"] = recipient
    if settings["reply_to"] and "@" in settings["reply_to"] and settings["reply_to"] != sender:
        message["Reply-To"] = formataddr((SENDER_NAME, settings["reply_to"]))
    message["Date"] = formatdate()
    message["Message-ID"] = message_id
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
