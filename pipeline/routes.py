"""How often an officer comes to each block side during its cleaning window.

The question: in how many cleaning windows did an officer visit this block side? The minimum is the
number of windows with a ticket. This module adds an estimate of the visits where no ticket was
written ("no-ticket visits"). METHODS.md explains the formulas; the symbols match.

  1. Tracks. One officer's tickets in one day, for every violation code, in the order written.
     NYPD tickets carry the officer's id. DSNY tickets don't, but ticket numbers run in sequence on
     each handheld device, so an unbroken sequence is one officer.
  2. Passes. Between two consecutive stops at most GAP_MIN minutes and GAP_FT feet apart, the officer
     is taken to have used the shortest street path. Every block side on the path whose cleaning
     window was open was passed.
  3. Per block side: n windows, k ticketed, m found by the routes (worked out with the block's own
     tickets hidden), h both ticketed and found. h / k is the share of known visits the routes find,
     so visits = m / (h / k). That equals k / q with q = h / m, the share of visits that end in a
     ticket, which is the form used here because q is steadier for a single block side:
         V = (k / n) / q  share of windows with a visit
     Block sides with FEW_TICKETED ticketed windows or fewer use V from similar ones in the precinct.
"""
import glob
import heapq
import os

import numpy as np
import pandas as pd
from numba import njit, prange

GAP_MIN = 10          # longest time between two stops for the path between them to count
GAP_FT = 2000         # longest path between two stops
MAX_SPEED = 300       # feet per minute (about 3.4 mph); two minutes are added because times are rounded
WINDOW_PAD = 30       # minutes before and after the posted window that still count
SERIAL_JUMP = 60      # a bigger jump in ticket numbers means another handheld (officers without an id)
MAX_SEGS = 14
Q_WEIGHT = 10         # passed windows' worth of weight on the group value of q (best of 3-50 at
                      # predicting q in alternate weeks)
PREC_WEIGHT = 50      # expected ticketed passes' worth of weight on the citywide value in the precinct factor
R_BANDS = [0, .03, .06, .1, .15, .2, .3, .45, 1.01]            # ticketed share of windows
FEW_TICKETED = 5      # block sides with this many ticketed windows or fewer use a group estimate
FEW_PREC_WEIGHT = 20  # the same for those group estimates (5-50 did about equally well on held-out weeks)
PASS_BANDS = [-1, .02, .05, .1, .17, .3, 1.01]                 # passed share of windows


def load_other(data):
    """Tickets for other violations, saved by fetch.py."""
    frames = []
    for p in sorted(glob.glob(os.path.join(data, "other_FY*.npz"))):
        z = np.load(p)
        d = pd.DataFrame({c: z[c] for c in ("summons", "date", "minute", "b5sc", "hn", "precinct", "nypd", "code", "opposite")})
        d["command"] = pd.Categorical.from_codes(z["command"], z["command_names"]).astype(str)
        frames.append(d)
    if not frames:
        return None
    d = pd.concat(frames, ignore_index=True)
    d["date"] = pd.to_datetime(d.date.values.astype("datetime64[D]"))
    d["b5sc"] = d.b5sc.astype(str)
    d["command"] = np.where(d.nypd, "T", "S") + d.command
    d["c21"] = False
    return d


def tidy(t):
    """Code-21 tickets (already matched to block sides) in the same columns as load_other."""
    t = t[t.minute.notna()]
    num = lambda c: pd.to_numeric(c, errors="coerce").fillna(0).astype(np.int64)
    return pd.DataFrame(dict(bf=t.bf, summons=num(t.summons_number), date=t.date, minute=t.minute.astype(np.int64),
                             precinct=t.precinct.fillna(0).astype(np.int64), nypd=t.issuing_agency == "T",
                             code=num(t.issuer_code),
                             command=t.issuing_agency.fillna("") + t.issuer_command.fillna("").str.strip(), c21=True))


