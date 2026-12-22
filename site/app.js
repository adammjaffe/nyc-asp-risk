"use strict";
// NYC street cleaning ticket risk: front end. Static data in data/, addresses via NYC GeoSearch.

const GEOSEARCH = "https://geosearch.planninglabs.nyc/v2";
const DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const DAY_LONG = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const BORO = ["", "Manhattan", "Bronx", "Brooklyn", "Queens", "Staten Island"];
const $ = (s) => document.querySelector(s);

let META = null;
const tileCache = new Map();      // key -> Promise<array>
const drawn = new Map();          // block face id -> {rec, line}
let selected = null;

// ------------------------------------------------------------------ helpers

const ABBR = { EAST: "E", WEST: "W", NORTH: "N", SOUTH: "S", STREET: "ST", AVENUE: "AVE", PLACE: "PL", ROAD: "RD",
  BOULEVARD: "BLVD", DRIVE: "DR", PARKWAY: "PKWY", LANE: "LN", TERRACE: "TER", COURT: "CT", HIGHWAY: "HWY",
  SAINT: "ST", EXPRESSWAY: "EXPY", CONCOURSE: "CONC", PLAZA: "PLZ", AV: "AVE", STR: "ST" };
function normStreet(s) {
  return (s || "").toUpperCase().replace(/[^A-Z0-9 ]/g, " ").split(/\s+/).filter(Boolean)
    .map((t) => ABBR[t] || t).map((t) => t.replace(/^(\d+)(ST|ND|RD|TH)$/, "$1")).join(" ");
}
function houseNum(s) {
  if (!s) return null;
  s = String(s).trim().toUpperCase();
  let m = s.match(/^(\d+)\s*-\s*(\d+)[A-Z]?$/);
  if (m) return +m[1] * 1000 + +m[2];
  m = s.match(/^(\d+)/);
  return m ? +m[1] : null;
}
function fmtTime(min) {
  min = ((min % 1440) + 1440) % 1440;
  const h = Math.floor(min / 60), m = min % 60;
  if (m === 0 && h === 12) return "noon";
  if (m === 0 && h === 0) return "midnight";
  const s = h < 12 ? "AM" : "PM", h12 = h % 12 || 12;
  return m ? `${h12}:${String(m).padStart(2, "0")} ${s}` : `${h12} ${s}`;
}
function fmtDays(days) {
  if (days.length === 6 && !days.includes(6)) return "Monday to Saturday";
  if (days.length === 1) return DAY_LONG[days[0]] + "s";
  return days.map((d) => DAY_LONG[d]).join(", ").replace(/, ([^,]*)$/, " and $1");
}
function pct(x) { return Math.round(x * 100) + "%"; }
function oddsWords(r) {
  if (r >= 0.9) return "Very likely";
  if (r < 0.03) return "Unlikely, under 1 in 30";
  const n = Math.round(1 / r);
  return n <= 1 ? "Very likely" : `About 1 in ${n}`;
}
function riskColor(r) {
  return r < 0.1 ? "#2a9d4b" : r < 0.25 ? "#9ccc3d" : r < 0.5 ? "#f2b134" : r < 0.75 ? "#e8702a" : "#c8312b";
}
function esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function fmtDate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

// New York wall-clock time, independent of the visitor's time zone
function nyNow() {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", year: "numeric",
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23", weekday: "short" })
    .formatToParts(new Date()).map((x) => [x.type, x.value]));
  return { y: +p.year, m: +p.month, d: +p.day, min: +p.hour * 60 + +p.minute, dow: DAY.indexOf(p.weekday) };
}
function nextCleaning(rec) {
  const now = nyNow();
  const susp = META.upcoming_suspensions || {};
  const [start, end] = rec.t;
  const skipped = [];
  for (let i = 0; i < 21; i++) {
    const dt = new Date(Date.UTC(now.y, now.m - 1, now.d + i));
    const dow = (dt.getUTCDay() + 6) % 7;
    if (!rec.days.includes(dow)) continue;
    const iso = dt.toISOString().slice(0, 10);
    const endAdj = end <= start ? end + 1440 : end;
    if (i === 0 && now.min >= endAdj) continue;
    const label = i === 0 ? "today" : i === 1 ? "tomorrow" :
      dt.toLocaleDateString("en-US", { weekday: "long", month: "short", day: "numeric", timeZone: "UTC" });
    if (susp[iso]) { skipped.push(`${label} (${susp[iso]})`); continue; }
    const inProgress = i === 0 && now.min >= start && now.min < endAdj;
    return { label, inProgress, start, end, skipped };
  }
  return null;
}

