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

let NET = null, SNAP = null, markers = {}, networkLayer = null, settlementLayer = null, scenarioLayer = null, s1VisualLayer = null, galileoLayer = null, lastMsg = 0;
const NET_CACHE = {};
const SCEN_CACHE = {};
let netReqSeq = 0, scenReqSeq = 0;
let ACTIVE_MODE = "live"; // "live" | "s1" | "s2" | "repair" | "custom"
let ACTIVE_REGION = "burgas_south";
let SHOW_GALILEO = true;
let SELECTED_OPT = 3; // 1 = First Road A, 2 = First Road B, 3 = Temporary bypass B + A
let WEIGHTS = { b: 0.4, c: 0.4, a: 0.2 };
let SCEN_STATE = {
  s1Region: "burgas_south_4x4_tracks",
  s1Hours: 48,
  s1Journeys: "2500",
  s1Season: 1.0,
  s2Season: 1.0,
  cost: null,
  brief: null,
  loading: false,
  error: null,
};

// Verified OSM/Dijkstra settlement metrics from burgas_south_rezovo & burgas_south_4x4_tracks
const S1_SETTLEMENTS = [
  { id: "ahtopol", bg: "Ахтопол", en: "Ahtopol", pop: 1419, lat: 42.09959, lon: 27.94341, base: 16.8, bypass: 35.1, dir: "right" },
  { id: "sinemorets", bg: "Синеморец", en: "Sinemorets", pop: 410, lat: 42.06105, lon: 27.97615, base: 22.9, bypass: 42.2, dir: "right" },
  { id: "varvara", bg: "Варвара", en: "Varvara", pop: 302, lat: 42.12065, lon: 27.90074, base: 10.5, bypass: 28.8, dir: "left" },
  { id: "brodilovo", bg: "Бродилово", en: "Brodilovo", pop: 284, lat: 42.08820, lon: 27.85703, base: 19.9, bypass: 30.2, dir: "left" },
  { id: "rezovo", bg: "Резово", en: "Rezovo", pop: 70, lat: 41.98556, lon: 28.02962, base: 37.2, bypass: 55.5, dir: "left" },
];

const S1_BRIDGES = {
  A: { id: "X027", lat: 42.22516, lon: 27.77685, bg: "Път А: II-99 Китен", en: "Road A: II-99 Kiten" },
  B: { id: "X045", lat: 42.15725, lon: 27.85759, bg: "Път Б: III-9901 Царево", en: "Road B: III-9901 Tsarevo" },
};

const S1_OPTIONS = [
  {
    opt: 0, selectable: false,
    name_bg: "0. Без действие (9 дни)", name_en: "0. No action (9 d)",
    cutoff_bg: "2,485", cutoff_en: "2,485",
    days: 9, days_bg: "9 дни", days_en: "9 d",
    detour: 63900, avoided_bg: "0", avoided_en: "0",
    cls: "cell-bad", barColor: "#dc2626", barPct: 100,
    verdict_bg: "⛔ Критично", verdict_en: "⛔ Critical",
  },
  {
    opt: 1, selectable: true,
    name_bg: "1. Първо А (3д) → Б (6д)", name_en: "1. First A (3d) → B (6d)",
    cutoff_bg: "2,485", cutoff_en: "2,485",
    days: 9, days_bg: "9 дни", days_en: "9 d",
    detour: 21300, avoided_bg: "0 (0%)", avoided_en: "0 (0%)",
    cls: "cell-bad", barColor: "#dc2626", barPct: 100,
    verdict_bg: "⚠️ 9д без болница", verdict_en: "⚠️ 9d cut off",
    banner_bg: "<b>Вариант 1 (Първо А):</b> Път А (Китен) се отваря на Ден 3 (зелено), но <b>Път Б остава затворен 9 дни</b> — 2 485 жители са отрязани от болница.",
    banner_en: "<b>Option 1 (First A):</b> Road A opens Day 3 (green), but <b>Road B stays cut 9 days</b> — 2,485 residents lose emergency access for 9 d.",
  },
  {
    opt: 2, selectable: true,
    name_bg: "2. Първо Б (6д) → А (3д)", name_en: "2. First B (6d) → A (3d)",
    cutoff_bg: "2,485", cutoff_en: "2,485",
    days: 6, days_bg: "6 дни", days_en: "6 d",
    detour: 63900, avoided_bg: "+178,920 (-33%)", avoided_en: "+178,920 (-33%)",
    cls: "cell-warn", barColor: "#f97316", barPct: 67,
    verdict_bg: "⚠️ 6д без болница", verdict_en: "⚠️ 6d cut off",
    banner_bg: "<b>Вариант 2 (Първо Б):</b> Спестява 3 дни изолация (-33%), но 2 485 души чакат <b>6 дни</b> за достъп до болница при постоянен обход по А.",
    banner_en: "<b>Option 2 (First B):</b> Cuts isolation by 3 days (-33%), yet 2,485 residents wait <b>6 days</b> for hospital access while A detours.",
  },
  {
    opt: 3, selectable: true,
    name_bg: "3. ★ Обход Б (1д) → А (3д)", name_en: "3. ★ Bypass B (1d) → A (3d)",
    cutoff_bg: "0 от Ден 1", cutoff_en: "0 from Day 1",
    days: 1, days_bg: "1 ден", days_en: "1 d",
    detour: 39448, avoided_bg: "+477,120 (-89%)", avoided_en: "+477,120 (-89%)",
    cls: "cell-good", barColor: "#22c55e", barPct: 11,
    verdict_bg: "✅ Оптимален", verdict_en: "✅ Best choice",
    banner_bg: "<b>Вариант 3 (★ Временен обход Б):</b> Всички 5 селища (<b>2 485 души</b>) получават достъп до болница още от <b>Ден 1</b> (-89% изолация) по обходния път.",
    banner_en: "<b>Option 3 (★ Temporary bypass B):</b> All 5 settlements (<b>2,485 people</b>) regain hospital access on <b>Day 1</b> (-89% isolation) via bypass.",
  },
];

const map = L.map("map", { zoomControl: true }).setView([42.3, 27.6], 10);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 18, attribution: "© OpenStreetMap contributors" }).addTo(map);
const legend = L.control({ position: "bottomleft" });
legend.onAdd = () => {
  const d = L.DomUtil.create("div", "legend");
  d.id = "mapLegendBox";
  return d;
};
legend.addTo(map);

// Inject map impact banner overlay cleanly into #map
const impactBanner = document.createElement("div");
impactBanner.id = "mapImpactBanner";
impactBanner.className = "map-impact-banner";
impactBanner.hidden = true;
document.getElementById("map").appendChild(impactBanner);

function updateMapBanner() {
  const showS1 = ACTIVE_MODE === "s1" || (ACTIVE_MODE === "live" && !SNAP?.counts?.confirmed);
  if (ACTIVE_MODE === "repair" || ACTIVE_MODE === "s2" || !showS1) {
    impactBanner.hidden = true;
    return;
  }
  const opt = S1_OPTIONS.find((o) => o.opt === SELECTED_OPT) || S1_OPTIONS[3];
  impactBanner.hidden = false;
  impactBanner.innerHTML = `<div class="map-impact-inner opt-${SELECTED_OPT}">${tr(opt.banner_bg, opt.banner_en)}</div>`;
}

