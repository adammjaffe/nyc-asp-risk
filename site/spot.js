"use strict";
// Best-spot finder: rank nearby block sides by time until the next enforced cleaning and walking
// distance, then plan a drive past the best ones (rank.js, route.js). All in the browser, $0.

const GEOSEARCH = "https://geosearch.planninglabs.nyc/v2";
const WALK_MPM = 80;                 // walking speed, metres per minute (~3 mph)
const MAX_TARGETS = 8;               // block sides the drive tries to pass
const MAX_ROAD_TILES = 49;           // beyond this the approach leg is handed to a maps app
const $ = (s) => document.querySelector(s);
const DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

let META = null, ROADS = null;
const blockCache = new Map(), roadCache = new Map();
const state = { dest: null, from: null, pickOnMap: false, result: null, watch: null };

// ------------------------------------------------------------------ helpers

function esc(s) { return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])); }
function fmtTime(min) {
  min = ((min % 1440) + 1440) % 1440;
  const h = Math.floor(min / 60), m = min % 60;
  if (m === 0 && h === 12) return "noon";
  if (m === 0 && h === 0) return "midnight";
  const s = h < 12 ? "AM" : "PM", h12 = h % 12 || 12;
  return m ? `${h12}:${String(m).padStart(2, "0")} ${s}` : `${h12} ${s}`;
}
function titleCase(s) {
  return s.replace(/\s+/g, " ").trim().toLowerCase().replace(/\b([a-z])/g, (m) => m.toUpperCase())
    .replace(/\b(\d+)(St|Nd|Rd|Th)\b/g, (m, a, b) => a + b.toLowerCase());
}
function nyNow() {
  const p = Object.fromEntries(new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", year: "numeric",
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
    .formatToParts(new Date()).map((x) => [x.type, x.value]));
  return { y: +p.year, m: +p.month, d: +p.day, min: +p.hour * 60 + +p.minute };
}
function fmtDay(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" });
}
function fmtSpan(hours) {
  if (!isFinite(hours) || hours >= ASPRank.HORIZON_DAYS * 24) return "3+ weeks";
  if (hours < 1) return `${Math.max(0, Math.round(hours * 60))} min`;
  if (hours < 36) return `${Math.round(hours)} h`;
  const d = Math.floor(hours / 24), h = Math.round(hours - d * 24);
  return h ? `${d} d ${h} h` : `${d} days`;
}
function freeColor(c) {
  if (c.free.inWindow) return "#c8312b";
  return c.hours >= 72 ? "#1b7a3a" : c.hours >= 24 ? "#53b257" : c.hours >= 12 ? "#d1b300" : "#e8702a";
}
function distToLine(lat, lon, coords) {
  const kx = 111320 * Math.cos(lat * Math.PI / 180), ky = 110540;
  let best = Infinity;
  for (let i = 0; i < coords.length - 1; i++) {
    const ax = (coords[i][0] - lon) * kx, ay = (coords[i][1] - lat) * ky;
    const bx = (coords[i + 1][0] - lon) * kx, by = (coords[i + 1][1] - lat) * ky;
    const dx = bx - ax, dy = by - ay, L = dx * dx + dy * dy;
    let t = L ? -(ax * dx + ay * dy) / L : 0;
    t = Math.max(0, Math.min(1, t));
    best = Math.min(best, Math.hypot(ax + t * dx, ay + t * dy));
  }
  return best;
}
function metres(a, b) {   // [lat, lon] pairs
  const kx = 111320 * Math.cos(a[0] * Math.PI / 180);
  return Math.hypot((a[1] - b[1]) * kx, (a[0] - b[0]) * 110540);
}
const mid = (g) => g[Math.floor(g.length / 2)];
function tr(name) { if (typeof track === "function") track(name); }

// ------------------------------------------------------------------ data

