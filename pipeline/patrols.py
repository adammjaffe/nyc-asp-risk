"""Rebuild street-cleaning enforcement patrols from the tickets themselves.

No NYC dataset logs where parking enforcement patrols go. The Parking Violations Issued
tables come closest: every ticket carries the issuing agency, and NYPD traffic enforcement
agents (agency "T") carry a stable agent id (issuer_code). Sanitation enforcement (agency
"S") has no agent id, only the DSNY district command, so those are grouped as one unit per
district per day. Ordering one agent's tickets by time gives that agent's route.

Outputs (site/data/patrols.json):
  citywide    agents and units out on a typical cleaning day, tickets per agent-day,
              how long a run lasts, and who writes the tickets (NYPD vs DSNY)
  precincts   the same per precinct, plus the typical first and last ticket time

How often an officer comes to a block is worked out in routes.py.

Usage: called from build.py; or `python pipeline/patrols.py --data data/raw` for a quick
summary.
"""
import argparse
import glob
import json
import os

import numpy as np
import pandas as pd

RUN_GAP = 45        # minutes without a ticket that end one patrol run


def add_units(t):
    """Column `unit`: NYPD agent id, or DSNY district command, or None."""
    ag = t.get("issuing_agency")
    if ag is None:
        t["unit"] = None
        return t
    code = t.issuer_code.fillna("0").str.strip()
    cmd = t.issuer_command.fillna("").str.strip()
    t["agency"] = np.where(ag == "T", "NYPD", np.where(ag == "S", "DSNY", "Other"))
    t["unit"] = np.where((ag == "T") & (code != "0"), "T:" + code,
                         np.where((ag == "S") & (cmd != ""), "S:" + cmd, None))
    return t


def runs(t):
    """One row per patrol run (unit, day, unbroken stretch of tickets)."""
    x = t.dropna(subset=["unit", "minute", "date"]).sort_values(["unit", "date", "minute"]).copy()
    new = (x.unit != x.unit.shift()) | (x.date != x.date.shift()) | (x.minute - x.minute.shift() > RUN_GAP)
    x["run"] = new.cumsum()
    g = x.groupby("run")
    r = pd.DataFrame(dict(unit=g.unit.first(), date=g.date.first(), first=g.minute.min(),
                          last=g.minute.max(), tickets=g.size(),
                          precinct=g.precinct.agg(lambda s: s.mode().iloc[0] if len(s.mode()) else np.nan)))
    r["minutes"] = r["last"] - r["first"]
    r["nypd"] = r.unit.str.startswith("T:")
    return x, r


def hhmm(m):
    if m is None or (isinstance(m, float) and np.isnan(m)):
        return None
    m = int(round(m)) % 1440
    return f"{m // 60:02d}:{m % 60:02d}"


def summarize(t, start=None, end=None):
    t = add_units(t)
    if start is not None:
        t = t[t.date.between(start, end)]
    if t.unit.isna().all():
        return None, None
    x, r = runs(t)
    r = r[r.date.dt.dayofweek < 6]
    agent_days = r[r.nypd].groupby(["unit", "date"]).agg(tickets=("tickets", "sum"),
                                                          minutes=("minutes", "sum"))
    per_day = r.groupby(["date", "nypd"]).unit.nunique().unstack(fill_value=0)
    busy = per_day.index[per_day.sum(axis=1) >= 0.5 * per_day.sum(axis=1).median()]
    per_day = per_day.loc[busy]
    r = r[r.date.isin(busy)]
    share = t.agency.value_counts(normalize=True)
    city = dict(
        nypd_share=round(float(share.get("NYPD", 0)), 3), dsny_share=round(float(share.get("DSNY", 0)), 3),
        nypd_agents_per_day=int(per_day.get(True, pd.Series([0])).median()),
        dsny_units_per_day=int(per_day.get(False, pd.Series([0])).median()),
        distinct_nypd_agents=int(r[r.nypd].unit.nunique()),
        tickets_per_agent_day=float(agent_days.tickets.median()),
        run_minutes=float(r[r.nypd].minutes.median()),
        tickets_per_hour=round(float((r[r.nypd].tickets / np.maximum(r[r.nypd].minutes, 1) * 60)
                                     [r[r.nypd].tickets >= 5].median()), 1),
    )
    pr = []
    days = len(busy) or 1
    for p, g in r[r.precinct > 0].groupby("precinct"):
        n = g[g.nypd]
        pr.append(dict(precinct=int(p),
                       nypd_agents_per_day=round(n.groupby("date").unit.nunique().sum() / days, 1),
                       dsny_share=round(float((~g.nypd).mul(g.tickets).sum() / g.tickets.sum()), 3),
                       tickets_per_agent_day=float(n.groupby(["unit", "date"]).tickets.sum().median()) if len(n) else None,
                       first=hhmm(g["first"].median()), last=hhmm(g["last"].median())))
    return x, dict(citywide=city, precincts=pr, start=str(t.date.min().date()), end=str(t.date.max().date()))


def write(path, summary):
    with open(path, "w") as f:
        json.dump(summary or {}, f)
    print(f"  wrote {os.path.basename(path)}")


if __name__ == "__main__":
    import sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from build import load_tickets
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/raw")
    a, _ = ap.parse_known_args()
    t = load_tickets(glob.glob(os.path.join(a.data, "tickets_FY*.csv")))
    _, s = summarize(t)
    print(json.dumps(s, indent=1)[:3000])
