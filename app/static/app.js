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

let LANG = sessionStorage.getItem("rw_lang") || "bg"; // "bg" | "en"
const tr = (bg, en) => (LANG === "bg" ? bg : en);

let NET = null, SNAP = null, markers = {}, networkLayer = null, settlementLayer = null, scenarioLayer = null, galileoLayer = null, lastMsg = 0;
const NET_CACHE = {};
const SCEN_CACHE = {};
let netReqSeq = 0, scenReqSeq = 0;
let ACTIVE_MODE = "live"; // "live" | "s1" | "s2" | "repair" | "custom"
let ACTIVE_REGION = "burgas_south";
let SHOW_GALILEO = true;
let SELECTED_OPT = 3; // Slide 4 option 1, 2, or 3
let WEIGHTS = { b: 0.4, c: 0.4, a: 0.2 };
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
  d.id = "mapLegendBox";
  return d;
};
legend.addTo(map);

function updateLegend() {
  const d = $("#mapLegendBox");
  if (!d) return;
  const stLabels = {
    normal: tr("нормално (normal)", "normal"),
    suspected: tr("предполагаемо (suspected)", "suspected"),
    reported: tr("вероятно / докладвано (reported)", "reported"),
    confirmed: tr("потвърдено прекъсване (confirmed)", "confirmed"),
  };
  d.innerHTML = Object.entries(COLORS).map(([k, c]) => `<span class="dot" style="background:${c}"></span>${stLabels[k]}`).join("<br>") +
    `<br><span class="dot" style="background:#3b82f6"></span>${tr("болница / Ниво 1 (OSM)", "hospital / Tier 1 (OSM)")}` +
    `<br><span class="dot" style="background:#06b6d4"></span>${tr("временен обход за Б (S1)", "interim bypass route (S1)")}` +
    `<br><span class="dot" style="background:#38bdf8;border:1px dashed #fff"></span>${tr("Galileo GNSS екип (симулиран)", "Galileo GNSS crew (simulated)")}` +
    `<br><span class="dot" style="background:#ea580c"></span>${tr("пожарен периметър (S2)", "burnt perimeter (S2)")}`;
}
updateLegend();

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

// ---------------------------------------------------------------- language toggle (BG / EN)
function syncStaticChrome() {
  document.documentElement.lang = LANG;
  const bt = $("#brandTitle"), bs = $("#brandSub"), lb = $("#langBtn");
  if (bt) bt.textContent = tr("Resilience Watch · Следващият час", "Resilience Watch · The Next Hour");
  if (bs) bs.textContent = tr(
    "Екип на УНСС · CASSINI Hackathon #12 · Гражданска защита, общини и ЕС",
    "UNWE Team · CASSINI Hackathon #12 · Municipal, National & EU Civil Resilience"
  );
  if (lb) lb.textContent = LANG === "bg" ? "🌐 BG · EN" : "🌐 EN · BG";

  const tSit = $("#tabBtnSituation"), tRep = $("#tabBtnRepair"), tAn = $("#tabBtnAnalyst"),
        tInc = $("#tabBtnIncidents"), tSrc = $("#tabBtnSources"), tLog = $("#tabBtnLog");
  if (tSit) tSit.textContent = tr("Обстановка", "Situation");
  if (tRep) tRep.textContent = tr("Приоритет (NACH)", "Repair Priority");
  if (tAn) tAn.textContent = tr("Обосновка", "Briefing");
  if (tInc) {
    const cnt = SNAP && SNAP.incidents.length ? SNAP.incidents.length : "";
    tInc.innerHTML = `${tr("Прекъсвания", "Closures")} <b id="nInc">${cnt}</b>`;
  }
  if (tSrc) tSrc.textContent = tr("Източници", "Data Feeds");
  if (tLog) tLog.textContent = tr("Дневник", "Audit Log");

  const ms = $("#mviewSplit"), mm = $("#mviewMap"), mp = $("#mviewPanel");
  if (ms) ms.textContent = tr("Разделен екран", "Split view");
  if (mm) mm.textContent = tr("Само карта", "Full map");
  if (mp) mp.textContent = tr("Само данни", "Full briefing");

  const ft = $("#appFooter");
  if (ft) {
    ft.innerHTML = tr(
      `Помощен инструмент за избор при възстановяване след наводнение (общини, ГД ПБЗН, АПИ и ЕС). Всяка стойност е етикетирана като <i>Потвърдено (Observed)</i>, <i>Моделирано (Modelled)</i> или <i>Предполагаемо (Assumed)</i>. © European Union, Copernicus Emergency Management Service; © OpenStreetMap contributors (ODbL). <a href="/docs" target="_blank" rel="noopener">API</a>`,
      `Decision-support tool for post-flood road restoration (municipalities, civil protection, road agencies & EU). Every figure is labelled <i>Observed</i>, <i>Modelled</i> or <i>Assumed</i>. © European Union, Copernicus Emergency Management Service; © OpenStreetMap contributors (ODbL). <a href="/docs" target="_blank" rel="noopener">API</a>`
    );
  }
  updateLegend();
  syncOperatorUi();
}

$("#langBtn")?.addEventListener("click", () => {
  LANG = LANG === "bg" ? "en" : "bg";
  sessionStorage.setItem("rw_lang", LANG);
  syncStaticChrome();
  render();
  renderRepairTab();
  paintGalileoLayer();
});

// ---------------------------------------------------------------- operator mode & modal
const key = () => sessionStorage.getItem("opkey") || "";
const isOpUnlocked = () => sessionStorage.getItem("opmode") === "1" || Boolean(key());

