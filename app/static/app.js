"use strict";
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
// fetch JSON; throws with the server's message on a non-2xx answer
async function getJson(url, opts) {
  const r = await fetch(url, opts);
  let body = null;
  try { body = await r.json(); } catch (_) { /* non-JSON error page */ }
  if (!r.ok) throw new Error(typeof body?.detail === "string" ? body.detail : `HTTP ${r.status}`);
  return body;
}
const postJson = (url, payload, headers = {}) =>
  getJson(url, { method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(payload) });
const safeUrl = (v) => (/^https?:\/\//i.test(String(v ?? "").trim()) ? String(v).trim() : "");
const locale = () => (LANG === "bg" ? "bg-BG" : "en-GB");
const fmtNum = (n) => {
  const v = Math.round(n);
  try { return v.toLocaleString(locale(), { useGrouping: "always" }); }
  catch (_) { return v.toLocaleString(locale()); }
};
const fmt = (n) => (n == null ? "–" : fmtNum(n));
const fmtEur = (n) => (n == null ? tr("Неизвестно", "Unknown") : `${fmtNum(n)} €`);
const fmtShortEur = (n) => {
  if (n == null) return "?";
  const a = Math.abs(n);
  if (a >= 1e6) return `${(n / 1e6).toFixed(2)}M €`;
  if (a >= 1e3) return `${Math.round(n / 1e3)}k €`;
  return `${fmtNum(n)} €`;
};
const statusLabel = (st) => ({
  normal: tr("нормално", "normal"), suspected: tr("предполагаемо", "suspected"), reported: tr("вероятно", "reported"),
  confirmed: tr("потвърдено", "confirmed"), reopened: tr("отворено отново", "reopened"), cleared: tr("изчистено", "cleared"),
}[st] || st);
// Colours come from the CSS tokens in style.css; Leaflet needs resolved values for SVG attributes
const ROOT_CSS = getComputedStyle(document.documentElement);
const tok = (name) => ROOT_CSS.getPropertyValue(`--${name}`).trim();
const C = Object.fromEntries(["bg", "line", "muted", "ok", "normal", "suspected", "reported", "confirmed", "hospital", "hospital-line",
  "facility", "facility-line", "nach", "track", "off", "paper", "accent-bright", "accent-soft", "accent-active-bg"].map((k) => [k, tok(k)]));
const COLORS = { normal: C.normal, suspected: C.suspected, reported: C.reported, confirmed: C.confirmed };
const ago = (iso) => {
  if (!iso) return tr("никога", "never");
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  const [n, unit] = s < 90 ? [s, tr("с", "s")] : s < 5400 ? [s / 60, tr("мин", "min")] : s < 172800 ? [s / 3600, tr("ч", "h")] : [s / 86400, tr("д", "d")];
  return tr(`преди ${Math.round(n)} ${unit}`, `${Math.round(n)} ${unit} ago`);
};
const local = (iso) => (iso ? new Date(iso).toLocaleString(locale(), { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "–");

let LANG = sessionStorage.getItem("rw_lang") || "bg"; // "bg" | "en"
const tr = (bg, en) => (LANG === "bg" ? bg : en);
// API lists stay canonical English; parallel *_bg lists are shown only when they align item-for-item.
const trList = (bg, en) => {
  const base = Array.isArray(en) ? en : [];
  return LANG === "bg" && Array.isArray(bg) && bg.length === base.length ? bg : base;
};
// Display-only Bulgarian labels for stable API codes (tiers, statuses, owners, units); unknown values pass through.
const BG_TERMS = {
  "Life-critical": "Жизненоважни", Essential: "Основни", "Community / economic": "Общностни / икономически",
  Modelled: "Моделирано", "Partial (modelled)": "Частично (моделирано)", Assumed: "Допускане", Unknown: "Неизвестно",
  team: "екип", source: "източник", user: "потребител",
  crossing_traffic: "трафик по мост", journeys: "въведен трафик", road_class_default: "типов трафик по клас път", unknown: "неизвестен",
  ok: "наред", degraded: "частично", stale: "остарели", error: "грешка", pending: "изчакване", not_configured: "не е конфигуриран",
  "Road agency (DATEX II)": "Пътна агенция (DATEX II)", "Flood extent (GFM / CEMS)": "Обхват на наводнение (GFM / CEMS)",
  "OSM population tags": "OSM данни за население",
  minutes: "минути", dimensionless: "безразмерно", metres: "метра", people: "души", multiplier: "множител",
  "people/vehicle": "души/автомобил", "vehicles/day": "автомобила/ден", "1/min": "1/мин", draws: "извадки", integer: "цяло число",
  "multiplier range": "диапазон на множителя", "EUR/person-hour": "€/човекочас", "EUR/person/day": "€/човек/ден",
  "EUR/vehicle-km": "€/авт.-км", "gCO2/vehicle-km": "gCO2/авт.-км", "EUR/tCO2": "€/tCO2",
  closure: "затваряне", report: "сигнал от терен", warning: "предупреждение", exposure: "прогнозна експозиция",
  inundation: "наблюдавано наводнение", hazard_on_road: "опасност на пътя", restriction: "ограничение", incident: "инцидент",
  planned: "планирано", chronic: "дълготрайно ограничение", aoi: "зона на картографиране",
  critical: "критично", high: "високо", medium: "средно", operator: "оператор", automatic: "автоматично", Operator: "Оператор",
  official: "официален", observed: "наблюдаван", modelled: "моделиран",
};
const trTerm = (s) => (LANG === "bg" && typeof s === "string" && Object.prototype.hasOwnProperty.call(BG_TERMS, s) ? BG_TERMS[s] : s);
// Fusion rules (app/fusion.py) by stable F-code; mirrors RULE_BG in app/i18n_bg.py.
const BG_RULES = {
  F1: "F1 запис за затваряне или потвърждение от оператор",
  F2: "F2 наблюдавано наводнение или повреда на пътя + независим източник",
  F3: "F3 единичен наблюдаван / официален признак за повреда",
  F4: "F4 само ранно предупреждение или контекст",
  F5: "F5 няма активни данни",
};
const trRule = (r) => {
  const m = LANG === "bg" && typeof r === "string" ? /^(F\d)\b/.exec(r) : null;
  return m && BG_RULES[m[1]] ? BG_RULES[m[1]] : r;
};

let NET = null, SNAP = null, SNAP_STALE = false, SNAP_ERROR = null, SNAP_FETCHED_AT = null;
let S1_PHASES = null, S1_PHASES_ERROR = null;
let markers = {}, networkLayer = null, settlementLayer = null, scenarioLayer = null, s1VisualLayer = null, hoverHaloLayer = null;
const NET_CACHE = {};
const SCEN_CACHE = {};
const COMPARE_CACHE = {};
let netReqSeq = 0, scenReqSeq = 0, compareReqSeq = 0, repairPlanSeq = 0, voiReqSeq = 0;
let ACTIVE_MODE = "live"; // "live" | "s1" | "s2" | "repair" | "custom"
let ACTIVE_REGION = "burgas_south";
let DRAWER_OPEN = false;
let ADV_DRAWER_OPEN = false;
let SETTLE_DRAWER_OPEN = false;
let DETAIL_DRAWER_OPEN = false;
let PROOF_DRAWER_OPEN = false;
let WHY_KEY = null;
let REPAIR_WEIGHTS_OPEN = false;
let SELECTED_OPT = 1; // 1 = First Road A, 2 = First Road B, 3 = Temporary bypass B + A
let WEIGHTS = { b: 0.4, c: 0.4, a: 0.2 };
let APP_BOUNDS = {
  hours: { min: 0, exclusive_min: true, max: 2160 },
  journeys: { min: 0, max: 200000 },
  journeys_a: { min: 0, max: 200000 },
  occupancy: { min: 1, max: 5 },
  seasonal_multiplier: { min: 1, max: 5 },
  value_of_time: { min: 0, max: 200 },
  value_of_time_eur: { min: 0, max: 200 },
  daily_isolation_eur_per_person: { min: 0, max: 500 },
  repair_days_a: { min: 0.5, max: 90 },
  repair_days_b: { min: 0.5, max: 90 },
  bypass_days_b: { min: 0.5, max: 90 },
  stock_depletion_threshold_days: { min: 0, max: 90 },
  stock_depletion_multiplier: { min: 1, max: 5 },
  bypass_setup_eur: { min: 0, max: 50000000 },
  crews: { min: 1, max: 10 },
  budget_eur: { min: 0, max: 500000000 },
};
const boundOf = (k, fbMin, fbMax) => {
  const b = APP_BOUNDS?.[k];
  return {
    min: b && b.min != null ? Number(b.min) : fbMin,
    max: b && b.max != null ? Number(b.max) : fbMax,
    exclusiveMin: Boolean(b?.exclusive_min),
  };
};
let SCEN_STATE = {
  s1Region: "burgas_south_rezovo",
  s1Hours: 48,
  s1Journeys: "2500",
  s1Season: 1.0,
  s1Vot: 12.5,
  s1IsoEur: 30,
  s1BypassEur: 0,
  s1DaysA: 3,
  s1DaysB: 6,
  s1BypassDays: 1,
  s1StockDay: 0,
  s1StockMult: 1.5,
  s2Season: 1.0,
  closureReports: {},
  inputWarning: null,
  repairHospFirst: false,
  repairSearch: "",
  repairOnlyHosp: false,
  repairCrews: 1,
  repairBudgetM: "",
  repairPlan: null,
  repairPlanLoading: false,
  repairPlanError: null,
  repairPlanAt: null,
  voiResult: null,
  voiLoading: false,
  voiError: null,
  uploadLoading: false,
  uploadError: null,
  uploadRequest: null,
  compare: null,
  compareLoading: false,
  compareError: null,
  compareAt: null,
  dynCompare: null,
  dynLoading: false,
  dynError: null,
  dynCompareAt: null,
  cost: null,
  brief: null,
  costAt: null,
  loading: false,
  error: null,
  verifyResult: null,
  verifyError: null,
  verifyLoading: false,
  calResult: null,
  calError: null,
  calLoading: false,
  calText: "X027: 2500, X045: 1000",
};

const S1_PRESETS = {
  standard: { s1Journeys: "2500", s1Season: 1.0, s1Vot: 12.5, s1IsoEur: 30, s1BypassEur: 0, s1DaysA: 3, s1DaysB: 6, s1BypassDays: 1, s1StockDay: 0, s1StockMult: 1.5 },
  summer: { s1Journeys: "2500", s1Season: 2.5, s1Vot: 12.5, s1IsoEur: 30, s1BypassEur: 0, s1DaysA: 3, s1DaysB: 6, s1BypassDays: 1, s1StockDay: 0, s1StockMult: 1.5 },
  transport: { s1Journeys: "2500", s1Season: 1.0, s1Vot: 12.5, s1IsoEur: 0, s1BypassEur: 0, s1DaysA: 3, s1DaysB: 6, s1BypassDays: 1, s1StockDay: 0, s1StockMult: 1.5 },
  depletion: { s1Journeys: "2500", s1Season: 1.0, s1Vot: 12.5, s1IsoEur: 30, s1BypassEur: 0, s1DaysA: 3, s1DaysB: 6, s1BypassDays: 1, s1StockDay: 3, s1StockMult: 2.0 },
};

function activeS1Preset() {
  for (const [k, p] of Object.entries(S1_PRESETS)) {
    if (Object.entries(p).every(([f, v]) => String(SCEN_STATE[f]) === String(v))) return k;
  }
  return "";
}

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

async function fetchS1Phases() {
  S1_PHASES_ERROR = null;
  try {
    S1_PHASES = await getJson("/v1/scenarios/s1/phases");
  } catch (err) {
    S1_PHASES_ERROR = err.message;
  }
  if (ACTIVE_MODE === "s1") renderSituation();
}

async function fetchAssumptionsBounds() {
  try {
    const res = await getJson("/v1/assumptions");
    if (res && res.bounds && typeof res.bounds === "object") {
      APP_BOUNDS = { ...APP_BOUNDS, ...res.bounds };
      renderRepairTab();
      if (ACTIVE_MODE === "s1" || ACTIVE_MODE === "s2") renderSituation();
    }
  } catch (_) { /* keep matching fallback bounds */ }
}

async function fetchS1Compare() {
  const mySeq = ++compareReqSeq;
  const bJ = boundOf("journeys_a", 0, 200000);
  const bA = boundOf("repair_days_a", 0.5, 90);
  const bB = boundOf("repair_days_b", 0.5, 90);
  const bByp = boundOf("bypass_days_b", 0.5, 90);
  const bStD = boundOf("stock_depletion_threshold_days", 0, 90);
  const bStM = boundOf("stock_depletion_multiplier", 1, 5);
  const bSea = boundOf("seasonal_multiplier", 1, 5);
  const bVot = boundOf("value_of_time_eur", 0, 200);
  const bIso = boundOf("daily_isolation_eur_per_person", 0, 500);
  const bSetup = boundOf("bypass_setup_eur", 0, 50000000);
  const minPos = (b) => (b.exclusiveMin ? Math.max(0.5, b.min) : b.min);

  const jVal = SCEN_STATE.s1Journeys === "unknown" ? null : Math.min(bJ.max, Math.max(bJ.min, Number(SCEN_STATE.s1Journeys || 2500)));
  const daysA = Math.min(bA.max, Math.max(minPos(bA), Number(SCEN_STATE.s1DaysA || 3)));
  const daysB = Math.min(bB.max, Math.max(minPos(bB), Number(SCEN_STATE.s1DaysB || 6)));
  const bypassDays = Math.min(Math.min(bByp.max, daysB), Math.max(minPos(bByp), Number(SCEN_STATE.s1BypassDays || 1)));
  SCEN_STATE.s1BypassDays = bypassDays;
  const stockDay = Math.min(bStD.max, Math.max(bStD.min, Number(SCEN_STATE.s1StockDay || 0)));
  const stockMult = Math.min(bStM.max, Math.max(bStM.min, Number(SCEN_STATE.s1StockMult || 1.5)));
  const payload = {
    journeys_a: jVal,
    occupancy: 1.5,
    seasonal_multiplier: Math.min(bSea.max, Math.max(bSea.min, Number(SCEN_STATE.s1Season || 1))),
    value_of_time_eur: Math.min(bVot.max, Math.max(bVot.min, Number(SCEN_STATE.s1Vot ?? 12.5))),
    daily_isolation_eur_per_person: Math.min(bIso.max, Math.max(bIso.min, Number(SCEN_STATE.s1IsoEur ?? 30))),
    bypass_setup_eur: Math.min(bSetup.max, Math.max(bSetup.min, Number(SCEN_STATE.s1BypassEur ?? 0))),
    repair_days_a: daysA,
    repair_days_b: daysB,
    bypass_days_b: bypassDays,
    ...(stockDay > 0 ? { stock_depletion_threshold_days: stockDay, stock_depletion_multiplier: stockMult } : {}),
  };
  const ck = JSON.stringify(payload);
  if (COMPARE_CACHE[ck]) {
    SCEN_STATE.compare = COMPARE_CACHE[ck];
    SCEN_STATE.compareRequest = payload;
    SCEN_STATE.compareLoading = false;
    SCEN_STATE.compareError = null;
    SCEN_STATE.compareAt = new Date().toISOString();
    paintS1VisualImpact();
    renderSituation();
    return;
  }
  SCEN_STATE.compareLoading = true;
  SCEN_STATE.compareError = null;
  document.querySelector(".s1-compare-card")?.classList.add("is-updating");
  try {
    const data = await postJson("/v1/costs/compare", payload);
    if (mySeq !== compareReqSeq) return;
    COMPARE_CACHE[ck] = data;
    SCEN_STATE.compare = data;
    SCEN_STATE.compareRequest = payload;
    SCEN_STATE.compareAt = new Date().toISOString();
  } catch (err) {
    if (mySeq === compareReqSeq) SCEN_STATE.compareError = err.message;
  } finally {
    if (mySeq === compareReqSeq) {
      SCEN_STATE.compareLoading = false;
      paintS1VisualImpact();
      renderSituation();
    }
  }
}

function computeS1Economics() {
  const api = SCEN_STATE.compareError ? null : SCEN_STATE.compare;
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
      dataGapsBg: [],
      options: [],
      settlements: S1_SETTLEMENTS.map((s) => ({ ...s, scaledPop: null, dailyIsoEur: null })),
    };
  }
  const pr = api.parameters;
  const cd = api.cost_of_delay;
  const astar = api.astar_routing;
  const hDays = pr.horizon_days || 9;
  const jointRows = api.comparison?.joint_stress_test?.regret_by_option;
  const jointStress = Array.isArray(jointRows) && jointRows.length ? jointRows : null;
  const options = api.options.map((o) => {
    const sb = o.science_indirect_breakdown || {};
    const opp = o.opportunity_cost || {};
    const cutDays = o.hospital_cut_days ?? hDays;
    const isLow = Boolean(o.is_lower_cost);
    const barColor = isLow ? C.ok : (o.option === 3 ? C.hospital : o.option === 2 ? C.reported : C.confirmed);
    const barToneCls = isLow ? "fill-ok" : (o.option === 3 ? "fill-hospital" : o.option === 2 ? "fill-reported" : "fill-confirmed");
    const cls = isLow ? "cell-good" : (o.option === 2 ? "cell-warn" : "cell-bad");
    return {
      opt: o.option,
      code: o.code,
      selectable: o.option !== 0,
      isLowerCost: isLow,
      cls,
      barColor,
      barToneCls,
      barPct: hDays ? Math.round((cutDays / hDays) * 100) : 0,
      name_bg: o.name_bg || o.name,
      name_en: o.name,
      days_bg: o.days_bg || (o.hospital_cut_days == null ? "неизв." : `${o.hospital_cut_days} дни`),
      days_en: o.days_en || (o.hospital_cut_days == null ? "Unknown" : `${o.hospital_cut_days} d`),
      c1Ph: o.c1_detour_person_hours,
      c1Eur: o.c1_detour_eur,
      c3Ph: o.c3_isolation_person_hours,
      isoEur: sb.isolation_cost_eur_assumed ?? o.isolation_economic_eur,
      stockEur: sb.stock_depletion_surcharge_eur ?? null,
      totEur: o.total_indirect_eur,
      extraVehKm: sb.astar_extra_vehicle_km,
      fuelVocEur: sb.astar_fuel_voc_eur,
      co2Tonnes: sb.astar_co2_tonnes,
      co2Eur: sb.astar_co2_eur,
      logisticsEur: sb.emergency_logistics_eur,
      bypassSetupEur: sb.bypass_setup_eur ?? 0,
      compEur: sb.comprehensive_indirect_eur,
      uncertaintyRange: sb.uncertainty_range_eur || null,
      mc: o.monte_carlo || null,
      winProb: jointStress ? (jointStress.find((r) => r.code === o.code)?.lowest_share ?? null) : (o.win_probability ?? null),
      winProbJoint: Boolean(jointStress),
      transportOnlyEur: o.transport_only_eur ?? null,
      compSavedVsNoAction: o.comprehensive_saved_vs_no_action_eur ?? null,
      hospBreached: o.hospital_constraint_breached ?? null,
      timeline: Array.isArray(o.timeline) ? o.timeline : [],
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
      bypassSetupEur: pr.bypass_setup_eur ?? 0,
      horizon: pr.horizon_days,
      stockThresholdDay: pr.stock_depletion_threshold_days ?? 0,
      stockMult: pr.stock_depletion_multiplier ?? 1.0,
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
    dataGapsBg: api.data_gaps_bg || null,
    options,
    settlements,
  };
}

const map = L.map("map", { zoomControl: true, preferCanvas: true }).setView([42.3, 27.6], 10);
L.Icon.Default.mergeOptions({
  iconUrl: "/static/vendor/leaflet/images/marker-icon.png",
  iconRetinaUrl: "/static/vendor/leaflet/images/marker-icon.png",
  shadowUrl: "",
});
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
document.getElementById("map")?.appendChild(impactBanner);

function updateMapBanner() {
  if (ACTIVE_MODE !== "s1") {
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
  const mainSpan = document.createElement("span");
  const colonIdx = bannerTxt.indexOf(":");
  if (colonIdx > 0) {
    const bEl = document.createElement("b");
    bEl.textContent = bannerTxt.slice(0, colonIdx + 1);
    mainSpan.appendChild(bEl);
    mainSpan.appendChild(document.createTextNode(bannerTxt.slice(colonIdx + 1)));
  } else {
    mainSpan.textContent = bannerTxt;
  }
  inner.appendChild(mainSpan);
  if (verdictTxt) {
    const tag = document.createElement("span");
    tag.className = "map-banner-tag";
    tag.textContent = verdictTxt;
    inner.appendChild(tag);
  }
  impactBanner.appendChild(inner);
}

function updateLegend() {
  const d = $("#mapLegendBox");
  if (!d) return;
  if (ACTIVE_MODE === "repair") {
    d.innerHTML =
      `<b>${tr("Габрово · Приоритет (NACH)", "Gabrovo · Repair Priority")}</b><br>` +
      `<span class="dot dot-confirmed" aria-hidden="true"></span>${tr("P1 #1–10 Критичен приоритет", "P1 #1–10 Top priority")}<br>` +
      `<span class="dot dot-reported" aria-hidden="true"></span>${tr("P2 #11–30 Висок приоритет", "P2 #11–30 High priority")}<br>` +
      `<span class="dot dot-suspected" aria-hidden="true"></span>${tr("P3 #31+ Стандартен приоритет", "P3 #31+ Standard priority")}<br>` +
      `<span class="dot dot-nach" aria-hidden="true"></span>${tr("Топ NACH артерии", "Top NACH arteries")}<br>` +
      `<span class="dot dot-hospital" aria-hidden="true"></span>${tr("Моделирана наводнена зона", "Modelled flood zone")}`;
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
  d.innerHTML = Object.keys(COLORS).map((k) => `<span class="dot dot-${k}" aria-hidden="true"></span>${stLabels[k]}`).join("<br>") +
    `<br><span class="dot dot-hospital" aria-hidden="true"></span>${tr("Болница / Ниво 1 (OSM)", "Hospital / Tier 1 (OSM)")}` +
    (ACTIVE_MODE === "s1" ? `<br><span class="dot dot-ok" aria-hidden="true"></span>${tr("Временен обход за Б (S1)", "Interim bypass route (S1)")}` : "");
}
updateLegend();

function activateTab(tabName) {
  document.querySelectorAll("nav button, .tab").forEach((x) => x.classList.remove("on"));
  document.querySelectorAll("nav button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === tabName)));
  const btn = document.querySelector(`nav button[data-tab="${tabName}"]`);
  const pane = document.getElementById(tabName);
  if (btn) btn.classList.add("on");
  if (pane) pane.classList.add("on");
  if (tabName === "repair" && !REPAIR && !repairLoading) {
    loadRepair(false);
  } else if (tabName === "analyst" && !$("#analyst")?.innerHTML.trim()) {
    renderAnalystTab();
  }
}

document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => {
  activateTab(b.dataset.tab);
}));

document.querySelectorAll("#mobileViewBar button").forEach((btn) => btn.addEventListener("click", () => {
  document.querySelectorAll("#mobileViewBar button").forEach((b) => { b.classList.remove("active"); b.setAttribute("aria-pressed", "false"); });
  btn.classList.add("active");
  btn.setAttribute("aria-pressed", "true");
  const mainEl = $("#appMain");
  if (mainEl) mainEl.dataset.mview = btn.dataset.mview;
  setTimeout(() => map.invalidateSize(), 60);
}));
window.addEventListener("resize", () => map.invalidateSize());

function syncMapHud() {
  if (typeof document === "undefined") return;
  const activeHud = ACTIVE_MODE === "repair" ? "repair" : ACTIVE_MODE;
  document.querySelectorAll?.("#mapHudBar [data-hud-mode]")?.forEach((btn) => {
    const isOn = btn.dataset?.hudMode === activeHud;
    btn.classList?.toggle("active", isOn);
    btn.setAttribute?.("aria-pressed", String(isOn));
  });
  const mapEl = document.getElementById?.("map");
  const isDark = (typeof sessionStorage !== "undefined" ? sessionStorage.getItem("rw_map_theme") : null) !== "light";
  if (mapEl) mapEl.classList?.toggle("map-dark", isDark);
  const themeBtn = $("#mapThemeBtn");
  if (themeBtn) {
    themeBtn.textContent = isDark ? tr("Светла карта", "Light map") : tr("Тъмна карта", "Dark map");
    themeBtn.setAttribute?.("aria-pressed", String(isDark));
  }
}

document.querySelectorAll?.("#mapHudBar button[data-hud-mode]")?.forEach((btn) => {
  btn.addEventListener("click", () => {
    const mode = btn.dataset?.hudMode;
    if (mode === "repair") {
      selectMode("repair_jump");
    } else if (mode) {
      if (document.querySelector("nav button.on")?.dataset.tab === "repair") activateTab("situation");
      selectMode(mode);
    }
  });
});
$("#mapThemeBtn")?.addEventListener("click", () => {
  if (typeof sessionStorage !== "undefined") {
    const isDark = sessionStorage.getItem("rw_map_theme") !== "light";
    sessionStorage.setItem("rw_map_theme", isDark ? "light" : "dark");
  }
  syncMapHud();
});

// ---------------------------------------------------------------- language toggle (BG / EN)
function syncStaticChrome() {
  document.documentElement.lang = LANG;
  const bt = $("#brandTitle"), btag = $("#brandTag"), bs = $("#brandSub"), lb = $("#langBtn");
  if (bt) bt.textContent = "Resilience Watch";
  if (btag) btag.textContent = tr("Следващият час", "The Next Hour");
  if (bs) bs.textContent = tr("Инфраструктурна устойчивост", "Infrastructure Resilience");
  if (lb) lb.textContent = LANG === "bg" ? "BG / EN" : "EN / BG";

  const tSit = $("#tabBtnSituation"), tRep = $("#tabBtnRepair"), tAn = $("#tabBtnAnalyst"),
        tInc = $("#tabBtnIncidents"), tSrc = $("#tabBtnSources"), tLog = $("#tabBtnLog");
  if (tSit) tSit.textContent = tr("Обстановка", "Overview");
  if (tRep) tRep.textContent = tr("Габрово (NACH)", "Gabrovo (NACH)");
  if (tAn) tAn.textContent = tr("Анализ", "Analysis");
  if (tInc) {
    const cnt = SNAP && SNAP.incidents.length ? SNAP.incidents.length : "";
    tInc.innerHTML = `${tr("Сигнали", "Alerts")} <b id="nInc">${cnt}</b>`;
  }
  if (tSrc) tSrc.textContent = tr("Източници", "Feeds");
  if (tLog) tLog.textContent = tr("Дневник", "Audit");
  const titles = {
    tabBtnSituation: tr("Непреки загуби, цена на забавянето и сравнение на варианти", "Indirect losses, cost of delay and option comparison"),
    tabBtnRepair: tr("Регионално приоритизиране на ремонтите в Габрово", "Regional repair prioritisation in Gabrovo"),
    tabBtnAnalyst: tr("Обясним анализ и сравнение на два моста", "Analysis briefing and two-bridge comparison"),
    tabBtnIncidents: tr("Прекъснати пътища и мостове", "Closed roads and bridges"),
    tabBtnSources: tr("Официални източници от Copernicus, АПИ и Meteoalarm", "Official feeds: Copernicus, road agency, Meteoalarm"),
    tabBtnLog: tr("Операторски одитен дневник на промените", "Operator audit log"),
    methodBtn: tr("Методология, уравнения и валидация", "Methodology, equations & validation"),
    mapThemeBtn: tr("Превключи тъмна или светла карта", "Toggle dark or light map"),
  };
  Object.entries(titles).forEach(([id, t]) => { const el = document.getElementById(id); if (el) el.title = t; });
  if (lb) lb.setAttribute("aria-label", tr("Превключи на английски", "Switch to Bulgarian"));
  const modalText = {
    opModalTitle: tr("Операторски режим", "Operator mode"),
    opModalClose: tr("Затвори", "Close"),
    opModalDesc: tr(
      "Операторският режим добавя одитния дневник, симулация на единичен мост и ръчно потвърждаване от терен.",
      "Operator mode adds the audit log, single-crossing simulation and manual field confirmation."
    ),
    opKeyLabel: tr("Операторски ключ (X-Operator-Key; празно = само преглед)", "Operator key (X-Operator-Key; empty = view only)"),
    opLockBtn: tr("Стандартен изглед", "Standard view"),
    opUnlockBtn: tr("Включи операторски инструменти", "Enable operator tools"),
    cmdBtnLabel: tr("Търси", "Search"),
    cmdModalTitle: tr("Бърз достъп · Сценарии, преходи и селища", "Quick jump · Scenarios, crossings & settlements"),
    cmdModalClose: tr("Затвори", "Close"),
    methodBtn: tr("Методология", "Methodology"),
    methodModalTitle: tr("Методология, уравнения и валидация", "Methodology, equations & validation"),
    methodModalClose: tr("Затвори", "Close"),
  };
  Object.entries(modalText).forEach(([id, t]) => { const el = document.getElementById(id); if (el) el.textContent = t; });
  const hudLabels = {
    live: tr("На живо", "Live"),
    s1: tr("Царево (А/Б)", "Tsarevo (A/B)"),
    s2: tr("Пожар (S2)", "Fire (S2)"),
    repair: tr("Габрово", "Gabrovo"),
  };
  Object.entries(hudLabels).forEach(([mode, label]) => {
    const el = document.querySelector?.(`#mapHudBar [data-hud-mode="${mode}"]`);
    if (el) el.textContent = label;
  });
  const cmdBtn = $("#cmdBtn"), cmdIn = $("#cmdInput");
  if (cmdBtn) cmdBtn.title = tr("Бърз достъп (Ctrl+K / ⌘K)", "Quick jump (Ctrl+K / ⌘K)");
  if (cmdIn) cmdIn.placeholder = tr("Търси мост (X027), селище, сценарий или команда…", "Search crossing (X027), settlement, scenario or action…");
  if (typeof LIVE_OK !== "undefined") setLive(LIVE_OK);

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
  syncMapHud();
  if ($("#cmdModal")?.open || $("#cmdModal")?.hasAttribute("open")) renderCmdList();
}

function toggleLanguage() {
  LANG = LANG === "bg" ? "en" : "bg";
  sessionStorage.setItem("rw_lang", LANG);
  syncStaticChrome();
  render();
  renderRepairTab();
  paintS1VisualImpact();
  updateMapBanner();
  if (isDialogOpen($("#methodModal")) && $("#methodModalBody")) {
    $("#methodModalBody").innerHTML = methodologyDossierHtml();
  }
}

$("#langBtn")?.addEventListener("click", toggleLanguage);

// ---------------------------------------------------------------- modals & command palette
function showDialog(modal, input) {
  if (!modal) return;
  if (typeof modal.showModal === "function") {
    if (!modal.open) modal.showModal();
  } else {
    modal.setAttribute("open", "");
  }
  setTimeout(() => input?.focus(), 30);
}
function hideDialog(modal) {
  if (!modal) return;
  if (typeof modal.close === "function") {
    if (modal.open) modal.close();
  } else {
    modal.removeAttribute("open");
  }
}
function isDialogOpen(modal) {
  return Boolean(modal && (modal.open || modal.hasAttribute("open")));
}
function bindBackdropClose(modal, closeFn) {
  modal?.addEventListener("click", (e) => {
    if (e.target !== modal) return;
    const r = modal.getBoundingClientRect();
    if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) closeFn();
  });
}

const key = () => sessionStorage.getItem("opkey") || "";
const isOpUnlocked = () => sessionStorage.getItem("opmode") === "1" || Boolean(key());

function syncOperatorUi() {
  const unlocked = isOpUnlocked();
  document.body.classList.toggle("op-unlocked", unlocked);
  const btn = $("#keyBtn");
  if (btn) {
    btn.textContent = unlocked
      ? (key() ? tr("Оператор: с ключ", "Operator: key set") : tr("Оператор: вкл.", "Operator: on"))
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
  showDialog(modal, input);
}
function closeOpModal() { hideDialog($("#opModal")); }

$("#keyBtn")?.addEventListener("click", openOpModal);
$("#opModalClose")?.addEventListener("click", closeOpModal);
bindBackdropClose($("#opModal"), closeOpModal);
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

function openMethodModal() {
  const modal = $("#methodModal"), body = $("#methodModalBody");
  if (!modal) return;
  if (body) body.innerHTML = methodologyDossierHtml();
  showDialog(modal, $("#methodModalClose"));
}
function closeMethodModal() { hideDialog($("#methodModal")); }

$("#methodBtn")?.addEventListener("click", openMethodModal);
$("#methodModalClose")?.addEventListener("click", closeMethodModal);
bindBackdropClose($("#methodModal"), closeMethodModal);

let cmdIdx = 0;
let cmdItems = [];
function buildCmdItems(query) {
  const items = [
    {
      kind: tr("Сценарий", "Scenario"),
      label: tr("На живо · Южно Бургаско", "Live · Burgas South"),
      sub: tr("Поток на живо и мостове", "Live feeds & crossings"),
      keywords: "live на живо burgas south бургас",
      run: () => { activateTab("situation"); selectMode("live"); },
    },
    {
      kind: tr("Сценарий", "Scenario"),
      label: tr("S1 · Царево (Два пътя А/Б)", "S1 · Tsarevo (Two roads A/B)"),
      sub: tr("Сравнение на ремонтни варианти и изолация", "Repair comparison & hospital access"),
      keywords: "s1 tsarevo царево ahtopol ахтопол rezovo резово",
      run: () => { activateTab("situation"); selectMode("s1"); },
    },
    {
      kind: tr("Сценарий", "Scenario"),
      label: tr("S2 · Пожар EMSR738", "S2 · Wildfire EMSR738"),
      sub: tr("Copernicus EMSR738 анализ и обходи", "Copernicus EMSR738 impact & detours"),
      keywords: "s2 fire пожар emsr738 wildfire copernicus",
      run: () => { activateTab("situation"); selectMode("s2"); },
    },
    {
      kind: tr("Сценарий", "Scenario"),
      label: tr("Габрово · Приоритет за ремонт (NACH)", "Gabrovo · Repair Priority (NACH)"),
      sub: tr("Многоекипен график и бюджет", "Multi-crew repair plan & budget"),
      keywords: "gabrovo габрово nach repair ремонт",
      run: () => selectMode("repair_jump"),
    },
    {
      kind: tr("Команда", "Action"),
      label: tr("Смени езика (BG / EN)", "Toggle BG / EN"),
      sub: LANG === "bg" ? "Switch to English" : "Превключи на български",
      keywords: "lang language toggle bg en език български английски",
      run: toggleLanguage,
    },
    {
      kind: tr("Команда", "Action"),
      label: tr("Експорт CSV", "Export CSV"),
      sub: ACTIVE_MODE === "repair" ? tr("Приоритетен списък Габрово", "Gabrovo repair plan") : tr("Сравнение S1 и критерии", "S1 comparison & criteria"),
      keywords: "csv export download изтегли",
      run: () => {
        if (ACTIVE_MODE === "repair" || document.querySelector("nav button.on")?.dataset.tab === "repair") downloadRepairPlanCsv();
        else downloadComparisonCsv();
      },
    },
    {
      kind: tr("Команда", "Action"),
      label: tr("Изтегли пакет за проверка (JSON)", "Download Review Package (JSON)"),
      sub: tr("Независим одитен пакет с SHA-256", "Independent verification bundle with SHA-256"),
      keywords: "review package json download пакет проверка одит",
      run: () => {
        const kind = SCEN_STATE.costRequest && ACTIVE_MODE !== "s1" ? "scenario" : "compare";
        downloadReviewPackage(null, kind);
      },
    },
    {
      kind: tr("Команда", "Action"),
      label: tr("Пробен полигон за наводнение (Царево)", "Sample Flood Polygon (Tsarevo)"),
      sub: tr("Стартира GeoJSON анализ", "Runs GeoJSON flood upload"),
      keywords: "sample flood polygon geojson наводнение полигон",
      run: () => { activateTab("analyst"); runSampleFloodPolygon(); },
    },
    {
      kind: tr("Команда", "Action"),
      label: tr("Теренна проверка с най-висока стойност (VOI)", "VOI Priority (Field Scout)"),
      sub: tr("Подреди несигурните мостове по EVPI", "Rank uncertain crossings by EVPI"),
      keywords: "voi evpi scout priority терен проверка",
      run: () => {
        activateTab("situation");
        if (ACTIVE_MODE !== "live") selectMode("live").then(runVoiPriority);
        else runVoiPriority();
      },
    },
    {
      kind: tr("Команда", "Action"),
      label: tr("Методология и уравнения", "Methodology & Equations"),
      sub: tr("C1–C6, Бруно, EVPI и проверка SHA-256", "C1–C6, Bruneau, EVPI & SHA-256 verification"),
      keywords: "methodology equations math bruneau evpi gravity ipf методология уравнения математика",
      run: () => openMethodModal(),
    },
    {
      kind: tr("Команда", "Action"),
      label: tr("Операторски режим", "Operator Mode"),
      sub: isOpUnlocked() ? tr("Активен · Настройки", "Active · Settings") : tr("Отвори операторски настройки", "Open operator settings"),
      keywords: "operator mode key audit дневник оператор",
      run: openOpModal,
    },
  ];
  const crossings = (Array.isArray(NET?.crossings) ? NET.crossings : []).map((c) => ({
    kind: tr("Мост", "Crossing"),
    label: `${c.id} · ${c.name || c.id}`,
    sub: `${c.road ? `${c.road} · ` : ""}${tr("Изолирани", "Cut off")}: ${fmt(c.population_disconnected)}`,
    keywords: `${c.id} ${c.name || ""} ${c.road || ""}`,
    run: () => ACTIONS.focusCrossing({ id: c.id }),
  }));
  const places = (Array.isArray(NET?.places) ? NET.places : []).map((p) => ({
    kind: tr("Селище", "Settlement"),
    label: p.name || "",
    sub: `${p.population != null ? `${fmt(p.population)} ${tr("жители", "residents")}` : tr("селище", "settlement")}${p.kind ? ` · ${p.kind}` : ""}`,
    keywords: `${p.name || ""} ${p.kind || ""}`,
    run: () => focusMapPoint(p.lat, p.lon, p.name),
  }));
  const tokens = String(query || "").trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!tokens.length) {
    return [...items, ...crossings.slice(0, 6), ...places.slice(0, 6)];
  }
  const all = [...items, ...crossings, ...places];
  return all.filter((it) => {
    const hay = `${it.kind} ${it.label} ${it.sub} ${it.keywords}`.toLowerCase();
    return tokens.every((t) => hay.includes(t));
  }).slice(0, 30);
}

function renderCmdList() {
  const listEl = $("#cmdList");
  if (!listEl) return;
  cmdItems = buildCmdItems($("#cmdInput")?.value || "");
  cmdIdx = cmdItems.length ? Math.max(0, Math.min(cmdIdx, cmdItems.length - 1)) : 0;
  listEl.innerHTML = cmdItems.length
    ? cmdItems.map((it, i) => `<button type="button" class="cmd-item${i === cmdIdx ? " is-active" : ""}" data-cmd-idx="${i}" role="option" aria-selected="${i === cmdIdx}"><span class="cmd-main"><b>${esc(it.label)}</b>${it.sub ? ` <small class="muted">${esc(it.sub)}</small>` : ""}</span><span class="cmd-kind">${esc(it.kind)}</span></button>`).join("")
    : `<div class="muted">${tr("Няма съвпадения.", "No matches.")}</div>`;
  listEl.querySelector(".cmd-item.is-active")?.scrollIntoView?.({ block: "nearest" });
}

function openCmdModal() {
  const modal = $("#cmdModal"), input = $("#cmdInput");
  if (!modal) return;
  if (input) input.value = "";
  cmdIdx = 0;
  renderCmdList();
  showDialog(modal, input);
}
function closeCmdModal() { hideDialog($("#cmdModal")); }

$("#cmdBtn")?.addEventListener("click", openCmdModal);
$("#cmdModalClose")?.addEventListener("click", closeCmdModal);
bindBackdropClose($("#cmdModal"), closeCmdModal);
$("#cmdInput")?.addEventListener("input", () => { cmdIdx = 0; renderCmdList(); });
$("#cmdInput")?.addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") {
    e.preventDefault();
    if (cmdItems.length) { cmdIdx = (cmdIdx + 1) % cmdItems.length; renderCmdList(); }
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    if (cmdItems.length) { cmdIdx = (cmdIdx - 1 + cmdItems.length) % cmdItems.length; renderCmdList(); }
  } else if (e.key === "Enter") {
    e.preventDefault();
    const it = cmdItems[cmdIdx];
    if (it) { closeCmdModal(); it.run(); }
  } else if (e.key === "Escape") {
    e.preventDefault();
    closeCmdModal();
  }
});
$("#cmdList")?.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-cmd-idx]");
  if (!btn) return;
  const it = cmdItems[Number(btn.dataset.cmdIdx)];
  if (it) { closeCmdModal(); it.run(); }
});
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "k") {
    e.preventDefault();
    if (isDialogOpen($("#cmdModal"))) closeCmdModal();
    else openCmdModal();
  } else if (e.key === "Escape") {
    if (isDialogOpen($("#cmdModal"))) closeCmdModal();
    if (isDialogOpen($("#methodModal"))) closeMethodModal();
  }
});

