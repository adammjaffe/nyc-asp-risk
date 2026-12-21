// Privacy-friendly page analytics (GoatCounter: free, no cookies, no consent banner needed).
// To turn on: create a site at https://www.goatcounter.com and put its code below, e.g. "nyc-asp-risk".
const GOATCOUNTER_CODE = "nyc-asp-risk";

(function () {
  if (!GOATCOUNTER_CODE || location.hostname === "localhost") return;
  const s = document.createElement("script");
  s.async = true;
  s.src = "https://gc.zgo.at/count.js";
  s.dataset.goatcounter = `https://${GOATCOUNTER_CODE}.goatcounter.com/count`;
  document.head.appendChild(s);
})();

// Count a named event (e.g. a lookup) without recording what was searched.
function track(name) {
  try { if (window.goatcounter && window.goatcounter.count) window.goatcounter.count({ path: name, title: name, event: true }); } catch (e) { /* ignore */ }
}