function syncOperatorUi() {
  const unlocked = isOpUnlocked();
  document.body.classList.toggle("op-unlocked", unlocked);
  const btn = $("#keyBtn");
  if (btn) {
    btn.textContent = unlocked
      ? (key() ? tr("Оператор: КЛЮЧ", "Operator: KEY SET") : tr("Оператор: ВКЛ", "Operator: ON"))
      : tr("Операторски режим", "Operator mode");
    btn.classList.toggle("op-active", unlocked);
  }
  if (!unlocked) {
    const activeTab = document.querySelector("nav button.on")?.dataset.tab;
    if (activeTab === "log") {
      activateTab("situation");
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
    const v = prompt(tr("Автомобили на ден през този участък (от преброяване или АПИ):", "Vehicles per day on this crossing (from a count or road agency):"));
    if (v === null) return;
    const o = prompt(tr("Средна заетост (пътници на автомобил, 1–5):", "Average occupancy (people per vehicle, 1–5):"), "1.5");
    if (o === null) return;
    const h = prompt(tr("Очаквана продължителност на затваряне в часове (по избор):", "Expected closure hours (optional):"), "");
    Object.assign(body, { vehicles_per_day: v, occupancy: o, expected_hours: h || null });
  } else {
    const note = prompt(tr(`Бележка за "${action}" (по избор):`, `Note for "${action}" (optional):`), "");
    if (note === null) return;
    body.note = note;
  }
  const r = await fetch("/v1/reports", { method: "POST", headers: { "Content-Type": "application/json", "X-Operator-Key": key() }, body: JSON.stringify(body) });
  if (!r.ok) alert((await r.json()).detail || r.statusText);
}
window.act = act;
const opsButtons = (id) => isOpUnlocked() ? `<div class="ops op-only">
  <button onclick="act('${id}','close')">${tr("Потвърди затваряне", "Confirm closure")}</button>
  <button onclick="act('${id}','report')">${tr("Сигнал от терен", "Field report")}</button>
  <button onclick="act('${id}','open')">${tr("Отвори отново", "Reopen")}</button>
  <button onclick="act('${id}','clear')">${tr("Изчисти", "Clear override")}</button>
  <button onclick="act('${id}','traffic')">${tr("Трафик данни", "Traffic data")}</button></div>` : "";

// ---------------------------------------------------------------- simulated Galileo GNSS crew traces (Section 3.4 & 4.5)
const GALILEO_TRACES = {
  burgas: [
    {
      id: "GAL-CREW-1",
      name_bg: "Ремонтен екип 1 (Мобилен мост / Понтон — Път Б: III-9901 Царево–Ахтопол)",
      name_en: "Repair Crew 1 (Mobile Bridge / Bypass — Road B: III-9901 Tsarevo–Ahtopol)",
      role_bg: "Навигация и теренно потвърждение на проходимост (X045 Изгревско дере)",
      role_en: "Crew navigation & field passability confirmation (X045 Izgrevsko dere)",
      pos: [42.1575, 27.8568],
      track: [[42.1715, 27.8510], [42.1652, 27.8535], [42.1605, 27.8555], [42.1575, 27.8568]],
    },
    {
      id: "GAL-PATROL-2",
      name_bg: "Инженерен патрул 2 (Оглед на устои — Път А: II-99 Мост Китен)",
      name_en: "Engineering Patrol 2 (Abutment inspection — Road A: II-99 Kiten Bridge)",
      role_bg: "Потвърждение от терен: ограничение >12 т и проверка на обхода (X027)",
      role_en: "Field verification: >12 t restriction & detour check (X027)",
      pos: [42.2253, 27.7771],
      track: [[42.2380, 27.7710], [42.2320, 27.7745], [42.2253, 27.7771]],
    },
  ],
  gabrovo: [
    {
      id: "GAL-GB-1",
      name_bg: "Ремонтен екип 1 — Път 403 край Кормянско (#1 по приоритет F)",
      name_en: "Repair Crew 1 — Road 403 near Kormiansko (#1 by priority score F)",
      role_bg: "Възстановяване на болничния достъп към МБАЛ Габрово / Севлиево",
      role_en: "Restoring hospital access corridor toward Gabrovo / Sevlievo",
      pos: [43.0391, 25.0652],
      track: [[43.0250, 25.0850], [43.0320, 25.0740], [43.0391, 25.0652]],
    },
    {
      id: "GAL-GB-2",
      name_bg: "Инженерен патрул 2 — Обход Габрово–Трявна (проверка на мостове)",
      name_en: "Engineering Patrol 2 — Gabrovo–Tryavna corridor (bridge inspection)",
      role_bg: "Теренна проверка на проходимостта на наводнени участъци",
      role_en: "Field passability verification of flooded road segments",
      pos: [42.8745, 25.3320],
      track: [[42.8680, 25.3180], [42.8715, 25.3250], [42.8745, 25.3320]],
    },
  ],
};

function paintGalileoLayer() {
  if (galileoLayer) { galileoLayer.remove(); galileoLayer = null; }
  if (!SHOW_GALILEO) return;
  galileoLayer = L.layerGroup().addTo(map);
  const list = ACTIVE_REGION === "gabrovo" ? GALILEO_TRACES.gabrovo : GALILEO_TRACES.burgas;
  list.forEach((g) => {
    const title = tr(g.name_bg, g.name_en);
    const role = tr(g.role_bg, g.role_en);
    const simBadge = tr("СИМУЛИРАНА СЛЕДА ОТ GALILEO GNSS", "SIMULATED GALILEO GNSS TRACE");
    const simNote = tr(
      "Galileo осигурява позициониране и навигация на ремонтните екипи и гео-маркирано потвърждение на проходимостта от терен (Раздел 3.4). Ясно обозначена симулация.",
      "Galileo provides repair-crew positioning, navigation, and geo-stamped field passability confirmation (Section 3.4). Clearly labelled simulation."
    );
    L.polyline(g.track, { color: "#38bdf8", weight: 3, dashArray: "5 6", opacity: 0.9 })
      .bindTooltip(`🛰️ ${esc(title)} · ${esc(simBadge)}`).addTo(galileoLayer);
    L.circleMarker(g.pos, { radius: 8, color: "#0284c7", fillColor: "#38bdf8", fillOpacity: 0.95, weight: 2 })
      .bindTooltip(`🛰️ ${esc(title)} (${esc(simBadge)})`)
      .bindPopup(`<span class="badge-galileo">🛰️ ${esc(simBadge)}</span><br><b>${esc(title)}</b><br><span class="muted">${esc(g.id)} · ${esc(role)}</span><br><small class="muted">${esc(simNote)}</small>`)
      .addTo(galileoLayer);
  });
}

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
  paintGalileoLayer();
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
  }).bindTooltip(`${esc(p.name)}: ${p.disconnected ? tr("отрязано от болница", "cut off from hospitals") : `+${p.hospital_delta ?? "?"} min`}`).addTo(settlementLayer));
}

