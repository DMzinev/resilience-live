"use strict";
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const safeUrl = (v) => (/^https?:\/\//i.test(String(v ?? "").trim()) ? String(v).trim() : "");
const fmt = (n) => (n == null ? "–" : Math.round(n).toLocaleString("en-GB"));
const fmtEur = (n) => (n == null ? tr("Неизвестно", "Unknown") : `${Math.round(n).toLocaleString("en-GB")} €`);
const fmtKEur = (n) => (n == null ? "–" : `${(n / 1000).toFixed(1)}k €`);
const COLORS = { normal: "#64758a", suspected: "#d4a116", reported: "#e5711c", confirmed: "#d43333" };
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
const COMPARE_CACHE = {};
let netReqSeq = 0, scenReqSeq = 0, compareReqSeq = 0;
let streamConnected = false;
let ACTIVE_MODE = "live"; // "live" | "s1" | "s2" | "repair" | "custom"
let ACTIVE_REGION = "burgas_south";
let SHOW_GALILEO = false;
let DRAWER_OPEN = false;
let ADV_DRAWER_OPEN = false;
let EU_SPACE_OPEN = false;
let SELECTED_OPT = 1; // 1 = First Road A, 2 = First Road B, 3 = Temporary bypass B + A
let WEIGHTS = { b: 0.4, c: 0.4, a: 0.2 };
let SCEN_STATE = {
  s1Region: "burgas_south_rezovo",
  s1Hours: 48,
  s1Journeys: "2500",
  s1Season: 1.0,
  s1Vot: 12.5,
  s1IsoEur: 30,
  s2Season: 1.0,
  compare: null,
  compareLoading: false,
  compareError: null,
  cost: null,
  brief: null,
  loading: false,
  error: null,
};

// Coordinates fallback before /v1/costs/compare completes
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

async function fetchS1Compare() {
  const mySeq = ++compareReqSeq;
  const jVal = SCEN_STATE.s1Journeys === "unknown" ? null : Math.min(200000, Math.max(0, Number(SCEN_STATE.s1Journeys || 2500)));
  const payload = {
    journeys_a: jVal,
    occupancy: 1.5,
    seasonal_multiplier: Math.min(5, Math.max(1, Number(SCEN_STATE.s1Season || 1))),
    value_of_time_eur: Math.min(200, Math.max(0, Number(SCEN_STATE.s1Vot ?? 12.5))),
    daily_isolation_eur_per_person: Math.min(500, Math.max(0, Number(SCEN_STATE.s1IsoEur ?? 30))),
  };
  const ck = JSON.stringify(payload);
  if (COMPARE_CACHE[ck]) {
    SCEN_STATE.compare = COMPARE_CACHE[ck];
    SCEN_STATE.compareLoading = false;
    SCEN_STATE.compareError = null;
    paintS1VisualImpact();
    renderSituation();
    return;
  }
  SCEN_STATE.compareLoading = true;
  SCEN_STATE.compare = null;
  SCEN_STATE.compareError = null;
  try {
    const r = await fetch("/v1/costs/compare", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (mySeq !== compareReqSeq) return;
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    const data = await r.json();
    if (mySeq !== compareReqSeq) return;
    COMPARE_CACHE[ck] = data;
    SCEN_STATE.compare = data;
  } catch (err) {
    if (mySeq === compareReqSeq) SCEN_STATE.compareError = String(err);
  } finally {
    if (mySeq === compareReqSeq) {
      SCEN_STATE.compareLoading = false;
      paintS1VisualImpact();
      renderSituation();
    }
  }
}

function computeS1Economics() {
  const api = SCEN_STATE.compareLoading || SCEN_STATE.compareError ? null : SCEN_STATE.compare;
  if (!api) {
    return {
      ready: false,
      params: {
        journeys: SCEN_STATE.s1Journeys === "unknown" ? null : Number(SCEN_STATE.s1Journeys || 2500),
        occ: 1.5,
        season: Number(SCEN_STATE.s1Season || 1),
        vot: Number(SCEN_STATE.s1Vot ?? 12.5),
        isoEurDayRate: Number(SCEN_STATE.s1IsoEur ?? 30),
        scaledPopB: null,
        ROAD_A_DETOUR_KM: 106.3,
        BYPASS_B_DETOUR_KM: 7.54,
      },
      delay: {},
      comparison: null,
      caseStudy: null,
      dataGaps: [],
      options: [],
      settlements: S1_SETTLEMENTS.map((s) => ({ ...s, scaledPop: null, dailyIsoEur: null })),
    };
  }
  const pr = api.parameters;
  const cd = api.cost_of_delay;
  const astar = api.astar_routing;
  const hDays = pr.horizon_days || 9;
  const options = api.options.map((o) => {
    const sb = o.science_indirect_breakdown || {};
    const opp = o.opportunity_cost || {};
    const cutDays = o.hospital_cut_days ?? hDays;
    const isLow = Boolean(o.is_lower_cost);
    const barColor = isLow ? "#27b660" : (o.option === 3 ? "#3872c8" : o.option === 2 ? "#e5711c" : "#d43333");
    const cls = isLow ? "cell-good" : (o.option === 2 ? "cell-warn" : "cell-bad");
    return {
      opt: o.option,
      code: o.code,
      selectable: o.option !== 0,
      isLowerCost: isLow,
      cls,
      barColor,
      barPct: hDays ? Math.round((cutDays / hDays) * 100) : 0,
      name_bg: o.name_bg || o.name,
      name_en: o.name,
      days_bg: o.days_bg || (o.hospital_cut_days == null ? "неизв." : `${o.hospital_cut_days} дни`),
      days_en: o.days_en || (o.hospital_cut_days == null ? "Unknown" : `${o.hospital_cut_days} d`),
      c1Ph: o.c1_detour_person_hours,
      c1Eur: o.c1_detour_eur,
      c3Ph: o.c3_isolation_person_hours,
      isoEur: sb.isolation_cost_eur_assumed ?? o.isolation_economic_eur,
      totEur: o.total_indirect_eur,
      extraVehKm: sb.astar_extra_vehicle_km,
      fuelVocEur: sb.astar_fuel_voc_eur,
      co2Tonnes: sb.astar_co2_tonnes,
      co2Eur: sb.astar_co2_eur,
      logisticsEur: sb.emergency_logistics_eur,
      compEur: sb.comprehensive_indirect_eur,
      verdict_bg: o.verdict_bg || o.verdict || "",
      verdict_en: o.verdict_en || o.verdict || "",
      opp_bg: opp.short_bg || o.verdict_bg || "",
      opp_en: opp.short_en || o.verdict_en || "",
      gain_bg: opp.gained_bg || "",
      gain_en: opp.gained || "",
      sac_bg: opp.sacrificed_bg || "",
      sac_en: opp.sacrificed || "",
      banner_bg: opp.banner_bg || "",
      banner_en: opp.banner_en || "",
    };
  });
  const settlements = api.settlements.map((s) => ({
    id: s.id,
    bg: s.name_bg || s.name,
    en: s.name,
    pop: s.pop,
    scaledPop: s.scaled_pop,
    base: s.base_min,
    bypass: s.bypass_min,
    dailyIsoEur: s.daily_isolation_eur,
    lat: s.lat,
    lon: s.lon,
    dir: s.dir || "right",
  }));
  return {
    ready: true,
    params: {
      journeys: pr.journeys_a,
      occ: pr.occupancy,
      season: pr.seasonal_multiplier,
      vot: pr.value_of_time_eur,
      isoEurDayRate: pr.daily_isolation_eur_per_person,
      vocEurKm: pr.voc_eur_per_km,
      co2GPerKm: pr.co2_g_per_km,
      carbonEurTonne: pr.carbon_eur_per_tonne,
      logEurPersonDay: pr.emergency_logistics_eur_per_person_day,
      scaledPopB: pr.scaled_isolated_population_b,
      daysA: pr.repair_days_a,
      daysB: pr.repair_days_b,
      bypassB: pr.bypass_days_b,
      horizon: pr.horizon_days,
      ROAD_A_DETOUR_KM: astar.road_a_extra_km,
      BYPASS_B_DETOUR_KM: astar.road_b_bypass_extra_km,
    },
    delay: {
      c1APhDay: cd.road_a_24h.detour_person_hours,
      c1AEurDay: cd.road_a_24h.eur_per_day,
      c1AEurHour: cd.road_a_24h.eur_per_hour,
      vehKmADay: cd.road_a_24h.extra_vehicle_km,
      c3BPhDay: cd.road_b_cut_24h.isolation_person_hours,
      isoBEurDay: cd.road_b_cut_24h.eur_per_day,
      isoBEurHour: cd.road_b_cut_24h.eur_per_hour,
      c1BBypassPhDay: cd.road_b_bypass_24h.detour_person_hours,
      c1BBypassEurDay: cd.road_b_bypass_24h.eur_per_day,
      vehKmBypDay: cd.road_b_bypass_24h.extra_vehicle_km,
    },
    comparison: api.comparison,
    caseStudy: api.case_study,
    dataGaps: api.data_gaps || [],
    options,
    settlements,
  };
}

const map = L.map("map", { zoomControl: true, preferCanvas: true }).setView([42.3, 27.6], 10);
let baseTileLayer = null;
const legend = L.control({ position: "bottomleft" });
legend.onAdd = () => {
  const d = L.DomUtil.create("div", "legend");
  d.id = "mapLegendBox";
  return d;
};
legend.addTo(map);

const impactBanner = document.createElement("div");
impactBanner.id = "mapImpactBanner";
impactBanner.className = "map-impact-banner";
impactBanner.hidden = true;
document.getElementById("map").appendChild(impactBanner);

function updateMapBanner() {
  const showS1 = ACTIVE_MODE === "s1";
  if (ACTIVE_MODE === "repair" || ACTIVE_MODE === "s2" || !showS1) {
    impactBanner.hidden = true;
    impactBanner.textContent = "";
    return;
  }
  const econ = computeS1Economics();
  if (!econ.ready) {
    impactBanner.hidden = false;
    impactBanner.innerHTML = `<div class="map-impact-inner opt-${SELECTED_OPT}">${tr("Зареждане на условното сравнение от API…", "Loading conditional comparison from API…")}</div>`;
    return;
  }
  const opt = econ.options.find((o) => o.opt === SELECTED_OPT) || econ.options[3];
  const compLabel = tr(econ.comparison?.label_bg || "", econ.comparison?.label_en || "");
  const verdictTxt = opt.verdict_en ? tr(opt.verdict_bg, opt.verdict_en) : compLabel;
  const bannerTxt = tr(opt.banner_bg, opt.banner_en);
  impactBanner.hidden = false;
  impactBanner.textContent = "";
  const inner = document.createElement("div");
  inner.className = `map-impact-inner opt-${SELECTED_OPT}`;
  const colonIdx = bannerTxt.indexOf(":");
  if (colonIdx > 0) {
    const bEl = document.createElement("b");
    bEl.textContent = bannerTxt.slice(0, colonIdx + 1);
    inner.appendChild(bEl);
    inner.appendChild(document.createTextNode(bannerTxt.slice(colonIdx + 1)));
  } else {
    inner.appendChild(document.createTextNode(bannerTxt));
  }
  if (verdictTxt) {
    inner.appendChild(document.createTextNode(" · "));
    const em = document.createElement("i");
    em.textContent = verdictTxt;
    inner.appendChild(em);
  }
  impactBanner.appendChild(inner);
}

function updateLegend() {
  const d = $("#mapLegendBox");
  if (!d) return;
  if (ACTIVE_MODE === "repair") {
    d.innerHTML =
      `<b>${tr("Габрово · Приоритет (NACH)", "Gabrovo · Repair Priority")}</b><br>` +
      `<span class="dot" style="background:#d43333"></span>${tr("#1–10 Критичен приоритет", "#1–10 Top priority")}<br>` +
      `<span class="dot" style="background:#e5711c"></span>${tr("#11–30 Висок приоритет", "#11–30 High priority")}<br>` +
      `<span class="dot" style="background:#d4a116"></span>${tr("#31+ Стандартен приоритет", "#31+ Standard priority")}<br>` +
      `<span class="dot" style="background:#7c3aed"></span>${tr("Топ NACH артерии", "Top NACH arteries")}<br>` +
      `<span class="dot" style="background:#3872c8"></span>${tr("Моделирана наводнена зона", "Modelled flood zone")}`;
    return;
  }
  const stLabels = {
    normal: ACTIVE_MODE === "live"
      ? tr("Непроверено", "Unverified")
      : tr("Без моделирано затваряне", "No modelled closure"),
    suspected: tr("Предполагаемо (suspected)", "Suspected"),
    reported: tr("Вероятно (reported)", "Reported"),
    confirmed: ACTIVE_MODE === "live"
      ? tr("Потвърдено (confirmed)", "Confirmed")
      : tr("Моделирано затваряне", "Modelled closure"),
  };
  d.innerHTML = Object.entries(COLORS).map(([k, c]) => `<span class="dot" style="background:${c}"></span>${stLabels[k]}`).join("<br>") +
    `<br><span class="dot" style="background:#3872c8"></span>${tr("Болница / Ниво 1 (OSM)", "Hospital / Tier 1 (OSM)")}` +
    (ACTIVE_MODE === "s1" ? `<br><span class="dot" style="background:#27b660"></span>${tr("Временен обход за Б (S1)", "Interim bypass route (S1)")}` : "") +
    (SHOW_GALILEO ? `<br><span class="dot" style="background:#38bdf8;border:1px dashed #eef3f8"></span>${tr("Galileo GNSS екип (симулиран)", "Galileo GNSS crew (simulated)")}` : "");
}
updateLegend();

function activateTab(tabName) {
  document.querySelectorAll("nav button, .tab").forEach((x) => x.classList.remove("on"));
  const btn = document.querySelector(`nav button[data-tab="${tabName}"]`);
  const pane = document.getElementById(tabName);
  if (btn) btn.classList.add("on");
  if (pane) pane.classList.add("on");
  if (tabName === "repair" && !REPAIR && !repairLoading) {
    loadRepair(false);
  }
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
  const bt = $("#brandTitle"), btag = $("#brandTag"), bs = $("#brandSub"), lb = $("#langBtn");
  if (bt) bt.textContent = "Resilience Watch";
  if (btag) btag.textContent = tr("Следващият час", "The Next Hour");
  if (bs) bs.textContent = tr(
    "Екип на УНСС / CASSINI Hackathon 12 / Гражданска защита и общини",
    "UNWE Team / CASSINI Hackathon 12 / Municipal & EU Civil Resilience"
  );
  if (lb) lb.textContent = LANG === "bg" ? "BG / EN" : "EN / BG";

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
      `Помощен инструмент за възстановяване след наводнение (общини, ГД ПБЗН, АПИ и ЕС). Стойностите са етикетирани като <i>Потвърдено</i>, <i>Моделирано</i> или <i>Предполагаемо</i>. © EU CEMS; © OSM (ODbL). <a href="/docs" target="_blank" rel="noopener">API</a>`,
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
  if (typeof modal.showModal === "function") {
    if (!modal.open) modal.showModal();
  } else {
    modal.setAttribute("open", "");
  }
  setTimeout(() => input?.focus(), 30);
}
function closeOpModal() {
  const modal = $("#opModal");
  if (!modal) return;
  if (typeof modal.close === "function") {
    if (modal.open) modal.close();
  } else {
    modal.removeAttribute("open");
  }
}

$("#keyBtn")?.addEventListener("click", openOpModal);
$("#opModalClose")?.addEventListener("click", closeOpModal);
$("#opModal")?.addEventListener("click", (e) => {
  const modal = $("#opModal");
  if (!modal || e.target !== modal) return;
  const r = modal.getBoundingClientRect();
  if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) closeOpModal();
});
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
const opsButtons = (id) => {
  const eid = esc(id);
  return isOpUnlocked() ? `<div class="ops op-only">
  <button type="button" onclick="act('${eid}','close')">${tr("Потвърди затваряне", "Confirm closure")}</button>
  <button type="button" onclick="act('${eid}','report')">${tr("Сигнал от терен", "Field report")}</button>
  <button type="button" onclick="act('${eid}','open')">${tr("Отвори отново", "Reopen")}</button>
  <button type="button" onclick="act('${eid}','clear')">${tr("Изчисти", "Clear override")}</button>
  <button type="button" onclick="act('${eid}','traffic')">${tr("Трафик данни", "Traffic data")}</button></div>` : "";
};

// ---------------------------------------------------------------- simulated Galileo GNSS crew traces
const GALILEO_TRACES = {
  burgas: [
    {
      id: "GAL-CREW-1",
      name_bg: "Ремонтен екип 1 (Временен мост Б: Царево–Ахтопол)",
      name_en: "Repair Crew 1 (Temporary Bypass B: Tsarevo–Ahtopol)",
      role_bg: "Навигация и теренно потвърждение на проходимост (X045)",
      role_en: "Navigation & field passability confirmation (X045)",
      pos: [42.1575, 27.8568],
      track: [[42.1715, 27.8510], [42.1652, 27.8535], [42.1605, 27.8555], [42.1575, 27.8568]],
    },
    {
      id: "GAL-PATROL-2",
      name_bg: "Инженерен патрул 2 (Път А: II-99 Мост Китен)",
      name_en: "Engineering Patrol 2 (Road A: II-99 Kiten Bridge)",
      role_bg: "Теренна проверка на обхода и >12 т ограничение (X027)",
      role_en: "Field check of detour & >12 t restriction (X027)",
      pos: [42.2253, 27.7771],
      track: [[42.2380, 27.7710], [42.2320, 27.7745], [42.2253, 27.7771]],
    },
  ],
  gabrovo: [
    {
      id: "GAL-GB-1",
      name_bg: "Ремонтен екип 1 (Път 403 край Кормянско, #1 по F)",
      name_en: "Repair Crew 1 (Road 403 near Kormiansko, #1 by F)",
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
      .bindTooltip(`GNSS: ${esc(title)}`).addTo(galileoLayer);
    L.circleMarker(g.pos, { radius: 7, color: "#0284c7", fillColor: "#38bdf8", fillOpacity: 0.95, weight: 2 })
      .bindPopup(`<span class="badge-galileo">${esc(simBadge)}</span><br><b>${esc(title)}</b><br><span class="muted">${esc(g.id)} (${esc(role)})</span>`)
      .addTo(galileoLayer);
  });
}

function syncMapZoomClutter() {
  const z = map.getZoom();
  const mapEl = $("#map");
  if (mapEl) {
    mapEl.classList.toggle("zoom-mid", z < 12);
    mapEl.classList.toggle("zoom-low", z < 9);
  }
  if (!NET) return;
  const st = (ACTIVE_REGION.startsWith("burgas_south") && SNAP && SNAP.crossings) || {};
  const normalRadius = z < 10 ? 3.5 : 5;
  NET.crossings.forEach((c) => {
    const m = markers[c.id];
    if (!m) return;
    const s = (st[c.id] || {}).status || "normal";
    m.setStyle({ radius: s === "normal" ? normalRadius : s === "confirmed" ? 10 : 7 });
  });
}
map.on("zoomend", syncMapZoomClutter);

// ---------------------------------------------------------------- S1 Visual Map Demonstration per Option (1, 2, 3)
function paintS1VisualImpact() {
  if (s1VisualLayer) { s1VisualLayer.remove(); s1VisualLayer = null; }
  const show = ACTIVE_MODE === "s1";
  updateMapBanner();
  if (!show || ACTIVE_REGION === "gabrovo" || ACTIVE_REGION === "emsr738") {
    syncMapZoomClutter();
    return;
  }

  s1VisualLayer = L.layerGroup().addTo(map);
  const bA = S1_BRIDGES.A, bB = S1_BRIDGES.B;

  const econ = computeS1Economics();
  const optVisuals = {
    1: {
      colA: "#27b660", labelA_bg: "Път А · Ден 3", labelA_en: "Road A · Day 3",
      colB: "#d43333", labelB_bg: "Път Б · Затворен 9д", labelB_en: "Road B · Cut 9d",
      vColor: "#d43333", tipCls: "is-bad",
      vBadge: (p) => tr(`${fmt(p.scaledPop)} д. / 9д`, `${fmt(p.scaledPop)} pop / 9d cut`),
    },
    2: {
      colA: "#e5711c", labelA_bg: "Път А · Обход 9д", labelA_en: "Road A · Detour 9d",
      colB: "#e5711c", labelB_bg: "Път Б · Ремонт 6д", labelB_en: "Road B · Repair 6d",
      vColor: "#e5711c", tipCls: "is-warn",
      vBadge: (p) => tr(`${fmt(p.scaledPop)} д. / 6д`, `${fmt(p.scaledPop)} pop / 6d cut`),
    },
    3: {
      colA: "#27b660", labelA_bg: "Път А · Ден 4", labelA_en: "Road A · Day 4",
      colB: "#27b660", labelB_bg: "Обход Б · Ден 1", labelB_en: "Bypass B · Day 1",
      vColor: "#27b660", tipCls: "is-good",
      vBadge: (p) => tr(`${p.bypass} мин`, `${p.bypass} min`),
    },
  };
  const cfg = optVisuals[SELECTED_OPT] || optVisuals[3];

  [
    { b: bA, color: cfg.colA, label: tr(cfg.labelA_bg, cfg.labelA_en), dir: "right" },
    { b: bB, color: cfg.colB, label: tr(cfg.labelB_bg, cfg.labelB_en), dir: "right" },
  ].forEach((item) => {
    L.circleMarker([item.b.lat, item.b.lon], {
      radius: 10, color: "#0e151e", fillColor: item.color, fillOpacity: 0.95, weight: 2,
    }).bindTooltip(esc(item.label), {
      permanent: false, sticky: false, direction: item.dir, offset: [8, 0],
      className: `village-tip ${item.color === "#d43333" ? "is-bad" : item.color === "#e5711c" ? "is-warn" : "is-good"}`,
    }).bindPopup(`<b>${esc(tr(item.b.bg, item.b.en))}</b><br>${esc(item.label)}`).addTo(s1VisualLayer);
  });

  econ.settlements.forEach((p) => {
    const name = tr(p.bg, p.en);
    const label = `${name} · ${cfg.vBadge(p)}`;
    const popupHtml = `<b>${esc(name)}</b> (${fmt(p.scaledPop)} ${tr("души", "residents")})<br>${tr("Нормално:", "Normal:")} ${p.base} ${tr("мин", "min")}<br>${esc(cfg.vBadge(p))}`;
    L.circleMarker([p.lat, p.lon], {
      radius: 8, color: cfg.vColor, fillColor: cfg.vColor, fillOpacity: 0.35, weight: 2,
    }).bindTooltip(esc(label), {
      permanent: false, sticky: false, direction: p.dir, offset: p.dir === "left" ? [-8, 0] : [8, 0],
      className: `village-tip is-settlement ${cfg.tipCls}`,
    }).bindPopup(popupHtml).addTo(s1VisualLayer);
  });
  syncMapZoomClutter();
}

// ---------------------------------------------------------------- map
async function loadNetwork(region = "burgas_south", fit = true) {
  const mySeq = ++netReqSeq;
  let data = NET_CACHE[region];
  if (!data) {
    const response = await fetch(`/v1/network?region=${encodeURIComponent(region)}`);
    if (!response.ok) throw new Error(`Network: HTTP ${response.status}`);
    data = await response.json();
    NET_CACHE[region] = data;
  }
  if (mySeq !== netReqSeq) return;
  ACTIVE_REGION = region;
  NET = data;
  if (!baseTileLayer && data.tile_url !== "") {
    const tUrl = data.tile_url && /^(https?:\/\/|\/)/i.test(data.tile_url)
      ? data.tile_url : "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";
    const tAttr = data.tile_attribution || "© OpenStreetMap contributors";
    baseTileLayer = L.tileLayer(tUrl, { maxZoom: 18, attribution: tAttr }).addTo(map);
  }
  if (networkLayer) networkLayer.remove();
  networkLayer = L.layerGroup().addTo(map);
  if (data.roads?.length) {
    L.polyline(data.roads, { color: "#66829e", weight: 1.2, opacity: 0.6, interactive: false }).addTo(networkLayer);
  }
  markers = {};
  if (fit) {
    const [s, w, n, e] = NET.bbox;
    map.fitBounds([[s, w], [n, e]]);
  }
  NET.hospitals.forEach((h) => L.circleMarker([h.lat, h.lon], { radius: 5, color: "#1d4ed8", fillColor: "#3872c8", fillOpacity: 1, weight: 1 })
    .bindTooltip(esc(h.name)).addTo(networkLayer));
  NET.crossings.forEach((c, rank) => {
    c.rank = rank + 1;
    markers[c.id] = L.circleMarker([c.lat, c.lon], { radius: 5, weight: 1, color: "#0e151e", fillOpacity: 0.95 })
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
    const m = markers[c.id];
    if (!m) return;
    const s = (st[c.id] || {}).status || "normal";
    m.setStyle({ fillColor: COLORS[s], radius: s === "normal" ? 5 : s === "confirmed" ? 10 : 7 });
    const tip = `${esc(c.name)} (${s})`;
    if (m.getTooltip()) m.setTooltipContent(tip);
    else m.bindTooltip(tip);
    if (s !== "normal") m.bringToFront();
  });
  if (settlementLayer) settlementLayer.remove();
  settlementLayer = L.layerGroup().addTo(map);
  const impact = ACTIVE_MODE === "live" && SNAP && SNAP.situation.impact;
  (impact ? impact.settlements : []).forEach((p) => L.circleMarker([p.lat, p.lon], {
    radius: p.disconnected ? 12 : 8, color: p.disconnected ? "#d43333" : "#e5711c", weight: 3, fill: false, dashArray: p.disconnected ? null : "4 3",
  }).bindTooltip(`${esc(p.name)}: ${p.disconnected ? tr("отрязано от болница", "cut off from hospitals") : `+${p.hospital_delta ?? "?"} min`}`).addTo(settlementLayer));
  syncMapZoomClutter();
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
      interactive: false,
      style: { color: "#e5711c", weight: 2, fillColor: "#e5711c", fillOpacity: 0.35 },
    }).addTo(scenarioLayer);
    const b = geo.getBounds();
    if (b.isValid()) bounds.push(b);
  }

  (ov.closed_edges || []).forEach((ce) => {
    if (!ce.shape || ce.shape.length < 2) return;
    const line = L.polyline(ce.shape, { color: "#d43333", weight: 5, opacity: 0.9 })
      .bindTooltip(`${tr("Прекъснат участък", "Closed edge")} (${esc(ce.road || "road")})`).addTo(scenarioLayer);
    bounds.push(line.getBounds());
  });

  if (ov.interim_route && ov.interim_route.coords && ov.interim_route.coords.length >= 2) {
    const is4x4 = ov.interim_route.passability === "4x4_tracks_only";
    const rline = L.polyline(ov.interim_route.coords, {
      color: SELECTED_OPT === 3 && is4x4 ? "#27b660" : (is4x4 ? "#06b6d4" : "#27b660"),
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
  const cid = esc(id);
  const c = NET.crossings.find((x) => x.id === id);
  const inc = SNAP && SNAP.incidents.find((i) => i.crossing === id);
  const status = esc(inc ? inc.status : "normal");
  const html = `<b>${esc(c.name)}</b> <span class="pill st-${status}">${status}</span><br>
    <span class="muted">${cid}, road ${esc(c.road || "-")}, rank ${c.rank}/${NET.crossings.length}</span><br>
    ${tr("При самостоятелно затваряне", "If closed alone")} <span class="label">Modelled</span>: ${fmt(c.population_disconnected)} ${tr("души изолирани", "people cut off")}, ${fmt(c.population_losing_access)} ${tr("губят 30-мин достъп", "lose 30-min access")}.
    ${inc ? `<div style="margin-top:6px"><b>${esc(inc.rule)}</b>${inc.evidence.map(evHtml).join("")}</div>` : ""}
    <div class="ops">
      <button type="button" onclick="whatIf('${cid}')">${tr("Симулация: 24 ч", "What-if: 24 h")}</button>
      ${ACTIVE_REGION.startsWith("burgas_south") ? `<button type="button" onclick="showCap('${cid}')">Galileo CAP 1.2</button>` : ""}
    </div>
    <div id="wi-${cid}"></div>${opsButtons(id)}`;
  L.popup({ maxWidth: 340 }).setLatLng([c.lat, c.lon]).setContent(html).openOn(map);
}
window.whatIf = async (id) => {
  const box = document.getElementById("wi-" + id);
  if (!box) return;
  box.textContent = tr("Изчисляване на 24 ч ефект…", "Computing 24 h impact…");
  try {
    const [scenRes, costRes] = await Promise.all([
      fetch("/v1/scenario", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ crossings: [id] }) }),
      fetch("/v1/costs/scenario", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          region: ACTIVE_REGION.startsWith("burgas_south") ? ACTIVE_REGION : "burgas_south",
          crossings: [id],
          hours: 24,
          traffic_mode: "road_class_default",
          seasonal_multiplier: Number(SCEN_STATE.s1Season) || 1.0,
        }),
      }),
    ]);
    if (!scenRes.ok || !costRes.ok) throw new Error(`HTTP ${scenRes.status}/${costRes.status}`);
    const [r, cost] = await Promise.all([scenRes.json(), costRes.json()]);
    const c1 = cost.components?.C1_detour_delay || {};
    const c2 = cost.components?.C2_access_loss || {};
    const c3 = cost.components?.C3_isolation || {};
    const dMin = r.closed?.[0]?.detour_min;
    const dKm = c1.detour_km ?? c1.max_detour_km;
    const severed = dMin == null || c1.status === "severed_no_detour" || c1.unserved_demand === "total";
    const detourStr = severed
      ? tr("— (прекъснат, няма алтернативен път)", "— (severed, no alternative road)")
      : `+${dMin} ${tr("мин", "min")}${dKm != null ? ` (+${dKm} km)` : ""}`;
    const c1Val = severed
      ? tr("— (прекъснат)", "— (severed)")
      : (c1.person_hours > 0
          ? `${fmt(c1.person_hours)} ${tr("ч.ч. (OD)", "p-h (OD)")}`
          : (c1.proxy_person_hours > 0
              ? `${fmt(c1.proxy_person_hours)} ${tr("ч.ч. (локален обход)", "p-h (local proxy)")}`
              : tr("0 ч.ч. (кратък/резервен участък)", "0 p-h (redundant local link)")));
    const unservedLine = c1.blocked_journeys_per_day > 0
      ? `<br><span style="color:#f4b774">${tr("Прекъснати пътувания:", "Unserved trips:")} ${fmt(c1.blocked_journeys_per_day)}/${tr("ден", "day")}</span>`
      : "";
    const isoPlaces = (c3.disconnected_settlements || []).length
      ? ` (${esc(c3.disconnected_settlements.join(", "))})`
      : "";
    box.innerHTML = `<div class="ev">
      <b>${tr("24 ч оценка", "24 h impact")}</b> <span class="label">Modelled</span><br>
      ${tr("Обход:", "Detour:")} <b>${esc(detourStr)}</b><br>
      C1 (${tr("закъснение", "delay")}): <b>${esc(c1Val)}</b>${unservedLine}<br>
      C2 (${tr("болница >30 мин", "hospital >30 min")}): <b>${fmt(c2.life_critical_people || 0)}</b> ·
      C3 (${tr("изолирани", "isolated")}): <b>${fmt(c3.people_isolated || 0)}</b>${isoPlaces}
    </div>`;
    if (cost.map_overlay && Array.isArray(cost.map_overlay.closed_edges) && cost.map_overlay.closed_edges.length) {
      if (scenarioLayer) { scenarioLayer.remove(); scenarioLayer = null; }
      scenarioLayer = L.layerGroup().addTo(map);
      cost.map_overlay.closed_edges.forEach((ce) => {
        if (ce.shape && ce.shape.length >= 2) {
          L.polyline(ce.shape, { color: "#d43333", weight: 6, opacity: 0.95 })
            .bindTooltip(`${tr("Прекъснат участък", "Closed edge")} (${esc(ce.road || id)})`).addTo(scenarioLayer);
        }
      });
    }
  } catch (err) {
    box.innerHTML = `<div class="ev muted">Error: ${esc(String(err))}</div>`;
  }
};
window.showCap = async (id) => {
  const box = document.getElementById("wi-" + id);
  if (!box) return;
  box.textContent = "Galileo EWSS CAP 1.2…";
  const r = await (await fetch(`/v1/galileo/cap/${encodeURIComponent(id)}`)).json();
  box.innerHTML = `<div class="ev"><span class="badge-galileo">Galileo EWSS CAP 1.2 (${esc(r.status)})</span><pre class="cap">${esc(r.cap_xml)}</pre></div>`;
};