const CAP_CACHE = {};
// One delegated handler for buttons and rows rendered as HTML strings (no inline onclick: ids stay data, never code)
const ACTIONS = {
  act: (d) => act(d.id, d.kind),
  whatIf: (d) => whatIf(d.id),
  showCap: (d) => showCap(d.id),
  downloadCap: (d) => downloadCapXml(d.id),
  csv: () => downloadComparisonCsv(),
  reviewPackage: (d, el) => downloadReviewPackage(el, d.kind === "scenario" ? "scenario" : "compare"),
  closureReports: (_, el) => applyClosureReports(el),
  repairCsv: () => downloadRepairPlanCsv(),
  copyLink: (_, el) => copyShareLink(el),
  print: () => window.print(),
  preset: (d) => applyS1Preset(d.preset),
  fitall: () => fitRepairBounds(false),
  option: (d) => {
    const optNum = Number(d.opt);
    const key = `opt${optNum}`;
    WHY_KEY = (SELECTED_OPT === optNum && WHY_KEY === key) ? null : key;
    focusSlide4Option(optNum);
  },
  why: (d) => {
    WHY_KEY = WHY_KEY === d.why ? null : d.why;
    renderSituation();
  },
  whyClose: () => {
    WHY_KEY = null;
    renderSituation();
  },
  settlement: (d) => focusSettlement(Number(d.lat), Number(d.lon)),
  repair: (d) => repairFocus(d.id),
  retryLive: () => retryLiveSituation(),
  retryCompare: () => fetchS1Compare(),
  retryS1Phases: () => fetchS1Phases(),
  retryScenario: () => (SCEN_STATE.uploadRequest ? submitFloodUpload(SCEN_STATE.uploadRequest) : runSelectedScenario()),
  retryRepair: () => loadRepair(true),
  retryRepairPlan: () => fetchRepairPlan(),
  retryDynCompare: () => runDynCompare($("#anCmpA")?.value || "X027", $("#anCmpB")?.value || "X045"),
  retryNetwork: () => retryLoadNetwork(),
  focusCrossing: (d) => {
    const pt = findCrossingCoords(d.id);
    if (pt) focusMapPoint(pt.lat, pt.lon, pt.label);
    const c = NET?.crossings?.find((x) => x.id === d.id);
    if (c) {
      map.setView([c.lat, c.lon], 13);
      openCrossing(c.id);
    }
  },
  focusPlace: (d) => {
    const pt = findPlaceCoords(d.place);
    if (pt) focusMapPoint(pt.lat, pt.lon, pt.label);
  },
};