function paintScenarioOverlay() {
  if (scenarioLayer) { scenarioLayer.remove(); scenarioLayer = null; }
  if (ACTIVE_MODE === "live" || !SCEN_STATE.cost || !SCEN_STATE.cost.map_overlay) return;
  const ov = SCEN_STATE.cost.map_overlay;
  scenarioLayer = L.layerGroup().addTo(map);
  const bounds = [];

  if (ov.burnt_geojson) {
    const geo = L.geoJSON(ov.burnt_geojson, {
      style: { color: "#ea580c", weight: 2, fillColor: "#f97316", fillOpacity: 0.35 },
    }).bindTooltip("EMSR738 burnt area (CEMS GRA)").addTo(scenarioLayer);
    const b = geo.getBounds();
    if (b.isValid()) bounds.push(b);
  }

  (ov.closed_edges || []).forEach((ce) => {
    if (!ce.shape || ce.shape.length < 2) return;
    const line = L.polyline(ce.shape, { color: "#dc2626", weight: 5, opacity: 0.9 })
      .bindTooltip(`${tr("Прекъснат участък", "Closed edge")} (${esc(ce.road || "road")})`).addTo(scenarioLayer);
    bounds.push(line.getBounds());
  });

  (ov.closed_crossings || []).forEach((cc) => {
    const roadTag = cc.id === "X027" ? tr("ПЪТ А (II-99 Китен)", "ROAD A (II-99 Kiten)") : cc.id === "X045" ? tr("ПЪТ Б (III-9901 Царево–Ахтопол)", "ROAD B (III-9901 Tsarevo–Ahtopol)") : cc.id;
    const m = L.circleMarker([cc.lat, cc.lon], {
      radius: 11, color: "#991b1b", fillColor: "#dc2626", fillOpacity: 0.95, weight: 2,
    }).bindTooltip(`${esc(roadTag)} · ${esc(cc.name)}`).addTo(scenarioLayer);
    bounds.push(m.getLatLng());
  });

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
    ${tr("При самостоятелно затваряне", "If closed alone")} <span class="label">Modelled</span>: ${fmt(c.population_disconnected)} ${tr("души изолирани", "people cut off")}, ${fmt(c.population_losing_access)} ${tr("губят 30-мин достъп до болница", "lose 30-min hospital access")}.
    ${inc ? `<div style="margin-top:6px"><b>${esc(inc.rule)}</b>${inc.evidence.map(evHtml).join("")}</div>` : ""}
    <div class="ops">
      <button onclick="whatIf('${id}')">${tr("Симулация: затвори за 24 ч", "What-if: close for 24 h")}</button>
      ${ACTIVE_REGION.startsWith("burgas_south") ? `<button onclick="showCap('${id}')">🛰️ Galileo CAP 1.2</button>` : ""}
    </div>
    <div id="wi-${id}"></div>${opsButtons(id)}`;
  L.popup({ maxWidth: 340 }).setLatLng([c.lat, c.lon]).setContent(html).openOn(map);
}
window.whatIf = async (id) => {
  const box = document.getElementById("wi-" + id);
  box.textContent = tr("Изчисляване…", "Modelling…");
  const r = await (await fetch("/v1/scenario", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ crossings: [id] }) })).json();
  const m = r.modelled, d = r.closed[0].detour_min;
  box.innerHTML = `<div class="ev">${tr("Обход", "Detour")} ${d == null ? tr("няма алтернативен път", "none: no alternative road") : d + " min"} · ${m.settlements_affected} ${tr("населени места", "settlements affected")} ·
    ${fmt(m.population_disconnected)} ${tr("изолирани", "people cut off")}${m.disconnected_settlements.length ? " (" + esc(m.disconnected_settlements.join(", ")) + ")" : ""} <span class="label">Modelled</span></div>`;
};
window.showCap = async (id) => {
  const box = document.getElementById("wi-" + id);
  if (!box) return;
  box.textContent = "Galileo EWSS CAP 1.2…";
  const r = await (await fetch(`/v1/galileo/cap/${encodeURIComponent(id)}`)).json();
  box.innerHTML = `<div class="ev"><span class="badge-galileo">🛰️ Galileo EWSS CAP 1.2 (${esc(r.status)})</span><pre class="cap">${esc(r.cap_xml)}</pre></div>`;
};

// ---------------------------------------------------------------- Slide 4: Cost of Delay & 3-Option Comparison ("Първо А" vs "Първо Б" vs "Временно решение за Б")
function slide4ComparisonHtml() {
  return `
    <div class="card">
      <div class="top">
        <b>${tr("Слайд 4 Демо: Имаме 1 ремонтен екип и 2 прекъснати пътя (А и Б). Какво правим първо?", "Slide 4 Demo: 1 Repair Crew & 2 Cut Roads (A and B). What Do We Restore First?")}</b>
        <span class="label">${tr("Моделирано с диапазони", "Modelled with ranges")}</span>
      </div>
      <p class="muted" style="margin:6px 0">
        <b>${tr("Път А (Мост Китен II-99 · X027):", "Road A (Kiten Bridge II-99 · X027):")}</b> ${tr("по-голям трафик (2 500 авт./ден), но удобен обход (+11 мин); ремонт: 3 дни.", "higher traffic (2,500 veh/d), convenient detour (+11 min); repair: 3 days.")}<br>
        <b>${tr("Път Б (Мост Царево–Ахтопол III-9901 · X045):", "Road B (Tsarevo–Ahtopol Bridge III-9901 · X045):")}</b> ${tr("обслужва 2 485 жители (Ахтопол, Синеморец, Варвара, Бродилово, Резово), но е единствената стандартна връзка към болницата; пълен ремонт: 6 дни (или временно решение за 1 ден).", "serves 2,485 residents (Ahtopol, Sinemorets, Varvara, Brodilovo, Rezovo), sole standard-vehicle hospital link; full repair: 6 days (or 1-day temporary bypass).")}
      </p>
      <div class="delay-banner">
        <b>⏱️ ${tr("Цената на забавянето (+24 часа бездействие):", "Cost of Delay (+24 hours without action):")}</b>
        ${tr(
          "Всеки следващ ден забавяне добавя <b>+7 100 човекочаса обходи</b> (диапазон P10–P90: <b>5 112–8 983 ч.ч.</b>) и <b>+59 640 човекочаса без 30-мин достъп до болница</b> (2 485 души × 24 ч).",
          "Every extra day of delay adds <b>+7,100 person-hours of detour delay</b> (P10–P90 range: <b>5,112–8,983 p-h</b>) and <b>+59,640 person-hours without 30-min hospital access</b> (2,485 people × 24 h)."
        )}
      </div>
      <div class="opt-grid">
        <div class="opt-card warn ${SELECTED_OPT === 1 ? "selected" : ""}" onclick="focusSlide4Option(1)">
          <div class="top">
            <b>${tr("Вариант 1: Първо Път А (3 дни), после Път Б (6 дни)", "Option 1: First Road A (3 d), then Road B (6 d)")}</b>
            <span class="badge-hosp">⚠️ ${tr("9 дни без болница", "9 d without hospital")}</span>
          </div>
          <div class="opt-meta">
            <span>${tr("Загуба от обходи (C1):", "Detour loss (C1):")} <b>21,300 ${tr("ч.ч.", "p-h")}</b> <span class="muted">(P10–P90: 15,335–26,948)</span></span> ·
            <span>${tr("Без достъп до болница (C3):", "Hospital cutoff (C3):")} <b>9 ${tr("дни (536,760 ч.ч.)", "days (536,760 p-h)")}</b></span>
          </div>
          <div class="muted" style="font-size:11.5px;margin-top:3px">
            ${tr("Най-малка транспортна загуба по главния път след ден 3, но 2 485 жители остават 9 дни без стандартен достъп до спешна помощ.", "Lowest main-road detour loss after day 3, but leaves 2,485 residents without standard emergency hospital access for 9 full days.")}
          </div>
        </div>

        <div class="opt-card mid ${SELECTED_OPT === 2 ? "selected" : ""}" onclick="focusSlide4Option(2)">
          <div class="top">
            <b>${tr("Вариант 2: Първо Път Б (6 дни), после Път А (3 дни)", "Option 2: First Road B (6 d), then Road A (3 d)")}</b>
            <span class="label">${tr("6 дни без болница (-33%)", "6 d hospital cutoff (-33%)")}</span>
          </div>
          <div class="opt-meta">
            <span>${tr("Загуба от обходи (C1):", "Detour loss (C1):")} <b>63,900 ${tr("ч.ч.", "p-h")}</b> <span class="muted">(P10–P90: 46,004–80,843)</span></span> ·
            <span>${tr("Без достъп до болница (C3):", "Hospital cutoff (C3):")} <b>6 ${tr("дни (спестени 178,920 ч.ч.)", "days (178,920 p-h avoided)")}</b></span>
          </div>
          <div class="muted" style="font-size:11.5px;margin-top:3px">
            ${tr("Съкращава болничната изолация с 3 дни (178 920 избегнати човекочаса изолация), но трафикът по Път А ползва обход през всичките 9 дни.", "Cuts hospital isolation by 3 days (178,920 isolation person-hours avoided), while Road A traffic uses its detour for all 9 days.")}
          </div>
        </div>

        <div class="opt-card best ${SELECTED_OPT === 3 ? "selected" : ""}" onclick="focusSlide4Option(3)">
          <div class="top">
            <b>${tr("Вариант 3 (Избран): Временно решение за Б (1 ден — брод/понтон), после А (3 дни)", "Option 3 (Recommended): Temporary Bypass for B (1 d — ford/pontoon), then A (3 d)")}</b>
            <span class="pill on">${tr("Достъп до болница от Ден 1", "Hospital access on Day 1")}</span>
          </div>
          <div class="opt-meta">
            <span>${tr("Загуба от обходи (C1):", "Detour loss (C1):")} <b>39,448 ${tr("ч.ч.", "p-h")}</b> <span class="muted">(P10–P90: 28,402–49,905)</span></span> ·
            <span>${tr("Без достъп до болница (C3):", "Hospital cutoff (C3):")} <b>1 ${tr("ден (избегнати 477,120 ч.ч. / -89%)", "day (477,120 p-h avoided / -89%)")}</b></span>
          </div>
          <div class="muted" style="font-size:11.5px;margin-top:3px">
            <b>${tr("Извод (Слайд 4):", "Takeaway (Slide 4):")}</b> ${tr("Вариантът с най-малка транспортна загуба (Вариант 1) НЕ е този, който осигурява най-бърз достъп до болница. Временното решение за Път Б възстановява спешния достъп за 24 ч и спестява 89% от изолацията.", "The option with the lowest detour cost (Option 1) is NOT the one that restores hospital access fastest. A 1-day temporary bypass on Road B restores emergency care in 24 h and avoids 89% of isolation.")}
          </div>
        </div>
      </div>
    </div>`;
}

window.focusSlide4Option = (optNum) => {
  SELECTED_OPT = optNum;
  if (optNum === 1) {
    map.setView([42.2252, 27.7769], 12);
    if (markers["X027"]) openCrossing("X027");
  } else if (optNum === 2) {
    map.setView([42.1573, 27.8576], 12);
    if (markers["X045"]) openCrossing("X045");
  } else {
    if (SCEN_STATE.s1Region !== "burgas_south_4x4_tracks") {
      SCEN_STATE.s1Region = "burgas_south_4x4_tracks";
      runSelectedScenario();
      return;
    }
    map.setView([42.1573, 27.8576], 11);
  }
  renderSituation();
};

// ---------------------------------------------------------------- scenario runner (first screen + rule-based tab)
async function selectMode(mode) {
  const mySeq = ++scenReqSeq;
  if (mode === "repair_jump") {
    activateTab("repair");
    await loadRepair(false);
    return;
  }
  clearRepair();
  ACTIVE_MODE = mode;
  SCEN_STATE.error = null;
  if (mode === "live") {
    SCEN_STATE.loading = false;
    SCEN_STATE.cost = null;
    SCEN_STATE.brief = null;
    if (ACTIVE_REGION !== "burgas_south") await loadNetwork("burgas_south", true);
    else { paintMarkers(); paintGalileoLayer(); }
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
      hours: null,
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
    paintGalileoLayer();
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
      paintGalileoLayer();
      renderSituation();
      renderAnalystTab();
    }
  }
}

function scenarioBarHtml() {
  return `
    <div class="tab-intro">
      <b>${tr("„Следващият час“ — Оценка на непреките загуби и избор на действие след наводнение", "The Next Hour — Post-Flood Indirect Loss & Restoration Action Comparison")}</b> —
      ${tr(
        "Свързва сателитния обхват от Copernicus и пътната мрежа с нарастващите във времето загуби (обходи и прекъснат достъп до болница) за общини, гражданска защита и ЕС.",
        "Connects Copernicus flood extent and the road network with accumulating time losses (detours and hospital cutoff) for municipalities, civil protection & EU authorities."
      )}
    </div>
    <div class="card">
      <div class="top">
        <b>${tr("Избор на сценарий (Фокус: Наводнение и пътна мрежа)", "Scenario Selector (Focus: Flood & Road Network)")}</b>
        <span class="label">${tr("Работи без интернет", "Offline-ready")}</span>
      </div>
      <div class="seg">
        <button id="modeLive" class="${ACTIVE_MODE === "live" ? "active" : ""}">${tr("На живо (АПИ/CEMS)", "Live feeds")}</button>
        <button id="modeS1" class="${ACTIVE_MODE === "s1" ? "active" : ""}">${tr("S1: Наводнение Царево (Слайд 4)", "S1: Tsarevo flood (Slide 4)")}</button>
        <button id="modeGabrovo" class="${ACTIVE_MODE === "repair" ? "active" : ""}">${tr("Габрово: Приоритет + NACH", "Gabrovo: NACH Priority")}</button>
        <button id="modeS2" class="${ACTIVE_MODE === "s2" ? "active" : ""}">${tr("S2: Пожар EMSR738", "S2: Fire EMSR738")}<span class="badge-roadmap">${tr("Пътна карта", "Roadmap")}</span></button>
      </div>
      <div class="form-row" style="margin-top:4px;justify-content:space-between">
        <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
          <input type="checkbox" id="toggleGalileo" ${SHOW_GALILEO ? "checked" : ""}>
          <span>🛰️ ${tr("Galileo GNSS позиции на ремонтните екипи (ясно обозначени симулирани следи)", "Galileo GNSS repair-crew traces (clearly labelled simulation)")}</span>
        </label>
      </div>
      ${ACTIVE_MODE === "s1" ? `
        <div class="form-row">
          <label>${tr("Проходимост / Временно решение", "Road passability / Bypass")}
            <select id="s1Bound">
              <option value="burgas_south_rezovo" ${SCEN_STATE.s1Region === "burgas_south_rezovo" ? "selected" : ""}>${tr("Стандартни автомобили и линейки (Ахтопол–Резово изолирани)", "Standard vehicles (unclassified+, incl. Rezovo)")}</option>
              <option value="burgas_south_4x4_tracks" ${SCEN_STATE.s1Region === "burgas_south_4x4_tracks" ? "selected" : ""}>${tr("Временно решение за Б: горски обход 4x4 / понтон (@ 10 км/ч)", "Interim 4x4 forestry tracks / temporary bypass (@ 10 km/h)")}</option>
              <option value="burgas_south_all_roads" ${SCEN_STATE.s1Region === "burgas_south_all_roads" ? "selected" : ""}>${tr("Всички проходими улици (долна граница)", "All drivable roads (incl. Nestinarka streets)")}</option>
            </select>
          </label>
        </div>
        <div class="form-row">
          <label>${tr("Продължителност", "Duration")}
            <select id="s1Dur">
              <option value="48" ${SCEN_STATE.s1Hours === 48 ? "selected" : ""}>${tr("48 ч (2 дни · обявен метален мост 7 септ.)", "48 h (2 d · 7 Sept announcement)")}</option>
              <option value="528" ${SCEN_STATE.s1Hours === 528 ? "selected" : ""}>${tr("528 ч (22 дни · временен брод АПИ 27 септ.)", "528 h (22 d · 27 Sept bypass ford)")}</option>
            </select>
          </label>
          <label>${tr("Трафик", "Traffic")}
            <select id="s1Traff">
              <option value="1000" ${SCEN_STATE.s1Journeys === "1000" ? "selected" : ""}>1,000 ${tr("авт./ден", "veh/d")}</option>
              <option value="2500" ${SCEN_STATE.s1Journeys === "2500" ? "selected" : ""}>2,500 ${tr("авт./ден", "veh/d")}</option>
              <option value="5000" ${SCEN_STATE.s1Journeys === "5000" ? "selected" : ""}>5,000 ${tr("авт./ден", "veh/d")}</option>
              <option value="unknown" ${SCEN_STATE.s1Journeys === "unknown" ? "selected" : ""}>${tr("Неизвестен (Unknown)", "Unknown")}</option>
            </select>
          </label>
          <label>${tr("Сезон ×", "Season ×")} <input id="s1Season" type="number" min="1" max="5" step="0.5" value="${SCEN_STATE.s1Season}" style="width:54px"></label>
        </div>` : ""}
      ${ACTIVE_MODE === "s2" ? `
        <div class="form-row">
          <span class="muted"><b>${tr("Следващ етап от пътната карта (Раздел 2.4 и 3.8):", "Roadmap Next Stage (Sections 2.4 & 3.8):")}</b> ${tr("Демонстрира същия двигател за непреки загуби върху реален горски пожар от Copernicus EMS (EMSR738, Болярово–Ямбол, 72 ч активно разпространение, 24–192 ч диапазон).", "Demonstrates the same indirect-loss engine on a real Copernicus EMS wildfire (EMSR738, Bolyarovo–Yambol, 72 h active spread, 24–192 h range).")}</span>
        </div>
        <div class="form-row">
          <label>${tr("Сезон ×", "Season ×")} <input id="s2Season" type="number" min="1" max="5" step="0.5" value="${SCEN_STATE.s2Season}" style="width:54px"></label>
          <button class="ghost" id="s2Rerun">${tr("Обнови", "Update")}</button>
        </div>` : ""}
    </div>`;
}

function bindScenarioControls() {
  $("#modeLive")?.addEventListener("click", () => selectMode("live"));
  $("#modeS1")?.addEventListener("click", () => selectMode("s1"));
  $("#modeGabrovo")?.addEventListener("click", () => selectMode("repair_jump"));
  $("#modeS2")?.addEventListener("click", () => selectMode("s2"));
  $("#toggleGalileo")?.addEventListener("change", (e) => {
    SHOW_GALILEO = e.target.checked;
    paintGalileoLayer();
  });
  $("#s1Bound")?.addEventListener("change", (e) => { SCEN_STATE.s1Region = e.target.value; runSelectedScenario(); });
  $("#s1Dur")?.addEventListener("change", (e) => { SCEN_STATE.s1Hours = Number(e.target.value); runSelectedScenario(); });
  $("#s1Traff")?.addEventListener("change", (e) => { SCEN_STATE.s1Journeys = e.target.value; runSelectedScenario(); });
  $("#s1Season")?.addEventListener("change", (e) => { SCEN_STATE.s1Season = Number(e.target.value || 1); runSelectedScenario(); });
  $("#s2Rerun")?.addEventListener("click", () => { SCEN_STATE.s2Season = Number($("#s2Season").value || 1); runSelectedScenario(); });
}

function costCardsHtml(cost, brief) {
  if (SCEN_STATE.loading) return `<div class="card muted">${tr("Изчисляване на сценария и обосновката…", "Computing scenario and rule-based brief…")}</div>`;
  if (SCEN_STATE.error) return `<div class="card">Error: ${esc(SCEN_STATE.error)}</div>`;
  if (!cost || !brief) return "";
  const comp = cost.components;
  const c1 = comp.C1_detour_delay, c2 = comp.C2_access_loss, c3 = comp.C3_isolation, c4 = comp.C4_service_outage, c5 = comp.C5_displacement;
  const tiers = Object.values(c2.tiers || {});
  const ov = cost.map_overlay || {};
  const assumpRows = (cost.assumptions && cost.assumptions.report) || [];
  return `
    ${ACTIVE_MODE === "s1" ? slide4ComparisonHtml() : ""}
    <div class="kpis">
      <div class="kpi wide">
        <b>${c1.person_hours == null ? "Unknown" : `${fmt(c1.person_hours)} (P50 ${fmt(c1.p50)})`}</b>
        <small>${tr("Показател B / C1 · Загуба от обходи (човекочаса) · Диапазон P10–P90:", "Indicator B / C1 · Detour delay (person-hours) · P10–P90 sensitivity range:")} ${fmt(c1.p10)}–${fmt(c1.p90)}
          <span class="label">${esc(c1.label)}</span></small>
      </div>
      <div class="kpi wide">
        <b>${c3.person_hours == null ? "Unknown" : `${fmt(c3.person_hours)} (P50 ${fmt(c3.p50)})`}</b>
        <small>${tr("Показател C / C3 · Прекъснат достъп до болница (хора × часове, отделен критерий):", "Indicator C / C3 · Hospital isolation exposure (people × hours, separate non-monetary criterion):")} ${fmt(c3.people_isolated)} ${tr("изолирани", "isolated")}
          ${c3.disconnected_settlements.length ? `(${esc(c3.disconnected_settlements.join(", "))})` : ""} · P10–P90: ${fmt(c3.p10)}–${fmt(c3.p90)}
          <span class="label">${esc(c3.label)}</span></small>
      </div>
      <div class="kpi wide">
        <b>${c4.service_hours == null ? "Unknown" : `${fmt(c4.service_hours)} (P50 ${fmt(c4.p50)})`}</b>
        <small>${tr("C4 · Часове прекъсната работа на обекти", "C4 · Service-outage hours")} · ${fmt(c4.facilities_closed)} ${tr("засегнати обекта", "facilities closed")}
          ${c4.facilities.length ? `(${esc(c4.facilities.map((f) => f.name).join(", "))})` : ""} · P10–P90: ${fmt(c4.p10)}–${fmt(c4.p90)}
          <span class="label">${esc(c4.label)}</span></small>
      </div>
      <div class="kpi"><b>${fmt(c2.life_critical_people)}</b><small>${tr("C2 Загуба на 30-мин болница", "C2 Access loss (T1)")}</small></div>
      <div class="kpi"><b>${fmt(c5.population_displaced)}</b><small>${tr("C5 Засегнато население", "C5 Footprint pop.")}</small></div>
      <div class="kpi"><b>${fmt(cost.closed_edge_count)}</b><small>${tr("Прекъснати ребра", "Closed edges")}</small></div>
    </div>
    ${ov.interim_route ? `<div class="card"><b>${tr("Временен обход:", "Interim route:")}</b> ${esc(ov.interim_route.label)}</div>` : ""}
    <div class="card">
      <b>${tr("Обяснима обосновка (Без произволни числа · Правила ضد двойно броене)", "Explainable Briefing (Deterministic · Anti-Double-Counting Rules)")}</b>
      <span class="pill st-${brief.confidence === "high" ? "reopened" : brief.confidence === "medium" ? "suspected" : "reported"}">${esc(brief.confidence)} confidence</span>
      <p style="margin:6px 0">${esc(brief.narrative)}</p>
      ${(brief.priority_actions || []).map((a) => `<div class="act high"><b>${esc(a.action)}</b><br><span class="muted">${esc(a.reason)} · evidence: ${esc((a.evidence_ids || []).join(", "))}</span></div>`).join("")}
      ${brief.data_gaps && brief.data_gaps.length ? `<div class="muted" style="margin-top:6px"><b>${tr("Липсващи данни (третирани като неизвестни, никога като безопасни):", "Data gaps (treated as unknown):")}</b> ${brief.data_gaps.map(esc).join(" · ")}</div>` : ""}
    </div>
    <h3>${tr("Достъп до жизненоважни услуги по нива (Показател C)", "Service-access tiers (C2 / C3)")}</h3>
    <div class="table-wrap">
      <table><tr><th>${tr("Ниво на услуга", "Tier")}</th><th>${tr("Праг", "Threshold")}</th><th>${tr("Над прага", "Lose access")}</th><th>${tr("Изолирани", "Isolated")}</th></tr>
        ${tiers.map((t) => `<tr><td>${esc(t.label)}</td><td>${t.threshold_min} min</td><td>${t.people_losing_access == null ? "unknown" : fmt(t.people_losing_access)}</td><td>${t.people_isolated == null ? "unknown" : fmt(t.people_isolated)}</td></tr>`).join("")}
      </table>
    </div>
    <h3>${tr("Прозрачен списък с допускания и източници", "Assumptions list")} (${assumpRows.length})</h3>
    <div class="assump-list">
      <table><tr><th>${tr("Параметър", "Parameter")}</th><th>${tr("Стойност", "Value")}</th><th>${tr("Източник", "Owner / Source")}</th></tr>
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
    $("#situation").innerHTML = scenarioBarHtml() + `<p class="muted">${tr("Свързване с потока от данни на живо…", "Connecting to live situation…")}</p>`;
    bindScenarioControls();
    return;
  }
  const s = SNAP, x = s.situation, c = s.counts, m = x.impact ? x.impact.modelled : null;
  const costRows = x.cost.filter((r) => !r.final);
  $("#situation").innerHTML = scenarioBarHtml() + slide4ComparisonHtml() + `
    <div class="kpis">
      <div class="kpi"><b style="color:${COLORS.confirmed}">${c.confirmed}</b><small>${tr("потвърдени (confirmed)", "confirmed closures")}</small></div>
      <div class="kpi"><b style="color:${COLORS.reported}">${c.reported}</b><small>${tr("вероятни (reported)", "reported")}</small></div>
      <div class="kpi"><b style="color:${COLORS.suspected}">${c.suspected}</b><small>${tr("предполагаеми (suspected)", "suspected")}</small></div>
      <div class="kpi wide"><b>${m ? fmt(m.population_disconnected) : 0}</b><small>${tr("жители без пътен достъп до болница в момента", "people cut off from all mapped hospitals now")} <span class="label">Modelled</span>
        ${m && m.disconnected_settlements.length ? "· " + esc(m.disconnected_settlements.join(", ")) : ""}</small></div>
      <div class="kpi wide"><b id="isoClock">${x.isolation ? fmt(x.isolation.person_hours) : 0}</b><small>${tr("натрупани човекочаса болнична изолация (хора × часове)", "person-hours of isolation so far (people × hours without road access to a hospital)")} <span class="label">Modelled</span></small></div>
      <div class="kpi wide"><b id="detourClock">–</b><small>${tr("натрупани човекочаса от обходи", "person-hours lost to detours so far")} <span class="label">Modelled</span> ${costRows.some((r) => r.needs) ? tr("· нужни са данни за трафик (никога не се измислят)", "· needs traffic data for some closures (never invented)") : ""}</small></div>
      <div class="kpi wide"><b>${m ? fmt(m.population_losing_access) : 0}</b><small>${tr("жители със затруднен (>30 мин) достъп до болница", "people losing 30-minute hospital access")} <span class="label">Modelled</span></small></div>
    </div>
    ${x.if_reports_confirmed ? `<div class="card">${tr("Ако докладваните ограничения бъдат потвърдени като пълно затваряне:", "If the reported crossings are confirmed:")} <b>${fmt(x.if_reports_confirmed.population_disconnected)}</b> ${tr("души отрязани,", "people cut off,")}
      <b>${fmt(x.if_reports_confirmed.population_losing_access)}</b> ${tr("губят 30-мин достъп до болница", "lose 30-min access")} <span class="label">Modelled</span></div>` : ""}
    <h3>${tr("Препоръчани действия (по правила F1–F7)", "Recommended Civil-Protection Response")}</h3>
    ${x.actions.length ? x.actions.map((a) => `<div class="act ${a.priority}"><b>${a.priority}</b> · ${esc(a.text)}</div>`).join("") : `<p class="muted">${tr("Няма активни потвърдени прекъсвания в момента.", "No immediate emergency action required: no active confirmed closures.")}</p>`}
    ${x.repair_priority.length > 1 ? `<h3>${tr("Приоритет по възстановен достъп", "Immediate Restoration Priority")}</h3><div class="table-wrap"><table><tr><th>${tr("Участък", "Crossing")}</th><th>${tr("Свързва отново", "Reconnects")}</th><th>${tr("Възстановява 30-мин достъп", "Restores access")}</th></tr>
      ${x.repair_priority.map((r) => `<tr><td>${esc(r.name)}</td><td>${fmt(r.reconnects_people)}</td><td>${fmt(r.restores_access_people)}</td></tr>`).join("")}</table></div>` : ""}`;
  bindScenarioControls();
  tick();
}