function updateLegend() {
  const d = $("#mapLegendBox");
  if (!d) return;
  const stLabels = {
    normal: tr("нормално (normal)", "normal"),
    suspected: tr("предполагаемо (suspected)", "suspected"),
    reported: tr("вероятно (reported)", "reported"),
    confirmed: tr("потвърдено (confirmed)", "confirmed"),
  };
  d.innerHTML = Object.entries(COLORS).map(([k, c]) => `<span class="dot" style="background:${c}"></span>${stLabels[k]}`).join("<br>") +
    `<br><span class="dot" style="background:#3b82f6"></span>${tr("болница / Ниво 1 (OSM)", "hospital / Tier 1 (OSM)")}` +
    `<br><span class="dot" style="background:#06b6d4"></span>${tr("временен обход за Б (S1)", "interim bypass route (S1)")}` +
    `<br><span class="dot" style="background:#38bdf8;border:1px dashed #fff"></span>${tr("Galileo GNSS екип (симулиран)", "Galileo GNSS crew (simulated)")}`;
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
      `Помощен инструмент за възстановяване след наводнение (общини, ГД ПБЗН, АПИ и ЕС). Стойностите са етикетирани <i>Потвърдено</i>, <i>Моделирано</i> или <i>Предполагаемо</i>. © EU CEMS; © OSM (ODbL). <a href="/docs" target="_blank" rel="noopener">API</a>`,
      `Decision-support tool for post-flood restoration (municipalities, civil protection & EU). Figures labelled <i>Observed</i>, <i>Modelled</i> or <i>Assumed</i>. © EU CEMS; © OSM (ODbL). <a href="/docs" target="_blank" rel="noopener">API</a>`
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
  paintS1VisualImpact();
  paintGalileoLayer();
  updateMapBanner();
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
    if (activeTab === "log") activateTab("situation");
  }
}

function openOpModal() {
  const modal = $("#opModal"), input = $("#opKeyInput");
  if (!modal) return;
  if (input) input.value = key();
  modal.hidden = false;
  setTimeout(() => input?.focus(), 30);
}
function closeOpModal() { const modal = $("#opModal"); if (modal) modal.hidden = true; }

$("#keyBtn")?.addEventListener("click", openOpModal);
$("#opModalClose")?.addEventListener("click", closeOpModal);
$("#opModal")?.addEventListener("click", (e) => { if (e.target.id === "opModal") closeOpModal(); });
$("#opUnlockBtn")?.addEventListener("click", () => {
  const v = ($("#opKeyInput")?.value || "").trim();
  if (v) sessionStorage.setItem("opkey", v);
  sessionStorage.setItem("opmode", "1");
  closeOpModal(); syncOperatorUi(); render();
});
$("#opLockBtn")?.addEventListener("click", () => {
  sessionStorage.removeItem("opkey"); sessionStorage.removeItem("opmode");
  closeOpModal(); syncOperatorUi(); render();
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && $("#opModal") && !$("#opModal").hidden) closeOpModal();
});