function todaySuspension() {
  const n = nyNow();
  const iso = `${n.y}-${String(n.m).padStart(2, "0")}-${String(n.d).padStart(2, "0")}`;
  return (META.upcoming_suspensions || {})[iso] || null;
}

// ------------------------------------------------------------------ data

function tileKey(lon, lat) { return `${Math.floor(lon / META.tile)}_${Math.floor(lat / META.tile)}`; }
function loadTile(key) {
  if (!tileCache.has(key)) {
    const known = META.tiles_set.has(key);
    tileCache.set(key, known ? fetch(`data/tiles/${key}.json`).then((r) => r.json()).catch(() => []) : Promise.resolve([]));
  }
  return tileCache.get(key);
}
async function recordsAround(lat, lon) {
  const tx = Math.floor(lon / META.tile), ty = Math.floor(lat / META.tile);
  const keys = [];
  for (let dx = -1; dx <= 1; dx++) for (let dy = -1; dy <= 1; dy++) keys.push(`${tx + dx}_${ty + dy}`);
  const arrs = await Promise.all(keys.map(loadTile));
  return arrs.flat();
}

// distance in metres from point to polyline (equirectangular, fine at block scale)
function distToLine(lat, lon, coords) {
  const kx = 111320 * Math.cos(lat * Math.PI / 180), ky = 110540;
  let best = Infinity;
  for (let i = 0; i < coords.length - 1; i++) {
    const ax = (coords[i][0] - lon) * kx, ay = (coords[i][1] - lat) * ky;
    const bx = (coords[i + 1][0] - lon) * kx, by = (coords[i + 1][1] - lat) * ky;
    const dx = bx - ax, dy = by - ay, L = dx * dx + dy * dy;
    let t = L ? -(ax * dx + ay * dy) / L : 0;
    t = Math.max(0, Math.min(1, t));
    const px = ax + t * dx, py = ay + t * dy;
    best = Math.min(best, Math.hypot(px, py));
  }
  return best;
}

async function findBlockface(lat, lon, addr) {
  const recs = await recordsAround(lat, lon);
  if (!recs.length) return null;
  const scored = recs.map((r) => ({ r, d: distToLine(lat, lon, r.g) })).sort((a, b) => a.d - b.d);
  if (addr && addr.street) {
    const st = normStreet(addr.street), hn = houseNum(addr.housenumber);
    const same = scored.filter((x) => x.d < 250 && normStreet(x.r.st) === st);
    if (hn != null) {
      const exact = same.find((x) => x.r.h && x.r.h[0] % 2 === hn % 2 && hn >= x.r.h[0] && hn <= x.r.h[1]);
      if (exact) return exact.r;
      const par = same.find((x) => x.r.h && x.r.h[0] % 2 === hn % 2);
      if (par) return par.r;
    }
    if (same.length) return same[0].r;
  }
  return scored[0].d < 120 ? scored[0].r : null;
}

// ------------------------------------------------------------------ rendering

