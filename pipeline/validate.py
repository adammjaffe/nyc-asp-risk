"""Out-of-time check of the enforcement model.

Usage:  python pipeline/validate.py [--data data/raw]

Fits the model on the first half of the study period and checks how well it predicts, for each
block face, the share of scheduled cleaning days with at least one ticket in the second half.
Compares the shrunk estimate with the block's own raw rate, to show what shrinkage buys.
"""
import argparse

import numpy as np
import pandas as pd
from scipy import stats

import build


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/raw")
    args, _ = ap.parse_known_args()
    bfs, sched, matched, t, start, end, susp = build.prepare(args.data)
    bfs.attrs.pop("pids", None)  # pandas deep-copies .attrs on every column access
    mid = start + (end - start) / 2
    print(f"fit {start.date()}..{mid.date()}  test {mid.date()}..{end.date()}")
    fit, _ = build.model(bfs, sched, matched, start, mid, susp)
    test, _ = build.model(bfs, sched, matched, mid + pd.Timedelta(days=1), end, susp)
    j = fit[["bf", "k", "n", "raw_rate", "patrol", "prior_weight"]].merge(
        test[["bf", "k", "n"]], on="bf", suffixes=("", "_t"))
    j["obs"] = j.k_t / j.n_t
    # compare on the observable scale: share of cleaning days with >= 1 ticket
    j["pred_shrunk"] = fit.set_index("bf").loc[j.bf, "r_post"].values
    rows = []
    for name, col in [("raw rate (no shrinkage)", "raw_rate"), ("shrunk rate (model)", "pred_shrunk")]:
        rho = stats.spearmanr(j[col], j.obs).statistic
        mae = np.mean(np.abs(j[col] - j.obs))
        rows.append((name, rho, mae))
    thin = j.prior_weight >= build.THIN_WEIGHT
    for name, col in [("raw, thin-data blocks", "raw_rate"), ("shrunk, thin-data blocks", "pred_shrunk")]:
        rows.append((name, stats.spearmanr(j[col][thin], j.obs[thin]).statistic,
                     np.mean(np.abs(j[col][thin] - j.obs[thin]))))
    print(f"\n{len(j):,} block faces; {thin.mean():.0%} thin-data in the fit half")
    print(f"{'predictor':28s} {'rank corr':>10s} {'mean abs err':>13s}")
    for name, rho, mae in rows:
        print(f"{name:28s} {rho:10.3f} {mae:13.3f}")
    j["decile"] = pd.qcut(j.pred_shrunk.rank(method="first"), 10, labels=False) + 1
    cal = j.groupby("decile").agg(predicted=("pred_shrunk", "mean"), observed=("obs", "mean"))
    print("\ncalibration by decile of predicted rate (share of cleaning days with a ticket)")
    print(cal.round(3).to_string())


if __name__ == "__main__":
    main()
