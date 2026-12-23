"""Build block-face schedules, enforcement estimates and the website's data files.

Usage:  python pipeline/build.py [--data data/raw] [--out site/data]

Steps
  1. Block faces from the street centerline (one per side of each block).
  2. ASP schedule per block face from DOT "broom" parking signs (nearest segment + side), or
     from cross streets or tickets where that isn't possible (schedules.py).
  3. Street-cleaning tickets (code 21) matched to block faces by street code + house number.
  4. Citywide ASP suspension days inferred from days with almost no code-21 tickets.
  5. Per block face: cleaning windows, and which of them had a ticket.
  6. Officers' routes rebuilt from all their tickets (routes.py) give the share of windows an officer
     comes, ticket or not. That share is the risk shown: we assume an officer who comes tickets every
     car breaking the rule. Block faces with 5 or fewer ticketed windows borrow a group estimate.
  7. Website JSON split into ~1 km tiles.
"""
import argparse
import faulthandler
import glob
import json
import math
import os
import re
from collections import Counter

import numpy as np
import pandas as pd
import patrols
import routes
import schedules
from pyproj import Transformer
from scipy.spatial import cKDTree
from shapely import STRtree, wkt
from shapely.geometry import LineString, Point
import warnings
from shapely.ops import linemerge, transform
warnings.filterwarnings("ignore", category=DeprecationWarning)

DATA_DIR = "data/raw"
OFF_BINS = list(range(-30, 181, 15))  # minutes relative to the window start, for timing histograms
TILE = 0.01                # tile size in degrees
SIGN_SNAP_FT = 60

DAYS = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]
DAY_ABBR = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

to_ft = Transformer.from_crs("EPSG:4326", "EPSG:2263", always_xy=True).transform
to_ll = Transformer.from_crs("EPSG:2263", "EPSG:4326", always_xy=True).transform

# ---------------------------------------------------------------- helpers

PRECINCT_BORO = [(1, 34, 1), (40, 52, 2), (60, 94, 3), (100, 115, 4), (120, 123, 5)]
COUNTY_BORO = {"NY": 1, "MN": 1, "MAN": 1, "NEW Y": 1, "NEWY": 1,
               "BX": 2, "BRONX": 2, "K": 3, "BK": 3, "KINGS": 3, "BROOK": 3,
               "Q": 4, "QN": 4, "QNS": 4, "QUEEN": 4, "R": 5, "ST": 5, "RICH": 5, "SI": 5}


def borough_of(precinct, county):
    try:
        p = int(precinct)
        for lo, hi, b in PRECINCT_BORO:
            if lo <= p <= hi:
                return b
    except (TypeError, ValueError):
        pass
    return COUNTY_BORO.get(str(county).upper().strip(), 0)


def house_num(s):
    """'368' -> 368, '118-20' -> 118020 (Queens), '91-001' -> 91001. None if unparseable."""
    if not isinstance(s, str):
        return None
    s = s.strip().upper()
    m = re.fullmatch(r"(\d+)\s*-\s*(\d+)[A-Z]?", s)
    if m:
        return int(m.group(1)) * 1000 + int(m.group(2))
    m = re.fullmatch(r"(\d+)[A-Z]?(?: ?1/2)?", s)
    return int(m.group(1)) if m else None


def clock(t):
    """Sign time token -> minutes after midnight."""
    t = t.strip()
    if t == "NOON":
        return 720
    if t == "MIDNIGHT":
        return 0
    m = re.fullmatch(r"(\d{1,2})(?::(\d\d))?(AM|PM)", t)
    if not m:
        return None
    h, mi = int(m.group(1)) % 12, int(m.group(2) or 0)
    return (h + (12 if m.group(3) == "PM" else 0)) * 60 + mi


TIME_RE = re.compile(r"((?:\d{1,2}(?::\d\d)?(?:AM|PM))|NOON|MIDNIGHT)\s*-\s*"
                     r"((?:\d{1,2}(?::\d\d)?(?:AM|PM))|NOON|MIDNIGHT)")


def plain_sign(d):
    """Rewrite older sign wording ('8:30-10AM TUES & FRI', '11AM TO 1PM', '10A M-11AM') the current way."""
    d = re.sub(r"\bTO\s*-?\s*(?=\d|NOON|MIDNIGHT)", "-", d)
    d = re.sub(r"(\d) ?([AP]) ?M\b", r"\1\2M", d)
    d = re.sub(r"(?<![\d:])(\d{1,2}(?::\d\d)?)\s*-\s*(\d{1,2}(?::\d\d)?)([AP]M)", r"\1\3-\2\3", d)
    for short, day in (("MON", 0), ("TUES?", 1), ("WED", 2), ("THURS?", 3), ("FRI", 4), ("SAT", 5)):
        d = re.sub(rf"\b{short}\b", DAYS[day], d)
    return d


def parse_sign(desc):
    """Return (days tuple of 0-6, start_min, end_min) or None."""
    return _parse_sign(desc) or _parse_sign(plain_sign(re.sub(r"\(.*?\)|W/", " ", desc.upper())))


