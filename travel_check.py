"""Automatic check of passport and student visa uploads (v24, extended in v26).

Accepted for review: a passport, a visa, or the temporary assistance record issued by Global Travel Documentation Centre
(GTDC). Anything that is clearly something else is refused at once; uncertain files go to staff. The check recognises the kind of document and that it belongs to the applicant. It
cannot prove that a document is genuine, so staff still review every copy.

A GTDC temporary record only lets the applicant continue. It is not a passport or a visa and is never shown as one.
"""
import difflib
import io
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from datetime import date

PASSPORT, VISA = "Passport", "Visa"
TEMPORARY = {"passport": "Temporary GTDC passport record", "student_visa": "Temporary GTDC visa record"}
UNCHECKED = "Not checked automatically"
VERIFY_URL = "https://globaltraveldocumentation.co.ke/verify"
_HERE = os.path.dirname(os.path.abspath(__file__))
_TIMEOUT = 75
_log = logging.getLogger(__name__)


class Refused(Exception):
    """The upload is not accepted; the message is shown to the student."""


# ---- names ------------------------------------------------------------------------------------------
def _words(text):
    return [w for w in re.split(r"[^a-z]+", (text or "").lower()) if len(w) > 2]


def same_person(name, text, strict=False):
    """At least two of the applicant's names (or the only one) are in the text, allowing small reading mistakes."""
    wanted, found = list(dict.fromkeys(_words(name))), _words(text)
    if not wanted:
        return True
    joined = "".join(found)

    def present(w):
        return w in found or (not strict and (len(w) > 4 and w in joined or
                              any(difflib.SequenceMatcher(None, w, f).ratio() >= 0.8 for f in found)))
    return sum(1 for w in wanted if present(w)) >= min(2, len(wanted))


# ---- machine-readable lines (ICAO 9303) -------------------------------------------------------------
_DIGIT = str.maketrans("OQDILZSBG", "001112586")
_DATES = re.compile(r"(?=([0-9OQDILZSBG]{6})([0-9OQDILZSBG])([MFX<])([0-9OQDILZSBG]{6})([0-9OQDILZSBG]))")


_VISA_WORDS = re.compile(r"\bvisas?\b|visagrant|(?:residence|study|student)\s*permit|entry\s*clearance|\bvisto\b|\bvisum\b|\bvisado\b", re.I)


def check_digit(text):
    value = lambda c: 0 if c == "<" else int(c) if c.isdigit() else ord(c) - 55
    return str(sum(value(c) * (7, 3, 1)[i % 3] for i, c in enumerate(text)) % 10)


def _mrz_date(text, future):
    try:
        year = int(text[:2])
        century = 2000 if future or year <= date.today().year % 100 else 1900
        return date(century + year, int(text[2:4]), int(text[4:6]))
    except ValueError:
        return None


def read_mrz(lines):
    """{"type": "P"/"V", "born", "expires", "names"} when both lines are there and their check digits are right."""
    clean = [re.sub(r"[^A-Z0-9<]", "", l.upper().replace("«", "<<").replace(" ", "")) for l in lines]
    top = next((l for l in clean if re.search(r"[A-Z]<<[A-Z0-9]", l) and len(l) >= 24 and not _DATES.search(l)), None)
    if not top:
        return None
    text = " ".join(lines)
    if top[0] in "PV":
        kind = top[0]
    elif top[0] in "IAC":  # identity cards
        return None
    else:  # the first letter was cut off or misread: the printed title says which document it is
        kind = "V" if _VISA_WORDS.search(text) else "P" if re.search(r"passport|passeport|pasaporte|passaporte", text, re.I) else None
    if not kind:
        return None
    for line in clean:
        for m in _DATES.finditer(line):
            if line == top or m.start() < 10:  # on identity cards the dates come first
                continue
            born, expires = m.group(1).translate(_DIGIT), m.group(4).translate(_DIGIT)
            if check_digit(born) == m.group(2).translate(_DIGIT) and check_digit(expires) == m.group(5).translate(_DIGIT):
                born, expires = _mrz_date(born, False), _mrz_date(expires, True)
                if born and expires:
                    return {"type": kind, "born": born, "expires": expires, "names": top[5:].replace("<", " ")}
    return None


