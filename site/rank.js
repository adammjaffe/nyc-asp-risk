// Best-spot ranking, used by spot.html.
//
// For each block face, how long can you park from `now` before you must move for a cleaning
// window that will actually be enforced? Holidays and suspensions are skipped, so on a Monday
// evening before a Tuesday holiday a Tue/Fri block beats a Mon/Thu block (free until Friday
// instead of Thursday).
//
// Inputs use the same shapes as the site's tile records:
//   rec.days = weekdays with cleaning, 0 = Monday ... 6 = Sunday
//   rec.t    = [start, end] in minutes after midnight, New York time
//   rec.risk = chance of a ticket if you stay through a window (optional)
// `now` = {y, m, d, min} in New York wall-clock time (what nyNow() in app.js returns).
// `susp` = {"YYYY-MM-DD": "name"} of days with alternate side parking suspended.

(function (root) {
  const HORIZON_DAYS = 21;
  const DAY_WORTH_MIN = 30;

  function isoDay(y, m, d) {
    return new Date(Date.UTC(y, m - 1, d)).toISOString().slice(0, 10);
  }

  // Minutes from now until the next enforced window starts. 0 if a window is on now
  // (you can't park there yet), Infinity if none within the horizon.
  function minutesFree(rec, now, susp) {
    const [start, end0] = rec.t;
    const end = end0 <= start ? end0 + 1440 : end0;
    const skipped = [];
    for (let i = 0; i < HORIZON_DAYS; i++) {
      const dt = new Date(Date.UTC(now.y, now.m - 1, now.d + i));
      const dow = (dt.getUTCDay() + 6) % 7;
      if (!rec.days.includes(dow)) continue;
      const iso = dt.toISOString().slice(0, 10);
      if (i === 0 && now.min >= end) continue;            // today's window is over
      if (susp && susp[iso]) { skipped.push(iso); continue; }
      if (i === 0 && now.min >= start) return { minutes: 0, inWindow: true, next: iso, skipped };
      return { minutes: i * 1440 + start - now.min, inWindow: false, next: iso, skipped };
    }
    return { minutes: Infinity, inWindow: false, next: null, skipped };
  }

  // Rank candidate block faces. Each candidate: {rec, walkMin} (one-way walk to the destination).
  // Everything is in minutes of the driver's time. Higher score is better:
  //   score = days free x dayWorthMin  -  2 x walkMin  -  riskWeight x risk
  // dayWorthMin (default 30): how many minutes of walking one more day without moving the car is
  // worth. The walk counts twice: to the destination now and back to the car when you move it.
  // Time to park is the same wherever you park, so it doesn't change the order.
  // opts.needMin: if set, spots free for at least that many minutes always rank above the rest
  // (closest first among them, since every one of them is long enough); the rest follow by score.
  function rankSpots(cands, now, susp, opts = {}) {
    const dayWorth = opts.dayWorthMin ?? DAY_WORTH_MIN;
    const riskWeight = opts.riskWeight ?? 0;
    const need = opts.needMin;
    return cands
      .map((c) => {
        const f = minutesFree(c.rec, now, susp);
        const hours = Math.min(f.minutes, HORIZON_DAYS * 1440) / 60;
        const meets = need == null ? null : !f.inWindow && f.minutes >= need;
        let score = f.inWindow ? -Infinity
          : (hours / 24) * dayWorth - 2 * (c.walkMin || 0) - riskWeight * (c.rec.risk || 0);
        if (meets) score = 1e6 - (c.walkMin || 0) + hours / 1e4;
        return { ...c, free: f, hours, score, meets };
      })
      .sort((a, b) => b.score - a.score);
  }

  const api = { minutesFree, rankSpots, isoDay, HORIZON_DAYS, DAY_WORTH_MIN };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.ASPRank = api;
})(this);