function renderIncidents() {
  if (!SNAP) return;
  const s = SNAP;
  const nIncEl = $("#nInc");
  if (nIncEl) nIncEl.textContent = s.incidents.length || "";
  const intro = `<div class="tab-intro">
    <b>${tr("Етикети за сигурност на данните: Потвърдено, Вероятно, Предполагаемо", "Data Confidence Labels: Confirmed, Reported/Probable, Suspected")}</b> —
    ${tr(
      "Пресичането на сателитна маска с пътната мрежа показва потенциално засегнати връзки (Предполагаемо/Вероятно). Пълно затваряне се маркира като Потвърдено само при официален запис от АПИ или проверка от терен.",
      "Intersecting a satellite mask with the road network flags potentially affected links (Suspected/Reported). Full closure becomes Confirmed only via official road-agency record or field verification."
    )}
  </div>`;
  const card = (i, closed) => `<div class="card"><div class="top"><b>${esc(i.name)}</b><span class="pill st-${i.status}">${i.status}</span></div>
    <span class="muted">${esc(i.crossing)} · opened ${local(i.opened_at)}${i.failed_at ? " · failed " + local(i.failed_at) : ""}${closed ? " · closed " + local(i.closed_at) : ""}</span>
    <div><b>${esc(i.rule)}</b></div>${(i.evidence || []).map(evHtml).join("")}${closed ? "" : opsButtons(i.crossing)}</div>`;
  $("#incidents").innerHTML = intro +
    (s.incidents.length ? s.incidents.map((i) => card(i, false)).join("") : `<p class="muted">${tr("Няма отворени инциденти в момента.", "No open road or bridge incidents at this moment.")}</p>`) +
    (s.recent_closed.length ? `<h3>${tr("Скоро приключени (14 дни)", "Recently resolved (14 days)")}</h3>` + s.recent_closed.map((i) => card(i, true)).join("") : "") +
    (isOpUnlocked() ? "" : `<p class="muted">${tr("За теренни екипи: натиснете <b>Операторски режим</b> (горе вдясно), за да потвърдите проходимост или въведете трафик.", "Field operators: click <b>Operator mode</b> (top right) to verify closures or enter traffic counts.")}</p>`);
}

