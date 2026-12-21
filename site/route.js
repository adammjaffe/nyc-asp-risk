// Survey route for the best-spot finder: a drive that passes each chosen block side on the side
// you can park on, then ends back at the destination so the driver can go round again.
//
// Road data: data/roads/<tile>.json from pipeline/streets.py (NYC street centerline with one-way
// direction). Rules encoded here:
//   * one-way street: drive with traffic; you pass (and can park on) both sides
//   * two-way street: you park on your right, so a block side is surveyed only when it's on your right
// No turn restrictions are in the City's data, so a suggested turn can occasionally be illegal:
// the page says to follow the signs.

(function (root) {
  const SPEED_MPS = 15 * 0.44704;   // survey driving speed, 15 mph, for time estimates

  // ------------------------------------------------------------------ graph

  // tiles: array of {n: {id: [lon, lat]}, e: [[a, b, metres, dir, lbf, rbf, street, mid]]}
  function buildGraph(tiles) {
    const nodes = new Map(), edges = [], out = new Map(), byFace = new Map();
    const seen = new Set();
    for (const t of tiles) {
      if (!t) continue;
      for (const [id, ll] of Object.entries(t.n)) nodes.set(+id, ll);
      for (const e of t.e) {
        const [a, b, len, dir, lbf, rbf, st, mid] = e;
        const key = `${a}|${b}|${lbf}|${rbf}|${len}`;
        if (seen.has(key)) continue;
        seen.add(key);
        const ix = edges.length;
        edges.push({ a, b, len, dir, lbf, rbf, st, mid });
        if (dir === 1 || dir === 3) push(out, a, { ix, fwd: true, to: b });
        if (dir === 2 || dir === 3) push(out, b, { ix, fwd: false, to: a });
        if (lbf) push(byFace, lbf, ix);
        if (rbf) push(byFace, rbf, ix);
      }
    }
    return { nodes, edges, out, byFace };
  }
  function push(m, k, v) { const a = m.get(k); if (a) a.push(v); else m.set(k, [v]); }

  // Directed traversals of `face` that pass it on a side you may park on.
  function faceArcs(g, face) {
    const arcs = [];
    for (const ix of g.byFace.get(face) || []) {
      const e = g.edges[ix];
      const onLeft = e.lbf === face;
      let fwd;
      if (e.dir === 1) fwd = true;
      else if (e.dir === 2) fwd = false;
      else fwd = !onLeft;              // two-way: keep the block side on your right
      arcs.push({ ix, fwd, from: fwd ? e.a : e.b, to: fwd ? e.b : e.a, face });
    }
    return arcs;
  }

  // ------------------------------------------------------------------ shortest paths

  function heapPush(h, x) {
    h.push(x);
    let i = h.length - 1;
    while (i > 0) { const p = (i - 1) >> 1; if (h[p][0] <= h[i][0]) break; [h[p], h[i]] = [h[i], h[p]]; i = p; }
  }
  function heapPop(h) {
    const top = h[0], last = h.pop();
    if (h.length) {
      h[0] = last;
      let i = 0;
      for (;;) {
        const l = 2 * i + 1, r = l + 1;
        let m = i;
        if (l < h.length && h[l][0] < h[m][0]) m = l;
        if (r < h.length && h[r][0] < h[m][0]) m = r;
        if (m === i) break;
        [h[m], h[i]] = [h[i], h[m]]; i = m;
      }
    }
    return top;
  }
  // ------------------------------------------------------------------ nearest node

  function nearestNode(g, lat, lon, needOut = true) {
    const kx = 111320 * Math.cos(lat * Math.PI / 180), ky = 110540;
    let best = null, bd = Infinity;
    for (const [id, [x, y]] of g.nodes) {
      if (needOut && !(g.out.get(id) || []).length) continue;
      const d = Math.hypot((x - lon) * kx, (y - lat) * ky);
      if (d < bd) { bd = d; best = id; }
    }
    return best;
  }

  // ------------------------------------------------------------------ shortest paths over turns

  // Search state = the step just driven (edge + direction), so turns can be priced:
  // U-turns are heavily penalised (illegal in much of the city), left turns a little.
  const UTURN_M = 600, LEFT_M = 25, RIGHT_M = 5;
  const sid = (s) => s.ix * 2 + (s.fwd ? 1 : 0);
  function turnCost(g, inS, outS) {
    if (!inS) return 0;
    if (inS.ix === outS.ix) return UTURN_M;
    const a = endBearing(g, inS), b = startBearing(g, outS);
    const d = ((b - a + 540) % 360) - 180;
    if (Math.abs(d) > 150) return UTURN_M;
    return d < -30 ? LEFT_M : d > 30 ? RIGHT_M : 0;
  }
  function startBearing(g, s) { const c = stepCoords(g, s); return bearing(c[0], c[1]); }
  function endBearing(g, s) { const c = stepCoords(g, s); return bearing(c[c.length - 2], c[c.length - 1]); }

  // from {node, inStep}: cost to have just driven each reachable step
  function search(g, src) {
    const dist = new Map(), prev = new Map(), heap = [];
    for (const s of g.out.get(src.node) || []) {
      const step = { ix: s.ix, fwd: s.fwd, from: src.node, to: s.to };
      const d = g.edges[s.ix].len + turnCost(g, src.inStep, step);
      if (d < (dist.get(sid(step)) ?? Infinity)) { dist.set(sid(step), d); prev.set(sid(step), { step, p: null }); heapPush(heap, [d, step]); }
    }
    while (heap.length) {
      const [d, u] = heapPop(heap);
      if (d > dist.get(sid(u))) continue;
      for (const s of g.out.get(u.to) || []) {
        const step = { ix: s.ix, fwd: s.fwd, from: u.to, to: s.to };
        const nd = d + g.edges[s.ix].len + turnCost(g, u, step);
        if (nd < (dist.get(sid(step)) ?? Infinity)) {
          dist.set(sid(step), nd); prev.set(sid(step), { step, p: sid(u) }); heapPush(heap, [nd, step]);
        }
      }
    }
    return { dist, prev };
  }
  function stepsTo(tree, key) {
    const out = [];
    for (let k = key; k != null; ) { const r = tree.prev.get(k); out.push(r.step); k = r.p; }
    return out.reverse();
  }
  // cheapest way to arrive at `node`
  function bestInto(g, tree, node) {
    let best = null, bd = Infinity;
    for (const [k, d] of tree.dist) {
      if (d >= bd) continue;
      const ix = k >> 1, fwd = (k & 1) === 1, e = g.edges[ix];
      if ((fwd ? e.b : e.a) === node) { bd = d; best = k; }
    }
    return best == null ? null : { key: best, d: bd };
  }

  // ------------------------------------------------------------------ survey

  // faces: block face ids, best first. start/end: node ids.
  // Returns {steps, metres, minutes, order: [{face, at}], missed: [face]}.
  // `at` = metres along the route where the face is first passed on the parking side.
  function surveyRoute(g, start, end, faces, opts = {}) {
    const arcsOf = new Map(faces.map((f) => [f, faceArcs(g, f)]).filter(([, a]) => a.length));
    const trees = new Map();
    const tree = (st) => {
      const k = st.inStep ? "s" + sid(st.inStep) : "n" + st.node;
      if (!trees.has(k)) trees.set(k, search(g, st));
      return trees.get(k);
    };
    const s0 = { node: start, inStep: null };
    const t0 = tree(s0);
    const tasks = [...arcsOf.keys()].filter((f) => arcsOf.get(f).some((a) => t0.dist.has(sid(a))));
    const missed = faces.filter((f) => !tasks.includes(f));

    // cheapest arc of face f from state st
    function reach(st, f) {
      const t = tree(st);
      let best = null, bd = Infinity;
      for (const a of arcsOf.get(f)) { const d = t.dist.get(sid(a)); if (d != null && d < bd) { bd = d; best = a; } }
      return best && { arc: best, d: bd, t };
    }
    // the full drive for a visiting order; faces passed on the way count as visited
    function build(order) {
      let st = s0, metres = 0, cost = 0;
      const steps = [], seenAt = new Map();
      const add = (list) => {
        for (const s of list) {
          const e = g.edges[s.ix];
          for (const f of [e.lbf, e.rbf]) {
            if (!f || seenAt.has(f) || !arcsOf.has(f)) continue;
            if (arcsOf.get(f).some((a) => a.ix === s.ix && a.fwd === s.fwd)) seenAt.set(f, metres + e.len);
          }
          metres += e.len;
          steps.push(s);
        }
      };
      for (const f of order) {
        if (seenAt.has(f)) continue;
        const r = reach(st, f);
        if (!r) continue;
        cost += r.d;
        add(stepsTo(r.t, sid(r.arc)));
        st = { node: r.arc.to, inStep: steps[steps.length - 1] };
      }
      if (st.node !== end) {
        const h = bestInto(g, tree(st), end);
        if (h) { cost += h.d; add(stepsTo(tree(st), h.key)); }
      }
      return { steps, metres, cost, seenAt };
    }
    function nearestOrder() {
      const left = new Set(tasks), order = [];
      let st = s0;
      while (left.size) {
        let bf = null, br = null;
        for (const f of left) { const r = reach(st, f); if (r && (!br || r.d < br.d)) { br = r; bf = f; } }
        if (!bf) break;
        order.push(bf); left.delete(bf);
        st = { node: br.arc.to, inStep: { ...br.arc } };
      }
      return order;
    }
    let order = nearestOrder();
    let best = build(order);
    const score = (r) => r.cost + (opts.missPenalty ?? 5000) * (tasks.length - r.seenAt.size);
    let improved = true, rounds = 0;
    while (improved && rounds++ < 10) {
      improved = false;
      for (let i = 0; i < order.length - 1; i++) {
        for (let j = i + 1; j < order.length; j++) {
          const rev = [...order.slice(0, i), ...order.slice(i, j + 1).reverse(), ...order.slice(j + 1)];
          const r1 = build(rev);
          if (score(r1) < score(best) - 1) { order = rev; best = r1; improved = true; continue; }
          const mv = [...order]; const [x] = mv.splice(i, 1); mv.splice(j, 0, x);
          const r2 = build(mv);
          if (score(r2) < score(best) - 1) { order = mv; best = r2; improved = true; }
        }
      }
    }
    const visits = [...best.seenAt.entries()].sort((a, b) => a[1] - b[1]).map(([face, at]) => ({ face, at }));
    for (const f of tasks) if (!best.seenAt.has(f)) missed.push(f);
    return { steps: best.steps, metres: best.metres, minutes: best.metres / SPEED_MPS / 60, order: visits, missed };
  }

  // ------------------------------------------------------------------ geometry and directions

  function stepCoords(g, s) {
    const e = g.edges[s.ix];
    const pts = [g.nodes.get(e.a), ...e.mid, g.nodes.get(e.b)];
    return s.fwd ? pts : pts.reverse();
  }
  function routeLine(g, steps) {
    const out = [];
    for (const s of steps) {
      const c = stepCoords(g, s);
      out.push(...(out.length ? c.slice(1) : c));
    }
    return out;    // [[lon, lat], ...]
  }
  function bearing(p, q) {
    const k = Math.cos(p[1] * Math.PI / 180);
    return (Math.atan2((q[0] - p[0]) * k, q[1] - p[1]) * 180 / Math.PI + 360) % 360;
  }
  // Turn-by-turn: one line per street, with the turn onto it.
  function directions(g, steps) {
    const out = [];
    let cur = null;
    for (const s of steps) {
      const e = g.edges[s.ix], c = stepCoords(g, s);
      const name = e.st || "unnamed street";
      if (cur && cur.street === name) {
        cur.metres += e.len; cur.lastBearing = bearing(c[c.length - 2], c[c.length - 1]);
        continue;
      }
      const inB = bearing(c[0], c[1]);
      let turn = "Start on";
      if (cur) {
        const d = ((inB - cur.lastBearing + 540) % 360) - 180;
        turn = Math.abs(d) < 30 ? "Continue onto" : Math.abs(d) > 150 ? "U-turn onto" : d > 0 ? "Turn right onto" : "Turn left onto";
      }
      cur = { turn, street: name, metres: e.len, lastBearing: bearing(c[c.length - 2], c[c.length - 1]), at: c[0] };
      out.push(cur);
    }
    return out;
  }

  const api = { buildGraph, faceArcs, nearestNode, surveyRoute, routeLine, directions, SPEED_MPS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.ASPRoute = api;
})(this);