const tkey = (x, y) => `${x}_${y}`;
function loadBlocks(key) {
  if (!blockCache.has(key))
    blockCache.set(key, META.tiles_set.has(key) ? fetch(`data/tiles/${key}.json`).then((r) => r.json()).catch(() => []) : Promise.resolve([]));
  return blockCache.get(key);
}
function loadRoads(key) {
  if (!roadCache.has(key))
    roadCache.set(key, ROADS.has(key) ? fetch(`data/roads/${key}.json`).then((r) => r.json()).catch(() => null) : Promise.resolve(null));
  return roadCache.get(key);
}
function tilesAround(lat, lon, pad) {
  const tx = Math.floor(lon / META.tile), ty = Math.floor(lat / META.tile), out = [];
  for (let dx = -pad; dx <= pad; dx++) for (let dy = -pad; dy <= pad; dy++) out.push(tkey(tx + dx, ty + dy));
  return out;
}
function tilesBetween(a, b) {   // [lat, lon] pairs, padded by one tile
  const x0 = Math.floor(Math.min(a[1], b[1]) / META.tile) - 1, x1 = Math.floor(Math.max(a[1], b[1]) / META.tile) + 1;
  const y0 = Math.floor(Math.min(a[0], b[0]) / META.tile) - 1, y1 = Math.floor(Math.max(a[0], b[0]) / META.tile) + 1;
  const out = [];
  for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) out.push(tkey(x, y));
  return out;
}

// ------------------------------------------------------------------ main search

async function run() {
  if (!state.dest) { $("#status").textContent = "Choose where you want to park first."; return; }
  if (!META || !ROADS) { $("#status").textContent = "Still loading the map data, try again in a second."; return; }
  stopFollow();
  tr("spot-find");
  const [dlat, dlon] = state.dest.ll;
  const walkMax = +$("#walk").value * WALK_MPM;
  const now = nyNow();
  const needSel = $("#need").value;
  const needMin = needSel === "" ? null : needSel === "nextam" ? 1440 - now.min + 720 : +needSel;
  $("#status").textContent = "Loading blocks and streets…";

  const recs = (await Promise.all(tilesAround(dlat, dlon, 1).map(loadBlocks))).flat();
  const cands = [];
  for (const rec of recs) {
    const m = distToLine(dlat, dlon, rec.g);
    if (m <= walkMax) cands.push({ rec, m, walkMin: m / WALK_MPM });
  }
  if (!cands.length) {
    $("#out").hidden = true;
    $("#status").textContent = "No block sides with street cleaning signs within that walk. Try a longer walk, or check that the place is in NYC.";
    drawResult(null);
    return;
  }
  const dayWorthMin = +$("#worth").value;
  const ranked = ASPRank.rankSpots(cands, now, META.upcoming_suspensions || {}, { needMin, dayWorthMin });
  const usable = ranked.filter((c) => isFinite(c.score) && c.hours >= 2);
  const targets = (needMin != null && usable.some((c) => c.meets) ? usable.filter((c) => c.meets) : usable).slice(0, MAX_TARGETS);

  // road graph: the whole trip if it's local, else just the destination area
  const from = state.from ? state.from.ll : state.dest.ll;
  let keys = tilesBetween(from, state.dest.ll), handoff = false;
  if (keys.length > MAX_ROAD_TILES) { keys = tilesAround(dlat, dlon, 1); handoff = true; }
  const g = ASPRoute.buildGraph(await Promise.all(keys.map(loadRoads)));
  const startNode = ASPRoute.nearestNode(g, from[0], from[1]);
  const endNode = ASPRoute.nearestNode(g, dlat, dlon, false);
  $("#status").textContent = "Planning the drive…";
  await new Promise((r) => setTimeout(r, 0));
  const route = startNode != null && endNode != null && targets.length
    ? ASPRoute.surveyRoute(g, startNode, endNode, targets.map((c) => c.rec.id)) : null;

  state.result = { ranked, targets, route, g, handoff, startNode, needMin, from };
  $("#status").textContent = "";
  renderList();
  drawResult(state.result);
}

// ------------------------------------------------------------------ list