function applyS1Preset(name) {
  const preset = S1_PRESETS[name];
  if (!preset) return;
  Object.assign(SCEN_STATE, preset);
  fetchS1Compare();
  if (ACTIVE_MODE === "s1") runSelectedScenario();
}
const runAction = (e) => {
  const el = e.target.closest("[data-action]");
  if (el && ACTIONS[el.dataset.action]) ACTIONS[el.dataset.action](el.dataset, el);
};
document.addEventListener("click", runAction);
document.addEventListener("keydown", (e) => {
  if (e.key !== "Enter" && e.key !== " ") return;
  const el = e.target.closest("[data-action]");
  if (el && !el.matches("button, a, input, select, textarea")) {
    e.preventDefault();
    runAction(e);
  }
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
  try {
    const res = await postJson("/v1/reports", body, { "X-Operator-Key": key() });
    if (res.persisted === false) alert(tr("Базата данни е недостъпна: действието е само в паметта до рестарт.", "Database unavailable: this action is kept in memory only until restart."));
  } catch (err) {
    alert(err.message);
  }
}
const opsButtons = (id) => {
  const eid = esc(id);
  return isOpUnlocked() ? `<div class="ops op-only">
  <button type="button" data-action="act" data-id="${eid}" data-kind="close">${tr("Потвърди затваряне", "Confirm closure")}</button>
  <button type="button" data-action="act" data-id="${eid}" data-kind="report">${tr("Сигнал от терен", "Field report")}</button>
  <button type="button" data-action="act" data-id="${eid}" data-kind="open">${tr("Отвори отново", "Reopen")}</button>
  <button type="button" data-action="act" data-id="${eid}" data-kind="clear">${tr("Изчисти", "Clear override")}</button>
  <button type="button" data-action="act" data-id="${eid}" data-kind="traffic">${tr("Трафик данни", "Traffic data")}</button></div>` : "";
};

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

// ---------------------------------------------------------------- Bidirectional Spatial-Data Coupling ("6th Sense")
function findCrossingCoords(cid) {
  if (!cid) return null;
  const nets = [NET, ...Object.values(NET_CACHE || {})].filter(Boolean);
  for (const n of nets) {
    const c = Array.isArray(n.crossings) ? n.crossings.find((x) => x.id === cid) : null;
    if (c && Number.isFinite(Number(c.lat)) && Number.isFinite(Number(c.lon))) {
      return { lat: Number(c.lat), lon: Number(c.lon), label: c.name ? `${c.id} · ${c.name}` : cid };
    }
  }
  const b = Object.values(S1_BRIDGES || {}).find((x) => x.id === cid);
  if (b && Number.isFinite(Number(b.lat)) && Number.isFinite(Number(b.lon))) {
    return { lat: Number(b.lat), lon: Number(b.lon), label: `${b.id} · ${tr(b.bg, b.en)}` };
  }
  return null;
}

function findPlaceCoords(name) {
  if (!name) return null;
  const nets = [NET, ...Object.values(NET_CACHE || {})].filter(Boolean);
  for (const n of nets) {
    const p = Array.isArray(n.places) ? n.places.find((x) => x.name === name) : null;
    if (p && Number.isFinite(Number(p.lat)) && Number.isFinite(Number(p.lon))) {
      return { lat: Number(p.lat), lon: Number(p.lon), label: name };
    }
  }
  const s1 = (S1_SETTLEMENTS || []).find((s) => s.en === name || s.bg === name || s.id === name);
  if (s1 && Number.isFinite(Number(s1.lat)) && Number.isFinite(Number(s1.lon))) {
    return { lat: Number(s1.lat), lon: Number(s1.lon), label: name };
  }
  const cmp = (SCEN_STATE.compare?.settlements || []).find((s) => s.name === name || s.name_bg === name);
  if (cmp && Number.isFinite(Number(cmp.lat)) && Number.isFinite(Number(cmp.lon))) {
    return { lat: Number(cmp.lat), lon: Number(cmp.lon), label: name };
  }
  return null;
}

function clearMapHighlight() {
  hoverHaloLayer?.clearLayers?.();
}

function highlightMapPoint(lat, lon, label) {
  const la = Number(lat), lo = Number(lon);
  if (!map || typeof L === "undefined" || typeof L.circleMarker !== "function" || typeof L.layerGroup !== "function") return;
  if (!Number.isFinite(la) || !Number.isFinite(lo)) return;
  if (!hoverHaloLayer) hoverHaloLayer = L.layerGroup().addTo(map);
  else if (typeof map.hasLayer === "function" && !map.hasLayer(hoverHaloLayer)) hoverHaloLayer.addTo(map);
  hoverHaloLayer.clearLayers();
  const accent = C["accent-bright"] || "#68a2f8";
  const paper = C.paper || C.bg || "#eef3f8";
  L.circleMarker([la, lo], {
    radius: 18, weight: 2, color: accent, fillColor: accent, fillOpacity: 0.14, interactive: false,
  }).addTo(hoverHaloLayer);
  const core = L.circleMarker([la, lo], {
    radius: 7, weight: 2, color: paper, fillColor: accent, fillOpacity: 0.9, interactive: false,
  });
  if (label) core.bindTooltip(esc(label), { sticky: false, direction: "top", offset: [0, -10] });
  core.addTo(hoverHaloLayer);
  if (label && typeof core.openTooltip === "function") core.openTooltip();
}

function focusMapPoint(lat, lon, label) {
  const la = Number(lat), lo = Number(lon);
  if (map && Number.isFinite(la) && Number.isFinite(lo)) {
    const z = typeof map.getZoom === "function" ? map.getZoom() : 10;
    map.setView([la, lo], Math.max(z, 12));
    highlightMapPoint(la, lo, label);
  }
}

const asideEl = typeof document.querySelector === "function" ? document.querySelector("aside") : null;
if (asideEl) {
  const findSpatialTarget = (node) => (node && typeof node.closest === "function"
    ? node.closest("[data-focus-crossing], [data-focus-place]")
    : null);
  const onSpatialEnter = (e) => {
    const el = findSpatialTarget(e.target);
    if (!el) return;
    if (el.dataset.focusCrossing) {
      const pt = findCrossingCoords(el.dataset.focusCrossing);
      if (pt) highlightMapPoint(pt.lat, pt.lon, pt.label);
    } else if (el.dataset.focusPlace) {
      const pt = findPlaceCoords(el.dataset.focusPlace);
      if (pt) highlightMapPoint(pt.lat, pt.lon, pt.label);
    }
  };
  const onSpatialLeave = (e) => {
    const el = findSpatialTarget(e.target);
    if (!el || (e.relatedTarget && el.contains(e.relatedTarget))) return;
    clearMapHighlight();
  };
  asideEl.addEventListener("mouseover", onSpatialEnter);
  asideEl.addEventListener("focusin", onSpatialEnter);
  asideEl.addEventListener("mouseout", onSpatialLeave);
  asideEl.addEventListener("focusout", onSpatialLeave);
}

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
      colA: C.ok, labelA_bg: "Път А · Ден 3", labelA_en: "Road A · Day 3",
      colB: C.confirmed, labelB_bg: "Път Б · Затворен 9д", labelB_en: "Road B · Cut 9d",
      vColor: C.confirmed, tipCls: "is-bad",
      vBadge: (p) => tr(`${fmt(p.scaledPop)} д. / 9д`, `${fmt(p.scaledPop)} pop / 9d cut`),
    },
    2: {
      colA: C.reported, labelA_bg: "Път А · Обход 9д", labelA_en: "Road A · Detour 9d",
      colB: C.reported, labelB_bg: "Път Б · Ремонт 6д", labelB_en: "Road B · Repair 6d",
      vColor: C.reported, tipCls: "is-warn",
      vBadge: (p) => tr(`${fmt(p.scaledPop)} д. / 6д`, `${fmt(p.scaledPop)} pop / 6d cut`),
    },
    3: {
      colA: C.ok, labelA_bg: "Път А · Ден 4", labelA_en: "Road A · Day 4",
      colB: C.ok, labelB_bg: "Обход Б · Ден 1", labelB_en: "Bypass B · Day 1",
      vColor: C.ok, tipCls: "is-good",
      vBadge: (p) => tr(`${p.bypass} мин`, `${p.bypass} min`),
    },
  };
  const cfg = optVisuals[SELECTED_OPT] || optVisuals[3];

  [
    { b: bA, color: cfg.colA, label: tr(cfg.labelA_bg, cfg.labelA_en), dir: "right" },
    { b: bB, color: cfg.colB, label: tr(cfg.labelB_bg, cfg.labelB_en), dir: "right" },
  ].forEach((item) => {
    L.circleMarker([item.b.lat, item.b.lon], {
      radius: 10, color: C.bg, fillColor: item.color, fillOpacity: 0.95, weight: 2,
    }).bindTooltip(esc(item.label), {
      permanent: false, sticky: false, direction: item.dir, offset: [8, 0],
      className: `village-tip ${item.color === C.confirmed ? "is-bad" : item.color === C.reported ? "is-warn" : "is-good"}`,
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
    data = await getJson(`/v1/network?region=${encodeURIComponent(region)}`);
    NET_CACHE[region] = data;
  }
  if (mySeq !== netReqSeq) return;
  if (ACTIVE_MODE === "repair" && region !== REPAIR_REGION) return;
  ACTIVE_REGION = region;
  NET = data;
  if (!baseTileLayer && data.tile_url !== "") {
    const tUrl = data.tile_url && /^(https?:\/\/|\/(?!\/))/i.test(data.tile_url)  // not protocol-relative //host
      ? data.tile_url : "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png";
    const tAttr = data.tile_attribution || "© OpenStreetMap contributors";
    baseTileLayer = L.tileLayer(tUrl, { maxZoom: 18, attribution: tAttr }).addTo(map);
  }
  if (networkLayer) networkLayer.remove();
  networkLayer = L.layerGroup().addTo(map);
  if (data.roads?.length) {
    L.polyline(data.roads, { color: C.muted || "#66829e", weight: 1.2, opacity: 0.6, interactive: false }).addTo(networkLayer);
  }
  markers = {};
  if (fit) {
    const [s, w, n, e] = NET.bbox;
    map.fitBounds([[s, w], [n, e]]);
  }
  NET.hospitals.forEach((h) => L.circleMarker([h.lat, h.lon], { radius: 5, color: C["hospital-line"], fillColor: C.hospital, fillOpacity: 1, weight: 1 })
    .bindTooltip(esc(h.name)).addTo(networkLayer));
  NET.crossings.forEach((c, rank) => {
    c.rank = rank + 1;
    markers[c.id] = L.circleMarker([c.lat, c.lon], { radius: 5, weight: 1, color: C.bg, fillOpacity: 0.95 })
      .on("click", () => openCrossing(c.id)).addTo(networkLayer);
  });
  paintMarkers();
  paintS1VisualImpact();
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
    radius: p.disconnected ? 12 : 8, color: p.disconnected ? C.confirmed : C.reported, weight: 3, fill: false, dashArray: p.disconnected ? null : "4 3",
  }).bindTooltip(`${esc(p.name)}: ${p.disconnected ? tr("отрязано от болница", "cut off from hospitals") : `+${p.hospital_delta ?? "?"} ${tr("мин", "min")}`}`).addTo(settlementLayer));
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
      style: { color: C.reported, weight: 2, fillColor: C.reported, fillOpacity: 0.35 },
    }).addTo(scenarioLayer);
    const b = geo.getBounds();
    if (b.isValid()) bounds.push(b);
  }

  if (ov.flood_geojson) {
    const fgeo = L.geoJSON(ov.flood_geojson, {
      interactive: false,
      pointToLayer: (_, ll) => L.circleMarker(ll, { radius: 6, color: C.hospital, fillColor: C.hospital, fillOpacity: 0.7 }),
      style: { color: C.hospital, weight: 2, fillColor: C.hospital, fillOpacity: 0.28 },
    }).addTo(scenarioLayer);
    const fb = fgeo.getBounds();
    if (fb.isValid()) bounds.push(fb);
  }

  (ov.closed_edges || []).forEach((ce) => {
    if (!ce.shape || ce.shape.length < 2) return;
    const line = L.polyline(ce.shape, { color: C.confirmed, weight: 5, opacity: 0.9 })
      .bindTooltip(`${tr("Прекъснат участък", "Closed edge")} (${esc(ce.road || "road")})`).addTo(scenarioLayer);
    bounds.push(line.getBounds());
  });

  if (ov.interim_route && ov.interim_route.coords && ov.interim_route.coords.length >= 2) {
    const is4x4 = ov.interim_route.passability === "4x4_tracks_only";
    const rline = L.polyline(ov.interim_route.coords, {
      color: SELECTED_OPT === 3 && is4x4 ? C.ok : (is4x4 ? C.track : C.ok),
      weight: SELECTED_OPT === 3 ? 5 : 4,
      dashArray: is4x4 ? "8 5" : null,
      opacity: 0.95,
    }).bindTooltip(esc(tr(ov.interim_route.label_bg || ov.interim_route.label, ov.interim_route.label))).addTo(scenarioLayer);
    bounds.push(rline.getBounds());
  }

  (ov.closed_facilities || []).forEach((f) => {
    const m = L.circleMarker([f.lat, f.lon], {
      radius: 8, color: C["facility-line"], fillColor: C.facility, fillOpacity: 0.95, weight: 2,
    }).bindTooltip(`${tr("Затворен обект (C4)", "Closed facility (C4)")}: ${esc(f.name)} (${esc(f.kind)})`).addTo(scenarioLayer);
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
  const html = `<b>${esc(c.name)}</b> <span class="pill st-${status}">${esc(statusLabel(status))}</span><br>
    <span class="muted">${cid}, road ${esc(c.road || "-")}, rank ${c.rank}/${NET.crossings.length}</span><br>
    ${tr("При самостоятелно затваряне", "If closed alone")} <span class="label">Modelled</span>: ${fmt(c.population_disconnected)} ${tr("души изолирани", "people cut off")}, ${fmt(c.population_losing_access)} ${tr("губят 30-мин достъп", "lose 30-min access")}.
    ${inc ? `<div class="mt-8"><b>${esc(inc.rule)}</b>${inc.evidence.map(evHtml).join("")}</div>` : ""}
    <div class="ops">
      <button type="button" data-action="whatIf" data-id="${cid}">${tr("Симулация: 24 ч", "What-if: 24 h")}</button>
      ${ACTIVE_REGION.startsWith("burgas_south") ? `<button type="button" data-action="showCap" data-id="${cid}">Galileo CAP 1.2</button>` : ""}
    </div>
    <div data-wi="${cid}"></div>${opsButtons(id)}`;
  L.popup({ maxWidth: 340 }).setLatLng([c.lat, c.lon]).setContent(html).openOn(map);
}
const whatIfBox = (id) => [...document.querySelectorAll("[data-wi]")].find((el) => el.dataset.wi === id);
async function whatIf(id) {
  const box = whatIfBox(id);
  if (!box) return;
  box.textContent = tr("Изчисляване на 24 ч ефект…", "Computing 24 h impact…");
  try {
    // the popup lists crossings of the loaded extract, so its ids belong to ACTIVE_REGION
    const cost = await postJson("/v1/costs/scenario", {
      region: ACTIVE_REGION,
      crossings: [id],
      hours: 24,
      traffic_mode: "road_class_default",
      seasonal_multiplier: Number(SCEN_STATE.s1Season) || 1.0,
    });
    const c1 = cost.components?.C1_detour_delay || {};
    const c2 = cost.components?.C2_access_loss || {};
    const c3 = cost.components?.C3_isolation || {};
    const dMin = c1.max_detour_min;
    const dKm = c1.max_detour_km;
    const severed = c1.status === "severed_no_detour" || c1.unserved_demand === "total";
    const detourStr = severed
      ? tr("— (прекъснат, няма алтернативен път)", "— (severed, no alternative road)")
      : dMin == null ? tr("неизвестно", "unknown")
      : `+${dMin} ${tr("мин", "min")}${dKm != null ? ` (+${dKm} ${tr("км", "km")})` : ""}`;
    const c1Val = c1.person_hours == null
      ? tr("неизвестно", "unknown")
      : severed
      ? tr("— (прекъснат)", "— (severed)")
      : `${fmt(c1.person_hours)} ${tr("ч.ч.", "p-h")}${c1.status === "partial_traffic" ? tr(" (частично)", " (partial)") : ""}`;
    const unservedLine = c1.blocked_journeys_per_day > 0
      ? `<br><span class="txt-warn">${tr("Прекъснати пътувания:", "Unserved trips:")} ${fmt(c1.blocked_journeys_per_day)}/${tr("ден", "day")}</span>`
      : "";
    const isoPlaces = (c3.disconnected_settlements || []).length
      ? ` (${esc(c3.disconnected_settlements.join(", "))})`
      : "";
    box.innerHTML = `<div class="ev">
      <b>${tr("24 ч оценка", "24 h impact")}</b> <span class="label">Modelled</span><br>
      ${tr("Обход:", "Detour:")} <b>${esc(detourStr)}</b><br>
      C1 (${tr("закъснение", "delay")}): <b>${esc(c1Val)}</b>${unservedLine}<br>
      C2 (${tr("жизненоважни услуги >30 мин", "life-critical services >30 min")}): <b>${fmt(c2.life_critical_people)}</b>${c2.life_critical_partial ? tr(" (частично)", " (partial)") : ""} ·
      C3 (${tr("изолирани", "isolated")}): <b>${fmt(c3.people_isolated)}</b>${c3.label === "Partial (modelled)" ? tr(" (частично)", " (partial)") : ""}${isoPlaces}
    </div>`;
    if (cost.map_overlay && Array.isArray(cost.map_overlay.closed_edges) && cost.map_overlay.closed_edges.length) {
      if (scenarioLayer) { scenarioLayer.remove(); scenarioLayer = null; }
      scenarioLayer = L.layerGroup().addTo(map);
      cost.map_overlay.closed_edges.forEach((ce) => {
        if (ce.shape && ce.shape.length >= 2) {
          L.polyline(ce.shape, { color: C.confirmed, weight: 6, opacity: 0.95 })
            .bindTooltip(`${tr("Прекъснат участък", "Closed edge")} (${esc(ce.road || id)})`).addTo(scenarioLayer);
        }
      });
    }
  } catch (err) {
    box.innerHTML = `<div class="ev muted">${tr("Грешка", "Error")}: ${esc(err.message)}</div>`;
  }
}
async function showCap(id) {
  const box = whatIfBox(id);
  if (!box) return;
  box.textContent = "Galileo EWSS CAP 1.2…";
  try {
    const r = await getJson(`/v1/galileo/cap/${encodeURIComponent(id)}`);
    CAP_CACHE[id] = r.cap_xml || "";
    box.innerHTML = `<div class="ev">
      <div class="top">
        <span class="badge-galileo">Galileo EWSS CAP 1.2 (${esc(r.cap_status)})</span>
        <button type="button" class="ghost" data-action="downloadCap" data-id="${esc(id)}">${tr("Изтегли CAP .xml", "Download CAP .xml")}</button>
      </div>
      <pre class="cap mt-4">${esc(r.cap_xml)}</pre>
    </div>`;
  } catch (err) {
    box.innerHTML = `<div class="ev muted">${tr("Грешка", "Error")}: ${esc(err.message)}</div>`;
  }
}

function downloadTextFile(filename, mimeType, text) {
  const blob = new Blob([text], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function downloadCapXml(id) {
  const xml = CAP_CACHE[id];
  if (!xml) return;
  downloadTextFile(`resilience-cap-${String(id).replace(/[^a-zA-Z0-9_-]/g, "")}.xml`, "application/xml;charset=utf-8;", xml);
}

async function downloadReviewPackage(btn, kind = "compare") {
  const request = kind === "scenario" ? SCEN_STATE.costRequest : SCEN_STATE.compareRequest;
  if (!request) return;
  const prev = btn ? btn.textContent : "";
  const flash = (text) => {
    if (!btn) return;
    btn.textContent = text;
    setTimeout(() => { btn.textContent = prev; btn.disabled = false; }, 2200);
  };
  if (btn) btn.disabled = true;
  try {
    const pkg = await postJson("/v1/review/package", { kind, request });
    const id = String(pkg.run_id || "run").replace(/[^a-f0-9]/gi, "").slice(0, 12) || "run";
    downloadTextFile(`resilience-review-${id}.json`, "application/json;charset=utf-8;", JSON.stringify(pkg, null, 2));
    flash(tr("Изтеглено", "Downloaded"));
  } catch (err) {
    flash(tr("Неуспешно", "Failed"));
    if (btn) btn.title = `${tr("Грешка", "Error")}: ${err.message}`;
  }
}

// ---------------------------------------------------------------- Spreadsheet Summary & Opportunity-Cost Comparison
function downloadComparisonCsv() {
  const econ = computeS1Economics();
  if (!econ.ready) return;
  const comp = econ.comparison || {};
  const dc = comp.decision_criteria;
  const actual = SCEN_STATE.compare;
  const activeOption = actual.options.find((o) => o.option === SELECTED_OPT);
  const value = (v) => v == null ? "Unknown" : String(v);
  const bom = "\uFEFF";
  const rows = [
    [`Table 1: Conditional Opportunity-Cost Ledger (Case Study: ${econ.caseStudy?.name || "Tsarevo"}, Objective: ${comp.objective || "lowest_comprehensive_indirect_eur"}, Status: ${comp.status || ""})`],
    [
      "Option", "Conditional Verdict", "Days Without Hospital", "Detour C1 (person-h)",
      "A* Extra Vehicle-km", "C1 Time Cost (EUR)", "Fuel/VOC Cost (EUR)",
      "Excess CO2 (tonnes)", "CO2 Shadow Cost (EUR)", "Isolation C3 (people x hours)",
      "Assumed Isolation Cost (EUR)", "Emergency Relief Logistics (EUR)",
      "Stock Depletion Surcharge (EUR)", "Bypass Setup Cost (EUR)", "Any Hospital Isolation",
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
      value(o.stockEur),
      value(o.bypassSetupEur),
      value(o.hospBreached),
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
    ["Settlement", "Scaled Population", "Normal Hospital Time (min)", `Access Schedule Under Option ${SELECTED_OPT}`, "Interim Hospital Time (min; 4x4 only)", "Assumed Isolation Rate While Cut Off (EUR/day)"],
    ...econ.settlements.map((p) => {
      const days = activeOption?.hospital_cut_days;
      const stStr = days == null ? "Unknown access schedule"
        : SELECTED_OPT === 3 ? `Isolated ${days} days; conditional 4x4 access from Day ${days}`
        : `Isolated ${days} days; permanent road access from Day ${days}`;
      const timeStr = SELECTED_OPT === 3 ? value(p.bypass) : "Not applicable";
      return [tr(p.bg, p.en), value(p.scaledPop), value(p.base), stStr, timeStr, value(p.dailyIsoEur)];
    }),
  ];
  if (dc) {
    rows.push(
      [],
      ["Table 4: Separate Monetary and Access Criteria", dc.status],
      ["Money basis", dc.money_basis],
      ["Access basis", dc.access_basis],
      ["Option Code", "Non-Isolation Cost (EUR)", "Isolated Days", "Isolated Person-Days", "Access Mode", "Pareto Efficient"],
      ...(dc.options || []).map((o) => [
        o.code, value(o.non_isolation_eur), value(o.isolated_days), value(o.isolated_person_days),
        o.access_mode, value(o.pareto_efficient),
      ]),
      ["From Option", "To Option", "Extra Non-Isolation Cost (EUR)", "Avoided Isolated Person-Days", "Break-Even Base Isolation Rate (EUR/person-day)", "Preferred at Assumed Rate"],
      ...(dc.trade_offs || []).map((t) => [
        t.from_code, t.to_code, value(t.extra_non_isolation_eur), value(t.avoided_isolated_person_days),
        value(t.break_even_isolation_eur_per_person_day), t.preferred_at_assumed_rate ?? "No preference established",
      ]),
      ["Decision statement", tr(dc.statement_bg, dc.statement_en)],
      ...(dc.caveats || []).map((c) => ["Access caveat", c]),
    );
  }
  const st = comp.ranking_stress_test;
  if (st && Array.isArray(st.rows) && st.rows.length) {
    const endCols = (e) => [value(e?.value), e?.outcome || "not_tested", e?.winner_code ?? "", value(e?.margin_eur)];
    const swCols = (s) => [s?.status || "not_tested", s?.value ?? "", s?.change_pct ?? "", s?.winner_code ?? ""];
    rows.push(
      [],
      ["Table 4b: Ranking Stress Test (one assumption at a time, team uncertainty band edges)", st.status],
      ["Base lower-cost option", st.base_winner_code ?? ""],
      [
        "Parameter", "Base Value", "Factor Band", "Low Value", "Low Outcome", "Low Winner", "Low Margin (EUR)", "High Value", "High Outcome", "High Winner", "High Margin (EUR)",
        "Switch Below Status", "Switch Below Value", "Switch Below Change (%)", "Switch Below Winner",
        "Switch Above Status", "Switch Above Value", "Switch Above Change (%)", "Switch Above Winner",
      ],
      ...st.rows.map((r) => [
        r.parameter, value(r.base_value), (r.factor_band || []).join("-"), ...endCols(r.low), ...endCols(r.high),
        ...swCols(r.switching?.low), ...swCols(r.switching?.high),
      ]),
      ["Stress statement", tr(st.statement_bg, st.statement_en)],
      ["Stress method", tr(st.method_bg, st.method_en)],
      ...(st.switching_method_en ? [["Switching value method", tr(st.switching_method_bg, st.switching_method_en)]] : []),
    );
  }
  const js = comp.joint_stress_test;
  if (js && Array.isArray(js.regret_by_option) && js.regret_by_option.length) {
    rows.push(
      [],
      ["Table 4c: Joint Stress Test (all assumptions drawn together inside team bands, full re-run)", js.status],
      ["Base lower-cost option", js.base_winner_code ?? ""],
      ["Draws evaluated", js.evaluated, "Seed", js.seed],
      ["Lowest P90-regret option", js.robust_code ?? ""],
      ["Option", "Lowest Share", "Mean Regret (EUR)", "P50 Regret (EUR)", "P90 Regret (EUR)", "Max Regret (EUR)"],
      ...js.regret_by_option.map((r) => [
        r.code, r.lowest_share, value(r.mean_regret_eur), value(r.p50_regret_eur), value(r.p90_regret_eur), value(r.max_regret_eur),
      ]),
      ["Driver", "Spearman Rho", "Favours Base When"],
      ...(js.drivers || []).map((d) => [d.parameter, d.spearman_rho, d.favours_base_when]),
      ...(js.linked ? [
        ["Linked run (related assumptions share one band position)", js.linked.status, "Groups", (js.linked.groups || []).map((g) => `${g.group}: ${g.parameters.join("+")}`).join("; ")],
        ["Linked base lowest share", js.linked.held_share, "Linked lowest P90-regret option", js.linked.robust_code ?? "", "Conclusion changes", js.linked.changes_conclusion ? "yes" : "no"],
        ...(js.linked.regret_by_option || []).map((r) => [
          `linked:${r.code}`, r.lowest_share, value(r.mean_regret_eur), value(r.p50_regret_eur), value(r.p90_regret_eur), value(r.max_regret_eur),
        ]),
      ] : []),
      ["Joint stress statement", tr(js.statement_bg, js.statement_en)],
      ["Joint stress method", tr(js.method_bg, js.method_en)],
    );
  }
  rows.push(
    [],
    ["Table 5: Assumptions and Provenance"],
    ["Run manifest (JSON)", JSON.stringify(actual.run)],
    ["Parameters (JSON)", JSON.stringify(actual.parameters)],
    ["Case study (JSON)", JSON.stringify(actual.case_study)],
    ["Methodology", actual.methodology_note],
    ...econ.dataGaps.map((gap) => ["Data gap", gap]),
  );
  const schedOpts = (actual.options || []).filter((o) => Array.isArray(o.timeline) && o.timeline.length);
  if (schedOpts.length) {
    const lastDay = Math.max(...schedOpts.flatMap((o) => o.timeline.map((pt) => pt.day)));
    const dayCols = Array.from({ length: lastDay + 1 }, (_, d) => `Day ${d} (EUR)`);
    rows.push(
      [],
      ["Table 6: One-Crew Restoration Schedule and Cumulative Comprehensive Cost"],
      ["Blank day cells are beyond that option's modelled schedule; no-action stops at the model horizon, not at a repair."],
      ["Option Code", "Road A Closed (days)", "Road B Cut Off (days)", "Temporary Bypass Carries B Traffic (days)", "Bypass Opens (day)", "Permanent Repairs Complete (day)", ...dayCols],
      ...schedOpts.map((o) => {
        const byDay = Object.fromEntries(o.timeline.map((pt) => [pt.day, pt.cumulative_eur]));
        return [
          o.code, value(o.road_a_closed_days), value(o.hospital_cut_days), value(o.bypass_b_active_days),
          o.code === "bypass_b_then_a" ? value(o.hospital_cut_days) : "Not applicable",
          o.permanent_repairs_complete_day == null ? "Not within model horizon" : String(o.permanent_repairs_complete_day),
          ...dayCols.map((_, d) => (d in byDay ? String(byDay[d]) : "")),
        ];
      }),
    );
  }
  const csv = bom + rows.map((r) => r.map((c) => `"${String(c ?? "").replace(/"/g, '""')}"`).join(",")).join("\r\n");
  downloadTextFile("resilience-watch-options-s1.csv", "text/csv;charset=utf-8;", csv);
}

function downloadRepairPlanCsv() {
  if (!REPAIR) return;
  const plan = SCEN_STATE.repairPlan;
  const rows = plan?.sequence || computeWeightedSequence().rows;
  const unitById = Object.fromEntries((REPAIR.units || []).map((u) => [u.id, u]));
  const deferredIds = plan?.deferred_units || [];
  const header = [
    "Step", "Unit", "Section", "Crew", "Start Day", "End Day", "Duration (d)",
    "Repair Cost (EUR)", "Hospital Impact", "Share B", "Share C", "Share A", "Rank Delta", "Status",
  ];
  const body = rows.map((r) => [
    String(r.step), r.unit, r.name, String(r.crew ?? 1), String(r.start_day ?? 0), String(r.end_day ?? 0),
    String(r.time_days ?? unitById[r.unit]?.time_days ?? ""), String(r.cost_eur ?? ""),
    r.hosp_cut ? "Yes" : "No", String(r.share_b ?? ""), String(r.share_c ?? ""), String(r.share_a ?? ""),
    String(r.rank_delta ?? 0), "Scheduled",
  ]);
  deferredIds.forEach((uid) => {
    const u = unitById[uid] || {};
    body.push([
      "-", uid, u.name || uid, "-", "-", "-", String(u.time_days ?? ""),
      String(u.cost_eur ?? ""), (u.share_c || 0) > 0 ? "Yes" : "No",
      String(u.share_b ?? ""), String(u.share_c ?? ""), String(u.share_a ?? ""), "", "Deferred (over budget)",
    ]);
  });
  const csv = "\uFEFF" + [header, ...body].map((r) => r.map((c) => `"${String(c ?? "").replace(/"/g, '""')}"`).join(",")).join("\r\n");
  downloadTextFile(`resilience-watch-repair-${REPAIR_REGION}.csv`, "text/csv;charset=utf-8;", csv);
}

function buildShareUrl() {
  const url = new URL(window.location.href);
  const p = new URLSearchParams();
  const activeTab = document.querySelector("nav button.on")?.dataset.tab;
  if (activeTab === "repair" || ACTIVE_MODE === "repair") {
    p.set("tab", "repair");
    p.set("crews", String(SCEN_STATE.repairCrews || 1));
    if (String(SCEN_STATE.repairBudgetM ?? "").trim() !== "") p.set("budget", String(SCEN_STATE.repairBudgetM).trim());
    if (SCEN_STATE.repairHospFirst) p.set("hosp", "1");
  } else if (ACTIVE_MODE === "s1") {
    p.set("mode", "s1");
    p.set("opt", String(SELECTED_OPT));
    p.set("season", String(SCEN_STATE.s1Season));
    p.set("vot", String(SCEN_STATE.s1Vot));
    p.set("iso", String(SCEN_STATE.s1IsoEur));
    if (Number(SCEN_STATE.s1BypassEur) > 0) p.set("bypass", String(SCEN_STATE.s1BypassEur));
    if (Number(SCEN_STATE.s1StockDay) > 0) p.set("stock", String(SCEN_STATE.s1StockDay));
  } else if (ACTIVE_MODE === "s2") {
    p.set("mode", "s2");
    p.set("s2s", String(SCEN_STATE.s2Season));
  } else {
    p.set("mode", "live");
  }
  url.search = p.toString();
  return url.toString();
}

async function copyShareLink(btn) {
  const url = buildShareUrl();
  try { history.replaceState(null, "", url); } catch (_) { /* ignore history error */ }
  try { await navigator.clipboard?.writeText(url); } catch (_) { /* clipboard optional */ }
  if (btn) {
    const prev = btn.textContent;
    btn.textContent = tr("Копирано", "Copied");
    setTimeout(() => { btn.textContent = prev; }, 1600);
  }
}

let START_TAB = null, START_MODE = null;
function applyUrlState() {
  const q = new URLSearchParams(window.location.search);
  const clamp = (v, lo, hi, fb) => {
    if (v === null || v === "") return fb;
    const n = Number(v);
    return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : fb;
  };
  const bCrews = boundOf("crews", 1, 10);
  const bBud = boundOf("budget_eur", 0, 500000000);
  const bSea = boundOf("seasonal_multiplier", 1, 5);
  const bVot = boundOf("value_of_time_eur", 0, 200);
  const bIso = boundOf("daily_isolation_eur_per_person", 0, 500);
  const bSetup = boundOf("bypass_setup_eur", 0, 50000000);
  const bStD = boundOf("stock_depletion_threshold_days", 0, 90);
  if (q.get("tab") === "repair") {
    START_TAB = "repair";
    SCEN_STATE.repairCrews = Math.round(clamp(q.get("crews"), bCrews.min, bCrews.max, 1));
    if (q.has("budget") && q.get("budget") !== "") {
      SCEN_STATE.repairBudgetM = String(clamp(q.get("budget"), bBud.min / 1e6, bBud.max / 1e6, 0));
    }
    if (q.get("hosp") === "1" || q.get("hosp") === "true") SCEN_STATE.repairHospFirst = true;
  } else if (q.get("mode") === "s1" || q.get("mode") === "s2") {
    START_MODE = q.get("mode");
    if (START_MODE === "s1") {
      SELECTED_OPT = [1, 2, 3].includes(Number(q.get("opt"))) ? Number(q.get("opt")) : 1;
      SCEN_STATE.s1Region = SELECTED_OPT === 3 ? "burgas_south_4x4_tracks" : "burgas_south_rezovo";
      SCEN_STATE.s1Season = clamp(q.get("season"), bSea.min, bSea.max, SCEN_STATE.s1Season);
      SCEN_STATE.s1Vot = clamp(q.get("vot"), bVot.min, bVot.max, SCEN_STATE.s1Vot);
      SCEN_STATE.s1IsoEur = clamp(q.get("iso"), bIso.min, bIso.max, SCEN_STATE.s1IsoEur);
      if (q.has("bypass")) SCEN_STATE.s1BypassEur = clamp(q.get("bypass"), bSetup.min, bSetup.max, 0);
      if (q.has("stock")) SCEN_STATE.s1StockDay = clamp(q.get("stock"), bStD.min, bStD.max, 0);
    } else {
      SCEN_STATE.s2Season = clamp(q.get("s2s"), bSea.min, bSea.max, SCEN_STATE.s2Season);
    }
  }
}

function focusSettlement(lat, lon) {
  map.setView([lat, lon], 13);
}

function staleBannerHtml(timestamp, errMsg, retryAction) {
  const hasTs = Boolean(timestamp);
  const badge = hasTs ? tr("Остарели данни", "Stale") : tr("Грешка", "Error");
  const headline = hasTs
    ? tr(
        `Последно обновено: ${esc(local(timestamp))} (${esc(ago(timestamp))}) — данните може да не са актуални.`,
        `Last updated: ${esc(local(timestamp))} (${esc(ago(timestamp))}) — numbers may not be current.`,
      )
    : tr("Зареждането на данните се провали.", "Failed to load current data.");
  return `<div class="callout warn" role="alert">
    <div class="top">
      <span><span class="pill st-confirmed">${badge}</span> ${headline}</span>
      <button type="button" class="ghost" data-action="${esc(retryAction)}">${tr("Опитай отново", "Retry")}</button>
    </div>
    ${errMsg ? `<div class="muted">${esc(errMsg)}</div>` : ""}
  </div>`;
}

function decisionCriteriaHtml(comp) {
  const dc = comp && comp.decision_criteria;
  if (!dc || !Array.isArray(dc.options) || !dc.options.length) return "";
  const pareto = new Set(dc.pareto_codes || []);
  const modeLabel = (m) => (m === "interim_4x4_bypass" ? tr("временен 4×4", "interim 4×4") : tr("постоянен ремонт", "permanent repair"));
  const rows = dc.options.map((o) => `
      <tr class="${pareto.has(o.code) ? "dc-pareto" : "dc-dominated"}">
        <td>${esc(tr(o.label_bg, o.label_en))}</td>
        <td>${o.non_isolation_eur == null ? "—" : fmtEur(o.non_isolation_eur)}</td>
        <td>${o.isolated_person_days == null ? "—" : fmt(o.isolated_person_days)}</td>
        <td>${esc(modeLabel(o.access_mode))}</td>
        <td>${dc.status === "insufficient_data" ? "—" : (pareto.has(o.code) ? tr("да", "yes") : tr("доминиран", "dominated"))}</td>
      </tr>`).join("");
  const caveats = trList(dc.caveats_bg, dc.caveats).map(esc).join(" ");
  return `
    <div class="econ-box decision-criteria" data-status="${esc(dc.status || "")}">
      <b>${tr("Решение без парична оценка на изолацията", "Decision without monetising isolation")}</b>
      <div class="table-wrap"><table class="dc-table">
        <thead><tr>
          <th>${tr("Вариант", "Option")}</th>
          <th>${tr("Разход без изолация", "Cost excl. isolation")}</th>
          <th>${tr("Човеко-дни изолация", "Isolated person-days")}</th>
          <th>${tr("Достъп", "Access")}</th>
          <th>${tr("Ефективен", "Efficient")}</th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
      <p class="econ-note">${esc(tr(dc.statement_bg || "", dc.statement_en || ""))}</p>
      ${caveats ? `<p class="econ-note muted">${caveats}</p>` : ""}
    </div>`;
}

function rankingStressHtml(comp) {
  const st = comp && comp.ranking_stress_test;
  if (!st || !Array.isArray(st.rows) || !st.rows.length) return "";
  const optLabel = (code) => {
    const row = (comp.decision_criteria?.options || []).find((o) => o.code === code);
    return row ? tr(row.label_bg, row.label_en) : code;
  };
  const num = (v) => Number(v).toLocaleString(locale(), { maximumFractionDigits: 2 });
  const cell = (end) => {
    if (!end || end.outcome === "not_tested") return `<td class="muted">${tr("на границата", "at bound")}</td>`;
    const val = `${esc(num(end.value))}`;
    if (end.outcome === "holds") return `<td>${val} · ${tr("запазва се", "holds")}</td>`;
    if (end.outcome === "tie") return `<td class="txt-reported">${val} · ${tr("равенство", "tie")}</td>`;
    return `<td class="txt-confirmed">${val} · <b>→ ${esc(optLabel(end.winner_code))}</b></td>`;
  };
  const switchPart = (sw, sign) => {
    if (!sw || sw.status !== "found") return "";
    const pct = sw.change_pct == null ? "" : ` (${sw.change_pct > 0 ? "+" : ""}${esc(num(sw.change_pct))}%)`;
    return `<span class="${sw.within_band ? "txt-confirmed" : ""}">${sign} ${esc(num(sw.value))}${pct} → ${esc(optLabel(sw.winner_code))}</span>`;
  };
  const switchCell = (r) => {
    const sw = r.switching || {};
    const parts = [switchPart(sw.low, "≤"), switchPart(sw.high, "≥")].filter(Boolean);
    if (parts.length) return `<td class="switching">${parts.join("<br>")}</td>`;
    const states = [sw.low?.status, sw.high?.status];
    const none = states.includes("none_to_limit") && states.every((s) => s === "none_to_limit" || s === "at_limit");
    return `<td class="muted switching">${none ? tr("няма във валидния диапазон", "none in valid range") : "—"}</td>`;
  };
  const rows = st.rows.map((r) => `
      <tr data-outcome="${[r.low?.outcome, r.high?.outcome].includes("reverses") ? "reverses" : "holds"}">
        <td>${esc(tr(r.label_bg, r.label_en))} <span class="muted">(${esc(num(r.base_value))} ${esc(tr(r.unit_bg, r.unit_en))})</span></td>
        ${cell(r.low)}${cell(r.high)}${switchCell(r)}
      </tr>`).join("");
  const head = st.status === "reverses"
    ? tr(`Класирането се обръща в ${st.reversals.length} от ${st.tested_endpoints} проверки`, `Ranking reverses at ${st.reversals.length} of ${st.tested_endpoints} checks`)
    : st.status === "near_tie"
      ? tr(`Равенство в ${st.tie_endpoints} от ${st.tested_endpoints} проверки`, `Tie at ${st.tie_endpoints} of ${st.tested_endpoints} checks`)
      : tr(`Класирането се запазва в ${st.held_endpoints} от ${st.tested_endpoints} проверки`, `Ranking holds at ${st.held_endpoints} of ${st.tested_endpoints} checks`);
  return `
    <div class="econ-box ranking-stress" data-status="${esc(st.status || "")}">
      <b>${tr("Стрес тест на класирането (по едно допускане)", "Ranking stress test (one assumption at a time)")}: ${head}</b>
      <div class="table-wrap"><table class="dc-table">
        <thead><tr>
          <th>${tr("Допускане (база)", "Assumption (base)")}</th>
          <th>${tr("Долна граница", "Low edge")}</th>
          <th>${tr("Горна граница", "High edge")}</th>
          <th>${tr("Праг на обръщане (промяна)", "Switching value (change)")}</th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
      <p class="econ-note">${esc(tr(st.statement_bg || "", st.statement_en || ""))}</p>
      <p class="econ-note muted">${esc(tr(st.method_bg || "", st.method_en || ""))}</p>
      ${st.switching_method_en ? `<p class="econ-note muted">${esc(tr(st.switching_method_bg || "", st.switching_method_en))}</p>` : ""}
    </div>`;
}

function jointStressHtml(comp) {
  const js = comp && comp.joint_stress_test;
  if (!js || !Array.isArray(js.regret_by_option) || !js.regret_by_option.length) return "";
  const optLabel = (code) => {
    const row = (comp.decision_criteria?.options || []).find((o) => o.code === code);
    return row ? tr(row.label_bg, row.label_en) : code;
  };
  const pct = (s) => `${Math.round(Number(s) * 100)}%`;
  const rho = (d) => `${d.spearman_rho > 0 ? "+" : ""}${Number(d.spearman_rho).toFixed(2)}`;
  const rows = js.regret_by_option.map((r) => `
      <tr data-code="${esc(r.code)}"${r.code === js.robust_code ? ' class="robust"' : ""}>
        <td>${esc(optLabel(r.code))}${r.code === js.base_winner_code ? ` <span class="muted">(${tr("водещ при базовите стойности", "central-value leader")})</span>` : ""}</td>
        <td>${pct(r.lowest_share)}</td>
        <td>${fmtEur(r.mean_regret_eur)}</td>
        <td${r.code === js.robust_code ? ' class="txt-ok"' : ""}>${fmtEur(r.p90_regret_eur)}</td>
        <td>${fmtEur(r.max_regret_eur)}</td>
      </tr>`).join("");
  const drivers = (js.drivers || []).filter((d) => Math.abs(d.spearman_rho) >= 0.1).slice(0, 4)
    .map((d) => `${esc(tr(d.label_bg, d.label_en))} (ρ ${rho(d)})`).join(", ");
  const head = js.status === "holds_in_all_draws"
    ? tr(`водещият вариант е най-нисък във всички ${js.evaluated} тегления`, `leader is lowest in all ${js.evaluated} draws`)
    : tr(`водещият вариант е най-нисък в ${pct(js.held_share)} от ${js.evaluated} тегления`, `leader is lowest in ${pct(js.held_share)} of ${js.evaluated} draws`);
  return `
    <div class="econ-box joint-stress" data-status="${esc(js.status || "")}">
      <b>${tr("Съвместен стрес тест (всички допускания заедно)", "Joint stress test (all assumptions together)")}: ${head}</b>
      <div class="table-wrap"><table class="dc-table">
        <thead><tr>
          <th>${tr("Вариант", "Option")}</th>
          <th>${tr("Най-нисък в", "Lowest in")}</th>
          <th>${tr("Средно съжаление", "Mean regret")}</th>
          <th>${tr("Съжаление P90", "P90 regret")}</th>
          <th>${tr("Макс. съжаление", "Max regret")}</th>
        </tr></thead>
        <tbody>${rows}</tbody>
      </table></div>
      ${drivers ? `<p class="econ-note">${tr("Най-голямо влияние върху разликата (рангова корелация на Спирман):", "Most influential on the margin (Spearman rank correlation):")} ${drivers}</p>` : ""}
      ${js.linked ? `<p class="econ-note joint-linked" data-changes="${js.linked.changes_conclusion ? "1" : "0"}">${tr("Свързани допускания (заедно):", "Linked assumptions (moving together):")} ${tr(`водещият вариант е най-нисък в ${pct(js.linked.held_share)}`, `leader lowest in ${pct(js.linked.held_share)}`)}, ${tr("най-ниско съжаление P90", "lowest P90 regret")}: ${esc(optLabel(js.linked.robust_code))}${js.linked.changes_conclusion ? ` — <b class="txt-warn">${tr("изводът се променя", "conclusion changes")}</b>` : ""}</p>` : ""}
      <p class="econ-note">${esc(tr(js.statement_bg || "", js.statement_en || ""))}</p>
      <p class="econ-note muted">${esc(tr(js.method_bg || "", js.method_en || ""))}</p>
    </div>`;
}

function delayCurveSvg(econ) {
  const curves = econ.options.filter((o) => o.timeline && o.timeline.length >= 2);
  if (!curves.length) return "";
  const w = 360, h = 110, padL = 8, padR = 8, padT = 10, padB = 18;
  const plotW = w - padL - padR, plotH = h - padT - padB;
  const maxDay = Math.max(1, ...curves.flatMap((o) => o.timeline.map((pt) => pt.day)));
  const maxEur = Math.max(1, ...curves.flatMap((o) => o.timeline.map((pt) => pt.cumulative_eur)));
  const xAt = (day) => (padL + (day / maxDay) * plotW).toFixed(1);
  const yAt = (eur) => (padT + plotH - (eur / maxEur) * plotH).toFixed(1);
  const colByOpt = { 0: C.normal, 1: C.confirmed, 2: C.reported, 3: C.ok };
  const sDay = econ.params.stockThresholdDay;
  const threshLine = sDay > 0 && sDay <= maxDay
    ? `<line x1="${xAt(sDay)}" y1="${padT}" x2="${xAt(sDay)}" y2="${padT + plotH}" stroke="${C.suspected}" stroke-width="1" stroke-dasharray="2 3"/>
       <text x="${Math.min(w - 34, Number(xAt(sDay)) + 3)}" y="${padT + 9}" fill="${C.suspected}" font-size="9">${tr("Праг", "Thresh")} ${sDay}д</text>`
    : "";
  const lines = curves.map((o) => {
    const pts = o.timeline.map((pt) => `${xAt(pt.day)},${yAt(pt.cumulative_eur)}`).join(" ");
    const sel = o.opt === SELECTED_OPT;
    return `<polyline points="${pts}" fill="none" stroke="${colByOpt[o.opt] || C.hospital}" stroke-width="${sel ? 2.8 : 1.5}" opacity="${sel ? 1 : (o.opt === 0 ? 0.55 : 0.72)}" ${o.opt === 0 ? 'stroke-dasharray="4 3"' : ""}/>`;
  }).join("");
  return `<div class="delay-chart-wrap">
    <div class="muted fs-115 mb-4"><b>${tr("Натрупване на загубите във времето ∫ l(t) dt", "Cumulative Cost of Delay ∫ l(t) dt")}</b> (0–${maxDay} ${tr("дни", "d")}, max ${fmtEur(maxEur)})</div>
    <svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" role="img" aria-label="${tr("Натрупани загуби във времето", "Cumulative cost of delay over time")}">
      <line x1="${padL}" y1="${padT}" x2="${w - padR}" y2="${padT}" stroke="${C.line}" stroke-width="0.7" stroke-dasharray="2 3"/>
      <line x1="${padL}" y1="${padT + plotH}" x2="${w - padR}" y2="${padT + plotH}" stroke="${C.line}" stroke-width="1"/>
      ${threshLine}${lines}
      <text x="${padL}" y="${h - 4}" fill="${C.muted}" font-size="9.5">${tr("Ден 0", "Day 0")}</text>
      <text x="${w - padR}" y="${h - 4}" text-anchor="end" fill="${C.muted}" font-size="9.5">${tr("Ден", "Day")} ${maxDay}</text>
      <text x="${w - padR}" y="${padT + 9}" text-anchor="end" fill="${C.muted}" font-size="9.5">${fmtEur(maxEur)}</text>
    </svg>
    <div class="delay-legend">
      <span><span class="dot dot-normal" aria-hidden="true"></span>0: ${tr("Без действие", "No action")}</span>
      <span><span class="dot dot-confirmed" aria-hidden="true"></span>1: ${tr("Първо А", "First A")}</span>
      <span><span class="dot dot-reported" aria-hidden="true"></span>2: ${tr("Първо Б", "First B")}</span>
      <span><span class="dot dot-ok" aria-hidden="true"></span>3: ${tr("Обход Б", "Bypass B")}</span>
    </div>
    <p class="econ-note muted">${tr(
      "Една бригада: всяка крива свършва при завършване на постоянните ремонти; обходът поема трафика по Б едва след изграждането му. „Без действие“ спира в края на моделния хоризонт.",
      "One crew: each curve ends when its permanent repairs finish; the bypass carries Road B traffic only after it opens. “No action” stops at the model horizon.",
    )}</p>
  </div>`;
}

function slide4SpreadsheetHtml() {
  const econ = computeS1Economics();
  if (!econ.ready) {
    return SCEN_STATE.compareError
      ? staleBannerHtml(SCEN_STATE.compareAt, SCEN_STATE.compareError, "retryCompare")
      : `<div class="card muted" role="status">${tr("Зареждане на условното сравнение на вариантите от API…", "Loading conditional option comparison from API…")}</div>`;
  }
  const activeOpt = econ.options.find((o) => o.opt === SELECTED_OPT) || econ.options[3];
  const baselineOpt = econ.options.find((o) => o.opt === 0);
  const choiceOpts = econ.options.filter((o) => o.selectable);
  const d = econ.delay;
  const p = econ.params;
  const comp = econ.comparison || {};
  const preset = activeS1Preset();
  const trafficUnknown = p.journeys == null;
  const missingCostLabel = trafficUnknown ? tr("Нужни са данни за трафик", "Needs traffic data") : tr("Неизвестно", "Unknown");

  const sRowStatus = (s) => {
    if (SELECTED_OPT === 1) return `<span class="cell-bad">${tr(`Отрязано ${p.horizon}д`, `Cut ${p.horizon}d`)} (+${fmtEur(s.dailyIsoEur)}/${tr("д", "d")})</span>`;
    if (SELECTED_OPT === 2) return `<span class="cell-warn">${tr(`Отрязано ${p.daysB}д`, `Cut ${p.daysB}d`)} (+${fmtEur(s.dailyIsoEur)}/${tr("д", "d")})</span>`;
    return `<span class="cell-good">${s.bypass} ${tr(`мин (Ден ${p.bypassB})`, `min (Day ${p.bypassB})`)}</span>`;
  };
  const optTitle = SELECTED_OPT === 1 ? tr("Вариант 1 (Първо А)", "Option 1 (First A)")
    : SELECTED_OPT === 2 ? tr("Вариант 2 (Първо Б)", "Option 2 (First B)")
    : tr(`Вариант 3 (Обход Б от Ден ${p.bypassB})`, `Option 3 (Bypass B Day ${p.bypassB})`);
  const swRate = comp.switching_isolation_eur_per_person_day_opt1_vs_opt3;

  const toneCls = (o) => (o.isLowerCost ? "tone-good" : (o.opt === 2 ? "tone-warn" : "tone-bad"));
  const badgePill = (o) => {
    if (o.compEur == null) return `<span class="pill st-suspected">${trafficUnknown ? tr("Нужни са данни за трафик", "Needs traffic data") : tr("Непълни данни", "Incomplete")}</span>`;
    if (o.isLowerCost) return `<span class="pill on">${tr("Най-нисък разход", "Lower modelled cost")}</span>`;
    const diff = o.compEur - (comp.lowest_comprehensive_indirect_eur ?? o.compEur);
    return `<span class="pill st-${o.opt === 2 ? "reported" : "confirmed"}">+${fmtEur(diff)}</span>`;
  };

  return `
    <div class="card s1-compare-card${SCEN_STATE.compareLoading ? " is-updating" : ""}">
      <div class="top">
        <div class="flex-row">
          <b>${tr("Царево · Два прекъснати пътя и един ремонтен екип", "Tsarevo · Two cut roads, one repair crew")}</b>
          ${econ.caseStudy && econ.caseStudy.dynamic_from_network === false ? `<span class="pill st-suspected">${tr("Казус-образец (фиксирани данни)", "Case-study fixture")}</span>` : ""}
        </div>
        <div class="flex-actions">
          <button type="button" class="ghost" data-action="copyLink" title="${tr("Копирай споделяем линк към сценария", "Copy shareable scenario link")}">${tr("Копирай линк", "Copy link")}</button>
          <button type="button" class="ghost" data-action="csv" title="${tr("Изтегли сравнението, критериите и допусканията в CSV", "Export comparison, decision criteria and assumptions to CSV")}">CSV</button>
          <button type="button" class="ghost" data-action="reviewPackage" title="${tr("Пакет за независима проверка: входове, резултат, SHA-256 и списък за проверка; повтаря се с scripts/rerun_review.py", "Independent review package: inputs, output, SHA-256 and reviewer checklist; rerun with scripts/rerun_review.py")}">${tr("Пакет за проверка", "Review package")}</button>
          <button type="button" class="ghost" data-action="print" title="${tr("Печат или PDF отчет", "Print or save PDF brief")}">${tr("Печат", "Print")}</button>
        </div>
      </div>
      <div class="muted fs-12 mt-4">
        ${tr("Сравнение на трите реда за действие: кое спестява най-много разходи и кога се връща достъпът до болница.", "Comparing the three repair sequences: which reduces total cost and how quickly hospital access returns.")}
      </div>
      ${econ.dataGaps.length ? `<div class="callout warn mt-8">${trList(econ.dataGapsBg, econ.dataGaps).map(esc).join(" ")}</div>` : ""}
      <div class="presets" aria-label="${tr("Бързи сценарии", "Quick scenario presets")}">
        <button type="button" class="chip ${preset === "standard" ? "active" : ""}" data-action="preset" data-preset="standard">${tr("Стандарт", "Standard")}</button>
        <button type="button" class="chip ${preset === "summer" ? "active" : ""}" data-action="preset" data-preset="summer">${tr("Летен пик ×2.5", "Summer peak ×2.5")}</button>
        <button type="button" class="chip ${preset === "transport" ? "active" : ""}" data-action="preset" data-preset="transport">${tr("Само транспорт (0 € изол.)", "Transport only (0 € iso)")}</button>
        <button type="button" class="chip ${preset === "depletion" ? "active" : ""}" data-action="preset" data-preset="depletion">${tr("Праг запаси 3д", "Stock depletion 3d")}</button>
      </div>
      ${baselineOpt ? `
        <div class="baseline-row">
          <span>${tr("База без действие", "No-action baseline")} (${esc(tr(baselineOpt.days_bg, baselineOpt.days_en))})</span>
          <span><b>${baselineOpt.compEur == null ? missingCostLabel : fmtEur(baselineOpt.compEur)}</b></span>
        </div>` : ""}
      ${choiceOpts.map((o) => `
        <div class="opt-card ${toneCls(o)} ${o.opt === SELECTED_OPT ? "active-card" : ""}" data-action="option" data-opt="${Number(o.opt)}" tabindex="0" role="button" aria-pressed="${o.opt === SELECTED_OPT}">
          <div class="opt-head">
            <b>${esc(tr(o.name_bg, o.name_en))}</b>
            ${badgePill(o)}
          </div>
          <div class="opt-metrics">
            <div class="opt-metric">
              <small>${tr("Достъп до болница", "Hospital access")}</small>
              <b class="${o.cls}">${esc(tr(o.days_bg, o.days_en))} ${o.opt === 3 ? tr("без връзка", "isolated") : tr("отрязани", "cut off")}</b>
              <div class="bar-track"><div class="bar-fill ${o.barToneCls || "fill-hospital"}" data-pct="${o.barPct}"></div></div>
              <small>${o.opt === 3 ? tr(`Достъп 4×4 от Ден ${p.bypassB}`, `4×4 access Day ${p.bypassB}`) : `${fmt(p.scaledPopB)} ${tr("души чакат", "residents wait")}`}</small>
            </div>
            <div class="opt-metric">
              <small>${tr("Моделиран пълен разход", "Total modelled cost")}</small>
              <b>${o.compEur == null ? missingCostLabel : fmtEur(o.compEur)}</b>
              ${o.mc
                ? `<div class="sub-range">MC P10–90: ${fmtShortEur(o.mc.p10_eur)} – ${fmtShortEur(o.mc.p90_eur)}${o.winProb != null ? ` · <b>${Math.round(o.winProb * 100)}%</b> ${o.winProbJoint ? tr("най-нисък в съвместния тест", "lowest in joint test") : tr("най-нисък", "lowest")}` : ""}</div>`
                : (o.uncertaintyRange ? `<div class="sub-range">${tr("Диапазон:", "Range:")} ${fmtShortEur(o.uncertaintyRange.low)} – ${fmtShortEur(o.uncertaintyRange.high)}</div>` : "")}
              <small>${tr("Обходи C1:", "Detour C1:")} ${o.c1Ph == null ? (trafficUnknown ? tr("нужен трафик", "needs traffic") : tr("неизв.", "Unknown")) : `${fmt(o.c1Ph)} ${tr("ч.ч.", "p-h")}`}</small>
              <span class="why-hint">${tr("Защо това число?", "Why this number?")}</span>
            </div>
          </div>
        </div>`).join("")}
      ${WHY_KEY && /^opt[123]$/.test(WHY_KEY) ? whyCardHtml(WHY_KEY, SCEN_STATE.cost, econ) : ""}
      <div class="econ-note">
        ${activeOpt.compEur == null
          ? (trafficUnknown
              ? tr("Нужни са данни за трафик за оценка на разходите.", "Needs traffic data to evaluate total modelled cost.")
              : tr("Липсват входни данни за пълната сума.", "Missing inputs for the total modelled cost."))
          : `${tr("Точен сбор за", "Exact sum for")} <b>${optTitle}</b>: ` +
            `${tr("C1 време", "C1 time")} ${fmtEur(activeOpt.c1Eur)} + ` +
            `${tr("Изолация", "Isolation")} ${fmtEur(activeOpt.isoEur)} + ` +
            `${tr("Гориво", "Fuel")} ${fmtEur(activeOpt.fuelVocEur)} + ` +
            `CO₂ ${fmtEur(activeOpt.co2Eur)} + ` +
            `${tr("Логистика", "Logistics")} ${fmtEur(activeOpt.logisticsEur)}` +
            (activeOpt.stockEur > 0 ? ` + ${tr("Изчерпване на запаси", "Stock depletion")} ${fmtEur(activeOpt.stockEur)}` : "") +
            (activeOpt.bypassSetupEur > 0 ? ` + ${tr("Обход", "Bypass")} ${fmtEur(activeOpt.bypassSetupEur)}` : "") +
            ` = <b>${fmtEur(activeOpt.compEur)}</b>.`}
      </div>
      <p class="econ-note">${tr(
        "Картите, банерът и оценката използват един и същ пълен разход: време, изолация, гориво, CO₂ и логистика. Сравнението е хипотетичен ремонтен план, не исторически разчет. C1 тук е максимален обход × трафик; картите по-долу използват OD допускания — различни методи, не наблюдавани загуби.",
        "Cards, banner and verdict use the same comprehensive cost: time, isolation, fuel, CO₂ and logistics. This is a hypothetical repair plan, not a historical ledger. C1 here uses maximum detour × traffic; the cards below use assumed OD shares — different methods, not observed losses."
      )}</p>
      ${evidenceLedgerHtml(SCEN_STATE.compare?.evidence_ledger)}
      <details class="drawer proof-drawer" id="proofDrawer" ${typeof PROOF_DRAWER_OPEN !== "undefined" && PROOF_DRAWER_OPEN ? "open" : ""}>
        <summary>${tr("Математическо доказателство: Парето, стрес тестове и крива", "Analytical proof: Pareto frontier, stress tests & delay curve")} <span>▾</span></summary>
        ${decisionCriteriaHtml(comp)}
        ${rankingStressHtml(comp)}
        ${jointStressHtml(comp)}
        ${delayCurveSvg(econ)}
        <div class="econ-box">
          <b>${tr("Резултат за избрания ред:", "Summary for selected option:")} ${optTitle}</b>
          <div class="econ-grid">
            <div class="econ-item good">
              <b>${tr("Какво печелим:", "What we gain:")}</b><br>
              ${esc(tr(activeOpt.gain_bg, activeOpt.gain_en))}<br>
              <span class="muted">${tr("Избегната загуба спрямо без действие:", "Avoided loss vs no action:")} <b>${fmtEur(activeOpt.compSavedVsNoAction)}</b></span>
            </div>
            <div class="econ-item ${activeOpt.isLowerCost ? "warn" : "bad"}">
              <b>${tr("Алтернативен разход:", "Opportunity cost:")}</b><br>
              ${esc(tr(activeOpt.sac_bg, activeOpt.sac_en))}<br>
              <span class="muted">${tr("Само транспорт (без монет. изолация):", "Transport-only (no monetized isolation):")} <b>${fmtEur(activeOpt.transportOnlyEur)}</b></span>
            </div>
          </div>
          <div class="econ-delay-row">
            <div><b>${tr("Цена на забавянето за +24 ч (+1 ден):", "Marginal cost of delay per +24 h (+1 day):")}</b></div>
            <div>• <b>${tr("Път А (Китен, +106.3 км):", "Road A (Kiten, +106.3 km):")}</b> ${d.c1APhDay == null ? tr("нужни са данни за трафик", "needs traffic data") : `+${fmt(d.c1APhDay)} ${tr("ч.ч.", "p-h")} = <b>+${fmtEur(d.c1AEurDay)} / ${tr("ден", "day")}</b> (${fmtEur(d.c1AEurHour)}/${tr("ч", "h")}, +${fmt(d.vehKmADay)} ${tr("авт.-км", "veh-km")})`}</div>
            <div>• <b>${tr("Път Б (Царево–Ахтопол):", "Road B (Tsarevo–Ahtopol):")}</b> <b>+${fmt(d.c3BPhDay)} ${tr("ч.ч.", "p-h")}</b> ${tr("без болница", "cut off")} (${fmt(p.scaledPopB)} ${tr("души", "pop")}) + <b>+${fmtEur(d.isoBEurDay)} / ${tr("ден", "day")}</b>${d.c1BBypassEurDay == null ? "" : ` (${tr("обход +7.54 км:", "bypass +7.54 km:")} <b>+${fmtEur(d.c1BBypassEurDay)} / ${tr("ден", "day")}</b>)`}</div>
          </div>
          <div class="econ-note">
            <b>${tr("Ограничения и преки разходи:", "Direct costs & bypass caveats:")}</b>
            ${tr(
              `Постоянните ремонти са еднакви за всички варианти и са изключени. Временният обход/понтон (Вариант 3) е допълнителна намеса — заложена цена: ${fmtEur(p.bypassSetupEur || 0)}${comp.bypass_max_affordable_eur != null ? ` (праг на изгодна цена спрямо Вар. 1: ${fmtEur(comp.bypass_max_affordable_eur)})` : ""}. Горският 4×4 маршрут не замества стандартна линейка и изисква проходимост и високопроходим медицински транспорт.`,
              `Permanent repairs are identical across sequences and excluded. Option 3's interim bypass is an extra cost — currently entered: ${fmtEur(p.bypassSetupEur || 0)}${comp.bypass_max_affordable_eur != null ? ` (break-even ceiling vs Opt 1: ${fmtEur(comp.bypass_max_affordable_eur)})` : ""}. The 4×4 forestry track assumes passability and high-clearance ambulance capacity rather than ordinary passenger cars.`
            )}
          </div>
        </div>
      </details>
    </div>

    <details class="drawer" id="settleDrawer" ${SETTLE_DRAWER_OPEN ? "open" : ""}>
      <summary>${tr(`Засегнати селища (${econ.settlements.length} · ${fmt(p.scaledPopB)} души)`, `Affected settlements (${econ.settlements.length} · ${fmt(p.scaledPopB)} residents)`)} <span>▾</span></summary>
      <div class="table-wrap">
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
            ${econ.settlements.map((s) => {
              const placeName = s.en || s.name || s.bg || "";
              return `
              <tr class="opt-row spatial-row" data-focus-place="${esc(placeName)}" data-action="focusPlace" data-place="${esc(placeName)}" tabindex="0">
                <td><b>${esc(tr(s.bg, s.en))}</b></td>
                <td class="num">${fmt(s.scaledPop)}</td>
                <td class="num">${s.base} ${tr("мин", "min")}</td>
                <td>${sRowStatus(s)}</td>
              </tr>`;
            }).join("")}
          </tbody>
        </table>
      </div>
    </details>

    <details class="drawer" id="advEconDrawer" ${ADV_DRAWER_OPEN ? "open" : ""}>
      <summary>${tr("Икономическа обосновка и проверка за двойно броене", "Economic basis & double-counting check")} <span>▾</span></summary>
      <div class="econ-delay-row">
        <div>
          <b>${tr("Подробен разчет за", "Detailed breakdown for")} ${optTitle}:</b>
          ${activeOpt.compEur == null
            ? (trafficUnknown ? tr("нужни са данни за трафик", "needs traffic data") : tr("непълни входни данни (неизвестен общ разход)", "insufficient inputs (total unknown)"))
            : `${fmt(activeOpt.extraVehKm)} ${tr("авт.-км", "veh-km")} · ${tr("Подсума C1+Изол:", "Subtotal C1+Iso:")} ${fmtEur(activeOpt.totEur)} + ${tr("Гориво", "Fuel")} (${p.vocEurKm} €/km): ${fmtEur(activeOpt.fuelVocEur)} + CO₂ (${p.co2GPerKm} g/km @ ${p.carbonEurTonne} €/t, ${activeOpt.co2Tonnes} t): ${fmtEur(activeOpt.co2Eur)} + ${tr("Логистика", "Logistics")} (${p.logEurPersonDay} €/d): ${fmtEur(activeOpt.logisticsEur)}${activeOpt.bypassSetupEur > 0 ? ` + ${tr("Обход", "Bypass")}: ${fmtEur(activeOpt.bypassSetupEur)}` : ""} = <b>${fmtEur(activeOpt.compEur)}</b>`}
        </div>
        ${swRate != null ? `<div class="muted">${tr(`Праг на превключване (Вар. 1 спрямо Вар. 3): ≈ ${swRate} €/човекоден изолация.`, `Model switching threshold (Option 1 vs Option 3): ≈ ${swRate} EUR/person/day isolation.`)}</div>` : ""}
        <div class="econ-note">
          <b>${tr("Откъде идват ставките:", "Where the unit rates come from:")}</b><br>
          • <b>${p.vot} €/ч (VOT):</b> ${tr("стойност на загубеното време при обход (условен ориентир по Наръчника на ЕК/ЕИБ за външните транспортни разходи, адаптиран за България; изменяем).", "value of lost detour travel time (assumed benchmark from EU/EIB Handbook on External Costs of Transport, BG-adjusted; editable).")}<br>
          • <b>${p.isoEurDayRate} €/д (${tr("изолация", "isolation")}):</b> ${tr("илюстративна условна оценка за дневна домакинска/икономическа загуба при пълна липса на пътен достъп (задайте 0 € за оценка само на транспортните разходи).", "illustrative assumed placeholder for daily household/economic loss under total road cut-off (set to 0 € to evaluate transport costs alone).")}<br>
          <b>${tr("Проверка за двойно броене:", "Double-counting check:")}</b>
          ${tr(
            "C1 (време) се начислява само за пренасочени пътувания по отворен обход; изолацията — само за дни без никакъв достъп (нулево припокриване за един и същ човекоден). Гориво и CO₂ измерват допълнителните километри, а не времето.",
            "C1 (time) counts only rerouted trips on an open detour; isolation counts only days with no road access (zero overlap on the same person-day). Fuel and CO₂ measure extra vehicle-km rather than time."
          )}
        </div>
        <div class="provenance-row">
          <span class="label">Observed</span> ${tr("OSM граф, маршрутни обходи (+106.3 / +7.54 км), болница и селища", "OSM graph, routed detours (+106.3 / +7.54 km), hospital & settlements")} ·
          <span class="label">Modelled</span> ${tr("C1 време, C3 изолация, гориво, CO₂ и логистика", "C1 time, C3 isolation, fuel, CO₂ & relief logistics")} ·
          <span class="label">Assumed</span> ${tr(`трафик ${p.journeys ?? "неизв."} авт./д, VOT ${p.vot} €/ч, изол. ${p.isoEurDayRate} €/д`, `AADT ${p.journeys ?? "unknown"} veh/d, VOT ${p.vot} €/h, iso ${p.isoEurDayRate} €/d`)}
        </div>
      </div>
    </details>
`;
}

function focusSlide4Option(optNum) {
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
}

// ---------------------------------------------------------------- scenario runner
async function selectMode(mode) {
  const mySeq = ++scenReqSeq;
  ++netReqSeq;
  map.closePopup();
  if (mode === "repair_jump") {
    activateTab("repair");
    if (!REPAIR && !repairLoading) await loadRepair(false);
    syncMapHud();
    return;
  }
  clearRepair();
  ACTIVE_MODE = mode;
  syncMapHud();
  WHY_KEY = null;
  SCEN_STATE.error = null;
  if (mode === "live") {
    SCEN_STATE.loading = false;
    SCEN_STATE.cost = null;
    SCEN_STATE.costRequest = null;
    SCEN_STATE.uploadRequest = null;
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
  const reports = SCEN_STATE.closureReports[`${ACTIVE_MODE}:${targetRegion}`];
  if (reports && reports.length) payload.closure_confirmations = reports;

  const cacheKey = JSON.stringify({ mode: ACTIVE_MODE, targetRegion, payload });
  const cached = SCEN_CACHE[cacheKey];

  SCEN_STATE.loading = true;
  renderSituation();
  renderAnalystTab();

  try {
    if (cached) {
      if (ACTIVE_REGION !== targetRegion) await loadNetwork(targetRegion, true);
      if (mySeq !== scenReqSeq) return;
      SCEN_STATE.cost = cached.cost;
      SCEN_STATE.costRequest = payload;
      SCEN_STATE.uploadRequest = null;
      SCEN_STATE.brief = cached.brief;
      SCEN_STATE.costAt = new Date().toISOString();
      return;
    }
    const netPromise = ACTIVE_REGION !== targetRegion ? loadNetwork(targetRegion, true) : Promise.resolve();
    const [costJson] = await Promise.all([
      postJson("/v1/costs/scenario", { ...payload, include_brief: true }),
      netPromise,
    ]);
    const briefJson = costJson.brief;
    if (mySeq !== scenReqSeq) return;
    SCEN_CACHE[cacheKey] = { cost: costJson, brief: briefJson };
    SCEN_STATE.cost = costJson;
    SCEN_STATE.costRequest = payload;
    SCEN_STATE.uploadRequest = null;
    SCEN_STATE.brief = briefJson;
    SCEN_STATE.costAt = new Date().toISOString();
  } catch (err) {
    if (mySeq !== scenReqSeq) return;
    SCEN_STATE.error = err.message;
  } finally {
    if (mySeq === scenReqSeq) {
      SCEN_STATE.loading = false;
      paintScenarioOverlay();
      renderSituation();
      renderAnalystTab();
    }
  }
}

function s1HistoryHtml() {
  if (S1_PHASES_ERROR) return staleBannerHtml(null, S1_PHASES_ERROR, "retryS1Phases");
  if (!S1_PHASES || !Array.isArray(S1_PHASES.phases)) {
    return `<div class="card muted" role="status">${tr("Зареждане на историческите фази за S1…", "Loading S1 historical phases…")}</div>`;
  }
  const statusPillCls = { established: "st-reopened", announced: "st-suspected", assumed: "st-reported" };
  const statusText = {
    established: tr("установено (established)", "established"),
    announced: tr("обявено (announced)", "announced"),
    assumed: tr("допускане (assumed)", "assumed"),
  };
  const phasesHtml = S1_PHASES.phases.map((p) => {
    const href = safeUrl(p.source_url);
    const srcLabel = tr(p.source_label_bg || p.source_label_en || "Източник", p.source_label_en || p.source_label_bg || "Source");
    const retrievedDate = String(p.retrieved_at || "").slice(0, 10);
    const unkFields = [
      p.geometry === "unknown" ? tr("геометрия: неизвестна", "geometry: unknown") : "",
      p.exact_hours === "unknown" ? tr("точни часове: неизвестни", "exact hours: unknown") : "",
      p.vehicle_restrictions === "unknown" ? tr("ограничения за МПС: неизвестни", "vehicle restrictions: unknown") : "",
    ].filter(Boolean);
    return `<div class="econ-item">
      <div class="top">
        <b>${esc(tr(p.window_bg, p.window_en))} · ${esc(tr(p.label_bg, p.label_en))}</b>
        <span class="pill ${statusPillCls[p.status] || "st-normal"}">${esc(statusText[p.status] || p.status)}</span>
      </div>
      <div class="econ-note">${esc(tr(p.summary_bg, p.summary_en))}</div>
      ${unkFields.length ? `<div class="muted">${esc(unkFields.join(" · "))}</div>` : ""}
      <div class="muted">${href ? `<a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(srcLabel)}</a>` : esc(srcLabel)}${retrievedDate ? ` · ${tr("извлечено", "retrieved")} ${esc(retrievedDate)}` : ""}</div>
    </div>`;
  }).join("");
  return `<div class="card">
    <b>${esc(tr(S1_PHASES.title_bg, S1_PHASES.title_en))}</b>
    ${phasesHtml}
    <p class="econ-note">${esc(tr(S1_PHASES.caveat_bg, S1_PHASES.caveat_en))}</p>
  </div>`;
}

function scenarioBarHtml() {
  const showEconInputs = ACTIVE_MODE === "s1";
  const econ = computeS1Economics();
  const bSea = boundOf("seasonal_multiplier", 1, 5);
  const bVot = boundOf("value_of_time_eur", 0, 200);
  const bIso = boundOf("daily_isolation_eur_per_person", 0, 500);
  const bSetup = boundOf("bypass_setup_eur", 0, 50000000);
  const bA = boundOf("repair_days_a", 0.5, 90);
  const bB = boundOf("repair_days_b", 0.5, 90);
  const bByp = boundOf("bypass_days_b", 0.5, 90);
  const bStD = boundOf("stock_depletion_threshold_days", 0, 90);
  const bStM = boundOf("stock_depletion_multiplier", 1, 5);
  const minPos = (b) => (b.exclusiveMin ? Math.max(0.5, b.min) : b.min);
  const maxByp = Math.min(bByp.max, Number(SCEN_STATE.s1DaysB || bB.max));
  const leadText = ACTIVE_MODE === "live"
    ? tr(
        "Поток на живо за Южно Бургаско (АПИ, Copernicus, GloFAS, Meteoalarm). Кликнете върху мост на картата за 24 ч оценка.",
        "Live monitoring for Burgas South (Road Agency, Copernicus, GloFAS, Meteoalarm). Click any crossing on the map for a 24 h impact estimate."
      )
    : ACTIVE_MODE === "custom"
      ? tr(
          "Потребителска симулация (единичен мост или качен GeoJSON полигон): прекъсвания C1–C5 и обходи.",
          "Custom hazard simulation (single crossing or uploaded GeoJSON polygon): C1–C5 impact & detours."
        )
      : ACTIVE_MODE === "s2"
      ? tr(
          "Сценарий S2 (Copernicus EMSR738): горски пожар, засегнати обекти и обходни маршрути. Затворените пътища са моделирани, не потвърдени на терен.",
          "S2 replay (Copernicus EMSR738): wildfire footprint, affected facilities and detour routes. Road closures are modelled, not field-confirmed."
        )
      : tr(
          `Изберете ред на ремонт по-долу, за да видите ефекта върху ${fmt(econ.params.scaledPopB)} жители и цената на закъснението.`,
          `Choose a repair sequence below to compare total delay cost and hospital access for ${fmt(econ.params.scaledPopB)} residents.`
        );
  return `
    <p class="lead-line">${leadText}</p>
    ${ACTIVE_MODE === "s1" ? s1HistoryHtml() : ""}
    <div class="seg" role="tablist" aria-label="${tr("Режим на обстановка", "Situation mode")}">
      <button type="button" id="modeLive" class="${ACTIVE_MODE === "live" ? "active" : ""}">${tr("На живо", "Live")}</button>
      <button type="button" id="modeS1" class="${ACTIVE_MODE === "s1" ? "active" : ""}">${tr("Царево (А/Б)", "Tsarevo (A/B)")}</button>
      <button type="button" id="modeS2" class="${ACTIVE_MODE === "s2" ? "active" : ""}">${tr("Пожар (S2)", "Fire (S2)")}</button>
    </div>
    <details class="drawer" id="scenarioDrawer" ${DRAWER_OPEN ? "open" : ""}>
      <summary>${tr("Параметри на сценария и допускания", "Scenario parameters & assumptions")} <span>▾</span></summary>
        ${SCEN_STATE.inputWarning ? `<div class="callout warn" role="alert">${esc(SCEN_STATE.inputWarning)}</div>` : ""}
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
            <label>${tr("Сезон ×", "Season ×")} <input id="s1Season" type="number" min="${bSea.min}" max="${bSea.max}" step="0.5" value="${SCEN_STATE.s1Season}" class="w-xs"></label>
            <label>${tr("Време (€/ч)", "VOT (€/h)")} <input id="s1Vot" type="number" min="${bVot.min}" max="${bVot.max}" step="0.5" value="${SCEN_STATE.s1Vot}" class="w-sm"></label>
            <label>${tr("Изолация (€/д)", "Isolation (€/d)")} <input id="s1IsoEur" type="number" min="${bIso.min}" max="${bIso.max}" step="5" value="${SCEN_STATE.s1IsoEur}" class="w-sm"></label>
            <label>${tr("Обход/понтон (€)", "Bypass setup (€)")} <input id="s1BypassEur" type="number" min="${bSetup.min}" max="${bSetup.max}" step="10000" value="${SCEN_STATE.s1BypassEur}" class="w-lg"></label>
          </div>
          <div class="form-row">
            <label>${tr("Ремонт А (д)", "Repair A (d)")} <input id="s1DaysA" type="number" min="${minPos(bA)}" max="${bA.max}" step="0.5" value="${SCEN_STATE.s1DaysA}" class="w-xs"></label>
            <label>${tr("Ремонт Б (д)", "Repair B (d)")} <input id="s1DaysB" type="number" min="${minPos(bB)}" max="${bB.max}" step="0.5" value="${SCEN_STATE.s1DaysB}" class="w-xs"></label>
            <label>${tr("Обход Б (д)", "Bypass B (d)")} <input id="s1BypassDays" type="number" min="${minPos(bByp)}" max="${maxByp}" step="0.5" value="${SCEN_STATE.s1BypassDays}" class="w-xs"></label>
            <label>${tr("Праг запаси (д, 0=изкл.)", "Stock thresh (d, 0=off)")} <input id="s1StockDay" type="number" min="${bStD.min}" max="${bStD.max}" step="0.5" value="${SCEN_STATE.s1StockDay}" class="w-xs"></label>
            <label>${tr("Множител ×", "Stock ×")} <input id="s1StockMult" type="number" min="${bStM.min}" max="${bStM.max}" step="0.1" value="${SCEN_STATE.s1StockMult}" class="w-xs"></label>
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
            <label>${tr("Сезон ×", "Season ×")} <input id="s2Season" type="number" min="${bSea.min}" max="${bSea.max}" step="0.5" value="${SCEN_STATE.s2Season}" class="w-xs"></label>
            <button class="ghost" id="s2Rerun">${tr("Обнови", "Update")}</button>
          </div>` : ""}
      </details>`;
}

let s1CompareTimer = null;
function bindScenarioControls() {
  const applyEconUi = () => {
    clearTimeout(s1CompareTimer);
    s1CompareTimer = setTimeout(() => {
      fetchS1Compare();
      if (ACTIVE_MODE === "s1") runSelectedScenario();
    }, 200);
  };
  const bindNum = (id, prop, boundKey, fbMin, fbMax, fallback) => {
    $(id)?.addEventListener("change", (e) => {
      const b = boundOf(boundKey, fbMin, fbMax);
      const minV = b.exclusiveMin ? Math.max(0.5, b.min) : b.min;
      const capMax = prop === "s1BypassDays" ? Math.min(b.max, SCEN_STATE.s1DaysB) : b.max;
      const raw = e.target.value;
      const num = raw === "" ? fallback : Number(raw);
      if (!Number.isFinite(num) || (b.exclusiveMin ? num <= b.min : num < minV) || num > capMax) {
        const rangeStr = b.exclusiveMin ? `>${b.min}–${capMax}` : `${minV}–${capMax}`;
        SCEN_STATE.inputWarning = tr(
          `Стойността е извън допустимия диапазон (${rangeStr}) и е ограничена.`,
          `Input outside allowed range (${rangeStr}); clamped to valid bounds.`,
        );
      } else {
        SCEN_STATE.inputWarning = null;
      }
      const clamped = Number.isFinite(num) ? Math.min(capMax, Math.max(minV, num)) : fallback;
      SCEN_STATE[prop] = clamped;
      e.target.value = String(clamped);
      if (prop === "s1DaysB" && SCEN_STATE.s1BypassDays > SCEN_STATE.s1DaysB) {
        SCEN_STATE.s1BypassDays = SCEN_STATE.s1DaysB;
      }
      applyEconUi();
    });
  };
  $("#modeLive")?.addEventListener("click", () => selectMode("live"));
  $("#modeS1")?.addEventListener("click", () => selectMode("s1"));
  $("#modeS2")?.addEventListener("click", () => selectMode("s2"));
  $("#scenarioDrawer")?.addEventListener("toggle", (e) => { DRAWER_OPEN = e.target.open; });
  $("#settleDrawer")?.addEventListener("toggle", (e) => { SETTLE_DRAWER_OPEN = e.target.open; });
  $("#advEconDrawer")?.addEventListener("toggle", (e) => { ADV_DRAWER_OPEN = e.target.open; });
  $("#detailDrawer")?.addEventListener("toggle", (e) => { DETAIL_DRAWER_OPEN = e.target.open; });
  $("#proofDrawer")?.addEventListener("toggle", (e) => { PROOF_DRAWER_OPEN = e.target.open; });
  $("#s1Bound")?.addEventListener("change", (e) => { SCEN_STATE.s1Region = e.target.value; SELECTED_OPT = e.target.value === "burgas_south_4x4_tracks" ? 3 : 1; runSelectedScenario(); });
  $("#s1Dur")?.addEventListener("change", (e) => { SCEN_STATE.s1Hours = Number(e.target.value); runSelectedScenario(); });
  $("#s1Traff")?.addEventListener("change", (e) => { SCEN_STATE.s1Journeys = e.target.value; applyEconUi(); });
  bindNum("#s1Season", "s1Season", "seasonal_multiplier", 1, 5, 1);
  bindNum("#s1Vot", "s1Vot", "value_of_time_eur", 0, 200, 12.5);
  bindNum("#s1IsoEur", "s1IsoEur", "daily_isolation_eur_per_person", 0, 500, 30);
  bindNum("#s1BypassEur", "s1BypassEur", "bypass_setup_eur", 0, 50000000, 0);
  bindNum("#s1DaysA", "s1DaysA", "repair_days_a", 0.5, 90, 3);
  bindNum("#s1DaysB", "s1DaysB", "repair_days_b", 0.5, 90, 6);
  bindNum("#s1BypassDays", "s1BypassDays", "bypass_days_b", 0.5, 90, 1);
  bindNum("#s1StockDay", "s1StockDay", "stock_depletion_threshold_days", 0, 90, 0);
  bindNum("#s1StockMult", "s1StockMult", "stock_depletion_multiplier", 1, 5, 1.5);
  $("#s2Rerun")?.addEventListener("click", () => {
    const bSea = boundOf("seasonal_multiplier", 1, 5);
    const num = Number($("#s2Season")?.value ?? 1);
    if (!Number.isFinite(num) || num < bSea.min || num > bSea.max) {
      SCEN_STATE.inputWarning = tr(
        `Сезонният множител трябва да е между ${bSea.min} и ${bSea.max}.`,
        `Season multiplier must be between ${bSea.min} and ${bSea.max}.`,
      );
    } else {
      SCEN_STATE.inputWarning = null;
    }
    SCEN_STATE.s2Season = Number.isFinite(num) ? Math.min(bSea.max, Math.max(bSea.min, num)) : 1;
    runSelectedScenario();
  });
}

function methodologyDossierHtml() {
  return `
    <div class="method-section">
      <h4>${tr("1. C1 OD гравитационен модел и IPF калибриране", "1. C1 OD Gravity & IPF Calibration")}</h4>
      <div class="eq-block">w_ij = pop_i · pop_j · exp(−β · t0_ij)</div>
      <p>${tr(
        "Относителните матрични тегла се изчисляват по фиксираната базова мрежа без прекъсвания (най-кратко време t0_ij в изходния граф), което гарантира монотонност при добавяне на затваряния. При зададен трафик по множество участъци потоците се съгласуват чрез итеративно пропорционално напасване (IPF / проекция на Брегман) и се валидират чрез кръстосана проверка с изключване на един участък (LOO MAPE) в диапазона β ∈ [0.02, 0.10].",
        "Baseline trip weights are computed on the fixed no-closure graph (shortest intact travel time t0_ij), ensuring monotonicity when closures accumulate. Multi-crossing traffic counts are reconciled via Bregman/IPF projection and evaluated with Held-Out Leave-One-Out (LOO) MAPE cross-validation across β ∈ [0.02, 0.10]."
      )}</p>
      <p class="muted">${tr(
        "Строго неадитивен с C3: C1 отчита само пренасочените пътувания по отворен обход; прекъснатите OD двойки се отчитат отделно като неосъществено търсене (никога като 0 загуба).",
        "Strictly non-additive with C3: C1 values rerouted trips on open detours only; severed OD pairs are tracked explicitly as unserved demand (never reported as 0 loss)."
      )}</p>
    </div>

    <div class="method-section">
      <h4>${tr("2. C2 прагове за достъп, C3 изолация и C6 сравнителен разчет", "2. C2 Access Thresholds, C3 Isolation Exposure & C6 Comparative Ledger")}</h4>
      <div class="eq-block">${tr(
        "C3 = pop_изол · s_сезон · Δt_ч  |  C6 = C1_EUR + Изол._EUR + VOC + CO₂ + Логистика + Обход",
        "C3 = pop_isolated · s_season · Δt_h  |  C6 = C1_EUR + Iso_EUR + VOC + CO₂ + Logistics + Bypass"
      )}</div>
      <p>${tr(
        "C2 отчита населението, чийто най-бърз маршрут по отворения граф преминава прага (напр. ≤ 30 → > 30 мин за ниво 1 жизненоважни обекти или пълно отрязване). C3 измерва календарната експозиция в души × часове за напълно изолираните селища. C6 добавя експлоатационни разходи за гориво (VOC), сянка на цената на CO₂, спешна логистика, цена на временен обход, прагове на обръщане по един параметър (OAT) и съвместно съжаление Монте Карло (P90).",
        "C2 counts residents whose fastest open-facility path crosses threshold_min (e.g. ≤ 30 → > 30 min for life-critical care, or isolated). C3 reports wall-clock people × hours for completely disconnected settlements. C6 adds fuel/VOC, CO₂ shadow cost, relief logistics, interim bypass setup, OAT switching thresholds, and Joint Monte Carlo P90 Regret."
      )}</p>
    </div>

    <div class="method-section">
      <h4>${tr("3. Интеграл на загубата на устойчивост по Бруно и VOI полеви приоритет", "3. Bruneau Resilience Loss Integral & VOI Field Triage")}</h4>
      <div class="eq-block">${tr(
        "R_loss = ∫₀ᵀ h(t) dt  |  VOI_прокси = p·(1 − p)·H  спрямо  EVPI_бин = 0.5 · min(p, 1 − p) · H",
        "R_loss = ∫₀ᵀ h(t) dt  |  VOI_proxy = p·(1 − p)·H  vs  EVPI_binary = 0.5 · min(p, 1 − p) · H"
      )}</div>
      <p>${tr(
        "Стъпаловидният интеграл по Бруно R_loss = ∫₀ᵀ h(t) dt измерва кумулативните дни на нарушена функционалност в многоекипния график спрямо базовата линия с 1 екип и нефинансирания остатък. Полевият VOI триаж сравнява показателя на Бернули p·(1 − p)·H с точната бинарна симетрична стойност на съвършената информация EVPI = 0.5 · min(p, 1 − p) · H по типови стойности за трафика според класа път (без магически константи и без двойно броене на обхода при прекъснат път).",
        "The step-function Bruneau integral R_loss = ∫₀ᵀ h(t) dt quantifies cumulative normalized downtime across multi-crew repair schedules against the 1-crew baseline and unfunded residual harm. Field triage VOI compares the Bernoulli proxy p·(1 − p)·H against exact binary symmetric-action EVPI = 0.5 · min(p, 1 − p) · H using road-class traffic defaults (no magic constants, zero detour double-counting when severed)."
      )}</p>
    </div>

    <div class="method-section">
      <h4>${tr("4. Епистемичен регистър и независима проверка", "4. Epistemic Ledger & Verification")}</h4>
      <div class="table-wrap"><table class="sheet-table">
        <thead><tr>
          <th>${tr("Категория", "Category")}</th>
          <th>${tr("Величини и източници в конзолата", "Quantities & artefacts in console")}</th>
        </tr></thead>
        <tbody>
          <tr><td><b>${tr("Наблюдавани", "Observed")}</b></td><td>${tr("OSM пътна мрежа и обекти, официални записи DATEX II, доклади от оператор и въведен трафик.", "OSM road graph & facilities, official DATEX II closures, operator reports, and supplied traffic counts.")}</td></tr>
          <tr><td><b>${tr("Изведени", "Derived")}</b></td><td>${tr("Най-кратки маршрути (t0_ij, обходи), преминавания на прага C2, отрязани селища, сечения в буфера и грешки LOO MAPE.", "Shortest paths (t0_ij, detours), C2 threshold crossings, disconnected settlements, buffered footprint overlaps, and LOO MAPE residuals.")}</td></tr>
          <tr><td><b>${tr("Моделирани", "Modelled")}</b></td><td>${tr("OD гравитационни потоци и IPF проекция (C1), интеграл R_loss по Бруно, диапазони Монте Карло P10–P90, P90 съжаление и EVPI подредба.", "OD gravity shares & IPF flows (C1), Bruneau R_loss schedule trajectory, Monte Carlo P10–P90 bands, P90 regret, and EVPI ranking.")}</td></tr>
          <tr><td><b>${tr("Допуснати", "Assumed")}</b></td><td>${tr("Импеданс β ∈ [0.02, 0.10], типов трафик по клас път, заетост, VOT, дневна условна ставка за изолация, сезонен множител и априорни вероятности p.", "Gravity β ∈ [0.02, 0.10], road-class traffic defaults, occupancy, VOT, daily isolation placeholder, seasonal multiplier, and prior failure probabilities p.")}</td></tr>
          <tr><td><b>${tr("Изключени", "Excluded")}</b></td><td>${tr("Еднаквите постоянни ремонти между вариантите, монетизация на прекъснати пътувания, вторични макро-ефекти и непотвърдена проходимост.", "Identical permanent civil works across options, monetised value for severed trips, secondary macro ripples, and unverified passability.")}</td></tr>
        </tbody>
      </table></div>
      <p class="muted mb-0">${tr(
        "Независима проверка: графите и обходите се сверяват с NetworkX, а всеки сценарий или сравнение се експортира с детерминистичен SHA-256 отпечатък (и по избор HMAC-SHA256 печат), проверим офлайн чрез scripts/rerun_review.py.",
        "Independent verification: graph paths and detours cross-check against NetworkX, and every scenario or comparison exports a deterministic SHA-256 digest (plus optional HMAC-SHA256 seal) verified offline via scripts/rerun_review.py."
      )}</p>
    </div>`;
}

function whyCardHtml(metricKey, cost, econ) {
  if (!metricKey) return "";
  const gapsList = [...new Set([
    ...(econ ? trList(econ.dataGapsBg, econ.dataGaps) : []),
    ...(cost ? trList(cost.data_gaps_bg, cost.data_gaps) : []),
  ])];
  const gapsTxt = gapsList.length ? gapsList.join(" · ") : tr("Няма отбелязани за това изчисление", "None reported for this run");
  const buildCard = (title, formula, quantities, rates, range) => `
    <div class="card why-card" role="region" aria-label="${esc(title)}">
      <div class="top">
        <b>${tr("Защо това число", "Why this number")} — ${esc(title)}</b>
        <button type="button" class="ghost" data-action="whyClose">${tr("Затвори", "Close")}</button>
      </div>
      <dl class="why-dl">
        <dt>${tr("Формула", "Formula")}</dt><dd>${esc(formula)}</dd>
        <dt>${tr("Величини", "Quantities")}</dt><dd>${esc(quantities)}</dd>
        <dt>${tr("Ставки и източник", "Rates & owner")}</dt><dd>${esc(rates)}</dd>
        <dt>${tr("Диапазон на метода", "Method range")}</dt><dd>${esc(range)}</dd>
        <dt>${tr("Липсващи данни", "Data gaps")}</dt><dd>${esc(gapsTxt)}</dd>
      </dl>
    </div>`;

  if (/^opt[123]$/.test(metricKey)) {
    if (!econ || !econ.ready) return "";
    const optNum = Number(metricKey.slice(3));
    const o = (econ.options || []).find((x) => x.opt === optNum);
    if (!o) return "";
    const p = econ.params || {};
    const comp = econ.comparison || {};
    const optLabel = tr(o.name_bg, o.name_en);
    const totalTxt = o.compEur == null ? tr("Нужни са данни за трафик / непълни данни", "Needs traffic data / incomplete") : fmtEur(o.compEur);
    const qtyParts = o.compEur == null
      ? `${totalTxt} · ${tr(o.days_bg, o.days_en)} · ${fmt(p.scaledPopB)} ${tr("жители", "residents")} · C3 ${fmt(o.c3Ph)} ${tr("чов.×ч", "p×h")}`
      : `${totalTxt} = C1 ${fmtEur(o.c1Eur)} (${fmt(o.c1Ph)} ${tr("ч.ч.", "p-h")}) + ${tr("Изол.", "Iso")} ${fmtEur(o.isoEur)} (${fmt(o.c3Ph)} ${tr("ч.ч./х", "p×h")}) + ${tr("Гориво", "Fuel")} ${fmtEur(o.fuelVocEur)} (${fmt(o.extraVehKm)} ${tr("авт.-км", "veh-km")}) + CO₂ ${fmtEur(o.co2Eur)} (${o.co2Tonnes ?? "—"} t) + ${tr("Логистика", "Logistics")} ${fmtEur(o.logisticsEur)}${o.bypassSetupEur > 0 ? ` + ${tr("Обход", "Bypass")} ${fmtEur(o.bypassSetupEur)}` : ""}`;
    const rates = tr(
      `Трафик ${p.journeys ?? "неизв."} авт./д (потребител/образец), заетост ${p.occ}, VOT ${p.vot} €/ч (ЕС/ЕИБ-BG), изолация ${p.isoEurDayRate} €/д (условна), VOC ${p.vocEurKm} €/км, CO₂ ${p.co2GPerKm} г/км @ ${p.carbonEurTonne} €/т, логистика ${p.logEurPersonDay} €/д, сезон ×${p.season} (resilience-live API + потребител)`,
      `AADT ${p.journeys ?? "unknown"} veh/d (user/case study), occ ${p.occ}, VOT ${p.vot} EUR/h (EC/EIB-BG), isolation ${p.isoEurDayRate} EUR/d (assumed placeholder), VOC ${p.vocEurKm} EUR/km, CO₂ ${p.co2GPerKm} g/km @ ${p.carbonEurTonne} EUR/t, logistics ${p.logEurPersonDay} EUR/d, season ×${p.season} (resilience-live API + user)`,
    );
    const rangeBase = o.mc
      ? `MC P10–P90: ${fmtEur(o.mc.p10_eur)} – ${fmtEur(o.mc.p90_eur)}${o.winProb != null ? ` (${Math.round(o.winProb * 100)}% ${o.winProbJoint ? tr("най-нисък в съвместния тест", "lowest in joint test") : tr("най-нисък", "lowest")})` : ""}`
      : (o.uncertaintyRange ? `P10–P90: ${fmtEur(o.uncertaintyRange.low)} – ${fmtEur(o.uncertaintyRange.high)}` : "—");
    const trOnly = o.transportOnlyEur == null ? "—" : fmtEur(o.transportOnlyEur);
    const range = `${rangeBase} · ${tr("Само транспорт (0 € изол.):", "Transport-only (0 EUR iso):")} ${trOnly} · ${tr(
      "C1 тук използва макс. A* обход × трафик (различно от OD в сценария).",
      "C1 here uses A* max-detour proxy × traffic (distinct from scenario OD).",
    )}${comp.status ? ` [${comp.status}]` : ""}`;
    return buildCard(
      optLabel,
      tr(
        "C1 време (обход × трафик × VOT) + условна изолация (само за дни без връзка) + гориво/VOC + CO₂ + спешна логистика + временен обход; еднаквите постоянни ремонти са изключени.",
        "C1 time (detour × traffic × VOT) + assumed isolation (cut-off days only) + fuel/VOC + CO₂ + emergency logistics + interim bypass; identical permanent repairs excluded.",
      ),
      qtyParts,
      rates,
      range,
    );
  }

  if (!cost || !cost.components) return "";
  const comp = cost.components;
  const c1 = comp.C1_detour_delay || {};
  const c2 = comp.C2_access_loss || {};
  const c3 = comp.C3_isolation || {};
  const c4 = comp.C4_service_outage || {};
  const c5 = comp.C5_displacement || {};
  const a = cost.assumptions || {};
  const durH = a.duration_hours ?? "—";
  const season = a.seasonal_multiplier ?? 1;
  const draws = a.monte_carlo_draws ?? "—";
  const owners = [...new Set((a.report || []).map((r) => r.owner).filter(Boolean))].map(trTerm).join(", ") || "resilience-live API";
  const hU = tr("ч", "h");

  if (metricKey === "c1") {
    const od = c1.od;
    const isUnk = c1.status === "unknown_traffic" || (c1.person_hours == null && c1.status !== "severed_no_detour");
    const isSev = c1.status === "severed_no_detour" || c1.unserved_demand === "total";
    const qty = isUnk
      ? tr(`Нужни са данни за трафик · заетост ${c1.occupancy ?? 1.5} · период ${durH} ч · обход ${c1.max_detour_min != null ? `+${c1.max_detour_min} мин` : "прекъснат"}`, `Needs traffic data · occupancy ${c1.occupancy ?? 1.5} · duration ${durH} h · detour ${c1.max_detour_min != null ? `+${c1.max_detour_min} min` : "severed"}`)
      : isSev
        ? tr(`0 ч.ч. обходи (няма отворен обход) · прекъснати пътувания/д: ${c1.blocked_journeys_per_day != null ? fmt(c1.blocked_journeys_per_day) : "неизв."} (отделно от C1)`, `0 detour p-h (no open detour) · missed trips/day: ${c1.blocked_journeys_per_day != null ? fmt(c1.blocked_journeys_per_day) : "unknown"} (separate from C1)`)
        : od && c1.c1_method === "od_gravity"
          ? tr(`${fmt(c1.person_hours)} ч.ч. · ${fmt(od.rerouted_trips_per_day)} пренасочени/д (ср. +${od.mean_detour_min} мин) · ${fmt(od.unserved_trips_per_day)} прекъснати/д · заетост ${c1.occupancy ?? 1.5} · ${durH} ч`, `${fmt(c1.person_hours)} p-h · ${fmt(od.rerouted_trips_per_day)} rerouted/day (avg +${od.mean_detour_min} min) · ${fmt(od.unserved_trips_per_day)} missed/day · occ ${c1.occupancy ?? 1.5} · ${durH} h`)
          : tr(`${fmt(c1.person_hours)} ч.ч. · ${fmt(c1.daily_journeys)} авт./д × ${c1.occupancy ?? 1.5} зает. × +${c1.max_detour_min ?? 0} мин (${c1.max_detour_km ?? 0} км) × ${durH} ч`, `${fmt(c1.person_hours)} p-h · ${fmt(c1.daily_journeys)} veh/day × ${c1.occupancy ?? 1.5} occ × +${c1.max_detour_min ?? 0} min (${c1.max_detour_km ?? 0} km) × ${durH} h`);
    const mr = c1.method_range_person_hours;
    const rngBase = `${mr ? tr(`OD спрямо макс.-обход прокси: ${fmt(mr.low)}–${fmt(mr.high)} ч.ч.`, `OD vs max-detour proxy: ${fmt(mr.low)}–${fmt(mr.high)} p-h`) : tr("Единствен метод", "Single method")} · P10–P90: ${c1.p10 == null ? "—" : `${fmt(c1.p10)}–${fmt(c1.p90)}`} (${draws} MC)`;
    const omitted = (c1.c1_method === "od_gravity" && Array.isArray(od?.coverage?.excluded_places_affected)) ? od.coverage.excluded_places_affected : [];
    const rng = omitted.length
      ? `${rngBase} · ${tr(`извън C1: ${omitted.length} засегнати пропуснати селища (${fmt(od.coverage.excluded_population_affected)} жители)`, `not in C1: ${omitted.length} affected omitted settlement(s) (${fmt(od.coverage.excluded_population_affected)} residents)`)}`
      : rngBase;
    return buildCard(
      tr("C1 — Загуба от обходи (ч.ч.)", "C1 — Detour delay (p-h)"),
      tr("∑ (пренасочени пътувания/д × доп. време × период/24 × заетост); прекъснатите пътувания не се вливат в C1.", "Sum(rerouted trips/day × extra travel time × hours/24 × occupancy); missed trips remain separate from C1."),
      qty,
      `${tr("Трафик", "Traffic")}: ${trTerm(c1.traffic_input_source || c1.traffic_source || "unknown")} · ${tr("заетост", "occ")} ${c1.occupancy ?? 1.5} · ${durH} ${hU} · ${owners}`,
      rng,
    );
  }
  if (metricKey === "c2") {
    const tierStr = Object.values(c2.tiers || {}).map((t) => `${trTerm(t.label)}: ${fmt(t.people_losing_access)}`).join(", ") || "—";
    const weightedLabel = c2.label === "Partial (modelled)" ? tr("тегловно (частично)", "weighted (partial)") : tr("тегловно", "weighted");
    const crossRows = thresholdCrossingRows(Object.values(c2.tiers || {}));
    const smallest = crossRows.find((r) => r.delta_min != null);
    const m1 = (v) => Number(v).toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    const crossTxt = crossRows.length
      ? ` · ${tr(`${crossRows.length} селища×нива над прага`, `${crossRows.length} settlement×tier crossings`)}${smallest ? ` (${tr("най-малка промяна", "smallest change")}: ${smallest.name} ${m1(smallest.before_min)}→${m1(smallest.after_min)} ${tr("мин", "min")}, ${tr("праг", "threshold")} ${smallest.tier.threshold_min})` : ""}`
      : "";
    return buildCard(
      tr("C2 — Достъп до болница (>30 мин)", "C2 — Access loss (>30 min)"),
      tr("Брой жители в селища над прага за достъп по отворения OSM граф × сезонен множител.", "Sum of residents whose fastest open OSM route crosses access thresholds × seasonal multiplier."),
      `T1 (>30 ${tr("мин", "min")}): ${fmt(c2.life_critical_people)} · ${weightedLabel} ${fmt(c2.weighted_people)} (${tierStr})${crossTxt}`,
      `${tr("Сезон", "Season")} ×${season} · OSM + ${owners}`,
      `P10–P90: ${fmt(c2.p10)}–${fmt(c2.p90)} (P50 ${fmt(c2.p50)}, ${draws} MC)${c2.sensitivity_partial ? tr(" · частичен обхват", " · partial coverage") : ""}`,
    );
  }
  if (metricKey === "c3") {
    const places = (c3.disconnected_settlements || []).join(", ") || "—";
    const unkS = (c3.unknown_population_settlements || []).length ? ` · ${tr("без население:", "unknown pop:")} ${c3.unknown_population_settlements.join(", ")}` : "";
    return buildCard(
      tr("C3 — Експозиция на изолация", "C3 — Isolation exposure"),
      tr("Изолирани жители × сезонен множител × часове прекъсване (календарна експозиция вкл. нощи; отделно от C1).", "Disconnected residents × seasonal multiplier × closure hours (wall-clock exposure incl. nights; separate from C1)."),
      `${fmt(c3.people_isolated)} × ${durH} ${hU} = ${fmt(c3.person_hours)} ${tr("души × часове", "people × hours")} (${places}${unkS})`,
      `${tr("Сезон", "Season")} ×${season} · ${durH} ${hU} · OSM + ${owners}`,
      `${tr("База", "Base")} (${durH} ${hU}): ${fmt(c3.person_hours)} · P50 ${fmt(c3.p50)}, P10–P90 ${fmt(c3.p10)}–${fmt(c3.p90)} (${draws} MC)`,
    );
  }
  if (metricKey === "c4") {
    const facs = (c4.facilities || []).slice(0, 5).map((f) => f.name).filter(Boolean).join(", ") || "—";
    return buildCard(
      tr("C4 — Затворени обекти", "C4 — Service outage"),
      tr("Затворени обществени/здравни обекти в обхвата × часове прекъсване.", "Closed public/health facilities in footprint × closure hours."),
      `${fmt(c4.facilities_closed)} × ${durH} ${hU} = ${fmt(c4.service_hours)} ${tr("обекточаса", "service-h")} (${facs})`,
      `${durH} ${hU} · OSM/CEMS + ${owners}`,
      `P10–P90: ${fmt(c4.p10)}–${fmt(c4.p90)} (P50 ${fmt(c4.p50)}, ${draws} MC)`,
    );
  }
  if (metricKey === "c5") {
    const places = (c5.places || []).slice(0, 6).join(", ") || "—";
    return buildCard(
      tr("C5 — Жители в полигона (модел)", "C5 — Residents in footprint (modelled)"),
      tr("Жители при точки на селища в или близо до полигона × сезонен множител; не е потвърдено разселване.", "Residents at settlement points in or near the buffered footprint × seasonal multiplier; not verified displacement."),
      `${fmt(c5.places_affected)} ${tr("места", "places")}, ${fmt(c5.population_displaced)} ${tr("жители", "residents")} (${fmt(c5.person_days)} ${tr("човекодни", "person-days")}): ${places}`,
      `${tr("Сезон", "Season")} ×${season} · CEMS + ${owners}`,
      `P10–P90: ${fmt(c5.p10)}–${fmt(c5.p90)} (P50 ${fmt(c5.p50)}, ${draws} MC)`,
    );
  }
  return "";
}

function thresholdCrossingRows(tiers) {
  return tiers.flatMap((t) => (t.threshold_crossings || []).map((r) => ({ ...r, tier: t })))
    .sort((a, b) => (a.status === "isolated") - (b.status === "isolated") || (a.delta_min ?? 0) - (b.delta_min ?? 0) || (b.population ?? 0) - (a.population ?? 0));
}

function thresholdCrossingsHtml(tiers) {
  const rows = thresholdCrossingRows(tiers);
  if (!rows.length) return "";
  const shown = rows.slice(0, 25);
  const min1 = (v) => esc(Number(v).toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
  const after = (r) => r.after_min == null ? esc(tr("няма маршрут", "no route")) : min1(r.after_min);
  const change = (r) => r.delta_min == null ? esc(tr("изолирано", "isolated")) : `+${min1(r.delta_min)}`;
  return `<details class="drawer">
      <summary>${tr(`Селища, преминаващи прага за достъп (${rows.length})`, `Settlements crossing an access threshold (${rows.length})`)} <span>▾</span></summary>
      <p class="muted">${tr("Подредени от най-малката промяна. Цялото селище преминава прага наведнъж, затова малка промяна във времето може да премести всички жители в C2.", "Smallest change first. A whole settlement switches at the threshold, so a small travel-time change can move all its residents into C2.")}</p>
      <div class="table-wrap"><table>
        <tr><th>${tr("Населено място", "Settlement")}</th><th>${tr("Ниво (праг)", "Tier (threshold)")}</th><th>${tr("Жители", "Residents")}</th><th>${tr("Преди → след, мин", "Before → after, min")}</th><th>${tr("Промяна, мин", "Change, min")}</th></tr>
        ${shown.map((r) => `<tr class="spatial-row" data-focus-place="${esc(r.name)}" data-action="focusPlace" data-place="${esc(r.name)}" tabindex="0"><td>${esc(r.name)}</td><td>${esc(trTerm(r.tier.label))} (${r.tier.threshold_min})</td><td>${r.population == null ? esc(tr("неизвестно", "unknown")) : fmt(r.population)}</td><td>${min1(r.before_min)} → ${after(r)}${r.after_facility ? ` <span class="muted">(${esc(r.after_facility)})</span>` : ""}</td><td>${change(r)}</td></tr>`).join("")}
      </table></div>
      ${rows.length > shown.length ? `<p class="muted">${tr(`Още ${rows.length - shown.length} в API отговора и пакета за проверка.`, `${rows.length - shown.length} more in the API response and review package.`)}</p>` : ""}
    </details>`;
}

function odCoverageHtml(od) {
  const cov = od && od.coverage;
  if (!cov || typeof cov.modelled_places !== "number") return "";
  const share = typeof cov.population_share === "number"
    ? (cov.population_share * 100).toLocaleString(locale(), { maximumFractionDigits: 1 })
    : null;
  const omittedPlaces = cov.populated_places - cov.modelled_places;
  if (!omittedPlaces && !cov.unknown_population_places) {
    return `<div class="muted my-4">${esc(tr(
      `OD моделът обхваща всички ${cov.modelled_places} населени места с известно население.`,
      `The OD model covers all ${cov.modelled_places} populated places with known population.`,
    ))}</div>`;
  }
  const rows = Array.isArray(cov.excluded_places_affected) ? cov.excluded_places_affected : [];
  const shown = rows.slice(0, 25);
  const min1 = (v) => esc(Number(v).toLocaleString(locale(), { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
  const summary = tr(
    `Обхват на OD модела: ${cov.modelled_places} от ${cov.populated_places} места${share ? `, ${share}% от известното население` : ""}${rows.length ? ` · ${rows.length} пропуснати засегнати` : ""}`,
    `OD model coverage: ${cov.modelled_places} of ${cov.populated_places} places${share ? `, ${share}% of known population` : ""}${rows.length ? ` · ${rows.length} omitted affected` : ""}`,
  );
  return `<details class="drawer">
      <summary>${esc(summary)} <span>▾</span></summary>
      <p class="muted">${esc(tr(
        `C1 брои пътувания само между ${cov.modelled_places}-те най-населени места (лимит ${cov.node_limit}). ${omittedPlaces} по-малки места не са включени${cov.unknown_population_places ? `; ${cov.unknown_population_places} места без данни за население не са претеглени` : ""}.`,
        `C1 counts trips only between the ${cov.modelled_places} most populous places (limit ${cov.node_limit}). ${omittedPlaces} smaller places are left out${cov.unknown_population_places ? `; ${cov.unknown_population_places} places without population data are not weighted` : ""}.`,
      ))}</p>
      ${rows.length ? `<p class="muted">${esc(tr(
        "Пропуснати селища, които губят връзка или пътуват по-дълго до най-близкото моделирано място. Пътуванията им не са в C1. Проверката е само до най-близкото място, затова списъкът е долна граница.",
        "Omitted settlements cut off from or delayed to the nearest modelled place. Their trips are not in C1. Only the nearest place is checked, so this list is a lower bound.",
      ))}</p>
      <div class="table-wrap"><table>
        <tr><th>${tr("Населено място", "Settlement")}</th><th>${tr("Жители", "Residents")}</th><th>${tr("Преди → след, мин", "Before → after, min")}</th><th>${tr("Промяна, мин", "Change, min")}</th></tr>
        ${shown.map((r) => `<tr class="spatial-row" data-focus-place="${esc(r.name)}" data-action="focusPlace" data-place="${esc(r.name)}" tabindex="0"><td>${esc(r.name)}</td><td>${fmt(r.population)}</td><td>${min1(r.before_min)} → ${r.after_min == null ? esc(tr("няма маршрут", "no route")) : min1(r.after_min)}</td><td>${r.delta_min == null ? esc(tr("изолирано", "isolated")) : `+${min1(r.delta_min)}`}</td></tr>`).join("")}
      </table></div>
      ${rows.length > shown.length ? `<p class="muted">${tr(`Още ${rows.length - shown.length} в API отговора и пакета за проверка.`, `${rows.length - shown.length} more in the API response and review package.`)}</p>` : ""}` : ""}
    </details>`;
}

function closureEvidenceHtml(ce, editable = false) {
  const rows = ce && Array.isArray(ce.crossings) ? ce.crossings : [];
  const reopened = ce && Array.isArray(ce.reopened) ? ce.reopened : [];
  if (!rows.length && !reopened.length) return "";
  const confs = Array.isArray(ce.confirmations) ? ce.confirmations : [];
  const n = ce.counts || {};
  const cls = { observed: tr("наблюдавано", "observed"), derived: tr("изведено", "derived"), assumed: tr("допуснато", "assumed") };
  const pos = { inside: tr("в обхвата", "inside extent"), buffer: tr("само в буфера", "buffer only"), unknown: tr("неизвестно", "unknown") };
  const pill = (c) => `<span class="pill st-${c === "observed" ? "reopened" : c === "derived" ? "reported" : "suspected"}">${esc(cls[c] || c)}</span>`;
  const geo = ce.basis === "hazard_footprint";
  const summary = tr(
    `Основание за затварянията: ${n.observed || 0} наблюдавани · ${n.derived || 0} изведени · ${n.assumed || 0} допуснати`,
    `Closure evidence: ${n.observed || 0} observed · ${n.derived || 0} derived · ${n.assumed || 0} assumed`,
  );
  const m1 = (v) => esc(Number(v).toLocaleString(locale(), { maximumFractionDigits: 1 }));
  const inc = ce.incident;
  const eo = ce.evidence_only && Array.isArray(ce.evidence_only.metrics) ? ce.evidence_only : null;
  const eoRows = eo ? eo.metrics.filter((m) => m && typeof m.full === "number" && m.full > 0) : [];
  const pct = (s) => esc((s * 100).toLocaleString(locale(), { maximumFractionDigits: 1 }));
  const lead = eo && ["life_critical_people", "isolated_people", "c1_person_hours", "residents_in_footprint", "facilities_closed"]
    .map((k) => eo.metrics.find((m) => m && m.key === k && typeof m.assumed_share === "number" && m.assumed_share > 0))
    .find(Boolean);
  const eoHtml = eoRows.length ? `
      <p class="muted">${esc(tr("Колко от оценката почива на допуснатите затваряния.", "How much of the estimate rests on the assumed closures."))} ${esc(tr(eo.note_bg || eo.note, eo.note))}</p>
      <div class="table-wrap"><table>
        <tr><th>${tr("Показател", "Measure")}</th><th>${tr("Пълен сценарий", "Full scenario")}</th><th>${tr("Само по доказателства", "Evidence only")}</th><th>${tr("Почива на допуснати", "Rests on assumed")}</th></tr>
        ${eoRows.map((m) => `<tr><td>${esc(tr(m.label_bg || m.label, m.label))}</td><td>${m1(m.full)}</td><td>${m.evidence_only == null ? "—" : m1(m.evidence_only)}</td><td>${typeof m.assumed_share === "number" ? `${pct(m.assumed_share)}%` : esc(tr("не е сравнимо", "not comparable"))}</td></tr>`).join("")}
      </table></div>` : "";
  const leadText = lead ? tr(
    ` · ${String(lead.label_bg || lead.label).split(" ")[0]}: ${(lead.assumed_share * 100).toLocaleString(locale(), { maximumFractionDigits: 1 })}% почива на допуснати`,
    ` · ${String(lead.label).split(" ")[0]}: ${(lead.assumed_share * 100).toLocaleString(locale(), { maximumFractionDigits: 1 })}% rests on assumed closures`,
  ) : "";
  const repCol = editable || confs.length > 0;
  const repText = (c) => c ? esc(`${c.owner} · ${c.source}${c.observed_at ? ` · ${c.observed_at}` : ""}`) : "";
  const repCell = (id, status, c) => !repCol ? "" : `<td>${editable ? `<select class="cr-status" data-crossing="${esc(id)}" aria-label="${esc(tr(`Доклад от оператора за ${id}`, `Operator report for ${id}`))}">
          <option value="">${tr("непотвърдено", "unconfirmed")}</option>
          <option value="closed"${status === "closed" ? " selected" : ""}>${tr("оператор: затворен", "operator: closed")}</option>
          <option value="open"${status === "open" ? " selected" : ""}>${tr("оператор: отворен", "operator: open")}</option>
        </select>` : ""}${c ? `<br><span class="muted">${repText(c)}</span>` : ""}</td>`;
  const first = confs[0] || {};
  const localTime = (iso) => {
    if (!iso) return "";
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? "" : new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  };
  const formHtml = editable ? `
      <div class="form-row mt-8">
        <label>${tr("Източник", "Source")} <input class="cr-source" maxlength="300" value="${esc(first.source || "")}" placeholder="${esc(tr("запис в дневник, съобщение, разговор", "log entry, message, call"))}"></label>
        <label>${tr("Отговорник", "Owner")} <input class="cr-owner" maxlength="120" value="${esc(first.owner || "")}" placeholder="${esc(tr("пътна служба", "road operator"))}"></label>
        <label>${tr("Наблюдавано в", "Observed at")} <input type="datetime-local" class="cr-time" value="${esc(localTime(first.observed_at))}"></label>
        <button type="button" class="ghost" data-action="closureReports">${tr("Приложи докладите", "Apply operator reports")}</button>
        <span class="muted cr-msg" role="status"></span>
      </div>
      <p class="muted">${esc(tr("Докладът от оператора прави затварянето наблюдавано или отваря прехода. Източникът и отговорникът се пазят в пакета за преглед.", "An operator report makes a closure observed or reopens the crossing. The source and owner are kept in the review package."))}</p>` : "";
  return `<details class="drawer closure-ev"${n.assumed || confs.length ? " open" : ""}>
      <summary>${esc(summary + leadText)} <span>▾</span></summary>
      <p class="muted">${esc(tr(ce.note_bg || ce.note, ce.note))}</p>
      <p class="muted">${esc(tr("Източник:", "Source:"))} ${esc(ce.source || "—")}${geo && ce.buffer_m != null ? ` · ${esc(tr(`буфер ${ce.buffer_m} м; ${ce.edges_inside} ребра в обхвата, ${ce.edges_buffer_only} само в буфера`, `buffer ${ce.buffer_m} m; ${ce.edges_inside} edges inside the extent, ${ce.edges_buffer_only} in the buffer only`))}` : ""}</p>
      ${inc && Array.isArray(inc.evidence) && inc.evidence.length ? `<p class="muted">${esc(tr(`Инцидент ${inc.id} (${inc.status}), доказателства:`, `Incident ${inc.id} (${inc.status}), evidence:`))} ${inc.evidence.map((e) => esc(`${e.kind || "?"} · ${e.source || "?"}${e.observed_at ? ` · ${e.observed_at}` : ""}`)).join("; ")}</p>` : ""}
      <div class="table-wrap"><table>
        <tr><th>${tr("Преход", "Crossing")}</th><th>${tr("Път", "Road")}</th><th>${tr("Основание", "Basis")}</th>${geo ? `<th>${tr("Положение (разстояние, м)", "Position (distance, m)")}</th>` : ""}${repCol ? `<th>${tr("Доклад от оператора", "Operator report")}</th>` : ""}</tr>
        ${rows.map((r) => `<tr class="spatial-row" data-focus-crossing="${esc(r.id)}" tabindex="0"><td>${esc(r.name || r.id)} <span class="muted">(${esc(r.id)})</span></td><td>${esc(r.road || "—")}</td><td>${pill(r.class)}${r.class_without_confirmation && r.class_without_confirmation !== r.class ? ` <span class="muted">${esc(tr(`без доклада: ${cls[r.class_without_confirmation] || "не е затворен"}`, `without the report: ${cls[r.class_without_confirmation] || "not closed"}`))}</span>` : ""}</td>${geo ? `<td>${esc(pos[r.position] || r.position || "—")}${r.distance_m == null ? "" : ` (${m1(r.distance_m)})`}</td>` : ""}${repCell(r.id, r.confirmation ? "closed" : "", r.confirmation)}</tr>`).join("")}
        ${reopened.map((r) => `<tr class="spatial-row" data-focus-crossing="${esc(r.id)}" tabindex="0"><td>${esc(r.name || r.id)} <span class="muted">(${esc(r.id)})</span></td><td>${esc(r.road || "—")}</td><td><span class="muted">${esc(tr("отворен от оператора", "reopened by operator"))}</span></td>${geo ? "<td>—</td>" : ""}${repCell(r.id, "open", r.confirmation)}</tr>`).join("")}
      </table></div>${formHtml}${eoHtml}
    </details>`;
}

async function applyClosureReports(el) {
  const box = el.closest(".closure-ev");
  const isUpload = !SCEN_STATE.costRequest && Boolean(SCEN_STATE.uploadRequest);
  const req = isUpload ? SCEN_STATE.uploadRequest : SCEN_STATE.costRequest;
  if (!box || !req) return;
  const msg = box.querySelector(".cr-msg");
  const source = (box.querySelector(".cr-source")?.value || "").trim();
  const owner = (box.querySelector(".cr-owner")?.value || "").trim();
  const when = box.querySelector(".cr-time")?.value || "";
  const observedAt = when ? new Date(when) : null;
  if (observedAt && Number.isNaN(observedAt.getTime())) {
    if (msg) msg.textContent = tr("Невалиден час на наблюдение.", "Invalid observation time.");
    return;
  }
  const list = [...box.querySelectorAll("select.cr-status")].filter((s) => s.value).map((s) => ({
    crossing: s.dataset.crossing,
    status: s.value,
    source,
    owner,
    observed_at: observedAt ? observedAt.toISOString().replace(/\.\d{3}Z$/, "Z") : null,
  }));
  if (list.length && (source.length < 3 || owner.length < 2)) {
    if (msg) msg.textContent = tr("Посочете източник (поне 3 знака) и отговорник (поне 2 знака).", "Give a source (at least 3 characters) and an owner (at least 2 characters).");
    return;
  }
  if (!isUpload) {
    SCEN_STATE.closureReports[`${ACTIVE_MODE}:${req.region || "burgas_south"}`] = list;
    if (ACTIVE_MODE === "s1" || ACTIVE_MODE === "s2") return runSelectedScenario();
  }
  const payload = { ...req };
  delete payload.closure_confirmations;
  if (list.length) payload.closure_confirmations = list;
  if (isUpload) return submitFloodUpload(payload);
  const mySeq = ++scenReqSeq;
  SCEN_STATE.loading = true; SCEN_STATE.error = null;
  renderSituation(); renderAnalystTab();
  try {
    const cost = await postJson("/v1/costs/scenario", { ...payload, include_brief: true });
    if (mySeq !== scenReqSeq) return;
    SCEN_STATE.cost = cost; SCEN_STATE.costRequest = payload; SCEN_STATE.uploadRequest = null; SCEN_STATE.brief = cost.brief;
    SCEN_STATE.costAt = new Date().toISOString();
  } catch (err) { if (mySeq === scenReqSeq) SCEN_STATE.error = err.message; }
  finally { if (mySeq === scenReqSeq) { SCEN_STATE.loading = false; paintScenarioOverlay(); renderSituation(); renderAnalystTab(); } }
}

function evidenceLedgerHtml(ledger) {
  if (!ledger || !ledger.counts || !ledger.closure_shares) return "";
  const c = ledger.counts;
  const s = ledger.closure_shares;
  const clampPct = (share) => Math.max(0, Math.min(100, Math.round((Number(share) || 0) * 1000) / 10));
  const pObs = clampPct(s.observed);
  const pDer = clampPct(s.derived);
  const pAss = clampPct(s.assumed);
  const fmtPct = (v) => esc(Number(v).toLocaleString(locale(), { maximumFractionDigits: 1 }));
  const nObs = Number(c.observed || 0);
  const nDer = Number(c.derived || 0);
  const nAss = Number(c.assumed || 0);
  const nUnk = Number(c.unknown || 0);
  const summaryTxt = tr(
    `${fmt(nObs)} набл. · ${fmt(nDer)} изв. · ${fmt(nAss)} доп.${nUnk > 0 ? ` · ${fmt(nUnk)} неизв.` : ""}`,
    `${fmt(nObs)} obs · ${fmt(nDer)} der · ${fmt(nAss)} ass${nUnk > 0 ? ` · ${fmt(nUnk)} unknown` : ""}`,
  );
  const acts = Array.isArray(ledger.top_leverage_actions) ? ledger.top_leverage_actions : [];
  const act = acts[0] || null;
  const actTitle = act ? tr(act.title_bg || act.title || "", act.title_en || act.title || "") : "";
  const actDetail = act ? tr(act.detail_bg || act.detail || "", act.detail_en || act.detail || "") : "";
  const focusCid = act && (act.crossing_id || act.crossing) ? ` data-focus-crossing="${esc(act.crossing_id || act.crossing)}"` : "";
  const actHtml = act ? `<div class="leverage-item"${focusCid}>
    <b>${tr("Проверка с най-голям ефект:", "Highest-leverage verification:")}</b> ${esc(actTitle)}
    ${actDetail ? `<div class="muted">${esc(actDetail)}</div>` : ""}
  </div>` : "";
  return `<div class="truth-box">
    <div class="truth-head">
      <b>${tr("Структура на доказателствата", "Evidence ledger")}</b>
      <span class="muted">${esc(summaryTxt)}</span>
    </div>
    <div class="truth-track" role="img" aria-label="${esc(tr("Структура на доказателствата", "Evidence ledger"))}">
      <div class="truth-seg obs" data-pct="${pObs}"></div>
      <div class="truth-seg der" data-pct="${pDer}"></div>
      <div class="truth-seg ass" data-pct="${pAss}"></div>
    </div>
    <div class="truth-legend">
      <span><span class="dot dot-ok" aria-hidden="true"></span>${tr("Наблюдавани", "Observed")} ${fmtPct(pObs)}%</span>
      <span><span class="dot dot-reported" aria-hidden="true"></span>${tr("Изведени", "Derived")} ${fmtPct(pDer)}%</span>
      <span><span class="dot dot-suspected" aria-hidden="true"></span>${tr("Допуснати", "Assumed")} ${fmtPct(pAss)}%</span>
    </div>
    ${actHtml}
  </div>`;
}

function costCardsHtml(cost, brief, compact = true) {
  if (SCEN_STATE.loading || SCEN_STATE.uploadLoading) return `<div class="card muted" role="status">${tr("Изчисляване на сценария…", "Computing scenario…")}</div>`;
  const staleBanner = SCEN_STATE.error ? staleBannerHtml(cost ? SCEN_STATE.costAt : null, SCEN_STATE.error, "retryScenario") : "";
  if (SCEN_STATE.error && !cost) return staleBanner;
  if (!cost) {
    return compact
      ? ""
      : `<p class="muted">${tr("Изберете сценарий, единичен мост или двойка мостове горе за подробен отчет.", "Choose a preset scenario, single crossing, or bridge pair above for a detailed briefing.")}</p>`;
  }
  const comp = cost.components;
  const c1 = comp.C1_detour_delay, c2 = comp.C2_access_loss, c3 = comp.C3_isolation, c4 = comp.C4_service_outage, c5 = comp.C5_displacement;
  const tiers = Object.values(c2.tiers || {});
  const ov = cost.map_overlay || {};
  const assumpRows = (cost.assumptions && cost.assumptions.report) || [];

  const isSeveredC1 = c1.status === "severed_no_detour" || c1.unserved_demand === "total";
  const isUnknownTraffic = !isSeveredC1 && c1.person_hours == null && (
    c1.status === "unknown_traffic"
    || c1.traffic_input_source === "unknown"
    || cost.assumptions?.traffic_input_source === "unknown"
    || cost.assumptions?.traffic_supplied === false
  );
  const c1UnknownLabel = isUnknownTraffic ? tr("Нужни са данни за трафик", "Needs traffic data") : tr("Неизвестно", "Unknown");
  const partialTrafficHtml = c1.status === "partial_traffic"
    ? `<div class="act high">${tr(
        "Частична оценка: липсват данни за част от засегнатия трафик. Показаните стойности изключват тези потоци и не са пълна оценка на загубите.",
        "Partial estimate: traffic is missing for some affected flows. Displayed values exclude those flows and are not a complete loss estimate.",
      )}</div>`
    : "";
  const partialPopulationHtml = (c2.life_critical_partial || c2.sensitivity_partial || c3.label === "Partial (modelled)" || c5.unknown_population_places?.length)
    ? `<div class="act high">${tr(
        "Частични оценки на населението: селища без данни за населението са изключени от засегнатите показатели или диапазони. Вижте липсващите данни.",
        "Partial population estimates: settlements without population data are excluded from affected metrics or ranges. See data gaps.",
      )}</div>`
    : "";
  const c1HeadlineText = isSeveredC1
    ? tr("— (прекъснат)", "— (severed)")
    : (c1.person_hours == null ? c1UnknownLabel : fmt(c1.person_hours));
  const c1DetailText = isSeveredC1
    ? tr("— (прекъснат)", "— (severed)")
    : (c1.person_hours == null ? c1UnknownLabel : `${fmt(c1.person_hours)} (P50 ${fmt(c1.p50)})`);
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
    ? `<div class="muted my-4">${esc(
        tr(
          `${fmt(od.rerouted_trips_per_day)} пренасочени пътувания (ср. +${od.mean_detour_min} мин), ${fmt(od.unserved_trips_per_day)} прекъснати${odTopPlaces ? `; най-засегнати: ${odTopPlaces}` : ""}`,
          `${fmt(od.rerouted_trips_per_day)} trips rerouted (avg +${od.mean_detour_min} min), ${fmt(od.unserved_trips_per_day)} trips cut off${odTopPlaces ? `; most affected: ${odTopPlaces}` : ""}`,
        )
      )}</div>`
    : "";
  const reconciliation = Object.entries(od?.crossing_traffic_residuals || {});
  const reconciliationWarning = reconciliation.some(([, row]) => row.mismatch || row.note);
  const reconciliationHtml = reconciliation.length ? `
    <div class="card">
      <b>${tr("Съпоставка на трафика по участъци", "Traffic reconciliation by crossing")}</b>
      ${reconciliationWarning ? `<div class="act high">${tr(
        "Зададените стойности не съвпадат с моделните потоци или липсва базов маршрут. Оценката не е калибрирана по всеки участък.",
        "Supplied counts differ from modelled flows or a baseline path is missing. The estimate is not calibrated to each crossing.",
      )}</div>` : ""}
      <div class="muted">${tr(
        "Моделни потоци, не наблюдения. Разлика = моделно − зададено; стойностите са закръглени до 0,1 авт./ден.",
        "Modelled flows, not observations. Difference = assigned − supplied; values are rounded to 0.1 vehicles/day.",
      )}</div>
      <div class="table-wrap"><table>
        <tr><th>${tr("Участък", "Crossing")}</th><th>${tr("Зададено", "Supplied")}</th><th>${tr("Моделно", "Assigned")}</th><th>${tr("Разлика", "Difference")}</th></tr>
        ${reconciliation.map(([cid, row]) => {
          const number = (v) => esc(Number(v).toLocaleString(tr("bg-BG", "en-GB"), { minimumFractionDigits: 1, maximumFractionDigits: 1 }));
          return `<tr class="spatial-row" data-focus-crossing="${esc(cid)}" data-action="focusCrossing" data-id="${esc(cid)}" tabindex="0"><td>${esc(cid)}${row.note ? ` <span class="muted">(${tr("няма базов OD маршрут", "no baseline OD path")})</span>` : ""}</td><td>${number(row.entered)}</td><td>${number(row.assigned)}</td><td>${number(row.residual)}</td></tr>`;
        }).join("")}
      </table></div>
    </div>` : "";
  const methodRange = c1.method_range_person_hours;
  const methodHtml = methodRange
    ? `<div class="econ-note">${esc(tr(
        `Разлика между методите: ${fmt(methodRange.low)}–${fmt(methodRange.high)} ч.ч. (OD допускания и максимален обход). Не е доверителен интервал.`,
        `Method range: ${fmt(methodRange.low)}–${fmt(methodRange.high)} p-h (assumed OD and maximum-detour proxy). Not a confidence interval.`
      ))}</div>`
    : "";
  const gaps = trList(cost.data_gaps_bg, Array.isArray(cost.data_gaps) ? cost.data_gaps : []);
  const gapsDrawerHtml = gaps.length
    ? `<details class="drawer"><summary>${tr("Липсващи данни и ограничения", "Data gaps & limitations")} (${gaps.length}) <span>▾</span></summary><ul class="gap-list">${gaps.map((g) => `<li class="muted">${esc(g)}</li>`).join("")}</ul></details>`
    : "";

  const kpiStrip = `
    <div class="kpis">
      <div class="kpi kpi-why" data-action="why" data-why="c1" tabindex="0" role="button" aria-expanded="${WHY_KEY === "c1"}"><b>${esc(c1HeadlineText)}</b><small>${tr("C1 Обходи (ч.ч.)", "C1 Detour (p-h)")}</small><span class="why-hint">${tr("Защо?", "Why?")}</span></div>
      <div class="kpi kpi-why" data-action="why" data-why="c3" tabindex="0" role="button" aria-expanded="${WHY_KEY === "c3"}"><b>${fmt(c3.people_isolated)}</b><small>${tr("Изолирани в модела", "Isolated in bound")}</small><span class="why-hint">${tr("Защо?", "Why?")}</span></div>
      <div class="kpi"><b>${fmt(cost.closed_edge_count)}</b><small>${tr("Затворени ребра", "Closed edges")}</small></div>
    </div>${partialTrafficHtml}${partialPopulationHtml}${unservedBadgeHtml}${odLineHtml}${methodHtml}`;

  const detailBlocks = `
    <div class="kpis">
      <div class="kpi wide kpi-why" data-action="why" data-why="c1" tabindex="0" role="button" aria-expanded="${WHY_KEY === "c1"}">
        <b>${isUnknownTraffic || isSeveredC1 ? esc(c1DetailText) : `${esc(c1DetailText)} ${tr("ч.ч.", "p-h")}`}</b>
        <small>${tr("Показател B / C1, диапазон P10–P90:", "Indicator B / C1, P10–P90:")} ${isSeveredC1 || isUnknownTraffic ? "—" : `${fmt(c1.p10)}–${fmt(c1.p90)}`} <span class="label">${esc(trTerm(c1.label))}</span></small>
        <span class="why-hint">${tr("Защо това число?", "Why this number?")}</span>
      </div>
      <div class="kpi wide kpi-why" data-action="why" data-why="c3" tabindex="0" role="button" aria-expanded="${WHY_KEY === "c3"}">
        <b>${c3.person_hours == null ? esc(tr("Неизвестно", "Unknown")) : `${fmt(c3.person_hours)} ${tr("души × часове", "people × hours")}`}</b>
        <small>${tr("C3 базова оценка (не P50):", "C3 base estimate (not P50):")} ${fmt(c3.people_isolated)} ${tr("жители", "residents")} (${esc(c3.disconnected_settlements.join(", "))}). ${tr("Чувствителност към допусканията:", "Assumption sensitivity:")} P50 ${fmt(c3.p50)}, P10–P90 ${fmt(c3.p10)}–${fmt(c3.p90)}.</small>
        <span class="why-hint">${tr("Защо това число?", "Why this number?")}</span>
      </div>
      ${c4.facilities_closed ? `<div class="kpi wide kpi-why" data-action="why" data-why="c4" tabindex="0" role="button" aria-expanded="${WHY_KEY === "c4"}"><b>${fmt(c4.service_hours)}</b><small>C4: ${fmt(c4.facilities_closed)} ${tr("обекта", "facilities")}</small><span class="why-hint">${tr("Защо това число?", "Why this number?")}</span></div>` : ""}
      <div class="kpi kpi-why" data-action="why" data-why="c2" tabindex="0" role="button" aria-expanded="${WHY_KEY === "c2"}"><b>${fmt(c2.life_critical_people)}</b><small>C2 T1 (&gt;30 ${tr("мин", "m")})</small><span class="why-hint">${tr("Защо?", "Why?")}</span></div>
      <div class="kpi kpi-why" data-action="why" data-why="c5" tabindex="0" role="button" aria-expanded="${WHY_KEY === "c5"}"><b>${fmt(c5.population_displaced)}</b><small>${tr("C5 Жители в полигона (модел)", "C5 Residents in footprint (modelled)")}</small><span class="why-hint">${tr("Защо?", "Why?")}</span></div>
      <div class="kpi"><b>${fmt(cost.closed_edge_count)}</b><small>${tr("Затворени ребра", "Closed edges")}</small></div>
    </div>
    ${/^c[1-5]$/.test(WHY_KEY || "") ? whyCardHtml(WHY_KEY, cost, null) : ""}
    ${evidenceLedgerHtml(cost.evidence_ledger)}
    ${closureEvidenceHtml(cost.closure_evidence, !compact && cost === SCEN_STATE.cost && Boolean(SCEN_STATE.costRequest || SCEN_STATE.uploadRequest))}
    ${partialTrafficHtml}${partialPopulationHtml}${unservedBadgeHtml}${odLineHtml}${c1.c1_method === "od_gravity" ? odCoverageHtml(od) : ""}${reconciliationHtml}${methodHtml}${gapsDrawerHtml}
    ${ov.interim_route ? `<div class="card"><b>${tr("Обходен маршрут:", "Interim route:")}</b> ${esc(tr(ov.interim_route.label_bg || ov.interim_route.label, ov.interim_route.label))}</div>` : ""}
    ${ov.interim_route_note ? `<div class="card txt-warn">${esc(tr("Няма моделиран маршрут до отворен жизненоважен обект в избраната мрежа. Алтернативата 4x4 не е оценена за полигонни заливания или затворени обекти.", ov.interim_route_note))}</div>` : ""}
    ${brief ? `<div class="card">
      <b>${tr("Обяснима обосновка", "Deterministic Briefing")}</b>
      <span class="pill st-${brief.confidence === "high" ? "reopened" : brief.confidence === "medium" ? "suspected" : "reported"}">${esc(tr({ high: "висока увереност", medium: "средна увереност", low: "ниска увереност" }[brief.confidence] || brief.confidence, brief.confidence))}</span>
      <p class="my-8">${esc(tr(brief.narrative_bg || brief.narrative, brief.narrative))}</p>
      ${(brief.priority_actions || []).map((a) => `<div class="act high"><b>${esc(tr(a.action_bg || a.action, a.action))}</b><br><span class="muted">${esc(tr(a.reason_bg || a.reason, a.reason))} (${esc((a.evidence_ids || []).join(", "))})</span></div>`).join("")}
    </div>` : ""}
    <div class="table-wrap">
      <table><tr><th>${tr("Ниво", "Tier")}</th><th>${tr("Праг", "Threshold")}</th><th>${tr("Над прага", "Lose access")}</th><th>${tr("Изолирани", "Isolated")}</th></tr>
        ${tiers.map((t) => `<tr><td>${esc(trTerm(t.label))}</td><td>${t.threshold_min} ${tr("мин", "min")}</td><td>${t.people_losing_access == null ? esc(tr("неизвестно", "unknown")) : fmt(t.people_losing_access)}${t.unknown_access_population_settlements?.length ? tr(" (частично)", " (partial)") : ""}</td><td>${t.people_isolated == null ? esc(tr("неизвестно", "unknown")) : fmt(t.people_isolated)}${t.unknown_population_settlements?.length ? tr(" (частично)", " (partial)") : ""}</td></tr>`).join("")}
      </table>
    </div>
    ${thresholdCrossingsHtml(tiers)}
    <div class="assump-list">
      <table><tr><th>${tr("Параметър", "Parameter")}</th><th>${tr("Стойност", "Value")}</th><th>${tr("Източник", "Source")}</th></tr>
        ${assumpRows.map((a) => `<tr><td><code>${esc(a.name)}</code></td><td>${esc(a.value && typeof a.value === "object" ? (Array.isArray(a.value) ? a.value.join(", ") : Object.entries(a.value).map(([k, v]) => `${k}: ${v}`).join(", ")) : trTerm(a.value))} ${esc(trTerm(a.unit || ""))}</td><td class="muted">${esc(trTerm(a.owner))}</td></tr>`).join("")}
      </table>
    </div>
    ${SCEN_STATE.costRequest && cost === SCEN_STATE.cost ? `<div class="mt-8"><button type="button" class="ghost" data-action="reviewPackage" data-kind="scenario" title="${tr("Пакет за независима проверка на този сценарий: входове, резултат, SHA-256 и списък за проверка; повтаря се с scripts/rerun_review.py", "Independent review package for this scenario: inputs, output, SHA-256 and reviewer checklist; rerun with scripts/rerun_review.py")}">${tr("Пакет за проверка", "Review package")}</button></div>` : ""}`;

  if (compact && ACTIVE_MODE === "s1") {
    return `${slide4SpreadsheetHtml()}
      ${staleBanner}
      <details class="drawer" id="detailDrawer" ${typeof DETAIL_DRAWER_OPEN !== "undefined" && DETAIL_DRAWER_OPEN ? "open" : ""}>
        <summary>${tr("Детайли на модела, нива C1–C5 и допускания", "Detailed metrics (C1–C5), tiers & assumptions")} <span>▾</span></summary>
        ${kpiStrip}${detailBlocks}
      </details>`;
  }
  return `${staleBanner}${detailBlocks}<p class="muted mt-8">${(cost.attribution || []).map(esc).join("; ")}</p>`;
}

// ---------------------------------------------------------------- panels
const evHtml = (e) => {
  const href = safeUrl(e.ref);
  return `<div class="ev ${esc(e.confidence)}"><b>${esc(trTerm(e.source))}</b> (${esc(LANG === "bg" ? trTerm(e.kind) : e.kind.replace(/_/g, " "))})
  <span class="label">${esc(trTerm(statusLabel(e.confidence)))}</span>${e.stale ? ` <span class="label">${tr("остарял", "stale")}</span>` : ""}${e.trigger ? ` <span class="label" title="${tr("формулировка, задействала филтъра за опасност", "wording that triggered the hazard gate")}">“${esc(e.trigger)}”</span>` : ""}<br>
  ${esc(e.note)}<br><span class="muted">${local(e.observed_at)}${e.valid_until ? tr(", валидно до ", ", valid until ") + local(e.valid_until) : ""}${href ? ` <a href="${esc(href)}" target="_blank" rel="noopener noreferrer">${tr("източник", "source")}</a>` : ""}</span></div>`;
};

function panelFeedShell(innerHtml) {
  if (!SNAP) {
    return SNAP_ERROR
      ? staleBannerHtml(null, SNAP_ERROR, "retryLive")
      : `<div class="card muted" role="status">${tr("Свързване с потока от данни…", "Loading live feed data…")}</div>`;
  }
  const staleNote = (SNAP_STALE || SNAP_ERROR)
    ? staleBannerHtml(SNAP.generated_at || SNAP_FETCHED_AT, SNAP_ERROR || tr("Връзката със сървъра е прекъсната", "Server connection lost"), "retryLive")
    : "";
  return staleNote + innerHtml;
}

const applyPctWidths = (container) => {
  container?.querySelectorAll(".bar-fill[data-pct], .truth-seg[data-pct]").forEach((el) => {
    el.style.width = `${el.dataset.pct}%`;
  });
};

async function runVoiPriority() {
  const mySeq = ++voiReqSeq;
  SCEN_STATE.voiLoading = true;
  SCEN_STATE.voiError = null;
  renderSituation();
  try {
    const res = await postJson("/v1/voi/rank", { region: "burgas_south", hours: 24, hospitals_first: true, top_n: 5 });
    if (mySeq === voiReqSeq) SCEN_STATE.voiResult = res;
  } catch (err) {
    if (mySeq === voiReqSeq) SCEN_STATE.voiError = err.message;
  } finally {
    if (mySeq === voiReqSeq) {
      SCEN_STATE.voiLoading = false;
      renderSituation();
    }
  }
}

function renderSituation() {
  syncMapHud();
  const sitEl = $("#situation");
  const prevScroll = sitEl ? sitEl.scrollTop : 0;
  if (ACTIVE_MODE !== "live") {
    sitEl.innerHTML = scenarioBarHtml() + costCardsHtml(SCEN_STATE.cost, SCEN_STATE.brief, true);
    applyPctWidths(sitEl);
    sitEl.scrollTop = prevScroll;
    bindScenarioControls();
    return;
  }
  if (!SNAP) {
    sitEl.innerHTML = scenarioBarHtml() + (
      SNAP_ERROR
        ? staleBannerHtml(null, SNAP_ERROR, "retryLive")
        : `<div class="card muted" role="status">${tr("Свързване с потока от данни на живо…", "Connecting to live situation…")}</div>`
    );
    sitEl.scrollTop = prevScroll;
    bindScenarioControls();
    return;
  }
  const s = SNAP, x = s.situation, c = s.counts, m = x.impact ? x.impact.modelled : null;
  const pollingOff = s.polling === false;
  const totalSources = (s.sources || []).length;
  const okSources = (s.sources || []).filter((src) => src.status === "ok").length;
  const nonOkSources = (s.sources || []).filter((src) => src.status !== "ok");
  const incompleteCoverage = totalSources > 0 && okSources < totalSources;
  const anyActive = (c.confirmed || 0) + (c.reported || 0) + (c.suspected || 0) > 0;
  const liveStaleHtml = (SNAP_STALE || SNAP_ERROR)
    ? staleBannerHtml(s.generated_at || SNAP_FETCHED_AT, SNAP_ERROR || tr("Връзката със сървъра е прекъсната", "Server connection lost"), "retryLive")
    : "";
  sitEl.innerHTML = scenarioBarHtml() + liveStaleHtml + `
    ${pollingOff ? `<div class="callout warn">
      <div class="top mb-4">
        <b>${tr("Локално · емисиите са изключени", "Local · polling disabled")}</b>
        <span class="pill">${tr("Без проверка на живо", "Unverified")}</span>
      </div>
      <div class="muted fs-115">${tr("Източниците на живо не се опресняват в локален режим.", "Live feeds are not polled in local replay mode.")} · <button type="button" class="link-btn" id="liveToSources">${tr("Виж източниците", "Inspect feeds")}</button></div>
    </div>` : incompleteCoverage ? `<div class="callout warn">
      <b>${tr(`Непълно покритие (${okSources}/${totalSources} източника активни) — липсата на сигнали не потвърждава липса на прекъсвания.`, `Incomplete coverage (${okSources}/${totalSources} feeds active) — absence of alerts does not confirm absence of closures.`)}</b>
      <div class="muted fs-115 mt-4">${nonOkSources.map((src) => `${esc(trTerm(src.source))}: ${esc(LANG === "bg" ? trTerm(src.status) : src.status.replace("_", " "))}`).join(" · ")} · <button type="button" class="link-btn" id="liveToSources">${tr("Виж източниците", "Inspect feeds")}</button></div>
    </div>` : `<div class="muted fs-12 my-4-8">
      ${tr("Емисии на живо (Южно Бургаско):", "Live feeds (Burgas South):")} <b>${okSources}/${totalSources}</b> · ${tr("обновено", "updated")} ${ago(s.generated_at)} ·
      <button type="button" class="link-btn" id="liveToSources">${tr("Виж източниците", "Inspect feeds")}</button>
    </div>`}
    <div class="kpis">
      <div class="kpi"><b class="txt-confirmed">${c.confirmed}</b><small>${tr("потвърдени", "confirmed")}</small></div>
      <div class="kpi"><b class="txt-reported">${c.reported}</b><small>${tr("вероятни", "reported")}</small></div>
      <div class="kpi"><b class="txt-suspected">${c.suspected}</b><small>${tr("предполагаеми", "suspected")}</small></div>
    </div>
    <div class="kpis">
      <div class="kpi"><b>${m ? fmt(m.population_disconnected) : 0}</b><small>${tr("изолирани (на живо)", "cut off (live)")}</small></div>
      <div class="kpi"><b id="isoClock">${x.isolation ? fmt(x.isolation.person_hours) : 0}</b><small>${tr("ч.ч. изолация", "isolation p-h")}</small></div>
      <div class="kpi"><b id="detourClock">–</b><small>${tr("ч.ч. обходи", "detour p-h")}</small></div>
    </div>
    ${x.actions.length
      ? `<div class="card"><b>${tr("Активни действия на живо", "Active live actions")}</b><div class="mt-8">${x.actions.map((a) => `<div class="act ${esc(a.priority)}"><b>${esc(trTerm(a.priority))}</b>: ${esc(tr(a.text_bg || a.text, a.text))}</div>`).join("")}</div></div>`
      : `<div class="card">
          <b>${pollingOff || okSources === 0
            ? tr("Състоянието на пътищата не е проверено", "Current road status is unverified")
            : anyActive
              ? tr("Няма препоръчани спешни действия", "No immediate actions triggered")
              : (incompleteCoverage
                  ? tr(`Няма постъпили сигнали от активните източници (${okSources}/${totalSources})`, `No alerts received from active feeds (${okSources}/${totalSources})`)
                  : tr("Няма активни пътни прекъсвания на живо", "No active road closures in live feeds"))}</b>
          <p class="muted my-8">${pollingOff || okSources === 0
            ? tr(
                "Няма актуално потвърждение от емисиите. Нулевите броячи не доказват отворени или безопасни пътища. Използвайте Царево (S1) / Пожар (S2) за локална демонстрация.",
                "No current feed confirmation is available. Zero counters do not establish that roads are open or safe. Use Tsarevo (S1) / Fire (S2) for the local demo."
              )
            : tr(
                "Кликнете на всеки мост на картата за 24 ч оценка или отворете историческия казус Царево (2023) / модела Габрово.",
                "Click any bridge on the map for a 24 h simulation, or open the Tsarevo (2023) case study / Gabrovo priority model."
              )}</p>
          <div class="ops">
            <button type="button" id="openS1FromLive" class="primary-btn">${tr("Отвори Царево (А/Б)", "Open Tsarevo (A/B)")}</button>
            <button type="button" id="openGabrovoFromLive" class="ghost">${tr("Отвори Габрово (NACH)", "Open Gabrovo (NACH)")}</button>
          </div>
        </div>`}
    <div class="card">
      <div class="top">
        <b>${tr("Теренна проверка с най-висока стойност (VOI / EVPI)", "Field scout inspection priority (VOI / EVPI)")}</b>
        <button type="button" id="runLiveVoi" class="ghost" ${SCEN_STATE.voiLoading ? "disabled" : ""}>${SCEN_STATE.voiLoading ? tr("Изчисляване…", "Ranking…") : tr("Провери на терен първо (VOI)", "Field scout priority (VOI)")}</button>
      </div>
      <div class="muted fs-115 mt-4">
        ${tr("Подрежда несигурните мостове по очаквана спестена вреда при проверка (до 20 кандидата, първо болничните коридори).", "Ranks uncertain crossings by expected harm reduced from inspection (up to 20 candidates, hospital corridors first).")}
      </div>
      ${SCEN_STATE.voiError ? `<div class="callout warn mt-8 mb-0">${esc(SCEN_STATE.voiError)}</div>` : ""}
      ${SCEN_STATE.voiResult?.recommendations?.length ? `
        <div class="table-wrap mt-8 mb-0">
          <table class="sheet-table">
            <tr><th>#</th><th>${tr("Мост", "Crossing")}</th><th class="num">EVPI €</th><th class="num">${tr("Риск", "At risk")}</th></tr>
            ${SCEN_STATE.voiResult.recommendations.map((r, idx) => `
              <tr class="opt-row spatial-row" data-focus-crossing="${esc(r.id)}" data-action="focusCrossing" data-id="${esc(r.id)}" tabindex="0">
                <td><b>${idx + 1}</b></td>
                <td><code>${esc(r.id)}</code> ${esc(r.name)}${r.hospital_priority ? ` <span class="badge-hosp">${tr("Болница", "Hospital")}</span>` : ""}</td>
                <td class="num">${fmt(r.evpi_eur)} €</td>
                <td class="num">${fmt((r.population_disconnected || 0) + (r.population_losing_access || 0))}</td>
              </tr>`).join("")}
          </table>
        </div>` : ""}
      ${SCEN_STATE.voiResult?.caveat_en ? `<p class="muted fs-115 mt-8 mb-0">${esc(tr(SCEN_STATE.voiResult.caveat_bg || "", SCEN_STATE.voiResult.caveat_en))}</p>` : ""}
    </div>`;
  bindScenarioControls();
  sitEl.scrollTop = prevScroll;
  $("#liveToSources")?.addEventListener("click", () => activateTab("sources"));
  $("#openS1FromLive")?.addEventListener("click", () => selectMode("s1"));
  $("#openGabrovoFromLive")?.addEventListener("click", () => selectMode("repair_jump"));
  $("#runLiveVoi")?.addEventListener("click", runVoiPriority);
  tick();
}

function renderIncidents() {
  const el = $("#incidents");
  if (!el) return;
  if (!SNAP) { el.innerHTML = panelFeedShell(""); return; }
  const s = SNAP, nIncEl = $("#nInc");
  if (nIncEl) nIncEl.textContent = s.incidents.length || "";
  const intro = `<div class="callout">
    <b>${tr("Потвърдено / Вероятно / Предполагаемо", "Confirmed / Reported / Suspected")}</b>:
    ${tr("Сателитната маска маркира риск (Предполагаемо). Пълно затваряне става Потвърдено при запис от АПИ или проверка от терен.", "Satellite masks flag risk (Suspected). Full closure requires official road-agency confirmation or field verification.")}
  </div>`;
  const card = (i, closed) => `<div class="card"><div class="top"><b>${esc(i.name)}</b><span class="pill st-${esc(i.status)}">${esc(statusLabel(i.status))}</span></div>
    <span class="muted">${esc(i.crossing)}, ${tr("открит", "opened")} ${local(i.opened_at)}${i.failed_at ? tr(", неуспешен ", ", failed ") + local(i.failed_at) : ""}${closed ? tr(", приключен ", ", closed ") + local(i.closed_at) : ""}</span>
    <div><b>${esc(trRule(i.rule))}</b></div>${(i.evidence || []).map(evHtml).join("")}${closed ? "" : opsButtons(i.crossing)}</div>`;
  el.innerHTML = panelFeedShell(intro +
    (s.incidents.length ? s.incidents.map((i) => card(i, false)).join("") : `<p class="muted">${tr("Няма отворени инциденти.", "No open incidents.")}</p>`) +
    (s.recent_closed.length ? `<h3>${tr("Скоро приключени (14 дни)", "Recently resolved (14 days)")}</h3>` + s.recent_closed.map((i) => card(i, true)).join("") : ""));
}

function renderSources() {
  const el = $("#sources");
  if (!el) return;
  if (!SNAP) { el.innerHTML = panelFeedShell(""); return; }
  const dotCls = { ok: "dot-ok", degraded: "dot-suspected", stale: "dot-reported", error: "dot-confirmed", pending: "dot-normal", not_configured: "dot-off" };
  const intro = `<div class="callout">
    <b>${tr("Официални източници (Copernicus, АПИ, GloFAS)", "Official Data Feeds (Copernicus, Road Agency, GloFAS)")}</b>:
    ${tr("Времето за сателитно наблюдение (минути до часове) се отчита отделно от мрежовото изчисление (милисекунди).", "Satellite acquisition latency (minutes to hours) is tracked separately from network computation (milliseconds).")}
  </div>`;
  el.innerHTML = panelFeedShell(intro + `<div class="table-wrap"><table class="sheet-table"><tr><th>${tr("Източник", "Source")}</th><th>${tr("Състояние", "Status")}</th><th>${tr("Проверен", "Checked")}</th><th class="num">${tr("Сигнали", "Signals")}</th></tr>
    ${SNAP.sources.map((h) => {
      const warnList = Array.isArray(h.warnings) && h.warnings.length ? h.warnings.map(esc).join("; ") : "";
      const detail = h.last_error ? esc(h.last_error) : warnList;
      return `<tr><td><b>${esc(trTerm(h.source))}</b></td>
      <td><span class="dot ${dotCls[h.status] || "dot-normal"}" aria-hidden="true"></span>${esc(LANG === "bg" ? trTerm(h.status) : h.status.replace("_", " "))}</td>
      <td>${ago(h.last_ok)}</td><td class="num">${h.signals} (${h.matched})</td></tr>
      ${detail ? `<tr><td colspan="4" class="muted">${detail}</td></tr>` : ""}`;
    }).join("")}</table></div>
    <p class="muted op-only">${tr("База данни", "Database")}: ${esc(SNAP.database.kind)} (${SNAP.database.ok ? tr("наред", "ok") : tr("резервен режим", "fallback")}). ${tr("Снимка", "Snapshot")} v${SNAP.version}, <a href="/v1/raw" target="_blank" rel="noopener">/v1/raw</a>.</p>`);
}

function renderLog() {
  const el = $("#log");
  if (!el) return;
  if (!SNAP) { el.innerHTML = panelFeedShell(""); return; }
  const intro = `<div class="callout"><b>${tr("Одитен дневник (Операторски инструмент)", "Audit Trail (Operator Tool)")}</b></div>`;
  el.innerHTML = panelFeedShell(intro + (SNAP.events.length ? `<div class="table-wrap"><table class="sheet-table"><tr><th>${tr("Време", "Time")}</th><th>${tr("Участък", "Crossing")}</th><th>${tr("Промяна", "Transition")}</th><th>${tr("Източник", "By")}</th></tr>
    ${SNAP.events.map((e) => `<tr><td>${local(e.at)}</td><td>${esc(e.note)}</td><td>${esc(statusLabel(e.from_status))} → <b>${esc(statusLabel(e.to_status))}</b></td><td>${esc(trTerm(e.by))}</td></tr>`).join("")}</table></div>`
    : `<p class="muted">${tr("Няма промени в текущата сесия.", "No status changes yet.")}</p>`));
}

function dynCompareHtml() {
  if (SCEN_STATE.dynLoading) return `<div class="card muted" role="status">${tr("Изчисляване на сравнение между два моста…", "Comparing bridge pair…")}</div>`;
  if (SCEN_STATE.dynError) return staleBannerHtml(SCEN_STATE.dynCompare ? SCEN_STATE.dynCompareAt : null, SCEN_STATE.dynError, "retryDynCompare");
  const d = SCEN_STATE.dynCompare;
  if (!d) return "";
  const opts = (d.options || []).filter((o) => o.option === 1 || o.option === 2);
  const comp = d.comparison || {};
  const cs = d.case_study?.frozen_inputs || {};
  const ji = d.joint_closure_interaction || cs.joint_closure_interaction || null;
  return `<div class="card">
    <div class="top">
      <b>${esc(d.case_study ? tr(d.case_study.name_bg || d.case_study.name, d.case_study.name) : tr("Сравнение на два моста", "Two-bridge comparison"))}</b>
      <span class="label">${esc(tr(comp.label_bg || "", comp.label_en || ""))}</span>
    </div>
    <div class="muted fs-115 mt-4">
      ${tr("Обход по Път А:", "Road A detour:")} <b>${cs.road_a_detour_min == null ? tr("прекъснат", "severed") : `+${cs.road_a_detour_min} ${tr("мин", "min")}`}</b> ·
      ${tr("Изолирани при Б:", "Isolated on B:")} <b>${fmt(cs.base_isolated_population_b || 0)}</b>${ji ? ` · ${tr("Заедно А+Б изол.:", "Joint A+B isolated:")} <b>${fmt(ji.isolated_pop_joint_ab)}</b>${ji.synergy_extra_isolated_pop > 0 ? ` (+${fmt(ji.synergy_extra_isolated_pop)} ${tr("синергия", "synergy")})` : ""}` : ""}
    </div>
    ${(d.data_gaps || []).length ? `<div class="econ-note txt-reported">${trList(d.data_gaps_bg, d.data_gaps).map(esc).join(" ")}</div>` : ""}
    ${comp.ranking_stress_test?.tested_endpoints ? `<div class="econ-note ranking-stress-note" data-status="${esc(comp.ranking_stress_test.status)}">${esc(tr(comp.ranking_stress_test.statement_bg || "", comp.ranking_stress_test.statement_en || ""))}</div>` : ""}
    ${opts.map((o) => {
      const rng = o.science_indirect_breakdown?.uncertainty_range_eur;
      const tot = o.science_indirect_breakdown?.comprehensive_indirect_eur;
      return `<div class="opt-card ${o.is_lower_cost ? "tone-good" : "tone-warn"} mt-8 mb-0">
        <div class="opt-head">
          <b>${esc(tr(o.name_bg || o.name, o.name))}</b>
          <span class="pill ${o.is_lower_cost ? "on" : "st-reported"}">${o.is_lower_cost ? tr("По-нисък разход", "Lower modelled cost") : (tot == null ? tr("Неизвестно", "Unknown") : `+${fmtEur(o.difference_from_lowest_eur)}`)}</span>
        </div>
        <div class="opt-metrics">
          <div class="opt-metric"><small>${tr("Без болница", "Hospital cut")}</small><b>${esc(tr(o.days_bg || "", o.days_en || ""))}</b></div>
          <div class="opt-metric"><small>${tr("Пълен разход", "Modelled cost")}</small><b>${fmtEur(tot)}</b>${rng ? `<div class="sub-range">${fmtShortEur(rng.low)} – ${fmtShortEur(rng.high)}</div>` : ""}</div>
        </div>
      </div>`;
    }).join("")}
  </div>`;
}

function verifyResultHtml(v) {
  if (!v) return "";
  const cls = v.verdict === "match" ? "ok" : (v.verdict === "not_reproducible_offline" ? "warn" : "bad");
  const pillCls = cls === "ok" ? "st-reopened" : cls === "warn" ? "st-suspected" : "st-confirmed";
  const verdictLabels = {
    match: tr("СЪВПАДЕНИЕ", "MATCH"),
    mismatch: tr("РАЗМИНАВАНЕ", "MISMATCH"),
    tampered: tr("МАНИПУЛИРАН", "TAMPERED"),
    not_reproducible_offline: tr("НЕПРОВЕРИМ ОФЛАЙН", "NOT REPRODUCIBLE OFFLINE"),
  };
  const sealRaw = v.seal?.status || "unsealed";
  const sealLabels = {
    valid: tr("валиден", "valid"),
    invalid: tr("невалиден", "invalid"),
    unsealed: tr("неподписан", "unsealed"),
    key_mismatch: tr("различен ключ", "key_mismatch"),
    unverifiable: tr("непроверим", "unverifiable"),
  };
  const boolTxt = (b) => (b == null ? "—" : (b ? tr("да", "yes") : tr("не", "no")));
  const diffs = Array.isArray(v.differences) ? v.differences : [];
  const fmtVal = (val) => (typeof val === "object" && val !== null ? JSON.stringify(val) : String(val ?? "null"));
  return `<div class="verify-verdict ${cls} mt-8">
    <div class="top">
      <span class="pill ${pillCls}">${esc(verdictLabels[v.verdict] || String(v.verdict || ""))}</span>
      <span class="muted fs-115">${tr("Печат:", "Seal:")} <b>${esc(sealLabels[sealRaw] || sealRaw)}</b></span>
    </div>
    <div class="muted fs-115 mt-4">
      ${tr("Цялост:", "Integrity:")} <b>${esc(boolTxt(v.integrity_ok))}</b> ·
      ${tr("Изпълнение:", "Run ID:")} <b>${esc(boolTxt(v.run_id_match))}</b> ·
      ${tr("Код:", "Code:")} <b>${esc(boolTxt(v.code_version_match))}</b> ·
      ${tr("Мрежа:", "Network:")} <b>${esc(boolTxt(v.network_version_match))}</b>
    </div>
    ${v.reason ? `<div class="muted mt-4">${esc(tr(v.reason_bg || v.reason, v.reason))}</div>` : ""}
    ${diffs.length ? `<div class="table-wrap mt-8"><table class="sheet-table">
      <tr><th>${tr("Поле", "Path")}</th><th>${tr("Очаквано", "Expected")}</th><th>${tr("Получено", "Actual")}</th></tr>
      ${diffs.map((d) => `<tr><td><code>${esc(d.path)}</code></td><td>${esc(fmtVal(d.expected))}</td><td>${esc(fmtVal(d.actual))}</td></tr>`).join("")}
    </table></div>` : ""}
  </div>`;
}

function calibrationResultHtml(c) {
  if (!c) return "";
  const num = (v, maxD = 1) => (v == null ? "—" : esc(Number(v).toLocaleString(locale(), { maximumFractionDigits: maxD })));
  const defBeta = c.default_beta ?? 0.05;
  const defMape = c.default_loo_mape_pct ?? c.default_mape_pct ?? c.default_beta_mape_pct;
  const bestBeta = c.best_beta;
  const bestMape = c.best_loo_mape_pct ?? c.best_mape_pct ?? c.best_beta_mape_pct;
  const ipfFeasible = c.ipf_feasible ?? c.ipf?.feasible;
  const ipfRes = c.ipf_max_abs_residual ?? c.ipf_max_residual_pct ?? c.ipf?.max_residual_pct ?? c.ipf_max_residual ?? c.ipf?.max_residual;
  const isPctRes = (c.ipf_max_abs_residual == null) && (c.ipf_max_residual_pct != null || c.ipf?.max_residual_pct != null);
  const ipfResTxt = ipfRes == null ? "—" : `${num(ipfRes, 1)}${isPctRes ? "%" : ""}`;
  const caveatTxt = tr(c.caveat_bg || "", c.caveat_en || "") || (c.low_power_warning
    ? tr("Малък брой участъци — калибрирането е с ниска статистическа мощност.", "Small sample size — low statistical power for calibration.")
    : "");
  const rows = Array.isArray(c.loo_rows) ? c.loo_rows : [];
  return `<div class="mt-8">
    <div class="cal-grid">
      <div class="cal-stat">
        <small>${tr("Базова β", "Default β")} (${num(defBeta, 3)})</small>
        <b>${defMape == null ? "—" : `${num(defMape, 1)}%`}</b>
        <span class="muted">${tr("LOO грешка (MAPE)", "LOO MAPE")}</span>
      </div>
      <div class="cal-stat">
        <small>${tr("Най-добра β", "Best β")} (${num(bestBeta, 3)})</small>
        <b>${bestMape == null ? "—" : `${num(bestMape, 1)}%`}</b>
        <span class="muted">${tr("LOO грешка (MAPE)", "LOO MAPE")}</span>
      </div>
      <div class="cal-stat">
        <small>${tr("IPF съвместимост", "IPF feasibility")}</small>
        <b class="${ipfFeasible === false ? "txt-confirmed" : "txt-ok"}">${ipfFeasible == null ? "—" : (ipfFeasible ? tr("Съвместим", "Feasible") : tr("Противоречив", "Infeasible"))}</b>
        <span class="muted">${tr("Макс. остатък:", "Max residual:")} ${ipfResTxt}</span>
      </div>
    </div>
    ${c.low_power_warning ? `<div class="callout warn mt-8">${esc(caveatTxt)}</div>` : (caveatTxt ? `<div class="econ-note">${esc(caveatTxt)}</div>` : "")}
    ${rows.length ? `<div class="table-wrap mt-8"><table class="sheet-table">
      <tr><th>${tr("Участък", "Crossing")}</th><th class="num">${tr("Наблюдавано", "Observed")}</th><th class="num">${tr("Прогноза (базова)", "Predicted (default)")}</th><th class="num">${tr("Прогноза (най-добра)", "Predicted (best)")}</th><th class="num">${tr("Грешка %", "Error %")}</th></tr>
      ${rows.map((r) => {
        const obs = r.observed ?? r.observed_vpd;
        const pDef = r.predicted_default ?? r.default_predicted ?? r.pred_default;
        const pBest = r.predicted_best ?? r.best_predicted ?? r.pred_best;
        const errP = r.pct_error_best ?? r.error_pct ?? r.best_error_pct ?? r.ape_pct ?? r.mape_pct;
        return `<tr class="spatial-row" data-focus-crossing="${esc(r.crossing)}" data-action="focusCrossing" data-id="${esc(r.crossing)}" tabindex="0">
          <td title="${esc(r.name || r.crossing)}"><code>${esc(r.crossing)}</code></td>
          <td class="num">${fmt(obs)}</td>
          <td class="num">${pDef == null ? "—" : fmt(pDef)}</td>
          <td class="num">${pBest == null ? "—" : fmt(pBest)}</td>
          <td class="num">${errP == null ? "—" : `${num(errP, 1)}%`}</td>
        </tr>`;
      }).join("")}
    </table></div>` : ""}
  </div>`;
}

async function runDynCompare(ca, cb) {
  if (!ca || !cb || ca === cb) {
    SCEN_STATE.dynError = tr("Изберете два различни моста.", "Select two different bridges.");
    SCEN_STATE.dynCompare = null;
    renderAnalystTab();
    return;
  }
  SCEN_STATE.dynLoading = true;
  SCEN_STATE.dynError = null;
  renderAnalystTab();
  try {
    SCEN_STATE.dynCompare = await postJson("/v1/costs/compare", {
      region: "burgas_south", crossing_a: ca, crossing_b: cb,
      value_of_time_eur: Number(SCEN_STATE.s1Vot ?? 12.5),
      daily_isolation_eur_per_person: Number(SCEN_STATE.s1IsoEur ?? 30),
    });
    SCEN_STATE.dynCompareAt = new Date().toISOString();
  } catch (err) {
    SCEN_STATE.dynError = err.message;
  } finally {
    SCEN_STATE.dynLoading = false;
    renderAnalystTab();
  }
}

async function submitFloodUpload(payload, loadingKey = "loading") {
  const mySeq = ++scenReqSeq;
  SCEN_STATE[loadingKey] = true;
  SCEN_STATE.error = null;
  if (loadingKey === "uploadLoading") SCEN_STATE.uploadError = null;
  renderSituation();
  renderAnalystTab();
  try {
    const region = payload.region || "burgas_south";
    const res = await postJson("/v1/hazards/upload", { ...payload, include_brief: true });
    if (mySeq !== scenReqSeq) return;
    if (ACTIVE_REGION !== region) await loadNetwork(region, false);
    if (mySeq !== scenReqSeq) return;
    SCEN_STATE.cost = res;
    SCEN_STATE.costRequest = null;
    SCEN_STATE.uploadRequest = payload;
    SCEN_STATE.brief = res.brief || null;
    SCEN_STATE.costAt = new Date().toISOString();
  } catch (err) {
    if (mySeq === scenReqSeq) {
      if (loadingKey === "uploadLoading") SCEN_STATE.uploadError = err.message;
      else SCEN_STATE.error = err.message;
    }
  } finally {
    if (mySeq === scenReqSeq) {
      SCEN_STATE[loadingKey] = false;
      paintScenarioOverlay();
      updateLegend();
      renderSituation();
      renderAnalystTab();
    }
  }
}

async function runFloodUpload(geojson, eventId = "uploaded-flood") {
  clearRepair();
  ACTIVE_MODE = "custom";
  await submitFloodUpload({
    geojson,
    region: "burgas_south",
    event_id: eventId,
    hours: 24,
    traffic_mode: "road_class_default",
    seasonal_multiplier: 1.0,
  }, "uploadLoading");
}

async function runSampleFloodPolygon() {
  const lat = S1_BRIDGES.B.lat, lon = S1_BRIDGES.B.lon, dLat = 0.006, dLon = 0.008;
  const ring = [[lon - dLon, lat - dLat], [lon + dLon, lat - dLat], [lon + dLon, lat + dLat], [lon - dLon, lat + dLat], [lon - dLon, lat - dLat]];
  await runFloodUpload({
    type: "FeatureCollection",
    features: [{ type: "Feature", properties: { name: "Tsarevo sample polygon" }, geometry: { type: "Polygon", coordinates: [ring] } }],
  }, "sample-tsarevo-flood");
}

function parseCalibrationTraffic(text) {
  const out = {};
  const parts = String(text || "").split(/[\n,;]+/).map((s) => s.trim()).filter(Boolean);
  for (const part of parts) {
    const m = /^([A-Za-z0-9_-]+)\s*[:=\s]\s*(-?\d+(?:\.\d+)?)$/.exec(part);
    if (!m) return { error: tr(`Неразпознат запис: „${part}“. Използвайте X027: 2500.`, `Invalid entry: "${part}". Use X027: 2500.`) };
    const val = Number(m[2]);
    if (!Number.isFinite(val) || val < 0) return { error: tr(`Невалидна стойност за ${m[1]}.`, `Invalid traffic value for ${m[1]}.`) };
    const cid = /^x\d+$/i.test(m[1]) ? m[1].toUpperCase() : m[1];
    out[cid] = val;
  }
  if (Object.keys(out).length < 2) {
    return { error: tr("Въведете поне 2 участъка (напр. X027: 2500, X045: 1000).", "Enter at least 2 crossings (e.g. X027: 2500, X045: 1000).") };
  }
  return { crossing_traffic: out };
}

async function runTrafficCalibration() {
  const raw = ($("#calInput")?.value ?? SCEN_STATE.calText ?? "").trim();
  SCEN_STATE.calText = raw;
  const parsed = parseCalibrationTraffic(raw);
  if (parsed.error) {
    SCEN_STATE.calError = parsed.error;
    SCEN_STATE.calResult = null;
    renderAnalystTab();
    return;
  }
  SCEN_STATE.calLoading = true;
  SCEN_STATE.calError = null;
  renderAnalystTab();
  try {
    SCEN_STATE.calResult = await postJson("/v1/calibrate/traffic", {
      region: "burgas_south",
      crossing_traffic: parsed.crossing_traffic,
    });
  } catch (err) {
    SCEN_STATE.calResult = null;
    SCEN_STATE.calError = err.message;
  } finally {
    SCEN_STATE.calLoading = false;
    renderAnalystTab();
  }
}

function renderAnalystTab() {
  const anEl = $("#analyst");
  if (!anEl) return;
  const pilotNet = NET_CACHE["burgas_south"] || NET;
  if (!pilotNet) {
    anEl.innerHTML = SCEN_STATE.error
      ? staleBannerHtml(null, SCEN_STATE.error, "retryNetwork")
      : `<div class="card muted" role="status">${tr("Зареждане на пътната мрежа…", "Loading road network…")}</div>`;
    return;
  }
  const prevCid = $("#anCustomCross")?.value;
  const prevA = $("#anCmpA")?.value || "X027";
  const prevB = $("#anCmpB")?.value || "X045";
  const makeOpts = (sel) => pilotNet.crossings.slice(0, 25).map((c) =>
    `<option value="${esc(c.id)}" ${c.id === sel ? "selected" : ""}>${esc(c.id)}: ${esc(c.name)}</option>`
  ).join("");
  anEl.innerHTML = `
    <div class="callout">
      <b>${tr("Обяснима обосновка и правила срещу двойно броене", "Explainability & anti-double-counting rules")}</b>:
      ${tr("Обходите (C1), достъпът до болница (C3) и затворените обекти (C4) са разделени без припокриване.", "Detour cost (C1), hospital isolation (C3), and service outages (C4) are kept separate without double counting.")}
    </div>
    <div class="card">
      <div class="ops mt-0">
        <button id="anTabS1">${tr("Царево (А/Б)", "Tsarevo (A/B)")}</button>
        <button id="anTabS2">${tr("Пожар (S2)", "Fire (S2)")}</button>
        <button id="anTabLive">${tr("На живо", "Live")}</button>
      </div>
      <div class="form-row mt-8 form-divider">
        <label>${tr("Тест на единичен мост:", "Single crossing test:")} <select id="anCustomCross">${makeOpts(prevCid)}</select></label>
        <button class="ghost" id="anCustomRun">${tr("24 ч тест", "Simulate 24 h")}</button>
      </div>
      <div class="form-row mt-4 form-divider">
        <label>${tr("Сравни два моста — А:", "Compare bridges — A:")} <select id="anCmpA">${makeOpts(prevA)}</select></label>
        <label>${tr("Б:", "B:")} <select id="anCmpB">${makeOpts(prevB)}</select></label>
        <button class="ghost" id="anCmpRun">${tr("Сравни А/Б", "Compare A/B")}</button>
      </div>
      <div class="form-row mt-4 mb-0 form-divider">
        <label class="flex-1">${tr("Качи GeoJSON наводнение (Copernicus / CEMS):", "Upload flood GeoJSON (Copernicus / CEMS):")}
          <input type="file" id="floodFileInput" accept=".geojson,.json,application/geo+json,application/json">
        </label>
        <button type="button" class="ghost" id="floodSampleBtn" ${SCEN_STATE.uploadLoading ? "disabled" : ""}>${SCEN_STATE.uploadLoading ? tr("Анализ…", "Analysing…") : tr("Пробен полигон (Царево)", "Sample polygon (Tsarevo)")}</button>
      </div>
      ${SCEN_STATE.uploadError ? `<div class="callout warn mt-8 mb-0">${esc(SCEN_STATE.uploadError)}</div>` : ""}
    </div>
    <div class="card">
      <b>${tr("Калибриране на трафика и LOO проверка", "Traffic Calibration & Held-Out Validation (LOO)")}</b>
      <div class="form-row mt-8 mb-0">
        <input id="calInput" class="flex-1" value="${esc(SCEN_STATE.calText || "")}" aria-label="${esc(tr("Наблюдаван трафик по участъци", "Observed crossing traffic"))}">
        <button type="button" class="ghost" id="calSampleBtn" ${SCEN_STATE.calLoading ? "disabled" : ""}>${tr("Пример", "Sample")}</button>
        <button type="button" class="ghost" id="calRunBtn" ${SCEN_STATE.calLoading ? "disabled" : ""}>${SCEN_STATE.calLoading ? tr("Калибриране…", "Calibrating…") : tr("Калибрирай и провери", "Calibrate & validate")}</button>
      </div>
      ${SCEN_STATE.calError ? `<div class="callout warn mt-8 mb-0">${esc(SCEN_STATE.calError)}</div>` : ""}
      ${calibrationResultHtml(SCEN_STATE.calResult)}
    </div>
    <div class="card">
      <b>${tr("Независима проверка на пакет за одит (.json)", "Independent Review Package Verifier")}</b>
      <div class="form-row mt-8 mb-0">
        <label class="flex-1">${tr("Качи пакет за проверка (.json):", "Upload review package (.json):")}
          <input type="file" id="verifyPkgInput" accept=".json,application/json">
        </label>
      </div>
      ${SCEN_STATE.verifyLoading ? `<div class="muted mt-8" role="status">${tr("Проверка на пакета и преизчисляване…", "Verifying package digest and rerunning…")}</div>` : ""}
      ${SCEN_STATE.verifyError ? `<div class="callout warn mt-8 mb-0">${esc(SCEN_STATE.verifyError)}</div>` : ""}
      ${verifyResultHtml(SCEN_STATE.verifyResult)}
    </div>
    ${dynCompareHtml()}
    <div id="anOut">${SCEN_STATE.loading || SCEN_STATE.error || SCEN_STATE.cost ? costCardsHtml(SCEN_STATE.cost, SCEN_STATE.brief, false) : `<p class="muted">${tr("Изберете сценарий, единичен мост или двойка мостове горе за подробен отчет.", "Choose a preset scenario, single crossing, or bridge pair above for a detailed briefing.")}</p>`}</div>`;
  applyPctWidths(anEl);
  $("#anTabS1")?.addEventListener("click", () => selectMode("s1"));
  $("#anTabS2")?.addEventListener("click", () => selectMode("s2"));
  $("#anTabLive")?.addEventListener("click", () => selectMode("live"));
  $("#anCustomRun")?.addEventListener("click", async () => {
    const cid = $("#anCustomCross").value, mySeq = ++scenReqSeq;
    clearRepair(); ACTIVE_MODE = "custom"; SCEN_STATE.error = null;
    const payload = { region: "burgas_south", crossings: [cid], hours: 24, traffic_mode: "road_class_default", seasonal_multiplier: 1.0 };
    SCEN_STATE.loading = true; renderSituation(); renderAnalystTab();
    try {
      const cost = await postJson("/v1/costs/scenario", { ...payload, include_brief: true });
      if (mySeq !== scenReqSeq) return;
      SCEN_STATE.cost = cost; SCEN_STATE.costRequest = payload; SCEN_STATE.uploadRequest = null; SCEN_STATE.brief = cost.brief;
      SCEN_STATE.costAt = new Date().toISOString();
    } catch (err) { if (mySeq === scenReqSeq) SCEN_STATE.error = err.message; }
    finally { if (mySeq === scenReqSeq) { SCEN_STATE.loading = false; paintScenarioOverlay(); renderSituation(); renderAnalystTab(); } }
  });
  $("#anCmpRun")?.addEventListener("click", () => runDynCompare($("#anCmpA")?.value, $("#anCmpB")?.value));
  $("#floodSampleBtn")?.addEventListener("click", runSampleFloodPolygon);
  $("#floodFileInput")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      await runFloodUpload(parsed, file.name.slice(0, 60));
    } catch (err) {
      SCEN_STATE.uploadError = err.message;
      renderAnalystTab();
    }
  });
  $("#calInput")?.addEventListener("input", (e) => { SCEN_STATE.calText = e.target.value; });
  $("#calInput")?.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); runTrafficCalibration(); } });
  $("#calSampleBtn")?.addEventListener("click", () => {
    SCEN_STATE.calText = "X027: 2500, X045: 1000";
    if ($("#calInput")) $("#calInput").value = SCEN_STATE.calText;
    runTrafficCalibration();
  });
  $("#calRunBtn")?.addEventListener("click", runTrafficCalibration);
  $("#verifyPkgInput")?.addEventListener("change", async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    SCEN_STATE.verifyLoading = true;
    SCEN_STATE.verifyError = null;
    renderAnalystTab();
    try {
      const parsed = JSON.parse(await file.text());
      SCEN_STATE.verifyResult = await postJson("/v1/review/verify", parsed);
    } catch (err) {
      SCEN_STATE.verifyResult = null;
      SCEN_STATE.verifyError = err.message;
    } finally {
      SCEN_STATE.verifyLoading = false;
      renderAnalystTab();
    }
  });
}

