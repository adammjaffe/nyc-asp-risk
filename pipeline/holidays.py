"""Download DOT's official ASP suspension calendars and save them as JSON.

Usage:  python pipeline/holidays.py [--out pipeline/asp_suspensions.json]

Reads https://www.nyc.gov/html/dot/downloads/pdf/asp-calendar-YYYY.pdf for this year and next
(needs `pdftotext`, from poppler-utils). Years that can't be fetched keep their existing entries,
so a failed download never empties the calendar. Snow and emergency suspensions are announced
day-of and aren't in these calendars.
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import tempfile

import requests

URL = "https://www.nyc.gov/html/dot/downloads/pdf/asp-calendar-{year}.pdf"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130 Safari/537.36"
MONTHS = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9,
          "oct": 10, "nov": 11, "dec": 12}
MON = r"(Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|Oct|Nov|Dec)\.?"
# "Name   Mar 9-10, Tue-Wed"  /  "Name   Sept 30-Oct 1, Wed-Thurs"  /  "Name   Jan 1, Fri"
LINE = re.compile(r"^\s*(?P<name>\S.*?)?\s{2,}" + MON.replace("(", "(?P<m1>", 1) + r"\s+(?P<d1>\d{1,2})"
                  r"(?:\s*-\s*(?:" + MON.replace("(", "(?P<m2>", 1) + r"\s+)?(?P<d2>\d{1,2}))?\s*,")


def parse(text, year):
    out, last_name = [], None
    for raw in text.splitlines():
        line = raw[:75]                      # left column only; the right column is prose
        m = LINE.match(line)
        if not m:
            if line.strip() and not re.search(r"\d|Alternate Side|Calendar|Information|^\s*ASP\s*$", line):
                last_name = line.strip()
            continue
        name = (m.group("name") or last_name or "Holiday").strip()
        m1 = MONTHS[m.group("m1")[:3].lower()]
        d1 = int(m.group("d1"))
        m2 = MONTHS[m.group("m2")[:3].lower()] if m.group("m2") else m1
        d2 = int(m.group("d2")) if m.group("d2") else d1
        day, end = dt.date(year, m1, d1), dt.date(year, m2, d2)
        while day <= end:
            out.append((day.isoformat(), name.rstrip("*").strip()))
            day += dt.timedelta(days=1)
        last_name = None
    return out


def fetch_year(year):
    r = requests.get(URL.format(year=year), headers={"User-Agent": UA}, timeout=60)
    if r.status_code != 200 or not r.content.startswith(b"%PDF"):
        raise RuntimeError(f"HTTP {r.status_code}")
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(r.content)
        path = f.name
    try:
        text = subprocess.run(["pdftotext", "-layout", path, "-"], capture_output=True, text=True, check=True).stdout
    finally:
        os.remove(path)
    days = parse(text, year)
    if len(days) < 20:
        raise RuntimeError(f"only parsed {len(days)} days; layout may have changed")
    return days


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "asp_suspensions.json"))
    args, _ = ap.parse_known_args()
    cal = {}
    if os.path.exists(args.out):
        cal = json.load(open(args.out))
    this = dt.date.today().year
    for year in (this, this + 1):
        try:
            days = fetch_year(year)
        except Exception as e:  # keep what we had
            print(f"{year}: not updated ({e})")
            continue
        cal = {d: n for d, n in cal.items() if not d.startswith(str(year))}
        for d, n in days:
            cal[d] = f"{cal[d]} / {n}" if d in cal and n not in cal[d] else n
        print(f"{year}: {len(days)} suspension days")
    cal = dict(sorted((d, n) for d, n in cal.items() if d >= f"{this - 1}-01-01"))
    with open(args.out, "w") as f:
        json.dump(cal, f, indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
