"use strict";
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeUrl = (v) => (/^https?:\/\//i.test(String(v ?? "").trim()) ? String(v).trim() : "");
const fmt = (n) => (n == null ? "–" : Math.round(n).toLocaleString("en-GB"));
const COLORS = { normal: "#64748b", suspected: "#eab308", reported: "#f97316", confirmed: "#dc2626" };
const ago = (iso) => {
  if (!iso) return "never";
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  return s < 90 ? `${Math.round(s)} s ago` : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 172800 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} d ago`;
};
const local = (iso) => (iso ? new Date(iso).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "–");

let NET = null, SNAP = null, markers = {}, networkLayer = null, settlementLayer = null, scenarioLayer = null, lastMsg = 0;
const NET_CACHE = {};
const SCEN_CACHE = {};
let netReqSeq = 0, scenReqSeq = 0;
let ACTIVE_MODE = "live"; // "live" | "s1" | "s2" | "repair" | "custom"
let ACTIVE_REGION = "burgas_south";
let SCEN_STATE = {
  s1Region: "burgas_south_rezovo",
  s1Hours: 48,
  s1Journeys: "2500",
  s1Season: 1.0,
  s2Season: 1.0,
  cost: null,
  brief: null,
  loading: false,
  error: null,
};

const map = L.map("map", { zoomControl: true }).setView([42.3, 27.6], 10);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap contributors" }).addTo(map);
const legend = L.control({ position: "bottomleft" });
legend.onAdd = () => {
  const d = L.DomUtil.create("div", "legend");
  d.innerHTML = Object.entries(COLORS).map(([k, c]) => `<span class="dot" style="background:${c}"></span>${k}`).join("<br>") +
    `<br><span class="dot" style="background:#3b82f6"></span>hospital / Tier 1 (OSM)` +
    `<br><span class="dot" style="background:#ea580c"></span>burnt perimeter (S2)` +
    `<br><span class="dot" style="background:#a855f7"></span>closed facility (C4)` +
    `<br><span class="dot" style="background:#06b6d4"></span>interim bypass route (S1)`;
  return d;
};
legend.addTo(map);

function activateTab(tabName) {
  document.querySelectorAll("nav button, .tab").forEach((x) => x.classList.remove("on"));
  const btn = document.querySelector(`nav button[data-tab="${tabName}"]`);
  const pane = document.getElementById(tabName);
  if (btn) btn.classList.add("on");
  if (pane) pane.classList.add("on");
}

document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => {
  activateTab(b.dataset.tab);
}));

// Mobile view switcher (Split / Full Map / Full Briefing)
document.querySelectorAll("#mobileViewBar button").forEach((btn) => btn.addEventListener("click", () => {
  document.querySelectorAll("#mobileViewBar button").forEach((b) => b.classList.remove("active"));
  btn.classList.add("active");
  const mainEl = $("#appMain");
  if (mainEl) mainEl.dataset.mview = btn.dataset.mview;
  setTimeout(() => map.invalidateSize(), 60);
}));
window.addEventListener("resize", () => map.invalidateSize());

// ---------------------------------------------------------------- operator mode & modal
const key = () => sessionStorage.getItem("opkey") || "";
const isOpUnlocked = () => sessionStorage.getItem("opmode") === "1" || Boolean(key());

function syncOperatorUi() {
  const unlocked = isOpUnlocked();
  document.body.classList.toggle("op-unlocked", unlocked);
  const btn = $("#keyBtn");
  if (btn) {
    btn.textContent = unlocked ? (key() ? "Operator mode: KEY SET" : "Operator mode: ON") : "Operator mode";
    btn.classList.toggle("op-active", unlocked);
  }
  if (!unlocked) {
    const activeTab = document.querySelector("nav button.on")?.dataset.tab;
    if (activeTab === "repair" || activeTab === "log") {
      activateTab("situation");
      if (ACTIVE_MODE === "repair") selectMode("live");
    }
  }
}

function openOpModal() {
  const modal = $("#opModal");
  const input = $("#opKeyInput");
  if (!modal) return;
  if (input) input.value = key();
  modal.hidden = false;
  setTimeout(() => input?.focus(), 30);
}

function closeOpModal() {
  const modal = $("#opModal");
  if (modal) modal.hidden = true;
}

$("#keyBtn")?.addEventListener("click", openOpModal);
$("#opModalClose")?.addEventListener("click", closeOpModal);
$("#opModal")?.addEventListener("click", (e) => {
  if (e.target.id === "opModal") closeOpModal();
});
$("#opUnlockBtn")?.addEventListener("click", () => {
  const v = ($("#opKeyInput")?.value || "").trim();
  if (v) sessionStorage.setItem("opkey", v);
  sessionStorage.setItem("opmode", "1");
  closeOpModal();
  syncOperatorUi();
  render();
});
$("#opLockBtn")?.addEventListener("click", () => {
  sessionStorage.removeItem("opkey");
  sessionStorage.removeItem("opmode");
  closeOpModal();
  syncOperatorUi();
  render();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $("#opModal") && !$("#opModal").hidden) closeOpModal();
});

async function act(crossing, action) {
  if (!key()) {
    openOpModal();
    return;
  }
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
const opsButtons = (id) => isOpUnlocked() ? `<div class="ops op-only">
  <button onclick="act('${id}','close')">Confirm closure</button><button onclick="act('${id}','report')">Field report</button>
  <button onclick="act('${id}','open')">Reopen</button><button onclick="act('${id}','clear')">Clear override</button>
  <button onclick="act('${id}','traffic')">Traffic data</button></div>` : "";

// ---------------------------------------------------------------- map
async function loadNetwork(region = "burgas_south", fit = true) {
  const mySeq = ++netReqSeq;
  let data = NET_CACHE[region];
  if (!data) {
    data = await (await fetch(`/v1/network?region=${encodeURIComponent(region)}`)).json();
    NET_CACHE[region] = data;
  }
  if (mySeq !== netReqSeq) return;
  ACTIVE_REGION = region;
  NET = data;
  if (networkLayer) networkLayer.remove();
  networkLayer = L.layerGroup().addTo(map);
  markers = {};
  if (fit) {
    const [s, w, n, e] = NET.bbox;
    map.fitBounds([[s, w], [n, e]]);
  }
  NET.hospitals.forEach((h) => L.circleMarker([h.lat, h.lon], { radius: 5, color: "#1d4ed8", fillColor: "#3b82f6", fillOpacity: 1, weight: 1 })
    .bindTooltip(esc(h.name)).addTo(networkLayer));
  NET.crossings.forEach((c, rank) => {
    c.rank = rank + 1;
    markers[c.id] = L.circleMarker([c.lat, c.lon], { radius: 5, weight: 1, color: "#0f172a", fillOpacity: 0.95 })
      .on("click", () => openCrossing(c.id)).addTo(networkLayer);
  });
  paintMarkers();
}

function paintMarkers() {
  if (!NET) return;
  const st = (ACTIVE_REGION.startsWith("burgas_south") && SNAP && SNAP.crossings) || {};
  NET.crossings.forEach((c) => {
    const s = (st[c.id] || {}).status || "normal";
    markers[c.id].setStyle({ fillColor: COLORS[s], radius: s === "normal" ? 5 : s === "confirmed" ? 11 : 8 });
    markers[c.id].bindTooltip(`${esc(c.name)} · ${s}`);
    if (s !== "normal") markers[c.id].bringToFront();
  });
  if (settlementLayer) settlementLayer.remove();
  settlementLayer = L.layerGroup().addTo(map);
  const impact = ACTIVE_MODE === "live" && SNAP && SNAP.situation.impact;
  (impact ? impact.settlements : []).forEach((p) => L.circleMarker([p.lat, p.lon], {
    radius: p.disconnected ? 12 : 8, color: p.disconnected ? "#dc2626" : "#f97316", weight: 3, fill: false, dashArray: p.disconnected ? null : "4 3",
  }).bindTooltip(`${esc(p.name)}: ${p.disconnected ? "cut off from hospitals" : `+${p.hospital_delta ?? "?"} min to hospital`}`).addTo(settlementLayer));
}

function paintScenarioOverlay() {
  if (scenarioLayer) { scenarioLayer.remove(); scenarioLayer = null; }
  if (ACTIVE_MODE === "live" || !SCEN_STATE.cost || !SCEN_STATE.cost.map_overlay) return;
  const ov = SCEN_STATE.cost.map_overlay;
  scenarioLayer = L.layerGroup().addTo(map);
  const bounds = [];

  // 1. S2 burnt-area polygons
  if (ov.burnt_geojson) {
    const geo = L.geoJSON(ov.burnt_geojson, {
      style: { color: "#ea580c", weight: 2, fillColor: "#f97316", fillOpacity: 0.35 },
    }).bindTooltip("EMSR738 burnt area (CEMS GRA)").addTo(scenarioLayer);
    const b = geo.getBounds();
    if (b.isValid()) bounds.push(b);
  }

  // 2. Closed road edges (red polylines)
  (ov.closed_edges || []).forEach((ce) => {
    if (!ce.shape || ce.shape.length < 2) return;
    const line = L.polyline(ce.shape, { color: "#dc2626", weight: 5, opacity: 0.9 })
      .bindTooltip(`Closed edge (${esc(ce.road || "road")})`).addTo(scenarioLayer);
    bounds.push(line.getBounds());
  });

  // 3. Closed bridge crossings (S1 / S2)
  (ov.closed_crossings || []).forEach((cc) => {
    const m = L.circleMarker([cc.lat, cc.lon], {
      radius: 10, color: "#991b1b", fillColor: "#dc2626", fillOpacity: 0.95, weight: 2,
    }).bindTooltip(`CLOSED: ${esc(cc.id)} · ${esc(cc.name)} (${esc(cc.road)})`).addTo(scenarioLayer);
    bounds.push(m.getLatLng());
  });

  // 4. S1 Interim bypass route
  if (ov.interim_route && ov.interim_route.coords && ov.interim_route.coords.length >= 2) {
    const is4x4 = ov.interim_route.passability === "4x4_tracks_only";
    const rline = L.polyline(ov.interim_route.coords, {
      color: is4x4 ? "#06b6d4" : "#22c55e",
      weight: 4,
      dashArray: is4x4 ? "8 6" : null,
      opacity: 0.95,
    }).bindTooltip(esc(ov.interim_route.label)).addTo(scenarioLayer);
    bounds.push(rline.getBounds());
  }

  // 5. Affected / isolated villages
  (ov.affected_places || []).forEach((p) => {
    const iso = p.status === "isolated";
    const m = L.circleMarker([p.lat, p.lon], {
      radius: iso ? 10 : 8,
      color: iso ? "#dc2626" : "#f59e0b",
      weight: 3,
      fillColor: iso ? "#dc2626" : "#f59e0b",
      fillOpacity: 0.25,
    }).bindTooltip(`${esc(p.name)} (${p.population != null ? fmt(p.population) + " pop." : "pop. unknown"}): ${esc(p.status.replace("_", " "))}`).addTo(scenarioLayer);
    bounds.push(m.getLatLng());
  });

  // 6. Closed facilities (C4)
  (ov.closed_facilities || []).forEach((f) => {
    const m = L.circleMarker([f.lat, f.lon], {
      radius: 8, color: "#581c87", fillColor: "#a855f7", fillOpacity: 0.95, weight: 2,
    }).bindTooltip(`CLOSED FACILITY (C4): ${esc(f.name)} (${esc(f.kind)})`).addTo(scenarioLayer);
    bounds.push(m.getLatLng());
  });

  if (bounds.length) {
    const grp = L.featureGroup(scenarioLayer.getLayers());
    if (grp.getBounds().isValid()) map.fitBounds(grp.getBounds().pad(0.25));
  }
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
  L.popup({ maxWidth: 340 }).setLatLng([c.lat, c.lon]).setContent(html).openOn(map);
}
window.whatIf = async (id) => {
  const box = document.getElementById("wi-" + id);
  box.textContent = "Modelling…";
  const r = await (await fetch("/v1/scenario", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ crossings: [id] }) })).json();
  const m = r.modelled, d = r.closed[0].detour_min;
  box.innerHTML = `<div class="ev">Detour ${d == null ? "none: no alternative road" : d + " min"} · ${m.settlements_affected} settlements affected ·
    ${fmt(m.population_disconnected)} people cut off${m.disconnected_settlements.length ? " (" + esc(m.disconnected_settlements.join(", ")) + ")" : ""} <span class="label">Modelled</span></div>`;
};

// ---------------------------------------------------------------- scenario runner (first screen + rule-based tab)
async function selectMode(mode) {
  const mySeq = ++scenReqSeq;
  clearRepair();
  ACTIVE_MODE = mode;
  SCEN_STATE.error = null;
  if (mode === "live") {
    SCEN_STATE.loading = false;
    SCEN_STATE.cost = null;
    SCEN_STATE.brief = null;
    if (ACTIVE_REGION !== "burgas_south") await loadNetwork("burgas_south", true);
    else paintMarkers();
    if (mySeq !== scenReqSeq) return;
    paintScenarioOverlay();
    renderSituation();
    renderAnalystTab();
    return;
  }
  await runSelectedScenario(mySeq);
}

async function runSelectedScenario(seqOverride) {
  const mySeq = seqOverride ?? ++scenReqSeq;
  SCEN_STATE.error = null;

  let targetRegion = "burgas_south";
  let payload = {};
  if (ACTIVE_MODE === "s1") {
    targetRegion = SCEN_STATE.s1Region;
    const jVal = SCEN_STATE.s1Journeys === "unknown" ? null : Number(SCEN_STATE.s1Journeys);
    payload = {
      region: targetRegion,
      crossings: ["X045", "X027"],
      hours: Number(SCEN_STATE.s1Hours),
      journeys: jVal,
      occupancy: jVal == null ? null : 1.5,
      traffic_mode: "user",
      seasonal_multiplier: Number(SCEN_STATE.s1Season),
    };
  } else if (ACTIVE_MODE === "s2") {
    targetRegion = "emsr738";
    payload = {
      region: "emsr738",
      event_id: "EMSR738",
      hours: null, // uses CEMS-derived 72 h (24-192 h) window
      traffic_mode: "road_class_default",
      seasonal_multiplier: Number(SCEN_STATE.s2Season),
    };
  }

  const cacheKey = JSON.stringify({ mode: ACTIVE_MODE, targetRegion, payload });
  const cached = SCEN_CACHE[cacheKey];
  if (cached && NET_CACHE[targetRegion]) {
    if (ACTIVE_REGION !== targetRegion) {
      await loadNetwork(targetRegion, true);
    }
    if (mySeq !== scenReqSeq) return;
    SCEN_STATE.loading = false;
    SCEN_STATE.cost = cached.cost;
    SCEN_STATE.brief = cached.brief;
    paintScenarioOverlay();
    renderSituation();
    renderAnalystTab();
    return;
  }

  SCEN_STATE.loading = true;
  renderSituation();
  renderAnalystTab();

  try {
    if (cached) {
      if (ACTIVE_REGION !== targetRegion) await loadNetwork(targetRegion, true);
      if (mySeq !== scenReqSeq) return;
      SCEN_STATE.cost = cached.cost;
      SCEN_STATE.brief = cached.brief;
      return;
    }
    const netPromise = ACTIVE_REGION !== targetRegion ? loadNetwork(targetRegion, true) : Promise.resolve();
    const [costRes, briefRes] = await Promise.all([
      fetch("/v1/costs/scenario", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
      fetch("/v1/analyst/explain", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
      netPromise,
    ]);
    if (mySeq !== scenReqSeq) return;
    if (!costRes.ok || !briefRes.ok) {
      throw new Error(`HTTP ${costRes.status} / ${briefRes.status}`);
    }
    const [costJson, briefJson] = await Promise.all([costRes.json(), briefRes.json()]);
    if (mySeq !== scenReqSeq) return;
    SCEN_CACHE[cacheKey] = { cost: costJson, brief: briefJson };
    SCEN_STATE.cost = costJson;
    SCEN_STATE.brief = briefJson;
  } catch (err) {
    if (mySeq !== scenReqSeq) return;
    SCEN_STATE.error = String(err);
  } finally {
    if (mySeq === scenReqSeq) {
      SCEN_STATE.loading = false;
      paintScenarioOverlay();
      renderSituation();
      renderAnalystTab();
    }
  }
}

function scenarioBarHtml() {
  return `
    <div class="tab-intro">
      <b>Civil Protection &amp; Municipal Impact Overview</b> — Quantifies indirect hazard disruption costs (hospital isolation &amp; detour person-hours) for municipal, national, EU &amp; international emergency authorities.
    </div>
    <div class="card">
      <b>Scenario &amp; Multi-Hazard Selector</b> <span class="label">Offline-ready</span>
      <div class="seg">
        <button id="modeLive" class="${ACTIVE_MODE === "live" ? "active" : ""}">Live feeds</button>
        <button id="modeS1" class="${ACTIVE_MODE === "s1" ? "active" : ""}">S1: Tsarevo flood</button>
        <button id="modeS2" class="${ACTIVE_MODE === "s2" ? "active" : ""}">S2: Fire EMSR738</button>
      </div>
      ${ACTIVE_MODE === "s1" ? `
        <div class="form-row">
          <label>Road passability
            <select id="s1Bound">
              <option value="burgas_south_rezovo" ${SCEN_STATE.s1Region === "burgas_south_rezovo" ? "selected" : ""}>Standard vehicles (unclassified+, incl. Rezovo)</option>
              <option value="burgas_south_4x4_tracks" ${SCEN_STATE.s1Region === "burgas_south_4x4_tracks" ? "selected" : ""}>Interim 4x4 forestry tracks (@ 10 km/h)</option>
              <option value="burgas_south_all_roads" ${SCEN_STATE.s1Region === "burgas_south_all_roads" ? "selected" : ""}>All drivable roads (incl. Nestinarka streets)</option>
            </select>
          </label>
        </div>
        <div class="form-row">
          <label>Duration
            <select id="s1Dur">
              <option value="48" ${SCEN_STATE.s1Hours === 48 ? "selected" : ""}>48 h (2 d · 7 Sept announcement)</option>
              <option value="528" ${SCEN_STATE.s1Hours === 528 ? "selected" : ""}>528 h (22 d · 27 Sept bypass ford)</option>
            </select>
          </label>
          <label>Traffic
            <select id="s1Traff">
              <option value="1000" ${SCEN_STATE.s1Journeys === "1000" ? "selected" : ""}>1,000 veh/d</option>
              <option value="2500" ${SCEN_STATE.s1Journeys === "2500" ? "selected" : ""}>2,500 veh/d</option>
              <option value="5000" ${SCEN_STATE.s1Journeys === "5000" ? "selected" : ""}>5,000 veh/d</option>
              <option value="unknown" ${SCEN_STATE.s1Journeys === "unknown" ? "selected" : ""}>Unknown</option>
            </select>
          </label>
          <label>Season × <input id="s1Season" type="number" min="1" max="5" step="0.5" value="${SCEN_STATE.s1Season}" style="width:54px"></label>
        </div>` : ""}
      ${ACTIVE_MODE === "s2" ? `
        <div class="form-row">
          <span class="muted">Region switched automatically to <b>emsr738</b> (Yambol–Bolyarovo–Burgas). Copernicus EMS duration: <b>72 h</b> (24–192 h).</span>
        </div>
        <div class="form-row">
          <label>Season × <input id="s2Season" type="number" min="1" max="5" step="0.5" value="${SCEN_STATE.s2Season}" style="width:54px"></label>
          <button class="ghost" id="s2Rerun">Update</button>
        </div>` : ""}
    </div>`;
}

function bindScenarioControls() {
  $("#modeLive")?.addEventListener("click", () => selectMode("live"));
  $("#modeS1")?.addEventListener("click", () => selectMode("s1"));
  $("#modeS2")?.addEventListener("click", () => selectMode("s2"));
  $("#s1Bound")?.addEventListener("change", (e) => { SCEN_STATE.s1Region = e.target.value; runSelectedScenario(); });
  $("#s1Dur")?.addEventListener("change", (e) => { SCEN_STATE.s1Hours = Number(e.target.value); runSelectedScenario(); });
  $("#s1Traff")?.addEventListener("change", (e) => { SCEN_STATE.s1Journeys = e.target.value; runSelectedScenario(); });
  $("#s1Season")?.addEventListener("change", (e) => { SCEN_STATE.s1Season = Number(e.target.value || 1); runSelectedScenario(); });
  $("#s2Rerun")?.addEventListener("click", () => { SCEN_STATE.s2Season = Number($("#s2Season").value || 1); runSelectedScenario(); });
}

function costCardsHtml(cost, brief) {
  if (SCEN_STATE.loading) return '<div class="card muted">Computing scenario and rule-based brief…</div>';
  if (SCEN_STATE.error) return `<div class="card">Error: ${esc(SCEN_STATE.error)}</div>`;
  if (!cost || !brief) return "";
  const comp = cost.components;
  const c1 = comp.C1_detour_delay, c2 = comp.C2_access_loss, c3 = comp.C3_isolation, c4 = comp.C4_service_outage, c5 = comp.C5_displacement;
  const tiers = Object.values(c2.tiers || {});
  const ov = cost.map_overlay || {};
  const assumpRows = (cost.assumptions && cost.assumptions.report) || [];
  return `
    <div class="kpis">
      <div class="kpi wide">
        <b>${c1.person_hours == null ? "Unknown" : `${fmt(c1.person_hours)} (P50 ${fmt(c1.p50)})`}</b>
        <small>C1 Detour delay (person-hours) · P10–P90 assumption-sensitivity range: ${fmt(c1.p10)}–${fmt(c1.p90)}
          <span class="label">${esc(c1.label)}</span></small>
      </div>
      <div class="kpi wide">
        <b>${c3.person_hours == null ? "Unknown" : `${fmt(c3.person_hours)} (P50 ${fmt(c3.p50)})`}</b>
        <small>C3 Isolation exposure (people × hours, includes nights) · ${fmt(c3.people_isolated)} isolated
          ${c3.disconnected_settlements.length ? `(${esc(c3.disconnected_settlements.join(", "))})` : ""} · P10–P90: ${fmt(c3.p10)}–${fmt(c3.p90)}
          <span class="label">${esc(c3.label)}</span></small>
      </div>
      <div class="kpi wide">
        <b>${c4.service_hours == null ? "Unknown" : `${fmt(c4.service_hours)} (P50 ${fmt(c4.p50)})`}</b>
        <small>C4 Service-outage hours · ${fmt(c4.facilities_closed)} facilities closed
          ${c4.facilities.length ? `(${esc(c4.facilities.map((f) => f.name).join(", "))})` : ""} · P10–P90: ${fmt(c4.p10)}–${fmt(c4.p90)}
          <span class="label">${esc(c4.label)}</span></small>
      </div>
      <div class="kpi"><b>${fmt(c2.life_critical_people)}</b><small>C2 Access loss (T1)</small></div>
      <div class="kpi"><b>${fmt(c5.population_displaced)}</b><small>C5 Footprint pop.</small></div>
      <div class="kpi"><b>${fmt(cost.closed_edge_count)}</b><small>Closed edges</small></div>
    </div>
    ${ov.interim_route ? `<div class="card"><b>Interim route:</b> ${esc(ov.interim_route.label)}</div>` : ""}
    <div class="card">
      <b>Executive Briefing (Rule-Based Analyst)</b> <span class="pill st-${brief.confidence === "high" ? "reopened" : brief.confidence === "medium" ? "suspected" : "reported"}">${esc(brief.confidence)} confidence</span>
      <p style="margin:6px 0">${esc(brief.narrative)}</p>
      ${(brief.priority_actions || []).map((a) => `<div class="act high"><b>${esc(a.action)}</b><br><span class="muted">${esc(a.reason)} · evidence: ${esc((a.evidence_ids || []).join(", "))}</span></div>`).join("")}
      ${brief.data_gaps && brief.data_gaps.length ? `<div class="muted" style="margin-top:6px"><b>Data gaps (treated as unknown):</b> ${brief.data_gaps.map(esc).join(" · ")}</div>` : ""}
    </div>
    <h3>Service-access tiers (C2 / C3)</h3>
    <div class="table-wrap">
      <table><tr><th>Tier</th><th>Threshold</th><th>Lose access</th><th>Isolated</th></tr>
        ${tiers.map((t) => `<tr><td>${esc(t.label)}</td><td>${t.threshold_min} min</td><td>${t.people_losing_access == null ? "unknown" : fmt(t.people_losing_access)}</td><td>${t.people_isolated == null ? "unknown" : fmt(t.people_isolated)}</td></tr>`).join("")}
      </table>
    </div>
    <h3>Assumptions list (${assumpRows.length})</h3>
    <div class="assump-list">
      <table><tr><th>Parameter</th><th>Value</th><th>Owner / Source</th></tr>
        ${assumpRows.map((a) => `<tr><td><code>${esc(a.name)}</code></td><td>${esc(typeof a.value === "object" ? JSON.stringify(a.value) : a.value)} ${esc(a.unit || "")}</td><td class="muted">${esc(a.owner)} · ${esc(a.source)}</td></tr>`).join("")}
      </table>
    </div>
    <p class="muted" style="margin-top:8px">${(cost.attribution || []).map(esc).join(" · ")}</p>`;
}

// ---------------------------------------------------------------- panels
const evHtml = (e) => {
  const href = safeUrl(e.ref);
  return `<div class="ev ${esc(e.confidence)}"><b>${esc(e.source)}</b> · ${esc(e.kind.replace(/_/g, " "))}
  <span class="label">${esc(e.confidence)}</span>${e.stale ? ' <span class="label">stale</span>' : ""}${e.trigger ? ` <span class="label" title="wording that triggered the hazard gate">“${esc(e.trigger)}”</span>` : ""}<br>
  ${esc(e.note)}<br><span class="muted">${local(e.observed_at)}${e.valid_until ? " · valid until " + local(e.valid_until) : ""}${href ? ` · <a href="${esc(href)}" target="_blank" rel="noopener noreferrer">source</a>` : ""}</span></div>`;
};

function renderSituation() {
  if (ACTIVE_MODE !== "live") {
    $("#situation").innerHTML = scenarioBarHtml() + costCardsHtml(SCEN_STATE.cost, SCEN_STATE.brief);
    bindScenarioControls();
    return;
  }
  if (!SNAP) {
    $("#situation").innerHTML = scenarioBarHtml() + '<p class="muted">Connecting to live situation…</p>';
    bindScenarioControls();
    return;
  }
  const s = SNAP, x = s.situation, c = s.counts, m = x.impact ? x.impact.modelled : null;
  const costRows = x.cost.filter((r) => !r.final);
  $("#situation").innerHTML = scenarioBarHtml() + `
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
    <h3>Recommended Civil-Protection Response</h3>
    ${x.actions.length ? x.actions.map((a) => `<div class="act ${a.priority}"><b>${a.priority}</b> · ${esc(a.text)}</div>`).join("") : '<p class="muted">No immediate emergency action required: no active confirmed closures.</p>'}
    ${x.repair_priority.length > 1 ? `<h3>Immediate Restoration Priority</h3><div class="table-wrap"><table><tr><th>Crossing</th><th>Reconnects</th><th>Restores access</th></tr>
      ${x.repair_priority.map((r) => `<tr><td>${esc(r.name)}</td><td>${fmt(r.reconnects_people)}</td><td>${fmt(r.restores_access_people)}</td></tr>`).join("")}</table></div>` : ""}
    ${x.cost.length ? `<h3>Cost clock per closure</h3><div class="table-wrap"><table><tr><th>Crossing</th><th>Since</th><th>Detour</th><th>Person-h</th></tr>
      ${x.cost.map((r) => `<tr><td>${esc(r.name)}${r.final ? ' <span class="label">reopened</span>' : ""}</td><td>${local(r.failed_at)}</td>
      <td>${r.detour_min == null ? "no route" : r.detour_min + " min"}</td><td>${r.rate_per_hour != null ? fmt(r.person_hours) : r.trips_per_hour != null ? fmt(r.trips_prevented) + " trips prevented" : '<span class="muted">needs traffic</span>'}</td></tr>`).join("")}</table></div>` : ""}`;
  bindScenarioControls();
  tick();
}

function renderIncidents() {
  if (!SNAP) return;
  const s = SNAP;
  $("#nInc").textContent = s.incidents.length || "";
  const intro = `<div class="tab-intro">
    <b>Active &amp; Recent Road / Bridge Closures</b> — Crossings flagged by satellite or national feeds (Fusion Rules F1–F7). Satellite signals flag suspected risk; confirmed status requires an official road-agency closure or field operator verification.
  </div>`;
  const card = (i, closed) => `<div class="card"><div class="top"><b>${esc(i.name)}</b><span class="pill st-${i.status}">${i.status}</span></div>
    <span class="muted">${esc(i.crossing)} · opened ${local(i.opened_at)}${i.failed_at ? " · failed " + local(i.failed_at) : ""}${closed ? " · closed " + local(i.closed_at) : ""}</span>
    <div><b>${esc(i.rule)}</b></div>${(i.evidence || []).map(evHtml).join("")}${closed ? "" : opsButtons(i.crossing)}</div>`;
  $("#incidents").innerHTML = intro +
    (s.incidents.length ? s.incidents.map((i) => card(i, false)).join("") : '<p class="muted">No open road or bridge incidents at this moment.</p>') +
    (s.recent_closed.length ? "<h3>Recently resolved (14 days)</h3>" + s.recent_closed.map((i) => card(i, true)).join("") : "") +
    (isOpUnlocked() ? "" : '<p class="muted">Field operators &amp; municipal administrators: click <b>Operator mode</b> (top right) to verify closures, enter traffic counts, or reopen crossings.</p>');
}

function renderSources() {
  if (!SNAP) return;
  const color = { ok: "#22c55e", degraded: "#eab308", error: "#dc2626", pending: "#64748b", not_configured: "#475569" };
  const intro = `<div class="tab-intro">
    <b>Official EU &amp; National Data Feeds</b> — Live polling status of European Union (Copernicus EMS Rapid Mapping, GloFAS River Discharge, Meteoalarm) and Bulgarian national road-agency (APIA DATEX II) hazard feeds.
  </div>`;
  $("#sources").innerHTML = intro + `<div class="table-wrap"><table><tr><th>Official Source</th><th>Status</th><th>Last check</th><th>Active signals</th></tr>
    ${SNAP.sources.map((h) => `<tr><td><b>${esc(h.source)}</b><br><span class="muted">polls every ${Math.round(h.interval_s / 60)} min</span></td>
    <td><span class="dot" style="background:${color[h.status] || "#64748b"}"></span>${esc(h.status.replace("_", " "))}${h.expired ? " · expired (F5)" : ""}</td>
    <td>${ago(h.last_ok)}</td><td>${h.signals} (${h.matched} on crossings)</td></tr>
    ${h.last_error ? `<tr><td colspan="4" class="muted">${esc(h.last_error)}</td></tr>` : ""}`).join("")}</table></div>
    <p class="muted op-only">System diagnostics (Operator mode): Database ${esc(SNAP.database.kind)} (${SNAP.database.ok ? "ok" : "in-memory fallback"}).
    Service started ${local(SNAP.started_at)} · Snapshot v${SNAP.version} · Archived raw feed payloads: <a href="/v1/raw" target="_blank" rel="noopener">/v1/raw</a>.</p>`;
}

function renderLog() {
  if (!SNAP) return;
  const intro = `<div class="tab-intro">
    <b>Crossing Status Audit Trail (Operator &amp; Audit Tool)</b> — Chronological log of every automatic fusion rule transition (F1–F7) and authenticated operator override across monitored crossings.
  </div>`;
  $("#log").innerHTML = intro + (SNAP.events.length ? `<div class="table-wrap"><table><tr><th>Time</th><th>Crossing</th><th>Transition &amp; Rule</th><th>Source / Actor</th></tr>
    ${SNAP.events.map((e) => `<tr><td>${local(e.at)}</td><td>${esc(e.note)}</td><td>${esc(e.from_status)} → <b>${esc(e.to_status)}</b><br><span class="muted">${esc(e.rule)}</span></td><td>${esc(e.by)}</td></tr>`).join("")}</table></div>`
    : '<p class="muted">No crossing status changes recorded in the current session.</p>');
}

function renderAnalystTab() {
  const pilotNet = NET_CACHE["burgas_south"] || NET;
  if (!pilotNet) return;
  const prevCid = $("#anCustomCross")?.value;
  const opts = pilotNet.crossings.slice(0, 20).map((c) =>
    `<option value="${esc(c.id)}" ${c.id === prevCid ? "selected" : ""}>${esc(c.id)} · ${esc(c.name)}</option>`
  ).join("");
  $("#analyst").innerHTML = `
    <div class="tab-intro">
      <b>Executive Decision Briefing (Rule-Based Analyst)</b> — Structured situation report for municipal, national &amp; EU civil-protection authorities. Every number is deterministically computed and cross-checked against official evidence IDs.
    </div>
    <div class="card">
      <b>Select Scenario Briefing</b> <span class="label">Deterministic</span>
      <div class="ops">
        <button id="anTabS1">S1: Tsarevo Flood (Sept 2023)</button>
        <button id="anTabS2">S2: Wildfire EMSR738 (Jul 2024)</button>
        <button id="anTabLive">Live Monitoring</button>
      </div>
      <div class="form-row op-only" style="margin-top:10px;padding-top:8px;border-top:1px solid var(--line)">
        <label>Operator / What-if single crossing test:
          <select id="anCustomCross">${opts}</select>
        </label>
        <button class="ghost" id="anCustomRun">Simulate 24 h closure</button>
      </div>
    </div>
    <div id="anOut">${SCEN_STATE.loading || SCEN_STATE.error || SCEN_STATE.cost ? costCardsHtml(SCEN_STATE.cost, SCEN_STATE.brief) : '<p class="muted">Select <b>S1: Tsarevo Flood</b> or <b>S2: Wildfire EMSR738</b> above to generate the full executive briefing, affected settlement breakdown, and assumption registry.</p>'}</div>`;
  $("#anTabS1")?.addEventListener("click", () => selectMode("s1"));
  $("#anTabS2")?.addEventListener("click", () => selectMode("s2"));
  $("#anTabLive")?.addEventListener("click", () => selectMode("live"));
  $("#anCustomRun")?.addEventListener("click", async () => {
    const cid = $("#anCustomCross").value;
    const mySeq = ++scenReqSeq;
    clearRepair();
    ACTIVE_MODE = "custom";
    SCEN_STATE.error = null;
    const payload = { region: "burgas_south", crossings: [cid], hours: 24, traffic_mode: "road_class_default", seasonal_multiplier: 1.0 };
    const cacheKey = JSON.stringify({ mode: "custom", targetRegion: "burgas_south", payload });
    const cached = SCEN_CACHE[cacheKey];
    if (cached && NET_CACHE["burgas_south"]) {
      if (ACTIVE_REGION !== "burgas_south") await loadNetwork("burgas_south", true);
      if (mySeq !== scenReqSeq) return;
      SCEN_STATE.loading = false;
      SCEN_STATE.cost = cached.cost;
      SCEN_STATE.brief = cached.brief;
      paintScenarioOverlay();
      renderSituation();
      renderAnalystTab();
      return;
    }
    SCEN_STATE.loading = true;
    renderSituation();
    renderAnalystTab();
    try {
      const netPromise = ACTIVE_REGION !== "burgas_south" ? loadNetwork("burgas_south", true) : Promise.resolve();
      const [cr, br] = await Promise.all([
        fetch("/v1/costs/scenario", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
        fetch("/v1/analyst/explain", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
        netPromise,
      ]);
      if (mySeq !== scenReqSeq) return;
      if (!cr.ok || !br.ok) throw new Error(`HTTP ${cr.status} / ${br.status}`);
      const [costJson, briefJson] = await Promise.all([cr.json(), br.json()]);
      if (mySeq !== scenReqSeq) return;
      SCEN_CACHE[cacheKey] = { cost: costJson, brief: briefJson };
      SCEN_STATE.cost = costJson;
      SCEN_STATE.brief = briefJson;
    } catch (err) {
      if (mySeq !== scenReqSeq) return;
      SCEN_STATE.error = String(err);
    } finally {
      if (mySeq === scenReqSeq) {
        SCEN_STATE.loading = false;
        paintScenarioOverlay();
        renderSituation();
        renderAnalystTab();
      }
    }
  });
}

function render() {
  syncOperatorUi();
  if (!SNAP) return;
  renderSituation(); renderAnalystTab(); renderIncidents(); renderSources(); renderLog(); paintMarkers();
  $("#updated").textContent = "data " + ago(SNAP.generated_at);
}

function tick() {
  if (!SNAP || ACTIVE_MODE !== "live") return;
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
setInterval(async () => {
  if ($("#live").textContent === "live") return;
  try { SNAP = await (await fetch("/v1/situation")).json(); render(); } catch (e) { /* offline */ }
}, 30000);

// ---------------------------------------------------------------- repair order (precomputed hybrid-F result, Gabrovo)
let REPAIR = null, REPAIR_CACHE = null, repairLayer = null, nachLayer = null, repairAll = false, repairError = null, repairLoading = false;
const REPAIR_REGION = "gabrovo";
const DEPTH_COLORS = { shallow: "#93c5fd", moderate: "#3b82f6", deep: "#1e3a8a", unknown: "#60a5fa" };
const stepColor = (n) => (n <= 10 ? "#dc2626" : n <= 30 ? "#f97316" : "#eab308");

function clearRepair() {
  [repairLayer, nachLayer].forEach((l) => l && l.remove());
  repairLayer = nachLayer = null;
  if (REPAIR) { REPAIR = null; renderRepairTab(); }
}

async function loadRepair(force = false) {
  const mySeq = ++scenReqSeq;
  repairLoading = true; repairError = null; renderRepairTab();
  try {
    if (!force && REPAIR_CACHE) {
      REPAIR = REPAIR_CACHE;
    } else {
      const r = await fetch(`/v1/priority?region=${REPAIR_REGION}`);
      if (!r.ok) throw new Error((await r.json()).detail || r.statusText);
      REPAIR_CACHE = await r.json();
      REPAIR = REPAIR_CACHE;
    }
    if (mySeq !== scenReqSeq) return;
    ACTIVE_MODE = "repair";
    SCEN_STATE.cost = null; SCEN_STATE.brief = null;
    if (scenarioLayer) { scenarioLayer.remove(); scenarioLayer = null; }
    await loadNetwork(REPAIR_REGION, true);
    if (mySeq !== scenReqSeq) return;
    paintRepair();
    renderSituation();
    renderAnalystTab();
  } catch (err) {
    if (mySeq === scenReqSeq) repairError = String(err);
  } finally {
    if (mySeq === scenReqSeq) {
      repairLoading = false;
      renderRepairTab();
    }
  }
}

function paintRepair() {
  [repairLayer, nachLayer].forEach((l) => l && l.remove());
  repairLayer = L.layerGroup().addTo(map);
  nachLayer = L.layerGroup();
  const hz = REPAIR.hazard;
  L.geoJSON(hz.geometry, {
    style: (f) => ({ color: DEPTH_COLORS[f.properties.depth_class] || "#60a5fa", weight: 0, fillColor: DEPTH_COLORS[f.properties.depth_class] || "#60a5fa", fillOpacity: 0.35 }),
  }).bindTooltip(esc(hz.label || "Modelled flood scenario")).addTo(repairLayer);
  REPAIR.units.forEach((u) => {
    L.polyline(u.shape, { color: stepColor(u.greedy_step), weight: 6, opacity: 0.9 })
      .bindTooltip(`#${u.greedy_step} ${esc(u.name)} · ${fmt(u.cost_eur)} EUR (assumed) · ${u.time_days} d`)
      .on("click", () => openRepairUnit(u.id)).addTo(repairLayer);
  });
  REPAIR.nach_top_segments.forEach((s) => L.polyline(s.shape, { color: "#7c3aed", weight: 3, dashArray: "2 5" })
    .bindTooltip(`NACH ${s.nach} · ${esc(s.road)}`).addTo(nachLayer));
}

