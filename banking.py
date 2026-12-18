"""Bank account details for funding disbursement: country rules and validation.

Only the details needed to SEND approved education funding to a student are
collected. This module deliberately has no fields for PINs, card numbers, CVVs,
online-banking passwords or one-time passcodes, and the validator ignores any
unexpected form fields.
"""
import os
import re

import countries_lib

DISBURSEMENT_METHODS = ("Bank Account", "Mobile Money")
ACCOUNT_TYPES = ("Savings", "Current", "Other")
ACCOUNT_TYPE_LABELS = {"Savings": "Savings Account", "Current": "Current Account", "Other": "Other"}

# Administrator review of the bank details (separate from the legacy
# directory-match flag in student_bank_details.verification_status).
REVIEW_NOT_VERIFIED = "Not Yet Verified"
REVIEW_CORRECTION = "Verification Required"
REVIEW_VERIFIED = "Verified"
REVIEW_STATUSES = (REVIEW_NOT_VERIFIED, REVIEW_CORRECTION, REVIEW_VERIFIED)

OWNERSHIP_CONFIRMATION = (
    "I confirm that the bank account details provided above are accurate and belong to me "
    "or an account that I am legally authorized to use for receiving education funding."
)

# Countries using IBAN-style account identifiers (SEPA and others).
IBAN_COUNTRIES = {
    "AD", "AE", "AL", "AT", "AZ", "BA", "BE", "BG", "BH", "BR", "CH", "CR", "CY", "CZ", "DE", "DK",
    "DO", "EE", "EG", "ES", "FI", "FO", "FR", "GB", "GE", "GI", "GL", "GR", "GT", "HR", "HU", "IE",
    "IL", "IQ", "IS", "IT", "JO", "KW", "KZ", "LB", "LC", "LI", "LT", "LU", "LV", "LY", "MC", "MD",
    "ME", "MK", "MR", "MT", "MU", "NL", "NO", "PK", "PL", "PS", "PT", "QA", "RO", "RS", "SA", "SC",
    "SE", "SI", "SK", "SM", "ST", "SV", "TL", "TN", "TR", "UA", "VA", "VG", "XK",
}


def home_country():
    """Country from which Africa ScholarBridge disburses (domestic transfers need no SWIFT)."""
    return os.environ.get("DISBURSEMENT_HOME_COUNTRY", "Kenya").strip() or "Kenya"


def requirements_for(country):
    """Which identification fields apply for a bank in ``country``.

    Returns a dict of field -> "required" | "optional" | "hidden" plus labels.
    """
    iso = countries_lib.iso_code(country) or ""
    rules = {
        "swift_bic": "optional",
        "routing_number": "hidden",
        "branch_code": "optional",
        "routing_label": "Routing Number / Sort Code",
        "account_label": "Bank Account Number",
        "note": "",
    }
    if country and country != home_country():
        rules["swift_bic"] = "required"
        rules["note"] = "International transfer: a SWIFT/BIC code is required."
    if iso == "US":
        rules.update(routing_number="required", routing_label="ABA Routing Number (9 digits)",
                     branch_code="hidden")
    elif iso == "GB":
        rules.update(routing_number="required", routing_label="Sort Code (6 digits)", branch_code="hidden",
                     account_label="Bank Account Number or IBAN")
    elif iso in ("CA",):
        rules.update(routing_number="required", routing_label="Transit and Institution Number")
    elif iso in ("AU", "NZ"):
        rules.update(routing_number="required", routing_label="BSB / Bank Code")
    elif iso == "IN":
        rules.update(routing_number="required", routing_label="IFSC Code")
    elif iso == "ZA":
        rules.update(branch_code="required")
    elif iso in IBAN_COUNTRIES:
        rules.update(account_label="IBAN or Bank Account Number")
    return rules


def all_requirements():
    return {name: requirements_for(name) for name in countries_lib.country_names()}


_SWIFT_RE = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")
_NAME_RE = re.compile(r"^[^\d<>{}\[\]\\/@#$%^*=+|~`]{2,160}$")


def _aba_checksum_ok(value):
    if not re.fullmatch(r"\d{9}", value):
        return False
    d = [int(c) for c in value]
    return (3 * (d[0] + d[3] + d[6]) + 7 * (d[1] + d[4] + d[7]) + (d[2] + d[5] + d[8])) % 10 == 0


def normalise_account_number(value):
    return re.sub(r"[\s\-]", "", (value or "").strip()).upper()