function spotLine(c) {
  const r = c.rec, f = c.free;
  const until = f.inWindow ? `Cleaning now, until ${fmtTime(r.t[1])}`
    : f.next ? `Free until <strong>${fmtDay(f.next)}, ${fmtTime(r.t[0])}</strong> (${fmtSpan(c.hours)})`
      : "No cleaning in the next 3 weeks";
  const susp = META.upcoming_suspensions || {};
  const skip = f.skipped && f.skipped.length
    ? `<br>No cleaning ${f.skipped.map((d) => `${fmtDay(d).replace(/^\w+, /, "")} (${esc(susp[d] || "suspended")})`).join(", ")}` : "";
  return { title: `${esc(titleCase(r.st))}, ${r.side} side${r.hn ? ` (${esc(r.hn[0])}–${esc(r.hn[1])})` : ""}`,
    detail: `${until}${skip}<br>${Math.max(1, Math.round(c.walkMin))} min walk · ${DAY.filter((_, i) => r.days.includes(i)).join("/")} ${fmtTime(r.t[0])}–${fmtTime(r.t[1])}` };
}

function renderList() {
  const R = state.result, el = $("#out");
  const { route, targets, needMin } = R;
  const byId = new Map(R.ranked.map((c) => [c.rec.id, c]));
  let html = "";
  if (needMin != null && !targets.some((c) => c.meets))
    html += `<div class="notice"><strong>Nothing nearby is free that long</strong>These are the spots that last longest; you'd need to move before you planned.</div>`;
  if (route && route.order.length) {
    const visits = route.order.map((o) => byId.get(o.face)).filter(Boolean);
    state.result.visits = visits;
    const km = (route.metres / 1000).toFixed(1);
    html += `<div class="sum">Drive <strong>${km} km, about ${Math.max(1, Math.round(route.minutes))} min</strong> at a slow 15 mph, passing ${visits.length} of the best block sides on the side you can park on. It ends back at your destination: go round again if nothing was open.</div>`;
    html += `<div class="drive">${exportLinks(R)}<button type="button" id="follow">Follow on this map</button></div>`;
    html += gusSays(visits, R);
    if (R.handoff) html += `<div class="notice"><strong>Long trip</strong>The Google Maps link gets you there; the drive shown here starts where your route reaches the neighborhood.</div>`;
    html += `<ol class="spots">${visits.map((c, i) => {
      const s = spotLine(c);
      return `<li class="spot" data-id="${esc(c.rec.id)}"><span class="num" style="background:${freeColor(c)}">${i + 1}</span><div><div class="t">${s.title}</div><div class="d">${s.detail}</div>${c.meets === false ? `<div class="warn">Needs a move before you planned: ${Math.round(c.rec.risk * 100)}% ticket chance if you stay through it.</div>` : ""}</div></li>`;
    }).join("")}</ol>`;
    const dirs = ASPRoute.directions(R.g, route.steps);
    html += `<details class="dirs"><summary>Turn-by-turn (${dirs.length} steps)</summary><ol>${dirs.map((d) =>
      `<li>${d.turn} ${esc(titleCase(d.street))} <span class="d">(${Math.round(d.metres)} m)</span></li>`).join("")}</ol>
      <div class="hnote">No turn restrictions in the City's data: follow the signs.</div></details>`;
    if (route.missed.length) html += `<p class="hnote">${route.missed.length} good block side(s) couldn't be reached by car in the street data and were left off the drive.</p>`;
  } else {
    html += `<div class="sum">No drive could be planned here. The best block sides nearby:</div>`;
    html += `<ol class="spots">${targets.map((c, i) => { const s = spotLine(c); return `<li class="spot" data-id="${esc(c.rec.id)}"><span class="num" style="background:${freeColor(c)}">${i + 1}</span><div><div class="t">${s.title}</div><div class="d">${s.detail}</div></div></li>`; }).join("")}</ol>`;
  }
  el.innerHTML = html;
  el.hidden = false;
  el.querySelectorAll("li.spot").forEach((li) => li.addEventListener("click", () => {
    const c = byId.get(li.dataset.id);
    if (c) map.fitBounds(L.latLngBounds(c.rec.g.map(([x, y]) => [y, x])), { maxZoom: 18, padding: [80, 80] });
  }));
  const gb = $("#gpx");
  if (gb) gb.onclick = downloadGpx;
  const fb = $("#follow");
  if (fb) fb.onclick = () => (state.watch == null ? startFollow() : stopFollow());
}