function renderSources() {
  if (!SNAP) return;
  const color = { ok: "#22c55e", degraded: "#eab308", error: "#dc2626", pending: "#64748b", not_configured: "#475569" };
  const intro = `<div class="tab-intro">
    <b>${tr("Европейски космически данни (Copernicus / Galileo) и национални потоци", "European Space Data (Copernicus / Galileo) & National Feeds")}</b> —
    ${tr(
      "Времето за получаване на сателитно наблюдение от Copernicus EMS / GloFAS (минути до часове) се отчита отделно от времето за мрежово изчисление (милисекунди).",
      "Satellite acquisition latency from Copernicus EMS / GloFAS (minutes to hours) is reported separately from network recalculation time (milliseconds)."
    )}
  </div>`;
  $("#sources").innerHTML = intro + `<div class="table-wrap"><table><tr><th>${tr("Източник", "Official Source")}</th><th>${tr("Състояние", "Status")}</th><th>${tr("Последна проверка", "Last check")}</th><th>${tr("Сигнали", "Active signals")}</th></tr>
    ${SNAP.sources.map((h) => `<tr><td><b>${esc(h.source)}</b><br><span class="muted">${tr("на всеки", "every")} ${Math.round(h.interval_s / 60)} min</span></td>
    <td><span class="dot" style="background:${color[h.status] || "#64748b"}"></span>${esc(h.status.replace("_", " "))}${h.expired ? " · expired (F5)" : ""}</td>
    <td>${ago(h.last_ok)}</td><td>${h.signals} (${h.matched} on crossings)</td></tr>
    ${h.last_error ? `<tr><td colspan="4" class="muted">${esc(h.last_error)}</td></tr>` : ""}`).join("")}</table></div>
    <p class="muted op-only">System diagnostics (Operator mode): Database ${esc(SNAP.database.kind)} (${SNAP.database.ok ? "ok" : "in-memory fallback"}).
    Service started ${local(SNAP.started_at)} · Snapshot v${SNAP.version} · Archived raw feed payloads: <a href="/v1/raw" target="_blank" rel="noopener">/v1/raw</a>.</p>`;
}

