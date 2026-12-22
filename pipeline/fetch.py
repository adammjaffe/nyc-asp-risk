"""Download the raw NYC Open Data inputs for the ASP risk model.

Usage:  python pipeline/fetch.py [--data DIR] [--refresh]

Pulls, via the Socrata SODA API (set SOCRATA_APP_TOKEN to avoid throttling):
  centerline.csv   street centerline segments with house ranges + geometry (inkn-q76z)
  signs.csv        current "SANITATION BROOM SYMBOL" parking signs (nfid-uabd; some are typed BRROM)
  tickets_FY*.csv  violation code 21 (street cleaning) tickets, one file per fiscal year,
                   with the issuing agency and agent / unit ids used to rebuild patrols
  other_FY*.npz    NYPD and DSNY officers' tickets for every other violation, which show where an
                   officer was between street cleaning tickets (about 13M rows, so only the fields
                   routes.py needs are kept, as numbers)
  sweeps.csv       DSNY mechanical broom visits: distinct visit days per segment and weekday (c23c-uwsm)
  fines.csv        street cleaning fine and late-penalty amounts, last and current calendar year (nc67-uf89)
  sweep_times.csv  broom visits per segment, weekday and 15-minute slot of the day
  sweeps_daily.csv citywide broom visits per day (used to spot days the brooms didn't run)

Files are cached; only the current (still growing) fiscal year is re-downloaded
unless --refresh is given.
"""
import argparse
import datetime as dt
import io
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import requests

BASE = "https://data.cityofnewyork.us/resource"
PAGE = 500_000

# Fiscal year -> Parking Violations Issued dataset id. New years are found in the catalog by name.
TICKET_DATASETS = {
    2025: "m5vz-tzqv",
    2026: "9mwx-gamw",
    2027: "pvqr-7yc4",
}
YEARS_OF_HISTORY = 3

TICKET_COLS = ("summons_number,issue_date,violation_time,violation_county,"
               "violation_precinct,street_code1,house_number,street_name,"
               "issuing_agency,issuer_code,issuer_command,issuer_squad,front_opposite,"
               "days_parking_in_effect,from_hours_in_effect,to_hours_in_effect")
CENTERLINE_COLS = ("the_geom,physicalid,b5sc,full_street_name,boroughcode,"
                   "l_low_hn,l_high_hn,r_low_hn,r_high_hn,"
                   "l_blockfaceid,r_blockfaceid,lsubsect,rsubsect,trafdir")
SIGN_COLS = ("order_number,borough,on_street,from_street,to_street,side_of_street,"
             "sign_code,sign_description,sign_x_coord,sign_y_coord")


def check_token(session):
    """Say whether SOCRATA_APP_TOKEN is set and accepted; drop it if the portal rejects it."""
    token = os.environ.get("SOCRATA_APP_TOKEN")
    if not token:
        print("app token: not set (using shared anonymous rate limit)")
        return
    r = session.get(f"{BASE}/inkn-q76z.json", params={"$limit": 1}, headers={"X-App-Token": token}, timeout=60)
    if r.ok:
        print("app token: set and accepted")
    else:
        print(f"app token: set but REJECTED (HTTP {r.status_code}); continuing without it")
        os.environ.pop("SOCRATA_APP_TOKEN", None)


def soql_csv(dataset, query, session):
    """Run a SoQL query, paging with LIMIT/OFFSET, and return one DataFrame."""
    headers = {}
    token = os.environ.get("SOCRATA_APP_TOKEN")
    if token:
        headers["X-App-Token"] = token
    frames, offset = [], 0
    while True:
        q = f"{query} LIMIT {PAGE} OFFSET {offset}"
        for attempt in range(5):
            try:
                r = session.get(f"{BASE}/{dataset}.csv", params={"$query": q},
                                headers=headers, timeout=600)
                r.raise_for_status()
                break
            except requests.RequestException as e:
                wait = 10 * (attempt + 1)
                print(f"  retry {attempt + 1} after error: {e}; sleeping {wait}s", file=sys.stderr)
                time.sleep(wait)
        else:
            raise RuntimeError(f"giving up on {dataset} offset {offset}")
        df = pd.read_csv(io.StringIO(r.text), dtype=str)
        frames.append(df)
        print(f"  {dataset}: {offset + len(df):,} rows", flush=True)
        if len(df) < PAGE:
            break
        offset += PAGE
    return pd.concat(frames, ignore_index=True)


