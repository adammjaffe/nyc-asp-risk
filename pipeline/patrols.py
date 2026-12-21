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
  rates       chance an agent comes on a cleaning day, per precinct (see patrol_rates),
              which build.py uses for the risk estimate
  passes      blocks an agent walked past without writing a ticket: a block lying wholly
              between two consecutive tickets by the same agent on the same street, a few
              minutes apart, during that block's cleaning window. On those block-days the
              agent was there and found nothing to ticket, which is a direct check on the
              model's chance that a patrolled block has at least one car to ticket (q).

Usage: called from build.py; or `python pipeline/patrols.py --data data/raw` for a quick
summary (tickets only; the pass check needs the block faces built by build.py).
"""
import argparse
import glob
import json
import os

import numpy as np
import pandas as pd

RUN_GAP = 45        # minutes without a ticket that end one patrol run
PASS_GAP = 5        # max minutes between two tickets that bracket a passed block
PASS_SPAN = 1       # max blocks between the two tickets (more could be a drive past, not a check)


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


def passes(x, mt, b, seg, sched):
    """Block-days an NYPD agent walked past during the cleaning window without ticketing.

    x: tickets with unit/run (from runs); mt: in-window matched tickets (bf, date);
    b: modelled block faces (bf, q-relevant columns); seg: block-face house ranges by street."""
    x = x[x.unit.str.startswith("T:")].dropna(subset=["hn"]).copy()
    x["hn"] = x.hn.astype(np.int64)
    x = x.sort_values(["run", "minute"])
    nxt = x.groupby("run").shift(-1)
    pair = x.assign(hn2=nxt.hn, b5sc2=nxt.b5sc, min2=nxt.minute)
    pair = pair[(pair.b5sc == pair.b5sc2) & (pair.min2 - pair.minute <= PASS_GAP) & (pair.hn != pair.hn2)]
    lo = np.minimum(pair.hn, pair.hn2).astype(np.int64).values
    hi = np.maximum(pair.hn, pair.hn2).astype(np.int64).values
    pair = pair.assign(plo=lo, phi=hi)[["b5sc", "date", "minute", "min2", "plo", "phi"]]

    s = seg.dropna(subset=["lo", "hi"])[["b5sc", "bf", "lo", "hi"]].copy()
    s = s.groupby(["b5sc", "bf"]).agg(lo=("lo", "min"), hi=("hi", "max")).reset_index()
    s = s[s.bf.isin(sched.keys())]
    by_st = {k: (g.lo.values.astype(np.int64), g.hi.values.astype(np.int64), g.bf.values)
             for k, g in s.groupby("b5sc")}
    out = []
    for r in pair.itertuples(index=False):
        st = by_st.get(r.b5sc)
        if st is None:
            continue
        lo_, hi_, bf_ = st
        inside = (lo_ > r.plo) & (hi_ < r.phi)
        if inside.sum() == 0 or inside.sum() > 2 * PASS_SPAN:
            continue
        mid = (r.minute + r.min2) / 2
        for bf in bf_[inside]:
            out.append((bf, r.date, mid))
    if not out:
        return None
    p = pd.DataFrame(out, columns=["bf", "date", "minute"]).drop_duplicates(["bf", "date"])
    p["dow"] = p.date.dt.dayofweek
    sc = pd.DataFrame([(bf, d, v["start"], v["end"]) for bf, v in sched.items() for d in v["days"]],
                      columns=["bf", "dow", "start", "end"])
    p = p.merge(sc, on=["bf", "dow"])
    end_adj = np.where(p.end <= p.start, p.end + 1440, p.end)
    p = p[(p.minute >= p.start) & (p.minute <= end_adj)]
    ticketed = set(zip(mt.bf, mt.date))
    p["ticketed"] = [(a, d) in ticketed for a, d in zip(p.bf, p.date)]
    j = p.merge(b[["bf", "precinct", "q"]], on="bf")
    res = dict(block_days=int(len(j)), ticketed_share=round(float(j.ticketed.mean()), 3),
               model_q=round(float(j.q.mean()), 3))
    pr = j.groupby("precinct").agg(n=("ticketed", "size"), obs=("ticketed", "mean"), q=("q", "mean"))
    pr = pr[pr.n >= 50]
    res["precincts"] = [dict(precinct=int(k), block_days=int(v.n), ticketed_share=round(float(v.obs), 3),
                             model_q=round(float(v.q), 3)) for k, v in pr.iterrows()]
    return res, p


MIN_PASS_DAYS = 1000   # fewer walk-past block-days than this: keep the old detection correction
PRIOR_DAYS = 200       # pseudo block-days pulling each precinct's patrol rate toward the city's


def patrol_rates(p, b):
    """Chance an agent comes on a cleaning day, per precinct, from the walk-past check.

    On a cleaning day a block gets a ticket if an agent comes (chance P) and finds a car to
    ticket (chance Q): r = P * Q. On walk-past days the agent did come, so the ticketed share
    there estimates Q. P = r / Q is then the block's usual ticket rate over its walk-past rate,
    summed over the walk-past block-days of a precinct and capped at 1.
    Returns (rates {precinct: (P, lo, hi)}, city P, presence days per block face) or None."""
    if p is None or len(p) < MIN_PASS_DAYS:
        return None
    j = p.merge(b[["bf", "precinct", "r_post"]], on="bf")
    obs_bar = j.ticketed.mean()
    city = min(1.0, j.r_post.sum() / max(j.ticketed.sum(), 1))
    rates = {}
    for pr, g in j.groupby("precinct"):
        R, O = g.r_post.sum(), g.ticketed.sum()
        R_, O_ = R + PRIOR_DAYS * obs_bar * city, O + PRIOR_DAYS * obs_bar
        se = 1.28 * np.sqrt(O_)
        rates[int(pr)] = (min(1.0, R_ / O_), min(1.0, R_ / (O_ + se)), min(1.0, R_ / max(O_ - se, 1)))
    passed_only = p[~p.ticketed].groupby("bf").date.nunique()
    return rates, city, passed_only


def write(path, summary, pass_res):
    out = dict(summary or {})
    if pass_res:
        out["passes"] = pass_res
    with open(path, "w") as f:
        json.dump(out, f)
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