def validate(form, bank_lookup=None):
    """Validate submitted bank details.

    ``form`` is a mapping of submitted values. ``bank_lookup(country, bank_id)``
    returns a bank directory row (with ``bank_name``) or None.
    Returns ``(cleaned, errors)``. ``cleaned["account_number"]`` is plaintext and
    must be encrypted by the caller before storage.
    """
    errors = {}
    get = lambda key: (form.get(key) or "").strip()
    cleaned = {}

    holder = re.sub(r"\s+", " ", get("account_holder_name"))
    if not _NAME_RE.fullmatch(holder or ""):
        errors["account_holder_name"] = "Enter the account holder's full name (2–160 letters)."
    cleaned["account_holder_name"] = holder

    country = get("bank_country")
    if not countries_lib.is_country(country):
        errors["bank_country"] = "Select the country where the bank account is held."
    cleaned["country"] = country
    rules = requirements_for(country) if country else requirements_for("")

    bank_id_raw = get("bank_id")
    manual_name = re.sub(r"\s+", " ", get("bank_name_manual"))
    cleaned["bank_id"] = None
    cleaned["manual_entry"] = False
    if bank_id_raw and bank_id_raw != "manual":
        bank = None
        if bank_id_raw.isdigit() and bank_lookup:
            bank = bank_lookup(country, int(bank_id_raw))
        if not bank:
            errors["bank_id"] = "Select a bank listed for the selected country, or choose 'My bank is not listed'."
        else:
            cleaned["bank_id"] = int(bank_id_raw)
            cleaned["bank_name"] = bank["bank_name"]
    else:
        if not (2 <= len(manual_name) <= 160):
            errors["bank_name_manual"] = "Enter the full name of your bank."
        cleaned["bank_name"] = manual_name
        cleaned["manual_entry"] = True

    # Bank Branch is no longer collected (2026-11); existing stored values are kept.

    account = normalise_account_number(get("account_number"))
    if not re.fullmatch(r"[A-Z0-9]{4,34}", account or ""):
        errors["account_number"] = "Enter a valid account number (4–34 letters or digits; spaces and hyphens are ignored)."
    cleaned["account_number"] = account

    account_type = get("account_type")
    if account_type not in ACCOUNT_TYPES:
        errors["account_type"] = "Select the account type."
    cleaned["account_type"] = account_type

    swift = get("swift_bic").replace(" ", "").upper()
    if swift and not _SWIFT_RE.fullmatch(swift):
        errors["swift_bic"] = "Enter a valid 8 or 11 character SWIFT/BIC code."
    elif not swift and rules["swift_bic"] == "required":
        errors["swift_bic"] = "A SWIFT/BIC code is required for international transfers."
    cleaned["swift_bic"] = swift or None

    routing = re.sub(r"[\s\-]", "", get("routing_number")).upper()
    iso = countries_lib.iso_code(country) or ""
    if rules["routing_number"] == "hidden":
        routing = ""
    if routing:
        if iso == "US" and not _aba_checksum_ok(routing):
            errors["routing_number"] = "Enter a valid 9-digit ABA routing number."
        elif iso == "GB" and not re.fullmatch(r"\d{6}", routing):
            errors["routing_number"] = "Enter a valid 6-digit sort code."
        elif not re.fullmatch(r"[A-Z0-9]{3,20}", routing):
            errors["routing_number"] = "Enter a valid routing number or sort code."
    elif rules["routing_number"] == "required":
        errors["routing_number"] = rules["routing_label"] + " is required for this country."
    cleaned["routing_number"] = routing or None

    branch_code = re.sub(r"[\s\-]", "", get("branch_code")).upper()
    if rules["branch_code"] == "hidden":
        branch_code = ""
    if branch_code and not re.fullmatch(r"[A-Z0-9]{2,15}", branch_code):
        errors["branch_code"] = "Enter a valid branch code (letters and digits only)."
    elif not branch_code and rules["branch_code"] == "required":
        errors["branch_code"] = "A branch code is required for this country."
    cleaned["branch_code"] = branch_code or None

    currency = get("currency").upper()
    if currency not in countries_lib.currency_codes():
        errors["currency"] = "Select the account currency."
    cleaned["currency"] = currency

    cleaned["ownership_confirmed"] = form.get("ownership_confirmed") == "yes"
    return cleaned, errors


def is_complete(row):
    """True when a stored bank-details row is complete enough for submission."""
    if not row:
        return False
    keys = row.keys() if hasattr(row, "keys") else row
    method = row["disbursement_method"] if "disbursement_method" in keys else "Bank Account"
    if method == "Mobile Money":
        needed = ("account_holder_name", "country", "bank_name", "account_number", "account_ownership")
    else:
        needed = ("account_holder_name", "country", "bank_name", "account_number", "account_type", "currency")
    if any(not row[k] for k in needed):
        return False
    return bool(row["ownership_confirmed_at"]) if "ownership_confirmed_at" in keys else False