function renderFeeds() {
  renderIncidents(); renderSources(); renderLog(); paintMarkers(); paintS1VisualImpact();
  const updEl = $("#updated");
  if (!updEl) return;
  if (!SNAP) {
    updEl.textContent = SNAP_ERROR ? tr("грешка при данни", "feed error") : tr("зареждане…", "loading…");
  } else {
    updEl.textContent = (SNAP_STALE ? tr("остарели: ", "stale: ") : tr("данни ", "data ")) + ago(SNAP.generated_at);
  }
}

function render() {
  syncOperatorUi();
  renderAnalystTab();
  if (!SNAP) return;
  updateConnectionStatus();
  renderSituation(); renderFeeds();
}

// A new snapshot only changes live panels; scenario and analyst inputs are left alone so typing is not lost
function renderLive() {
  if (!SNAP) return;
  updateConnectionStatus();
  const el = document.activeElement;
  const typing = el && el.matches("input, select, textarea") && el.closest("#situation");
  if (ACTIVE_MODE === "live" && !typing) renderSituation();
  renderFeeds();
}

function tick() {
  if (!SNAP || ACTIVE_MODE !== "live") return;
  const x = SNAP.situation, now = Date.now();
  if (x.isolation && $("#isoClock")) $("#isoClock").textContent = fmt(x.isolation.person_hours + x.isolation.people_now * (now - Date.parse(x.isolation.as_of)) / 3.6e6);
  const rows = x.cost.filter((r) => r.rate_per_hour != null);
  if ($("#detourClock")) $("#detourClock").textContent = rows.length ? fmt(rows.reduce((t, r) => t + r.rate_per_hour *
    ((r.closed_at ? Date.parse(r.closed_at) : now) - Date.parse(r.failed_at)) / 3.6e6, 0)) : "–";
  $("#updated").textContent = tr("данни ", "data ") + ago(SNAP.generated_at);
}
setInterval(tick, 1000);