function renderLog() {
  if (!SNAP) return;
  const intro = `<div class="tab-intro">
    <b>${tr("Одитен дневник на промените (Операторски инструмент)", "Crossing Status Audit Trail (Operator Tool)")}</b> —
    ${tr("Хронологичен запис на всяко преминаване между състояния по правила F1–F7 и операторски потвърждения.", "Chronological log of every automatic fusion rule transition (F1–F7) and operator override.")}
  </div>`;
  $("#log").innerHTML = intro + (SNAP.events.length ? `<div class="table-wrap"><table><tr><th>${tr("Време", "Time")}</th><th>${tr("Участък", "Crossing")}</th><th>${tr("Промяна и правило", "Transition & Rule")}</th><th>${tr("Източник", "Source")}</th></tr>
    ${SNAP.events.map((e) => `<tr><td>${local(e.at)}</td><td>${esc(e.note)}</td><td>${esc(e.from_status)} → <b>${esc(e.to_status)}</b><br><span class="muted">${esc(e.rule)}</span></td><td>${esc(e.by)}</td></tr>`).join("")}</table></div>`
    : `<p class="muted">${tr("Няма регистрирани промени в текущата сесия.", "No crossing status changes recorded in the current session.")}</p>`);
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
      <b>${tr("Обяснимост, правила срещу двойно броене и източници (Раздел 2.7 и 2.8)", "Explainability, Anti-Double-Counting Rules & Provenance (Sections 2.7 & 2.8)")}</b> —
      ${tr(
        "Транспортният разход на обход (C1), прекъснатият достъп до болница (C3) и затворените обекти (C4) се отчитат в отделни категории без припокриване и без произволни коефициенти.",
        "Detour transport delay (C1), hospital access cutoff (C3), and facility outages (C4) are accounted in separate non-overlapping categories with explicit provenance."
      )}
    </div>
    <div class="card">
      <b>${tr("Избери сценарий за пълна обосновка", "Select Scenario Briefing")}</b> <span class="label">Deterministic</span>
      <div class="ops">
        <button id="anTabS1">${tr("S1: Наводнение Царево (Септ. 2023)", "S1: Tsarevo Flood (Sept 2023)")}</button>
        <button id="anTabS2">${tr("S2: Пожар EMSR738 (Пътна карта)", "S2: Wildfire EMSR738 (Roadmap)")}</button>
        <button id="anTabLive">${tr("На живо", "Live Monitoring")}</button>
      </div>
      <div class="form-row op-only" style="margin-top:10px;padding-top:8px;border-top:1px solid var(--line)">
        <label>${tr("Операторски тест на единичен мост:", "Operator single-crossing what-if:")}
          <select id="anCustomCross">${opts}</select>
        </label>
        <button class="ghost" id="anCustomRun">${tr("Симулирай 24 ч затваряне", "Simulate 24 h closure")}</button>
      </div>
    </div>
    <div id="anOut">${SCEN_STATE.loading || SCEN_STATE.error || SCEN_STATE.cost ? costCardsHtml(SCEN_STATE.cost, SCEN_STATE.brief) : `<p class="muted">${tr("Изберете <b>S1: Наводнение Царево</b> горе, за да видите пълната обосновка, засегнатите населени места и таблицата с допускания.", "Select <b>S1: Tsarevo Flood</b> above to generate the full executive briefing, affected settlement breakdown, and assumption registry.")}</p>`}</div>`;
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

// ---------------------------------------------------------------- repair order (precomputed hybrid-F result, Gabrovo + live weight sliders w1, w2, w3)
let REPAIR = null, REPAIR_CACHE = null, repairLayer = null, nachLayer = null, repairAll = false, repairError = null, repairLoading = false;
const REPAIR_REGION = "gabrovo";
const DEPTH_COLORS = { shallow: "#93c5fd", moderate: "#3b82f6", deep: "#1e3a8a", unknown: "#60a5fa" };
const stepColor = (n) => (n <= 10 ? "#dc2626" : n <= 30 ? "#f97316" : "#eab308");

function clearRepair() {
  [repairLayer, nachLayer].forEach((l) => l && l.remove());
  repairLayer = nachLayer = null;
  if (REPAIR) { REPAIR = null; renderRepairTab(); }
}

function computeWeightedSequence() {
  if (!REPAIR) return { rows: [], wNorm: { b: 0.4, c: 0.4, a: 0.2 } };
  const sum = (WEIGHTS.b + WEIGHTS.c + WEIGHTS.a) || 1;
  const wb = WEIGHTS.b / sum, wc = WEIGHTS.c / sum, wa = WEIGHTS.a / sum;
  const unitMap = {};
  REPAIR.units.forEach((u) => { unitMap[u.id] = u; });

  const scored = REPAIR.sequence.map((r) => {
    const u = unitMap[r.unit] || {};
    const rawB = (r.gain_b ?? 0) / 0.4;
    const rawC = (r.gain_c ?? 0) / 0.4;
    const rawA = (r.gain_a ?? 0) / 0.2;
    const baseNum = (r.gain_b ?? 0) + (r.gain_c ?? 0) + (r.gain_a ?? 0);
    const effort = r.F > 0 && baseNum > 0 ? baseNum / r.F : (u.time_days || 1);
    const newF = (wb * rawB + wc * rawC + wa * rawA) / effort;
    const dur = u.time_days ?? Math.max(0.1, (r.end_day || 0) - (r.start_day || 0));
    return {
      ...r,
      orig_step: r.step,
      F: newF,
      dur,
      hosp_cut: (u.share_c || 0) > 0.005 || (r.gain_c || 0) > 0.002,
    };
  });

  scored.sort((x, y) => (y.F - x.F) || (x.orig_step - y.orig_step));
  let day = 0;
  scored.forEach((r, idx) => {
    r.step = idx + 1;
    r.start_day = Number(day.toFixed(1));
    day += r.dur;
    r.end_day = Number(day.toFixed(1));
    r.rank_delta = r.orig_step - r.step;
  });
  return { rows: scored, wNorm: { b: wb, c: wc, a: wa } };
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
    paintGalileoLayer();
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
  if (!REPAIR) return;
  [repairLayer, nachLayer].forEach((l) => l && l.remove());
  repairLayer = L.layerGroup().addTo(map);
  nachLayer = L.layerGroup();
  const hz = REPAIR.hazard;
  const { rows } = computeWeightedSequence();
  const stepByUnit = {};
  rows.forEach((r) => { stepByUnit[r.unit] = r.step; });

  L.geoJSON(hz.geometry, {
    style: (f) => ({ color: DEPTH_COLORS[f.properties.depth_class] || "#60a5fa", weight: 0, fillColor: DEPTH_COLORS[f.properties.depth_class] || "#60a5fa", fillOpacity: 0.35 }),
  }).bindTooltip(esc(hz.label || "Modelled flood scenario")).addTo(repairLayer);
  REPAIR.units.forEach((u) => {
    const st = stepByUnit[u.id] || u.greedy_step;
    L.polyline(u.shape, { color: stepColor(st), weight: 6, opacity: 0.9 })
      .bindTooltip(`#${st} ${esc(u.name)} · ${fmt(u.cost_eur)} EUR (assumed) · ${u.time_days} d`)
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
    ${tr("Дял в показателите:", "Standalone share:")} B (обходи) ${(u.share_b * 100).toFixed(1)} % · C (болница) ${(u.share_c * 100).toFixed(1)} % · A (NACH) ${(u.share_a * 100).toFixed(1)} %<br>
    ${tr("Ремонт", "Repair")} <span class="label">Assumed</span>: ${fmt(u.cost_eur)} EUR · ${u.time_days} ${tr("дни", "days")}<br>
    ${tr("Ранг при промяна на допусканията (Monte Carlo):", "Rank under assumption changes:")} P10 ${s.rank_p10} · P50 ${s.rank_p50} · P90 ${s.rank_p90} (top-10 in ${Math.round(s.prob_top10 * 100)} % of draws)`;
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
    <div class="muted">${tr("Оставаща вреда (1 = всички участъци затворени) за", "Remaining harm (1 = all sections closed) over")} ${fmt(maxDay)} ${tr("работни дни,", "working days,")} ${REPAIR.totals.crews} ${tr("екип(а)", "crew(s)")}</div>`;
}

