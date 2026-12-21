"""Driving graph for the best-spot finder: street segments with one-way direction, in ~1 km tiles.

Usage:  python pipeline/streets.py [--data data/raw] [--out site/data]

Reads the centerline already downloaded by fetch.py (inkn-q76z, which has `trafdir`) and writes
  site/data/roads/<tile>.json   {"n": {node: [lon, lat]}, "e": [[from, to, metres, dir, lbf, rbf, street, mid]]}
  site/data/roads/index.json    list of tile keys
dir: 1 = one-way along the drawn direction, 2 = one-way against it, 3 = two-way.
lbf / rbf: block face ids on the left / right of the drawn direction (the same ids as the site's
block tiles), so the browser knows which side of the street a driver passes. `mid` holds the
segment's interior points (rounded, simplified) for drawing the route.
Non-vehicular segments (pedestrian malls, stairs) are left out. Tile keys match build.py (TILE 0.01).
"""
import argparse
import glob
import json
import math
import os

import numpy as np
import pandas as pd
from pyproj import Transformer
from scipy.spatial import cKDTree
from shapely import wkt
from shapely.geometry import LineString
from shapely.ops import transform
import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)

TILE = 0.01
SNAP_FT = 3.0           # segment ends closer than this are the same intersection
DIRS = {"FT": 1, "TF": 2, "TW": 3}

to_ft = Transformer.from_crs("EPSG:4326", "EPSG:2263", always_xy=True).transform
to_ll = Transformer.from_crs("EPSG:2263", "EPSG:4326", always_xy=True).transform


def bf_id(v):
    return v if isinstance(v, str) and v not in ("0", "") else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/raw")
    ap.add_argument("--out", default="site/data")
    args, _ = ap.parse_known_args()

    c = pd.read_csv(os.path.join(args.data, "centerline.csv"), dtype=str).dropna(subset=["the_geom"])
    c = c[c.trafdir.isin(DIRS)]
    segs = []
    for r in c.itertuples(index=False):
        g = wkt.loads(r.the_geom)
        # keep the drawn order: left/right block faces and trafdir are relative to it
        pts = [p for part in (g.geoms if g.geom_type == "MultiLineString" else [g]) for p in part.coords]
        if len(pts) < 2:
            continue
        ln = transform(to_ft, LineString(pts))
        segs.append((r, pts, ln))
    print(f"  {len(segs):,} drivable segments")

    ends = np.array([[*s[2].coords[0]] for s in segs] + [[*s[2].coords[-1]] for s in segs])
    tree = cKDTree(ends)
    parent = list(range(len(ends)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, j in tree.query_pairs(SNAP_FT):
        a, b = find(i), find(j)
        if a != b:
            parent[max(a, b)] = min(a, b)
    roots = [find(i) for i in range(len(ends))]
    ids = {r: k for k, r in enumerate(sorted(set(roots)))}
    node = [ids[r] for r in roots]
    n = len(segs)
    node_ll = {}
    for i, rt in enumerate(roots):
        if node[i] not in node_ll:
            x, y = ends[i]
            lon, lat = to_ll(x, y)
            node_ll[node[i]] = [round(lon, 5), round(lat, 5)]
    print(f"  {len(ids):,} intersections")

    tiles = {}
    for k, (r, pts, ln) in enumerate(segs):
        a, b = node[k], node[n + k]
        if a == b and ln.length < 50:
            continue
        mid_ll = transform(to_ll, ln.simplify(3))
        inner = [[round(x, 5), round(y, 5)] for x, y in list(mid_ll.coords)[1:-1]]
        m = transform(to_ll, ln.interpolate(0.5, normalized=True))
        key = f"{math.floor(m.x / TILE)}_{math.floor(m.y / TILE)}"
        t = tiles.setdefault(key, {"n": {}, "e": []})
        t["n"][str(a)] = node_ll[a]
        t["n"][str(b)] = node_ll[b]
        street = (r.full_street_name or "").strip() if isinstance(r.full_street_name, str) else ""
        t["e"].append([a, b, round(ln.length * 0.3048, 1), DIRS[r.trafdir],
                       bf_id(r.l_blockfaceid), bf_id(r.r_blockfaceid), street, inner])

    outdir = os.path.join(args.out, "roads")
    os.makedirs(outdir, exist_ok=True)
    for f in glob.glob(os.path.join(outdir, "*.json")):
        os.remove(f)
    for key, t in tiles.items():
        with open(os.path.join(outdir, key + ".json"), "w") as f:
            json.dump(t, f, separators=(",", ":"))
    with open(os.path.join(outdir, "index.json"), "w") as f:
        json.dump(sorted(tiles), f, separators=(",", ":"))
    size = sum(os.path.getsize(p) for p in glob.glob(os.path.join(outdir, "*.json")))
    print(f"  wrote {len(tiles):,} road tiles ({size / 1e6:.1f} MB) to {outdir}")


if __name__ == "__main__":
    main()