function renderResult(rec) {
  selected = rec;
  const el = $("#result");
  const nx = nextCleaning(rec);
  const window = `${fmtTime(rec.t[0])} to ${fmtTime(rec.t[1])}`;
  const range = rec.hn ? `${rec.hn[0]}–${rec.hn[1]}` : "";
  const since = fmtDate(META.start);

  let nextTxt = "";
  if (nx) {
    nextTxt = nx.inProgress ? `<strong>Cleaning window is on now</strong> (until ${fmtTime(nx.end)}).`
      : `Next: <strong>${nx.label}, ${fmtTime(nx.start)}</strong>.`;
    if (nx.skipped.length) nextTxt += ` Suspended ${esc(nx.skipped.join(", "))}.`;
  }
  const sToday = todaySuspension();
  if (sToday) nextTxt = `<strong>Alternate side parking is suspended today (${esc(sToday)}).</strong> ` + nextTxt;

  const facts = [];
  facts.push(`Tickets were written here on <strong>${rec.k}</strong> of ${rec.n} scheduled cleaning days since ${since} (${rec.tix} tickets in all).`);
  if (rec.off != null && rec.k >= 5) {
    const o = rec.off;
    facts.push((o <= 5 ? "Tickets here are usually written right at the start of the window."
      : `Tickets here are usually written about ${o} minutes after the window starts.`) +
      (rec.oh ? ` <button class="link" type="button" id="ohbtn">See when</button><div id="ohist" hidden></div>` : ""));
  }
  if (rec.broom || rec.swt) {
    const b = rec.broom;
    let line = b ? `The Sanitation street sweeper came on <strong>${b.v}</strong> of ${b.of} scheduled cleaning days since ${fmtDate(b.since)} ` +
      `(<strong>${pct(b.f)}</strong>). The City's sweeper data runs through ${fmtDate(META.broom_through)}.` : "";
    if (rec.swt) {
      const typ = sweeperTypical(rec);
      line += ` ${typ} <button class="link" type="button" id="swbtn">See when the sweeper passes</button><div id="swhist" hidden></div>`;
    }
    facts.push(line.trim());
  }
  if (rec.mixed) facts.push("Signs on this block side don't all agree. Check the sign nearest your car.");

  let notice = "";
  if (rec.few) {
    const have = rec.k === 0 ? `No street cleaning ticket was recorded here in ${rec.n} cleaning windows`
      : `Tickets were recorded in only ${rec.k} of ${rec.n} cleaning windows here`;
    notice = `<div class="notice" role="note"><strong>Limited data for this block</strong>
      ${have}, too few to work out this block side's own number. The estimate is borrowed from similar block sides in the ${ordinal(rec.pr)} Precinct, so it could be well off.</div>`;
  }

  const stationNote = nearStation(rec.g) ? `<div class="notice" role="note"><strong>Near a police station</strong>
      Block sides this close to a station house tend to get fewer street cleaning tickets. That may be because police-connected cars there aren't ticketed, so this estimate may be too low for an ordinary car.</div>` : "";

  const fromTickets = rec.src === "tickets" ? `<div class="notice" role="note"><strong>Based on tickets, check the sign</strong>
      The City's data has no street cleaning sign we can place here. We worked out these days and hours from the street cleaning tickets written on this block side.</div>` : "";

  el.innerHTML = `<div class="card">
    <h2>${esc(titleCase(rec.st))}, ${rec.side} side</h2>
    <div class="where">${range ? `House numbers ${esc(range)} · ` : ""}${BORO[rec.b]}</div>
    <div class="sched"><div class="stitle">No parking ${fmtDays(rec.days)}, ${window}</div>${nextTxt ? `<div>${nextTxt}</div>` : ""}<div class="small"><a href="https://www.nyc.gov/html/dot/html/motorist/alternate-side-parking.shtml" target="_blank" rel="noopener">Snow or emergency suspensions: check DOT</a></div></div>
    ${fromTickets}
    <div>Chance an agent comes by during the window. That is the chance of a ticket if you stay parked through it, assuming an agent who comes tickets every car breaking the rule:</div>
    <div class="big"><span class="pct" style="color:${riskColor(rec.risk)}">${pct(rec.risk)}</span><span class="words">${oddsWords(rec.risk)}</span></div>
    <div class="range">Likely range ${pct(rec.lo)} to ${pct(rec.hi)}</div>
    ${calcLine(rec)}
    ${costLine(rec)}
    ${notice}
    ${stationNote}
    <ul class="facts">${facts.map((f) => `<li>${f}</li>`).join("")}</ul>
    <div class="other" id="otherside"></div>
    <details class="verify" id="verify"><summary>Check the source data for this block</summary><div id="verifybody">Loading from NYC Open Data…</div></details>
  </div>`;
  $("#verify").addEventListener("toggle", (e) => { if (e.target.open && !e.target.dataset.loaded) { e.target.dataset.loaded = 1; loadVerify(rec); } }, { once: false });
  el.hidden = false;
  $("#status").textContent = "";
  const swbtn = $("#swbtn");
  if (swbtn) swbtn.onclick = () => {
    const box = $("#swhist");
    box.hidden = !box.hidden;
    swbtn.textContent = box.hidden ? "See when the sweeper passes" : "Hide";
    if (!box.innerHTML) box.innerHTML = timingHist(rec, rec.swt.h, "pass", rec.swt.est
      ? ` <strong>Estimated:</strong> too few logged passes on this block, so this pools ${rec.swt.est} nearby blocks with the same cleaning schedule.`
      : " From DSNY's SweepNYC log for this street segment on this side's cleaning days.");
  };
  const ohbtn = $("#ohbtn");
  if (ohbtn) ohbtn.onclick = () => {
    const box = $("#ohist");
    box.hidden = !box.hidden;
    ohbtn.textContent = box.hidden ? "See when" : "Hide";
    if (!box.innerHTML) box.innerHTML = timingHist(rec);
  };
  showOtherSide(rec);
  highlight(rec);
}

