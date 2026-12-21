"""How stable the estimated chance of a visit is.

Usage:  python pipeline/validate.py [--data data/raw]

No public record says when an officer came and wrote nothing, so the estimate can't be checked
against the truth. This checks two things instead:
  1. Alternate weeks: estimate every block side twice, from odd and from even weeks, and compare.
  2. The rule for filling in an officer's path: re-run with shorter and longer gaps between stops.
"""
import argparse

import numpy as np
import pandas as pd

import build
import routes


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/raw")
    args, _ = ap.parse_known_args()
    seg, bfs, sched, matched, _, start, end, susp = build.prepare(args.data)
    susp = susp | {pd.Timestamp(d) for d in build.load_official_calendar()}
    b, _ = build.model(bfs, sched, matched, start, end, susp)
    print("\nas published")
    _, _, x = build.add_risk(b, sched, seg, matched, args.data, start, end, susp, keep=True)

    odd = x["days"].isocalendar().week.values.astype(int) % 2 == 1

    def half(d):
        w, t, m = (x[c][:, d] for c in ("window", "ticketed", "m"))
        return pd.DataFrame(dict(n=w.sum(1), k=t.sum(1), m=m.sum(1), h=(m & t).sum(1), seen=x["seen"][:, d].sum(1)))
    full_few, routes.FEW_TICKETED = routes.FEW_TICKETED, routes.FEW_TICKETED // 2
    a, c = (routes.visit_rate(half(d), b.precinct)[0] for d in (odd, ~odd))
    routes.FEW_TICKETED = full_few
    for name, ok in (("all block sides", np.ones(len(a), bool)), ("with their own estimate", ~(a.few | c.few))):
        inside = (c.v >= a.lo) & (c.v <= a.hi)
        print(f"odd vs even weeks, {name}: correlation {np.corrcoef(a.v[ok], c.v[ok])[0, 1]:.2f}, "
              f"median difference {(a.v - c.v)[ok].abs().median():.3f}, "
              f"even-week estimate inside the odd-week range {inside[ok].mean():.0%}")
    p = pd.DataFrame(dict(a=a.v, c=c.v)).groupby(b.precinct.values).median()[b.groupby("precinct").size() >= 100]
    print(f"precinct medians: correlation {p.corr().iloc[0, 1]:.3f}, median difference {(p.a - p.c).abs().median():.3f}")

    for gap, feet in ((5, 1500), (15, 3000), (20, 3000)):
        print(f"\nstops up to {gap} minutes and {feet:,} feet apart")
        routes.GAP_FT = feet
        build.add_risk(b, sched, seg, matched, args.data, start, end, susp, gap=gap)


if __name__ == "__main__":
    main()