def stops(x):
    """One row per stop: consecutive tickets by one officer on one block side."""
    x = x[x.summons > 0]
    has_id = x.nypd.values & (x.code.values > 0)
    group = np.where(x.nypd, "T" + x.precinct.astype(str), x.command)
    x = x.assign(serial=x.summons // 10, has_id=has_id,       # the last digit is a check digit
                 key=np.where(has_id, x.code, -1 - pd.factorize(group)[0]))
    x = x.sort_values(["key", "date", "serial"], kind="stable")
    key, day, ser, mn = x.key.values, x.date.values, x.serial.values, x.minute.values
    new = np.ones(len(x), bool)
    new[1:] = (key[1:] != key[:-1]) | (day[1:] != day[:-1]) | (
        ~x.has_id.values[1:] & ((ser[1:] - ser[:-1] > SERIAL_JUMP) | (mn[1:] < mn[:-1])))
    x["track"] = np.cumsum(new)
    bf = x.bf.values
    start = new.copy()
    start[1:] |= bf[1:] != bf[:-1]
    first = np.nonzero(start)[0]
    lo = np.minimum.reduceat(mn, first)
    hi = np.maximum.reduceat(mn, first)
    s = x.iloc[first][["bf", "track", "date", "nypd"]].reset_index(drop=True)
    s["t0"], s["t1"] = lo, hi
    return s


@njit
def _path(su, sv, A, B, L, ptr, dst, sg, lim, out):
    """Shortest path from the middle of street segment su to the middle of sv; fills `out` with the
    segments in between and returns the length in feet, or -1."""
    none = np.int64(-1)
    dist = {A[su]: L[su] / 2}
    prev = {A[su]: (none, none)}
    heap = [(L[su] / 2, A[su])]
    if B[su] != A[su]:
        dist[B[su]] = L[su] / 2
        prev[B[su]] = (none, none)
        heapq.heappush(heap, (L[su] / 2, B[su]))
    total, last = -1.0, none
    while heap:
        d, n = heapq.heappop(heap)
        if d > dist[n]:
            continue
        if d > lim:
            break
        if n == A[sv] or n == B[sv]:
            total, last = d + L[sv] / 2, n
            break
        for i in range(ptr[n], ptr[n + 1]):
            m, e = dst[i], d + L[sg[i]]
            if e <= lim and (m not in dist or e < dist[m]):
                dist[m] = e
                prev[m] = (n, np.int64(sg[i]))
                heapq.heappush(heap, (e, m))
    if last < 0:
        return -1.0
    c, n = 0, last
    while prev[n][1] >= 0 and c < out.shape[0]:
        out[c] = prev[n][1]
        c += 1
        n = prev[n][0]
    return total


@njit(parallel=True)
def _paths(U, V, A, B, L, ptr, dst, sg, lim, K):
    out = np.full((len(U), K), -1, np.int32)
    length = np.empty(len(U))
    for i in prange(len(U)):
        length[i] = _path(U[i], V[i], A, B, L, ptr, dst, sg, lim, out[i])
    return length, out


class Streets:
    """Street segments joined where their ends meet."""

    def __init__(self, seg):
        u = seg.drop_duplicates("physicalid").reset_index(drop=True)
        self.index = {p: i for i, p in enumerate(u.physicalid)}
        self.n = ns = len(u)
        self.L = np.array([g.length for g in u.geom])
        ends = np.array([g.coords[0][:2] for g in u.geom] + [g.coords[-1][:2] for g in u.geom]).round(0)
        node = np.unique(ends, axis=0, return_inverse=True)[1].ravel().astype(np.int64)
        self.A, self.B = node[:ns], node[ns:]
        src, dst, sg = np.r_[self.A, self.B], np.r_[self.B, self.A], np.r_[np.arange(ns), np.arange(ns)]
        o = np.argsort(src, kind="stable")
        self.dst, self.sg, self.ptr = dst[o], sg[o], np.searchsorted(src[o], np.arange(node.max() + 2))

    def paths(self, u, v):
        uq, inv = np.unique(u.astype(np.int64) * self.n + v, return_inverse=True)
        length, segs = _paths(uq // self.n, uq % self.n, self.A, self.B, self.L, self.ptr, self.dst, self.sg,
                              float(GAP_FT), MAX_SEGS)
        return length, segs, inv


