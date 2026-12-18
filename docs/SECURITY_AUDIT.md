# Security review, v27 (18 December 2026)

A review of the code with automated tests. It is not an independent penetration test. Arrange one before the site holds many students' documents.

## Found and fixed in v27

| Found | Importance | Now |
|---|---|---|
| A stolen staff password opened every passport, ID and bank record | High | Two-step login with an authenticator app. Secrets encrypted, each code works once, ten recovery codes stored as hashes, limited guesses. Compulsory with `ADMIN_MFA_REQUIRED=1` |
| Backups were plain ZIP files; on a computer the key for bank numbers was inside the same file | High | AES-256-GCM encryption with a separate key. A changed or cut-off file is refused. **ZIP files you already have stay unprotected until you act:** see [BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md) |
| An admission letter could be attached to the wrong student without a warning | High | Compared with the application. A letter that names another application is blocked; other differences need a written reason |
| The server log could contain a password reset link if that page failed | Medium | The log names the page, not the address |
| A new page could be added without login or form protection | Medium | Tests open every staff address as a visitor and as a student, and send every form without its token |
| Package versions could change between two deploys | Low | `constraints.txt` fixes every version; `pip-audit` finds no known weakness in them |

## Found and fixed in v26

| Found | Now |
|---|---|
| Password reset links were built from the host name of the request, which a visitor can falsify | Built from `SITE_URL`. In production, unknown host names are refused |
| The certificate of the mail server was not checked, so the mail password could be intercepted | Checked, otherwise nothing is sent |
| A student could submit with a document that staff had rejected, or one that expired after the upload | Blocked on the server |
| A passport could be uploaded under one name and the name changed afterwards | The document must be uploaded and checked again |
| PDFs with scripts, attached files or passwords, cut-off pictures and very large pictures were stored | Refused |
| Pages of signed-in people could stay in the browser's memory on a shared computer | Never stored |
| A changed GTDC record was accepted when its text looked right | The QR code must match the printed reference, dates are compared, and signs of editing are shown to staff |

## Found and fixed in v25

| Found | Now |
|---|---|
| Published weaknesses in the packages Pillow (opens uploaded pictures) and pypdf | Flask, Werkzeug, Gunicorn, Pillow and pypdf updated. `pip-audit` finds no known weakness in the installed set |
| Changing a password left other devices logged in | Every other device is signed out, for students and staff |
| Staff could not change their own password or be switched off without the database | My account, and Staff and Roles → Switch off access, which works at once |
| Any inline script was allowed to run | Scripts need a one-time value, so injected ones do not run |
| Contact, scam report and registration forms had no limit | Hourly limits for each connection |
| The time a login took could show whether an address has an account | Same work for known and unknown addresses |
| Contact messages and scam reports were stored, but no staff page showed them | Support Requests |
| Pictures uploaded by staff were lost at each deploy | Kept on the persistent disk, always re-encoded |
| The live site could start without the bank-data key | It refuses to start |

## Checked

| Area | State |
|---|---|
| Passwords | Salted scrypt hashes. Reset links work once, for one hour |
| Login | 5 failures per account and connection, 20 per connection, in 15 minutes |
| Sessions | Signed, HttpOnly, SameSite; HTTPS only in production; 8 hours |
| Forged requests | Every form needs a token. Tested |
| Access | Every `/admin` page was tested as a visitor and as a student. Reviewers and Support cannot open money, staff or content pages |
| Student records | One student cannot open another's application or document. Tested |
| Database queries | Values are passed separately from the SQL |
| Page output | Escaped automatically |
| Uploads | Type checked by content, 8 MB limit, random names, private folder, never executed |
| Bank numbers | Encrypted; masked on screen; showing the full number is recorded |
| Payments | One person prepares, a different person approves. Unchanged |
| Errors | Visitors see a short reference only |
| Secrets | From settings. `.gitignore` excludes `.env`, databases, keys, uploads and backups |

## Remaining risks

1. **Two-step login protects against stolen passwords, not against every fake login page.** Staff should open the site from a bookmark. It is off on your own computer unless you switch it on.
2. **Super Admins can create accounts**, so one person could make a second account to approve their own payment. Each new account is in the audit log: let someone else read it every month.
3. **Only bank numbers are encrypted by the application.** ID numbers and documents rely on the protection of the server's disk. Backups are encrypted from v27.
4. **Uploads are not scanned for viruses.** Open them in the browser preview rather than downloading them.
5. **Staff decide whether a letter is genuine.** The comparison finds differences; it cannot recognise a forged letter with the right details. Confirm doubtful letters with the university.
6. **The passport and visa check cannot prove that a document is genuine.** No online check with GTDC or a government takes place. Staff must look at each one and confirm GTDC records on the GTDC website.
7. **Email is a common target.** Protect the sending account with two-step login.
8. **The copy away from the server is made by hand.** If nobody downloads it, losing the disk loses everything.
9. Check packages every month: `pip install pip-audit`, then `pip-audit`.

Students' ID and bank data also fall under data protection law, for example Kenya's Data Protection Act, 2019. Ask a lawyer about registration, consent wording and how long records may be kept.