let LIVE_OK = false;
let READY_INFO = null;
async function fetchReadyStatus() {
  try {
    const r = await fetch("/v1/ready");
    const data = await r.json();
    if (data && typeof data === "object") {
      READY_INFO = data;
      updateConnectionStatus();
    }
  } catch (_) { /* ignore transient network probe error */ }
}
function updateConnectionStatus() {
  const badge = $("#live");
  if (!badge) return;
  const rdy = READY_INFO;
  const notReady = Boolean(rdy && rdy.ready === false);
  const demoMode = Boolean(rdy?.demo_mode || SNAP?.polling === false);
  if (notReady) {
    badge.className = "pill off";
    badge.textContent = tr("не е готов", "not ready");
  } else if (!LIVE_OK) {
    badge.className = "pill off";
    badge.textContent = tr("свързване…", "reconnecting…");
  } else if (demoMode) {
    badge.className = "pill";
    badge.textContent = tr("Локално демо", "Local replay");
  } else {
    badge.className = "pill on";
    badge.textContent = tr("на живо", "live");
  }
  if (rdy) {
    badge.title = [
      `v:${rdy.code_version || "dev"}`,
      `ready:${rdy.ready ? "ok" : "no"}`,
      `db:${rdy.database?.ok ? "ok" : "down"}`,
      `poll:${rdy.polling_enabled ? "on" : "off"}`,
      `llm:${rdy.llm_enabled ? "on" : "off"}`,
    ].join(" · ");
  }
}
function setLive(ok) {
  LIVE_OK = ok;
  updateConnectionStatus();
}
function connect() {
  const es = new EventSource("/v1/stream");
  es.addEventListener("open", () => {
    SNAP_STALE = false;
    SNAP_ERROR = null;
    setLive(true);
    fetchReadyStatus();
  });
  es.addEventListener("situation", (m) => {
    SNAP = JSON.parse(m.data);
    SNAP_STALE = false;
    SNAP_ERROR = null;
    SNAP_FETCHED_AT = new Date().toISOString();
    renderLive();
  });
  es.addEventListener("error", () => {
    SNAP_STALE = Boolean(SNAP);
    SNAP_ERROR = tr("Връзката със сървъра е прекъсната (сървърът може да е спрян)", "Server connection lost (server may be stopped)");
    setLive(false);
    renderFeeds();
    if (ACTIVE_MODE === "live") renderSituation();
    if (es.readyState === EventSource.CLOSED) setTimeout(connect, 5000);  // the browser gives up after a non-stream answer
  });
}
async function retryLiveSituation() {
  SNAP_ERROR = null;
  if (ACTIVE_MODE === "live") renderSituation();
  renderFeeds();
  try {
    SNAP = await getJson("/v1/situation");
    SNAP_STALE = false;
    SNAP_ERROR = null;
    SNAP_FETCHED_AT = new Date().toISOString();
    LIVE_OK = true;
    fetchReadyStatus();
    renderLive();
  } catch (err) {
    SNAP_STALE = Boolean(SNAP);
    SNAP_ERROR = err.message;
    LIVE_OK = false;
    updateConnectionStatus();
    renderFeeds();
    if (ACTIVE_MODE === "live") renderSituation();
  }
}
async function retryLoadNetwork() {
  SCEN_STATE.error = null;
  try {
    await loadNetwork(ACTIVE_REGION || "burgas_south", true);
    render();
  } catch (err) {
    SCEN_STATE.error = err.message;
    $("#situation").innerHTML = scenarioBarHtml() + staleBannerHtml(null, err.message, "retryNetwork");
    renderAnalystTab();
  }
}
setInterval(async () => {
  if (LIVE_OK) return;
  try {
    SNAP = await getJson("/v1/situation");
    SNAP_STALE = false;
    SNAP_ERROR = null;
    SNAP_FETCHED_AT = new Date().toISOString();
    renderLive();
  } catch (_) { /* offline; SSE keeps retrying */ }
}, 30000);

