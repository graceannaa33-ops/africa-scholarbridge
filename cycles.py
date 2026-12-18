"""Exactly two annual application cycles, shared by university admission and education funding.

Schedule since v18 (owner's decision, 16 December 2026):

* First cycle:  applications 1 November - 31 January (crosses the year end); funding disbursement and
  expected admission letters February - April.
* Second cycle: applications 1 June - 31 August; funding disbursement and expected admission letters
  September - October of the same year.

Cycles are rows in ``application_cycles``; administrators can change every date without code
changes. ``cycle_type`` keeps its original stored values for compatibility (the table's CHECK
constraint cannot be changed without a rebuild): 'January' = first cycle, 'June' = second cycle.
``year`` is the year in which a cycle's funding is disbursed and its admission letters are issued.
"""
import calendar
import json
from datetime import date

CYCLE_TYPES = ("January", "June")
TYPE_LABELS = {"January": "First cycle", "June": "Second cycle"}


def _d(value):
    try:
        return date.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None


def default_dates(cycle_type, year):
    """Standard dates for a cycle whose disbursement/admission-letter year is ``year``."""
    year = int(year)
    if cycle_type == "January":
        return {"opens_on": f"{year - 1}-11-01", "closes_on": f"{year}-01-31",
                "disbursement_from": f"{year}-02-01", "disbursement_to": f"{year}-04-30",
                "admission_letters_from": f"{year}-02-01", "admission_letters_to": f"{year}-04-30"}
    return {"opens_on": f"{year}-06-01", "closes_on": f"{year}-08-31",
            "disbursement_from": f"{year}-09-01", "disbursement_to": f"{year}-10-31",
            "admission_letters_from": f"{year}-09-01", "admission_letters_to": f"{year}-10-31"}


def _v6_dates(cycle_type, year):
    """The standard dates used from v6 to v17 (only to recognise rows that were never edited)."""
    if cycle_type == "January":
        return {"opens_on": f"{year - 1}-10-01", "closes_on": f"{year - 1}-12-31",
                "disbursement_from": f"{year}-01-01", "disbursement_to": f"{year}-03-31",
                "admission_letters_from": f"{year}-01-01", "admission_letters_to": f"{year}-03-31"}
    return {"opens_on": f"{year}-04-01", "closes_on": f"{year}-06-30",
            "disbursement_from": f"{year}-07-01", "disbursement_to": f"{year}-08-31",
            "admission_letters_from": f"{year}-07-01", "admission_letters_to": f"{year}-08-31"}


