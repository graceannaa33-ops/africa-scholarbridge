"""v20 (owner's decision): nobody can request more than KES 100,000, whatever currency they choose.

Rates are "how much of the currency one Kenya shilling buys". The starting rates are ExchangeRate-API's
(open.er-api.com) for 2026-12-16. Administrators update them in Settings > Amount limit and exchange rates;
saved rates are kept in app_settings and replace these.
"""
import json
import math

SETTING_KEY = "currency_rates"
DEFAULT_DATE = "2026-12-16"
DEFAULT_RATES = {
    "KES": 1, "ZWL": 0.202693,
    "AED": 0.028182, "AFN": 0.511574, "ALL": 0.639025, "AMD": 2.759123, "AOA": 7.153807, "ARS": 12.49285, "AUD": 0.011905, "AWG": 0.013736,
    "AZN": 0.013053, "BAM": 0.01397, "BBD": 0.015348, "BDT": 0.958343, "BGN": 0.01397, "BHD": 0.002885, "BIF": 23.11766, "BMD": 0.007674,
    "BND": 0.009976, "BOB": 0.091736, "BRL": 0.044355, "BSD": 0.007674, "BWP": 0.111693, "BYN": 0.023285, "BZD": 0.015348, "CAD": 0.011065,
    "CDF": 17.66471, "CHF": 0.006657, "CLP": 7.916976, "CNY": 0.05123, "COP": 27.010722, "CRC": 3.39923, "CUP": 0.184173, "CVE": 0.787611,
    "CZK": 0.175015, "DJF": 1.363805, "DKK": 0.053398, "DOP": 0.47563, "DZD": 1.07119, "EGP": 0.416019, "ERN": 0.115108, "ETB": 1.241066,
    "EUR": 0.007143, "FJD": 0.017878, "FKP": 0.005977, "GBP": 0.005977, "GEL": 0.019913, "GHS": 0.09176, "GIP": 0.005977, "GMD": 0.573678,
    "GNF": 68.064899, "GTQ": 0.058805, "GYD": 1.608819, "HKD": 0.060069, "HNL": 0.206373, "HTG": 1.007715, "HUF": 2.633346, "IDR": 140.803533,
    "ILS": 0.025739, "INR": 0.705495, "IQD": 11.670435, "IRR": 15359.512195, "ISK": 0.977141, "JMD": 1.221471, "JOD": 0.005441, "JPY": 1.242144,
    "KGS": 0.672077, "KHR": 31.329034, "KMF": 3.514074, "KRW": 10.279825, "KWD": 0.00239, "KYD": 0.006395, "KZT": 3.599293, "LAK": 172.356929,
    "LBP": 686.810006, "LKR": 2.556985, "LRD": 1.24146, "LSL": 0.13499, "LYD": 0.050077, "MAD": 0.078702, "MDL": 0.142679, "MGA": 35.517725,
    "MKD": 0.435879, "MMK": 16.106735, "MNT": 27.692522, "MOP": 0.061871, "MRU": 0.314806, "MUR": 0.361164, "MVR": 0.118619, "MWK": 13.361888,
    "MXN": 0.151916, "MYR": 0.032072, "MZN": 0.489055, "NAD": 0.13499, "NGN": 10.64079, "NIO": 0.282659, "NOK": 0.077435, "NPR": 1.12879,
    "NZD": 0.014334, "OMR": 0.002951, "PAB": 0.007674, "PEN": 0.026719, "PGK": 0.034909, "PHP": 0.491697, "PKR": 2.125913, "PLN": 0.031888,
    "PYG": 48.438451, "QAR": 0.027933, "RON": 0.038205, "RSD": 0.841811, "RUB": 0.635798, "RWF": 11.361118, "SAR": 0.028777, "SBD": 0.062916,
    "SCR": 0.11079, "SDG": 3.508527, "SEK": 0.081025, "SGD": 0.009976, "SHP": 0.005977, "SLE": 0.180338, "SOS": 4.392972, "SRD": 0.28769,
    "SSP": 47.825524, "STN": 0.175001, "SYP": 0.934689, "SZL": 0.13499, "THB": 0.260557, "TJS": 0.071238, "TMT": 0.026914, "TND": 0.023765,
    "TOP": 0.018532, "TRY": 0.3934, "TTD": 0.052095, "TWD": 0.254094, "TZS": 20.689195, "UAH": 0.34843, "UGX": 33.328528, "USD": 0.007674,
    "UYU": 0.318936, "UZS": 95.094274, "VES": 7.211561, "VND": 199.404744, "VUV": 0.941616, "WST": 0.0219, "XAF": 4.685432, "XCD": 0.020719,
    "XCG": 0.013736, "XOF": 4.685432, "XPF": 0.852376, "YER": 1.816214, "ZAR": 0.134991, "ZMW": 0.166397,
}


def load(db):
    """({code: rate}, {code: date the rate was set})."""
    row = db.execute("SELECT value FROM app_settings WHERE key=?", (SETTING_KEY,)).fetchone()
    saved = json.loads(row[0]) if row else {}
    rates = {**DEFAULT_RATES, **{c: v["rate"] for c, v in saved.items()}, "KES": 1}
    return rates, {c: saved[c]["date"] if c in saved else DEFAULT_DATE for c in rates}


def save(db, changes, day):
    row = db.execute("SELECT value FROM app_settings WHERE key=?", (SETTING_KEY,)).fetchone()
    saved = json.loads(row[0]) if row else {}
    saved.update({c: {"rate": r, "date": day} for c, r in changes.items()})
    db.execute("""INSERT INTO app_settings(key, value) VALUES(?, ?)
                  ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=CURRENT_TIMESTAMP""",
               (SETTING_KEY, json.dumps(saved)))


def parse_rate(text):
    """A positive number, or None."""
    try:
        rate = float(str(text).replace(",", "").strip())
    except ValueError:
        return None
    return rate if math.isfinite(rate) and 0 < rate < 1e9 else None


def limit(kes_limit, rate):
    """The same value in another currency, always rounded down (to three figures) so it never exceeds the limit."""
    value = kes_limit * rate
    if rate == 1:
        return int(kes_limit)
    step = 10 ** max(0, math.floor(math.log10(value)) - 2) if value >= 1 else 1
    return int(value // step * step)


def limits(kes_limit, rates):
    return {code: limit(kes_limit, rate) for code, rate in rates.items()}