function openRepairUnit(id) {
  const u = REPAIR.units.find((x) => x.id === id);
  const s = u.sensitivity;
  const html = `<b>#${u.greedy_step} ${esc(u.name)}</b><br>
    <span class="muted">${esc(u.id)} · ${fmt(u.length_m)} m closed, ${fmt(u.flooded_m)} m flooded${u.bridge ? " · includes bridge" : ""}</span><br>
    Standalone share (from all-closed state): link criticality ${(u.share_b * 100).toFixed(1)} % · access ${(u.share_c * 100).toFixed(1)} % · NACH ${(u.share_a * 100).toFixed(1)} %<br>
    Repair <span class="label">Assumed</span>: ${fmt(u.cost_eur)} EUR · ${u.time_days} days<br>
    Rank under assumption changes: P10 ${s.rank_p10} · P50 ${s.rank_p50} · P90 ${s.rank_p90} (top-10 in ${Math.round(s.prob_top10 * 100)} % of draws)`;
  L.popup({ maxWidth: 340 }).setLatLng([u.lat, u.lon]).setContent(html).openOn(map);
}
window.repairFocus = (id) => {
  const u = REPAIR.units.find((x) => x.id === id);
  map.fitBounds(L.polyline(u.shape).getBounds().pad(1.5), { maxZoom: 15 });
  openRepairUnit(id);
};

