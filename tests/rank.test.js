// Run: node tests/rank.test.js
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const { minutesFree, rankSpots } = require("../site/rank.js");

const susp = JSON.parse(fs.readFileSync(path.join(__dirname, "../pipeline/asp_suspensions.json")));
const MON_THU = { id: "mon-thu", days: [0, 3], t: [510, 600], risk: 0.4 };   // Mon & Thu 8:30-10
const TUE_FRI = { id: "tue-fri", days: [1, 4], t: [510, 600], risk: 0.4 };   // Tue & Fri 8:30-10

// Monday 2027-03-08, 6 pm. Tuesday 2027-03-09 is a suspension day in DOT's calendar.
assert.ok(susp["2027-03-09"], "expected 2027-03-09 to be suspended");
const monEve = { y: 2027, m: 3, d: 8, min: 18 * 60 };
let r = rankSpots([{ rec: MON_THU, walkMin: 2 }, { rec: TUE_FRI, walkMin: 2 }], monEve, susp);
assert.strictEqual(r[0].rec.id, "tue-fri");
assert.strictEqual(r[0].free.next, "2027-03-12");             // free until Friday
assert.deepStrictEqual(r[0].free.skipped, ["2027-03-09"]);
assert.strictEqual(r[1].free.next, "2027-03-11");             // Mon/Thu only until Thursday

// Ordinary Monday evening (no holiday): Mon/Thu wins, free until Thursday vs Tuesday.
const plainMon = { y: 2027, m: 3, d: 1, min: 18 * 60 };
r = rankSpots([{ rec: MON_THU }, { rec: TUE_FRI }], plainMon, susp);
assert.strictEqual(r[0].rec.id, "mon-thu");

// Inside a window you can't park yet.
const f = minutesFree(TUE_FRI, { y: 2027, m: 3, d: 2, min: 540 }, susp);
assert.strictEqual(f.inWindow, true);

// Default: an extra day free (Fri vs Thu) is worth 30 min of round-trip walking = 15 min each way.
r = rankSpots([{ rec: MON_THU, walkMin: 1 }, { rec: TUE_FRI, walkMin: 14 }], monEve, susp);
assert.strictEqual(r[0].rec.id, "tue-fri");
r = rankSpots([{ rec: MON_THU, walkMin: 1 }, { rec: TUE_FRI, walkMin: 17 }], monEve, susp);
assert.strictEqual(r[0].rec.id, "mon-thu");
// The slider: if a day is only worth 5 minutes, a 4-minute-farther walk loses.
r = rankSpots([{ rec: MON_THU, walkMin: 1 }, { rec: TUE_FRI, walkMin: 5 }], monEve, susp, { dayWorthMin: 5 });
assert.strictEqual(r[0].rec.id, "mon-thu");
console.log("rank tests passed");

// needMin: anything long enough beats anything too short, and the closest long-enough spot wins.
const SAT = { id: "sat", days: [5], t: [480, 540] };                        // Sat 8-9 AM
r = rankSpots([{ rec: TUE_FRI, walkMin: 1 }, { rec: SAT, walkMin: 6 }, { rec: MON_THU, walkMin: 3 }],
  plainMon, susp, { needMin: 36 * 60 });                                      // need 36 h from Mon 6 pm
assert.deepStrictEqual(r.map((x) => x.rec.id), ["mon-thu", "sat", "tue-fri"]);
assert.strictEqual(r[2].meets, false);
console.log("needMin tests passed");
