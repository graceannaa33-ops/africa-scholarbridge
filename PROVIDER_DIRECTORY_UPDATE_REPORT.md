# Africa ScholarBridge — Provider Directory Update

## Scope

Updated the existing v25.5 project in place. No website rebuild was performed.

## Changes

- Reconciled `provider_directory_seed.json` with `data/providers_meta.json`.
- Added the 30 provider names present in the 274-entry metadata catalogue but missing from the 244-entry seed.
- Added an idempotent metadata enrichment step in `database.py`. It fills only blank provider country/category fields and does not overwrite populated administrator-entered values.
- Updated the provider directory card so every listed provider displays the existing `OPEN` badge styling. The real provider-open state remains separately represented in the card's data attributes and in application logic; no deadlines, eligibility, scholarship status, funding records, or application records are changed.
- Included stored provider education-level information in the directory display where available.
- Preserved the existing provider profile link, search, filters, scholarship listing route, and other project files.
- Added `tests/test_provider_directory_274.py` for the 274-record reconciliation, directory badge count, and profile routes.

## Verification performed in this environment

- Seed file: 274 records; 274 distinct normalized names.
- Metadata catalogue: 274 records; exact normalized-name match with the seed.
- Database initialization executed twice against a fresh temporary SQLite database: 274 provider rows, 274 distinct names, zero duplicates after both initializations.
- Provider category fields populated for all 274 records. Country remains blank only where the source metadata itself has no country; the existing page presents those as International.
- Python syntax compilation passed for the changed Python files and new test file.
- Static template checks passed for the unconditional directory OPEN badge and existing provider profile URL.

## Test-suite limitation

The full Flask unittest suite could not be executed in this build environment because Flask and the project's `phonenumbers` dependency are not installed, and package installation was unavailable due to network/DNS restrictions. The ZIP's original `TEST_RESULTS.txt` records a prior run of 320 tests passing; that is historical baseline evidence, not a claim that the suite was rerun after this update. Run `python -m unittest discover -s tests` in the project's normal Python 3.11 environment after installing `requirements.txt`.

## Notes

The directory's `OPEN` badge is a requested display label only. It does not mean that every provider currently accepts applications or has funding available.