// short account of the risk number for one block side (formulas: METHODS.md)
function calcLine(rec) {
  const count = rec.k
    ? `In <strong>${rec.k}</strong> of them someone got a street cleaning ticket here (${(rec.k / rec.n * 100).toFixed(1)}%). This undercounts how many times a patrol agent visited, since an agent can visit and not write a ticket.`
    : "No one got a street cleaning ticket here in any of them. A patrol agent may still have visited, since an agent can visit and not write a ticket.";
  const how = rec.few
    ? "There are too few tickets here to work that out for this block side alone, so we estimated how many times a patrol agent visited from similar block sides in the precinct."
    : "We estimated how many times a patrol agent visited by checking nearby blocks on their route.";
  return `<details class="calc"><summary>How this number was calculated</summary>
    <p>There were <strong>${rec.n}</strong> cleaning windows in the data. ${count}</p>
    <p>${how} We estimate an agent comes in about <strong>${pct(rec.risk)}</strong> of windows.</p>
    <p class="small"><a href="https://github.com/adammjaffe/nyc-asp-risk/blob/main/METHODS.md#how-often-an-agent-comes" target="_blank" rel="noopener">Full method</a></p></details>`;
}

function costLine(rec) {
  const f = META.stats && META.stats.fines;
  if (!f) return "";
  const years = (new Date(META.end) - new Date(META.start)) / (365.25 * 864e5);
  const perYear = Math.round((rec.risk * (rec.n / years) * f.fine) / 5) * 5;
  const late = f.late_share ? ` About ${Math.round(f.late_share * 100)}% of ${f.year} tickets picked up late fees.` : "";
  return `<div class="cost"><strong>Ticket: $${f.fine}</strong>, up to $${f.fine + f.max_penalty} if paid late.${late}
    If you never moved your car for cleaning here, you'd expect about <strong>$${perYear.toLocaleString()} a year</strong> in tickets.</div>`;
}

// "It most often passes between 8:45 and 9 AM": the busiest 15-minute slot
function sweeperTypical(rec) {
  const bins = META.offset_bins || [-30, -15, 0, 15, 30, 45, 60, 75, 90, 105, 120, 135, 150, 165, 180];
  const h = rec.swt.h, i = h.indexOf(Math.max(...h));
  const t0 = rec.t[0] + bins[i], t1 = rec.t[0] + bins[i + 1];
  return `It most often passes${rec.swt.est ? " (estimated)" : ""} between ${fmtTime(t0)} and ${fmtTime(t1)}.`;
}

