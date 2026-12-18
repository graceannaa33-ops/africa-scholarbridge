# Africa ScholarBridge v26.2: implementation report (18 December 2026)

Built on the supplied v25.7. Nothing was deployed, and no live account, email service or GTDC system was used.

## 1. Owner's decisions, applied in v26.1

1. **Student visa:** not needed to apply. A passport is enough for every application. Students can add a visa at any time, and are asked for it after a university's offer. It never holds up the university part.
2. **GTDC:** the owner states that GTDC and Africa ScholarBridge are not owned by the same person. The statement about shared ownership is removed everywhere. The site says that GTDC is a private company, not a government office, and charges its own fee.
3. **GTDC help box (v26.2):** the notice "Before you pay GTDC" is removed. The same facts stay in the Terms, the questions and answers and the comparison page.
4. **Provider badges:** OPEN stays on all 274 providers, as decided. By the site's own records 13 have something open.

## 2. Document requirements

| Application | Passport | Student visa |
|---|---|---|
| Education Funding | Required | Not asked |
| International Studies (University Admission) | Required | Optional, after the offer |
| Both | Required | Optional, after the offer |

National ID (front and back) stays required, and certificates and transcripts stay required where they apply. Checked on the server when a file is uploaded, when the review page opens and at submission. Applications already submitted keep their status. **Drafts need a passport from the first start of v26.**

## 3. Implemented and tested

**Passport and visa** ([details](PASSPORT_VISA_AND_GTDC.md))
- One central rule; a checklist with Not uploaded, Pending review, Accepted or New copy needed; the reason for each request.
- Both of your GTDC sample PDFs are recognised, as PDF and as photographs. Swapped, expired and other people's records are refused.
- New: QR code compared with the printed reference, issue date, signs of editing, photographs of records, and a third result: uncertain files go to staff instead of being refused.
- Staff see every detail and note, and cannot accept a GTDC record without confirming that they checked it with GTDC.

**Welcome email**
- Your text, in HTML and plain text. Sent once, after the account is saved. Failures are recorded and can be repeated by staff.
- Delivered to a test mail server over an encrypted connection, from the site running in production mode.
- New staff page: Settings → Email delivery.

**Search engines** ([details](SEO_GUIDE.md))
- Titles, descriptions, canonical addresses and sharing data on every public page; sitemap.xml (about 2,350 addresses); robots.txt; structured data; a sharing picture.
- Universities with nothing but a name and a website are not in the sitemap, because search engines treat such pages as thin. They can still be found and opened.

**Design**
- Navy and emerald throughout, including the logo. New homepage heading and text, icons on the three applications, less empty space, clearer documents page, shorter dashboard.
- The footer sentence is removed. The notices in About, the Terms, the application and the declarations stay.

**Phones**
- 42 public and staff pages opened at 320, 360, 390, 768, 1024 and 1440 pixels: no sideways scrolling and no script errors. Registration, choosing a university, uploads and review were completed in a browser at 360 and 1280 pixels.
- Buttons and fields are at least 44 pixels high on phones, fields no longer make iPhones zoom, and uploads show progress.
- Tested with Chromium in phone mode, not on real Android phones or iPhones.

**Security** ([details](SECURITY_AUDIT.md)): seven points found and fixed. No known weaknesses in the installed packages (`pip-audit`).

## 4. Implemented, waiting for your settings

| What | Needs |
|---|---|
| Real email delivery | `MAIL_*` in Render, then the test button |
| Google and Bing | Proof that you own the domain, then submitting the sitemap |
| Document reader on Render | A build command that avoids desktop graphics libraries is in `render.yaml`. It was tested here, not on Render. Upload one passport after the deploy; if the reader cannot start, files go to staff |

## 5. Not implemented

| What | Why |
|---|---|
| Automatic online check with GTDC | GTDC has a verification page for people, but no interface or access was supplied. Staff check by hand, and the site never claims an online check |
| Deployment | Needs your Render account and your approval |
| New photographs | None were supplied. Your existing picture is used. Add real ones under Website Content |

## 6. Database

Additive, done automatically at the first start, safe to repeat. A checked copy is made first: `before-upgrade/scholarbridge-before-v26.0.db`.

- `application_documents`: 7 new columns (`record_gtdc_reference`, `record_issued`, `check_notes`, `checked_holder`, `file_digest`, `confirmed_with_gtdc_at`, `confirmed_with_gtdc_by`).
- New table `email_deliveries`.

A database created and used by v25.7 was upgraded: 71 tables, no row count changed, and every account, application and status the same.

## 7. Tests

| | Result |
|---|---|
| v25.7 as supplied | 323 tests, 2 errors (a missing helper in one test file) |
| v26.2 | **366 tests, all pass** ([list](../TEST_RESULTS.txt)) |

43 tests are new (`tests/test_v26_production.py`). Earlier tests that described the old passport rules, heading or button names were changed to the new ones. None was removed or skipped.

## 8. Deployment checklist

Full steps: [DEPLOYMENT.md](DEPLOYMENT.md).

- [ ] Live site: `python backup_data.py` in the Render shell, download the ZIP
- [ ] Keep `SECRET_KEY` and `BANK_DATA_ENCRYPTION_KEY` as they are
- [ ] Set `SITE_URL` and the `MAIL_*` values; change the Build Command to the one in `render.yaml`
- [ ] Push the code (check that no `.env`, database or uploads are in it), then Manual Deploy
- [ ] `/healthz` shows ok and `/version` shows v26.2
- [ ] `python check_production.py` shows no PROBLEM
- [ ] First installation only: `python create_admin.py`
- [ ] Settings → Email delivery → test email arrives
- [ ] Register as a student, receive the welcome email, upload a passport, submit, and review it as staff
- [ ] Google Search Console and Bing: verify the domain, submit the sitemap

## 9. Changed files

[CHANGED_FILES_V26.md](CHANGED_FILES_V26.md)
