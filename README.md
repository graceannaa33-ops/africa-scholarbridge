# Africa ScholarBridge

A Flask website where African students apply for education funding, university placement, or both, and read about universities and scholarships worldwide.

Current version: **v27.4.1** — what changed: [IMPLEMENTATION_REPORT.md](IMPLEMENTATION_REPORT.md), test run: [TEST_RESULTS.txt](TEST_RESULTS.txt).

## Start it on Windows

Python 3.11 is needed. In Command Prompt, in the folder that contains `app.py`:

```bat
py -3.11 -m venv .venv
.venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install --timeout 120 --retries 20 --resume-retries 50 -r requirements.txt
python create_admin.py
python app.py
```

Open http://127.0.0.1:5000 (staff: http://127.0.0.1:5000/admin/login). Keeping the data of an earlier version: [docs/WINDOWS_CMD_INSTALLATION.md](docs/WINDOWS_CMD_INSTALLATION.md).

## Guides

| For | Read |
|---|---|
| Putting the site online | [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) |
| Every setting, and email | [docs/PRODUCTION_CONFIGURATION.md](docs/PRODUCTION_CONFIGURATION.md) |
| Passports, visas and GTDC records | [docs/PASSPORT_VISA_AND_GTDC.md](docs/PASSPORT_VISA_AND_GTDC.md) |
| Google, Bing and the sitemap | [docs/SEO_GUIDE.md](docs/SEO_GUIDE.md) |
| Backups and restoring | [docs/BACKUP_AND_RECOVERY.md](docs/BACKUP_AND_RECOVERY.md) |
| Keeping existing data safe in an upgrade | [docs/DATABASE_PRESERVATION_GUIDE.md](docs/DATABASE_PRESERVATION_GUIDE.md) |
| Security: what was checked, what remains | [docs/SECURITY_AUDIT.md](docs/SECURITY_AUDIT.md) |
| Staff | [docs/ADMINISTRATOR_GUIDE.md](docs/ADMINISTRATOR_GUIDE.md) |
| Students | [docs/USER_GUIDE.md](docs/USER_GUIDE.md) |
| Where university records come from | [docs/UNIVERSITY_DATA_SOURCES.md](docs/UNIVERSITY_DATA_SOURCES.md) |

Other files in `docs/` describe earlier versions.

## Main files

- `app.py` pages and rules · `wsgi.py` production start · `database.py` tables and safe upgrades
- `pathways.py` the three applications · `journey.py` passport, visa and placement statuses · `cycles.py` the two yearly cycles
- `scholarships_lib.py`, `directory.py`, `data/` scholarships and universities
- `funding.py`, `allocation.py`, `banking.py`, `bank_security.py` money and encrypted bank details
- `travel_check.py`, `travel_ocr.py` check of uploaded passports and visas
- `admission_letters.py`, `letter_reader.py` letters from universities and visa progress
- `work_steps.py` what has to happen next with an application, and which role can do it
- `admin_mfa.py` two-step login · `backup_crypto.py` encryption of backups
- `email_lib.py`, `outbox.py`, `welcome_email.py` email · `seo.py` page titles, sitemap, robots.txt, structured data
- `create_admin.py`, `backup_data.py`, `restore_data.py`, `check_production.py` tools for the command line
- `templates/`, `static/` design · `tests/` automated tests

## Tests

```bat
python -m unittest discover -s tests
```

They use their own temporary database and never touch yours.

## Safety

- Never delete the `database` or `uploads` folder. Back them up before an upgrade.
- Never commit `.env`, a database, a key file, uploads or backups. `.gitignore` already excludes them.