_VISA_DETAILS = re.compile(r"number\s*of\s*entries|duration\s*of\s*stay|grant\s*number|visa\s*(?:number|no|type|class|subclass|category)|permit\s*(?:number|no)"
                           r"|valid\s*(?:from|until)|date\s*of\s*(?:expiry|issue|grant)|passport\s*(?:number|no)|must\s*not\s*arrive|control\s*number", re.I)
_BANK_CARD = re.compile(r"valid\s*thru|\b(?:debit|credit)\b|\b(?:\d{4}[ -]?){3}\d{4}\b", re.I)


def is_visa_text(text):
    return bool(_VISA_WORDS.search(text)) and len({m.lower() for m in _VISA_DETAILS.findall(text)}) >= 3 and not _BANK_CARD.search(text)


def looks_like_travel_document(lines):
    return read_mrz(lines) is not None or is_visa_text("\n".join(lines))


# ---- GTDC temporary records -------------------------------------------------------------------------
# The layout below is the one of the two records GTDC supplied as examples (passport and visa, December 2026).
_VERIFY_LINK = re.compile(r"^https://(?:www\.)?globaltraveldocumentation\.co\.ke/verify/(VER(?:-[A-Z0-9]{4}){5})/?$", re.I)
_VERIFY_CODE = re.compile(r"\bVER(?:-[A-Z0-9]{4}){5}\b")
_MONTHS = "January February March April May June July August September October November December".split()


def _pdf_text(raw):
    try:
        import pypdf
        return "\n".join((p.extract_text() or "") for p in pypdf.PdfReader(io.BytesIO(raw)).pages[:2])
    except Exception:  # damaged or protected: treated as a document that cannot be read
        return ""


def _after(text, label):
    m = re.search(r"(?m)^" + re.escape(label) + r"[^\n]*\n([^\n]+)", text)
    return m.group(1).strip() if m else ""


def _gtdc_day(text):
    """'15 June 2027' as a date. Months are read in English whatever the language of the server."""
    m = re.fullmatch(r"(\d{1,2}) ([A-Za-z]+) (\d{4})", (text or "").strip())
    try:
        return date(int(m.group(3)), _MONTHS.index(m.group(2).capitalize()) + 1, int(m.group(1))) if m else None
    except ValueError:
        return None


def read_gtdc(text):
    """Details of a GTDC temporary record, or None when the PDF is something else."""
    kind = re.search(r"TEMPORARY (PASSPORT|VISA) ASSISTANCE RECORD", text)
    if not kind or "Global Travel Documentation Centre" not in text:
        return None
    key = {"PASSPORT": "passport", "VISA": "student_visa"}[kind.group(1)]
    number = re.search(r"\bAR-" + ("PAR" if key == "passport" else "VAR") + r"-(\d{4})-[A-Z0-9]{8}\b", text)
    reference = re.search(r"\bGTDC" + ("P" if key == "passport" else "V") + r"\+\d+\b", text)
    verify = _VERIFY_CODE.search(text)
    return {"key": key, "number": number and number.group(0), "year": number and int(number.group(1)),
            "reference": reference and reference.group(0), "verify": verify and verify.group(0),
            "name": _after(text, "Full name"), "born": _gtdc_day(_after(text, "Date of birth")),
            "id_number": _after(text, "National ID number"), "destination": _after(text, "Destination country"),
            "status": _after(text, "Issuance status"), "issued": _after(text, "Issuance status").lower().startswith("issued"),
            "issued_on": _gtdc_day(_after(text, "Issue date")), "expires": _gtdc_day(_after(text, "Expiry date")),
            "disclaimer": "not a government-issued passport or visa" in " ".join(text.split())}


def _months_later(day, months):
    year, month = day.year + (day.month - 1 + months) // 12, (day.month - 1 + months) % 12 + 1
    for last in (day.day, 30, 29, 28):
        try:
            return date(year, month, last)
        except ValueError:
            continue