// histogram of when tickets were written on this block side, in clock time
function timingHist(rec, counts = rec.oh, noun = "ticket", note = "") {
  const bins = META.offset_bins || [-30, -15, 0, 15, 30, 45, 60, 75, 90, 105, 120, 135, 150, 165, 180];
  const len = (rec.t[1] <= rec.t[0] ? rec.t[1] + 1440 : rec.t[1]) - rec.t[0];
  // trim empty bins at the ends, but always show the whole window
  let lo = counts.findIndex((v) => v > 0), hi = counts.length - 1 - [...counts].reverse().findIndex((v) => v > 0);
  lo = Math.min(lo, bins.indexOf(0)); hi = Math.max(hi, bins.findIndex((b) => b >= len) - 1);
  hi = Math.min(Math.max(hi, lo), counts.length - 1);
  const vals = counts.slice(lo, hi + 1), max = Math.max(...vals, 1), total = counts.reduce((a, b) => a + b, 0);
  const cols = vals.map((v, i) => {
    const b0 = bins[lo + i], inWin = b0 >= 0 && b0 < len;
    const share = total ? Math.round((v / total) * 100) : 0;
    const label = `${fmtTime(rec.t[0] + b0)}–${fmtTime(rec.t[0] + bins[lo + i + 1])}: ${noun === "ticket" ? `${v} ticket${v === 1 ? "" : "s"}` : `${share}% of passes`}`;
    return `<div class="hcol${inWin ? " win" : ""}" title="${label}"><div class="hbar" style="height:${(v / max) * 100}%"></div></div>`;
  }).join("");
  const ticks = vals.map((_, i) => { const b0 = bins[lo + i]; return `<span>${b0 % 30 === 0 ? fmtTime(rec.t[0] + b0).replace(" AM", "a").replace(" PM", "p") : ""}</span>`; }).join("");
  return `<div class="hist" role="img" aria-label="Tickets by time written">${cols}</div><div class="hticks">${ticks}</div>
    <div class="hnote">${noun === "ticket" ? `${total} tickets` : `${total} logged sweeper passes`} in 15-minute slots. Shaded: the posted window (${fmtTime(rec.t[0])}–${fmtTime(rec.t[1])}). Hover a bar for the count.${note}</div>`;
}

// ------------------------------------------------------------------ spot-check panel (live from NYC Open Data)