def links(s, step, gap):
    """Pairs of stops `step` apart in the same track, close enough in time. With step 2, `mid` is the
    stop in between, whose tickets are being hidden."""
    n = len(s) - step
    tr, t0, t1, sg = s.track.values, s.t0.values, s.t1.values, s.seg.values
    own = (t1[1:1 + n] - t0[1:1 + n]) if step == 2 else 0      # time spent at the hidden stop
    dt = t0[step:] - t1[:n] - own
    ok = (tr[step:] == tr[:n]) & (dt >= 0) & (dt <= gap) & (sg[step:] != sg[:n]) & (sg[step:] >= 0) & (sg[:n] >= 0)
    i = np.nonzero(ok)[0]
    return dict(u=sg[i], v=sg[i + step], day=s.day.values[i], dt=dt[i], when=(t1[i] + t0[i + step]) / 2,
                mid=s.f.values[i + 1] if step == 2 else np.full(len(i), -1),
                fu=s.f.values[i], fv=s.f.values[i + step])


def visits(b, sched, seg, tickets, start, end, susp, gap=GAP_MIN, keep=False):
    """Window counts per block side of b: n, k, m, h and `seen` (ticket of any kind, or pass)."""
    streets = Streets(seg)
    longest = seg.assign(len=[g.length for g in seg.geom]).sort_values("len", ascending=False).drop_duplicates("bf")
    seg_of = dict(zip(longest.bf, longest.physicalid.map(streets.index)))
    face = {f: i for i, f in enumerate(b.bf)}
    days = pd.DatetimeIndex([d for d in pd.date_range(start, end) if d not in susp])
    s = stops(tickets[tickets.date.isin(days)])
    s["seg"] = s.bf.map(seg_of).fillna(-1).astype(np.int64)
    s["f"] = s.bf.map(face).fillna(-1).astype(np.int64)
    s["day"] = days.get_indexer(s.date)
    print(f"  {len(tickets):,} tickets of all kinds -> {len(s):,} stops on {s.track.nunique():,} officer-days")

    t0 = np.array([sched[f]["start"] for f in b.bf])
    t1 = np.array([sched[f]["end"] for f in b.bf])
    t1 = np.where(t1 <= t0, t1 + 1440, t1)
    dow = days.dayofweek.values
    window = np.stack([np.isin(dow, sched[f]["days"]) for f in b.bf])

    # the (up to two) scheduled block sides on each street segment
    sides = np.full((streets.n, 2), -1)
    fs = seg[["bf", "physicalid"]].drop_duplicates()
    for f, p in zip(fs.bf.map(face), fs.physicalid.map(streets.index)):
        if f == f:
            sides[p, 0 if sides[p, 0] < 0 else 1] = int(f)

    def in_window(f, when):
        return (when >= t0[f] - WINDOW_PAD) & (when <= t1[f] + WINDOW_PAD)

    def own(rows):
        out = np.zeros_like(window)
        f, day = rows.bf.map(face).fillna(-1).astype(np.int64).values, days.get_indexer(rows.date)
        ok = (f >= 0) & (day >= 0)
        ok[ok] = in_window(f[ok], rows.minute.values[ok])
        out[f[ok], day[ok]] = True
        return out & window

    ticketed = own(tickets[tickets.c21])
    other = own(tickets[~tickets.c21])

    def passed(step):
        q = links(s, step, gap)
        length, segs, inv = streets.paths(q["u"], q["v"])
        w = length[inv]
        ok = np.nonzero((w > 0) & (w <= GAP_FT) & (w <= MAX_SPEED * (q["dt"] + 2)))[0]
        out = np.zeros_like(window)
        for c in np.array_split(ok, max(1, len(ok) // 2_000_000)):
            path = segs[inv[c]]
            r, j = np.nonzero(path >= 0)
            sg = path[r, j]
            when, day, mid = q["when"][c][r], q["day"][c][r], q["mid"][c][r]
            for side in (0, 1):
                f = sides[sg, side]
                # a block side can span several segments: a stop there must not count as passing it
                hit = (f >= 0) & (f != q["fu"][c][r]) & (f != q["fv"][c][r])
                if step == 2:
                    hit &= f == mid
                hit[hit] = in_window(f[hit], when[hit])
                out[f[hit], day[hit]] = True
        return out & window

    m = passed(1) | passed(2)
    seen = ticketed | other | m
    c = pd.DataFrame(dict(n=window.sum(1), k=ticketed.sum(1), m=m.sum(1), h=(m & ticketed).sum(1),
                          seen=seen.sum(1)), index=b.bf.values)
    return (c, dict(window=window, ticketed=ticketed, m=m, seen=seen, days=days)) if keep else c


def visit_rate(c, precinct):
    """Estimated share of windows with a visit, per block side (formula numbers as in METHODS.md).

    c: counts from visits(); precinct: police precinct of each block side.
    Returns V, its range, q (block sides with their own estimate) and which ones borrow a group's."""
    c = c.reset_index(drop=True)
    p = pd.Series(np.asarray(precinct))
    few = c.k <= FEW_TICKETED
    r = c.k / c.n
    seen = c.seen / c.n

    # block sides with enough ticketed windows: V = r / q
    band = pd.Series(pd.cut(r.where(~few), R_BANDS, labels=False))
    g = c.groupby(band)[["m", "h"]].sum()
    q0 = band.map((g.h + .5) / (g.m + 1))                          # by how often block sides are ticketed
    actual = c.h[~few].groupby(p[~few]).sum()
    expect = (c.m * q0)[~few].groupby(p[~few]).sum()
    q0 = (q0 * p.map((actual + PREC_WEIGHT) / (expect + PREC_WEIGHT))).clip(.02, 1)      # and by precinct
    q = (c.h + Q_WEIGHT * q0) / (c.m + Q_WEIGHT)
    v = r / q
    spread = np.exp(1.28 * np.sqrt((1 - r) / c.k.clip(lower=1) + (1 - q) / (q * (c.m + Q_WEIGHT))))
    lo, hi = v / spread, v * spread

    # block sides with few or none: pooled V of all such block sides passed about as often, adjusted
    # to the precinct
    pband = pd.Series(pd.cut(c.m / c.n, PASS_BANDS, labels=False))
    g = c[few].groupby(pband[few])[["n", "k", "m", "h"]].sum().reindex(range(len(PASS_BANDS) - 1))
    pooled = (g.k * g.m / (g.n * g.h)).where(g.h > 0).interpolate(limit_direction="both").clip(upper=1).values
    j = pband.values
    # precinct factor: windows both ticketed and passed that the citywide figure implies, over the actual number
    cell = c[few].groupby([p[few], pband[few]])[["n", "k", "m", "h"]].sum()
    implied = cell.k * cell.m / (cell.n * pooled[cell.index.get_level_values(1).astype(int)])
    near = (implied.groupby(level=0).sum() + FEW_PREC_WEIGHT) / (cell.h.groupby(level=0).sum() + FEW_PREC_WEIGHT)
    near = p.map(near).fillna(1)
    v = v.where(~few, pooled[j] * near)
    lo = lo.where(~few, np.r_[pooled[0] / 2, pooled][j] * near)
    hi = hi.where(~few, np.r_[pooled, 1][j + 1] * near)

    v = np.maximum(np.minimum(v, 1), seen)
    return pd.DataFrame(dict(v=v, lo=np.maximum(np.minimum(lo, v), seen), hi=np.maximum(np.minimum(hi, 1), v),
                             q=q.where(~few), few=few, seen=seen)), pooled
