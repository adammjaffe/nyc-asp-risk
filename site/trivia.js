"use strict";
const $ = (s) => document.querySelector(s);
const DAY = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const fmt = (n) => n.toLocaleString("en-US");
const money = (n) => n >= 1e6 ? `$${(n / 1e6).toFixed(n >= 1e8 ? 0 : 1)} million` : `$${fmt(n)}`;
const date = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d).toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric", year: "numeric" }); };
const short = (iso) => { const [y, m, d] = iso.split("-").map(Number); return new Date(y, m - 1, d).toLocaleDateString("en-US", { month: "short", year: "numeric" }); };
const hourName = (h) => h === 0 ? "midnight" : h === 12 ? "noon" : h < 12 ? `${h} AM` : `${h - 12} PM`;
const title = (s) => s.toLowerCase().replace(/\s+/g, " ").replace(/\b([a-z])/g, (m) => m.toUpperCase());
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// one-hue sequential scale (light -> dark blue)
const LO = [232, 240, 252], HI = [16, 58, 128];
const shade = (t) => `rgb(${LO.map((a, i) => Math.round(a + (HI[i] - a) * t)).join(",")})`;

const tip = $("#tip");
function hover(el, text) {
  el.addEventListener("mousemove", (e) => { tip.textContent = text; tip.style.display = "block"; tip.style.left = e.clientX + 12 + "px"; tip.style.top = e.clientY + 12 + "px"; });
  el.addEventListener("mouseleave", () => { tip.style.display = "none"; });
  el.setAttribute("title", text);
}

function bars(el, rows) {
  const max = Math.max(...rows.map((r) => r[1]));
  el.innerHTML = rows.map(([l, v]) => `<span>${esc(l)}</span><div class="bar" style="width:${(v / max) * 100}%"></div><span class="num">${fmt(v)}</span>`).join("");
}

fetch("data/trivia.json").then((r) => r.json()).then((t) => {
  $("#period").textContent = `${fmt(t.tickets)} street cleaning tickets written from ${short(t.start)} to ${short(t.end)}.`;
  const peakHour = t.by_hour.indexOf(Math.max(...t.by_hour));
  const peakDow = t.by_dow.indexOf(Math.max(...t.by_dow));
  const top = t.top_blocks[0];
  const tiles = [
    [money(t.fines_total), `in street cleaning fines written over the period (about ${money(Math.round(t.per_year * t.late.fine))} a year)`],
    [fmt(t.per_year), "tickets a year, citywide"],
    [DAY[peakDow], `is the busiest day; ${hourName(peakHour)}–${hourName(peakHour + 1)} is the busiest hour`],
    [`${fmt(t.busiest_day.tickets)}`, `tickets on the single busiest day, ${date(t.busiest_day.date)} (a typical weekday sees about ${fmt(t.median_day)})`],
    [`${t.minutes_after_start.median} min`, `typical wait after the window opens before the ticket is written. ${Math.round(t.minutes_after_start.within15 * 100)}% come in the first 15 minutes`, "#timing"],
    [`${fmt(top.tickets)}`, `tickets on the most ticketed block side: ${title(top.st)}, ${top.side} side, ${top.boro}`],
  ];
  if (t.late && t.late.late_share) tiles.push([`${Math.round(t.late.late_share * 100)}%`, `of ${t.late.year} tickets picked up late fees, up to $${t.late.max_penalty} on top of the $${t.late.fine} fine`]);
  if (t.sweeper && t.sweeper.median) tiles.push([`${Math.round(t.sweeper.median * 100)}%`, `of scheduled cleaning days get a sweeper visit on the typical block side (since ${short(t.sweeper.since)})`]);
  tiles.push([fmt(t.no_ticket_blocks), `of ${fmt(t.blocks)} block sides with cleaning signs had no tickets at all`]);
  $("#tiles").innerHTML = tiles.map(([n, l, href]) => `<div class="tile"><div class="n">${esc(n)}</div><div class="l">${esc(l)}${href ? ` <a href="${href}">See the histogram ↓</a>` : ""}</div></div>`).join("");

  // when in the window tickets are written
  if (t.offset_hist) {
    const bins = t.offset_bins, mx = Math.max(...t.offset_hist), tot = t.offset_hist.reduce((a, b) => a + b, 0);
    const lbl = (m) => m === 0 ? "start" : (m > 0 ? `+${m}` : `${m}`);
    $("#ohist").innerHTML = t.offset_hist.map((v, i) => {
      const a = bins[i], b2 = bins[i + 1];
      return `<div class="hcol${a >= 0 && a < 90 ? " win" : ""}" data-tip="${lbl(a)} to ${lbl(b2)} min: ${fmt(v)} tickets (${(v / tot * 100).toFixed(1)}%)"><div class="hbar" style="height:${(v / mx) * 100}%"></div></div>`;
    }).join("");
    $("#ohist").querySelectorAll(".hcol").forEach((c) => hover(c, c.dataset.tip));
    $("#oticks").innerHTML = t.offset_hist.map((_, i) => `<span>${bins[i] % 30 === 0 ? lbl(bins[i]) : ""}</span>`).join("");
  }

  // heat map
  const heat = $("#heat");
  const max = Math.max(...t.grid.flat());
  let html = "<span></span>" + Array.from({ length: 24 }, (_, h) => `<span class="hl">${h % 3 === 0 ? (h === 0 ? "12a" : h === 12 ? "12p" : h < 12 ? h + "a" : (h - 12) + "p") : ""}</span>`).join("");
  t.grid.forEach((row, d) => {
    html += `<span class="lab">${DAY[d].slice(0, 3)}</span>`;
    row.forEach((v, h) => { html += `<span class="c" data-d="${d}" data-h="${h}" style="background:${shade(Math.sqrt(v / max))}"></span>`; });
  });
  heat.innerHTML = html;
  heat.querySelectorAll(".c").forEach((c) => {
    const d = +c.dataset.d, h = +c.dataset.h;
    hover(c, `${DAY[d]}, ${hourName(h)}–${hourName((h + 1) % 24)}: ${fmt(t.grid[d][h])} tickets`);
  });
  $("#scalebar").style.background = `linear-gradient(90deg, ${shade(0)}, ${shade(1)})`;

  bars($("#dow"), t.by_dow.map((v, i) => [DAY[i], v]));
  bars($("#boro"), Object.entries(t.by_boro).sort((a, b) => b[1] - a[1]));

  $("#blocks tbody").innerHTML = t.top_blocks.map((b, i) => `<tr><td>${i + 1}</td>
    <td>${esc(title(b.st))}, ${esc(b.side)} side${b.hn ? ` (${esc(b.hn)})` : ""}, ${esc(b.boro)}</td>
    <td class="num">${fmt(b.tickets)}</td><td class="num">${fmt(b.days)} of ${fmt(b.of)}</td><td class="num">$${fmt(b.fines)}</td></tr>`).join("");
  if (t.top_segments) $("#segments tbody").innerHTML = t.top_segments.map((b, i) => `<tr><td>${i + 1}</td>
    <td>${esc(title(b.st))}${b.hn ? ` (${esc(b.hn)})` : ""}, ${esc(b.boro)}</td>
    <td class="num">${fmt(b.tickets)}</td><td class="num">${b.per_day.toFixed(1)}</td><td class="num">$${fmt(b.fines)}</td></tr>`).join("");
  $("#streets tbody").innerHTML = t.top_streets.map((s, i) => `<tr><td>${i + 1}</td><td>${esc(title(s.st))}, ${esc(s.boro)}</td><td class="num">${fmt(s.tickets)}</td></tr>`).join("");
});