const OD = "https://data.cityofnewyork.us";
const BORO_PRECINCTS = { 1: [1, 34], 2: [40, 52], 3: [60, 94], 4: [100, 115], 5: [120, 123] };
const SIDE_LETTER = { north: "N", south: "S", east: "E", west: "W" };
function odUrl(id, params) { return `${OD}/resource/${id}.json?` + new URLSearchParams(params).toString(); }
async function odQuery(id, params) {
  const r = await fetch(odUrl(id, params));
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}
function table(head, rows, cls = "") {
  return `<table class="vt ${cls}"><thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((r) => `<tr${r.cls ? ` class="${r.cls}"` : ""}>${r.cells.map((c) => `<td>${esc(c ?? "")}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
}
function srcLinks(id, params, label) {
  return `<div class="src"><a href="${OD}/d/${id}" target="_blank" rel="noopener">${label} dataset</a> · <a href="${esc(odUrl(id, params))}" target="_blank" rel="noopener">this query as raw data</a></div>`;
}
const isoDay = (s) => (s || "").slice(0, 10);

async function loadVerify(rec) {
  const box = $("#verifybody");
  const parts = [];
  box.innerHTML = "Loading from NYC Open Data…";

  // 1. Signs near this block side
  const [x1, y1, x2, y2] = rec.sb || [];
  if (rec.sb) {
    const pad = 60;
    const params = {
      $select: "on_street,from_street,to_street,side_of_street,sign_description,order_completed_on_date",
      $where: `record_type='Current' AND (sign_description like '%BROOM%' OR sign_description like '%BRROM%') AND sign_x_coord between ${x1 - pad} and ${x2 + pad} AND sign_y_coord between ${y1 - pad} and ${y2 + pad}`,
      $limit: 60,
    };
    try {
      const rows = await odQuery("nfid-uabd", params);
      const letter = SIDE_LETTER[rec.side];
      const st = normStreet(rec.st);
      const mine = rows.filter((r) => normStreet(r.on_street) === st);
      mine.sort((a, b) => (b.side_of_street === letter) - (a.side_of_street === letter));
      // collapse identical signs (same side, text and block) into one row with a count
      const grouped = [];
      for (const r of mine) {
        const key = [r.side_of_street, r.sign_description, r.from_street, r.to_street].join("|");
        const g = grouped.find((x) => x.key === key);
        if (g) g.n++; else grouped.push({ key, n: 1, r });
      }
      parts.push(`<h4>Street cleaning signs on ${esc(titleCase(rec.st))} here (${mine.length})</h4>
        <p class="note">From DOT's sign inventory. Rows on the ${rec.side} side (${letter}) are bold; that's the side shown above.</p>` +
        (mine.length ? table(["Side", "Signs", "Sign text", "Between", "Installed"], grouped.map(({ r, n }) => ({
          cls: r.side_of_street === letter ? "mine" : "",
          cells: [r.side_of_street, `×${n}`, r.sign_description.replace(/\(SUPERSEDES.*$/, "").replace(/\(SANITATION BROOM SYMBOL\)\s*/, ""),
            `${titleCase(r.from_street || "")} – ${titleCase(r.to_street || "")}`, isoDay(r.order_completed_on_date)],
        }))) : rec.src === "tickets" ? "<p>None on file for this block side. Its schedule comes from the tickets below.</p>"
          : rec.src ? "<p>DOT lists a sign for this block side but not its exact position, so it isn't shown here. We placed it by its cross streets.</p>"
            : "<p>No matching signs returned.</p>") + srcLinks("nfid-uabd", params, "Parking Regulation Locations and Signs"));
    } catch (e) { parts.push(`<p>Couldn't load signs (${esc(e.message)}).</p>`); }
  }
  box.innerHTML = parts.join("") + "<p>Loading tickets…</p>";

  // 2. Street cleaning tickets on this block side (latest two fiscal years)
  const ds = Object.entries(META.ticket_datasets || {}).sort().slice(-2).reverse();
  const [plo, phi] = BORO_PRECINCTS[rec.b] || [0, 200];
  const tix = [];
  let shownParams = null, shownId = null;
  const within = (hn, r) => r && hn % 2 === r[0] % 2 && hn >= r[0] && hn <= r[1];
  for (const [fy, id] of ds) {
    // F = in front of the house number, O = across the street from it; the column was renamed in FY2027
    const front = +fy >= 2027 ? "violation_in_front_of_or_opposite" : "violation_in_front_of_or";
    const params = {
      $select: `summons_number,issue_date,violation_time,house_number,street_name,violation_precinct,${front} AS front`,
      $where: `violation_code=21 AND street_code1=${+rec.sc.slice(1)} AND violation_precinct between ${plo} and ${phi}`,
      $order: "issue_date DESC", $limit: 5000,
    };
    if (!shownParams) { shownParams = params; shownId = id; }
    try {
      const rows = await odQuery(id, params);
      for (const r of rows) {
        const hn = houseNum(r.house_number);
        if (hn == null || !within(hn, r.front === "O" ? rec.ho : rec.h)) continue;
        tix.push({ ...r, fy });
      }
    } catch (e) { parts.push(`<p>Couldn't load FY${fy} tickets (${esc(e.message)}).</p>`); }
  }
  tix.sort((a, b) => (b.issue_date + b.violation_time).localeCompare(a.issue_date + a.violation_time));
  const fys = ds.map(([fy]) => fy).sort().join("–");
  parts.push(`<h4>Street cleaning tickets on this block side, FY${fys} (${tix.length.toLocaleString()})</h4>
    <p class="note">Code 21 (street cleaning) tickets on this street ${rec.hn ? `in front of house numbers ${esc(rec.hn.join("–"))}, or ` : ""}marked "opposite" a house number across the street. Newest 25 shown. The City's fiscal year starts July 1.</p>` +
    (tix.length ? table(["Date", "Time", "House #", "Street as written", "Summons #"], tix.slice(0, 25).map((r) => ({
      cells: [isoDay(r.issue_date), (r.violation_time || "").replace(/^(\d\d)(\d\d)([AP])$/, "$1:$2 $3M"), (r.front === "O" ? "Opposite " : "") + r.house_number, r.street_name, r.summons_number],
    }))) : "<p>No tickets found.</p>") + (shownId ? srcLinks(shownId, shownParams, `Parking Violations Issued FY${ds[0][0]}`) : ""));
  box.innerHTML = parts.join("") + "<p>Loading sweeper visits…</p>";

  // 3. Sweeper visits on this street segment
  const sp = { $select: "date_visited", $where: `physical_id='${rec.pid}'`, $order: "date_visited DESC", $limit: 15 };
  try {
    const rows = await odQuery("c23c-uwsm", sp);
    parts.push(`<h4>Latest sweeper visits on this street segment</h4>
      <p class="note">DSNY's SweepNYC log for this segment (both sides of the street). Newest 15 shown.</p>` +
      (rows.length ? table(["Date", "Time"], rows.map((r) => ({ cells: [isoDay(r.date_visited), (r.date_visited || "").slice(11, 16)] }))) : "<p>No visits logged.</p>") +
      srcLinks("c23c-uwsm", sp, "SweepNYC Street Cleaning"));
  } catch (e) { parts.push(`<p>Couldn't load sweeper visits (${esc(e.message)}).</p>`); }
  box.innerHTML = parts.join("");
}

async function showOtherSide(rec) {
  const c = rec.g[Math.floor(rec.g.length / 2)];
  const recs = await recordsAround(c[1], c[0]);
  const other = recs.find((r) => r.pid === rec.pid && r.id !== rec.id);
  const box = $("#otherside");
  if (!box || selected !== rec) return;
  if (other) {
    box.innerHTML = `Other side of the street (${other.side} side): <strong>${pct(other.risk)}</strong>,
      ${fmtDays(other.days)} ${fmtTime(other.t[0])}–${fmtTime(other.t[1])}. <button class="link" type="button">Show</button>`;
    box.querySelector("button").onclick = () => renderResult(other);
  } else {
    box.textContent = "No street cleaning schedule found for the other side of this street.";
  }
}
function ordinal(n) {
  const s = ["th", "st", "nd", "rd"], v = n % 100;
  return n + (s[(v - 20) % 10] || s[v] || s[0]);
}
function titleCase(s) {
  return s.toLowerCase().replace(/\b([a-z])/g, (m) => m.toUpperCase()).replace(/\b(\d+)(St|Nd|Rd|Th)\b/g, (m, a, b) => a + b.toLowerCase())
    .replace(/^(E|W|N|S) /, (m) => m);
}

// ------------------------------------------------------------------ map

const map = L.map("map", { zoomControl: true }).setView([40.7128, -73.95], 12);
// Basemap: OpenStreetMap's standard tiles (free, no key; light use per the OSM tile usage policy).
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors', maxZoom: 19,
}).addTo(map);
const layer = L.layerGroup().addTo(map);
let marker = null;