// ---------------------------------------------------------------- repair order (Gabrovo + live weight sliders w1, w2, w3)
let REPAIR = null, REPAIR_CACHE = null, repairLayer = null, nachLayer = null, repairAll = false, repairError = null, repairAt = null, repairLoading = false, repairReqSeq = 0;
const REPAIR_REGION = "gabrovo";
const DEPTH_COLORS = { shallow: C["accent-soft"], moderate: C.hospital, deep: C["accent-active-bg"], unknown: C["accent-bright"] };
const stepColor = (n) => (n <= 10 ? C.confirmed : n <= 30 ? C.reported : C.suspected);

function clearRepair() {
  repairReqSeq++;
  repairPlanSeq++;
  repairLoading = false;
  SCEN_STATE.repairPlan = null;
  SCEN_STATE.repairPlanLoading = false;
  [repairLayer, nachLayer].forEach((l) => l && l.remove());
  repairLayer = nachLayer = null;
  if (REPAIR) { REPAIR = null; renderRepairTab(); }
}

// Weights the server ranked with (scripts/repair_priority.py); the sliders start here
function serverWeights() {
  const w = REPAIR?.weights || {};
  return { b: w.B_link_criticality ?? 0.4, c: w.C_access_loss ?? 0.4, a: w.A_nach ?? 0.2 };
}

