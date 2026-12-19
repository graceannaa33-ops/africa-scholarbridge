# Put the site online (Render)

The project is prepared for Render and has **not** been deployed. SQLite suits this set-up: one server with one persistent disk. A second server, or very many students writing at the same moment, would need PostgreSQL; nothing in this version changes the database type.

Settings are explained in [PRODUCTION_CONFIGURATION.md](PRODUCTION_CONFIGURATION.md).

## Costs (Render prices checked 17 December 2026)

- Web service with 512 MB of memory: $7 a month (plan `starter`). From v27.4 this is enough: documents are read one at a time with less memory. A check takes longer than on a larger server, and when more than five people upload at the same moment the next ones are asked to try again in a minute. With many applicants a day choose 2 GB (plan `standard`, $25) and set `SCANS_AT_ONCE=2`.
- Disk: $0.25 per GB a month. `render.yaml` asks for 5 GB. It can grow later, never shrink.

## First deployment

`render.yaml` describes a new service named `africa-scholarbridge-v27` with its own empty disk. It does not touch an earlier service. Test it at its `onrender.com` address first; add the domain last.

1. **Make three keys** on your computer and store them in a password manager:

```bat
python -c "import secrets; print(secrets.token_hex(32))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
python backup_crypto.py new-key
```

   They are `SECRET_KEY`, `BANK_DATA_ENCRYPTION_KEY` and `BACKUP_ENCRYPTION_KEY`. If the second is lost, saved bank numbers cannot be read again.
2. **Put the code in a private GitHub repository.** The repository's top folder must be the one with `app.py`. Check that no `.env`, database, `uploads` or `backups` is in it.
3. **In Render**: New → Blueprint → choose the repository. Render reads `render.yaml` and asks for the values marked `sync: false`. `SECRET_KEY` is made by Render; replace it with yours if you are moving an existing site.
4. **Wait for the deploy**, then open `/healthz`. It must show `{"status":"ok"}`.
5. **Bring existing data** if you have any: see the next section, before creating an administrator.
6. **Create the first administrator**: Render → Shell → `python create_admin.py`. At the first login the site asks you to set up two-step login with an authenticator app. Save the recovery codes.
7. **Run the check** in the same shell: `python check_production.py`. Fix every PROBLEM.
8. **Add your domain**: Render → Settings → Custom Domains, then add the DNS records it shows at your domain company. Render provides HTTPS.
9. **Test email**: Administration → Settings → Email delivery → **Send a test email to me**.
10. **Tell search engines**: [SEO_GUIDE.md](SEO_GUIDE.md).
11. **Test as a student**: register, reset the password by email, upload a document, submit, and open it as staff.

What Render runs (from `render.yaml`):

```
Build:  pip install -r requirements.txt -c constraints.txt && pip uninstall -y opencv-python && pip install --no-deps opencv-python-headless==5.1.0.95
Start:  gunicorn wsgi:app          (gunicorn.conf.py is read automatically)
Check:  /healthz
```