def _parse_sign(desc):
    d = desc.upper()
    d = re.sub(r"\(SUPERSEDES.*", "", d)
    d = re.sub(r"\(.*?\)|W/", " ", d)
    tm = TIME_RE.search(d)
    if not tm:
        return None
    start, end = clock(tm.group(1)), clock(tm.group(2))
    if start is None or end is None:
        return None
    if "EXCEPT SUNDAY" in d:
        days = (0, 1, 2, 3, 4, 5)
    else:
        rng = re.search(r"(MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY)\s*-\s*"
                        r"(MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY)", d)
        if rng:
            a, b = DAYS.index(rng.group(1)), DAYS.index(rng.group(2))
            days = tuple(range(a, b + 1))
        else:
            days = tuple(i for i, n in enumerate(DAYS) if re.search(r"\b" + n + r"\b", d))
    if not days:
        return None
    return days, start, end


ABBR = {"EAST": "E", "WEST": "W", "NORTH": "N", "SOUTH": "S", "STREET": "ST", "AVENUE": "AVE",
        "PLACE": "PL", "ROAD": "RD", "BOULEVARD": "BLVD", "DRIVE": "DR", "PARKWAY": "PKWY",
        "LANE": "LN", "TERRACE": "TER", "COURT": "CT", "HIGHWAY": "HWY", "SAINT": "ST",
        "EXPRESSWAY": "EXPY", "CONCOURSE": "CONC", "PLAZA": "PLZ", "AV": "AVE", "STR": "ST"}


def norm_street(s):
    if not isinstance(s, str):
        return ""
    s = re.sub(r"[^A-Z0-9 ]", " ", s.upper())
    toks = [ABBR.get(t, t) for t in s.split()]
    toks = [re.sub(r"^(\d+)(ST|ND|RD|TH)$", r"\1", t) for t in toks]
    return " ".join(toks)


def fmt_time(m):
    h, mi = divmod(int(m) % 1440, 60)
    suf = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    if mi == 0 and h == 12:
        return "Noon"
    if mi == 0 and h == 0:
        return "Midnight"
    return f"{h12}:{mi:02d} {suf}" if mi else f"{h12} {suf}"


