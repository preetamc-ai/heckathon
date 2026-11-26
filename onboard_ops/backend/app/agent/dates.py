"""Small, dependency-free natural date parsing used as a safety net.

The LLM is asked to output ISO dates, but small local models sometimes return
"tomorrow" or "next monday"; these helpers turn such values into real dates.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def today() -> date:
    return date.today()


def parse_date(value: object, ref: date | None = None) -> date:
    ref = ref or today()
    if isinstance(value, date):
        return value
    text = str(value).strip().lower().replace(",", " ")
    if not text:
        raise ValueError("empty date")
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        pass
    if text in ("today", "now"):
        return ref
    if text == "tomorrow":
        return ref + timedelta(days=1)
    if text in ("day after tomorrow", "day after"):
        return ref + timedelta(days=2)
    if text == "yesterday":
        return ref - timedelta(days=1)
    m = re.match(r"^(next|this|coming)?\s*(monday|tuesday|wednesday|thursday|friday|saturday|sunday)$", text)
    if m:
        target = WEEKDAYS.index(m.group(2))
        delta = (target - ref.weekday()) % 7
        if m.group(1) == "next" or delta == 0:
            delta = delta or 7
        return ref + timedelta(days=delta)
    m = re.match(r"^(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3})[a-z]*\s*(\d{4})?$", text) or \
        re.match(r"^([a-z]{3})[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?\s*(\d{4})?$", text)
    if m:
        a, b, year = m.groups()
        day_s, mon_s = (a, b) if a.isdigit() else (b, a)
        if mon_s[:3] in MONTHS:
            yr = int(year) if year else ref.year
            parsed = date(yr, MONTHS[mon_s[:3]], int(day_s))
            if not year and parsed < ref - timedelta(days=60):
                parsed = parsed.replace(year=yr + 1)
            return parsed
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"Unrecognised date '{value}'. Use YYYY-MM-DD.")


def parse_month(value: object, ref: date | None = None) -> str:
    ref = ref or today()
    text = str(value).strip().lower()
    if re.match(r"^\d{4}-\d{2}$", text):
        return text
    if text in ("last month", "previous month"):
        prev = ref.replace(day=1) - timedelta(days=1)
        return prev.strftime("%Y-%m")
    if text in ("this month", "current month"):
        return ref.strftime("%Y-%m")
    m = re.match(r"^([a-z]{3})[a-z]*\s*(\d{4})?$", text)
    if m and m.group(1) in MONTHS:
        yr = int(m.group(2)) if m.group(2) else ref.year
        if not m.group(2) and MONTHS[m.group(1)] > ref.month:
            yr -= 1
        return f"{yr}-{MONTHS[m.group(1)]:02d}"
    try:
        return parse_date(text, ref).strftime("%Y-%m")
    except ValueError:
        raise ValueError(f"Unrecognised month '{value}'. Use YYYY-MM.")


def monday_of(day: date) -> date:
    return day - timedelta(days=day.weekday())