// Google Maps can't keep to the parking side, so the waypoints sit on the block sides themselves,
// in drive order. Up to 8 fit in a link. Apple Maps and Waze links take one stop, so they go to the
// first block side on the drive; from there, follow the list or this map. GPX has the whole drive.
function exportLinks(R) {
  const pts = (R.visits || []).map((c) => { const [x, y] = mid(c.rec.g); return [y, x]; });
  const step = Math.max(1, Math.ceil(pts.length / 8));
  const wp = pts.filter((_, i) => i % step === 0).slice(0, 8).map(([a, b]) => `${a},${b}`);
  const p = new URLSearchParams({ api: "1", origin: `${R.from[0]},${R.from[1]}`, destination: `${state.dest.ll[0]},${state.dest.ll[1]}`, travelmode: "driving" });
  if (wp.length) p.set("waypoints", wp.join("|"));
  const first = pts[0] || state.dest.ll;
  const apple = new URLSearchParams({ saddr: `${R.from[0]},${R.from[1]}`, daddr: `${first[0]},${first[1]}`, dirflg: "d" });
  return `<a href="https://www.google.com/maps/dir/?${p.toString()}" target="_blank" rel="noopener" title="Whole drive, stops on each block side">Google Maps</a>
    <a href="https://maps.apple.com/?${apple.toString()}" target="_blank" rel="noopener" title="Directions to the first block side">Apple Maps</a>
    <a href="https://www.waze.com/ul?ll=${first[0]},${first[1]}&navigate=yes" target="_blank" rel="noopener" title="Directions to the first block side">Waze</a>
    <button type="button" id="gpx" title="The whole drive as a GPX file, for OsmAnd, Organic Maps, Gaia and most GPS apps">GPX file</button>`;
}

