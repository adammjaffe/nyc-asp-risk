"""Cleaning rules for block sides whose signs can't be placed from DOT's coordinates.

  1. signs_by_cross_street: about 5% of broom signs have no coordinates. They still name the street,
     the two cross streets and the side, which is enough to find the block side for some of them.
  2. ticket_schedules: block sides with no usable sign at all, but street cleaning tickets that agree
     with each other. The agent types the sign's days and hours on the ticket; the dates and times of
     the tickets settle what that leaves open. The site labels these "based on tickets".

METHODS.md, "Block sides without a usable sign", has the accuracy checks.
"""
from collections import Counter, defaultdict

import numpy as np
import pandas as pd

MIN_DAYS = 6          # ticketed days needed (the site's own estimates start at the same number)
MIN_AGREE = .8        # share of tickets that must agree on the hours, on the days, and fit the result
MAX_LENGTH = 180      # minutes; longer hours on a ticket are another kind of rule
BOROUGHS = ["", "Manhattan", "Bronx", "Brooklyn", "Queens", "Staten Island"]
SIDE = {"N": (0, 1), "S": (0, -1), "E": (1, 0), "W": (-1, 0)}
MAX_WALK = 6          # segments followed along a street to reach its next cross street


def signs_by_cross_street(signs, seg):
    """[(block side, rule)] for signs located by street name, cross streets and side of street."""
    from build import norm_street
    u = seg.drop_duplicates("physicalid").reset_index(drop=True)
    n = len(u)
    ends = np.array([g.coords[0][:2] for g in u.geom] + [g.coords[-1][:2] for g in u.geom]).round(0)
    node = np.unique(ends, axis=0, return_inverse=True)[1].ravel()
    name = u.street.map(norm_street).values
    at = defaultdict(list)
    for i in range(n):
        at[node[i]].append(i)
        at[node[n + i]].append(i)

    def crossing(i, nd):
        """Names of the streets met first when following segment i's street out through node nd."""
        seen = {i}
        for _ in range(MAX_WALK):
            others = {name[j] for j in at[nd]} - {name[i]}
            if others:
                return others
            ahead = [j for j in at[nd] if j not in seen]
            if len(ahead) != 1:
                break
            j = ahead[0]
            seen.add(j)
            nd = node[n + j] if node[j] == nd else node[j]
        return set()

    wanted = {(r.borough, norm_street(r.on_street)) for r in signs.itertuples()}
    blocks = defaultdict(list)
    for i in range(n):
        street = (BOROUGHS[int(u.boro[i])], name[i])
        if street in wanted:
            for a in crossing(i, node[i]):
                for b in crossing(i, node[n + i]):
                    blocks[street + (frozenset((a, b)),)].append(i)
    face = {(r.physicalid, r.side): r.bf for r in seg.itertuples()}
    out = []
    for r in signs.itertuples():
        v = SIDE.get(str(r.side_of_street).strip())
        if not v:
            continue
        key = (r.borough, norm_street(r.on_street), frozenset((norm_street(r.from_street), norm_street(r.to_street))))
        found = set()
        for i in blocks.get(key, []):
            g = u.geom[i]
            a, b = g.interpolate(.45, normalized=True), g.interpolate(.55, normalized=True)
            left = -(b.y - a.y) * v[0] + (b.x - a.x) * v[1] > 0
            found.add(face.get((u.physicalid[i], "L" if left else "R")))
        out += [(bf, r.rule) for bf in found if bf]
    return out


def _clock12(s):
    """'1130A' -> 690, minutes on a 12-hour clock. Agents often mix up A and P, so it's ignored."""
    e = s.fillna("").str.extract(r"^(\d\d)(\d\d)")
    return pd.to_numeric(e[0], errors="coerce") % 12 * 60 + pd.to_numeric(e[1], errors="coerce")


def _place_days(pattern, days):
    """Weekdays for a typed pattern such as 'Y  Y' (two days, three apart; the blanks before the first
    day are lost), placed in the week where it covers most ticketed days. Returns (days, share covered)."""
    on = [i for i, c in enumerate(pattern) if c == "Y"]
    best = max(range(7 - on[-1]), key=lambda s: sum(days[i + s] for i in on))
    placed = tuple(i + best for i in on)
    return placed, sum(days[i] for i in placed) / sum(days)


def ticket_schedules(matched, start, end, susp, skip=()):
    """{block side: schedule} worked out from street cleaning tickets, leaving out block sides in `skip`."""
    t = matched[matched.minute.notna() & matched.date.between(start, end) & ~matched.date.isin(susp)
                & ~matched.bf.isin(list(skip))]
    t = pd.DataFrame(dict(bf=t.bf.values, date=t.date.values, dow=t.date.dt.dayofweek.values, minute=t.minute.values,
                          a=_clock12(t.from_hours_in_effect).values, b=_clock12(t.to_hours_in_effect).values,
                          p=t.days_parking_in_effect.fillna("").str.upper().str.replace("B", " ").str.strip().str[:7].values))
    k = t.groupby("bf").date.nunique()
    t = t[t.bf.isin(k.index[k >= MIN_DAYS])]
    out = {}
    for bf, g in t.groupby("bf"):
        h = g[g.a.notna() & g.b.notna() & (g.a != g.b)]
        p = g.p[g.p.str.fullmatch("[Y ]+")]
        if h.empty or p.empty:
            continue
        ((a, b), n_hours), = Counter(zip(h.a, h.b)).most_common(1)
        (pattern, n_days), = Counter(p).most_common(1)
        if n_hours / len(h) <= MIN_AGREE or n_days / len(p) < MIN_AGREE:
            continue
        length = (b - a) % 720
        h = h[(h.a == a) & (h.b == b)]
        late = (h.minute - a) % 720                      # minutes after the start, either half of the day
        first = ((h.minute - late) % 1440)[late <= length + 5]
        if length > MAX_LENGTH or first.empty:
            continue
        begin = first.mode().iloc[0]
        if (first == begin).sum() / len(h) <= MIN_AGREE:
            continue
        per_day = g.drop_duplicates("date").groupby("dow").size().reindex(range(7), fill_value=0).tolist()
        days, covered = _place_days(pattern, per_day)
        if covered < MIN_AGREE:
            continue
        out[bf] = dict(days=list(days), start=int(begin), end=int((begin + length) % 1440), signs=0, mixed=False,
                       src="tickets")
    return out