function computeWeightedSequence() {
  const base = serverWeights();
  if (!REPAIR) return { rows: [], wNorm: base };
  const sum = (WEIGHTS.b + WEIGHTS.c + WEIGHTS.a) || 1;
  const wb = WEIGHTS.b / sum, wc = WEIGHTS.c / sum, wa = WEIGHTS.a / sum;
  if (SCEN_STATE.repairPlan?.sequence) {
    return {
      rows: SCEN_STATE.repairPlan.sequence.map((r) => ({ ...r, sens: r.sensitivity || null })),
      wNorm: SCEN_STATE.repairPlan.weights || { b: wb, c: wc, a: wa },
    };
  }
  const unitMap = {};
  REPAIR.units.forEach((u) => { unitMap[u.id] = u; });
  const hospCut = (r) => (unitMap[r.unit]?.share_c || 0) > 0.005 || (r.gain_c || 0) > 0.002;
  const atServerWeights = ["b", "c", "a"].every((k) => Math.abs(WEIGHTS[k] - base[k]) < 1e-9);
  if (atServerWeights && !SCEN_STATE.repairHospFirst) {  // the server's greedy order is authoritative; re-sorting it by F reorders ties and near-ties
    return { rows: REPAIR.sequence.map((r) => ({ ...r, orig_step: r.step, rank_delta: 0, hosp_cut: hospCut(r), sens: unitMap[r.unit]?.sensitivity || null })), wNorm: base };
  }

  // Changed weights or hospital hard-constraint: re-score marginal gains and sort
  const scored = REPAIR.sequence.map((r) => {
    const u = unitMap[r.unit] || {};
    const rawB = (r.gain_b ?? 0) / base.b, rawC = (r.gain_c ?? 0) / base.c, rawA = (r.gain_a ?? 0) / base.a;
    const baseNum = (r.gain_b ?? 0) + (r.gain_c ?? 0) + (r.gain_a ?? 0);
    const effort = r.F > 0 && baseNum > 0 ? baseNum / r.F : (u.time_days || 1);
    const newF = atServerWeights ? r.F : (wb * rawB + wc * rawC + wa * rawA) / effort;
    const dur = u.time_days ?? Math.max(0.1, (r.end_day || 0) - (r.start_day || 0));
    return { ...r, orig_step: r.step, F: newF, dur, hosp_cut: hospCut(r), sens: u.sensitivity || null };
  });

  scored.sort((x, y) => (SCEN_STATE.repairHospFirst ? Number(y.hosp_cut) - Number(x.hosp_cut) : 0) || (y.F - x.F) || (x.orig_step - y.orig_step));
  let day = 0;
  scored.forEach((r, idx) => {
    r.step = idx + 1;
    r.start_day = Number(day.toFixed(1));
    day += r.dur;
    r.end_day = Number(day.toFixed(1));
    r.rank_delta = r.orig_step - r.step;
  });
  return { rows: scored, wNorm: atServerWeights ? base : { b: wb, c: wc, a: wa } };
}

