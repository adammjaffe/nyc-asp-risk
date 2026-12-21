// Run: node tests/route.test.js
const assert = require("assert");
const R = require("../site/route.js");

// 3 x 3 grid of intersections, ~100 m apart. Node id = 10*row + col; row 0 is the south edge.
//   rows (east-west streets): row 0 two-way, row 1 one-way eastbound, row 2 one-way westbound
//   cols (north-south avenues): all two-way
const n = {}, e = [];
for (let r = 0; r < 3; r++) for (let c = 0; c < 3; c++) n[10 * r + c] = [-73.99 + c * 0.0012, 40.70 + r * 0.0009];
for (let r = 0; r < 3; r++) for (let c = 0; c < 2; c++) {
  const a = 10 * r + c, b = a + 1, dir = r === 0 ? 3 : r === 1 ? 1 : 2;
  // drawn west -> east: left side = north side
  e.push([a, b, 100, dir, `S${r}${c}N`, `S${r}${c}S`, `ROW ${r}`, []]);
}
for (let c = 0; c < 3; c++) for (let r = 0; r < 2; r++) {
  const a = 10 * r + c, b = a + 10;
  // drawn south -> north: left side = west side
  e.push([a, b, 100, 3, `A${c}${r}W`, `A${c}${r}E`, `AVE ${c}`, []]);
}
const g = R.buildGraph([{ n, e }]);

// two-way: the north side of row 0 is on your right only when driving west (b -> a)
let arcs = R.faceArcs(g, "S00N");
assert.deepStrictEqual([arcs[0].from, arcs[0].to], [1, 0]);
arcs = R.faceArcs(g, "S00S");
assert.deepStrictEqual([arcs[0].from, arcs[0].to], [0, 1]);
// one-way westbound row 2: both sides surveyed driving west
assert.deepStrictEqual([R.faceArcs(g, "S21N")[0].from, R.faceArcs(g, "S21S")[0].from], [22, 22]);

// Survey from the SW corner, end at the centre, passing three block sides.
const want = ["S00N", "S21S", "A20E"];
const res = R.surveyRoute(g, 0, 11, want);
assert.deepStrictEqual(res.missed, []);
assert.deepStrictEqual(new Set(res.order.map((o) => o.face)), new Set(want));
// every step must be legal for its street's direction
for (const s of res.steps) {
  const ed = g.edges[s.ix];
  assert.ok(ed.dir === 3 || (ed.dir === 1) === s.fwd, "drove the wrong way down a one-way");
}
// no U-turns
for (let i = 1; i < res.steps.length; i++) assert.notStrictEqual(res.steps[i].ix, res.steps[i - 1].ix, "U-turn");
// the route is continuous
const line = R.routeLine(g, res.steps);
assert.deepStrictEqual(line[0], n[0]);
assert.deepStrictEqual(line[line.length - 1], n[11]);
const dirs = R.directions(g, res.steps);
assert.ok(dirs.length >= 2 && dirs[0].turn === "Start on");
console.log(`route tests passed (${res.metres} m, ${dirs.map((d) => d.turn + " " + d.street).join("; ")})`);
