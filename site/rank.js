// Best-spot ranking (prototype, not wired into the page yet).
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

  // Rank candidate block faces. Each candidate: {rec, walkMin}. Higher score is better.
  // Score = hours free, minus a walking penalty, minus an optional ticket-risk penalty that
  // only matters when you might not get back in time (riskWeight hours per unit of risk).
  function rankSpots(cands, now, susp, opts = {}) {
    const walkCost = opts.walkCostPerMin ?? 0.5;            // hours of free time a 1-minute walk is worth
    const riskWeight = opts.riskWeight ?? 0;
    return cands
      .map((c) => {
        const f = minutesFree(c.rec, now, susp);
        const hours = Math.min(f.minutes, HORIZON_DAYS * 1440) / 60;
        const score = f.inWindow ? -Infinity
          : hours - walkCost * (c.walkMin || 0) - riskWeight * (c.rec.risk || 0);
        return { ...c, free: f, hours, score };
      })
      .sort((a, b) => b.score - a.score);
  }

  const api = { minutesFree, rankSpots, isoDay };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.ASPRank = api;
})(this);