async function act(crossing, action) {
  if (!key()) { openOpModal(); return; }
  const body = { crossing, action };
  if (action === "traffic") {
    const v = prompt(tr("Автомобили на ден през участъка:", "Vehicles per day on crossing:")); if (v === null) return;
    const o = prompt(tr("Средна заетост (1–5):", "Average occupancy (1–5):"), "1.5"); if (o === null) return;
    const h = prompt(tr("Часове на затваряне (по избор):", "Expected closure hours (optional):"), "");
    Object.assign(body, { vehicles_per_day: v, occupancy: o, expected_hours: h || null });
  } else {
    const note = prompt(tr(`Бележка за "${action}" (по избор):`, `Note for "${action}" (optional):`), ""); if (note === null) return;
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

// ---------------------------------------------------------------- simulated Galileo GNSS crew traces
const GALILEO_TRACES = {
  burgas: [
    {
      id: "GAL-CREW-1",
      name_bg: "Ремонтен екип 1 (Временен мост — Път Б: Царево–Ахтопол)",
      name_en: "Repair Crew 1 (Temporary Bypass — Road B: Tsarevo–Ahtopol)",
      role_bg: "Навигация и теренно потвърждение на проходимост (X045)",
      role_en: "Navigation & field passability confirmation (X045)",
      pos: [42.1575, 27.8568],
      track: [[42.1715, 27.8510], [42.1652, 27.8535], [42.1605, 27.8555], [42.1575, 27.8568]],
    },
    {
      id: "GAL-PATROL-2",
      name_bg: "Инженерен патрул 2 — Път А: II-99 Мост Китен",
      name_en: "Engineering Patrol 2 — Road A: II-99 Kiten Bridge",
      role_bg: "Теренна проверка на обхода и >12 т ограничение (X027)",
      role_en: "Field check of detour & >12 t restriction (X027)",
      pos: [42.2253, 27.7771],
      track: [[42.2380, 27.7710], [42.2320, 27.7745], [42.2253, 27.7771]],
    },
  ],
  gabrovo: [
    {
      id: "GAL-GB-1",
      name_bg: "Ремонтен екип 1 — Път 403 край Кормянско (#1 по F)",
      name_en: "Repair Crew 1 — Road 403 near Kormiansko (#1 by F)",
      role_bg: "Възстановяване на достъпа към МБАЛ Габрово / Севлиево",
      role_en: "Restoring hospital link toward Gabrovo / Sevlievo",
      pos: [43.0391, 25.0652],
      track: [[43.0250, 25.0850], [43.0320, 25.0740], [43.0391, 25.0652]],
    },
  ],
};

function paintGalileoLayer() {
  if (galileoLayer) { galileoLayer.remove(); galileoLayer = null; }
  if (!SHOW_GALILEO) return;
  galileoLayer = L.layerGroup().addTo(map);
  const list = ACTIVE_REGION === "gabrovo" ? GALILEO_TRACES.gabrovo : GALILEO_TRACES.burgas;
  list.forEach((g) => {
    const title = tr(g.name_bg, g.name_en), role = tr(g.role_bg, g.role_en);
    const simBadge = tr("СИМУЛИРАНА GALILEO GNSS СЛЕДА", "SIMULATED GALILEO GNSS TRACE");
    L.polyline(g.track, { color: "#38bdf8", weight: 3, dashArray: "5 6", opacity: 0.9 })
      .bindTooltip(`🛰️ ${esc(title)}`).addTo(galileoLayer);
    L.circleMarker(g.pos, { radius: 7, color: "#0284c7", fillColor: "#38bdf8", fillOpacity: 0.95, weight: 2 })
      .bindPopup(`<span class="badge-galileo">🛰️ ${esc(simBadge)}</span><br><b>${esc(title)}</b><br><span class="muted">${esc(g.id)} · ${esc(role)}</span>`)
      .addTo(galileoLayer);
  });
}

// ---------------------------------------------------------------- S1 Visual Map Demonstration per Option (1, 2, 3)
function paintS1VisualImpact() {
  if (s1VisualLayer) { s1VisualLayer.remove(); s1VisualLayer = null; }
  const show = ACTIVE_MODE === "s1" || ACTIVE_MODE === "live";
  updateMapBanner();
  if (!show || ACTIVE_REGION === "gabrovo" || ACTIVE_REGION === "emsr738") return;

  s1VisualLayer = L.layerGroup().addTo(map);
  const bA = S1_BRIDGES.A, bB = S1_BRIDGES.B;

  const optVisuals = {
    1: {
      colA: "#22c55e", labelA_bg: "✅ Път А (Ден 3 отворен)", labelA_en: "✅ Road A (Opens Day 3)",
      colB: "#dc2626", labelB_bg: "⛔ Път Б (Затворен 9д)", labelB_en: "⛔ Road B (Cut 9d)",
      vColor: "#dc2626", tipCls: "is-bad",
      vBadge: (p) => tr(`⛔ ${fmt(p.pop)} души · 9д без болница`, `⛔ ${fmt(p.pop)} pop · 9d cut off`),
    },
    2: {
      colA: "#f97316", labelA_bg: "⚠️ Път А (Обход 9д)", labelA_en: "⚠️ Road A (Detour 9d)",
      colB: "#f97316", labelB_bg: "🔧 Път Б (Ремонт 6д)", labelB_en: "🔧 Road B (Repair 6d)",
      vColor: "#f97316", tipCls: "is-warn",
      vBadge: (p) => tr(`⚠️ ${fmt(p.pop)} души · 6д без болница`, `⚠️ ${fmt(p.pop)} pop · 6d cut off`),
    },
    3: {
      colA: "#22c55e", labelA_bg: "✅ Път А (Ден 4 отворен)", labelA_en: "✅ Road A (Opens Day 4)",
      colB: "#06b6d4", labelB_bg: "✅ Обход Б от Ден 1", labelB_en: "✅ Bypass B Day 1",
      vColor: "#22c55e", tipCls: "is-good",
      vBadge: (p) => tr(`✅ ${fmt(p.pop)} души · Ден 1 (${p.bypass} мин)`, `✅ ${fmt(p.pop)} pop · Day 1 (${p.bypass} min)`),
    },
  };
  const cfg = optVisuals[SELECTED_OPT] || optVisuals[3];

  [
    { b: bA, color: cfg.colA, label: tr(cfg.labelA_bg, cfg.labelA_en), dir: "right" },
    { b: bB, color: cfg.colB, label: tr(cfg.labelB_bg, cfg.labelB_en), dir: "right" },
  ].forEach((item) => {
    L.circleMarker([item.b.lat, item.b.lon], {
      radius: 11, color: "#0f172a", fillColor: item.color, fillOpacity: 0.95, weight: 2,
    }).bindTooltip(esc(item.label), {
      permanent: true, direction: item.dir, offset: [8, 0],
      className: `village-tip ${item.color === "#dc2626" ? "is-bad" : item.color === "#f97316" ? "is-warn" : "is-good"}`,
    }).addTo(s1VisualLayer);
  });

  S1_SETTLEMENTS.forEach((p) => {
    const name = tr(p.bg, p.en);
    const label = `${name}: ${cfg.vBadge(p)}`;
    L.circleMarker([p.lat, p.lon], {
      radius: 9, color: cfg.vColor, fillColor: cfg.vColor, fillOpacity: 0.3, weight: 3,
    }).bindTooltip(esc(label), {
      permanent: true, direction: p.dir, offset: p.dir === "left" ? [-8, 0] : [8, 0],
      className: `village-tip ${cfg.tipCls}`,
    }).addTo(s1VisualLayer);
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
  paintS1VisualImpact();
  paintGalileoLayer();
}

function paintMarkers() {
  if (!NET) return;
  const st = (ACTIVE_REGION.startsWith("burgas_south") && SNAP && SNAP.crossings) || {};
  NET.crossings.forEach((c) => {
    const s = (st[c.id] || {}).status || "normal";
    markers[c.id].setStyle({ fillColor: COLORS[s], radius: s === "normal" ? 5 : s === "confirmed" ? 10 : 7 });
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
  if (ACTIVE_MODE === "live" || !SCEN_STATE.cost || !SCEN_STATE.cost.map_overlay) {
    paintS1VisualImpact();
    return;
  }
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

  if (ov.interim_route && ov.interim_route.coords && ov.interim_route.coords.length >= 2) {
    const is4x4 = ov.interim_route.passability === "4x4_tracks_only";
    const rline = L.polyline(ov.interim_route.coords, {
      color: SELECTED_OPT === 3 && is4x4 ? "#22c55e" : (is4x4 ? "#06b6d4" : "#22c55e"),
      weight: SELECTED_OPT === 3 ? 5 : 4,
      dashArray: is4x4 ? "8 5" : null,
      opacity: 0.95,
    }).bindTooltip(esc(ov.interim_route.label)).addTo(scenarioLayer);
    bounds.push(rline.getBounds());
  }

  (ov.closed_facilities || []).forEach((f) => {
    const m = L.circleMarker([f.lat, f.lon], {
      radius: 8, color: "#581c87", fillColor: "#a855f7", fillOpacity: 0.95, weight: 2,
    }).bindTooltip(`CLOSED FACILITY (C4): ${esc(f.name)} (${esc(f.kind)})`).addTo(scenarioLayer);
    bounds.push(m.getLatLng());
  });

  if (bounds.length) {
    const grp = L.featureGroup(scenarioLayer.getLayers());
    if (grp.getBounds().isValid()) map.fitBounds(grp.getBounds().pad(0.28));
  }
  paintS1VisualImpact();
}

async function openCrossing(id) {
  const c = NET.crossings.find((x) => x.id === id);
  const inc = SNAP && SNAP.incidents.find((i) => i.crossing === id);
  const status = inc ? inc.status : "normal";
  const html = `<b>${esc(c.name)}</b> <span class="pill st-${status}">${status}</span><br>
    <span class="muted">${esc(c.id)} · road ${esc(c.road || "–")} · rank ${c.rank}/${NET.crossings.length}</span><br>
    ${tr("При самостоятелно затваряне", "If closed alone")} <span class="label">Modelled</span>: ${fmt(c.population_disconnected)} ${tr("души изолирани", "people cut off")}, ${fmt(c.population_losing_access)} ${tr("губят 30-мин достъп", "lose 30-min access")}.
    ${inc ? `<div style="margin-top:6px"><b>${esc(inc.rule)}</b>${inc.evidence.map(evHtml).join("")}</div>` : ""}
    <div class="ops">
      <button onclick="whatIf('${id}')">${tr("Симулация: 24 ч", "What-if: 24 h")}</button>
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
  box.innerHTML = `<div class="ev">${tr("Обход", "Detour")} ${d == null ? tr("няма алтернативен път", "none: no alternative road") : d + " min"} · ${m.settlements_affected} ${tr("населени места", "settlements")} ·
    ${fmt(m.population_disconnected)} ${tr("изолирани", "cut off")} <span class="label">Modelled</span></div>`;
};
window.showCap = async (id) => {
  const box = document.getElementById("wi-" + id);
  if (!box) return;
  box.textContent = "Galileo EWSS CAP 1.2…";
  const r = await (await fetch(`/v1/galileo/cap/${encodeURIComponent(id)}`)).json();
  box.innerHTML = `<div class="ev"><span class="badge-galileo">🛰️ Galileo EWSS CAP 1.2 (${esc(r.status)})</span><pre class="cap">${esc(r.cap_xml)}</pre></div>`;
};

// ---------------------------------------------------------------- Spreadsheet Summary & Settlement Impact (Slide 4)
window.downloadComparisonCsv = () => {
  const bom = "\uFEFF";
  const rows = [
    ["Table 1: Restoration Option Summary (1 Repair Crew, 9-day Horizon)"],
    ["Option", "People Cut Off From Hospital", "Days Without Hospital Access", "Detour Delay C1 (person-h)", "Avoided Hospital Isolation (person-h)", "Verdict"],
    ...S1_OPTIONS.map((o) => [
      tr(o.name_bg, o.name_en),
      tr(o.cutoff_bg, o.cutoff_en),
      tr(o.days_bg, o.days_en),
      String(o.detour),
      tr(o.avoided_bg, o.avoided_en),
      tr(o.verdict_bg, o.verdict_en),
    ]),
    [],
    [`Table 2: Impact by Settlement Under Option ${SELECTED_OPT} (Total 2,485 residents)`],
    ["Settlement", "Population", "Normal Hospital Time (min)", `Status Under Option ${SELECTED_OPT}`, "Hospital Time Under Option (min)"],
    ...S1_SETTLEMENTS.map((p) => {
      const timeStr = SELECTED_OPT === 3 ? `${p.bypass} min (+${(p.bypass - p.base).toFixed(1)} min)` : "Cut off (standard roads)";
      const stStr = SELECTED_OPT === 1 ? "Isolated 9 days" : SELECTED_OPT === 2 ? "Isolated 6 days" : "Hospital access restored Day 1";
      return [tr(p.bg, p.en), String(p.pop), String(p.base), stStr, timeStr];
    }),
  ];
  const csv = bom + rows.map((r) => r.map((c) => `"${String(c ?? "").replace(/"/g, '""')}"`).join(",")).join("\r\n");
  const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "resilience-watch-options-s1.csv";
  document.body.appendChild(a);
  a.click();
  a.remove();
};

window.focusSettlement = (lat, lon) => {
  map.setView([lat, lon], 13);
};

function slide4SpreadsheetHtml() {
  const sRowStatus = (p) => {
    if (SELECTED_OPT === 1) return `<span class="cell-bad">⛔ ${tr("Отрязано 9 дни", "Cut off 9 d")}</span>`;
    if (SELECTED_OPT === 2) return `<span class="cell-warn">⚠️ ${tr("Отрязано 6 дни", "Cut off 6 d")}</span>`;
    return `<span class="cell-good">✅ ${p.bypass} ${tr("мин (Ден 1)", "min (Day 1)")}</span>`;
  };
  const optTitle = SELECTED_OPT === 1 ? tr("Вариант 1 (Първо А)", "Option 1 (First A)")
    : SELECTED_OPT === 2 ? tr("Вариант 2 (Първо Б)", "Option 2 (First B)")
    : tr("Вариант 3 (★ Обход Б от Ден 1)", "Option 3 (★ Bypass B Day 1)");

  return `
    <div class="card">
      <div class="top">
        <b>${tr("Сравнение на вариантите (1 екип · 2 прекъснати пътя А и Б)", "Option Comparison Spreadsheet (1 Crew · Cut Roads A & B)")}</b>
        <button class="ghost" onclick="downloadComparisonCsv()" title="${tr("Изтегли таблицата за Excel", "Export spreadsheet as CSV")}">📥 CSV</button>
      </div>
      <div class="opt-pills">
        <button class="${SELECTED_OPT === 1 ? "active" : ""}" onclick="focusSlide4Option(1)">${tr("1. Първо Път А", "1. First Road A")}</button>
        <button class="${SELECTED_OPT === 2 ? "active" : ""}" onclick="focusSlide4Option(2)">${tr("2. Първо Път Б", "2. First Road B")}</button>
        <button class="best-btn ${SELECTED_OPT === 3 ? "active" : ""}" onclick="focusSlide4Option(3)">${tr("3. ★ Обход Б + А", "3. ★ Bypass B + A")}</button>
      </div>
      <div class="table-wrap">
        <table class="sheet-table">
          <thead>
            <tr>
              <th>${tr("Вариант", "Option")}</th>
              <th class="num">${tr("Без болница", "Hospital Cut")}</th>
              <th class="num">${tr("Обходи C1", "Detour C1")}</th>
              <th class="num">${tr("Спестено (C3)", "Avoided (C3)")}</th>
              <th>${tr("Оценка", "Verdict")}</th>
            </tr>
          </thead>
          <tbody>
            ${S1_OPTIONS.map((o) => `
              <tr class="${o.selectable ? "opt-row" : ""} ${o.opt === SELECTED_OPT ? "active-row" : ""}" ${o.selectable ? `onclick="focusSlide4Option(${o.opt})"` : ""}>
                <td><b>${esc(tr(o.name_bg, o.name_en))}</b></td>
                <td class="num ${o.cls}">
                  ${esc(tr(o.days_bg, o.days_en))}
                  <div class="bar-track"><div class="bar-fill" style="width:${o.barPct}%;background:${o.barColor}"></div></div>
                </td>
                <td class="num">${fmt(o.detour)}</td>
                <td class="num ${o.cls}">${esc(tr(o.avoided_bg, o.avoided_en))}</td>
                <td class="${o.cls}">${esc(tr(o.verdict_bg, o.verdict_en))}</td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
      <div class="muted" style="font-size:11.5px;margin-top:4px">
        <b>⏱️ ${tr("Цена на забавянето:", "Cost of delay:")}</b>
        ${tr("всеки +24 ч затворен Път Б = +7 100 ч.ч. обходи и +59 640 ч.ч. без болница (2 485 души).", "each +24 h closed Road B adds +7,100 detour p-h and +59,640 p-h without hospital (2,485 people).")}
      </div>
    </div>

    <div class="card">
      <div class="top">
        <b>${tr("Ефект върху хората по селища —", "People Affected by Settlement —")} ${optTitle}</b>
        <span class="label">2,485 ${tr("души", "residents")}</span>
      </div>
      <div class="table-wrap" style="margin-top:6px">
        <table class="sheet-table">
          <thead>
            <tr>
              <th>${tr("Населено място", "Settlement")}</th>
              <th class="num">${tr("Жители", "Pop.")}</th>
              <th class="num">${tr("Норма", "Normal")}</th>
              <th>${tr("Ефект (кликни за карта)", "Effect (click to focus)")}</th>
            </tr>
          </thead>
          <tbody>
            ${S1_SETTLEMENTS.map((p) => `
              <tr class="opt-row" onclick="focusSettlement(${p.lat}, ${p.lon})">
                <td><b>${esc(tr(p.bg, p.en))}</b></td>
                <td class="num">${fmt(p.pop)}</td>
                <td class="num">${p.base} ${tr("мин", "min")}</td>
                <td>${sRowStatus(p)}</td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>`;
}

window.focusSlide4Option = (optNum) => {
  SELECTED_OPT = optNum;
  const desiredRegion = optNum === 3 ? "burgas_south_4x4_tracks" : "burgas_south_rezovo";
  if (ACTIVE_MODE !== "s1" || SCEN_STATE.s1Region !== desiredRegion) {
    ACTIVE_MODE = "s1";
    SCEN_STATE.s1Region = desiredRegion;
    runSelectedScenario();
    return;
  }
  paintS1VisualImpact();
  renderSituation();
};

// ---------------------------------------------------------------- scenario runner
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
    else { paintMarkers(); paintS1VisualImpact(); paintGalileoLayer(); }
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
    if (ACTIVE_REGION !== targetRegion) await loadNetwork(targetRegion, true);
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
    if (!costRes.ok || !briefRes.ok) throw new Error(`HTTP ${costRes.status} / ${briefRes.status}`);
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
    <p class="lead-line">${tr(
      "Кликнете Вариант 1, 2 или 3 в таблицата — картата веднага показва ефекта върху 2 485 жители.",
      "Click Option 1, 2 or 3 below — the map immediately shows how the choice affects 2,485 residents."
    )}</p>
    <div class="card">
      <div class="seg">
        <button id="modeLive" class="${ACTIVE_MODE === "live" ? "active" : ""}">${tr("На живо (АПИ)", "Live feeds")}</button>
        <button id="modeS1" class="${ACTIVE_MODE === "s1" ? "active" : ""}">${tr("S1: Царево (А и Б)", "S1: Tsarevo (A vs B)")}</button>
        <button id="modeGabrovo" class="${ACTIVE_MODE === "repair" ? "active" : ""}">${tr("Габрово: NACH", "Gabrovo: NACH")}</button>
        <button id="modeS2" class="${ACTIVE_MODE === "s2" ? "active" : ""}">${tr("S2: Пожар", "S2: Fire")}<span class="badge-roadmap">${tr("Roadmap", "Roadmap")}</span></button>
      </div>
      <details class="drawer">
        <summary>⚙️ ${tr("Параметри на сценария и Galileo GNSS следи", "Scenario parameters & Galileo GNSS traces")} <span>▾</span></summary>
        <div class="form-row">
          <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
            <input type="checkbox" id="toggleGalileo" ${SHOW_GALILEO ? "checked" : ""}>
            <span>🛰️ ${tr("Симулирани Galileo GNSS позиции на ремонтните екипи", "Simulated Galileo GNSS repair-crew traces")}</span>
          </label>
        </div>
        ${ACTIVE_MODE === "s1" ? `
          <div class="form-row">
            <label>${tr("Проходимост", "Road passability")}
              <select id="s1Bound">
                <option value="burgas_south_rezovo" ${SCEN_STATE.s1Region === "burgas_south_rezovo" ? "selected" : ""}>${tr("Стандартни автомобили (Ахтопол–Резово изолирани)", "Standard vehicles (incl. Rezovo)")}</option>
                <option value="burgas_south_4x4_tracks" ${SCEN_STATE.s1Region === "burgas_south_4x4_tracks" ? "selected" : ""}>${tr("Временен обход 4x4 / понтон (@ 10 км/ч)", "Interim 4x4 bypass tracks (@ 10 km/h)")}</option>
                <option value="burgas_south_all_roads" ${SCEN_STATE.s1Region === "burgas_south_all_roads" ? "selected" : ""}>${tr("Всички проходими улици", "All drivable roads")}</option>
              </select>
            </label>
          </div>
          <div class="form-row">
            <label>${tr("Продължителност", "Duration")}
              <select id="s1Dur">
                <option value="48" ${SCEN_STATE.s1Hours === 48 ? "selected" : ""}>48 ч (2 дни)</option>
                <option value="528" ${SCEN_STATE.s1Hours === 528 ? "selected" : ""}>528 ч (22 дни)</option>
              </select>
            </label>
            <label>${tr("Трафик", "Traffic")}
              <select id="s1Traff">
                <option value="1000" ${SCEN_STATE.s1Journeys === "1000" ? "selected" : ""}>1,000 ${tr("авт./д", "veh/d")}</option>
                <option value="2500" ${SCEN_STATE.s1Journeys === "2500" ? "selected" : ""}>2,500 ${tr("авт./д", "veh/d")}</option>
                <option value="5000" ${SCEN_STATE.s1Journeys === "5000" ? "selected" : ""}>5,000 ${tr("авт./д", "veh/d")}</option>
                <option value="unknown" ${SCEN_STATE.s1Journeys === "unknown" ? "selected" : ""}>${tr("Неизвестен", "Unknown")}</option>
              </select>
            </label>
            <label>${tr("Сезон ×", "Season ×")} <input id="s1Season" type="number" min="1" max="5" step="0.5" value="${SCEN_STATE.s1Season}" style="width:54px"></label>
          </div>` : ""}
        ${ACTIVE_MODE === "s2" ? `
          <div class="form-row">
            <label>${tr("Сезон ×", "Season ×")} <input id="s2Season" type="number" min="1" max="5" step="0.5" value="${SCEN_STATE.s2Season}" style="width:54px"></label>
            <button class="ghost" id="s2Rerun">${tr("Обнови", "Update")}</button>
          </div>` : ""}
      </details>
    </div>`;
}

function bindScenarioControls() {
  $("#modeLive")?.addEventListener("click", () => selectMode("live"));
  $("#modeS1")?.addEventListener("click", () => selectMode("s1"));
  $("#modeGabrovo")?.addEventListener("click", () => selectMode("repair_jump"));
  $("#modeS2")?.addEventListener("click", () => selectMode("s2"));
  $("#toggleGalileo")?.addEventListener("change", (e) => { SHOW_GALILEO = e.target.checked; paintGalileoLayer(); });
  $("#s1Bound")?.addEventListener("change", (e) => { SCEN_STATE.s1Region = e.target.value; SELECTED_OPT = e.target.value === "burgas_south_4x4_tracks" ? 3 : 1; runSelectedScenario(); });
  $("#s1Dur")?.addEventListener("change", (e) => { SCEN_STATE.s1Hours = Number(e.target.value); runSelectedScenario(); });
  $("#s1Traff")?.addEventListener("change", (e) => { SCEN_STATE.s1Journeys = e.target.value; runSelectedScenario(); });
  $("#s1Season")?.addEventListener("change", (e) => { SCEN_STATE.s1Season = Number(e.target.value || 1); runSelectedScenario(); });
  $("#s2Rerun")?.addEventListener("click", () => { SCEN_STATE.s2Season = Number($("#s2Season").value || 1); runSelectedScenario(); });
}

function costCardsHtml(cost, brief, compact = true) {
  if (SCEN_STATE.loading) return `<div class="card muted">${tr("Изчисляване на сценария…", "Computing scenario…")}</div>`;
  if (SCEN_STATE.error) return `<div class="card">Error: ${esc(SCEN_STATE.error)}</div>`;
  if (!cost || !brief) return "";
  const comp = cost.components;
  const c1 = comp.C1_detour_delay, c2 = comp.C2_access_loss, c3 = comp.C3_isolation, c4 = comp.C4_service_outage, c5 = comp.C5_displacement;
  const tiers = Object.values(c2.tiers || {});
  const ov = cost.map_overlay || {};
  const assumpRows = (cost.assumptions && cost.assumptions.report) || [];

  const kpiStrip = `
    <div class="kpis">
      <div class="kpi"><b>${c1.person_hours == null ? "Unknown" : fmt(c1.person_hours)}</b><small>${tr("C1 Обходи (ч.ч.)", "C1 Detour (p-h)")}</small></div>
      <div class="kpi"><b>${fmt(c3.people_isolated)}</b><small>${tr("Изолирани в модела", "Isolated in bound")}</small></div>
      <div class="kpi"><b>${fmt(cost.closed_edge_count)}</b><small>${tr("Затворени ребра", "Closed edges")}</small></div>
    </div>`;

  const detailBlocks = `
    <div class="kpis">
      <div class="kpi wide">
        <b>${c1.person_hours == null ? "Unknown" : `${fmt(c1.person_hours)} (P50 ${fmt(c1.p50)})`}</b>
        <small>${tr("Показател B / C1 · Диапазон P10–P90:", "Indicator B / C1 · P10–P90:")} ${fmt(c1.p10)}–${fmt(c1.p90)} <span class="label">${esc(c1.label)}</span></small>
      </div>
      <div class="kpi wide">
        <b>${c3.person_hours == null ? "Unknown" : `${fmt(c3.person_hours)} (P50 ${fmt(c3.p50)})`}</b>
        <small>${tr("Показател C / C3 · Изолация:", "Indicator C / C3 · Isolation:")} ${fmt(c3.people_isolated)} (${esc(c3.disconnected_settlements.join(", "))}) · P10–P90: ${fmt(c3.p10)}–${fmt(c3.p90)}</small>
      </div>
      ${c4.facilities_closed ? `<div class="kpi wide"><b>${fmt(c4.service_hours)}</b><small>C4 · ${fmt(c4.facilities_closed)} ${tr("обекта", "facilities")}</small></div>` : ""}
      <div class="kpi"><b>${fmt(c2.life_critical_people)}</b><small>C2 T1 (&gt;30m)</small></div>
      <div class="kpi"><b>${fmt(c5.population_displaced)}</b><small>C5 Footprint</small></div>
      <div class="kpi"><b>${fmt(cost.closed_edge_count)}</b><small>Closed edges</small></div>
    </div>
    ${ov.interim_route ? `<div class="card"><b>${tr("Обходен маршрут:", "Interim route:")}</b> ${esc(ov.interim_route.label)}</div>` : ""}
    <div class="card">
      <b>${tr("Обяснима обосновка", "Deterministic Briefing")}</b>
      <span class="pill st-${brief.confidence === "high" ? "reopened" : brief.confidence === "medium" ? "suspected" : "reported"}">${esc(brief.confidence)}</span>
      <p style="margin:6px 0">${esc(brief.narrative)}</p>
      ${(brief.priority_actions || []).map((a) => `<div class="act high"><b>${esc(a.action)}</b><br><span class="muted">${esc(a.reason)} · ${esc((a.evidence_ids || []).join(", "))}</span></div>`).join("")}
    </div>
    <div class="table-wrap">
      <table><tr><th>${tr("Ниво", "Tier")}</th><th>${tr("Праг", "Threshold")}</th><th>${tr("Над прага", "Lose access")}</th><th>${tr("Изолирани", "Isolated")}</th></tr>
        ${tiers.map((t) => `<tr><td>${esc(t.label)}</td><td>${t.threshold_min} min</td><td>${t.people_losing_access == null ? "unknown" : fmt(t.people_losing_access)}</td><td>${t.people_isolated == null ? "unknown" : fmt(t.people_isolated)}</td></tr>`).join("")}
      </table>
    </div>
    <div class="assump-list">
      <table><tr><th>${tr("Параметър", "Parameter")}</th><th>${tr("Стойност", "Value")}</th><th>${tr("Източник", "Source")}</th></tr>
        ${assumpRows.map((a) => `<tr><td><code>${esc(a.name)}</code></td><td>${esc(typeof a.value === "object" ? JSON.stringify(a.value) : a.value)} ${esc(a.unit || "")}</td><td class="muted">${esc(a.owner)}</td></tr>`).join("")}
      </table>
    </div>`;

  if (compact && ACTIVE_MODE === "s1") {
    return `${slide4SpreadsheetHtml()}
      <details class="drawer">
        <summary>📋 ${tr("Детайли на модела, нива C1–C5 и допускания", "Detailed metrics (C1–C5), tiers & assumptions")} <span>▾</span></summary>
        ${kpiStrip}${detailBlocks}
      </details>`;
  }
  return `${detailBlocks}<p class="muted" style="margin-top:8px">${(cost.attribution || []).map(esc).join(" · ")}</p>`;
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
    $("#situation").innerHTML = scenarioBarHtml() + costCardsHtml(SCEN_STATE.cost, SCEN_STATE.brief, true);
    bindScenarioControls();
    return;
  }
  if (!SNAP) {
    $("#situation").innerHTML = scenarioBarHtml() + `<p class="muted">${tr("Свързване с потока от данни на живо…", "Connecting to live situation…")}</p>`;
    bindScenarioControls();
    return;
  }
  const s = SNAP, x = s.situation, c = s.counts, m = x.impact ? x.impact.modelled : null;
  $("#situation").innerHTML = scenarioBarHtml() + `
    <div class="kpis">
      <div class="kpi"><b style="color:${COLORS.confirmed}">${c.confirmed}</b><small>${tr("потвърдени", "confirmed")}</small></div>
      <div class="kpi"><b style="color:${COLORS.reported}">${c.reported}</b><small>${tr("вероятни", "reported")}</small></div>
      <div class="kpi"><b style="color:${COLORS.suspected}">${c.suspected}</b><small>${tr("предполагаеми", "suspected")}</small></div>
    </div>
    ${slide4SpreadsheetHtml()}
    <details class="drawer">
      <summary>📊 ${tr("Текущи живи часовници и списък с действия", "Live clocks & action checklist")} <span>▾</span></summary>
      <div class="kpis" style="margin-top:6px">
        <div class="kpi wide"><b>${m ? fmt(m.population_disconnected) : 0}</b><small>${tr("жители без болница в момента (на живо)", "cut off in live feeds now")}</small></div>
        <div class="kpi wide"><b id="isoClock">${x.isolation ? fmt(x.isolation.person_hours) : 0}</b><small>${tr("човекочаса изолация на живо", "live isolation person-hours")}</small></div>
        <div class="kpi wide"><b id="detourClock">–</b><small>${tr("човекочаса обходи на живо", "live detour person-hours")}</small></div>
      </div>
      ${x.actions.length ? x.actions.map((a) => `<div class="act ${a.priority}"><b>${a.priority}</b> · ${esc(a.text)}</div>`).join("") : `<p class="muted">${tr("Няма активни потвърдени прекъсвания в емисиите на живо.", "No active confirmed closures in live feeds.")}</p>`}
    </details>`;
  bindScenarioControls();
  tick();
}

function renderIncidents() {
  if (!SNAP) return;
  const s = SNAP, nIncEl = $("#nInc");
  if (nIncEl) nIncEl.textContent = s.incidents.length || "";
  const intro = `<div class="tab-intro">
    <b>${tr("Потвърдено · Вероятно · Предполагаемо", "Confirmed · Reported · Suspected")}</b> —
    ${tr("Сателитната маска маркира риск (Предполагаемо). Пълно затваряне става Потвърдено при запис от АПИ или проверка от терен.", "Satellite masks flag risk (Suspected). Full closure requires official road-agency confirmation or field verification.")}
  </div>`;
  const card = (i, closed) => `<div class="card"><div class="top"><b>${esc(i.name)}</b><span class="pill st-${i.status}">${i.status}</span></div>
    <span class="muted">${esc(i.crossing)} · opened ${local(i.opened_at)}${i.failed_at ? " · failed " + local(i.failed_at) : ""}${closed ? " · closed " + local(i.closed_at) : ""}</span>
    <div><b>${esc(i.rule)}</b></div>${(i.evidence || []).map(evHtml).join("")}${closed ? "" : opsButtons(i.crossing)}</div>`;
  $("#incidents").innerHTML = intro +
    (s.incidents.length ? s.incidents.map((i) => card(i, false)).join("") : `<p class="muted">${tr("Няма отворени инциденти.", "No open incidents.")}</p>`) +
    (s.recent_closed.length ? `<h3>${tr("Скоро приключени (14 дни)", "Recently resolved (14 days)")}</h3>` + s.recent_closed.map((i) => card(i, true)).join("") : "");
}

function renderSources() {
  if (!SNAP) return;
  const color = { ok: "#22c55e", degraded: "#eab308", error: "#dc2626", pending: "#64748b", not_configured: "#475569" };
  const intro = `<div class="tab-intro">
    <b>${tr("Официални източници (Copernicus, АПИ, GloFAS)", "Official Data Feeds (Copernicus, Road Agency, GloFAS)")}</b> —
    ${tr("Времето за сателитно наблюдение (минути–часове) се отчита отделно от мрежовото изчисление (милисекунди).", "Satellite acquisition latency (minutes–hours) is tracked separately from network computation (milliseconds).")}
  </div>`;
  $("#sources").innerHTML = intro + `<div class="table-wrap"><table class="sheet-table"><tr><th>${tr("Източник", "Source")}</th><th>${tr("Състояние", "Status")}</th><th>${tr("Проверен", "Checked")}</th><th class="num">${tr("Сигнали", "Signals")}</th></tr>
    ${SNAP.sources.map((h) => `<tr><td><b>${esc(h.source)}</b></td>
    <td><span class="dot" style="background:${color[h.status] || "#64748b"}"></span>${esc(h.status.replace("_", " "))}</td>
    <td>${ago(h.last_ok)}</td><td class="num">${h.signals} (${h.matched})</td></tr>
    ${h.last_error ? `<tr><td colspan="4" class="muted">${esc(h.last_error)}</td></tr>` : ""}`).join("")}</table></div>
    <p class="muted op-only">Database: ${esc(SNAP.database.kind)} (${SNAP.database.ok ? "ok" : "fallback"}). Snapshot v${SNAP.version} · <a href="/v1/raw" target="_blank" rel="noopener">/v1/raw</a>.</p>`;
}

function renderLog() {
  if (!SNAP) return;
  const intro = `<div class="tab-intro"><b>${tr("Одитен дневник (Операторски инструмент)", "Audit Trail (Operator Tool)")}</b></div>`;
  $("#log").innerHTML = intro + (SNAP.events.length ? `<div class="table-wrap"><table class="sheet-table"><tr><th>${tr("Време", "Time")}</th><th>${tr("Участък", "Crossing")}</th><th>${tr("Промяна", "Transition")}</th><th>${tr("Източник", "By")}</th></tr>
    ${SNAP.events.map((e) => `<tr><td>${local(e.at)}</td><td>${esc(e.note)}</td><td>${esc(e.from_status)} → <b>${esc(e.to_status)}</b></td><td>${esc(e.by)}</td></tr>`).join("")}</table></div>`
    : `<p class="muted">${tr("Няма промени в текущата сесия.", "No status changes yet.")}</p>`);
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
      <b>${tr("Обяснима обосновка и защита от двойно броене", "Explainability & Anti-Double-Counting Rules")}</b> —
      ${tr("Обходите (C1), достъпът до болница (C3) и затворените обекти (C4) са строго разделени без припокриване.", "Detour cost (C1), hospital isolation (C3), and service outages (C4) are separated cleanly without double counting.")}
    </div>
    <div class="card">
      <div class="ops">
        <button id="anTabS1">${tr("S1: Наводнение Царево", "S1: Tsarevo Flood")}</button>
        <button id="anTabS2">${tr("S2: Пожар EMSR738 (Roadmap)", "S2: Wildfire (Roadmap)")}</button>
        <button id="anTabLive">${tr("На живо", "Live")}</button>
      </div>
      <div class="form-row op-only" style="margin-top:8px;padding-top:8px;border-top:1px solid var(--line)">
        <label>${tr("Тест на единичен мост:", "Single crossing test:")} <select id="anCustomCross">${opts}</select></label>
        <button class="ghost" id="anCustomRun">${tr("24 ч тест", "Simulate 24 h")}</button>
      </div>
    </div>
    <div id="anOut">${SCEN_STATE.loading || SCEN_STATE.error || SCEN_STATE.cost ? costCardsHtml(SCEN_STATE.cost, SCEN_STATE.brief, false) : `<p class="muted">${tr("Изберете сценарий горе за пълна таблица на допусканията и текстова обосновка.", "Select a scenario above to inspect the full assumptions list and deterministic briefing.")}</p>`}</div>`;
  $("#anTabS1")?.addEventListener("click", () => selectMode("s1"));
  $("#anTabS2")?.addEventListener("click", () => selectMode("s2"));
  $("#anTabLive")?.addEventListener("click", () => selectMode("live"));
  $("#anCustomRun")?.addEventListener("click", async () => {
    const cid = $("#anCustomCross").value, mySeq = ++scenReqSeq;
    clearRepair(); ACTIVE_MODE = "custom"; SCEN_STATE.error = null;
    const payload = { region: "burgas_south", crossings: [cid], hours: 24, traffic_mode: "road_class_default", seasonal_multiplier: 1.0 };
    SCEN_STATE.loading = true; renderSituation(); renderAnalystTab();
    try {
      const [cr, br] = await Promise.all([
        fetch("/v1/costs/scenario", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
        fetch("/v1/analyst/explain", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) }),
      ]);
      if (mySeq !== scenReqSeq) return;
      SCEN_STATE.cost = await cr.json(); SCEN_STATE.brief = await br.json();
    } catch (err) { if (mySeq === scenReqSeq) SCEN_STATE.error = String(err); }
    finally { if (mySeq === scenReqSeq) { SCEN_STATE.loading = false; paintScenarioOverlay(); renderSituation(); renderAnalystTab(); } }
  });
}

function render() {
  syncOperatorUi();
  if (!SNAP) return;
  renderSituation(); renderAnalystTab(); renderIncidents(); renderSources(); renderLog(); paintMarkers(); paintS1VisualImpact();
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

// ---------------------------------------------------------------- repair order (Gabrovo + live weight sliders w1, w2, w3)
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
    const rawB = (r.gain_b ?? 0) / 0.4, rawC = (r.gain_c ?? 0) / 0.4, rawA = (r.gain_a ?? 0) / 0.2;
    const baseNum = (r.gain_b ?? 0) + (r.gain_c ?? 0) + (r.gain_a ?? 0);
    const effort = r.F > 0 && baseNum > 0 ? baseNum / r.F : (u.time_days || 1);
    const newF = (wb * rawB + wc * rawC + wa * rawA) / effort;
    const dur = u.time_days ?? Math.max(0.1, (r.end_day || 0) - (r.start_day || 0));
    return { ...r, orig_step: r.step, F: newF, dur, hosp_cut: (u.share_c || 0) > 0.005 || (r.gain_c || 0) > 0.002 };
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
    if (s1VisualLayer) { s1VisualLayer.remove(); s1VisualLayer = null; }
    await loadNetwork(REPAIR_REGION, true);
    if (mySeq !== scenReqSeq) return;
    paintRepair();
    paintGalileoLayer();
    updateMapBanner();
    renderSituation();
    renderAnalystTab();
  } catch (err) {
    if (mySeq === scenReqSeq) repairError = String(err);
  } finally {
    if (mySeq === scenReqSeq) { repairLoading = false; renderRepairTab(); }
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
      .bindTooltip(`#${st} ${esc(u.name)} · ${fmt(u.cost_eur)} EUR · ${u.time_days} d`)
      .on("click", () => openRepairUnit(u.id)).addTo(repairLayer);
  });
  REPAIR.nach_top_segments.forEach((s) => L.polyline(s.shape, { color: "#7c3aed", weight: 3, dashArray: "2 5" })
    .bindTooltip(`NACH ${s.nach} · ${esc(s.road)}`).addTo(nachLayer));
}

function openRepairUnit(id) {
  const u = REPAIR.units.find((x) => x.id === id), s = u.sensitivity;
  const html = `<b>#${u.greedy_step} ${esc(u.name)}</b><br>
    <span class="muted">${esc(u.id)} · ${fmt(u.length_m)} m closed</span><br>
    B ${(u.share_b * 100).toFixed(1)}% · C ${(u.share_c * 100).toFixed(1)}% · A ${(u.share_a * 100).toFixed(1)}%<br>
    ${fmt(u.cost_eur)} EUR · ${u.time_days} d · Monte Carlo P10–P90: ${s.rank_p10}–${s.rank_p90}`;
  L.popup({ maxWidth: 340 }).setLatLng([u.lat, u.lon]).setContent(html).openOn(map);
}
window.repairFocus = (id) => {
  const u = REPAIR.units.find((x) => x.id === id);
  map.fitBounds(L.polyline(u.shape).getBounds().pad(1.5), { maxZoom: 15 });
  openRepairUnit(id);
};

function repairCurveSvg(curve) {
  const w = 300, h = 50, maxDay = curve[curve.length - 1].day || 1;
  const pts = curve.map((c) => `${(c.day / maxDay * w).toFixed(1)},${(h - c.harm * (h - 4) - 2).toFixed(1)}`).join(" ");
  return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" role="img" aria-label="Remaining harm"><polyline points="${pts}" fill="none" stroke="#3b82f6" stroke-width="1.5"/></svg>
    <div class="muted">${tr("Оставаща вреда за", "Remaining harm over")} ${fmt(maxDay)} ${tr("дни", "days")}</div>`;
}

function renderRepairTab() {
  const box = $("#repair");
  if (!box) return;
  if (!REPAIR) {
    box.innerHTML = `
      <div class="tab-intro">
        <b>${tr("Регионален модел за приоритет (Габрово · NACH)", "Regional Repair Priority (Gabrovo · NACH)")}</b> —
        ${tr("187 наводнени участъка, подредени по P_s = (w₁·ΔL + w₂·ΔA + w₃·NACH) / ресурс.", "187 flood-damaged sections ranked by P_s = (w₁·ΔL + w₂·ΔA + w₃·NACH) / effort.")}
      </div>
      <div class="card">
        <div class="ops"><button id="repairLoad" class="primary-btn">${repairLoading ? tr("Зареждане…", "Loading…") : tr("Зареди сценарий Габрово (187 участъка + NACH)", "Load Gabrovo scenario (187 sections + NACH)")}</button></div>
        ${repairError ? `<p class="muted">Error: ${esc(repairError)}</p>` : ""}
      </div>`;
    $("#repairLoad")?.addEventListener("click", () => loadRepair(false));
    return;
  }
  const { rows: allWeighted, wNorm } = computeWeightedSequence();
  const t = REPAIR.totals, rows = repairAll ? allWeighted : allWeighted.slice(0, 15);
  const shown = nachLayer && map.hasLayer(nachLayer);
  box.innerHTML = `
    <div class="card">
      <div class="weight-sliders">
        <b>${tr("Интерактивни тегла (w₁, w₂, w₃):", "Interactive Weights (w₁, w₂, w₃):")}</b>
        <div class="w-row"><label for="wSliderB">w₁ · B (${tr("Обходи", "Detour")})</label><input id="wSliderB" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.b}"><span class="w-val">${(wNorm.b * 100).toFixed(0)}%</span></div>
        <div class="w-row"><label for="wSliderC">w₂ · C (${tr("Болница", "Hospital")})</label><input id="wSliderC" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.c}"><span class="w-val">${(wNorm.c * 100).toFixed(0)}%</span></div>
        <div class="w-row"><label for="wSliderA">w₃ · A (NACH)</label><input id="wSliderA" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.a}"><span class="w-val">${(wNorm.a * 100).toFixed(0)}%</span></div>
      </div>
      <div class="ops">
        <button id="wResetBtn" class="ghost">${tr("Базови (40/40/20)", "Reset (40/40/20)")}</button>
        <button id="repairReload" class="ghost">${tr("Презареди", "Reload")}</button>
        <label style="display:flex;align-items:center;gap:4px;font-size:12px"><input type="checkbox" id="repairNach" ${shown ? "checked" : ""}> ${tr("Топ NACH", "NACH top")}</label>
      </div>
    </div>
    <div class="kpis">
      <div class="kpi"><b>${fmt(t.repair_sections)}</b><small>${t.closed_km} km</small></div>
      <div class="kpi"><b>${(t.cost_eur / 1e6).toFixed(1)} M€</b><small>${tr("ремонт", "cost")}</small></div>
      <div class="kpi"><b>${fmt(t.people_without_life_critical_access_at_start)}</b><small>${tr("без болница", "cut off")}</small></div>
    </div>
    <div class="card">${repairCurveSvg(REPAIR.curve)}</div>
    <div class="table-wrap">
      <table class="sheet-table"><tr><th>#</th><th>${tr("Участък", "Section")}</th><th class="num">F</th><th class="num">${tr("Ремонт €", "Cost €")}</th><th class="num">${tr("Дни", "Days")}</th></tr>
        ${rows.map((r) => {
          const deltaStr = r.rank_delta > 0 ? ` <span style="color:#22c55e">↑+${r.rank_delta}</span>` : r.rank_delta < 0 ? ` <span style="color:#f97316">↓${r.rank_delta}</span>` : "";
          const hospBadge = r.hosp_cut ? ` <span class="badge-hosp">🏥</span>` : "";
          return `<tr class="opt-row" onclick="repairFocus('${esc(r.unit)}')"><td><b>${r.step}</b>${deltaStr}</td><td>${esc(r.name)}${hospBadge}</td><td class="num">${r.F.toFixed(3)}</td>
          <td class="num">${fmt(r.cost_eur)}</td><td class="num">${r.start_day}–${r.end_day}</td></tr>`;
        }).join("")}</table>
    </div>
    <div class="ops" style="margin-top:6px"><button id="repairMore" class="ghost">${repairAll ? tr("Топ 15", "Top 15") : `${tr("Всички", "All")} ${REPAIR.sequence.length}`}</button></div>`;

  const onWeightChange = () => {
    WEIGHTS.b = Number($("#wSliderB")?.value ?? 0.4);
    WEIGHTS.c = Number($("#wSliderC")?.value ?? 0.4);
    WEIGHTS.a = Number($("#wSliderA")?.value ?? 0.2);
    paintRepair(); renderRepairTab();
  };
  $("#wSliderB")?.addEventListener("change", onWeightChange);
  $("#wSliderC")?.addEventListener("change", onWeightChange);
  $("#wSliderA")?.addEventListener("change", onWeightChange);
  $("#wResetBtn")?.addEventListener("click", () => { WEIGHTS = { b: 0.4, c: 0.4, a: 0.2 }; paintRepair(); renderRepairTab(); });
  $("#repairReload")?.addEventListener("click", () => loadRepair(true));
  $("#repairMore")?.addEventListener("click", () => { repairAll = !repairAll; renderRepairTab(); });
  $("#repairNach")?.addEventListener("change", (e) => { e.target.checked ? nachLayer.addTo(map) : nachLayer.remove(); });
}

syncStaticChrome();
renderRepairTab();
loadNetwork("burgas_south", true).then(connect);