def migrate(cur, today):
    """v18, once: move current and future cycles to the new schedule.

    Only cycles that still have the earlier standard dates are changed. Dates an administrator edited, and
    cycles that are over, stay as they are. Applications keep the cycle they were submitted in.
    """
    key = "v18_cycle_schedule"
    if cur.execute("SELECT 1 FROM app_settings WHERE key=?", (key,)).fetchone():
        return
    moved, kept = [], []
    columns = ("opens_on", "closes_on", "disbursement_from", "disbursement_to", "admission_letters_from", "admission_letters_to")
    for row in cur.execute("SELECT id, code, cycle_type, year, " + ", ".join(columns) + " FROM application_cycles").fetchall():
        cycle_id, code, cycle_type, year = row[0], row[1], row[2], row[3]
        new = default_dates(cycle_type, year)
        if _d(new["closes_on"]) < today:
            continue
        if dict(zip(columns, row[4:])) != _v6_dates(cycle_type, year):
            kept.append(code)
            continue
        cur.execute("UPDATE application_cycles SET " + ", ".join(f"{c}=?" for c in columns) +
                    ", notes='Standard schedule since December 2026.', updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    [new[c] for c in columns] + [cycle_id])
        cur.execute("INSERT INTO application_cycle_history(cycle_id, action, details) VALUES(?, 'dates_updated', ?)",
                    (cycle_id, "New standard schedule (v18): " + json.dumps(new)))
        moved.append(code)
    cur.execute("INSERT INTO app_settings(key, value) VALUES(?, ?)", (key, json.dumps({"moved": moved, "kept": kept})))


def default_name(cycle_type, year):
    year = int(year)
    return f"First Cycle {year - 1}–{year}" if cycle_type == "January" else f"Second Cycle {year}"


def default_code(cycle_type, year):
    return f"{int(year)}-{'JAN' if cycle_type == 'January' else 'JUN'}"


def cycles_to_ensure(today):
    """(cycle_type, year) pairs of the standard cycles that are current or upcoming today.

    Only cycles that have not yet closed are created, so no past cycle is ever invented, and
    there are never more than two cycles per year.
    """
    wanted = []
    for year in (today.year, today.year + 1, today.year + 2):
        for cycle_type in CYCLE_TYPES:
            if _d(default_dates(cycle_type, year)["closes_on"]) >= today:
                wanted.append((cycle_type, year))
    return wanted[:2]


def validate_cycle(cycle_type, year, opens_on, closes_on, disbursement_from, disbursement_to,
                   letters_from=None, letters_to=None):
    """Return a list of errors for an administrator's cycle settings."""
    if cycle_type not in CYCLE_TYPES:
        return ["Choose the first or second cycle."]
    try:
        year = int(year)
        if not 2020 <= year <= 2100:
            raise ValueError
    except (TypeError, ValueError):
        return ["Enter a valid cycle year."]
    errors = []
    values = {"opening": opens_on, "closing": closes_on, "disbursement start": disbursement_from,
              "disbursement end": disbursement_to, "admission-letter start": letters_from,
              "admission-letter end": letters_to}
    parsed = {}
    for label, raw in values.items():
        parsed[label] = _d(raw)
        if raw and parsed[label] is None:
            errors.append(f"Enter a valid {label} date.")
    if not parsed["opening"] or not parsed["closing"]:
        errors.append("Enter both the opening and the closing date of the application period.")
    o, c = parsed["opening"], parsed["closing"]
    if o and c and c < o:
        errors.append("The closing date cannot be before the opening date.")
    for start, end in (("disbursement start", "disbursement end"), ("admission-letter start", "admission-letter end")):
        if parsed[start] and parsed[end] and parsed[end] < parsed[start]:
            errors.append(f"The {end} cannot be before the {start}.")
        if c and parsed[start] and parsed[start] <= c:
            errors.append(f"The {start} must be after applications close.")
    return errors


def is_accepting(cycle, today, component=None):
    """True when the cycle currently accepts new submissions (optionally for 'funding'/'admission')."""
    if cycle is None or not cycle["is_open"]:
        return False
    if component == "funding" and not cycle["accepts_funding"]:
        return False
    if component == "admission" and not cycle["accepts_admission"]:
        return False
    opens, closes = _d(cycle["opens_on"]), _d(cycle["closes_on"])
    if opens and today < opens:
        return False
    if closes and today > closes:
        return False
    return True


def active_cycle(cycles, today, component=None):
    """The accepting cycle that closes soonest (cycles without a closing date sort last)."""
    accepting = [c for c in cycles if is_accepting(c, today, component)]
    accepting.sort(key=lambda c: (_d(c["closes_on"]) or date.max, c["id"]))
    return accepting[0] if accepting else None


def next_cycle(cycles, today):
    upcoming = [c for c in cycles if c["is_open"] and _d(c["opens_on"]) and _d(c["opens_on"]) > today]
    upcoming.sort(key=lambda c: _d(c["opens_on"]))
    return upcoming[0] if upcoming else None


def upcoming_cycles(cycles, today, limit=2):
    """Cycles that are open now or still to come, in date order (for public tables)."""
    rows = [c for c in cycles if c["is_open"] and (not c["closes_on"] or _d(c["closes_on"]) >= today)]
    rows.sort(key=lambda c: (_d(c["opens_on"]) or date.max, c["id"]))
    return rows[:limit]


def fmt(value):
    d = _d(value)
    return f"{d.day} {d.strftime('%B %Y')}" if d else None


def _is_month_start(d):
    return d.day == 1


def _is_month_end(d):
    return d.day == calendar.monthrange(d.year, d.month)[1]


def period_label(start, end):
    """'January–March 2027' for whole months, otherwise '1 July 2027 – 15 August 2027'."""
    s, e = _d(start), _d(end)
    if not s and not e:
        return "to be announced"
    if s and not e:
        return f"from {fmt(start)}"
    if e and not s:
        return f"until {fmt(end)}"
    if _is_month_start(s) and _is_month_end(e):
        if (s.year, s.month) == (e.year, e.month):
            return s.strftime("%B %Y")
        if s.year == e.year:
            return f"{s.strftime('%B')}–{e.strftime('%B %Y')}"
        return f"{s.strftime('%B %Y')}–{e.strftime('%B %Y')}"
    return f"{fmt(start)} – {fmt(end)}"


def application_label(cycle):
    return period_label(cycle["opens_on"], cycle["closes_on"]) if cycle else "to be announced"


def disbursement_label(cycle):
    return period_label(cycle["disbursement_from"], cycle["disbursement_to"]) if cycle else "to be announced"


def letters_label(cycle):
    if cycle is None or "admission_letters_from" not in cycle.keys():
        return "to be announced"
    return period_label(cycle["admission_letters_from"], cycle["admission_letters_to"])


def type_label(cycle):
    return TYPE_LABELS.get(cycle["cycle_type"], cycle["cycle_type"]) if cycle else ""


def year_view(cycles):
    """Months and spans of the yearly calendar for the next two cycles, from the dates administrators set."""
    rows = [c for c in cycles[:2] if _d(c["opens_on"]) and _d(c["closes_on"])]
    if not rows:
        return None
    month = lambda d: d.year * 12 + d.month - 1
    ends = [_d(c[k]) for c in rows for k in ("closes_on", "disbursement_to") if _d(c[k])]
    first = min(month(_d(c["opens_on"])) for c in rows)
    total = min(18, max(12, max(month(d) for d in ends) - first + 1))
    spans = []
    for c in rows:
        for kind, a, b in (("apply", "opens_on", "closes_on"), ("pay", "disbursement_from", "disbursement_to")):
            start, end = _d(c[a]), _d(c[b])
            if start and end and month(start) - first < total:
                begin = month(start) - first
                spans.append({"kind": kind, "start": begin + 1, "length": min(month(end) - first, total - 1) - begin + 1, "label": period_label(c[a], c[b])})
    return {"months": [calendar.month_abbr[(first + i) % 12 + 1] for i in range(total)], "spans": spans}