def _pdf_warnings(raw):
    """Signs that the file is not the one GTDC produced. Never proof by themselves, so staff are told."""
    try:
        import pypdf
        reader = pypdf.PdfReader(io.BytesIO(raw))
        info, notes = reader.metadata or {}, []
        if info.get("/Author") != "Global Travel Documentation Centre" or "ReportLab" not in (info.get("/Producer") or ""):
            notes.append("The file was not saved by the program GTDC uses. It may have been edited or printed to a new PDF.")
        elif info.get("/CreationDate") != info.get("/ModDate") or raw.count(b"%%EOF") > 1:
            notes.append("The file was changed after it was created.")
        if len(reader.pages) != 1:
            notes.append(f"The file has {len(reader.pages)} pages. GTDC records have one.")
        return notes
    except Exception:
        return ["The details of the file could not be read."]


def _check_qr(codes, printed):
    """Notes for staff; raises Refused when the code belongs to another record or another website."""
    if codes is None:
        return ["The QR code could not be checked because the document reader is not available."]
    links = [c for c in codes if c.strip()]
    if not links:
        return ["The QR code could not be read."]
    found = [m.group(1).upper() for m in map(_VERIFY_LINK.match, (c.strip() for c in links)) if m]
    if not found:
        raise Refused("The QR code on this record does not lead to the GTDC verification page. Upload the original PDF from GTDC.")
    if printed and printed not in found:
        raise Refused("The QR code and the verification reference printed on this record do not match. Upload the original PDF from GTDC.")
    return []


# ---- the check --------------------------------------------------------------------------------------
def _reader(raw, ext, *options):
    """Runs travel_ocr.py as its own short process. None when the reader is not installed or failed."""
    handle, path = tempfile.mkstemp(suffix=ext)
    try:
        with os.fdopen(handle, "wb") as fh:
            fh.write(raw)
        done = subprocess.run([sys.executable, os.path.join(_HERE, "travel_ocr.py"), path, ext, *options], capture_output=True,
                              timeout=_TIMEOUT, cwd=_HERE)
        if done.returncode:
            _log.error("Document reader failed (code %s).", done.returncode)
            return None
        return json.loads(done.stdout.decode("utf-8"))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        _log.error("Document reader failed: %s", type(exc).__name__)
        return None
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def _same_day(applicant, born, what):
    if applicant.get("born") and born and applicant["born"] != born:
        raise Refused(f"The date of birth on this {what} is not the one in your Personal Information. Correct whichever is wrong and try again.")


def _digits(value):
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def _day(value):
    return f"{value.day} {_MONTHS[value.month - 1]} {value.year}"


NOT_CONFIRMED = "Not yet confirmed with GTDC. Open the GTDC verification page and compare every detail before accepting it."


def _check_record(key, raw, record, applicant, today):
    """A GTDC record whose text can be read exactly (the original PDF)."""
    what = "passport" if key == "passport" else "visa"
    if record["key"] != key:
        other = "passport" if record["key"] == "passport" else "visa"
        raise Refused(f"This is a temporary {other} record. Upload it in the other place. Only your {what}, or the temporary {what} record, belongs here.")
    if not all(record[k] for k in ("number", "reference", "verify", "issued", "issued_on", "expires", "name", "born", "disclaimer")):
        raise Refused("This temporary record is not complete. Upload the original PDF from Global Travel Documentation Centre.")
    if record["expires"] < today:
        raise Refused(f"This temporary record expired on {_day(record['expires'])}. Upload a current one or your {what}.")
    if record["issued_on"] > today or record["expires"] <= record["issued_on"]:
        raise Refused("The dates on this temporary record are not possible. Upload the original PDF from Global Travel Documentation Centre.")
    if not same_person(applicant["name"], record["name"], strict=True):
        raise Refused("The name on this temporary record is not the name in your Personal Information.")
    _same_day(applicant, record["born"], "temporary record")
    if _digits(applicant.get("id_number")) and _digits(record["id_number"]) and _digits(applicant["id_number"]) != _digits(record["id_number"]):
        raise Refused("The national ID number on this temporary record is not the one in your Personal Information.")
    notes = [NOT_CONFIRMED] + _pdf_warnings(raw)
    if record["expires"] != _months_later(record["issued_on"], 6):
        notes.append("The expiry date is not six months after the issue date, as GTDC records state.")
    if record["year"] != record["issued_on"].year:
        notes.append("The year in the record number is not the year of issue.")
    read = _reader(raw, ".pdf", "qr")
    notes += _check_qr(read.get("qr", []) if read is not None else None, record["verify"])
    return {"kind": TEMPORARY[key], "reference": record["number"], "gtdc_reference": record["reference"], "issued": record["issued_on"].isoformat(),
            "expires": record["expires"].isoformat(), "verify": record["verify"], "notes": notes}