def ticket_dataset(fy, session):
    """Dataset id for a fiscal year: known table first, then the Open Data catalog."""
    if fy in TICKET_DATASETS:
        return TICKET_DATASETS[fy]
    name = f"Parking Violations Issued - Fiscal Year {fy}"
    r = session.get("https://data.cityofnewyork.us/api/catalog/v1",
                    params={"domains": "data.cityofnewyork.us", "names": name}, timeout=60)
    r.raise_for_status()
    for res in r.json().get("results", []):
        if res["resource"]["name"].strip() == name:
            return res["resource"]["id"]
    return None


def ticket_select(cols, dataset, session):
    """Column list for a ticket table. front_opposite says whether the car stood in front of the house
    number on the ticket (F) or across the street from it (O); its real name differs between years."""
    r = session.get(f"https://data.cityofnewyork.us/api/views/{dataset}/columns.json", timeout=60)
    r.raise_for_status()
    name = next(c["fieldName"] for c in r.json() if c["fieldName"].startswith("violation_in_front_of_or"))
    return cols.replace("front_opposite", f"{name} AS front_opposite")


def fetch_tickets(dataset, fy, session):
    """Code-21 tickets for one fiscal year, pulled month by month (fast: no server-side sort)."""
    frames = []
    cols = ticket_select(TICKET_COLS, dataset, session)
    for i in range(12):
        y, m = (fy - 1, 7 + i) if i < 6 else (fy, i - 5)
        start = dt.date(y, m, 1)
        if start > dt.date.today():
            break
        nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
        q = (f"SELECT {cols} WHERE violation_code=21 AND issue_date >= '{start}T00:00:00' "
             f"AND issue_date < '{nxt}T00:00:00'")
        df = soql_csv(dataset, q, session)
        frames.append(df)
    return pd.concat(frames, ignore_index=True)


OTHER_COLS = ("summons_number,issue_date,violation_time,violation_precinct,violation_county,"
              "street_code1,house_number,issuing_agency,issuer_code,issuer_command,front_opposite")
# Cleaning windows run from midnight to mid-afternoon, so later tickets can't place an officer in one.
OTHER_HOURS = ("(violation_time like '%A' OR violation_time like '12%P' OR violation_time like '01%P' "
               "OR violation_time like '02%P')")


def fetch_other_tickets(dataset, fy, session, path):
    """NYPD (T) and DSNY (S) tickets for every violation except street cleaning, as compact arrays."""
    from build import ticket_fields
    cols = ticket_select(OTHER_COLS, dataset, session)

    def half_month(j):      # half months stay under one page, so no unsorted paging
        i, second = divmod(j, 2)
        y, m = (fy - 1, 7 + i) if i < 6 else (fy, i - 5)
        start = dt.date(y, m, 16 if second else 1)
        if start > dt.date.today():
            return None
        nxt = dt.date(y + (m == 12), m % 12 + 1, 1) if second else dt.date(y, m, 16)
        df = soql_csv(dataset, f"SELECT {cols} WHERE issuing_agency in ('T','S') AND violation_code!=21 "
                               f"AND {OTHER_HOURS} AND issue_date >= '{start}T00:00:00' "
                               f"AND issue_date < '{nxt}T00:00:00'", session)
        df = ticket_fields(df).dropna(subset=["hn", "date", "minute"])
        num = lambda c: pd.to_numeric(c, errors="coerce").fillna(0).astype(np.int64)
        return pd.DataFrame(dict(
            summons=num(df.summons_number), date=df.date.values.astype("datetime64[D]").astype(np.int32),
            minute=df.minute.astype(np.int16), b5sc=num(df.b5sc).astype(np.int32),
            hn=df.hn.astype(np.int64), precinct=df.precinct.fillna(0).astype(np.int16),
            nypd=(df.issuing_agency == "T"), opposite=df.opposite, code=num(df.issuer_code),
            command=df.issuer_command.fillna("").str.strip()))

    with ThreadPoolExecutor(3) as ex:
        d = pd.concat([x for x in ex.map(half_month, range(24)) if x is not None], ignore_index=True)
    d = d.drop_duplicates("summons")
    cmd, names = pd.factorize(d.pop("command"))
    tmp = path + ".tmp.npz"
    np.savez_compressed(tmp, command=cmd.astype(np.int32), command_names=np.array(names, dtype=str),
                        **{c: d[c].values for c in d.columns})
    os.replace(tmp, path)
    print(f"  FY{fy}: {len(d):,} other tickets with a time and house number")


def save(df, path):
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)


def has_columns(path, cols):
    """True if a cached CSV or npz already has every column in a comma-separated list."""
    if path.endswith(".npz"):
        return set(cols.split(",")) <= set(np.load(path).files)
    with open(path) as f:
        header = f.readline().strip().replace('"', "").split(",")
    return set(cols.split(",")) <= set(header)