function repairCurveSvg(curve) {
  const w = 300, h = 54, maxDay = curve[curve.length - 1].day || 1;
  const pts = curve.map((c) => `${(c.day / maxDay * w).toFixed(1)},${(h - c.harm * (h - 4) - 2).toFixed(1)}`).join(" ");
  return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" role="img" aria-label="Remaining harm over repair days"><polyline points="${pts}" fill="none" stroke="#3b82f6" stroke-width="1.5"/></svg>
    <div class="muted">Remaining harm (1 = all sections closed) over ${fmt(maxDay)} working days, ${REPAIR.totals.crews} crew(s)</div>`;
}

function renderRepairTab() {
  const box = $("#repair");
  if (!box) return;
  const intro = `<div class="tab-intro">
    <b>Engineering Restoration Priority (Gabrovo Study · Operator Mode)</b> — Precomputed post-flood road repair sequence for municipal &amp; road-agency engineers. Ranks damaged sections by Hybrid Score F = (Link Criticality + Hospital Access Loss + Space Syntax NACH) ÷ Repair Effort.
  </div>`;
  if (!REPAIR) {
    box.innerHTML = intro + `<div class="card"><b>Repair order · Gabrovo region</b> <span class="label">Modelled</span>
      <p class="muted" style="margin:6px 0">Determines which flood-damaged road sections to repair first across Gabrovo, Tryavna, Dryanovo &amp; Sevlievo (precomputed offline by <code>scripts/repair_priority.py</code>).</p>
      <div class="ops"><button id="repairLoad">${repairLoading ? "Loading…" : "Load Gabrovo scenario"}</button></div>
      ${repairError ? `<p class="muted">Error: ${esc(repairError)}</p>` : ""}</div>`;
    $("#repairLoad")?.addEventListener("click", () => loadRepair(false));
    return;
  }
  const t = REPAIR.totals, ex = REPAIR.exact_check, rows = repairAll ? REPAIR.sequence : REPAIR.sequence.slice(0, 15);
  const w = REPAIR.weights, hz = REPAIR.hazard, shown = nachLayer && map.hasLayer(nachLayer);
  box.innerHTML = intro + `
    <div class="card"><b>Repair order · ${esc(REPAIR.region)}</b> <span class="label">Modelled</span>
      <p class="muted" style="margin:6px 0"><b>${esc(hz.label)}</b> (${esc(hz.source || "")}). ${esc(hz.event_id)}; no observed flood extent exists for this area.</p>
      <div class="ops"><button id="repairReload" class="ghost">Reload</button>
        <label><input type="checkbox" id="repairNach" ${shown ? "checked" : ""}> NACH top segments</label></div></div>
    <div class="kpis">
      <div class="kpi"><b>${fmt(t.repair_sections)}</b><small>damaged sections (${t.closed_km} km)</small></div>
      <div class="kpi"><b>${(t.cost_eur / 1e6).toFixed(1)} M€</b><small>repair cost <span class="label">Assumed</span></small></div>
      <div class="kpi"><b>${fmt(t.finish_day)} d</b><small>all repaired, ${t.crews} crew <span class="label">Assumed</span></small></div>
      <div class="kpi wide"><b>${fmt(t.people_without_life_critical_access_at_start)}</b><small>people outside the 30-min hospital access at start <span class="label">Modelled</span></small></div>
    </div>
    <div class="card">${repairCurveSvg(REPAIR.curve)}</div>
    <h3>Repair sequence</h3>
    <div class="table-wrap">
      <table><tr><th>#</th><th>Section</th><th>F</th><th>Cost € (assumed)</th><th>Days</th></tr>
        ${rows.map((r) => `<tr style="cursor:pointer" onclick="repairFocus('${esc(r.unit)}')"><td>${r.step}</td><td>${esc(r.name)}</td><td>${r.F.toFixed(3)}</td>
          <td>${fmt(r.cost_eur)}</td><td>${r.start_day}–${r.end_day}</td></tr>`).join("")}</table>
    </div>
    <div class="ops" style="margin-top:6px"><button id="repairMore" class="ghost">${repairAll ? "Show top 15" : `Show all ${REPAIR.sequence.length}`}</button></div>
    <p class="muted" style="margin-top:8px">F = (${w.B_link_criticality}·B + ${w.C_access_loss}·C + ${w.A_nach}·A) / effort; weights, costs and times are team assumptions.
      ${ex ? `Greedy vs exhaustive order on the top ${ex.units.length} sections: ${ex.greedy_gap_pct} % gap.` : ""}</p>
    <details><summary class="muted">Limitations (${REPAIR.limitations.length})</summary>
      <ul class="muted">${REPAIR.limitations.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></details>`;
  $("#repairReload")?.addEventListener("click", () => loadRepair(true));
  $("#repairMore")?.addEventListener("click", () => { repairAll = !repairAll; renderRepairTab(); });
  $("#repairNach")?.addEventListener("change", (e) => { e.target.checked ? nachLayer.addTo(map) : nachLayer.remove(); });
}

syncOperatorUi();
renderRepairTab();
loadNetwork("burgas_south", true).then(connect);
