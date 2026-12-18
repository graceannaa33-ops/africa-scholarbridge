"""Mobile money details for receiving approved education funding.

Only the registered number, provider, holder name, country and ownership are
collected - never a PIN, password or one-time code.
"""
import phonenumbers

import countries_lib

PROVIDERS = ("M-PESA", "Airtel Money", "Other")
PROVIDER_LABELS = {"M-PESA": "M-PESA", "Airtel Money": "Airtel Money",
                   "Other": "Other supported mobile money provider"}
# Countries where the named service operates (ISO 3166-1 alpha-2).
PROVIDER_COUNTRIES = {
    "M-PESA": {"KE", "TZ", "CD", "MZ", "LS", "EG"},
    "Airtel Money": {"KE", "UG", "TZ", "RW", "ZM", "MW", "CD", "CG", "NG", "NE", "TD", "MG", "GA", "SC"},
}
OWNERSHIP = ("My own account", "Parent/Guardian account", "Other authorised account")
OWNERSHIP_CONFIRMATION = (
    "I confirm that the mobile money details provided above are accurate and belong to me or an account "
    "that I am legally authorized to use for receiving education funding."
)


def normalise_number(raw, country):
    """Return (e164, error)."""
    iso = countries_lib.iso_code(country)
    if not iso:
        return None, "Select the country where the mobile money account is registered."
    try:
        parsed = phonenumbers.parse((raw or "").strip(), iso)
    except phonenumbers.NumberParseException:
        return None, "Enter a valid mobile money number."
    if not phonenumbers.is_valid_number(parsed) or phonenumbers.region_code_for_number(parsed) != iso:
        return None, f"Enter a valid {country} mobile number (for example in international format)."
    if phonenumbers.number_type(parsed) not in (phonenumbers.PhoneNumberType.MOBILE,
                                                phonenumbers.PhoneNumberType.FIXED_LINE_OR_MOBILE):
        return None, "The number must be a mobile number registered for mobile money."
    return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164), None


def validate(form):
    """Validate mobile money details. Returns (cleaned, errors)."""
    errors = {}
    get = lambda key: (form.get(key) or "").strip()
    cleaned = {}
    provider = get("mobile_provider")
    if provider not in PROVIDERS:
        errors["mobile_provider"] = "Select your mobile money provider."
    other = " ".join(get("mobile_provider_other").split())[:80]
    if provider == "Other" and len(other) < 2:
        errors["mobile_provider_other"] = "Enter the name of your mobile money provider."
    cleaned["provider"] = other if provider == "Other" else provider
    cleaned["provider_choice"] = provider

    holder = " ".join(get("mobile_holder_name").split())
    if not (2 <= len(holder) <= 160) or any(ch.isdigit() for ch in holder):
        errors["mobile_holder_name"] = "Enter the registered account holder's full name."
    cleaned["holder"] = holder

    country = get("mobile_country")
    if not countries_lib.is_country(country):
        errors["mobile_country"] = "Select the country of the mobile money account."
    cleaned["country"] = country
    iso = countries_lib.iso_code(country) or ""
    if provider in PROVIDER_COUNTRIES and iso and iso not in PROVIDER_COUNTRIES[provider]:
        errors["mobile_provider"] = f"{provider} is not available in {country}. Choose another provider."

    number, err = normalise_number(get("mobile_number"), country) if country else (None, None)
    if err or not number:
        errors["mobile_number"] = err or "Enter your mobile money number."
    cleaned["number"] = number

    ownership = get("account_ownership")
    if ownership not in OWNERSHIP:
        errors["account_ownership"] = "Select who owns this mobile money account."
    cleaned["ownership"] = ownership
    cleaned["currency"] = countries_lib.currency_for(country) or ""
    return cleaned, errors