const legend = L.control({ position: "bottomright" });
legend.onAdd = () => {
  const d = L.DomUtil.create("div", "legend");
  d.innerHTML = "<strong>Ticket risk</strong><br>" + [[0.05, "under 10%"], [0.2, "10–25%"], [0.4, "25–50%"], [0.6, "50–75%"], [0.9, "over 75%"]]
    .map(([r, t]) => `<i style="background:${riskColor(r)}"></i>${t}`).join("<br>") +
    '<br><i style="background:#c9ced6"></i>no color: no cleaning schedule found<br><small>Zoom in to see blocks</small>';
  return d;
};
legend.addTo(map);

async function drawVisible() {
  if (!META || map.getZoom() < 15) { layer.clearLayers(); drawn.clear(); return; }
  const b = map.getBounds();
  const keys = [];
  for (let x = Math.floor(b.getWest() / META.tile); x <= Math.floor(b.getEast() / META.tile); x++)
    for (let y = Math.floor(b.getSouth() / META.tile); y <= Math.floor(b.getNorth() / META.tile); y++) keys.push(`${x}_${y}`);
  if (keys.length > 40) return;
  const recs = (await Promise.all(keys.map(loadTile))).flat();
  for (const rec of recs) {
    if (drawn.has(rec.id)) continue;
    const line = L.polyline(rec.g.map(([x, y]) => [y, x]), { color: riskColor(rec.risk), weight: 5, opacity: 0.85 })
      .on("click", () => { renderResult(rec); });
    line.bindTooltip(`${titleCase(rec.st)} (${rec.side} side): ${pct(rec.risk)}`, { sticky: true });
    line.addTo(layer);
    drawn.set(rec.id, { rec, line });
  }
  if (selected) highlight(selected, false);
}
map.on("moveend", drawVisible);

function highlight(rec, pan = true) {
  for (const { rec: r, line } of drawn.values()) line.setStyle({ weight: r.id === rec.id ? 10 : 5, opacity: r.id === rec.id ? 1 : 0.6 });
  if (pan) {
    const bounds = L.latLngBounds(rec.g.map(([x, y]) => [y, x]));
    map.fitBounds(bounds, { maxZoom: 18, padding: [60, 60] });
  }
}