def current_fiscal_year(today=None):
    today = today or dt.date.today()
    return today.year + 1 if today.month >= 7 else today.year


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/raw")
    ap.add_argument("--refresh", action="store_true", help="re-download everything")
    args, _ = ap.parse_known_args()  # tolerate IDE-injected argv
    os.makedirs(args.data, exist_ok=True)
    s = requests.Session()
    check_token(s)
    fy_now = current_fiscal_year()

    def need(name, always=False, cols=None):
        p = os.path.join(args.data, name)
        stale = cols is not None and os.path.exists(p) and not has_columns(p, cols)
        return p, (args.refresh or always or stale or not os.path.exists(p))

    p, go = need("centerline.csv")
    if go:
        print("centerline")
        save(soql_csv("inkn-q76z",
                      f"SELECT {CENTERLINE_COLS} WHERE rw_type='1' AND status='2' ORDER BY physicalid", s), p)

    p, go = need("signs.csv", always=True)
    if go:
        print("signs")
        save(soql_csv("nfid-uabd",
                      f"SELECT {SIGN_COLS} WHERE record_type='Current' "
                      f"AND (sign_description like '%BROOM%' OR sign_description like '%BRROM%') ORDER BY order_number, sign_code", s), p)

    for fy in range(fy_now - YEARS_OF_HISTORY + 1, fy_now + 1):
        p, go = need(f"tickets_FY{fy}.csv", always=(fy >= fy_now), cols=TICKET_COLS)
        if go:
            ds = ticket_dataset(fy, s)
            if not ds:
                print(f"tickets FY{fy}: dataset not published yet, skipping")
                continue
            print(f"tickets FY{fy} ({ds})")
            save(fetch_tickets(ds, fy, s), p)
        p, go = need(f"other_FY{fy}.npz", always=(fy >= fy_now), cols="opposite")
        if go:
            ds = ticket_dataset(fy, s)
            if ds:
                print(f"other tickets FY{fy} ({ds})")
                fetch_other_tickets(ds, fy, s, p)
    # record which dataset holds each fiscal year (the website links to them for spot checks)
    ids = {}
    for fy in range(fy_now - YEARS_OF_HISTORY + 1, fy_now + 1):
        try:
            ids[str(fy)] = ticket_dataset(fy, s)
        except requests.RequestException:
            ids[str(fy)] = TICKET_DATASETS.get(fy)
    with open(os.path.join(args.data, "ticket_datasets.json"), "w") as f:
        json.dump({k: v for k, v in ids.items() if v}, f)
    # drop fiscal years that have aged out of the window
    for f in os.listdir(args.data):
        m = re.fullmatch(r"(?:tickets|other)_FY(\d{4})\.(?:csv|npz)", f)
        if m and int(m.group(1)) <= fy_now - YEARS_OF_HISTORY:
            os.remove(os.path.join(args.data, f))

    p, go = need("sweeps.csv", always=True)
    if go:
        print("broom visits")
        save(soql_csv("c23c-uwsm",
                      "SELECT physical_id, date_extract_dow(date_visited) AS dow, "
                      "count(distinct date_trunc_ymd(date_visited)) AS visits, max(date_visited) AS last_visit "
                      "WHERE date_visited IS NOT NULL GROUP BY physical_id, dow ORDER BY physical_id, dow", s), p)
        save(soql_csv("c23c-uwsm",
                      "SELECT physical_id, date_extract_dow(date_visited) AS dow, date_extract_hh(date_visited) AS h, "
                      "floor(date_extract_mm(date_visited) / 15) AS q, count(*) AS n "
                      "WHERE date_visited >= '2024-09-26' "
                      "GROUP BY physical_id, dow, h, q ORDER BY physical_id, dow, h, q", s),
             os.path.join(args.data, "sweep_times.csv"))
        save(soql_csv("c23c-uwsm",
                      "SELECT date_trunc_ymd(date_visited) AS day, count(*) AS visits "
                      "WHERE date_visited IS NOT NULL GROUP BY day ORDER BY day", s),
             os.path.join(args.data, "sweeps_daily.csv"))
    p, go = need("fines.csv", always=True)
    if go:
        print("fines")
        last_year = dt.date.today().year - (1 if dt.date.today().month > 1 else 2)
        frames = []
        for y in (last_year, last_year + 1):
            df = soql_csv("nc67-uf89",
                          "SELECT fine_amount, penalty_amount, count(*) AS n "
                          "WHERE violation='NO PARKING-STREET CLEANING' "
                          f"AND issue_date like '%/{y}' GROUP BY fine_amount, penalty_amount", s)
            df["year"] = y
            frames.append(df)
        save(pd.concat(frames, ignore_index=True), p)
    print("done")


if __name__ == "__main__":
    main()
