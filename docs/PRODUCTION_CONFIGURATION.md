# Production settings

Set these in the hosting dashboard, never in a file in the repository. `python check_production.py` checks them without showing a secret.

## Needed

| Name | Value | Why |
|---|---|---|
| `APP_ENV` | `production` | Secure cookies, HTTPS rule, strict keys |
| `FLASK_DEBUG` | `0` | Never show error details |
| `SECRET_KEY` | 32 or more random characters | Signs logins. The site does not start without it. Changing it logs everyone out |
| `BANK_DATA_ENCRYPTION_KEY` | Fernet key | Encrypts bank and mobile money numbers. The site does not start without it. **Never change or lose it** |
| `DATABASE_PATH` | `/var/data/scholarbridge.db` | Must be on the persistent disk |
| `UPLOAD_ROOT` | `/var/data/uploads` | Must be on the persistent disk |
| `TRUSTED_PROXY_HOPS` | `1` on Render | Login limits see the visitor's real address |
| `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USE_TLS`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_DEFAULT_SENDER` | see below | Welcome email, password reset and updates |
| `SITE_URL` | `https://africascholarbridge.co.ke` | Links in emails, password reset links, canonical addresses, sitemap |

## Recommended

| Name | Value |
|---|---|
| `ADMIN_MFA_REQUIRED` | `1`: every staff member needs a code from a phone after the password |
| `BACKUP_ENCRYPTION_KEY` | The key of the backups, different from the bank-data key: `python backup_crypto.py new-key` |
| `BACKUP_DIR` | `/var/data/backups` |
| `AUTO_BACKUP` | `1` makes a backup every day |
| `AUTO_BACKUP_KEEP` | How many daily backups to keep (default 3) |
| `SCANS_AT_ONCE` | Leave out on a 512 MB server (one scan at a time). `2` only with 2 GB of memory |
| `EMAIL_RECOVERY` | `1` (default) sorts out interrupted emails in the background |
| `ADMIN_EMAIL` | The organisation's address |
| `STAFF_NOTIFICATION_EMAIL` | Gets "new application" and "new support request", without student details |
| `DISBURSEMENT_HOME_COUNTRY` | `Kenya` |
| `ALLOWED_HOSTS` | Only for extra host names. The domain, its subdomains and Render's own address are always allowed; every other name is refused in production |
| `GOOGLE_SITE_VERIFICATION`, `BING_SITE_VERIFICATION` | See [SEO_GUIDE.md](SEO_GUIDE.md) |
| `CAPACITY_*` | Alerts about memory, disk and errors: [CAPACITY_MONITORING.md](CAPACITY_MONITORING.md) |

## Email

Emails sent: welcome, admission letter notice, password reset, application received, application changes, staff notices. Registration never asks for email verification.

**With Gmail** (fine to begin with; Gmail limits how many you can send a day):

1. Turn on 2-Step Verification for the Google account.
2. Google Account → Security → App passwords: create one for "ScholarBridge".
3. Set `MAIL_SERVER=smtp.gmail.com`, `MAIL_PORT=587`, `MAIL_USE_TLS=1`, `MAIL_USERNAME` and `MAIL_DEFAULT_SENDER` to the address, and `MAIL_PASSWORD` to the app password, not your normal password.

**With Brevo (v27.6, preferred when set)**: messages go to Brevo first, from `Africa ScholarBridge <welcome@mail.africascholarbridge.co.ke>`, with replies going to `MAIL_DEFAULT_SENDER`. Keep the six `MAIL_*` values: they are the fallback.

| Variable | Value |
|---|---|
| `BREVO_SMTP_SERVER` | `smtp-relay.brevo.com` (the default) |
| `BREVO_SMTP_PORT` | `587` (STARTTLS, the default) |
| `BREVO_SMTP_LOGIN` | the SMTP login from Brevo → SMTP & API → SMTP |
| `BREVO_SMTP_KEY` | the SMTP key from the same page (secret: only in the hosting dashboard) |
| `BREVO_SENDER` | `Africa ScholarBridge <welcome@mail.africascholarbridge.co.ke>` (the default; the domain must be verified in Brevo) |

When Brevo refuses the login, cannot be reached, or clearly refuses the message, the same message is sent through the `MAIL_*` server. When the connection to Brevo broke while the message was being handed over, it is **not** sent through Gmail: it may have arrived, so it is shown as "Not certain" and a person decides. The test button on **Email delivery** says which of the two took the message.

**With an email service and your own domain**: use the server, user name and password it gives you, and add the SPF and DKIM records it shows, so messages do not land in spam.

Port 587 uses STARTTLS, port 465 is encrypted from the start. The certificate of the mail server is checked; a server with an invalid one is refused.

**On Render:** port 25 is blocked on every plan, and the free plan also blocks 465 and 587. The paid plan in `render.yaml` allows 465 and 587.

**Test:** Administration → Settings → **Email delivery** → Send a test email to me. The page shows which settings are present (never their values) and explains a failure.

### Welcome email and admission letter notice

Both are sent once, after the event itself is saved. A failure never affects the account or the letter. **Email delivery** shows each message and every try:

| Status | Meaning | What happens |
|---|---|---|
| Waiting | Nothing left yet | Sent in the background |
| Sending | Being handed to the mail server | Wait. After 10 minutes it counts as cut off |
| Sent | The mail server accepted it | Nothing. This does not prove that the student read it |
| Failed | It did not leave | Connection problems are tried again automatically, three times at most. Otherwise correct the settings and press **Try unsent again** |
| Not certain | The connection or the site stopped at the moment of sending | Never repeated automatically, because the student may have it. Look in the sent mail of your mail provider, or ask the student, then press **Send again** if needed |

After a restart the site sorts out what was cut off: a message that had not been handed over goes back to Waiting; one that had becomes "Not certain". The same happens to "Sending" records left by v26. All tries of one message carry the same Message-ID, so you can find it in your mail provider's log.

Accounts created before v26 have no record and receive nothing.

## Storage

Everything that must survive is under `/var/data`: the database, `uploads` (student documents, evidence, and public pictures in `uploads/public_images`) and `backups`. Student documents have random names, are outside the website's public folder, and open only through a page that checks who is asking.

## Logs and errors

- Render → Logs shows start-up warnings, errors and daily backups. Visitors' page addresses are not logged by the application, because password reset links are addresses too.
- A visitor who meets an error sees a short reference such as `4F1A09BC`. Search the log for it.
- `/healthz` answers 200 when the database and storage work, otherwise 503. Render restarts the service when it keeps failing.
- Administration → Settings → System capacity shows memory, disk, errors and speed.