async function fetchRepairPlan() {
  if (!REPAIR) return;
  const mySeq = ++repairPlanSeq;
  SCEN_STATE.repairPlanLoading = true;
  SCEN_STATE.repairPlanError = null;
  const bCrews = boundOf("crews", 1, 10);
  const bBud = boundOf("budget_eur", 0, 500000000);
  const rawB = String(SCEN_STATE.repairBudgetM ?? "").trim();
  const budgetEur = rawB === "" ? null : Math.min(bBud.max, Math.max(bBud.min, Number(rawB) * 1e6));
  try {
    const res = await postJson("/v1/repair/plan", {
      region: REPAIR_REGION,
      crews: Math.min(bCrews.max, Math.max(bCrews.min, Number(SCEN_STATE.repairCrews || 1))),
      budget_eur: budgetEur !== null && Number.isFinite(budgetEur) ? budgetEur : null,
      hospitals_first: Boolean(SCEN_STATE.repairHospFirst),
      weight_b: Number(WEIGHTS.b),
      weight_c: Number(WEIGHTS.c),
      weight_a: Number(WEIGHTS.a),
    });
    if (mySeq !== repairPlanSeq) return;
    SCEN_STATE.repairPlan = res;
    SCEN_STATE.repairPlanAt = new Date().toISOString();
    paintRepair(false);
  } catch (err) {
    if (mySeq === repairPlanSeq) SCEN_STATE.repairPlanError = err.message;
  } finally {
    if (mySeq === repairPlanSeq) {
      SCEN_STATE.repairPlanLoading = false;
      renderRepairTab();
    }
  }
}

async function loadRepair(force = false) {
  const mySeq = ++repairReqSeq;
  scenReqSeq++;
  repairLoading = true; repairError = null; renderRepairTab();
  try {
    if (!force && REPAIR_CACHE) {
      REPAIR = REPAIR_CACHE;
    } else {
      REPAIR_CACHE = await getJson(`/v1/priority?region=${REPAIR_REGION}`);
      REPAIR = REPAIR_CACHE;
      WEIGHTS = serverWeights();
    }
    repairAt = new Date().toISOString();
    if (mySeq !== repairReqSeq) return;
    ACTIVE_MODE = "repair";
    ACTIVE_REGION = REPAIR_REGION;
    SCEN_STATE.cost = null; SCEN_STATE.costRequest = null; SCEN_STATE.uploadRequest = null; SCEN_STATE.brief = null;
    map.closePopup();
    if (networkLayer) { networkLayer.remove(); networkLayer = null; }
    if (settlementLayer) { settlementLayer.remove(); settlementLayer = null; }
    if (scenarioLayer) { scenarioLayer.remove(); scenarioLayer = null; }
    if (s1VisualLayer) { s1VisualLayer.remove(); s1VisualLayer = null; }
    paintRepair(true);
    updateMapBanner();
    updateLegend();
    syncMapHud();
    renderSituation();
    renderAnalystTab();
    fetchRepairPlan();
  } catch (err) {
    if (mySeq === repairReqSeq) repairError = err.message;
  } finally {
    if (mySeq === repairReqSeq) { repairLoading = false; renderRepairTab(); }
  }
}

function fitRepairBounds(topOnly = true) {
  if (!REPAIR || !REPAIR.units.length) return;
  const { rows } = computeWeightedSequence();
  const topIds = new Set(rows.slice(0, 25).map((r) => r.unit));
  const pool = topOnly ? REPAIR.units.filter((u) => topIds.has(u.id)) : REPAIR.units;
  const chosen = pool.length ? pool : REPAIR.units;
  const fg = L.latLngBounds(chosen[0].shape);
  chosen.forEach((u) => u.shape && u.shape.forEach((pt) => fg.extend(pt)));
  if (fg.isValid()) map.fitBounds(fg.pad(0.15));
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

  L.geoJSON(hz.geometry, {
    interactive: false,
    style: (f) => ({ color: DEPTH_COLORS[f.properties.depth_class] || C["accent-bright"], weight: 0, fillColor: DEPTH_COLORS[f.properties.depth_class] || C["accent-bright"], fillOpacity: 0.32 }),
  }).addTo(repairLayer);

  const hasPlan = Boolean(SCEN_STATE.repairPlan?.sequence);
  REPAIR.units.forEach((u) => {
    const st = stepByUnit[u.id];
    const funded = !hasPlan || st != null;
    const rankNum = st ?? u.greedy_step;
    const col = funded ? stepColor(rankNum) : C.off;
    L.polyline(u.shape, { interactive: false, color: C.bg, weight: 8, opacity: funded ? 0.65 : 0.25 }).addTo(repairLayer);
    L.polyline(u.shape, { color: col, weight: funded ? 5 : 3, opacity: funded ? 0.95 : 0.45 })
      .bindTooltip(
        `<b>${funded ? `#${rankNum}` : tr("Отложен", "Deferred")} ${esc(u.name)}</b><br>${fmt(u.cost_eur)} € · ${u.time_days} ${tr("д", "d")} · B ${(u.share_b * 100).toFixed(0)}% / C ${(u.share_c * 100).toFixed(0)}% / A ${(u.share_a * 100).toFixed(0)}%`,
        { sticky: false }
      )
      .on("mouseover", function () { this.setStyle({ weight: 8, opacity: 1 }); this.bringToFront(); })
      .on("mouseout", function () { this.setStyle({ weight: 5, opacity: 0.95 }); })
      .on("click", () => openRepairUnit(u.id))
      .addTo(repairLayer);
  });
  REPAIR.nach_top_segments.forEach((s) => L.polyline(s.shape, { color: C.nach, weight: 3.5, dashArray: "4 5" })
    .bindTooltip(`NACH ${s.nach} · ${esc(s.road)}`, { sticky: false }).addTo(nachLayer));

  if (fit) fitRepairBounds(true);
}

function openRepairUnit(id) {
  const u = REPAIR.units.find((x) => x.id === id), s = u.sensitivity;
  const html = `<b>#${u.greedy_step} ${esc(u.name)}</b><br>
    <span class="muted">${esc(u.id)}, ${fmt(u.length_m)} ${tr("м затворени", "m closed")}</span><br>
    B ${(u.share_b * 100).toFixed(1)}%, C ${(u.share_c * 100).toFixed(1)}%, A ${(u.share_a * 100).toFixed(1)}%<br>
    ${fmt(u.cost_eur)} €, ${u.time_days} ${tr("д", "d")} (${tr("ранг Монте Карло P10–P90", "Monte Carlo rank P10–P90")}: ${s.rank_p10}–${s.rank_p90})`;
  L.popup({ maxWidth: 340 }).setLatLng([u.lat, u.lon]).setContent(html).openOn(map);
}
function repairFocus(id) {
  const u = REPAIR.units.find((x) => x.id === id);
  map.fitBounds(L.polyline(u.shape).getBounds().pad(1.5), { maxZoom: 15 });
  openRepairUnit(id);
}

function repairCurveSvg(curve) {
  const w = 300, h = 50, maxDay = curve[curve.length - 1].day || 1;
  const pts = curve.map((c) => `${(c.day / maxDay * w).toFixed(1)},${(h - c.harm * (h - 4) - 2).toFixed(1)}`).join(" ");
  return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" role="img" aria-label="${tr("Оставаща вреда", "Remaining harm")}"><polyline points="${pts}" fill="none" stroke="${C.hospital}" stroke-width="1.5"/></svg>
    <div class="muted">${tr("Оставаща вреда за", "Remaining harm over")} ${fmt(maxDay)} ${tr("дни", "days")}</div>`;
}

function repairNoticeHtml() {
  return `<div class="callout">
    <b>${tr("Наводнен участък ≠ автоматично затворен път", "Flooded section ≠ automatically closed road")}</b>:
    ${tr("обхватът е моделиран (RP100), проходимостта е допускане до потвърждение от терен/АПИ.", "extent is modelled (RP100); passability remains an assumption until verified on site or by Road Agency.")}
  </div>`;
}

function renderRepairRows() {
  const wrap = $("#repairRowsWrap");
  if (!wrap || !REPAIR) return;
  const { rows: allWeighted } = computeWeightedSequence();
  const q = SCEN_STATE.repairSearch.trim().toLowerCase();
  const filtered = allWeighted.filter((r) => {
    if (SCEN_STATE.repairOnlyHosp && !r.hosp_cut) return false;
    if (q && !`${r.name} ${r.unit} ${r.step}`.toLowerCase().includes(q)) return false;
    return true;
  });
  const rows = repairAll ? filtered : filtered.slice(0, 15);
  const pt = SCEN_STATE.repairPlan?.totals;
  const deferNote = pt && pt.deferred_count > 0
    ? `<div class="callout warn my-4-8">${tr("Извън бюджета (отложени):", "Deferred beyond budget:")} <b>${fmt(pt.deferred_count)}</b> (${fmt(pt.deferred_cost_eur)} €)</div>`
    : "";
  const stepDotCls = (n) => (n <= 10 ? "dot-confirmed" : n <= 30 ? "dot-reported" : "dot-suspected");
  const stepTier = (n) => (n <= 10 ? "P1" : n <= 30 ? "P2" : "P3");
  wrap.innerHTML = filtered.length ? `
    ${deferNote}
    <div class="table-wrap">
      <table class="sheet-table"><tr><th>#</th><th>${tr("Участък", "Section")}</th><th class="num">${tr("Ремонт €", "Cost €")}</th><th class="num">${tr("Дни", "Days")}</th></tr>
        ${rows.map((r) => {
          const deltaStr = r.rank_delta > 0 ? ` <span class="txt-ok">+${r.rank_delta}</span>` : r.rank_delta < 0 ? ` <span class="txt-reported">${r.rank_delta}</span>` : "";
          const hospBadge = r.hosp_cut ? ` <span class="badge-hosp">${tr("Болница", "Hospital")}</span>` : "";
          const crewBadge = r.crew ? ` <span class="label">${tr("Е", "C")}${Number(r.crew)}</span>` : "";
          const sensLine = r.sens ? `<div class="sub-range">P10–90: ${r.sens.rank_p10}–${r.sens.rank_p90}</div>` : "";
          return `<tr class="opt-row" data-action="repair" data-id="${esc(r.unit)}" tabindex="0"><td><span class="dot ${stepDotCls(r.step)}" aria-hidden="true"></span><span class="tier-tag">${stepTier(r.step)}</span><b>${r.step}</b>${deltaStr}${sensLine}</td><td>${esc(r.name)}${hospBadge}${crewBadge}</td>
          <td class="num">${fmt(r.cost_eur)}</td><td class="num">${r.start_day}–${r.end_day}</td></tr>`;
        }).join("")}</table>
    </div>
    ${filtered.length > 15 ? `<div class="ops mt-8"><button id="repairMore" class="ghost">${repairAll ? tr("Топ 15", "Top 15") : `${tr("Всички", "All")} ${filtered.length}`}</button></div>` : ""}`
    : `${deferNote}<p class="muted">${tr("Няма съвпадащи участъци.", "No matching sections.")}</p>`;
  $("#repairMore")?.addEventListener("click", () => { repairAll = !repairAll; renderRepairRows(); });
}

function renderRepairTab() {
  const box = $("#repair");
  if (!box) return;
  const prevScroll = box.scrollTop;
  if (!REPAIR) {
    box.innerHTML = `
      ${repairNoticeHtml()}
      ${repairError ? staleBannerHtml(repairAt, repairError, "retryRepair") : `
      <div class="card">
        <div class="ops"><button id="repairLoad" class="primary-btn" ${repairLoading ? "disabled" : ""}>${repairLoading ? tr("Зареждане…", "Loading…") : tr("Зареди сценарий Габрово (NACH)", "Load Gabrovo scenario (NACH)")}</button></div>
      </div>`}`;
    box.scrollTop = prevScroll;
    $("#repairLoad")?.addEventListener("click", () => loadRepair(false));
    return;
  }
  const { wNorm } = computeWeightedSequence();
  const t = REPAIR.totals;
  const pt = SCEN_STATE.repairPlan?.totals;
  const bBud = boundOf("budget_eur", 0, 500000000);
  const shown = nachLayer && map.hasLayer(nachLayer);
  const wPreset = SCEN_STATE.repairHospFirst ? "hosp"
    : (Math.abs(wNorm.b - 0.4) < 0.03 && Math.abs(wNorm.c - 0.4) < 0.03) ? "bal"
    : (wNorm.a >= 0.45 ? "nach" : "");
  const dec1 = (v) => esc(Number(v).toLocaleString(locale(), { maximumFractionDigits: 1 }));
  const bruneauHtml = pt && pt.integrated_harm_days != null ? `
    <div class="bruneau-row">
      <span><b>${tr("Бруно", "Bruneau")} ∫h(t)dt:</b> <b>${dec1(pt.integrated_harm_days)}</b> ${tr("дни вреда", "harm-days")}</span>
      ${pt.single_crew_integrated_harm_days != null ? `<span>${tr("1 екип база:", "1-crew baseline:")} <b>${dec1(pt.single_crew_integrated_harm_days)}</b> ${tr("дни вреда", "harm-days")}</span>` : ""}
      ${pt.resilience_gain_pct != null ? `<span class="txt-ok">${tr("Спечелена устойчивост:", "Resilience gain:")} <b>${dec1(pt.resilience_gain_pct)}%</b></span>` : ""}
      ${pt.residual_unfunded_harm_share > 0 ? `<span class="txt-warn">${tr("Нефинансиран остатък:", "Residual unfunded:")} <b>${dec1(pt.residual_unfunded_harm_share * 100)}%</b></span>` : ""}
    </div>` : "";
  box.innerHTML = `
    ${repairNoticeHtml()}
    ${repairError ? staleBannerHtml(repairAt, repairError, "retryRepair") : ""}
    <div class="kpis">
      ${pt ? `
        <div class="kpi"><b>${fmt(pt.funded_units)}/${fmt(pt.total_units)}</b><small>${pt.deferred_count > 0 ? tr("в бюджета", "funded") : `${t.closed_km} ${tr("км", "km")}`}</small></div>
        <div class="kpi"><b>${(pt.total_funded_cost_eur / 1e6).toFixed(1)} M €</b><small>${tr(`за ${pt.finish_day}д (${SCEN_STATE.repairCrews}×)`, `in ${pt.finish_day}d (${SCEN_STATE.repairCrews}×)`)}</small></div>
        <div class="kpi"><b>${pt.days_to_restore_all_hospitals == null ? `${pt.hospital_share_restored_pct}%` : `${pt.days_to_restore_all_hospitals} ${tr("д", "d")}`}</b><small>${pt.days_to_restore_all_hospitals == null ? tr("болничен дял", "hospital share") : tr("до болници", "all hospitals")}</small></div>
      ` : `
        <div class="kpi"><b>${fmt(t.repair_sections)}</b><small>${t.closed_km} ${tr("км", "km")}</small></div>
        <div class="kpi"><b>${(t.cost_eur / 1e6).toFixed(1)} M €</b><small>${tr("ремонт", "cost")}</small></div>
        <div class="kpi"><b>${fmt(t.people_without_life_critical_access_at_start)}</b><small>${tr("без болница", "cut off")}</small></div>
      `}
    </div>
    ${bruneauHtml}
    <div class="presets" aria-label="${tr("Приоритетни профили", "Priority profiles")}">
      <button type="button" class="chip ${wPreset === "bal" ? "active" : ""}" id="wPreBal">${tr("Баланс 40/40/20", "Balanced 40/40/20")}</button>
      <button type="button" class="chip ${wPreset === "hosp" ? "active" : ""}" id="wPreHosp">${tr("Болници първо", "Hospitals first")}</button>
      <button type="button" class="chip ${wPreset === "nach" ? "active" : ""}" id="wPreNach">${tr("Свързаност NACH", "NACH connectivity")}</button>
    </div>
    <div class="form-row my-4">
      <label>${tr("Екипи", "Crews")}
        <select id="repairCrews">
          ${[1, 2, 3, 4, 5].map((n) => `<option value="${n}" ${Number(SCEN_STATE.repairCrews) === n ? "selected" : ""}>${n}</option>`).join("")}
        </select>
      </label>
      <label>${tr("Бюджет (M €)", "Budget (M €)")}
        <input type="number" id="repairBudgetM" min="${Math.round(bBud.min / 1e6)}" max="${Math.round(bBud.max / 1e6)}" step="0.5" value="${esc(SCEN_STATE.repairBudgetM)}" placeholder="∞" class="w-md">
      </label>
      ${pt ? `<span class="muted fs-115">${tr("Финиш:", "Finish:")} <b>${pt.finish_day} ${tr("д", "d")}</b> (${pt.speedup_vs_single_crew}×)</span>` : ""}
    </div>
    <div class="search-row">
      <input type="search" id="repairSearch" value="${esc(SCEN_STATE.repairSearch)}" placeholder="${tr("Търси път или №…", "Filter road or rank…")}" aria-label="${tr("Филтър по участък", "Filter sections")}">
      <label class="chk-label"><input type="checkbox" id="repairOnlyHosp" ${SCEN_STATE.repairOnlyHosp ? "checked" : ""}> ${tr("Болнични", "Hospitals")}</label>
      <label class="chk-label"><input type="checkbox" id="repairHospFirst" ${SCEN_STATE.repairHospFirst ? "checked" : ""}> ${tr("Първо болници", "Hosp. first")}</label>
      <label class="chk-label"><input type="checkbox" id="repairNach" ${shown ? "checked" : ""}> ${tr("Топ NACH", "NACH top")}</label>
    </div>
    <div class="provenance-row my-4-8">
      <span><span class="dot dot-confirmed" aria-hidden="true"></span>P1 #1–10</span>
      <span><span class="dot dot-reported" aria-hidden="true"></span>P2 #11–30</span>
      <span><span class="dot dot-suspected" aria-hidden="true"></span>P3 #31+</span>
      <button type="button" class="link-btn" data-action="fitall">${tr(`Покажи всички ${fmt(REPAIR.units.length)}`, `Fit all ${fmt(REPAIR.units.length)}`)}</button>
      <button type="button" class="link-btn" data-action="repairCsv">${tr("Експорт CSV", "Export CSV")}</button>
      <button type="button" class="link-btn" data-action="copyLink">${tr("Копирай линк", "Copy link")}</button>
      <button type="button" class="link-btn" id="repairReload">${tr("Презареди", "Reload")}</button>
    </div>
    ${SCEN_STATE.repairPlanError ? staleBannerHtml(SCEN_STATE.repairPlan ? SCEN_STATE.repairPlanAt : null, SCEN_STATE.repairPlanError, "retryRepairPlan") : ""}
    <div id="repairRowsWrap"></div>
    <details class="drawer" id="repairWeightsDrawer" ${REPAIR_WEIGHTS_OPEN ? "open" : ""}>
      <summary>${tr("Тегла (w1, w2, w3), крива и формула P_s", "Custom weights (w1, w2, w3), curve & P_s formula")} <span>▾</span></summary>
      <div class="weight-sliders">
        <div class="w-row"><label for="wSliderB">w1 B (${tr("Обходи", "Detour")})</label><input id="wSliderB" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.b}"><span class="w-val" id="wValB">${(wNorm.b * 100).toFixed(0)}%</span></div>
        <div class="w-row"><label for="wSliderC">w2 C (${tr("Болница", "Hospital")})</label><input id="wSliderC" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.c}"><span class="w-val" id="wValC">${(wNorm.c * 100).toFixed(0)}%</span></div>
        <div class="w-row"><label for="wSliderA">w3 A (NACH)</label><input id="wSliderA" type="range" min="0" max="1" step="0.05" value="${WEIGHTS.a}"><span class="w-val" id="wValA">${(wNorm.a * 100).toFixed(0)}%</span></div>
      </div>
      <div class="mt-8">${repairCurveSvg(SCEN_STATE.repairPlan?.harm_curve || REPAIR.curve)}</div>
      <p class="muted fs-115 mt-8">P_s = (w1·ΔL_s + w2·ΔA_s + w3·NACH_s) / (C_s·T_s)</p>
    </details>`;
  box.scrollTop = prevScroll;
  renderRepairRows();

  const applyProfile = (w, hospFirst) => {
    WEIGHTS = w;
    SCEN_STATE.repairHospFirst = hospFirst;
    paintRepair();
    renderRepairTab();
    fetchRepairPlan();
  };
  $("#wPreBal")?.addEventListener("click", () => applyProfile(serverWeights(), false));
  $("#wPreHosp")?.addEventListener("click", () => applyProfile(serverWeights(), true));
  $("#wPreNach")?.addEventListener("click", () => applyProfile({ b: 0.25, c: 0.25, a: 0.5 }, false));
  $("#repairWeightsDrawer")?.addEventListener("toggle", (e) => { REPAIR_WEIGHTS_OPEN = e.target.open; });

  const previewWeights = () => {
    const b = Number($("#wSliderB")?.value ?? 0.4), c = Number($("#wSliderC")?.value ?? 0.4), a = Number($("#wSliderA")?.value ?? 0.2);
    const s = (b + c + a) || 1;
    WEIGHTS = { b, c, a };
    if ($("#wValB")) $("#wValB").textContent = `${((b / s) * 100).toFixed(0)}%`;
    if ($("#wValC")) $("#wValC").textContent = `${((c / s) * 100).toFixed(0)}%`;
    if ($("#wValA")) $("#wValA").textContent = `${((a / s) * 100).toFixed(0)}%`;
  };
  const onWeightChange = () => { previewWeights(); paintRepair(); renderRepairTab(); fetchRepairPlan(); };
  ["#wSliderB", "#wSliderC", "#wSliderA"].forEach((sel) => {
    $(sel)?.addEventListener("input", previewWeights);
    $(sel)?.addEventListener("change", onWeightChange);
  });
  $("#repairCrews")?.addEventListener("change", (e) => {
    const bCrews = boundOf("crews", 1, 10);
    SCEN_STATE.repairCrews = Math.min(bCrews.max, Math.max(bCrews.min, Number(e.target.value || 1)));
    fetchRepairPlan();
  });
  $("#repairBudgetM")?.addEventListener("change", (e) => {
    const raw = String(e.target.value ?? "").trim();
    if (raw === "") {
      SCEN_STATE.repairBudgetM = "";
    } else {
      const bBud = boundOf("budget_eur", 0, 500000000);
      const val = Number(raw);
      SCEN_STATE.repairBudgetM = Number.isFinite(val) ? String(Math.min(bBud.max / 1e6, Math.max(bBud.min / 1e6, val))) : "";
      e.target.value = SCEN_STATE.repairBudgetM;
    }
    fetchRepairPlan();
  });
  $("#repairSearch")?.addEventListener("input", (e) => { SCEN_STATE.repairSearch = e.target.value; renderRepairRows(); });
  $("#repairOnlyHosp")?.addEventListener("change", (e) => { SCEN_STATE.repairOnlyHosp = e.target.checked; renderRepairRows(); });
  $("#repairHospFirst")?.addEventListener("change", (e) => { SCEN_STATE.repairHospFirst = e.target.checked; paintRepair(); renderRepairTab(); fetchRepairPlan(); });
  $("#repairReload")?.addEventListener("click", () => { SCEN_STATE.repairPlan = null; loadRepair(true); });
  $("#repairNach")?.addEventListener("change", (e) => { e.target.checked ? nachLayer.addTo(map) : nachLayer.remove(); });
}

applyUrlState();
syncStaticChrome();
renderSituation();
renderRepairTab();
renderFeeds();
renderAnalystTab();
fetchAssumptionsBounds();
fetchS1Phases();
fetchS1Compare();
fetchReadyStatus();
connect();
if (START_TAB === "repair") {
  activateTab("repair");
  loadNetwork("burgas_south", false).catch((err) => { SCEN_STATE.error = err.message; });
} else {
  loadNetwork("burgas_south", true).then(() => {
    render();
    if (START_MODE === "s1" || START_MODE === "s2") selectMode(START_MODE);
  }).catch((err) => {
    SCEN_STATE.error = err.message;
    $("#situation").innerHTML = scenarioBarHtml() + staleBannerHtml(null, `${tr("Пътната мрежа не се зареди", "Road network failed to load")}: ${err.message}`, "retryNetwork");
    bindScenarioControls();
    renderAnalystTab();
  });
}