def compass(dx, dy):
    ang = math.degrees(math.atan2(dy, dx)) % 360
    return ["east", "north", "west", "south"][int(((ang + 45) % 360) // 90)]


# ---------------------------------------------------------------- 1. block faces

def load_blockfaces(path):
    c = pd.read_csv(path, dtype=str)
    c = c.dropna(subset=["the_geom"])
    rows = []
    for r in c.itertuples(index=False):
        g = transform(to_ft, wkt.loads(r.the_geom))
        line = linemerge(g) if g.geom_type == "MultiLineString" else g
        if line.geom_type == "MultiLineString":
            line = max(line.geoms, key=lambda x: x.length)
        for side, bf, lo, hi, sub in (("L", r.l_blockfaceid, r.l_low_hn, r.l_high_hn, r.lsubsect),
                                      ("R", r.r_blockfaceid, r.r_low_hn, r.r_high_hn, r.rsubsect)):
            if not isinstance(bf, str) or bf == "0":
                continue
            rows.append(dict(bf=bf, side=side, physicalid=r.physicalid, b5sc=r.b5sc,
                             boro=int(r.boroughcode), street=r.full_street_name.strip() if isinstance(r.full_street_name, str) else "",
                             lo=house_num(lo) or None, hi=house_num(hi) or None, geom=line))
    seg = pd.DataFrame(rows)
    print(f"  {len(seg):,} segment-sides, {seg.bf.nunique():,} block faces")
    return seg


# ---------------------------------------------------------------- 2. schedules from signs

def sign_schedules(signs_path, seg):
    s = pd.read_csv(signs_path, dtype=str)
    s["rule"] = s.sign_description.map(parse_sign)
    unplaced = s[s.rule.notna() & (s.sign_x_coord.isna() | s.sign_y_coord.isna())]
    s = s.dropna(subset=["sign_x_coord", "sign_y_coord"])
    print(f"  {len(s):,} broom signs with coordinates; {s.rule.notna().mean():.1%} parsed")
    s = s[s.rule.notna()]
    lines = seg.drop_duplicates("physicalid")[["physicalid", "geom", "street"]].reset_index(drop=True)
    tree = STRtree(lines.geom.values)
    lname = lines.street.map(norm_street).values
    lr_bf = {(r.physicalid, r.side): r.bf for r in seg.itertuples()}
    out = []
    for r in s.itertuples(index=False):
        p = Point(float(r.sign_x_coord), float(r.sign_y_coord))
        idx = tree.query(p.buffer(SIGN_SNAP_FT))
        if len(idx) == 0:
            continue
        on = norm_street(r.on_street)
        cands = sorted(idx, key=lambda i: lines.geom.values[i].distance(p))
        named = [i for i in cands if lname[i] == on]
        if named:
            i = named[0]
        elif lines.geom.values[cands[0]].distance(p) < 40:
            i = cands[0]
        else:
            continue
        ln = lines.geom.values[i]
        d = ln.project(p)
        a = ln.interpolate(max(d - 1, 0))
        b = ln.interpolate(min(d + 1, ln.length))
        compass_vec = {"N": (0, 1), "S": (0, -1), "E": (1, 0), "W": (-1, 0)}.get(str(r.side_of_street).strip())
        if compass_vec:
            # the sign's recorded side of street; left normal of the segment is (-dy, dx)
            dot = -(b.y - a.y) * compass_vec[0] + (b.x - a.x) * compass_vec[1]
        else:
            dot = (b.x - a.x) * (p.y - a.y) - (b.y - a.y) * (p.x - a.x)
        side = "L" if dot > 0 else "R"
        bf = lr_bf.get((lines.physicalid.values[i], side))
        if bf:
            out.append((bf, r.rule))
    print(f"  {len(out):,} signs snapped to a block face")
    placed = {bf for bf, _ in out}
    extra = [x for x in schedules.signs_by_cross_street(unplaced, seg) if x[0] not in placed]
    print(f"  {len({bf for bf, _ in extra}):,} more block faces from {len(unplaced):,} signs without coordinates")
    sched = {}
    for bf, rules in pd.DataFrame(out + extra, columns=["bf", "rule"]).groupby("bf").rule:
        cnt = Counter(rules)
        (rule, n), total = cnt.most_common(1)[0], sum(cnt.values())
        sched[bf] = dict(days=list(rule[0]), start=rule[1], end=rule[2], signs=total,
                         mixed=len(cnt) > 1 and n / total < 0.8, src="signs" if bf in placed else "cross streets")
    print(f"  {len(sched):,} block faces with a sign schedule")
    return sched


# ---------------------------------------------------------------- 3. tickets

def ticket_fields(t):
    """Add parsed date, minute of day, borough, precinct, house number and street code."""
    t["date"] = pd.to_datetime(t.issue_date.str[:10], errors="coerce")
    tm = t.violation_time.str.extract(r"^(\d\d)(\d\d)([AP])")
    h = pd.to_numeric(tm[0], errors="coerce") % 12 + np.where(tm[2] == "P", 12, 0)
    t["minute"] = h * 60 + pd.to_numeric(tm[1], errors="coerce")
    t["boro"] = [borough_of(p, c) for p, c in zip(t.violation_precinct, t.violation_county)]
    t["precinct"] = pd.to_numeric(t.violation_precinct, errors="coerce")
    t["hn"] = t.house_number.map(house_num)
    t["b5sc"] = t.boro.astype(str) + t.street_code1.fillna("0").str.zfill(5)
    t["opposite"] = t.front_opposite == "O"       # the car was across the street from the house number
    return t


def load_tickets(paths):
    frames = [pd.read_csv(p, dtype=str) for p in sorted(paths)]
    t = ticket_fields(pd.concat(frames, ignore_index=True).drop_duplicates("summons_number"))
    print(f"  {len(t):,} code-21 tickets loaded")
    return t


def across_street(seg):
    """The block side across the street, per segment and side."""
    both = seg.pivot_table(index="physicalid", columns="side", values="bf", aggfunc="first").dropna()
    return pd.concat([pd.DataFrame(dict(physicalid=both.index, side="L", across=both.R.values)),
                      pd.DataFrame(dict(physicalid=both.index, side="R", across=both.L.values))])


def match_tickets(t, seg):
    sides = seg.dropna(subset=["lo", "hi"]).copy()
    sides["lo"] = sides.lo.astype(np.int64)
    sides["hi"] = sides.hi.astype(np.int64)
    sides["par"] = sides.lo % 2
    # for tickets written "opposite" a house number
    sides = sides.merge(across_street(seg), on=["physicalid", "side"], how="left")
    sides = sides[["b5sc", "par", "lo", "hi", "bf", "across"]].sort_values("lo")
    tt = t.dropna(subset=["hn", "date"]).copy()
    tt["hn"] = tt.hn.astype(np.int64)
    tt["par"] = tt.hn % 2
    tt = tt.sort_values("hn")
    m = pd.merge_asof(tt, sides, left_on="hn", right_on="lo", by=["b5sc", "par"], direction="backward")
    m = m[m.bf.notna() & (m.hn <= m.hi)]
    m["bf"] = m.bf.where(~m.opposite, m.across)
    m = m[m.bf.notna()]
    print(f"  matched {len(m):,} of {len(t):,} tickets ({len(m) / len(t):.1%}) to a block face")
    return m.drop(columns=["lo", "hi", "par", "across"])


# ---------------------------------------------------------------- 4. suspension days

def suspension_days(t):
    daily = t.groupby("date").size()
    daily = daily[(daily.index >= "2024-07-01") & (daily.index <= pd.Timestamp.today())]
    idx = pd.date_range(daily.index.min(), daily.index.max())
    daily = daily.reindex(idx, fill_value=0)
    dow = daily.index.dayofweek
    # typical count for that weekday over the whole period. Not a rolling window: a long run of snow
    # suspensions drags a local median down until the suspended days themselves look normal.
    typ = daily.groupby(dow).transform("median")
    active = (dow < 6) & (typ > 200)
    suspended = active & (daily < 0.15 * typ)
    # last date with complete data: last day reaching half the typical volume
    good = daily[(daily >= 0.5 * typ) & active]
    end = good.index.max()
    start = daily.index.min()
    susp = sorted(d for d in daily.index[suspended] if d <= end)
    print(f"  study period {start.date()} to {end.date()}, {len(susp)} suspension days inferred")
    return start, end, set(susp), daily


# ---------------------------------------------------------------- 5. model

def model(bfs, sched, matched, start, end, susp, quiet=False):
    dates = pd.date_range(start, end)
    n_dow = Counter(d.dayofweek for d in dates if d not in susp)

    # tickets that fall in their block face's scheduled window (+-30 min)
    mt = matched[matched.date.between(start, end) & ~matched.date.isin(susp)].copy()
    mt["dow"] = mt.date.dt.dayofweek
    sc = pd.DataFrame([(bf, d, s["start"], s["end"]) for bf, s in sched.items() for d in s["days"]],
                      columns=["bf", "dow", "start", "end"])
    mt = mt.merge(sc, on=["bf", "dow"], how="inner")
    end_adj = np.where(mt.end <= mt.start, mt.end + 1440, mt.end)
    mt = mt[(mt.minute >= mt.start - 30) & (mt.minute <= end_adj + 30)]
    if not quiet:
        print(f"  {len(mt):,} matched tickets fall inside a scheduled window")

    per_day = mt.groupby(["bf", "date"]).size().rename("tix").reset_index()
    agg = per_day.groupby("bf").agg(k=("date", "nunique"), tot=("tix", "sum"))
    mt["offset"] = mt.minute - mt.start
    off = mt.groupby("bf").offset.median()
    mt["obin"] = pd.cut(mt.offset.clip(OFF_BINS[0], OFF_BINS[-1] - 1), OFF_BINS, right=False, labels=False)
    oh = mt.groupby(["bf", "obin"]).size().unstack(fill_value=0).reindex(columns=range(len(OFF_BINS) - 1), fill_value=0)
    ohist = pd.Series({bf: [int(v) for v in row] for bf, row in zip(oh.index, oh.values)}, name="ohist", dtype=object)
    prec = matched.groupby("bf").precinct.agg(lambda x: x.mode().iloc[0] if len(x.mode()) else np.nan)

    b = bfs.copy()
    b = b[b.bf.isin(sched.keys())]
    b["n"] = [sum(n_dow[d] for d in sched[x]["days"]) for x in b.bf]
    b = b.join(agg, on="bf").join(off.rename("offset"), on="bf").join(ohist, on="bf").join(prec.rename("precinct"), on="bf")
    b[["k", "tot"]] = b[["k", "tot"]].fillna(0)
    b = b[b.n > 0].reset_index(drop=True)

    # precinct for blocks with no tickets: nearest block face that has one
    has = b.precinct.notna().values
    if (~has).any() and has.any():
        tree = cKDTree(np.c_[b.cx[has], b.cy[has]])
        _, j = tree.query(np.c_[b.cx[~has], b.cy[~has]])
        b.loc[~has, "precinct"] = b.precinct[has].values[j]
    b["precinct"] = b.precinct.fillna(0).astype(int)

    if not quiet:
        print(f"  {len(b):,} block faces with a schedule; {b.k.sum() / b.n.sum():.1%} of windows ticketed")
    return b, mt


def add_risk(b, sched, seg, matched, data, start, end, susp, **kw):
    """Chance an officer comes during a cleaning window, from officers' rebuilt routes."""
    tickets = [routes.tidy(matched)]
    other = routes.load_other(data)
    if other is not None:
        other = match_tickets(other, seg)
        tickets.append(other[tickets[0].columns])
    c = routes.visits(b, sched, seg, pd.concat(tickets, ignore_index=True), start, end, susp, **kw)
    extra = None
    if isinstance(c, tuple):
        c, extra = c
    v, pooled = routes.visit_rate(c, b.precinct)
    b["passed"], b["both"], b["seen"] = c.m.values, c.h.values, c.seen.values
    b["risk"], b["risk_lo"], b["risk_hi"], b["q"], b["few"] = v.v, v.lo, v.hi, v.q, v.few
    s = c.sum()
    city = dict(ticketed=round(float(s.k / s.n), 4), seen=round(float(s.seen / s.n), 4), passed=round(float(s.m / s.n), 4),
                detected=round(float(s.h / s.k), 4), q=round(float(s.h / s.m), 4),
                visited=round(float(np.average(v.v, weights=c.n)), 4), pooled=[round(float(x), 3) for x in pooled])
    print("  windows citywide:", city)
    print(f"  median risk {b.risk.median():.0%}; {b.few.mean():.0%} of block faces use a group estimate")
    return city, c, extra


# ---------------------------------------------------------------- 6. outputs

def write_site(b, sched, sweeps, outdir, start, end, susp, stats_, upcoming=None, pids=None, timing=None):
    sweeps, win = sweeps
    pids = pids or {}
    broom_by_bf = {}
    os.makedirs(os.path.join(outdir, "tiles"), exist_ok=True)
    for f in glob.glob(os.path.join(outdir, "tiles", "*.json")):
        os.remove(f)
    tiles = {}
    for r in b.itertuples(index=False):
        g = r.geom
        try:
            off = g.offset_curve(15 if r.side == "L" else -15)
            if off.is_empty or off.geom_type != "LineString":
                off = g
        except Exception:
            off = g
        ll = transform(to_ll, off.simplify(3))
        coords = [[round(x, 5), round(y, 5)] for x, y in ll.coords]
        mid = transform(to_ll, g.interpolate(0.5, normalized=True))
        # which compass side of the street this block face is on
        a, c = g.interpolate(0.45, normalized=True), g.interpolate(0.55, normalized=True)
        dx, dy = c.x - a.x, c.y - a.y
        nx, ny = (-dy, dx) if r.side == "L" else (dy, -dx)
        s = sched[r.bf]
        sw = broom_stats(pids.get(r.bf, [r.physicalid]), s["days"], sweeps, win)
        rec = dict(
            id=r.bf, st=r.street, b=int(r.boro), side=compass(nx, ny),
            hn=[r.lo_txt, r.hi_txt] if r.lo_txt else None,
            h=[int(r.lo), int(r.hi)] if r.lo_txt else None, pid=str(r.physicalid), sc=str(r.b5sc),
            sb=[int(v) for v in g.bounds],
            g=coords,
            days=s["days"], t=[s["start"], s["end"]], mixed=bool(s["mixed"]),
            n=int(r.n), k=int(r.k), tix=int(r.tot),
            risk=round(float(r.risk), 3), lo=round(float(r.risk_lo), 3), hi=round(float(r.risk_hi), 3),
            few=int(r.few), pr=int(r.precinct),
            off=None if pd.isna(r.offset) else int(r.offset),
            oh=r.ohist if isinstance(r.ohist, list) and r.k >= 5 else None,
        )
        if r.across_lo == r.across_lo:                 # house numbers across the street, for "opposite" tickets
            rec["ho"] = [int(r.across_lo), int(r.across_hi)]
        if s["src"] != "signs":
            rec["src"] = s["src"]
        if sw:
            rec["broom"] = sw
        if r.bf in (timing or {}):
            rec["swt"] = timing[r.bf]
        broom_by_bf[r.bf] = sw
        key = f"{math.floor(mid.x / TILE)}_{math.floor(mid.y / TILE)}"
        tiles.setdefault(key, []).append(rec)
    for key, recs in tiles.items():
        with open(os.path.join(outdir, "tiles", key + ".json"), "w") as f:
            json.dump(recs, f, separators=(",", ":"))
    meta = dict(built=pd.Timestamp.today().strftime("%Y-%m-%d"), start=str(start.date()), end=str(end.date()),
                suspended=[d.strftime("%Y-%m-%d") for d in sorted(susp)], tile=TILE, tiles=sorted(tiles),
                stats=stats_,
                upcoming_suspensions=upcoming or {}, ticket_datasets=ticket_datasets(), offset_bins=OFF_BINS, broom_through=str(win['last'].date()) if win else None,
                precinct_risk={str(k): round(float(v), 3) for k, v in b.groupby("precinct").risk.median().items()})
    with open(os.path.join(outdir, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=1, ensure_ascii=False)
    print(f"  wrote {len(tiles):,} tiles to {outdir}")
    return broom_by_bf, win


def load_sweeps(data):
    """Broom-visit data -> ({physical_id: {dow: distinct days visited, last}}, window info).

    Window info = (first day, last day, set of days the brooms did not run citywide,
    counts of each weekday in the window excluding those days)."""
    path = os.path.join(data, "sweeps.csv")
    daily_path = os.path.join(data, "sweeps_daily.csv")
    if not (os.path.exists(path) and os.path.exists(daily_path)):
        return {}, None
    daily = pd.read_csv(daily_path, dtype=str)
    daily["day"] = pd.to_datetime(daily.day.str[:10])
    daily["visits"] = daily.visits.astype(int)
    first, last = daily.day.min(), daily.day.max()
    ser = daily.set_index("day").visits.reindex(pd.date_range(first, last), fill_value=0)
    dow = ser.index.dayofweek
    # The feed only logs real volume from late 2024 (a handful of visits a day before that), so start
    # counting at the first day with at least 20% of the typical weekday volume.
    first = ser.index[ser.values >= 0.2 * ser[dow < 5].median()][0]
    ser = ser[ser.index >= first]
    dow = ser.index.dayofweek
    typ = ser.groupby(dow).transform("median")      # whole period, as in suspension_days
    off = {d for d in ser.index[(dow < 5) & (typ > 500) & (ser < 0.15 * typ)]}
    for d, n in load_official_calendar().items():       # official holidays inside the window
        if first <= pd.Timestamp(d) <= last:
            off.add(pd.Timestamp(d))
    possible = Counter(d.dayofweek for d in ser.index if d not in off)
    print(f"  broom data {first.date()} to {last.date()}; {len(off)} days with no sweeping")
    s = pd.read_csv(path, dtype=str).dropna(subset=["physical_id", "dow", "visits"])
    s["visits"] = s.visits.astype(int)
    s["dow"] = s.dow.astype(int)   # 0 = Sunday in Socrata
    out = {}
    for pid, g in s.groupby("physical_id"):
        by = {(int(d) + 6) % 7: int(v) for d, v in zip(g.dow, g.visits)}  # -> 0 = Monday
        out[pid] = dict(by=by, last=g.last_visit.max()[:10])
    return out, dict(first=first, last=last, possible=possible)


def sweep_timing(data, b, sched, pids, min_own=10, donors=8, radius_ft=2600):
    """When the broom passes each block side, as a histogram over OFF_BINS (minutes from window start).

    Uses visits on the block's own segment(s) on its scheduled weekdays. Block sides with fewer than
    `min_own` logged visits borrow the pooled histogram of up to `donors` nearby block sides (within
    `radius_ft`) that have the same window start and share a cleaning weekday."""
    path = os.path.join(data, "sweep_times.csv")
    if not os.path.exists(path):
        return {}
    v = pd.read_csv(path, dtype={"physical_id": str}).dropna()
    v["dow"] = (v.dow.astype(int) + 6) % 7                 # Socrata 0 = Sunday -> 0 = Monday
    v["minute"] = v.h.astype(int) * 60 + v.q.astype(int) * 15 + 7
    by_pid = {pid: (g.dow.values, g.minute.values, g.n.values) for pid, g in v.groupby("physical_id")}
    edges = np.array(OFF_BINS)
    own, meta_ = {}, {}
    for r in b.itertuples(index=False):
        s = sched[r.bf]
        h = np.zeros(len(edges) - 1)
        for pid in pids.get(r.bf, [r.physicalid]):
            d = by_pid.get(str(pid))
            if d is None:
                continue
            dows, mins, ns = d
            ok = np.isin(dows, s["days"])
            off = (mins[ok] - s["start"] + 720) % 1440 - 720
            keep = (off >= edges[0]) & (off < edges[-1])
            h += np.histogram(off[keep], edges, weights=ns[ok][keep])[0]
        meta_[r.bf] = (r.cx, r.cy, s["start"], frozenset(s["days"]))
        if h.sum() >= min_own:
            own[r.bf] = h
    out = {bf: dict(h=[int(x) for x in h], n=int(h.sum()), est=0) for bf, h in own.items()}
    have = list(own)
    if have:
        tree = cKDTree(np.array([meta_[bf][:2] for bf in have]))
        for bf, (x, y, start, days) in meta_.items():
            if bf in own:
                continue
            idx = tree.query_ball_point([x, y], radius_ft)
            cands = sorted((np.hypot(meta_[have[i]][0] - x, meta_[have[i]][1] - y), have[i]) for i in idx
                           if meta_[have[i]][2] == start and meta_[have[i]][3] & days)[:donors]
            if len(cands) >= 3:
                h = sum(own[c] for _, c in cands)
                out[bf] = dict(h=[int(x_) for x_ in h], n=int(h.sum()), est=len(cands))
    n_est = sum(1 for o in out.values() if o["est"])
    print(f"  sweeper timing: {len(out) - n_est:,} block sides from own visits, {n_est:,} estimated from neighbors, "
          f"{len(b) - len(out):,} without")
    return out


def broom_stats(pids, days, sweeps, win):
    """Share of scheduled cleaning days on which the broom came, averaged over the block face's segments."""
    if not sweeps or not win:
        return None
    poss = sum(win["possible"][d] for d in days)
    if poss == 0:
        return None
    fr, last, seen = [], "", 0
    for pid in pids:
        sw = sweeps.get(str(pid))
        if not sw:
            continue
        v = sum(min(sw["by"].get(d, 0), win["possible"][d]) for d in days)
        fr.append(v / poss)
        seen += v
        last = max(last, sw["last"])
    if not fr:
        return dict(v=0, of=int(poss), f=0.0, since=str(win["first"].date()))
    return dict(v=int(round(seen / len(fr))), of=int(poss), f=round(float(np.mean(fr)), 3),
                since=str(win["first"].date()), last=last)


def prepare(data):
    """Steps 1-4. Returns (seg, bfs, sched, matched, tickets, start, end, susp)."""
    print("1. block faces")
    seg = load_blockfaces(os.path.join(data, "centerline.csv"))
    print("2. sign schedules")
    sched = sign_schedules(os.path.join(data, "signs.csv"), seg)
    print("3. tickets")
    t = load_tickets(glob.glob(os.path.join(data, "tickets_FY*.csv")))
    matched = match_tickets(t, seg)
    print("4. suspension days")
    start, end, susp, _ = suspension_days(t)
    found = schedules.ticket_schedules(matched, start, end, susp, skip=sched)
    sched.update(found)
    print(f"  {len(found):,} more block faces with a schedule worked out from tickets")
    # one row per block face: longest segment's geometry, full house range
    g = seg.copy()
    g["len"] = g.geom.map(lambda x: x.length)
    rng = g.groupby("bf").agg(lo=("lo", "min"), hi=("hi", "max"))
    bfs = g.sort_values("len", ascending=False).drop_duplicates("bf").drop(columns=["lo", "hi"]).join(rng, on="bf")
    far = bfs[["physicalid", "side"]].merge(across_street(seg), how="left").across.map(rng.to_dict("index"))
    bfs["across_lo"] = [x["lo"] if isinstance(x, dict) else np.nan for x in far]
    bfs["across_hi"] = [x["hi"] if isinstance(x, dict) else np.nan for x in far]
    bfs["cx"] = bfs.geom.map(lambda x: x.centroid.x)
    bfs["cy"] = bfs.geom.map(lambda x: x.centroid.y)
    bfs["lo_txt"] = [hn_txt(v, bo) for v, bo in zip(bfs.lo, bfs.boro)]
    bfs["hi_txt"] = [hn_txt(v, bo) for v, bo in zip(bfs.hi, bfs.boro)]
    return seg, bfs, sched, matched, t, start, end, susp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/raw")
    ap.add_argument("--out", default="site/data")
    ap.add_argument("--csv", default="data/blockfaces.csv")
    args, _ = ap.parse_known_args()
    # if a step stalls, print where every 10 minutes so the Actions log shows it
    faulthandler.dump_traceback_later(600, repeat=True)
    global DATA_DIR
    DATA_DIR = args.data

    seg, bfs, sched, matched, t, start, end, susp = prepare(args.data)
    bf_pids = seg.groupby("bf").physicalid.unique().map(list).to_dict()
    official = load_official_calendar()
    susp = susp | {pd.Timestamp(d) for d in official if start <= pd.Timestamp(d) <= end}
    print(f"  {len(susp)} suspension days after adding DOT's official calendar")
    print("5. ticketed windows")
    b, mt = model(bfs, sched, matched, start, end, susp)
    print("6. officers' routes")
    city, _, _ = add_risk(b, sched, seg, matched, args.data, start, end, susp)
    stats_ = dict(tickets=int(len(t)), matched=int(len(matched)), in_window=int(len(mt)),
                  blockfaces=int(len(b)), median_risk=round(float(b.risk.median()), 3),
                  few_share=round(float(b.few.mean()), 3), windows=city,
                  from_tickets=int(sum(sched[x]["src"] == "tickets" for x in b.bf)))
    os.makedirs(os.path.dirname(args.csv) or ".", exist_ok=True)
    b.drop(columns=["geom"]).to_csv(args.csv, index=False)
    _, ps = patrols.summarize(t, start, end)
    print("7. website data")
    fines = fine_summary(args.data)
    stats_["fines"] = fines
    timing = sweep_timing(args.data, b, sched, bf_pids)
    broom_by_bf, win = write_site(timing=timing, b=b, sched=sched, sweeps=load_sweeps(args.data), outdir=args.out,
                                  start=start, end=end, susp=susp, stats_=stats_, pids=bf_pids,
                                  upcoming=_upcoming(official))
    tv = trivia(t, mt, b, sched, start, end, susp, fines, win, broom_by_bf)
    with open(os.path.join(args.out, "trivia.json"), "w", encoding="utf-8") as f:
        json.dump(tv, f, ensure_ascii=False)
    print("  wrote trivia.json")
    patrols.write(os.path.join(args.out, "patrols.json"), ps)


def fine_summary(data):
    """Typical fine, max late penalty, and share of last full year's tickets that picked up a penalty."""
    p = os.path.join(data, "fines.csv")
    if not os.path.exists(p):
        return dict(fine=65, max_penalty=60, late_share=None, year=None)
    f = pd.read_csv(p)
    f = f[f.fine_amount.isin([45, 65])]
    cur = f[f.year == f.year.max()]
    fine = int(cur.groupby("fine_amount").n.sum().idxmax())
    full = f[f.year == f.year.min()]
    late = full[full.penalty_amount > 0].n.sum() / full.n.sum()
    return dict(fine=fine, max_penalty=int(f.penalty_amount.max()), late_share=round(float(late), 3),
                year=int(full.year.iloc[0]))


def segment_days(mt, b, sched, start, end, susp):
    """Per block (both sides together): dates with at least one ticket on either side, and dates with
    cleaning scheduled on either side. A date counts once even if both sides had tickets or cleaning."""
    tix = mt[["bf", "date"]].merge(b[["bf", "physicalid"]], on="bf")
    ticketed = tix.groupby("physicalid").date.nunique()
    n_dow = Counter(d.dayofweek for d in pd.date_range(start, end) if d not in susp)
    scheduled = b.groupby("physicalid").bf.agg(lambda x: sum(n_dow[d] for d in {d for bf in x for d in sched[bf]["days"]}))
    return ticketed, scheduled


def trivia(t, mt, b, sched, start, end, susp, fines, win, sweeps_by_bf):
    """Fun facts for the trivia page."""
    tt = t[t.date.between(start, end)].dropna(subset=["minute"]).copy()
    tt["dow"] = tt.date.dt.dayofweek
    tt["hour"] = (tt.minute // 60).astype(int) % 24
    heat = tt.groupby(["dow", "hour"]).size()
    grid = [[int(heat.get((d, h), 0)) for h in range(24)] for d in range(7)]
    by_day = tt.groupby(tt.date).size()
    busiest = by_day.idxmax()
    boro_names = ["", "Manhattan", "Bronx", "Brooklyn", "Queens", "Staten Island"]
    by_boro = tt.groupby("boro").size()

    seg = b.groupby("physicalid").agg(street=("street", "first"), boro=("boro", "first"), lo=("lo", "min"), hi=("hi", "max"),
                                       tickets=("tot", "sum"), windows=("n", "sum"), sides=("bf", "size"))
    ticketed, scheduled = segment_days(mt, b, sched, start, end, susp)
    seg = seg.join(ticketed.rename("days")).join(scheduled.rename("of"))
    seg = seg.sort_values("tickets", ascending=False).head(15)
    top_segments = [dict(st=r.street, boro=boro_names[int(r.boro)], sides=int(r.sides),
                         hn=f"{hn_txt(r.lo, r.boro)}–{hn_txt(r.hi, r.boro)}" if not pd.isna(r.lo) else "",
                         tickets=int(r.tickets), days=int(r.days), of=int(r.of),
                         per_day=round(float(r.tickets) / max(int(r.windows), 1), 2),
                         fines=int(r.tickets) * fines["fine"]) for r in seg.itertuples()]
    st = mt[["bf"]].merge(b[["bf", "street", "boro"]], on="bf").groupby(["street", "boro"]).size().sort_values(ascending=False).head(10)
    top_streets = [dict(st=s_, boro=boro_names[int(bo)], tickets=int(n)) for (s_, bo), n in st.items()]
    off = (mt.minute - mt.start)
    off = off[(off >= -30) & (off <= 180)]
    prec = mt[["bf"]].merge(b[["bf", "precinct"]], on="bf").groupby("precinct").size().sort_values(ascending=False).head(5)
    swf = [v["f"] for v in sweeps_by_bf.values() if v]
    years = (end - start).days / 365.25
    return dict(
        start=str(start.date()), end=str(end.date()), tickets=int(len(tt)),
        fines_total=int(len(tt) * fines["fine"]), per_year=int(len(tt) / years),
        grid=grid, by_dow=[int(sum(r)) for r in grid], by_hour=[int(sum(grid[d][h] for d in range(7))) for h in range(24)],
        busiest_day=dict(date=str(busiest.date()), tickets=int(by_day.max())),
        median_day=int(by_day[by_day.index.dayofweek < 5].median()),
        by_boro={boro_names[int(k)]: int(v) for k, v in by_boro.items() if 1 <= k <= 5},
        top_streets=top_streets, top_segments=top_segments,
        offset_bins=OFF_BINS, offset_hist=[int(v) for v in np.histogram(off.clip(OFF_BINS[0], OFF_BINS[-1] - 1), OFF_BINS)[0]],
        top_precincts=[dict(precinct=int(k), tickets=int(v)) for k, v in prec.items()],
        minutes_after_start=dict(median=int(off.median()), within15=round(float((off <= 15).mean()), 3),
                                 within30=round(float((off <= 30).mean()), 3)),
        no_ticket_blocks=int((b.k == 0).sum()), blocks=int(len(b)),
        sweeper=dict(median=round(float(np.median(swf)), 3) if swf else None,
                     full=round(float(np.mean(np.array(swf) >= 0.99)), 3) if swf else None,
                     since=str(win["first"].date()) if win else None, through=str(win["last"].date()) if win else None),
        late=fines,
    )


def _upcoming(official):
    """Official suspension days from two days ago onward."""
    since = (pd.Timestamp.today() - pd.Timedelta(days=2)).strftime("%Y-%m-%d")
    return {d: n for d, n in official.items() if d >= since}


def ticket_datasets():
    p = os.path.join(DATA_DIR, "ticket_datasets.json")
    return json.load(open(p)) if os.path.exists(p) else {}


def load_official_calendar():
    """DOT's published ASP suspension days {YYYY-MM-DD: name}, saved by holidays.py."""
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "asp_suspensions.json")
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}


def hn_txt(v, boro):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    v = int(v)
    if boro == 4 and v >= 1000:
        return f"{v // 1000}-{v % 1000:02d}"
    return str(v)


if __name__ == "__main__":
    main()