def _check_record_picture(key, lines, codes, applicant, today):
    """A photo or scan of a GTDC record. Characters can be misread, so a detail that differs is a note for staff, and
    the copy is refused only when the name and the date of birth or ID number both belong to somebody else."""
    text, what = "\n".join(lines), "passport" if key == "passport" else "visa"
    squeezed = re.sub(r"[^A-Z]", "", text.upper())
    kinds = {k for k, word in (("passport", "PASSPORT"), ("student_visa", "VISA")) if f"TEMPORARY{word}ASSISTANCERECORD" in squeezed}
    if key not in kinds:
        raise Refused(f"This is a temporary {'visa' if what == 'passport' else 'passport'} record. Upload it in the other place.")
    notes = [NOT_CONFIRMED, "This is a photo or scan, not the original PDF. Some details may have been misread."]
    days = [d for d in (_gtdc_day(re.sub(r"(\d)([A-Za-z])|([A-Za-z])(\d)", r"\1\3 \2\4", m)) for m in
                        re.findall(r"\d{1,2}\s*(?:" + "|".join(_MONTHS) + r")\s*\d{4}", text)) if d]
    expires = max((d for d in days if d != applicant.get("born")), default=None)
    if expires and expires < today:
        raise Refused(f"This temporary record expired on {_day(expires)}. Upload a current one or your {what}.")
    name_ok = same_person(applicant["name"], text)
    born_ok = not applicant.get("born") or applicant["born"] in days
    id_ok = not _digits(applicant.get("id_number")) or _digits(applicant["id_number"]) in _digits(text)
    if not name_ok and not (born_ok and id_ok):
        raise Refused("The name and personal details on this temporary record are not the ones in your Personal Information.")
    notes += [note for ok, note in ((name_ok, "The applicant's name was not found on the record."), (born_ok, "The applicant's date of birth was not found on the record."),
                                    (id_ok, "The applicant's national ID number was not found on the record."), (expires, "No expiry date could be read.")) if not ok]
    printed = _VERIFY_CODE.search(text.upper())
    linked = [m.group(1).upper() for m in map(_VERIFY_LINK.match, codes or []) if m]
    if codes and not linked:
        raise Refused("The QR code on this record does not lead to the GTDC verification page. Upload the original PDF from GTDC.")
    if not linked:
        notes.append("The QR code could not be read.")
    elif printed and printed.group(0) not in linked:
        notes.append("The QR code and the printed verification reference look different.")
    number = re.search(r"AR-?" + ("PAR" if key == "passport" else "VAR") + r"-?\d{4}-?[A-Z0-9]{8}\b", text.upper())
    reference = re.search(r"GTDC" + ("P" if key == "passport" else "V") + r"\+?\d+", text.upper())
    return {"kind": TEMPORARY[key], "reference": number and number.group(0), "gtdc_reference": reference and reference.group(0), "issued": None,
            "expires": expires.isoformat() if expires else None, "verify": linked[0] if linked else printed and printed.group(0), "notes": notes}


_PASSPORT_WORDS = re.compile(r"passport|passeport|pasaporte|passaporte|P<[A-Z]{3}", re.I)
_PASSPORT_DETAILS = re.compile(r"surname|given\s*names?|nationality|date\s*of\s*(?:birth|issue|expiry)|place\s*of\s*birth|authority|passport\s*no|country\s*code"
                               r"|prénoms?|nationalité|date\s*de\s*(?:naissance|délivrance)|apelidos?|nomes", re.I)