// ---------------------------------------------------------------- Spreadsheet Summary & Opportunity-Cost Comparison
window.downloadComparisonCsv = () => {
  const econ = computeS1Economics();
  if (!econ.ready) return;
  const comp = econ.comparison || {};
  const bom = "\uFEFF";
  const rows = [
    [`Table 1: Conditional Opportunity-Cost Ledger (Case Study: ${econ.caseStudy?.name || "Tsarevo"}, Objective: ${comp.objective || "lowest_comprehensive_indirect_eur"}, Status: ${comp.status || ""})`],
    [
      "Option", "Conditional Verdict", "Days Without Hospital", "Detour C1 (person-h)",
      "A* Extra Vehicle-km", "C1 Time Cost (EUR)", "Fuel/VOC Cost (EUR)",
      "Excess CO2 (tonnes)", "CO2 Shadow Cost (EUR)", "Isolation C3 (people x hours)",
      "Assumed Isolation Cost (EUR)", "Emergency Relief Logistics (EUR)",
      "Core C1+Isolation Loss (EUR)", "Comprehensive Indirect Loss (EUR)",
      "Opportunity Cost Summary",
    ],
    ...econ.options.map((o) => [
      tr(o.name_bg, o.name_en),
      tr(o.verdict_bg, o.verdict_en),
      tr(o.days_bg, o.days_en),
      o.c1Ph == null ? "Unknown" : String(o.c1Ph),
      o.extraVehKm == null ? "Unknown" : String(o.extraVehKm),
      o.c1Eur == null ? "Unknown" : String(o.c1Eur),
      o.fuelVocEur == null ? "Unknown" : String(o.fuelVocEur),
      o.co2Tonnes == null ? "Unknown" : String(o.co2Tonnes),
      o.co2Eur == null ? "Unknown" : String(o.co2Eur),
      o.c3Ph == null ? "Unknown" : String(o.c3Ph),
      o.isoEur == null ? "Unknown" : String(o.isoEur),
      o.logisticsEur == null ? "Unknown" : String(o.logisticsEur),
      o.totEur == null ? "Unknown" : String(o.totEur),
      o.compEur == null ? "Unknown" : String(o.compEur),
      tr(o.opp_bg, o.opp_en),
    ]),
    [],
    ["Table 2: Marginal Cost of Delay (+24 h / +1 h per Corridor, Case-Study Shortest Route & Economics)"],
    ["Corridor State (+24h)", "Traffic / Pop Scale", "Extra km (+24h)", "Detour or Isolation per +24h (person-h)", "Core Economic Loss per +24h (EUR)", "Core Economic Loss per +1h (EUR)"],
    [
      "Road A (II-99 Kiten) closed (+24h)",
      econ.params.journeys == null ? "Unknown traffic" : `${econ.params.journeys} veh/d`,
      econ.delay.vehKmADay == null ? "Unknown" : `+${econ.delay.vehKmADay} veh-km (+${econ.params.ROAD_A_DETOUR_KM} km/veh)`,
      econ.delay.c1APhDay == null ? "Unknown" : `+${econ.delay.c1APhDay} detour p-h`,
      econ.delay.c1AEurDay == null ? "Unknown" : String(econ.delay.c1AEurDay),
      econ.delay.c1AEurHour == null ? "Unknown" : String(econ.delay.c1AEurHour),
    ],
    [
      "Road B (Tsarevo–Ahtopol) cut off (+24h)",
      econ.params.scaledPopB == null ? "Unknown pop" : `${econ.params.scaledPopB} isolated residents`,
      "0 (corridor severed)",
      econ.delay.c3BPhDay == null ? "Unknown" : `+${econ.delay.c3BPhDay} hospital-cut p-h`,
      econ.delay.isoBEurDay == null ? "Unknown" : String(econ.delay.isoBEurDay),
      econ.delay.isoBEurHour == null ? "Unknown" : String(econ.delay.isoBEurHour),
    ],
    [
      "Road B with Temporary Bypass (+24h)",
      econ.params.scaledPopB == null ? "Unknown pop" : `${econ.params.scaledPopB} connected residents`,
      econ.delay.vehKmBypDay == null ? "Unknown" : `+${econ.delay.vehKmBypDay} veh-km (+${econ.params.BYPASS_B_DETOUR_KM} km/veh)`,
      econ.delay.c1BBypassPhDay == null ? "Unknown" : `+${econ.delay.c1BBypassPhDay} detour p-h`,
      econ.delay.c1BBypassEurDay == null ? "Unknown" : String(econ.delay.c1BBypassEurDay),
      econ.delay.c1BBypassEurDay == null ? "Unknown" : String(Math.round(econ.delay.c1BBypassEurDay / 24)),
    ],
    [],
    [`Table 3: Settlement Economic & Hospital Impact Under Option ${SELECTED_OPT} (Total ${econ.params.scaledPopB ?? "Unknown"} residents)`],
    ["Settlement", "Scaled Population", "Normal Hospital Time (min)", `Status Under Option ${SELECTED_OPT}`, "Hospital Time (min)", "Daily Assumed Isolation Loss (EUR/day)"],
    ...econ.settlements.map((p) => {
      const timeStr = SELECTED_OPT === 3 ? `${p.bypass} min (+${(p.bypass - p.base).toFixed(1)} min)` : "Cut off (standard roads)";
      const stStr = SELECTED_OPT === 1 ? "Isolated 9 days" : SELECTED_OPT === 2 ? "Isolated 6 days" : "Hospital access restored Day 1";
      const lossStr = SELECTED_OPT === 3 ? "0" : (p.dailyIsoEur == null ? "Unknown" : String(p.dailyIsoEur));
      return [tr(p.bg, p.en), p.scaledPop == null ? "Unknown" : String(p.scaledPop), String(p.base), stStr, timeStr, lossStr];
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
  const econ = computeS1Economics();
  if (!econ.ready) {
    return `<div class="card muted">${SCEN_STATE.compareError ? esc(SCEN_STATE.compareError) : tr("Зареждане на условното сравнение на вариантите от API…", "Loading conditional option comparison from API…")}</div>`;
  }
  const activeOpt = econ.options.find((o) => o.opt === SELECTED_OPT) || econ.options[3];
  const optByNum = Object.fromEntries(econ.options.map((o) => [o.opt, o]));
  const d = econ.delay;
  const p = econ.params;
  const comp = econ.comparison || {};
  const optCls = (n) => [optByNum[n]?.isLowerCost ? "best-btn" : "", SELECTED_OPT === n ? "active" : ""].filter(Boolean).join(" ");

  const sRowStatus = (s) => {
    if (SELECTED_OPT === 1) return `<span class="cell-bad">${tr("Отрязано 9д", "Cut 9d")} (+${fmtEur(s.dailyIsoEur)}/${tr("д", "d")})</span>`;
    if (SELECTED_OPT === 2) return `<span class="cell-warn">${tr("Отрязано 6д", "Cut 6d")} (+${fmtEur(s.dailyIsoEur)}/${tr("д", "d")})</span>`;
    return `<span class="cell-good">${s.bypass} ${tr("мин (Ден 1)", "min (Day 1)")}</span>`;
  };
  const optTitle = SELECTED_OPT === 1 ? tr("Вариант 1 (Първо А)", "Option 1 (First A)")
    : SELECTED_OPT === 2 ? tr("Вариант 2 (Първо Б)", "Option 2 (First B)")
    : tr("Вариант 3 (Обход Б от Ден 1)", "Option 3 (Bypass B Day 1)");
  const swRate = comp.switching_isolation_eur_per_person_day_opt1_vs_opt3;

  return `
    <div class="card">
      <div class="top">
        <b>${tr("Условно сравнение на вариантите (Път А с Път Б)", "Conditional Option Comparison (Road A vs Road B)")}</b>
        <button type="button" class="ghost" onclick="downloadComparisonCsv()" title="${tr("Изтегли всички 3 таблици в CSV", "Export all 3 tables to CSV")}">CSV</button>
      </div>
      <div class="muted" style="font-size:11.5px;margin-top:4px">
        ${esc(tr(comp.label_bg || "", comp.label_en || ""))} · ${tr("Критерий:", "Objective:")} <code>${esc(comp.objective || "")}</code> · ${tr("Проучване:", "Case study:")} ${esc(econ.caseStudy?.name || "")}
      </div>
      ${econ.dataGaps.length ? `<div class="econ-note" style="color:var(--reported)">${econ.dataGaps.map(esc).join(" ")}</div>` : ""}
      <div class="opt-pills">
        <button type="button" class="${optCls(1)}" onclick="focusSlide4Option(1)">${tr("1. Първо Път А", "1. First Road A")}</button>
        <button type="button" class="${optCls(2)}" onclick="focusSlide4Option(2)">${tr("2. Първо Път Б", "2. First Road B")}</button>
        <button type="button" class="${optCls(3)}" onclick="focusSlide4Option(3)">${tr("3. Обход Б + А", "3. Bypass B + A")}</button>
      </div>
      <div class="table-wrap">
        <table class="sheet-table">
          <thead>
            <tr>
              <th>${tr("Вариант", "Option")}</th>
              <th class="num">${tr("Без болница", "Hospital Cut")}</th>
              <th class="num">${tr("Обходи C1", "Detour C1")}</th>
              <th class="num">${tr("Пълен моделиран разход (€)", "Comprehensive cost (€)")}</th>
              <th>${tr("Условна оценка", "Conditional Verdict")}</th>
            </tr>
          </thead>
          <tbody>
            ${econ.options.map((o) => `
              <tr class="${o.selectable ? "opt-row" : ""} ${o.opt === SELECTED_OPT ? "active-row" : ""}" ${o.selectable ? `onclick="focusSlide4Option(${o.opt})"` : ""}>
                <td><b>${esc(tr(o.name_bg, o.name_en))}</b></td>
                <td class="num ${o.cls}">
                  ${esc(tr(o.days_bg, o.days_en))}
                  <div class="bar-track"><div class="bar-fill" style="width:${o.barPct}%;background:${o.barColor}"></div></div>
                </td>
                <td class="num">${o.c1Ph == null ? tr("неизв.", "Unknown") : fmt(o.c1Ph)} ${tr("ч.ч.", "p-h")}</td>
                <td class="num"><b>${fmtEur(o.compEur)}</b></td>
                <td class="${o.cls}">${esc(tr(o.verdict_bg, o.verdict_en))}</td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
      <p class="econ-note">${tr(
        "Таблицата, банерът и оценката използват един и същ пълен разход: време, изолация, VOC, CO₂ и логистика. Сравнението е хипотетичен ремонтен план, не исторически разчет. C1 тук е максимален обход × трафик; картите по-долу използват OD допускания. Това са различни методи, не наблюдавани загуби.",
        "Table, banner and verdict use the same comprehensive cost: time, isolation, VOC, CO₂ and logistics. This is a hypothetical repair plan, not a historical ledger. C1 here uses maximum detour × traffic; the cards below use assumed OD shares. These are different methods, not observed losses."
      )}</p>
      <div class="econ-box">
        <b>${tr("Алтернативен разход и цена на закъснението:", "Opportunity Cost & Cost of Delay:")} ${optTitle}</b>
        <div class="econ-grid">
          <div class="econ-item good">
            <b>${tr("Какво печелим:", "What we gain:")}</b><br>
            ${esc(tr(activeOpt.gain_bg, activeOpt.gain_en))}
          </div>
          <div class="econ-item ${activeOpt.isLowerCost ? "warn" : "bad"}">
            <b>${tr("Алтернативен разход (какво губим):", "Opportunity cost (sacrificed):")}</b><br>
            ${esc(tr(activeOpt.sac_bg, activeOpt.sac_en))}
          </div>
        </div>
        <div class="econ-delay-row">
          <div><b>${tr("Цена на закъснението за +24 ч (+1 ден):", "Marginal cost of delay per +24 h (+1 day):")}</b></div>
          <div>• <b>${tr("Път А (Китен, +24 ч / +106.3 км):", "Road A (Kiten, +24 h / +106.3 km):")}</b> ${d.c1APhDay == null ? tr("трафикът е неизвестен", "traffic unknown") : `+${fmt(d.c1APhDay)} ${tr("ч.ч.", "p-h")} = <b>+${fmtEur(d.c1AEurDay)} / ${tr("ден", "day")}</b> (${fmtEur(d.c1AEurHour)} / ${tr("ч", "h")}, +${fmt(d.vehKmADay)} ${tr("авт.-км/д", "veh-km/d")})`}</div>
          <div>• <b>${tr("Път Б (Царево–Ахтопол, +24 ч):", "Road B (Tsarevo–Ahtopol, +24 h):")}</b> <b>+${fmt(d.c3BPhDay)} ${tr("ч.ч.", "p-h")}</b> ${tr("без болница", "cut off")} (${fmt(p.scaledPopB)} ${tr("души", "pop")}) + <b>+${fmtEur(d.isoBEurDay)} / ${tr("ден", "day")}</b> ${tr("Изолация (допускане)", "Assumed isolation cost")}${d.c1BBypassEurDay == null ? "" : ` (${tr("обход Б +7.54 км:", "Bypass B +7.54 km:")} +${fmt(d.c1BBypassPhDay)} ${tr("ч.ч.", "p-h")} = <b>+${fmtEur(d.c1BBypassEurDay)} / ${tr("ден", "day")}</b>)`}</div>
        </div>
        <div class="econ-note">
          <b>${tr("Директни разходи за ремонт:", "Direct repair costs:")}</b>
          ${tr("изключени от обхвата / фиксирани спрямо поредността; сравнението е условно спрямо зададените допускания", "excluded from scope / invariant to sequence; ranking is conditional on stated assumptions")} (VOT ${p.vot ?? "?"} €/ч, ${tr("изол.", "iso")} ${p.isoEurDayRate ?? "?"} €/д).
        </div>
      </div>
    </div>

    <div class="card">
      <div class="top">
        <b>${tr("Ефект върху хората по селища:", "People Affected by Settlement:")} ${optTitle}</b>
        <span class="label">${fmt(p.scaledPopB)} ${tr("души", "residents")}</span>
      </div>
      <div class="table-wrap" style="margin-top:8px">
        <table class="sheet-table">
          <thead>
            <tr>
              <th>${tr("Населено място", "Settlement")}</th>
              <th class="num">${tr("Жители", "Pop.")}</th>
              <th class="num">${tr("Норма", "Normal")}</th>
              <th>${tr("Болница / Дневна загуба (€)", "Hospital / Daily Loss (€)")}</th>
            </tr>
          </thead>
          <tbody>
            ${econ.settlements.map((s) => `
              <tr class="opt-row" onclick="focusSettlement(${s.lat}, ${s.lon})">
                <td><b>${esc(tr(s.bg, s.en))}</b></td>
                <td class="num">${fmt(s.scaledPop)}</td>
                <td class="num">${s.base} ${tr("мин", "min")}</td>
                <td>${sRowStatus(s)}</td>
              </tr>`).join("")}
          </tbody>
        </table>
      </div>
    </div>

    <details class="drawer" id="advEconDrawer" ${ADV_DRAWER_OPEN ? "open" : ""}>
      <summary>${tr("Разширен разчет и източници (VOC, CO₂, логистика)", "Extended Breakdown & Provenance (Fuel/VOC, CO₂, Logistics)")} <span>▾</span></summary>
      <div class="econ-delay-row">
        <div>
          <b>${tr("Пълен моделиран разчет за", "Extended indirect breakdown for")} ${optTitle}:</b>
          ${activeOpt.compEur == null
            ? tr("непълни входни данни (неизвестен общ разход)", "insufficient inputs (comprehensive total unknown)")
            : `${fmt(activeOpt.extraVehKm)} ${tr("авт.-км", "veh-km")} · ${tr("Базова C1+Изол:", "Core C1+Iso:")} ${fmtEur(activeOpt.totEur)} + ${tr("Гориво/VOC", "Fuel/VOC")} (${p.vocEurKm} €/km): ${fmtEur(activeOpt.fuelVocEur)} + CO₂ (${p.co2GPerKm} g/km @ ${p.carbonEurTonne} €/t, ${activeOpt.co2Tonnes} t): ${fmtEur(activeOpt.co2Eur)} + ${tr("Ав. логистика", "Relief logistics")} (${p.logEurPersonDay} €/d): ${fmtEur(activeOpt.logisticsEur)} = <b>${fmtEur(activeOpt.compEur)}</b>`}
        </div>
        ${swRate != null ? `<div class="muted">${tr(`Праг на превключване (Вар. 1 спрямо Вар. 3): ≈ ${swRate} €/човекоден изолация.`, `Model switching threshold (Option 1 vs Option 3): ≈ ${swRate} EUR/person/day isolation.`)}</div>` : ""}
        <div class="provenance-row">
          <span class="label">Observed</span> ${tr("OSM граф, маршрутни обходи (+106.3 / +7.54 км), болница и селища", "OSM graph, routed detours (+106.3 / +7.54 km), hospital & settlements")} ·
          <span class="label">Modelled</span> ${tr("C1 време, C3 изолация, гориво/VOC, CO₂ и логистика", "C1 time, C3 isolation, Fuel/VOC, CO₂ & relief logistics")} ·
          <span class="label">Assumed</span> ${tr(`трафик ${p.journeys ?? "неизв."} авт./д, VOT ${p.vot} €/ч, изол. ${p.isoEurDayRate} €/д`, `AADT ${p.journeys ?? "unknown"} veh/d, VOT ${p.vot} €/h, iso ${p.isoEurDayRate} €/d`)}
        </div>
      </div>
    </details>

    <details class="drawer" id="euSpaceDrawer" ${EU_SPACE_OPEN ? "open" : ""}>
      <summary>${tr("Космически прототип: Copernicus + макет Galileo + A* маршрутизация", "EU Space Prototype: Copernicus + Mock Galileo + A* Routing")} <span>▾</span></summary>
      <div class="eu-frontier-list">
        <div class="eu-frontier-item">
          <b>1. Copernicus &amp; GloFAS (${tr("Дунав, Черно море и Янтра / Габрово", "Danube, Black Sea & Yantra / Gabrovo")}):</b>
          ${tr("Входящи сигнали от CEMS/GloFAS и сателитни полигони (времето за сателитна снимка се отчита отделно).", "Upstream CEMS/GloFAS signals and flood extent feeds (satellite acquisition latency tracked separately).")}
        </div>
        <div class="eu-frontier-item">
          <b>2. Galileo HAS/OSNMA &amp; EWSS (${tr("само прототип / бъдеща цел", "prototype / future design target")}):</b>
          ${tr("В момента генерира само тестов макет на CAP 1.2 (status=Test) и симулирани следи; Galileo OSNMA/EWSS и Директива (ЕС) 2022/2557 са бъдещи проектни цели.", "Currently emits only mock CAP 1.2 (status=Test) and simulated map traces; Galileo HAS/OSNMA, live EWSS, and EU CER Directive 2022/2557 alignment are future design targets.")}
        </div>
        <div class="eu-frontier-item">
          <b>3. ${tr("Най-кратък път (A* / Dijkstra) и условна оценка:", "Shortest-Path Routing (A* / Dijkstra) & Conditional Ledger:")}</b>
          ${tr("A* е алгоритъм за най-кратък маршрут (еквивалентен на Dijkstra по време); икономическото сравнение зависи изцяло от зададените допускания.", "A* is a shortest-path routing algorithm (same travel times as Dijkstra); cost comparisons depend strictly on stated assumptions.")}
        </div>
      </div>
    </details>`;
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
  ++netReqSeq;
  map.closePopup();
  if (mode === "repair_jump") {
    activateTab("repair");
    if (!REPAIR && !repairLoading) await loadRepair(false);
    return;
  }
  clearRepair();
  ACTIVE_MODE = mode;
  SCEN_STATE.error = null;
  if (mode === "live") {
    SCEN_STATE.loading = false;
    SCEN_STATE.cost = null;
    SCEN_STATE.brief = null;
    try {
      await loadNetwork("burgas_south", true);
    } catch (error) {
      if (mySeq === scenReqSeq) {
        $("#situation").innerHTML = `<div class="card" role="alert">${esc(String(error))}</div>`;
      }
      return;
    }
    if (mySeq !== scenReqSeq) return;
    paintScenarioOverlay();
    updateLegend();
    renderSituation();
    renderAnalystTab();
    return;
  }
  updateLegend();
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
      value_of_time: Number(SCEN_STATE.s1Vot),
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
    const [costRes] = await Promise.all([
      fetch("/v1/costs/scenario", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...payload, include_brief: true }) }),
      netPromise,
    ]);
    if (mySeq !== scenReqSeq) return;
    if (!costRes.ok) {
      const error = await costRes.json();
      throw new Error(typeof error.detail === "string" ? error.detail : `HTTP ${costRes.status}`);
    }
    const costJson = await costRes.json();
    const briefJson = costJson.brief;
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
  const showEconInputs = ACTIVE_MODE === "s1";
  const econ = computeS1Economics();
  const leadText = ACTIVE_MODE === "live"
    ? tr(
        "Поток на живо за Южно Бургаско (АПИ, Copernicus, GloFAS, Meteoalarm). Кликнете върху мост на картата за 24 ч оценка.",
        "Live monitoring for Burgas South (Road Agency, Copernicus, GloFAS, Meteoalarm). Click any crossing on the map for a 24 h impact estimate."
      )
    : ACTIVE_MODE === "s2"
      ? tr(
          "Сценарий S2: горски пожар EMSR738 (Copernicus GRA). Затворените пътища са моделирани, не потвърдени на терен.",
          "S2 replay: EMSR738 wildfire footprint (Copernicus GRA). Road closures are modelled, not field-confirmed."
        )
      : tr(
          `Изберете Вариант 1, 2 или 3 в таблицата, за да видите ефекта върху ${fmt(econ.params.scaledPopB)} жители и цената на закъснението.`,
          `Select Option 1, 2 or 3 below to inspect how each action affects ${fmt(econ.params.scaledPopB)} residents and delay cost.`
        );
  return `
    <p class="lead-line">${leadText}</p>
    ${ACTIVE_MODE === "s1" ? `<div class="card">
      <b>${tr("S1: История и сценарий са различни", "S1: Historical evidence is not a closure simulation")}</b>
      <p class="econ-note">${tr(
        "5–7 септ. 2023: първоначално прекъсване; пълното затваряне на X027 е допускане (архивът описва ограничение над 12 t). 7–27 септ.: междинен маршрут през Царево; точните часове и ограничения не са установени. От 27 септ.: обявено отваряне на временния брод за всички МПС.",
        "5–7 Sept 2023: initial disruption; fully closing X027 is an assumption (the archive records a >12 t restriction). 7–27 Sept: interim routing through Tsarevo; exact availability and vehicle restrictions are unresolved. From 27 Sept: temporary ford announced to open to all vehicles."
      )}</p>
      <p class="econ-note">${tr(
        "БТА/АПИ потвърждава предходен транзит през Царево. 22 дни пълна изолация не са доказани. 4x4 пътищата в модела не са потвърденото историческо трасе. Населението зависи от избраната мрежа (основната не включва Резово).",
        "BTA/RIA confirms prior transit through Tsarevo. Twenty-two days of complete isolation are not established. Modelled 4x4 tracks are not the confirmed historical route. Population depends on the selected network (the base extract excludes Rezovo)."
      )} <a href="https://www.bta.bg/bg/news/bulgaria/oficial-messages/529197-api-izgraden-e-obhoden-pat-pri-razrusheniya-ot-navodneniyata-most-na-pat-iii-99" target="_blank" rel="noopener noreferrer">${tr("БТА/АПИ, 26.09.2023", "BTA/RIA, 26 Sept 2023")}</a></p>
    </div>` : ""}
    <div class="card">
      <div class="seg">
        <button id="modeLive" class="${ACTIVE_MODE === "live" ? "active" : ""}">${tr("На живо (АПИ)", "Live feeds")}</button>
        <button id="modeS1" class="${ACTIVE_MODE === "s1" ? "active" : ""}">${tr("S1: Царево (А и Б)", "S1: Tsarevo (A vs B)")}</button>
        <button id="modeGabrovo" class="${ACTIVE_MODE === "repair" ? "active" : ""}">${tr("Габрово: NACH", "Gabrovo: NACH")}</button>
        <button id="modeS2" class="${ACTIVE_MODE === "s2" ? "active" : ""}">${tr("S2: Пожар", "S2: Fire")}</button>
      </div>
      <details class="drawer" id="scenarioDrawer" ${DRAWER_OPEN ? "open" : ""}>
        <summary>${tr("Параметри на сценария и икономическа оценка", "Scenario parameters & economic valuation")} <span>▾</span></summary>
        <div class="form-row">
          <label style="display:flex;align-items:center;gap:6px;cursor:pointer">
            <input type="checkbox" id="toggleGalileo" ${SHOW_GALILEO ? "checked" : ""}>
            <span>${tr("Симулирани Galileo GNSS позиции на ремонтните екипи", "Simulated Galileo GNSS repair-crew traces")}</span>
          </label>
        </div>
        ${showEconInputs ? `
          <div class="form-row">
            <label>${tr("Трафик (допускане)", "Traffic (assumed)")}
              <select id="s1Traff">
                <option value="1000" ${SCEN_STATE.s1Journeys === "1000" ? "selected" : ""}>1,000 ${tr("авт./д", "veh/d")}</option>
                <option value="2500" ${SCEN_STATE.s1Journeys === "2500" ? "selected" : ""}>2,500 ${tr("авт./д", "veh/d")}</option>
                <option value="5000" ${SCEN_STATE.s1Journeys === "5000" ? "selected" : ""}>5,000 ${tr("авт./д", "veh/d")}</option>
                <option value="unknown" ${SCEN_STATE.s1Journeys === "unknown" ? "selected" : ""}>${tr("Неизвестен", "Unknown")}</option>
              </select>
            </label>
            <label>${tr("Сезон ×", "Season ×")} <input id="s1Season" type="number" min="1" max="5" step="0.5" value="${SCEN_STATE.s1Season}" style="width:58px"></label>
            <label>${tr("Време (€/ч)", "VOT (€/h)")} <input id="s1Vot" type="number" min="0" max="200" step="0.5" value="${SCEN_STATE.s1Vot}" style="width:64px"></label>
            <label>${tr("Изолация (€/д)", "Isolation (€/d)")} <input id="s1IsoEur" type="number" min="0" max="500" step="5" value="${SCEN_STATE.s1IsoEur}" style="width:64px"></label>
          </div>` : ""}
        ${ACTIVE_MODE === "s1" ? `
          <div class="form-row">
            <label>${tr("Проходимост", "Road passability")}
              <select id="s1Bound">
                <option value="burgas_south_rezovo" ${SCEN_STATE.s1Region === "burgas_south_rezovo" ? "selected" : ""}>${tr("Стандартни автомобили (Ахтопол–Резово изолирани)", "Standard vehicles (incl. Rezovo)")}</option>
                <option value="burgas_south_4x4_tracks" ${SCEN_STATE.s1Region === "burgas_south_4x4_tracks" ? "selected" : ""}>${tr("Временен обход 4x4 / понтон (@ 10 км/ч)", "Interim 4x4 bypass tracks (@ 10 km/h)")}</option>
                <option value="burgas_south_all_roads" ${SCEN_STATE.s1Region === "burgas_south_all_roads" ? "selected" : ""}>${tr("Всички проходими улици", "All drivable roads")}</option>
              </select>
            </label>
            <label>${tr("Продължителност", "Duration")}
              <select id="s1Dur">
                <option value="48" ${SCEN_STATE.s1Hours === 48 ? "selected" : ""}>${tr("48 ч (хипотеза)", "48 h (hypothetical)")}</option>
                <option value="528" ${SCEN_STATE.s1Hours === 528 ? "selected" : ""}>${tr("528 ч (стрес тест, не история)", "528 h (stress test, not history)")}</option>
              </select>
            </label>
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
  const applyEconUi = () => {
    fetchS1Compare();
    if (ACTIVE_MODE === "s1") runSelectedScenario();
  };
  $("#modeLive")?.addEventListener("click", () => selectMode("live"));
  $("#modeS1")?.addEventListener("click", () => selectMode("s1"));
  $("#modeGabrovo")?.addEventListener("click", () => selectMode("repair_jump"));
  $("#modeS2")?.addEventListener("click", () => selectMode("s2"));
  $("#scenarioDrawer")?.addEventListener("toggle", (e) => { DRAWER_OPEN = e.target.open; });
  $("#advEconDrawer")?.addEventListener("toggle", (e) => { ADV_DRAWER_OPEN = e.target.open; });
  $("#euSpaceDrawer")?.addEventListener("toggle", (e) => { EU_SPACE_OPEN = e.target.open; });
  $("#toggleGalileo")?.addEventListener("change", (e) => { SHOW_GALILEO = e.target.checked; paintGalileoLayer(); updateLegend(); });
  $("#s1Bound")?.addEventListener("change", (e) => { SCEN_STATE.s1Region = e.target.value; SELECTED_OPT = e.target.value === "burgas_south_4x4_tracks" ? 3 : 1; runSelectedScenario(); });
  $("#s1Dur")?.addEventListener("change", (e) => { SCEN_STATE.s1Hours = Number(e.target.value); runSelectedScenario(); });
  $("#s1Traff")?.addEventListener("change", (e) => { SCEN_STATE.s1Journeys = e.target.value; applyEconUi(); });
  $("#s1Season")?.addEventListener("change", (e) => { SCEN_STATE.s1Season = Math.min(5, Math.max(1, Number(e.target.value === "" ? 1 : e.target.value))); applyEconUi(); });
  $("#s1Vot")?.addEventListener("change", (e) => { SCEN_STATE.s1Vot = Math.min(200, Math.max(0, Number(e.target.value === "" ? 12.5 : e.target.value))); applyEconUi(); });
  $("#s1IsoEur")?.addEventListener("change", (e) => { SCEN_STATE.s1IsoEur = Math.min(500, Math.max(0, Number(e.target.value === "" ? 30 : e.target.value))); applyEconUi(); });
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

  const isSeveredC1 = c1.status === "severed_no_detour" || c1.unserved_demand === "total";
  const c1HeadlineText = isSeveredC1
    ? tr("— (прекъснат)", "— (severed)")
    : (c1.person_hours == null ? tr("Неизвестно", "Unknown") : fmt(c1.person_hours));
  const c1DetailText = isSeveredC1
    ? tr("— (прекъснат)", "— (severed)")
    : (c1.person_hours == null ? tr("Неизвестно", "Unknown") : `${fmt(c1.person_hours)} (P50 ${fmt(c1.p50)})`);
  const unservedBadgeHtml = (c1.unserved_demand && c1.unserved_demand !== "none")
    ? `<div class="act high">${esc(
        c1.blocked_journeys_per_day != null
          ? tr(
              `Моделът оценява ${fmt(c1.blocked_journeys_per_day)} неосъществени пътувания/ден (допускане; загубата не е оценена в C1)`,
              `Model estimates ${fmt(c1.blocked_journeys_per_day)} missed trips/day (assumed; loss not valued in C1)`,
            )
          : tr(
              "Маршрутът е прекъснат — броят е неизвестен (не са включени в C1)",
              "Route severed — number unknown (not included in C1)",
            )
      )}</div>`
    : "";
  const od = c1.od;
  const odTopPlaces = (od && Array.isArray(od.top_places_losing))
    ? od.top_places_losing.slice(0, 2).map((p) => p.place).filter(Boolean).join(", ")
    : "";
  const odLineHtml = (od && c1.c1_method === "od_gravity")
    ? `<div class="muted" style="margin:4px 0">${esc(
        tr(
          `${fmt(od.rerouted_trips_per_day)} пренасочени пътувания (ср. +${od.mean_detour_min} мин), ${fmt(od.unserved_trips_per_day)} прекъснати${odTopPlaces ? `; най-засегнати: ${odTopPlaces}` : ""}`,
          `${fmt(od.rerouted_trips_per_day)} trips rerouted (avg +${od.mean_detour_min} min), ${fmt(od.unserved_trips_per_day)} trips cut off${odTopPlaces ? `; most affected: ${odTopPlaces}` : ""}`,
        )
      )}</div>`
    : "";
  const methodRange = c1.method_range_person_hours;
  const methodHtml = methodRange
    ? `<div class="econ-note">${esc(tr(
        `Разлика между методите: ${fmt(methodRange.low)}–${fmt(methodRange.high)} ч.ч. (OD допускания и максимален обход). Не е доверителен интервал.`,
        `Method range: ${fmt(methodRange.low)}–${fmt(methodRange.high)} p-h (assumed OD and maximum-detour proxy). Not a confidence interval.`
      ))}</div>`
    : "";
  const gaps = Array.isArray(cost.data_gaps) ? cost.data_gaps : [];
  const gapsDrawerHtml = gaps.length
    ? `<details class="drawer"><summary>${tr("Липсващи данни и ограничения", "Data gaps & limitations")} (${gaps.length}) <span>▾</span></summary><ul style="margin:6px 0 0 18px">${gaps.map((g) => `<li class="muted">${esc(g)}</li>`).join("")}</ul></details>`
    : "";

  const kpiStrip = `
    <div class="kpis">
      <div class="kpi"><b>${esc(c1HeadlineText)}</b><small>${tr("C1 Обходи (ч.ч.)", "C1 Detour (p-h)")}</small></div>
      <div class="kpi"><b>${fmt(c3.people_isolated)}</b><small>${tr("Изолирани в модела", "Isolated in bound")}</small></div>
      <div class="kpi"><b>${fmt(cost.closed_edge_count)}</b><small>${tr("Затворени ребра", "Closed edges")}</small></div>
    </div>${unservedBadgeHtml}${odLineHtml}${methodHtml}`;

  const detailBlocks = `
    <div class="kpis">
      <div class="kpi wide">
        <b>${esc(c1DetailText)} ${tr("ч.ч.", "p-h")}</b>
        <small>${tr("Показател B / C1, диапазон P10–P90:", "Indicator B / C1, P10–P90:")} ${isSeveredC1 ? "—" : `${fmt(c1.p10)}–${fmt(c1.p90)}`} <span class="label">${esc(c1.label)}</span></small>
      </div>
      <div class="kpi wide">
        <b>${c3.person_hours == null ? esc(tr("Неизвестно", "Unknown")) : `${fmt(c3.person_hours)} ${tr("души × часове", "people × hours")}`}</b>
        <small>${tr("C3 базова оценка (не P50):", "C3 base estimate (not P50):")} ${fmt(c3.people_isolated)} ${tr("жители", "residents")} (${esc(c3.disconnected_settlements.join(", "))}). ${tr("Чувствителност към допусканията:", "Assumption sensitivity:")} P50 ${fmt(c3.p50)}, P10–P90 ${fmt(c3.p10)}–${fmt(c3.p90)}.</small>
      </div>
      ${c4.facilities_closed ? `<div class="kpi wide"><b>${fmt(c4.service_hours)}</b><small>C4: ${fmt(c4.facilities_closed)} ${tr("обекта", "facilities")}</small></div>` : ""}
      <div class="kpi"><b>${fmt(c2.life_critical_people)}</b><small>C2 T1 (&gt;30m)</small></div>
      <div class="kpi"><b>${fmt(c5.population_displaced)}</b><small>${tr("C5 Жители в полигона (модел)", "C5 Residents in footprint (modelled)")}</small></div>
      <div class="kpi"><b>${fmt(cost.closed_edge_count)}</b><small>${tr("Затворени ребра", "Closed edges")}</small></div>
    </div>
    ${unservedBadgeHtml}${odLineHtml}${methodHtml}${gapsDrawerHtml}
    ${ov.interim_route ? `<div class="card"><b>${tr("Обходен маршрут:", "Interim route:")}</b> ${esc(ov.interim_route.label)}</div>` : ""}
    <div class="card">
      <b>${tr("Обяснима обосновка", "Deterministic Briefing")}</b>
      <span class="pill st-${brief.confidence === "high" ? "reopened" : brief.confidence === "medium" ? "suspected" : "reported"}">${esc(brief.confidence)}</span>
      <p style="margin:6px 0">${esc(brief.narrative)}</p>
      ${(brief.priority_actions || []).map((a) => `<div class="act high"><b>${esc(a.action)}</b><br><span class="muted">${esc(a.reason)} (${esc((a.evidence_ids || []).join(", "))})</span></div>`).join("")}
    </div>
    <div class="table-wrap">
      <table><tr><th>${tr("Ниво", "Tier")}</th><th>${tr("Праг", "Threshold")}</th><th>${tr("Над прага", "Lose access")}</th><th>${tr("Изолирани", "Isolated")}</th></tr>
        ${tiers.map((t) => `<tr><td>${esc(t.label)}</td><td>${t.threshold_min} min</td><td>${t.people_losing_access == null ? esc(tr("неизвестно", "unknown")) : fmt(t.people_losing_access)}</td><td>${t.people_isolated == null ? esc(tr("неизвестно", "unknown")) : fmt(t.people_isolated)}</td></tr>`).join("")}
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
        <summary>${tr("Детайли на модела, нива C1–C5 и допускания", "Detailed metrics (C1–C5), tiers & assumptions")} <span>▾</span></summary>
        ${kpiStrip}${detailBlocks}
      </details>`;
  }
  return `${detailBlocks}<p class="muted" style="margin-top:8px">${(cost.attribution || []).map(esc).join("; ")}</p>`;
}

// ---------------------------------------------------------------- panels
const evHtml = (e) => {
  const href = safeUrl(e.ref);
  return `<div class="ev ${esc(e.confidence)}"><b>${esc(e.source)}</b> (${esc(e.kind.replace(/_/g, " "))})
  <span class="label">${esc(e.confidence)}</span>${e.stale ? ' <span class="label">stale</span>' : ""}${e.trigger ? ` <span class="label" title="wording that triggered the hazard gate">“${esc(e.trigger)}”</span>` : ""}<br>
  ${esc(e.note)}<br><span class="muted">${local(e.observed_at)}${e.valid_until ? ", valid until " + local(e.valid_until) : ""}${href ? ` <a href="${esc(href)}" target="_blank" rel="noopener noreferrer">source</a>` : ""}</span></div>`;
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
  const totalSources = (s.sources || []).length;
  const okSources = (s.sources || []).filter((src) => src.status === "ok").length;
  const pollingOff = s.polling === false;
  const anyActive = (c.confirmed || 0) + (c.reported || 0) + (c.suspected || 0) > 0;
  $("#situation").innerHTML = scenarioBarHtml() + `
    <div class="card">
      <div class="top">
        <b>${tr("Статус на емисиите на живо (Южно Бургаско)", "Live Feed Status (Burgas South)")}</b>
        <span class="pill ${pollingOff ? "" : okSources > 0 ? "on" : "off"}">${pollingOff ? tr("Локално · емисиите са изключени", "Local · polling disabled") : `${okSources}/${totalSources} ${tr("активни", "ok")}`}</span>
      </div>
      <div class="muted" style="margin-top:4px;font-size:12px">
        ${tr("Последно обновяване:", "Last updated:")} ${ago(s.generated_at)} ·
        <a href="#" id="liveToSources">${tr("Виж източниците", "Inspect feeds")}</a>
      </div>
    </div>
    <div class="kpis">
      <div class="kpi"><b style="color:${COLORS.confirmed}">${c.confirmed}</b><small>${tr("потвърдени", "confirmed")}</small></div>
      <div class="kpi"><b style="color:${COLORS.reported}">${c.reported}</b><small>${tr("вероятни", "reported")}</small></div>
      <div class="kpi"><b style="color:${COLORS.suspected}">${c.suspected}</b><small>${tr("предполагаеми", "suspected")}</small></div>
    </div>
    <div class="kpis">
      <div class="kpi"><b>${m ? fmt(m.population_disconnected) : 0}</b><small>${tr("изолирани (на живо)", "cut off (live)")}</small></div>
      <div class="kpi"><b id="isoClock">${x.isolation ? fmt(x.isolation.person_hours) : 0}</b><small>${tr("ч.ч. изолация", "isolation p-h")}</small></div>
      <div class="kpi"><b id="detourClock">–</b><small>${tr("ч.ч. обходи", "detour p-h")}</small></div>
    </div>
    ${x.inspection_voi && x.inspection_voi.top_to_inspect ? `<div class="card"><b>${tr("Провери първо (VOI)", "Inspect first (VOI)")}:</b> ${esc(x.inspection_voi.candidates[0].name)} <span class="label">${tr("очакван ефект", "expected impact")} ${fmtEur(x.inspection_voi.candidates[0].evpi_eur || x.inspection_voi.candidates[0].expected_daily_consequence_eur)}</span></div>` : ""}
    ${x.actions.length
      ? `<div class="card"><b>${tr("Активни действия на живо", "Active live actions")}</b><div style="margin-top:6px">${x.actions.map((a) => `<div class="act ${esc(a.priority)}"><b>${esc(a.priority)}</b>: ${esc(a.text)}</div>`).join("")}</div></div>`
      : `<div class="card">
          <b>${pollingOff || okSources === 0 ? tr("Състоянието на пътищата не е проверено", "Current road status is unverified") : anyActive ? tr("Няма препоръчани спешни действия", "No immediate actions triggered") : tr("Няма активни пътни прекъсвания на живо", "No active road closures in live feeds")}</b>
          <p class="muted" style="margin:6px 0">${pollingOff || okSources === 0 ? tr(
            "Няма актуално потвърждение от емисиите. Нулевите броячи не доказват отворени или безопасни пътища. Използвайте S1/S2 за локална демонстрация.",
            "No current feed confirmation is available. Zero counters do not establish that roads are open or safe. Use S1/S2 for the local demo."
          ) : tr(
            "Емисиите на живо (АПИ, Copernicus, GloFAS, Meteoalarm) в момента не отчитат потвърдени затворени мостове в Южно Бургаско. Можете да кликнете на всеки мост на картата за 24 ч симулация или да отворите историческия казус S1: Царево (2023).",
            "Live feeds (Road Agency, Copernicus, GloFAS, Meteoalarm) currently report no confirmed closed bridges in Burgas South. Click any crossing on the map for a 24 h simulation, or open the historical S1: Tsarevo (2023) case study."
          )}</p>
          <div class="ops">
            <button type="button" id="openS1FromLive" class="primary-btn">${tr("Отвори казус S1: Царево (А и Б)", "Open S1: Tsarevo case study")}</button>
            <button type="button" id="openGabrovoFromLive" class="ghost">${tr("Отвори Габрово: NACH", "Open Gabrovo: NACH")}</button>
          </div>
        </div>`}`;
  bindScenarioControls();
  $("#liveToSources")?.addEventListener("click", (e) => { e.preventDefault(); activateTab("sources"); });
  $("#openS1FromLive")?.addEventListener("click", () => selectMode("s1"));
  $("#openGabrovoFromLive")?.addEventListener("click", () => selectMode("repair_jump"));
  tick();
}

function renderIncidents() {
  if (!SNAP) return;
  const s = SNAP, nIncEl = $("#nInc");
  if (nIncEl) nIncEl.textContent = s.incidents.length || "";
  const intro = `<div class="tab-intro">
    <b>${tr("Потвърдено / Вероятно / Предполагаемо", "Confirmed / Reported / Suspected")}</b>:
    ${tr("Сателитната маска маркира риск (Предполагаемо). Пълно затваряне става Потвърдено при запис от АПИ или проверка от терен.", "Satellite masks flag risk (Suspected). Full closure requires official road-agency confirmation or field verification.")}
  </div>`;
  const card = (i, closed) => `<div class="card"><div class="top"><b>${esc(i.name)}</b><span class="pill st-${esc(i.status)}">${esc(i.status)}</span></div>
    <span class="muted">${esc(i.crossing)}, opened ${local(i.opened_at)}${i.failed_at ? ", failed " + local(i.failed_at) : ""}${closed ? ", closed " + local(i.closed_at) : ""}</span>
    <div><b>${esc(i.rule)}</b></div>${(i.evidence || []).map(evHtml).join("")}${closed ? "" : opsButtons(i.crossing)}</div>`;
  $("#incidents").innerHTML = intro +
    (s.incidents.length ? s.incidents.map((i) => card(i, false)).join("") : `<p class="muted">${tr("Няма отворени инциденти.", "No open incidents.")}</p>`) +
    (s.recent_closed.length ? `<h3>${tr("Скоро приключени (14 дни)", "Recently resolved (14 days)")}</h3>` + s.recent_closed.map((i) => card(i, true)).join("") : "");
}

function renderSources() {
  if (!SNAP) return;
  const color = { ok: "#27b660", degraded: "#d4a116", error: "#d43333", pending: "#64758a", not_configured: "#475569" };
  const intro = `<div class="tab-intro">
    <b>${tr("Официални източници (Copernicus, АПИ, GloFAS)", "Official Data Feeds (Copernicus, Road Agency, GloFAS)")}</b>:
    ${tr("Времето за сателитно наблюдение (минути до часове) се отчита отделно от мрежовото изчисление (милисекунди).", "Satellite acquisition latency (minutes to hours) is tracked separately from network computation (milliseconds).")}
  </div>`;
  $("#sources").innerHTML = intro + `<div class="table-wrap"><table class="sheet-table"><tr><th>${tr("Източник", "Source")}</th><th>${tr("Състояние", "Status")}</th><th>${tr("Проверен", "Checked")}</th><th class="num">${tr("Сигнали", "Signals")}</th></tr>
    ${SNAP.sources.map((h) => `<tr><td><b>${esc(h.source)}</b></td>
    <td><span class="dot" style="background:${color[h.status] || "#64758a"}"></span>${esc(h.status.replace("_", " "))}</td>
    <td>${ago(h.last_ok)}</td><td class="num">${h.signals} (${h.matched})</td></tr>
    ${h.last_error ? `<tr><td colspan="4" class="muted">${esc(h.last_error)}</td></tr>` : ""}`).join("")}</table></div>
    <p class="muted op-only">Database: ${esc(SNAP.database.kind)} (${SNAP.database.ok ? "ok" : "fallback"}). Snapshot v${SNAP.version}, <a href="/v1/raw" target="_blank" rel="noopener">/v1/raw</a>.</p>`;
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
    `<option value="${esc(c.id)}" ${c.id === prevCid ? "selected" : ""}>${esc(c.id)}: ${esc(c.name)}</option>`
  ).join("");
  $("#analyst").innerHTML = `
    <div class="tab-intro">
      <b>${tr("Обяснима обосновка и защита от двойно броене", "Explainability & Anti-Double-Counting Rules")}</b>:
      ${tr("Обходите (C1), достъпът до болница (C3) и затворените обекти (C4) са строго разделени без припокриване.", "Detour cost (C1), hospital isolation (C3), and service outages (C4) are separated cleanly without double counting.")}
    </div>
    <div class="card">
      <div class="ops">
        <button id="anTabS1">${tr("S1: Наводнение Царево", "S1: Tsarevo Flood")}</button>
        <button id="anTabS2">${tr("S2: Пожар EMSR738", "S2: Wildfire EMSR738")}</button>
        <button id="anTabLive">${tr("На живо", "Live")}</button>
      </div>
      <div class="form-row" style="margin-top:8px;padding-top:8px;border-top:1px solid var(--line)">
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
  updateConnectionStatus();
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

function updateConnectionStatus() {
  const badge = $("#live");
  badge.className = `pill ${streamConnected && SNAP?.polling !== false ? "on" : streamConnected ? "" : "off"}`;
  badge.textContent = !streamConnected ? tr("Свързване…", "Reconnecting…")
    : SNAP?.polling === false ? tr("Локално демо", "Local replay") : tr("На живо", "Live");
}

function connect() {
  const es = new EventSource("/v1/stream");
  es.addEventListener("open", () => { streamConnected = true; updateConnectionStatus(); });
  es.addEventListener("situation", (m) => { lastMsg = Date.now(); SNAP = JSON.parse(m.data); render(); });
  es.addEventListener("event", () => { lastMsg = Date.now(); });
  es.addEventListener("error", () => { streamConnected = false; updateConnectionStatus(); });
}
setInterval(async () => {
  if (streamConnected) return;
  try { SNAP = await (await fetch("/v1/situation")).json(); render(); } catch (e) { /* offline */ }
}, 30000);

// ---------------------------------------------------------------- repair order (Gabrovo + live weight sliders w1, w2, w3)
let REPAIR = null, REPAIR_CACHE = null, repairLayer = null, nachLayer = null, repairAll = false, repairError = null, repairLoading = false, repairReqSeq = 0;
const REPAIR_REGION = "gabrovo";
const DEPTH_COLORS = { shallow: "#9cc3fa", moderate: "#3872c8", deep: "#1c3658", unknown: "#68a2f8" };
const stepColor = (n) => (n <= 10 ? "#d43333" : n <= 30 ? "#e5711c" : "#d4a116");

function clearRepair() {
  repairReqSeq++;
  repairLoading = false;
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
  const mySeq = ++repairReqSeq;
  scenReqSeq++;
  repairLoading = true; repairError = null; renderRepairTab();
  try {
    if (!force && REPAIR_CACHE) {
      REPAIR = REPAIR_CACHE;
    } else {
      const r = await fetch(`/v1/priority?region=${REPAIR_REGION}`);
      if (!r.ok) {
        let msg = r.statusText;
        try { msg = (await r.json()).detail || msg; } catch (_) { /* non-json */ }
        throw new Error(msg);
      }
      REPAIR_CACHE = await r.json();
      REPAIR = REPAIR_CACHE;
    }
    if (mySeq !== repairReqSeq) return;
    ACTIVE_MODE = "repair";
    ACTIVE_REGION = REPAIR_REGION;
    SCEN_STATE.cost = null; SCEN_STATE.brief = null;
    map.closePopup();
    if (networkLayer) { networkLayer.remove(); networkLayer = null; }
    if (settlementLayer) { settlementLayer.remove(); settlementLayer = null; }
    if (scenarioLayer) { scenarioLayer.remove(); scenarioLayer = null; }
    if (s1VisualLayer) { s1VisualLayer.remove(); s1VisualLayer = null; }
    paintRepair(true);
    paintGalileoLayer();
    updateMapBanner();
    updateLegend();
    renderSituation();
    renderAnalystTab();
  } catch (err) {
    if (mySeq === repairReqSeq) repairError = String(err);
  } finally {
    if (mySeq === repairReqSeq) { repairLoading = false; renderRepairTab(); }
  }
}

function paintRepair(fit = false) {
  if (!REPAIR) return;
  [repairLayer, nachLayer].forEach((l) => l && l.remove());
  repairLayer = L.layerGroup().addTo(map);
  nachLayer = L.layerGroup();
  const hz = REPAIR.hazard;
  const { rows } = computeWeightedSequence();
  const stepByUnit = {};
  rows.forEach((r) => { stepByUnit[r.unit] = r.step; });

  const floodGeo = L.geoJSON(hz.geometry, {
    interactive: false,
    style: (f) => ({ color: DEPTH_COLORS[f.properties.depth_class] || "#68a2f8", weight: 0, fillColor: DEPTH_COLORS[f.properties.depth_class] || "#68a2f8", fillOpacity: 0.32 }),
  }).addTo(repairLayer);

  const unitBounds = [];
  REPAIR.units.forEach((u) => {
    const st = stepByUnit[u.id] || u.greedy_step;
    const col = stepColor(st);
    L.polyline(u.shape, { interactive: false, color: "#0e151e", weight: 8, opacity: 0.65 }).addTo(repairLayer);
    const seg = L.polyline(u.shape, { color: col, weight: 5, opacity: 0.95 })
      .bindTooltip(
        `<b>#${st} ${esc(u.name)}</b><br>${fmt(u.cost_eur)} € · ${u.time_days} ${tr("д", "d")} · B ${(u.share_b * 100).toFixed(0)}% / C ${(u.share_c * 100).toFixed(0)}% / A ${(u.share_a * 100).toFixed(0)}%`,
        { sticky: false }
      )
      .on("mouseover", function () { this.setStyle({ weight: 8, opacity: 1 }); this.bringToFront(); })
      .on("mouseout", function () { this.setStyle({ weight: 5, opacity: 0.95 }); })
      .on("click", () => openRepairUnit(u.id))
      .addTo(repairLayer);
    unitBounds.push(seg.getBounds());
  });
  REPAIR.nach_top_segments.forEach((s) => L.polyline(s.shape, { color: "#7c3aed", weight: 3.5, dashArray: "4 5" })
    .bindTooltip(`NACH ${s.nach} · ${esc(s.road)}`, { sticky: false }).addTo(nachLayer));

  if (fit) {
    const fg = unitBounds.length ? L.latLngBounds(unitBounds[0]) : null;
    unitBounds.forEach((b) => fg && fg.extend(b));
    if (fg && fg.isValid()) map.fitBounds(fg.pad(0.15));
    else if (floodGeo.getBounds().isValid()) map.fitBounds(floodGeo.getBounds().pad(0.15));
  }
}

function openRepairUnit(id) {
  const u = REPAIR.units.find((x) => x.id === id), s = u.sensitivity;
  const html = `<b>#${u.greedy_step} ${esc(u.name)}</b><br>
    <span class="muted">${esc(u.id)}, ${fmt(u.length_m)} m closed</span><br>
    B ${(u.share_b * 100).toFixed(1)}%, C ${(u.share_c * 100).toFixed(1)}%, A ${(u.share_a * 100).toFixed(1)}%<br>
    ${fmt(u.cost_eur)} EUR, ${u.time_days} d (Monte Carlo P10–P90: ${s.rank_p10}–${s.rank_p90})`;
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
  return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" role="img" aria-label="Remaining harm"><polyline points="${pts}" fill="none" stroke="#3872c8" stroke-width="1.5"/></svg>
    <div class="muted">${tr("Оставаща вреда за", "Remaining harm over")} ${fmt(maxDay)} ${tr("дни", "days")}</div>`;
}

function renderRepairTab() {
  const box = $("#repair");
  if (!box) return;
  if (!REPAIR) {
    box.innerHTML = `
      <div class="tab-intro">
        <b>${tr("Регионален модел за приоритет (Габрово, NACH)", "Regional Repair Priority (Gabrovo, NACH)")}</b>:
        ${tr("187 наводнени участъка, подредени по P_s = (w1*dL + w2*dA + w3*NACH) / ресурс.", "187 flood-damaged sections ranked by P_s = (w1*dL + w2*dA + w3*NACH) / effort.")}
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
        <b>${tr("Интерактивни тегла (w1, w2, w3):", "Interactive Weights (w1, w2, w3):")}</b>
        <div class="w-row"><label for="wSliderB">w1 B (${tr("Обходи", "Detour")})</label><input id="wSliderB" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.b}"><span class="w-val">${(wNorm.b * 100).toFixed(0)}%</span></div>
        <div class="w-row"><label for="wSliderC">w2 C (${tr("Болница", "Hospital")})</label><input id="wSliderC" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.c}"><span class="w-val">${(wNorm.c * 100).toFixed(0)}%</span></div>
        <div class="w-row"><label for="wSliderA">w3 A (NACH)</label><input id="wSliderA" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.a}"><span class="w-val">${(wNorm.a * 100).toFixed(0)}%</span></div>
      </div>
      <div class="ops">
        <button id="wResetBtn" class="ghost">${tr("Базови (40/40/20)", "Reset (40/40/20)")}</button>
        <button id="repairReload" class="ghost">${tr("Презареди", "Reload")}</button>
        <label style="display:flex;align-items:center;gap:4px;font-size:12px"><input type="checkbox" id="repairNach" ${shown ? "checked" : ""}> ${tr("Топ NACH", "NACH top")}</label>
      </div>
    </div>
    <div class="kpis">
      <div class="kpi"><b>${fmt(t.repair_sections)}</b><small>${t.closed_km} km</small></div>
      <div class="kpi"><b>${(t.cost_eur / 1e6).toFixed(1)} M EUR</b><small>${tr("ремонт", "cost")}</small></div>
      <div class="kpi"><b>${fmt(t.people_without_life_critical_access_at_start)}</b><small>${tr("без болница", "cut off")}</small></div>
    </div>
    <div class="card">${repairCurveSvg(REPAIR.curve)}</div>
    <div class="provenance-row" style="margin:6px 0 8px">
      <span><span class="dot" style="background:#d43333"></span>${tr("#1–10 критични", "#1–10 top")}</span>
      <span><span class="dot" style="background:#e5711c"></span>${tr("#11–30 високи", "#11–30 high")}</span>
      <span><span class="dot" style="background:#d4a116"></span>${tr("#31+ стандартни", "#31+ standard")}</span>
      <span class="muted">${tr("Кликнете ред за фокус на картата", "Click a row to zoom on map")}</span>
    </div>
    <div class="table-wrap">
      <table class="sheet-table"><tr><th>#</th><th>${tr("Участък", "Section")}</th><th class="num">F</th><th class="num">${tr("Ремонт EUR", "Cost EUR")}</th><th class="num">${tr("Дни", "Days")}</th></tr>
        ${rows.map((r) => {
          const deltaStr = r.rank_delta > 0 ? ` <span style="color:#27b660">+${r.rank_delta}</span>` : r.rank_delta < 0 ? ` <span style="color:#e5711c">${r.rank_delta}</span>` : "";
          const hospBadge = r.hosp_cut ? ` <span class="badge-hosp">${tr("Болница", "Hospital")}</span>` : "";
          return `<tr class="opt-row" onclick="repairFocus('${esc(r.unit)}')"><td><span class="dot" style="background:${stepColor(r.step)}"></span><b>${r.step}</b>${deltaStr}</td><td>${esc(r.name)}${hospBadge}</td><td class="num">${r.F.toFixed(3)}</td>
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
fetchS1Compare();
loadNetwork("burgas_south", true).then(connect).catch((error) => {
  $("#situation").innerHTML = `<div class="card" role="alert">${esc(String(error))} · ${tr("Презаредете страницата.", "Reload the page to retry.")}</div>`;
});
