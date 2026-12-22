// Run: node tests/stations.test.js
const assert = require("assert");
const { STATIONS, nearStation } = require("../site/stations.js");

assert.strictEqual(STATIONS.length, 78);
assert.strictEqual(new Set(STATIONS.map((s) => s[0])).size, 78);
for (const [p, lat, lon] of STATIONS) {
  assert.ok(lat > 40.49 && lat < 40.92 && lon > -74.27 && lon < -73.69, `precinct ${p} is outside the city`);
}

// 24th Precinct, 151 West 100th Street
const [, lat, lon] = STATIONS.find((s) => s[0] === 24);
const north = (ft) => [[lon - 0.0005, lat + ft / 364567], [lon + 0.0005, lat + ft / 364567]];
assert.strictEqual(nearStation(north(0)), 24);
assert.strictEqual(nearStation(north(490)), 24);
assert.strictEqual(nearStation(north(510)), null);
console.log("stations tests passed");