function renderRepairTab() {
  const box = $("#repair");
  if (!box) return;
  const intro = `<div class="tab-intro">
    <b>${tr("Хибриден модел за приоритизиране (Доц. Пенчев & „Следващият час“): P_s = (w₁·ΔL + w₂·ΔA + w₃·NACH) / (C_s·T_s)", "Hybrid Restoration Priority (Assoc. Prof. Penchev & The Next Hour): P_s = (w₁·ΔL + w₂·ΔA + w₃·NACH) / (C_s·T_s)")}</b> —
    ${tr(
      "Комбинира пътните разходи за обходи (B), загубата на достъп до болница (C — твърдо ограничение) и пространствената свързаност Space Syntax NACH (A), разделени на ресурса за ремонт.",
      "Combines detour travel cost (B), hospital access loss (C — hard constraint), and Space Syntax NACH connectivity (A) divided by repair effort."
    )}
  </div>`;
  if (!REPAIR) {
    box.innerHTML = intro + slide4ComparisonHtml() + `<div class="card"><b>${tr("Пълен регионален модел с NACH · Габрово, Трявна, Дряново, Севлиево", "Full Regional NACH Priority Model · Gabrovo, Tryavna, Dryanovo, Sevlievo")}</b> <span class="label">Modelled</span>
      <p class="muted" style="margin:6px 0">${tr("Класира 187 наводнени пътни участъка (83.1 км) по полза на единица ресурс и позволява интерактивна промяна на теглата w₁, w₂, w₃ в реално време.", "Ranks 187 flood-damaged road sections (83.1 km) by benefit per unit effort and allows live interactive adjustment of weights w₁, w₂, w₃.")}</p>
      <div class="ops"><button id="repairLoad" class="primary-btn">${repairLoading ? tr("Зареждане…", "Loading…") : tr("Зареди сценарий Габрово (187 участъка + NACH)", "Load Gabrovo scenario (187 sections + NACH)")}</button></div>
      ${repairError ? `<p class="muted">Error: ${esc(repairError)}</p>` : ""}</div>`;
    $("#repairLoad")?.addEventListener("click", () => loadRepair(false));
    return;
  }
  const { rows: allWeighted, wNorm } = computeWeightedSequence();
  const t = REPAIR.totals, ex = REPAIR.exact_check, rows = repairAll ? allWeighted : allWeighted.slice(0, 15);
  const hz = REPAIR.hazard, shown = nachLayer && map.hasLayer(nachLayer);
  box.innerHTML = intro + `
    <div class="card"><b>${tr("Ред на възстановяване · Габрово", "Repair order ·")} ${esc(REPAIR.region)}</b> <span class="label">Modelled</span>
      <p class="muted" style="margin:6px 0"><b>${esc(hz.label)}</b> (${esc(hz.source || "")}). ${esc(hz.event_id)}.</p>
      <div class="weight-sliders">
        <b>${tr("Интерактивни тегла на приоритета (Анализ на чувствителността — Раздел 2.4):", "Interactive Priority Weights (Sensitivity Analysis — Section 2.4):")}</b>
        <div class="w-row">
          <label for="wSliderB">${tr("w₁ · Показател B (Обходи ΔL)", "w₁ · Indicator B (Detour ΔL)")}</label>
          <input id="wSliderB" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.b}">
          <span class="w-val">${(wNorm.b * 100).toFixed(0)}%</span>
        </div>
        <div class="w-row">
          <label for="wSliderC">${tr("w₂ · Показател C (Достъп до болница ΔA)", "w₂ · Indicator C (Hospital access ΔA)")}</label>
          <input id="wSliderC" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.c}">
          <span class="w-val">${(wNorm.c * 100).toFixed(0)}%</span>
        </div>
        <div class="w-row">
          <label for="wSliderA">${tr("w₃ · Показател A (Space Syntax NACH)", "w₃ · Indicator A (Space Syntax NACH)")}</label>
          <input id="wSliderA" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.a}">
          <span class="w-val">${(wNorm.a * 100).toFixed(0)}%</span>
        </div>
      </div>
      <div class="ops">
        <button id="wResetBtn" class="ghost">${tr("Базови тегла (40/40/20)", "Reset weights (40/40/20)")}</button>
        <button id="repairReload" class="ghost">${tr("Презареди", "Reload")}</button>
        <label style="display:flex;align-items:center;gap:4px;font-size:12px"><input type="checkbox" id="repairNach" ${shown ? "checked" : ""}> ${tr("Топ NACH сегменти", "NACH top segments")}</label>
      </div>
    </div>
    <div class="kpis">
      <div class="kpi"><b>${fmt(t.repair_sections)}</b><small>${tr("засегнати участъка", "damaged sections")} (${t.closed_km} km)</small></div>
      <div class="kpi"><b>${(t.cost_eur / 1e6).toFixed(1)} M€</b><small>${tr("разход за ремонт", "repair cost")} <span class="label">Assumed</span></small></div>
      <div class="kpi"><b>${fmt(t.finish_day)} d</b><small>${tr("пълен ремонт,", "all repaired,")} ${t.crews} ${tr("екип", "crew")} <span class="label">Assumed</span></small></div>
      <div class="kpi wide"><b>${fmt(t.people_without_life_critical_access_at_start)}</b><small>${tr("жители извън 30-мин достъп до болница в началото (Твърдо ограничение C)", "people outside 30-min hospital access at start (Hard constraint C)")} <span class="label">Modelled</span></small></div>
    </div>
    <div class="card">${repairCurveSvg(REPAIR.curve)}</div>
    <h3>${tr("Класация за възстановяване (кликнете ред за фокус върху картата)", "Repair sequence (click a row to focus on map)")}</h3>
    <div class="table-wrap">
      <table><tr><th>#</th><th>${tr("Участък и ограничение", "Section & constraint")}</th><th>F</th><th>${tr("Ремонт €", "Cost €")}</th><th>${tr("Дни", "Days")}</th></tr>
        ${rows.map((r) => {
          const deltaStr = r.rank_delta > 0 ? ` <span style="color:#22c55e;font-size:11px">↑+${r.rank_delta}</span>` : r.rank_delta < 0 ? ` <span style="color:#f97316;font-size:11px">↓${r.rank_delta}</span>` : "";
          const hospBadge = r.hosp_cut ? ` <span class="badge-hosp" title="${tr("Твърдо ограничение: прекъсва/забавя достъп до болница", "Hard constraint: impacts hospital access")}">🏥 ${tr("Болница", "Hospital")}</span>` : "";
          return `<tr style="cursor:pointer" onclick="repairFocus('${esc(r.unit)}')"><td><b>${r.step}</b>${deltaStr}</td><td>${esc(r.name)}${hospBadge}</td><td>${r.F.toFixed(3)}</td>
          <td>${fmt(r.cost_eur)}</td><td>${r.start_day}–${r.end_day}</td></tr>`;
        }).join("")}</table>
    </div>
    <div class="ops" style="margin-top:6px"><button id="repairMore" class="ghost">${repairAll ? tr("Покажи топ 15", "Show top 15") : `${tr("Покажи всички", "Show all")} ${REPAIR.sequence.length}`}</button></div>
    <p class="muted" style="margin-top:8px">F = (${wNorm.b.toFixed(2)}·B + ${wNorm.c.toFixed(2)}·C + ${wNorm.a.toFixed(2)}·A) / effort; ${tr("теглата, цените и времената са видими допускания.", "weights, costs and times are transparent team assumptions.")}
      ${ex ? `${tr("Алчен (greedy) спрямо пълен алгоритъм върху топ", "Greedy vs exhaustive order on top")} ${ex.units.length}: ${ex.greedy_gap_pct} % gap.` : ""}</p>
    <details><summary class="muted">${tr("Ограничения и честно обявени допускания", "Limitations")} (${REPAIR.limitations.length})</summary>
      <ul class="muted">${REPAIR.limitations.map((l) => `<li>${esc(l)}</li>`).join("")}</ul></details>`;

  const onWeightChange = () => {
    WEIGHTS.b = Number($("#wSliderB")?.value ?? 0.4);
    WEIGHTS.c = Number($("#wSliderC")?.value ?? 0.4);
    WEIGHTS.a = Number($("#wSliderA")?.value ?? 0.2);
    paintRepair();
    renderRepairTab();
  };
  $("#wSliderB")?.addEventListener("change", onWeightChange);
  $("#wSliderC")?.addEventListener("change", onWeightChange);
  $("#wSliderA")?.addEventListener("change", onWeightChange);
  $("#wResetBtn")?.addEventListener("click", () => {
    WEIGHTS = { b: 0.4, c: 0.4, a: 0.2 };
    paintRepair();
    renderRepairTab();
  });
  $("#repairReload")?.addEventListener("click", () => loadRepair(true));
  $("#repairMore")?.addEventListener("click", () => { repairAll = !repairAll; renderRepairTab(); });
  $("#repairNach")?.addEventListener("change", (e) => { e.target.checked ? nachLayer.addTo(map) : nachLayer.remove(); });
}

syncStaticChrome();
renderRepairTab();
loadNetwork("burgas_south", true).then(connect);