// GPX 1.1: the drive as a track, each block side as a numbered waypoint
function gpxFile(R) {
  const x = (s) => esc(s);
  const line = ASPRoute.routeLine(R.g, R.route.steps);
  const wpts = (R.visits || []).map((c, i) => {
    const [lon, lat] = mid(c.rec.g);
    const s = spotLine(c);
    return `  <wpt lat="${lat}" lon="${lon}"><name>${i + 1}. ${x(titleCase(c.rec.st))}, ${c.rec.side} side</name><desc>${x(s.detail.replace(/<[^>]+>/g, " ").replace(/\s+/g, " ").trim())}</desc></wpt>`;
  }).join("\n");
  const trk = line.map(([lon, lat]) => `      <trkpt lat="${lat}" lon="${lon}"/>`).join("\n");
  return `<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="nyc-asp-risk spot finder" xmlns="http://www.topografix.com/GPX/1/1">
  <metadata><name>Parking survey drive</name><time>${new Date().toISOString()}</time></metadata>
${wpts}
  <trk><name>Parking survey drive</name><trkseg>
${trk}
  </trkseg></trk>
</gpx>
`;
}
function downloadGpx() {
  tr("spot-gpx");
  const blob = new Blob([gpxFile(state.result)], { type: "application/gpx+xml" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "parking-drive.gpx";
  document.body.appendChild(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}

// Gus, the site's curbside pigeon (original mascot), with a tip that fits this search
function gusSays(visits, R) {
  const best = visits.reduce((a, c) => (c.hours > (a ? a.hours : -1) ? c : a), null);
  let tip;
  if (!best) tip = "Slim pickings. Go round once more, the curb turns over fast.";
  else if (best.free.skipped && best.free.skipped.length) tip = `Holiday bonus: ${titleCase(best.rec.st)} skips a cleaning day, so you're set for ${fmtSpan(best.hours)}.`;
  else if (best.hours >= 72) tip = `Grab ${titleCase(best.rec.st)} if it's open. ${fmtSpan(best.hours)} without moving? That's the good stuff.`;
  else if (best.hours < 24) tip = "Nothing long-term out here today. Park, set an alarm, and I'll see you at the meter.";
  else tip = "Drive slow, look for the gap, and signal early. Somebody always pulls out.";
  if (R.route && R.route.minutes > 10) tip += " Long loop, so start with number 1.";
  return `<div class="gus">${GUS_SVG}<div class="bubble"><strong>Gus says:</strong> ${esc(tip)}</div></div>`;
}
const GUS_SVG = `<svg class="gussvg" viewBox="0 0 64 64" aria-hidden="true"><use href="#gus"/></svg>`;

// ------------------------------------------------------------------ map

const map = L.map("map").setView([40.7128, -73.95], 12);
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors', maxZoom: 19,
}).addTo(map);
const layer = L.layerGroup().addTo(map);
let destMarker = null, fromMarker = null, meMarker = null;

const legend = L.control({ position: "bottomright" });
legend.onAdd = () => {
  const d = L.DomUtil.create("div", "legend");
  d.innerHTML = "<strong>Free to park for</strong><br>" + [["#1b7a3a", "3 days or more"], ["#53b257", "1–3 days"], ["#d1b300", "12–24 hours"], ["#e8702a", "under 12 hours"], ["#c8312b", "cleaning now"]]
    .map(([c, t]) => `<i style="background:${c}"></i>${t}`).join("<br>") + '<br><i style="background:#1f5fbf"></i>suggested drive';
  return d;
};
legend.addTo(map);

function setMarkers() {
  if (destMarker) destMarker.remove();
  if (fromMarker) fromMarker.remove();
  if (state.dest) destMarker = L.marker(state.dest.ll, { title: "Park near" }).addTo(map);
  if (state.from) fromMarker = L.circleMarker(state.from.ll, { radius: 7, color: "#1f5fbf", fillOpacity: 0.9 }).bindTooltip("Start").addTo(map);
}

function drawResult(R) {
  layer.clearLayers();
  setMarkers();
  if (!R) { if (state.dest) map.setView(state.dest.ll, 16); return; }
  const order = new Map((R.visits || []).map((c, i) => [c.rec.id, i + 1]));
  for (const c of R.ranked) {
    const n = order.get(c.rec.id);
    const ll = c.rec.g.map(([x, y]) => [y, x]);
    L.polyline(ll, { color: freeColor(c), weight: n ? 8 : 4, opacity: n ? 1 : 0.55 })
      .bindTooltip(`${titleCase(c.rec.st)} (${c.rec.side} side): ${c.free.inWindow ? "cleaning now" : "free " + fmtSpan(c.hours)}`, { sticky: true })
      .addTo(layer);
  }
  let bounds = L.latLngBounds([state.dest.ll]);
  if (R.route && R.route.steps.length) {
    const line = ASPRoute.routeLine(R.g, R.route.steps).map(([x, y]) => [y, x]);
    L.polyline(line, { color: "#fff", weight: 7, opacity: 0.9 }).addTo(layer);
    L.polyline(line, { color: "#1f5fbf", weight: 4, opacity: 0.9 }).addTo(layer);
    addArrows(line);
    bounds = bounds.extend(L.latLngBounds(line));
  }
  for (const c of R.visits || []) {
    const [x, y] = mid(c.rec.g);
    L.marker([y, x], { icon: L.divIcon({ className: "", html: `<div class="pin" style="background:${freeColor(c)}">${order.get(c.rec.id)}</div>`, iconSize: [26, 26], iconAnchor: [13, 13] }) }).addTo(layer);
  }
  map.fitBounds(bounds, { padding: [40, 40], maxZoom: 17 });
}

// small arrows along the drive, every ~120 m
function addArrows(line) {
  let acc = 0;
  for (let i = 1; i < line.length; i++) {
    const a = line[i - 1], b = line[i], d = metres(a, b);
    acc += d;
    if (acc < 120 || d < 15) continue;
    acc = 0;
    const k = Math.cos(a[0] * Math.PI / 180);
    const ang = Math.atan2((b[1] - a[1]) * k, b[0] - a[0]) * 180 / Math.PI;   // clockwise from north
    const m = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
    L.marker(m, { interactive: false, icon: L.divIcon({ className: "", iconSize: [16, 16], iconAnchor: [8, 8],
      html: `<div class="arrow" style="transform:rotate(${ang - 90}deg)">➤</div>` }) }).addTo(layer);
  }
}

map.on("click", (e) => {
  if (!state.pickOnMap) return;
  state.pickOnMap = false;
  document.body.classList.remove("mapmode");
  state.dest = { ll: [e.latlng.lat, e.latlng.lng], label: "Point on the map" };
  $("#dest").value = "Point on the map";
  setMarkers();
  $("#status").textContent = "";
});

// ------------------------------------------------------------------ follow along (GPS)

function startFollow() {
  if (!navigator.geolocation) return;
  tr("spot-follow");
  const R = state.result;
  const passed = new Set();
  state.watch = navigator.geolocation.watchPosition((p) => {
    const ll = [p.coords.latitude, p.coords.longitude];
    if (!meMarker) meMarker = L.circleMarker(ll, { radius: 8, color: "#fff", weight: 3, fillColor: "#1f5fbf", fillOpacity: 1 }).addTo(map);
    else meMarker.setLatLng(ll);
    map.panTo(ll);
    for (const c of R.visits || []) if (distToLine(ll[0], ll[1], c.rec.g) < 25) passed.add(c.rec.id);
    let nextSet = false;
    document.querySelectorAll("ol.spots li.spot").forEach((li) => {
      const done = passed.has(li.dataset.id);
      li.classList.toggle("passed", done);
      li.classList.toggle("next", !done && !nextSet);
      if (!done && !nextSet) nextSet = true;
    });
  }, () => { $("#status").textContent = "Couldn't get your location."; stopFollow(); }, { enableHighAccuracy: true, maximumAge: 2000 });
  const b = $("#follow"); if (b) { b.textContent = "Stop following"; b.classList.add("on"); }
}
function stopFollow() {
  if (state.watch != null) navigator.geolocation.clearWatch(state.watch);
  state.watch = null;
  if (meMarker) { meMarker.remove(); meMarker = null; }
  const b = $("#follow"); if (b) { b.textContent = "Follow on this map"; b.classList.remove("on"); }
}

// ------------------------------------------------------------------ inputs

function autocomplete(input, list, onPick) {
  let items = [], active = -1, t = null;
  const hide = () => { list.hidden = true; active = -1; };
  const show = () => {
    if (!items.length) { hide(); return; }
    list.innerHTML = items.map((f, i) => `<li role="option" data-i="${i}" aria-selected="${i === active}">${esc(f.properties.label.replace(/, USA$/, ""))}</li>`).join("");
    list.hidden = false;
    list.querySelectorAll("li").forEach((li) => li.addEventListener("mousedown", (ev) => { ev.preventDefault(); choose(items[+li.dataset.i]); }));
  };
  const choose = (f) => {
    hide();
    input.value = f.properties.label.replace(/, USA$/, "");
    const [lon, lat] = f.geometry.coordinates;
    onPick({ ll: [lat, lon], label: input.value });
  };
  input.addEventListener("input", () => {
    clearTimeout(t);
    const q = input.value.trim();
    if (q.length < 3) { hide(); return; }
    t = setTimeout(async () => {
      try { items = (await (await fetch(`${GEOSEARCH}/autocomplete?text=${encodeURIComponent(q)}`)).json()).features.slice(0, 6); show(); }
      catch { hide(); }
    }, 200);
  });
  input.addEventListener("keydown", (e) => {
    if (list.hidden) return;
    if (e.key === "ArrowDown") { active = Math.min(active + 1, items.length - 1); show(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { active = Math.max(active - 1, 0); show(); e.preventDefault(); }
    else if (e.key === "Enter" && active >= 0) { e.preventDefault(); choose(items[active]); }
    else if (e.key === "Escape") hide();
  });
  input.addEventListener("blur", () => setTimeout(hide, 150));
  // typed text without picking a suggestion: geocode on demand
  return async () => {
    const q = input.value.trim();
    if (!q || q === "Point on the map" || q === "My location") return null;
    const j = await (await fetch(`${GEOSEARCH}/search?text=${encodeURIComponent(q)}&size=1`)).json();
    if (!j.features.length) return undefined;
    const [lon, lat] = j.features[0].geometry.coordinates;
    return { ll: [lat, lon], label: q };
  };
}

const destGeocode = autocomplete($("#dest"), $("#dsugg"), (p) => { state.dest = p; setMarkers(); map.setView(p.ll, 16); });
const fromGeocode = autocomplete($("#from"), $("#fsugg"), (p) => { state.from = p; setMarkers(); });
$("#dest").addEventListener("input", () => { state.dest = null; });
$("#from").addEventListener("input", () => { state.from = null; });

function gps(cb) {
  if (!navigator.geolocation) { $("#status").textContent = "Your browser doesn't share location."; return; }
  $("#status").textContent = "Getting your location…";
  navigator.geolocation.getCurrentPosition((p) => { $("#status").textContent = ""; cb([p.coords.latitude, p.coords.longitude]); },
    () => { $("#status").textContent = "Couldn't get your location. Check that location access is allowed, or type an address."; },
    { enableHighAccuracy: true, timeout: 15000 });
}
$("#destgps").onclick = () => gps((ll) => { state.dest = { ll, label: "My location" }; $("#dest").value = "My location"; setMarkers(); map.setView(ll, 16); });
$("#fromgps").onclick = () => gps((ll) => { state.from = { ll, label: "My location" }; $("#from").value = "My location"; setMarkers(); });
$("#destmap").onclick = () => {
  state.pickOnMap = true;
  document.body.classList.add("mapmode");
  $("#status").textContent = "Tap the map where you want to park near.";
  if (window.innerWidth <= 760) $("#map").scrollIntoView({ behavior: "smooth" });
};

function worthLabel() { const v = +$("#worth").value; $("#worthv").textContent = v === 0 ? "nothing" : v % 60 ? `${v} min` : `${v / 60} h`; }
let rerun = null;
$("#worth").addEventListener("input", () => {
  worthLabel();
  clearTimeout(rerun);
  if (state.result) rerun = setTimeout(run, 400);    // re-rank and re-plan with the new weight
});
worthLabel();

$("#spotform").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    if (!state.dest) {
      const d = await destGeocode();
      if (d === undefined) { $("#status").textContent = "Couldn't find that address in NYC. Try adding the borough."; return; }
      state.dest = d;
    }
    if (!state.from && $("#from").value.trim()) {
      const f = await fromGeocode();
      if (f === undefined) { $("#status").textContent = "Couldn't find the starting address. Leave it empty to start at your destination."; return; }
      state.from = f;
    }
  } catch { $("#status").textContent = "The address service didn't respond. Try again, or use your location."; return; }
  await run();
});

// ------------------------------------------------------------------ init

Promise.all([fetch("data/meta.json").then((r) => r.json()), fetch("data/roads/index.json").then((r) => r.json())])
  .then(([m, roads]) => { META = m; META.tiles_set = new Set(m.tiles); ROADS = new Set(roads); })
  .catch(() => { $("#status").textContent = "Couldn't load the map data. Reload the page to try again."; });