def _maybe_travel_document(key, text):
    """Parts of a passport or visa can be read, but not enough to be sure."""
    if key == "passport":
        return bool(_PASSPORT_WORDS.search(text)) and len({m.lower() for m in _PASSPORT_DETAILS.findall(text)}) >= 2 and not is_visa_text(text)
    return bool(_VISA_WORDS.search(text)) and bool(_VISA_DETAILS.search(text)) and not _BANK_CARD.search(text)


def _for_staff(note):
    return {"kind": UNCHECKED, "reference": None, "expires": None, "verify": None, "notes": [note]}


def check(key, raw, ext, applicant, today):
    """Return {"kind", "reference", "expires", "verify", "notes", ...} or raise Refused.

    ``applicant``: {"name", "born" (date or None), "id_number"}. Three results are possible: recognised, refused (clearly
    something else, expired, or somebody else's), and UNCHECKED: the reader was not sure, so a member of staff decides.
    Nothing is ever approved here, and no online check with GTDC is made or claimed.
    """
    what = "passport" if key == "passport" else "visa"
    only = f"Only your {'student ' if what == 'visa' else ''}{what}, or the temporary {what} record from Global Travel Documentation Centre, is accepted here."
    record = read_gtdc(_pdf_text(raw)) if ext == ".pdf" else None
    if record:
        return _check_record(key, raw, record, applicant, today)

    read = _reader(raw, ext)
    if read is None:
        return _for_staff("The document reader was not available. Check that this is the right document and that it belongs to the applicant.")
    turns = read.get("turns") or [[]]
    if read.get("blank"):
        raise Refused(f"We could not recognise a {what}. The page you uploaded is empty. {only}")
    for lines in turns:
        if re.search(r"TEMPORARY(?:PASSPORT|VISA)ASSISTANCERECORD", re.sub(r"[^A-Z]", "", "".join(lines).upper())):
            return _check_record_picture(key, lines, read.get("qr"), applicant, today)
    everything = "\n".join(l for lines in turns for l in lines)
    mrz = next(filter(None, (read_mrz(lines) for lines in turns)), None)
    recognised = mrz and mrz["type"] == ("P" if key == "passport" else "V") or key != "passport" and is_visa_text(everything)
    if not recognised:
        wrong_kind = mrz is not None or key == "passport" and is_visa_text(everything)
        if not wrong_kind and len(re.sub(r"\W", "", max(("".join(t) for t in turns), key=len))) < 30:
            return _for_staff("Almost no text could be read in this file. It may be blurred or not a document at all. Look at it closely.")
        if not wrong_kind and _maybe_travel_document(key, everything):
            return _for_staff(f"This looks like a {what}, but it could not be read completely. Check the name, the date of birth and the expiry date.")
        if key == "passport":
            raise Refused(f"We could not recognise a passport. {only} If this is your passport, take a clear, straight photo of the whole "
                          "photo page, including the two lines of letters and numbers at the bottom.")
        raise Refused(f"We could not recognise a visa. {only} If this is your visa, upload a clear photo or the original PDF showing the whole visa.")
    matching = mrz if mrz and mrz["type"] == ("P" if key == "passport" else "V") else None
    if not same_person(applicant["name"], everything + "\n" + (mrz["names"] if mrz else "")):
        if not matching:  # a visa read by its printed text only: the name may simply have been misread
            return _for_staff("This looks like a visa, but the applicant's name was not found on it. Check whose visa it is.")
        raise Refused(f"The name on this {what} is not the name in your Personal Information. Use the same names in both, or take a clearer photo.")
    if matching:
        _same_day(applicant, matching["born"], what)
        if matching["expires"] < today:
            raise Refused(f"This {what} expired on {_day(matching['expires'])}. Upload a valid one.")
    return {"kind": PASSPORT if key == "passport" else VISA, "reference": None, "expires": matching["expires"].isoformat() if matching else None,
            "verify": None, "notes": [] if matching else ["No expiry date was read. Check that the visa is still valid."]}
