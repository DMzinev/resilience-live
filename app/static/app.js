"use strict";
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n) => (n == null ? "–" : Math.round(n).toLocaleString("en-GB"));
const COLORS = { normal: "#64748b", suspected: "#eab308", reported: "#f97316", confirmed: "#dc2626" };
const ago = (iso) => {
  if (!iso) return "never";
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  return s < 90 ? `${Math.round(s)} s ago` : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 172800 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`;
};
const local = (iso) => (iso ? new Date(iso).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "–");

let NET = null, SNAP = null, markers = {}, settlementLayer = null, lastMsg = 0;
const map = L.map("map", { zoomControl: true }).setView([42.3, 27.6], 10);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap contributors" }).addTo(map);
const legend = L.control({ position: "bottomleft" });
legend.onAdd = () => {
  const d = L.DomUtil.create("div", "legend");
  d.innerHTML = Object.entries(COLORS).map(([k, c]) => `<span class="dot" style="background:${c}"></span>${k}`).join("<br>") +
    `<br><span class="dot" style="background:#3b82f6"></span>hospital (OSM)`;
  return d;
};
legend.addTo(map);

document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll("nav button, .tab").forEach((x) => x.classList.remove("on"));
  b.classList.add("on"); $("#" + b.dataset.tab).classList.add("on");
}));

// ---------------------------------------------------------------- operator
const key = () => sessionStorage.getItem("opkey") || "";
$("#keyBtn").addEventListener("click", () => {
  const v = prompt("Operator key (kept only in this browser tab). Leave empty to sign out.", key());
  if (v !== null) { v ? sessionStorage.setItem("opkey", v) : sessionStorage.removeItem("opkey"); render(); }
});
async function act(crossing, action) {
  const body = { crossing, action };
  if (action === "traffic") {
    const v = prompt("Vehicles per day on this crossing (from a count or the road agency; never guessed):");
    if (v === null) return;
    const o = prompt("Average occupancy (people per vehicle, 1–5):", "1.5");
    if (o === null) return;
    const h = prompt("Expected closure hours (optional):", "");
    Object.assign(body, { vehicles_per_day: v, occupancy: o, expected_hours: h || null });
  } else {
    const note = prompt(`Note for "${action}" (optional):`, "");
    if (note === null) return;
    body.note = note;
  }
  const r = await fetch("/v1/reports", { method: "POST", headers: { "Content-Type": "application/json", "X-Operator-Key": key() }, body: JSON.stringify(body) });
  if (!r.ok) alert((await r.json()).detail || r.statusText);
}
window.act = act;
const opsButtons = (id) => key() ? `<div class="ops">
  <button onclick="act('${id}','close')">Confirm closure</button><button onclick="act('${id}','report')">Field report</button>
  <button onclick="act('${id}','open')">Reopen</button><button onclick="act('${id}','clear')">Clear override</button>
  <button onclick="act('${id}','traffic')">Traffic data</button></div>` : "";

// ---------------------------------------------------------------- map
async function loadNetwork() {
  NET = await (await fetch("/v1/network")).json();
  const [s, w, n, e] = NET.bbox;
  map.fitBounds([[s, w], [n, e]]);
  NET.hospitals.forEach((h) => L.circleMarker([h.lat, h.lon], { radius: 5, color: "#1d4ed8", fillColor: "#3b82f6", fillOpacity: 1, weight: 1 })
    .bindTooltip(esc(h.name)).addTo(map));
  NET.crossings.forEach((c, rank) => {
    c.rank = rank + 1;
    markers[c.id] = L.circleMarker([c.lat, c.lon], { radius: 5, weight: 1, color: "#0f172a", fillOpacity: 0.95 })
      .on("click", () => openCrossing(c.id)).addTo(map);
  });
  paintMarkers();
}
function paintMarkers() {
  if (!NET) return;
  const st = (SNAP && SNAP.crossings) || {};
  NET.crossings.forEach((c) => {
    const s = (st[c.id] || {}).status || "normal";
    markers[c.id].setStyle({ fillColor: COLORS[s], radius: s === "normal" ? 5 : s === "confirmed" ? 11 : 8 });
    markers[c.id].bindTooltip(`${esc(c.name)} · ${s}`);
    if (s !== "normal") markers[c.id].bringToFront();
  });
  if (settlementLayer) settlementLayer.remove();
  settlementLayer = L.layerGroup().addTo(map);
  const impact = SNAP && SNAP.situation.impact;
  (impact ? impact.settlements : []).forEach((p) => L.circleMarker([p.lat, p.lon], {
    radius: p.disconnected ? 12 : 8, color: p.disconnected ? "#dc2626" : "#f97316", weight: 3, fill: false, dashArray: p.disconnected ? null : "4 3",
  }).bindTooltip(`${esc(p.name)}: ${p.disconnected ? "cut off from hospitals" : `+${p.hospital_delta ?? "?"} min to hospital`}`).addTo(settlementLayer));
}
async function openCrossing(id) {
  const c = NET.crossings.find((x) => x.id === id);
  const inc = SNAP && SNAP.incidents.find((i) => i.crossing === id);
  const status = inc ? inc.status : "normal";
  const html = `<b>${esc(c.name)}</b> <span class="pill st-${status}">${status}</span><br>
    <span class="muted">${esc(c.id)} · road ${esc(c.road || "–")} · rank ${c.rank}/${NET.crossings.length}</span><br>
    If closed alone <span class="label">Modelled</span>: ${fmt(c.population_disconnected)} people cut off, ${fmt(c.population_losing_access)} lose 30-min hospital access.
    ${inc ? `<div style="margin-top:6px"><b>${esc(inc.rule)}</b>${inc.evidence.map(evHtml).join("")}</div>` : ""}
    <div class="ops"><button onclick="whatIf('${id}')">What-if: close for 24 h</button></div><div id="wi-${id}"></div>${opsButtons(id)}`;
  L.popup({ maxWidth: 360 }).setLatLng([c.lat, c.lon]).setContent(html).openOn(map);
}
window.whatIf = async (id) => {
  const box = document.getElementById("wi-" + id);
  box.textContent = "Modelling…";
  const r = await (await fetch("/v1/scenario", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ crossings: [id] }) })).json();
  const m = r.modelled, d = r.closed[0].detour_min;
  box.innerHTML = `<div class="ev">Detour ${d == null ? "none: no alternative road" : d + " min"} · ${m.settlements_affected} settlements affected ·
    ${fmt(m.population_disconnected)} people cut off${m.disconnected_settlements.length ? " (" + esc(m.disconnected_settlements.join(", ")) + ")" : ""} <span class="label">Modelled</span></div>`;
};

// ---------------------------------------------------------------- panels
const evHtml = (e) => `<div class="ev ${esc(e.confidence)}"><b>${esc(e.source)}</b> · ${esc(e.kind.replace(/_/g, " "))}
  <span class="label">${esc(e.confidence)}</span>${e.stale ? ' <span class="label">stale</span>' : ""}${e.trigger ? ` <span class="label" title="wording that triggered the hazard gate">“${esc(e.trigger)}”</span>` : ""}<br>
  ${esc(e.note)}<br><span class="muted">${local(e.observed_at)}${e.valid_until ? " · valid until " + local(e.valid_until) : ""}${e.ref ? ` · <a href="${esc(e.ref)}" target="_blank" rel="noopener">source</a>` : ""}</span></div>`;

function renderSituation() {
  const s = SNAP, x = s.situation, c = s.counts, m = x.impact ? x.impact.modelled : null;
  const costRows = x.cost.filter((r) => !r.final);
  $("#situation").innerHTML = `
    <div class="kpis">
      <div class="kpi"><b style="color:${COLORS.confirmed}">${c.confirmed}</b><small>confirmed closures</small></div>
      <div class="kpi"><b style="color:${COLORS.reported}">${c.reported}</b><small>reported</small></div>
      <div class="kpi"><b style="color:${COLORS.suspected}">${c.suspected}</b><small>suspected</small></div>
      <div class="kpi wide"><b>${m ? fmt(m.population_disconnected) : 0}</b><small>people cut off from all mapped hospitals now <span class="label">Modelled</span>
        ${m && m.disconnected_settlements.length ? "· " + esc(m.disconnected_settlements.join(", ")) : ""}</small></div>
      <div class="kpi wide"><b id="isoClock">${x.isolation ? fmt(x.isolation.person_hours) : 0}</b><small>person-hours of isolation so far (people × hours without road access to a hospital) <span class="label">Modelled</span></small></div>
      <div class="kpi wide"><b id="detourClock">–</b><small>person-hours lost to detours so far <span class="label">Modelled</span> ${costRows.some((r) => r.needs) ? "· needs traffic data for some closures (never invented)" : ""}</small></div>
      <div class="kpi wide"><b>${m ? fmt(m.population_losing_access) : 0}</b><small>people losing 30-minute hospital access <span class="label">Modelled</span></small></div>
    </div>
    ${x.if_reports_confirmed ? `<div class="card">If the reported crossings are confirmed: <b>${fmt(x.if_reports_confirmed.population_disconnected)}</b> people cut off,
      <b>${fmt(x.if_reports_confirmed.population_losing_access)}</b> lose 30-min access <span class="label">Modelled</span></div>` : ""}
    <h3>Proposed response (rule-based checklist)</h3>
    ${x.actions.length ? x.actions.map((a) => `<div class="act ${a.priority}"><b>${a.priority}</b> · ${esc(a.text)}</div>`).join("") : '<p class="muted">No action needed: no active incidents.</p>'}
    ${x.repair_priority.length > 1 ? `<h3>Repair priority</h3><table><tr><th>Crossing</th><th>Reconnects</th><th>Restores access</th></tr>
      ${x.repair_priority.map((r) => `<tr><td>${esc(r.name)}</td><td>${fmt(r.reconnects_people)}</td><td>${fmt(r.restores_access_people)}</td></tr>`).join("")}</table>` : ""}
    ${x.cost.length ? `<h3>Cost clock per closure</h3><table><tr><th>Crossing</th><th>Since</th><th>Detour</th><th>Person-h</th></tr>
      ${x.cost.map((r) => `<tr><td>${esc(r.name)}${r.final ? ' <span class="label">reopened</span>' : ""}</td><td>${local(r.failed_at)}</td>
      <td>${r.detour_min == null ? "no route" : r.detour_min + " min"}</td><td>${r.rate_per_hour != null ? fmt(r.person_hours) : r.trips_per_hour != null ? fmt(r.trips_prevented) + " trips prevented" : '<span class="muted">needs traffic</span>'}</td></tr>`).join("")}</table>` : ""}`;
  tick();
}
function renderIncidents() {
  const s = SNAP;
  $("#nInc").textContent = s.incidents.length || "";
  const card = (i, closed) => `<div class="card"><div class="top"><b>${esc(i.name)}</b><span class="pill st-${i.status}">${i.status}</span></div>
    <span class="muted">${esc(i.crossing)} · opened ${local(i.opened_at)}${i.failed_at ? " · failed " + local(i.failed_at) : ""}${closed ? " · closed " + local(i.closed_at) : ""}</span>
    <div><b>${esc(i.rule)}</b></div>${(i.evidence || []).map(evHtml).join("")}${closed ? "" : opsButtons(i.crossing)}</div>`;
  $("#incidents").innerHTML = (s.incidents.length ? s.incidents.map((i) => card(i, false)).join("") : '<p class="muted">No open incidents.</p>') +
    (s.recent_closed.length ? "<h3>Recently closed (14 days)</h3>" + s.recent_closed.map((i) => card(i, true)).join("") : "") +
    (key() ? "" : '<p class="muted">Operators: set the operator key (top right) to confirm, report or reopen crossings.</p>');
}
function renderSources() {
  const color = { ok: "#22c55e", degraded: "#eab308", error: "#dc2626", pending: "#64748b", not_configured: "#475569" };
  $("#sources").innerHTML = `<table><tr><th>Source</th><th>Status</th><th>Last success</th><th>Signals</th></tr>
    ${SNAP.sources.map((h) => `<tr><td>${esc(h.source)}<br><span class="muted">every ${Math.round(h.interval_s / 60)} min</span></td>
    <td><span class="dot" style="background:${color[h.status] || "#64748b"}"></span>${esc(h.status.replace("_", " "))}${h.expired ? " · expired (F5)" : ""}</td>
    <td>${ago(h.last_ok)}</td><td>${h.signals} (${h.matched} on crossings)</td></tr>
    ${h.last_error ? `<tr><td colspan="4" class="muted">${esc(h.last_error)}</td></tr>` : ""}`).join("")}</table>
    <p class="muted">Database: ${esc(SNAP.database.kind)} ${SNAP.database.ok ? "ok" : "unavailable, running in memory"}.
    Service started ${local(SNAP.started_at)}. Snapshot v${SNAP.version}. Raw payloads are stored on change: <a href="/v1/raw" target="_blank">/v1/raw</a>.</p>`;
}
function renderLog() {
  $("#log").innerHTML = SNAP.events.length ? `<table><tr><th>Time</th><th>Crossing</th><th>Change</th><th>By</th></tr>
    ${SNAP.events.map((e) => `<tr><td>${local(e.at)}</td><td>${esc(e.note)}</td><td>${esc(e.from_status)} → <b>${esc(e.to_status)}</b><br><span class="muted">${esc(e.rule)}</span></td><td>${esc(e.by)}</td></tr>`).join("")}</table>`
    : '<p class="muted">No status changes yet.</p>';
}
let ANALYST_INIT = false;
function initAnalyst() {
  if (ANALYST_INIT || !NET) return;
  ANALYST_INIT = true;
  const opts = NET.crossings.slice(0, 20).map((c) => `<option value="${esc(c.id)}">${esc(c.id)} · ${esc(c.name)}</option>`).join("");
  $("#analyst").innerHTML = `
    <div class="card">
      <b>Multi-Hazard Indirect-Cost &amp; AI Analyst</b> <span class="label">Modelled</span>
      <div class="form-row" style="margin-top:8px">
        <label>Scenario:
          <select id="anMode">
            <option value="crossing:X045">Flood closure: X045 (Tsarevo)</option>
            <option value="crossing:X027">Flood closure: X027 (Kiten/DATEX fixture)</option>
            <option value="event:EMSR738|emsr738">Fire replay: EMSR738 (Gorska Polyana, Yambol-Burgas net)</option>
            ${opts ? `<optgroup label="Top crossings">${opts}</optgroup>` : ""}
          </select>
        </label>
      </div>
      <div class="form-row">
        <label>Hours <input id="anHours" type="number" min="1" max="720" value="24" style="width:68px"></label>
        <label>Season × <input id="anSeason" type="number" min="1" max="5" step="0.5" value="1.0" style="width:64px"></label>
        <label>Traffic
          <select id="anTraffic">
            <option value="user">Unknown (require input)</option>
            <option value="road_class_default">Road-class default (Assumed)</option>
          </select>
        </label>
      </div>
      <div class="ops">
        <button id="anRunBtn">Run cost &amp; analyst brief</button>
        <button id="anCapBtn">Mock Galileo CAP</button>
      </div>
    </div>
    <div id="anOut"><p class="muted">Select a scenario and click "Run cost &amp; analyst brief" to compute C1–C5 with Monte Carlo P10–P90 ranges.</p></div>`;
  $("#anRunBtn").addEventListener("click", runAnalyst);
  $("#anCapBtn").addEventListener("click", runMockCap);
}
async function runAnalyst() {
  const val = $("#anMode").value;
  const hours = Number($("#anHours").value || 24);
  const seasonal_multiplier = Number($("#anSeason").value || 1.0);
  const traffic_mode = $("#anTraffic").value;
  const payload = { hours, seasonal_multiplier, traffic_mode };
  if (val.startsWith("event:")) {
    const [ev, reg] = val.slice(6).split("|");
    payload.event_id = ev;
    if (reg) payload.region = reg;
  } else {
    payload.crossings = [val.replace("crossing:", "")];
  }
  $("#anOut").innerHTML = '<p class="muted">Running deterministic engine and validating brief…</p>';
  const [costRes, briefRes] = await Promise.all([
    fetch("/v1/costs/scenario", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
    fetch("/v1/analyst/explain", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
  ]);
  if (!costRes.ok || !briefRes.ok) {
    $("#anOut").innerHTML = `<div class="card">Error running scenario.</div>`;
    return;
  }
  const cost = await costRes.json(), brief = await briefRes.json();
  const hl = cost.headline, comp = cost.components;
  const det = hl.detour_delay, iso = hl.isolation_exposure;
  const tiers = Object.values(comp.C2_access_loss.tiers);
  $("#anOut").innerHTML = `
    <div class="kpis">
      <div class="kpi wide"><b>${det.p50 == null ? "Unknown" : fmt(det.p50)}</b>
        <small>C1 Detour delay P50 person-hours (P10 ${fmt(det.p10)} – P90 ${fmt(det.p90)}) <span class="label">${esc(comp.C1_detour_delay.label)}</span></small></div>
      <div class="kpi wide"><b>${fmt(iso.person_hours_p50)}</b>
        <small>C3 Wall-clock isolation P50 people × hours (P10 ${fmt(iso.person_hours_p10)} – P90 ${fmt(iso.person_hours_p90)}; ${fmt(comp.C3_isolation.people_isolated)} isolated) <span class="label">${esc(comp.C3_isolation.label)}</span></small></div>
      <div class="kpi"><b>${fmt(comp.C2_access_loss.life_critical_people)}</b><small>C2 Access loss (T1)</small></div>
      <div class="kpi"><b>${fmt(comp.C4_service_outage.facilities_closed)}</b><small>C4 Facilities out</small></div>
      <div class="kpi"><b>${fmt(comp.C5_displacement.places_affected)}</b><small>C5 Places in footprint</small></div>
    </div>
    <div class="card"><b>AI Analyst Brief</b> <span class="pill st-${brief.confidence === "high" ? "reopened" : brief.confidence === "medium" ? "suspected" : "reported"}">${esc(brief.confidence)} confidence</span>
      <p style="margin:6px 0">${esc(brief.narrative)}</p>
      ${(brief.priority_actions || []).map((a) => `<div class="act high"><b>${esc(a.action)}</b><br><span class="muted">${esc(a.reason)} · evidence: ${esc((a.evidence_ids || []).join(", "))}</span></div>`).join("")}
      ${brief.data_gaps && brief.data_gaps.length ? `<div class="muted" style="margin-top:6px"><b>Data gaps (treated as unknown):</b> ${brief.data_gaps.map(esc).join(" · ")}</div>` : ""}
    </div>
    <h3>Service Tiers (C2 / C3)</h3>
    <table><tr><th>Tier</th><th>Threshold</th><th>Lose access</th><th>Isolated</th></tr>
      ${tiers.map((t) => `<tr><td>${esc(t.label)}</td><td>${t.threshold_min} min</td><td>${t.people_losing_access == null ? "unknown" : fmt(t.people_losing_access)}</td><td>${t.people_isolated == null ? "unknown" : fmt(t.people_isolated)}</td></tr>`).join("")}
    </table>
    <p class="muted" style="margin-top:8px">${(cost.attribution || []).map(esc).join(" · ")}</p>`;
}
async function runMockCap() {
  const val = $("#anMode").value;
  if (val.startsWith("event:")) {
    $("#anOut").innerHTML = '<div class="card">Select a crossing scenario to preview a crossing-level Mock Galileo EWSS CAP 1.2 alert.</div>';
    return;
  }
  const cid = val.replace("crossing:", "");
  const r = await fetch(`/v1/galileo/cap/${encodeURIComponent(cid)}`);
  if (!r.ok) return;
  const cap = await r.json();
  $("#anOut").innerHTML = `<div class="card"><b>Galileo EWSS Mock CAP 1.2</b> <span class="label">Prototype only · not operational</span>
    <p class="muted">${esc(cap.osnma_field_auth)}</p>
    <pre class="cap">${esc(cap.cap_xml)}</pre></div>`;
}
function render() {
  if (!SNAP) return;
  initAnalyst();
  renderSituation(); renderIncidents(); renderSources(); renderLog(); paintMarkers();
  $("#updated").textContent = "data " + ago(SNAP.generated_at);
}
function tick() {
  if (!SNAP) return;
  const x = SNAP.situation, now = Date.now();
  if (x.isolation && $("#isoClock")) $("#isoClock").textContent = fmt(x.isolation.person_hours + x.isolation.people_now * (now - Date.parse(x.isolation.as_of)) / 3.6e6);
  const rows = x.cost.filter((r) => r.rate_per_hour != null);
  if ($("#detourClock")) $("#detourClock").textContent = rows.length ? fmt(rows.reduce((t, r) => t + r.rate_per_hour *
    ((r.closed_at ? Date.parse(r.closed_at) : now) - Date.parse(r.failed_at)) / 3.6e6, 0)) : "–";
  $("#updated").textContent = "data " + ago(SNAP.generated_at);
}
setInterval(tick, 1000);

// ---------------------------------------------------------------- live updates
function connect() {
  const es = new EventSource("/v1/stream");
  es.addEventListener("open", () => { $("#live").className = "pill on"; $("#live").textContent = "live"; });
  es.addEventListener("situation", (m) => { lastMsg = Date.now(); SNAP = JSON.parse(m.data); render(); });
  es.addEventListener("event", () => { lastMsg = Date.now(); });
  es.addEventListener("error", () => { $("#live").className = "pill off"; $("#live").textContent = "reconnecting…"; });
}
// Fallback when a proxy blocks streaming: poll every 30 s.
setInterval(async () => {
  if ($("#live").textContent === "live") return;
  try { SNAP = await (await fetch("/v1/situation")).json(); render(); } catch (e) { /* offline */ }
}, 30000);
loadNetwork().then(connect);