// ------------------------------------------------------------------ search

async function lookup(lat, lon, addr) {
  $("#status").textContent = "Finding the block…";
  if (marker) marker.remove();
  marker = L.circleMarker([lat, lon], { radius: 7, color: "#1f5fbf", fillOpacity: 0.9 }).addTo(map);
  const rec = await findBlockface(lat, lon, addr);
  if (!rec) {
    $("#result").hidden = true;
    $("#status").textContent = "No street cleaning schedule found on this block. It may not have alternate side parking, or its signs aren't in the City's data. Check the posted signs.";
    map.setView([lat, lon], 17);
    return;
  }
  renderResult(rec);
}

let suggestions = [], active = -1, debounce = null;
$("#q").addEventListener("input", (e) => {
  clearTimeout(debounce);
  const text = e.target.value.trim();
  if (text.length < 3) { hideSugg(); return; }
  debounce = setTimeout(async () => {
    try {
      const r = await fetch(`${GEOSEARCH}/autocomplete?text=${encodeURIComponent(text)}`);
      const j = await r.json();
      suggestions = j.features.slice(0, 6);
      showSugg();
    } catch { hideSugg(); }
  }, 200);
});
$("#q").addEventListener("keydown", (e) => {
  const ul = $("#sugg");
  if (ul.hidden) return;
  if (e.key === "ArrowDown") { active = Math.min(active + 1, suggestions.length - 1); showSugg(); e.preventDefault(); }
  else if (e.key === "ArrowUp") { active = Math.max(active - 1, 0); showSugg(); e.preventDefault(); }
  else if (e.key === "Escape") hideSugg();
});
function showSugg() {
  const ul = $("#sugg");
  if (!suggestions.length) { hideSugg(); return; }
  ul.innerHTML = suggestions.map((f, i) => `<li role="option" data-i="${i}" aria-selected="${i === active}">${esc(f.properties.label.replace(/, USA$/, ""))}</li>`).join("");
  ul.hidden = false;
  ul.querySelectorAll("li").forEach((li) => li.addEventListener("mousedown", (ev) => { ev.preventDefault(); pick(suggestions[+li.dataset.i]); }));
}
function hideSugg() { $("#sugg").hidden = true; active = -1; }
function pick(f) {
  hideSugg();
  track("lookup-address");
  $("#q").value = f.properties.label.replace(/, USA$/, "");
  const [lon, lat] = f.geometry.coordinates;
  lookup(lat, lon, f.properties);
}
$("#search").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (active >= 0 && suggestions[active]) { pick(suggestions[active]); return; }
  const text = $("#q").value.trim();
  if (!text) return;
  $("#status").textContent = "Looking up the address…";
  try {
    const r = await fetch(`${GEOSEARCH}/search?text=${encodeURIComponent(text)}&size=1`);
    const j = await r.json();
    if (!j.features.length) { $("#status").textContent = "Couldn't find that address in NYC. Try adding the borough."; return; }
    pick(j.features[0]);
  } catch {
    $("#status").textContent = "The address service didn't respond. Try again, or use your location.";
  }
});
$("#gps").addEventListener("click", () => {
  if (!navigator.geolocation) { $("#status").textContent = "Your browser doesn't share location."; return; }
  $("#status").textContent = "Getting your location…";
  navigator.geolocation.getCurrentPosition(
    (p) => { track("lookup-gps"); lookup(p.coords.latitude, p.coords.longitude, null); },
    () => { $("#status").textContent = "Couldn't get your location. Check that location access is allowed, or type an address."; },
    { enableHighAccuracy: true, timeout: 15000 });
});

// ------------------------------------------------------------------ init

if (location.hash === "#about") $("#about").open = true;
fetch("data/meta.json").then((r) => r.json()).then((m) => {
  META = m;
  META.tiles_set = new Set(m.tiles);
  $("#datainfo").textContent = `Data: ${m.stats.tickets.toLocaleString()} street cleaning tickets from ${fmtDate(m.start)} to ${fmtDate(m.end)}, covering ${m.stats.blockfaces.toLocaleString()} block sides. Updated ${fmtDate(m.built)}.`;
  drawVisible();
});