Type these in Render yourself: `BANK_DATA_ENCRYPTION_KEY`, `BACKUP_ENCRYPTION_KEY`, `ADMIN_EMAIL`, `STAFF_NOTIFICATION_EMAIL`, `MAIL_SERVER`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_DEFAULT_SENDER`. `SECRET_KEY` is made by Render. The others have a value in `render.yaml`.

## Move the data from your computer

1. On your computer, stop the site and run `python backup_data.py`.
2. Copy the `.asb` file from `backups` to `/var/data/` on the server. With SSH set up in Render: `scp -s backup.asb YOUR_SERVICE@ssh.REGION.render.com:/var/data/`.
3. Set `BANK_DATA_ENCRYPTION_KEY` in Render to the content of your local `database\.bank_data_key`. Otherwise saved bank numbers cannot be read.
4. In the Render shell, give the key of your computer's backup (the content of `.africa-scholarbridge\backup.key` in your user folder) for this one command: `BACKUP_ENCRYPTION_KEY=THAT_KEY python restore_data.py /var/data/backup.asb --yes`. Then Manual Deploy → Restart service, and remove the file.

## Update an existing site

1. Render shell: `python backup_data.py` (from v16 on), and download the file.
2. **Keep** `SECRET_KEY`, `BANK_DATA_ENCRYPTION_KEY`, `DATABASE_PATH` and `UPLOAD_ROOT` as they are. Add the settings that are missing: `SITE_URL`, from v25 `BACKUP_DIR`, `AUTO_BACKUP` and `STAFF_NOTIFICATION_EMAIL`, and from v27 `BACKUP_ENCRYPTION_KEY` and `ADMIN_MFA_REQUIRED`. Change the Build Command to the one above.
3. Push the new code and choose Manual Deploy. The site pauses briefly, because a service with a disk stops before the new version starts.
4. The first start copies the database to `/var/data/before-upgrade/` and then upgrades it.
5. Open `/version` (v27.1) and `/healthz`, log in as a student and as staff, and open an older application and one of its documents.

**What v26 changes for students at once:** every draft needs a passport, so a draft without one can no longer be submitted. Applications already submitted keep the rules and the status they have.

Pictures of universities and providers uploaded before v25 were kept in the code folder and may already be gone after an earlier deploy. Upload them again once; from v25 they are on the disk.

**From the website of October 2026 ("M-PESA Visa Workflow v4"):** besides the steps above, the service needs these changes before the first deploy: at least the `starter` plan, the Build Command above, and the new settings `BANK_DATA_ENCRYPTION_KEY`, `BACKUP_ENCRYPTION_KEY`, `BACKUP_DIR`, `AUTO_BACKUP`, `SITE_URL`, `TRUSTED_PROXY_HOPS` and `ADMIN_MFA_REQUIRED`. Keep `SECRET_KEY`, `DATABASE_PATH`, `UPLOAD_ROOT` and the disk. The visa payment service and the Visa Admin login no longer exist. After the new version runs well, delete these unused settings in Render: `PAYSTACK_PUBLIC_KEY`, `PAYSTACK_SECRET_KEY`, `MPESA_PHONE_NUMBER`, `VISA_APPLICATION_FEE`, `BEHIND_PROXY`, `ADMIN_PASSWORD`, `CONTACT_EMAIL`; remove the webhook address in the Paystack account too; staff read those records under Settings > Earlier records. The oldest administrator account becomes Super Admin.

**What v27 changes for staff at once:** with `ADMIN_MFA_REQUIRED=1`, everyone sets up two-step login at the next login. Tell them beforehand.

## Two-step login: a lost phone

Use a recovery code. Without one, a Super Admin presses **Reset** under Staff and Roles after speaking to the person. If the only Super Admin is locked out: Render shell, `python admin_mfa.py reset name@example.org`.

## Checklist

Before the deploy
- [ ] The repository is private, with `app.py` at the top, and holds no `.env`, database, uploads or backups
- [ ] Three keys made and saved in a password manager
- [ ] Every `sync: false` value typed in Render; the service has a disk at `/var/data`
- [ ] Existing site: a backup made, downloaded and tried with `restore_data.py FILE --test`
- [ ] Staff know about two-step login

After the deploy (you start it yourself: Manual Deploy)
- [ ] `/healthz` shows ok and `/version` shows v27.1
- [ ] `python check_production.py` in the Render shell shows no PROBLEM
- [ ] Super Admin created and two-step login set up; recovery codes saved
- [ ] Domain added, DNS records set, HTTPS works, `www` goes to the right address
- [ ] The test email arrives; a new test account gets one welcome email
- [ ] One passport upload is read (if not, the reader could not start: see the log)
- [ ] One admission letter goes the whole way with a test student
- [ ] Settings > Backups: one made, checked, downloaded and kept elsewhere
- [ ] Restart the service: the test account and its documents are still there
- [ ] Search Console and Bing: ownership shown, sitemap submitted

What can make a deploy fail

| Sign | Reason |
|---|---|
| The service does not start, log says a key must be set | `SECRET_KEY` or `BANK_DATA_ENCRYPTION_KEY` is missing |
| Data gone after a deploy | `DATABASE_PATH` or `UPLOAD_ROOT` is not under `/var/data`, or there is no disk |
| "This address is not served here" | The domain is not the one in `SITE_URL`; add it to `ALLOWED_HOSTS` |
| The service restarts during a passport or letter upload | Too little memory: version older than v27.4 on 512 MB, or `SCANS_AT_ONCE=2` on a small plan |
| Emails fail with a connection problem | Free plan, or port 25 |

## Go back

Deploy the earlier code, then put back the database from `before-upgrade` or restore the backup. See [BACKUP_AND_RECOVERY.md](BACKUP_AND_RECOVERY.md).

## Another host

Any Linux server works: Python 3.11, at least 512 MB of memory (1 GB is more comfortable), the build command above, the same environment variables, folders outside the code for data, and `gunicorn wsgi:app -b 127.0.0.1:8000` behind Nginx or Caddy with HTTPS. Set `TRUSTED_PROXY_HOPS` to the number of proxies in front (usually 1). Never use `python app.py` for a public site.
