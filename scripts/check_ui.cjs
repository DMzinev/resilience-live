// Exercise the real render functions against the running demo, without browser packages.
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");
const assert = require("node:assert/strict");

async function main() {
  const base = process.argv[2] || "http://127.0.0.1:8766";
  async function post(url, body) {
    const r = await fetch(base + url, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      signal: AbortSignal.timeout(120000),
    });
    assert.equal(r.status, 200, await r.clone().text());
    return r.json();
  }
  const comparison = await post("/v1/costs/compare", {});
  const unknownComparison = await post("/v1/costs/compare", { journeys_a: null });
  const unpricedComparison = await post("/v1/costs/compare", { daily_isolation_eur_per_person: null, mc_draws: 0 });
  const reversingComparison = await post("/v1/costs/compare", { daily_isolation_eur_per_person: 10, mc_draws: 0 });
  const splitComparison = await post("/v1/costs/compare", { daily_isolation_eur_per_person: 9, journeys_a: 2500, mc_draws: 60 });
  const dynComparison = await post("/v1/costs/compare", { region: "burgas_south", crossing_a: "X027", crossing_b: "X045", mc_draws: 0 });
  const editedComparison = await post("/v1/costs/compare", {
    repair_days_a: 4, repair_days_b: 7, bypass_days_b: 2, bypass_setup_eur: 45000,
    stock_depletion_threshold_days: 3, stock_depletion_multiplier: 2, mc_draws: 0,
  });
  const phasesResp = await fetch(base + "/v1/scenarios/s1/phases", { signal: AbortSignal.timeout(15000) });
  assert.equal(phasesResp.status, 200, "Failed to fetch /v1/scenarios/s1/phases");
  const s1Phases = await phasesResp.json();
  const cost = await post("/v1/costs/scenario", {
    region: "emsr738", event_id: "EMSR738", traffic_mode: "road_class_default", include_brief: true,
  });
  const unknownTrafficCost = await post("/v1/costs/scenario", {
    region: "burgas_south_rezovo", crossings: ["X027"], hours: 24, journeys: null, traffic_mode: "user", include_brief: true,
  });
  const reconciledCost = await post("/v1/costs/scenario", {
    region: "burgas_south_rezovo", crossings: ["X027", "X045"], hours: 24,
    crossing_traffic: { X027: 2500, X045: 1000 }, occupancy: 1.5, draws: 0,
  });
  const noPathCost = await post("/v1/costs/scenario", {
    region: "burgas_south", crossings: ["X024"], hours: 24,
    crossing_traffic: { X024: 0 }, draws: 0,
  });
  const unsupportedCost = await post("/v1/costs/scenario", {
    region: "burgas_south", crossings: ["X024"], hours: 24,
    crossing_traffic: { X024: 2500 }, value_of_time: 12.5, draws: 10,
  });
  const partialCost = await post("/v1/costs/scenario", {
    region: "burgas_south", crossings: ["X027", "X045"], hours: 24,
    crossing_traffic: { X027: 2500 }, value_of_time: 12.5, draws: 10,
  });
  const liveCal = await post("/v1/calibrate/traffic", {
    region: "burgas_south", crossing_traffic: { X027: 2500, X045: 1000 },
  });
  const source = fs.readFileSync(path.join(__dirname, "..", "app", "static", "app.js"), "utf8");
  function section(start, end) {
    const i = source.indexOf(start), j = source.indexOf(end, i + start.length);
    assert(i >= 0 && j > i, `Renderer boundaries missing: ${start}`);
    return source.slice(i, j);
  }
  const sourcesEl = { innerHTML: "" };
  const incidentsEl = { innerHTML: "" };
  const logEl = { innerHTML: "" };
  const nIncEl = { textContent: "" };
  const panelEls = { "#sources": sourcesEl, "#incidents": incidentsEl, "#log": logEl, "#nInc": nIncEl };
  const popupEl = { innerHTML: "", textContent: "", dataset: { wi: "X027" } };
  const context = {
    LANG: "en", ACTIVE_MODE: "s2", SELECTED_OPT: 1, ADV_DRAWER_OPEN: false, SETTLE_DRAWER_OPEN: false, DETAIL_DRAWER_OPEN: false, PROOF_DRAWER_OPEN: false, WHY_KEY: null,
    SCEN_STATE: { loading: false, error: null, compare: comparison, compareError: null, compareAt: "2026-11-22T09:00:00Z", costAt: "2026-11-22T09:00:00Z" },
    S1_PRESETS: {},
    S1_SETTLEMENTS: [],
    S1_PHASES: s1Phases,
    S1_PHASES_ERROR: null,
    SNAP: {
      version: 1,
      database: { kind: "sqlite+aiosqlite", ok: true },
      sources: [
        { source: "GloFAS", status: "stale", last_ok: "2026-11-22T08:00:00Z", signals: 0, matched: 0, warnings: [] },
        { source: "Road agency (DATEX II)", status: "error", last_ok: null, signals: 0, matched: 0, last_error: "ConnectTimeout" },
        { source: "Meteoalarm", status: "ok", last_ok: "2026-11-22T09:00:00Z", signals: 0, matched: 0 },
        { source: "Copernicus EMS", status: "degraded", last_ok: "2026-11-22T09:00:00Z", signals: 0, matched: 0, warnings: ["partial"] },
        { source: "Flood extent (GFM / CEMS)", status: "not_configured", last_ok: null, signals: 0, matched: 0, last_error: "Not configured" },
      ],
      incidents: [{
        id: "inc-X027", crossing: "X027", name: "Bridge X027", status: "reported", rule: "F3 single observed / official sign of damage",
        opened_at: "2026-11-22T08:30:00Z", failed_at: null,
        evidence: [
          { source: "Road agency (DATEX II)", kind: "hazard_on_road", confidence: "official", note: "landslide record", observed_at: "2026-11-22T08:30:00Z", valid_until: "2026-11-23T08:30:00Z", ref: "https://example.org/datex", trigger: "landslide", stale: true },
          { source: "Operator", kind: "report", confidence: "operator", note: "field report", observed_at: "2026-11-22T08:40:00Z" },
        ],
      }],
      recent_closed: [{
        id: "inc-X045", crossing: "X045", name: "Bridge X045", status: "cleared", rule: "F5 no active evidence",
        opened_at: "2026-11-20T08:00:00Z", failed_at: null, closed_at: "2026-11-21T08:00:00Z",
        evidence: [{ source: "GloFAS", kind: "exposure", confidence: "modelled", note: "forecast exceedance", observed_at: "2026-11-20T08:00:00Z" }],
      }],
      events: [{ at: "2026-11-22T08:30:00Z", note: "Bridge X027", from_status: "normal", to_status: "reported", by: "automatic" }],
    },
    $: sel => panelEls[sel] || null,
    opsButtons: () => "",
    document: { querySelectorAll: () => [popupEl] },
    postJson: async (url, payload) => {
      if (url !== "/v1/review/package") return context.popupCost;
      context.postedReview = payload;
      return context.reviewPkg;
    },
    setTimeout: () => 0,
    REPAIR: { units: [{ id: "U1", name: "Road <b>", greedy_step: 1, length_m: 1200, share_b: 0.5, share_c: 0.3, share_a: 0.2, cost_eur: 250000, time_days: 4, lat: 42, lon: 27, sensitivity: { rank_p10: 1, rank_p90: 3 } }] },
    L: { popup: () => ({ setLatLng: () => ({ setContent: html => { context.repairPopupHtml = html; return { openOn: () => {} }; } }) }) },
    map: {},
    downloadTextFile: (filename, _mimeType, text) => { context.downloadedCsv = text; context.downloadedName = filename; },
    ACTIVE_REGION: "burgas_south", scenarioLayer: null,
    panelFeedShell: html => html,
    C: { ok: "#27b660", hospital: "#3872c8", reported: "#e5711c", confirmed: "#d43333", muted: "#8aa0b6", line: "#26364a" },
    safeUrl: v => (/^https?:\/\//i.test(String(v ?? "").trim()) ? String(v).trim() : ""),
    fmt: n => n == null ? "–" : Math.round(n).toLocaleString(context.LANG === "bg" ? "bg-BG" : "en-GB"),
    esc: s => String(s ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;"),
    tr: (bg, en) => context.LANG === "bg" ? bg : en,
    locale: () => (context.LANG === "bg" ? "bg-BG" : "en-GB"),
    local: iso => (iso ? new Date(iso).toISOString().slice(0, 16) : "–"),
    ago: iso => (iso ? "5m ago" : "never"),
  };
  context.fmtEur = n => n == null ? context.tr("Неизвестно", "Unknown") : `${context.fmt(n)} €`;
  context.fmtShortEur = n => {
    if (n == null) return "?";
    const a = Math.abs(n);
    if (a >= 1e6) return `${(n / 1e6).toFixed(2)}M €`;
    if (a >= 1e3) return `${Math.round(n / 1e3)}k €`;
    return `${context.fmt(n)} €`;
  };
  vm.createContext(context);
  vm.runInContext(
    section("const statusLabel =", "// Colours come from") +
    section("const trList =", "let NET =") +
    section("function activeS1Preset()", "// Coordinates fallback") +
    section("function computeS1Economics()", "const map =") +
    section("async function downloadReviewPackage(", "// ---------------------------------------------------------------- Spreadsheet Summary") +
    section("function downloadComparisonCsv()", "function downloadRepairPlanCsv()") +
    section("function staleBannerHtml(", "function slide4SpreadsheetHtml()") +
    section("function slide4SpreadsheetHtml()", "function focusSlide4Option(") +
    section("function s1HistoryHtml()", "function scenarioBarHtml()") +
    section("const whatIfBox =", "async function showCap(") +
    section("function methodologyDossierHtml()", "function whyCardHtml(") +
    section("function whyCardHtml(", "function costCardsHtml(") +
    section("function costCardsHtml(", "// ---------------------------------------------------------------- panels") +
    section("function renderSources()", "function renderLog()") +
    section("const evHtml =", "function panelFeedShell(") +
    section("function renderIncidents()", "function renderSources()") +
    section("function renderLog()", "function dynCompareHtml()") +
    section("function dynCompareHtml()", "async function runDynCompare(") +
    section("function openRepairUnit(", "function repairFocus("),
    context,
  );
  for (const language of ["en", "bg"]) {
    context.LANG = language;
    context.ACTIVE_MODE = "s2";
    context.SCEN_STATE.compare = comparison;
    context.SCEN_STATE.compareError = null;
    context.SCEN_STATE.error = null;
    const cards = context.costCardsHtml(cost, cost.brief, false);
    assert(cards.includes("552") && cards.includes("C3"), `${language}: missing S2 cards`);
    assert(cost.brief.narrative_bg && cost.data_gaps_bg.length === cost.data_gaps.length, "missing Bulgarian briefing fields");
    assert(cards.includes(context.esc(language === "en" ? cost.brief.narrative : cost.brief.narrative_bg)), `${language}: missing localized briefing narrative`);
    for (const a of cost.brief.priority_actions) assert(cards.includes(context.esc(language === "en" ? a.action : a.action_bg)), `${language}: missing localized priority action`);
    for (const g of (language === "en" ? cost.data_gaps : cost.data_gaps_bg)) assert(cards.includes(context.esc(g)), `${language}: missing localized data gap`);
    assert(!cards.includes('data-kind="scenario"'), `${language}: scenario review button shown without a stored request`);
    context.SCEN_STATE.cost = cost;
    context.SCEN_STATE.costRequest = { region: "emsr738", event_id: "EMSR738", hours: null, traffic_mode: "road_class_default", seasonal_multiplier: 1 };
    const reviewCards = context.costCardsHtml(cost, cost.brief, false);
    assert(reviewCards.includes('data-action="reviewPackage" data-kind="scenario"') && reviewCards.includes(language === "en" ? ">Review package</button>" : ">Пакет за проверка</button>"), `${language}: missing scenario review package button`);
    assert(reviewCards.includes('data-action="closureReports"') && reviewCards.includes('data-crossing="X059"') && !cards.includes('data-action="closureReports"'), `${language}: operator report form must show only for the stored run`);
    assert(!context.costCardsHtml(structuredClone(cost), cost.brief, false).includes('data-kind="scenario"'), `${language}: scenario review button shown for a result that is not the stored run`);
    context.reviewPkg = { schema: "resilience-live/review-package@1", run_id: "99ff00aa11bb22cc", request: context.SCEN_STATE.costRequest };
    const scenBtn = { textContent: "Review package", disabled: false, title: "" };
    await context.downloadReviewPackage(scenBtn, "scenario");
    assert(context.postedReview.kind === "scenario" && context.postedReview.request === context.SCEN_STATE.costRequest, `${language}: scenario review package must post the displayed scenario request`);
    assert(context.downloadedName === "resilience-review-99ff00aa11bb.json", `${language}: wrong scenario review package name ${context.downloadedName}`);
    context.SCEN_STATE.costRequest = undefined;
    context.SCEN_STATE.uploadRequest = { geojson: {}, region: "burgas_south", event_id: "sample" };
    const uploadCards = context.costCardsHtml(cost, cost.brief, false);
    assert(uploadCards.includes('data-action="closureReports"') && !uploadCards.includes('data-action="reviewPackage"'), `${language}: upload run must allow closure reports without unsupported review package`);
    assert(uploadCards.includes("motorway: 8000") && !uploadCards.includes('{"motorway":8000'), `${language}: object assumptions must format with spaces for wrapping`);
    context.SCEN_STATE.cost = undefined;
    context.SCEN_STATE.uploadRequest = undefined;
    if (language === "bg") {
      assert(!cards.includes(context.esc(cost.brief.narrative)) && !cards.includes(">low<") && !cards.includes(">medium<"), "bg: English briefing leaked");
    }
    const unavailableRoute = structuredClone(cost);
    unavailableRoute.map_overlay.interim_route = null;
    unavailableRoute.map_overlay.interim_route_note = "4x4 alternative not evaluated <script>";
    const routeCards = context.costCardsHtml(unavailableRoute, null, false);
    assert(routeCards.includes(language === "en" ? "4x4 alternative not evaluated &lt;script&gt;" : "Алтернативата 4x4 не е оценена"), `${language}: missing unavailable route warning`);
    assert(cards.includes(language === "en" ? "people × hours" : "души × часове"), "Missing C3 units");
    assert(cards.includes(language === "en" ? "Method range:" : "Разлика между методите:"), "Missing method range");
    const reconciliationCards = context.costCardsHtml(reconciledCost, null, false);
    assert(reconciliationCards.includes(language === "en" ? "Traffic reconciliation by crossing" : "Съпоставка на трафика по участъци"), `${language}: missing traffic reconciliation`);
    assert(reconciliationCards.includes(language === "en" ? "not calibrated to each crossing" : "не е калибрирана по всеки участък"), `${language}: missing mismatch warning`);
    for (const [cid, row] of Object.entries(reconciledCost.components.C1_detour_delay.od.crossing_traffic_residuals)) {
      assert(reconciliationCards.includes(cid), `${language}: missing crossing ${cid}`);
      for (const value of [row.entered, row.assigned, row.residual]) {
        assert(reconciliationCards.includes(value.toLocaleString(language === "bg" ? "bg-BG" : "en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 1 })), `${language}: missing per-crossing count ${value}`);
      }
    }
    const noPathCards = context.costCardsHtml(noPathCost, null, false);
    assert(noPathCards.includes(language === "en" ? "no baseline OD path" : "няма базов OD маршрут"), `${language}: missing no-path warning`);
    const unsupportedCards = context.costCardsHtml(unsupportedCost, null, false);
    assert(unsupportedCards.includes(language === "en" ? "Unknown" : "Неизвестно"), `${language}: missing unknown result for unsupported traffic`);
    assert(unsupportedCards.includes(language === "en" ? "no baseline OD path" : "няма базов OD маршрут"), `${language}: missing unsupported path explanation`);
    const partialCards = context.costCardsHtml(partialCost, null, false);
    assert(partialCards.includes(language === "en" ? "Partial estimate:" : "Частична оценка:"), `${language}: missing partial traffic warning`);
    const partialTiers = structuredClone(cost);
    partialTiers.components.C2_access_loss.label = "Partial (modelled)";
    assert(context.whyCardHtml("c2", partialTiers, null).includes(language === "en" ? "weighted (partial)" : "тегловно (частично)"), `${language}: missing partial weighted access label`);
    partialTiers.components.C2_access_loss.life_critical_partial = true;
    partialTiers.components.C2_access_loss.sensitivity_partial = true;
    partialTiers.components.C2_access_loss.tiers.life_critical.unknown_access_population_settlements = ["Missing"];
    partialTiers.components.C3_isolation.label = "Partial (modelled)";
    partialTiers.components.C5_displacement.unknown_population_places = ["Missing"];
    const partialPopulation = context.costCardsHtml(partialTiers, null, false);
    assert(partialPopulation.includes(language === "en" ? "Partial population estimates:" : "Частични оценки на населението:"), `${language}: missing partial population warning`);
    assert(context.whyCardHtml("c5", partialTiers, null).includes(language === "en" ? "not verified displacement" : "не е потвърдено разселване"), `${language}: missing footprint limitation`);
    const crossing = structuredClone(cost);
    for (const t of Object.values(crossing.components.C2_access_loss.tiers)) t.threshold_crossings = [];
    crossing.components.C2_access_loss.tiers.life_critical.threshold_crossings = [
      { name: "Cut <b>", population: null, status: "isolated", before_min: 12, after_min: null, delta_min: null, after_facility: null },
      { name: "Edge village", population: 40, status: "detour", before_min: 29.9, after_min: 30.1, delta_min: 0.2, after_facility: "Other care" },
    ];
    const crossCards = context.costCardsHtml(crossing, null, false);
    const dec = language === "en" ? "." : ",";
    assert(crossCards.includes(language === "en" ? "Settlements crossing an access threshold (2)" : "Селища, преминаващи прага за достъп (2)"), `${language}: missing threshold crossing list`);
    assert(crossCards.includes(`29${dec}9 → 30${dec}1`) && crossCards.includes(`+0${dec}2`) && crossCards.includes("Cut &lt;b&gt;") && !crossCards.includes("Cut <b>"), `${language}: wrong threshold crossing row`);
    assert(crossCards.indexOf("Edge village") < crossCards.indexOf("Cut &lt;b&gt;"), `${language}: smallest threshold change must be listed first`);
    assert(context.whyCardHtml("c2", crossing, null).includes(`Edge village 29${dec}9→30${dec}1`), `${language}: C2 why-card must name the smallest threshold crossing`);
    const covCost = structuredClone(cost);
    covCost.components.C1_detour_delay.c1_method = "od_gravity";
    covCost.components.C1_detour_delay.od = {
      ...(covCost.components.C1_detour_delay.od || {}),
      coverage: {
        node_limit: 50, modelled_places: 50, populated_places: 112, modelled_population: 248872, known_population: 254760,
        population_share: 0.9769, unknown_population_places: 26, place_pairs: 2450, place_pairs_with_baseline_path: 2450,
        excluded_places_unconnected: 0, excluded_population_affected: 275,
        excluded_places_affected: [
          { name: "Hamlet <i>", population: 184, status: "isolated", before_min: 25.8, after_min: null, delta_min: null },
          { name: "Draka", population: 91, status: "detour", before_min: 8.7, after_min: 17.2, delta_min: 8.5 },
        ],
      },
    };
    const covCards = context.costCardsHtml(covCost, null, false);
    assert(covCards.includes(language === "en" ? `OD model coverage: 50 of 112 places, 97${dec}7% of known population · 2 omitted affected` : `Обхват на OD модела: 50 от 112 места, 97${dec}7% от известното население · 2 пропуснати засегнати`), `${language}: missing OD coverage summary`);
    assert(covCards.includes(`8${dec}7 → 17${dec}2`) && covCards.includes(`+8${dec}5`) && covCards.includes("Hamlet &lt;i&gt;") && !covCards.includes("Hamlet <i>"), `${language}: wrong omitted settlement row`);
    assert(covCards.includes(language === "en" ? "26 places without population data are not weighted" : "26 места без данни за население не са претеглени"), `${language}: missing unknown-population note`);
    assert(context.whyCardHtml("c1", covCost, null).includes(language === "en" ? "not in C1: 2 affected omitted settlement(s)" : "извън C1: 2 засегнати пропуснати селища"), `${language}: C1 why-card must name omitted affected settlements`);
    const fullCov = structuredClone(covCost);
    Object.assign(fullCov.components.C1_detour_delay.od.coverage, { populated_places: 35, modelled_places: 35, unknown_population_places: 0, excluded_places_affected: [], excluded_population_affected: 0 });
    const fullCovCards = context.costCardsHtml(fullCov, null, false);
    assert(fullCovCards.includes(language === "en" ? "The OD model covers all 35 populated places" : "OD моделът обхваща всички 35 населени места") && !fullCovCards.includes("omitted affected"), `${language}: complete OD coverage must be stated plainly`);
    assert(cost.closure_evidence && cost.closure_evidence.basis === "hazard_footprint", "S2 response must carry hazard-footprint closure evidence");
    assert(cards.includes(language === "en" ? "Closure evidence: 0 observed · 1 derived · 2 assumed" : "Основание за затварянията: 0 наблюдавани · 1 изведени · 2 допуснати"), `${language}: missing closure evidence summary`);
    assert(cards.includes(language === "en" ? `buffer only (111${dec}2)` : `само в буфера (111${dec}2)`) && cards.includes(language === "en" ? "inside extent (0)" : "в обхвата (0)"), `${language}: closure evidence must split inside-extent from buffer-only crossings`);
    assert(cards.includes(context.esc(language === "en" ? cost.closure_evidence.note : cost.closure_evidence.note_bg)), `${language}: missing localized closure evidence note`);
    const eo = cost.closure_evidence.evidence_only;
    assert(eo && eo.method === "zero_buffer" && eo.buffer_m_removed === 500, "S2 response must carry the zero-buffer evidence-only rerun");
    assert(cards.includes(language === "en" ? `· C2: 68${dec}2% rests on assumed closures` : `· C2: 68${dec}2% почива на допуснати`), `${language}: closure evidence summary must lead with the C2 share resting on assumed closures`);
    assert(cards.includes(language === "en" ? "<th>Evidence only</th>" : "<th>Само по доказателства</th>") && cards.includes(`<td>552</td><td>279</td><td>49${dec}5%</td>`) && cards.includes("<td>3</td><td>0</td><td>100%</td>") && cards.includes(context.esc(language === "en" ? eo.note : eo.note_bg)), `${language}: evidence-only table must show full, evidence-only and assumed-share values`);
    assert(!cards.includes(`<td>${language === "en" ? "C1 detour delay, person-hours" : "C1 закъснение от обиколка, човекочасове"}</td>`), `${language}: zero-valued measures must not appear in the evidence-only table`);
    const incCost = structuredClone(cost);
    incCost.closure_evidence = { basis: "closure_record", class: "observed", source: "Live incident X1-1", counts: { observed: 1, derived: 0, assumed: 0 }, note: "Closure record.", note_bg: "Запис за затваряне.", incident: { id: "X1-1", status: "confirmed", evidence: [{ kind: "closure", source: "Operator <b>", observed_at: "2026-11-24T01:00:00Z" }] }, crossings: [{ id: "X1", name: "Bridge <i>", road: "I-9", class: "observed" }] };
    const incCards = context.costCardsHtml(incCost, null, false);
    assert(incCards.includes(language === "en" ? "Closure evidence: 1 observed · 0 derived · 0 assumed" : "Основание за затварянията: 1 наблюдавани · 0 изведени · 0 допуснати") && incCards.includes("closure · Operator &lt;b&gt; · 2026-11-24T01:00:00Z") && incCards.includes("Bridge &lt;i&gt;") && !incCards.includes("Bridge <i>") && !incCards.includes("distance, m") && !incCards.includes("разстояние, м") && !incCards.includes("Evidence only") && !incCards.includes("Само по доказателства"), `${language}: wrong incident closure evidence rendering`);
    const nwCost = structuredClone(cost);
    nwCost.closure_evidence = { ...incCost.closure_evidence, basis: "early_warning", counts: { observed: 0, derived: 0, assumed: 1 }, evidence_only: { method: "no_closure", note: "None <b>observed</b>.", note_bg: "Няма <b>наблюдавани</b>.", metrics: [{ key: "c1_person_hours", label: "C1 <x>", label_bg: "C1 <y>", full: 118.4, evidence_only: 0, assumed_share: 1 }, { key: "isolated_people", label: "C3 iso", label_bg: "C3 изол", full: 0, evidence_only: 0, assumed_share: null }] } };
    const nwCards = context.costCardsHtml(nwCost, null, false);
    assert(nwCards.includes(language === "en" ? "· C1: 100% rests on assumed closures" : "· C1: 100% почива на допуснати") && nwCards.includes(`<td>${language === "en" ? "C1 &lt;x&gt;" : "C1 &lt;y&gt;"}</td><td>118${dec}4</td><td>0</td><td>100%</td>`) && nwCards.includes(language === "en" ? "None &lt;b&gt;observed&lt;/b&gt;." : "Няма &lt;b&gt;наблюдавани&lt;/b&gt;.") && !nwCards.includes("C3 iso"), `${language}: wrong no-closure evidence-only rendering`);

    context.popupCost = structuredClone(unsupportedCost);
    context.popupCost.map_overlay = null;
    context.popupCost.components.C1_detour_delay.max_detour_min = 5;
    context.popupCost.components.C1_detour_delay.proxy_person_hours = 1900;
    context.popupCost.components.C2_access_loss.life_critical_people = null;
    context.popupCost.components.C3_isolation.people_isolated = null;
    await context.whatIf("X027");
    assert(popupEl.innerHTML.includes(language === "en" ? "unknown" : "неизвестно"), `${language}: popup hides unknown C1`);
    assert(!popupEl.innerHTML.includes("1,900") && !popupEl.innerHTML.includes("0 p-h"), `${language}: popup substitutes proxy or zero for unknown C1`);
    assert(popupEl.innerHTML.includes("–"), `${language}: popup hides unknown C2/C3`);
    assert(popupEl.innerHTML.includes(language === "en" ? "life-critical services" : "жизненоважни услуги"), `${language}: popup mislabels life-critical access as hospitals only`);
    const sheet = context.slide4SpreadsheetHtml();
    context.SCEN_STATE.dynCompare = dynComparison;
    const dynCard = context.dynCompareHtml();
    const dynName = language === "en" ? dynComparison.case_study.name : dynComparison.case_study.name_bg;
    assert(dynName && dynCard.includes(context.esc(dynName)), `${language}: missing localized dynamic comparison title`);
    if (language === "bg") assert(!dynCard.includes(context.esc(dynComparison.case_study.name)), "bg: English dynamic comparison title leaked");
    context.SCEN_STATE.dynCompare = null;
    context.openRepairUnit("U1");
    const unitPopup = context.repairPopupHtml;
    assert(unitPopup.includes("Road &lt;b&gt;") && unitPopup.includes("1–3"), `${language}: repair popup lost name escaping or rank range`);
    assert(unitPopup.includes(language === "en" ? "m closed" : "м затворени") && unitPopup.includes(language === "en" ? "Monte Carlo rank" : "ранг Монте Карло"), `${language}: repair popup not localized`);
    if (language === "bg") assert(!/m closed|EUR|Monte Carlo/.test(unitPopup), "bg: English repair popup leaked");
    assert(sheet.includes(language === "en" ? "Case-study fixture" : "Казус-образец (фиксирани данни)"), `${language}: missing fixture badge`);
    assert(sheet.includes('data-action="reviewPackage"') && sheet.includes(language === "en" ? ">Review package</button>" : ">Пакет за проверка</button>"), `${language}: missing review package export`);
    context.SCEN_STATE.compareRequest = { journeys_a: 2500, repair_days_a: 3 };
    context.reviewPkg = { schema: "resilience-live/review-package@1", run_id: "ABCdef0123456789zz", request: context.SCEN_STATE.compareRequest };
    const reviewBtn = { textContent: language === "en" ? "Review package" : "Пакет за проверка", disabled: false, title: "" };
    await context.downloadReviewPackage(reviewBtn);
    assert(context.postedReview.kind === "compare" && context.postedReview.request === context.SCEN_STATE.compareRequest, `${language}: review package must use the displayed request`);
    assert(context.downloadedName === "resilience-review-ABCdef012345.json", `${language}: unsafe or wrong review package name ${context.downloadedName}`);
    assert(JSON.parse(context.downloadedCsv).run_id === context.reviewPkg.run_id, `${language}: review package body altered`);
    assert(reviewBtn.textContent === (language === "en" ? "Downloaded" : "Изтеглено") && reviewBtn.disabled === true, `${language}: missing review download feedback`);
    const shownGaps = language === "en" ? comparison.data_gaps : comparison.data_gaps_bg;
    const shownCaveats = language === "en" ? comparison.comparison.decision_criteria.caveats : comparison.comparison.decision_criteria.caveats_bg;
    for (const text of [...shownGaps, ...shownCaveats]) assert(sheet.includes(context.esc(text)), `${language}: missing localized comparison caveat`);
    if (language === "bg") {
      for (const text of [...comparison.data_gaps, ...comparison.comparison.decision_criteria.caveats]) {
        assert(!sheet.includes(context.esc(text)), "bg: English comparison caveat leaked into Bulgarian view");
      }
    }
    const baselineMatch = sheet.match(/<div class="baseline-row">([\s\S]*?)<\/div>/);
    const optCards = sheet.split('<div class="opt-card ').slice(1);
    for (const option of comparison.options) {
      const expected = context.fmtEur(option.science_indirect_breakdown.comprehensive_indirect_eur);
      if (option.option === 0) {
        assert(baselineMatch && baselineMatch[1].includes(expected), `${language}: baseline price differs from objective`);
        continue;
      }
      const name = context.esc(language === "en" ? option.name : option.name_bg);
      const card = optCards.find(c => c.includes(name));
      assert(card, `Missing option ${option.option}`);
      assert(card.includes(expected), `${language}: card ${option.option} price differs from objective`);
    }
    const dc = comparison.comparison.decision_criteria;
    assert((sheet.match(/<div class="table-wrap"><table class="dc-table">/g) || []).length === 3, `${language}: all dc-tables must be wrapped for mobile scroll`);
    assert(sheet.includes(language === "en" ? "Decision without monetising isolation" : "Решение без парична оценка на изолацията"), `${language}: missing separate access criterion`);
    assert(sheet.includes(context.esc(language === "en" ? dc.statement_en : dc.statement_bg)), `${language}: missing decision statement`);
    for (const row of dc.options) {
      assert(sheet.includes(context.fmt(row.isolated_person_days)) && sheet.includes(context.fmtEur(row.non_isolation_eur)), `${language}: missing decision row ${row.code}`);
    }
    const hostileDc = structuredClone(comparison);
    hostileDc.comparison.decision_criteria.statement_en = hostileDc.comparison.decision_criteria.statement_bg = "<img src=x>";
    context.SCEN_STATE.compare = hostileDc;
    assert(!context.slide4SpreadsheetHtml().includes("<img src=x>"), `${language}: decision statement not escaped`);
    context.SCEN_STATE.compare = comparison;
    const stress = comparison.comparison.ranking_stress_test;
    assert(stress && stress.status === "stable" && stress.tested_endpoints > 0, "default comparison lacks a stable ranking stress test");
    assert(sheet.includes('class="econ-box ranking-stress" data-status="stable"'), `${language}: missing ranking stress block`);
    assert(sheet.includes(context.esc(language === "en" ? stress.statement_en : stress.statement_bg)), `${language}: missing ranking stress statement`);
    for (const row of stress.rows) assert(sheet.includes(context.esc(language === "en" ? row.label_en : row.label_bg)), `${language}: missing stress row ${row.parameter}`);
    if (language === "bg") assert(!sheet.includes(context.esc(stress.statement_en)) && !sheet.includes("Ranking stress test"), "bg: English stress test leaked");
    assert(sheet.includes(language === "en" ? "Switching value (change)" : "Праг на обръщане (промяна)"), `${language}: missing switching column`);
    assert(sheet.includes(language === "en" ? "none in valid range" : "няма във валидния диапазон"), `${language}: missing no-switch label`);
    assert(stress.critical_switch && sheet.includes(`≤ ${Number(stress.critical_switch.value).toLocaleString(context.locale(), { maximumFractionDigits: 2 })}`), `${language}: missing critical switching value`);
    assert(sheet.includes(context.esc(language === "en" ? stress.switching_method_en : stress.switching_method_bg)), `${language}: missing switching method`);
    if (language === "bg") assert(!sheet.includes("none in valid range") && !sheet.includes("Switching value"), "bg: English switching text leaked");
    context.SCEN_STATE.compare = reversingComparison;
    const reversingSheet = context.slide4SpreadsheetHtml();
    const firstReversal = reversingComparison.comparison.ranking_stress_test.reversals[0];
    assert(reversingSheet.includes('data-status="reverses"') && reversingSheet.includes(`→ ${context.esc(language === "en" ? "A first" : "Първо А")}`) && firstReversal.winner_code === "first_a", `${language}: missing ranking reversal`);
    const revCrit = reversingComparison.comparison.ranking_stress_test.critical_switch;
    assert(revCrit && revCrit.within_band && reversingSheet.includes(`<span class="txt-confirmed">≥ ${Number(revCrit.value).toLocaleString(context.locale(), { maximumFractionDigits: 2 })}`), `${language}: in-band switching value not highlighted`);
    const joint = comparison.comparison.joint_stress_test;
    assert(joint && joint.status === "holds_in_all_draws" && sheet.includes('class="econ-box joint-stress" data-status="holds_in_all_draws"'), `${language}: missing joint stress block`);
    assert(sheet.includes(language === "en" ? "Joint stress test (all assumptions together)" : "Съвместен стрес тест (всички допускания заедно)"), `${language}: missing joint stress heading`);
    assert(sheet.includes(context.esc(language === "en" ? joint.statement_en : joint.statement_bg)), `${language}: missing joint stress statement`);
    assert(joint.linked && sheet.includes('class="econ-note joint-linked" data-changes="0"') && sheet.includes(language === "en" ? "Linked assumptions (moving together):" : "Свързани допускания (заедно):"), `${language}: missing linked joint stress line`);
    assert(sheet.includes(`<b>100%</b> ${language === "en" ? "lowest in joint test" : "най-нисък в съвместния тест"}`), `${language}: cards do not use the joint share`);
    if (language === "bg") assert(!sheet.includes("Joint stress") && !sheet.includes("lowest in joint") && !sheet.includes("P90 regret"), "bg: English joint stress text leaked");
    context.SCEN_STATE.compare = splitComparison;
    const splitJoint = splitComparison.comparison.joint_stress_test;
    const splitSheet = context.slide4SpreadsheetHtml();
    assert(splitJoint.robust_code === "bypass_b_then_a" && !splitJoint.robust_matches_base && splitComparison.comparison.lower_cost_code === "first_a", "split comparison lacks a lower-regret alternative");
    assert(splitSheet.includes('<tr data-code="bypass_b_then_a" class="robust">') && splitSheet.includes('data-status="changes_in_some_draws"'), `${language}: lower-regret option not highlighted`);
    assert(splitSheet.includes(context.esc(language === "en" ? splitJoint.statement_en : splitJoint.statement_bg)), `${language}: missing split joint statement`);
    context.SELECTED_OPT = 1;
    context.downloadComparisonCsv();
    assert(context.downloadedCsv.includes('"Table 4c: Joint Stress Test (all assumptions drawn together inside team bands, full re-run)","changes_in_some_draws"'), `${language}: missing joint stress export`);
    assert(context.downloadedCsv.includes('"Lowest P90-regret option","bypass_b_then_a"') && context.downloadedCsv.includes('"Option","Lowest Share","Mean Regret (EUR)"'), `${language}: missing joint regret export`);
    assert(context.downloadedCsv.includes('"Linked base lowest share"') && context.downloadedCsv.includes('"linked:bypass_b_then_a"'), `${language}: missing linked joint stress export`);
    context.SCEN_STATE.compare = comparison;

    context.SCEN_STATE.compare = unpricedComparison;
    const unpricedSheet = context.slide4SpreadsheetHtml();
    assert(unpricedSheet.includes('data-status="trade_off"'), `${language}: missing unpriced access comparison`);
    for (const row of unpricedComparison.comparison.decision_criteria.options) {
      assert(unpricedSheet.includes(context.fmtEur(row.non_isolation_eur)), `${language}: lost independent monetary estimate`);
    }
    context.SCEN_STATE.compare = editedComparison;
    const csvLine = row => row.map(c => `"${String(c ?? "").replaceAll('"', '""')}"`).join(",");
    for (const selected of [1, 2, 3]) {
      context.SELECTED_OPT = selected;
      context.downloadComparisonCsv();
      const csv = context.downloadedCsv;
      const option = editedComparison.options.find(o => o.option === selected);
      assert(csv.startsWith("\uFEFF"), "CSV must preserve Bulgarian text");
      assert(csv.includes('"Table 4: Separate Monetary and Access Criteria"'), `${language}: missing decision export`);
      assert(csv.includes('"Table 4b: Ranking Stress Test (one assumption at a time, team uncertainty band edges)"'), `${language}: missing stress export`);
      assert(csv.includes('"Switch Below Status","Switch Below Value","Switch Below Change (%)","Switch Below Winner"'), `${language}: missing switching export`);
      assert(csv.includes('"Stock Depletion Surcharge (EUR)","Bypass Setup Cost (EUR)","Any Hospital Isolation"'), `${language}: missing ledger terms`);
      assert(csv.includes(csvLine(["Run manifest (JSON)", JSON.stringify(editedComparison.run)])), `${language}: missing exact run provenance`);
      assert(csv.includes(csvLine(["Parameters (JSON)", JSON.stringify(editedComparison.parameters)])), `${language}: missing exact assumptions`);
      for (const gap of editedComparison.data_gaps) assert(csv.includes(csvLine(["Data gap", gap])), `${language}: missing export caveat`);
      for (const row of editedComparison.comparison.decision_criteria.options) {
        assert(csv.includes(csvLine([row.code, row.non_isolation_eur, row.isolated_days, row.isolated_person_days, row.access_mode, row.pareto_efficient])), `${language}: changed decision row in export`);
      }
      const bypassOpt = editedComparison.options.find(o => o.code === "bypass_b_then_a");
      const lastDay = bypassOpt.timeline[bypassOpt.timeline.length - 1].day;
      assert(bypassOpt.permanent_repairs_complete_day === bypassOpt.hospital_cut_days + bypassOpt.bypass_b_active_days && lastDay === Math.ceil(bypassOpt.permanent_repairs_complete_day), `${language}: bypass schedule ends before permanent repair`);
      assert(csv.includes(csvLine([
        bypassOpt.code, bypassOpt.road_a_closed_days, bypassOpt.hospital_cut_days, bypassOpt.bypass_b_active_days,
        bypassOpt.hospital_cut_days, bypassOpt.permanent_repairs_complete_day, ...bypassOpt.timeline.map(pt => pt.cumulative_eur),
      ])), `${language}: missing bypass schedule/timeline export`);
      const noAction = editedComparison.options.find(o => o.option === 0);
      assert(csv.includes(csvLine(["no_action", noAction.road_a_closed_days, noAction.hospital_cut_days, noAction.bypass_b_active_days, "Not applicable", "Not within model horizon"]).slice(0, -1)), `${language}: no-action schedule implies a repair`);
      const days = option.hospital_cut_days;
      const schedule = selected === 3
        ? `Isolated ${days} days; conditional 4x4 access from Day ${days}`
        : `Isolated ${days} days; permanent road access from Day ${days}`;
      for (const s of editedComparison.settlements) {
        assert(csv.includes(csvLine([
          language === "bg" ? s.name_bg : s.name, s.scaled_pop, s.base_min, schedule,
          selected === 3 ? s.bypass_min : "Not applicable", s.daily_isolation_eur,
        ])), `${language}: settlement export used fixed durations or zero bypass-period loss`);
      }
      const sheetWithStock = context.slide4SpreadsheetHtml();
      if (option.science_indirect_breakdown.stock_depletion_surcharge_eur > 0) {
        const label = language === "en" ? "Stock depletion" : "Изчерпване на запаси";
        assert(sheetWithStock.includes(`${label} ${context.fmtEur(option.science_indirect_breakdown.stock_depletion_surcharge_eur)}`), `${language}: printed sum omits stock surcharge`);
      }
    }
    context.SELECTED_OPT = 1;
    context.SCEN_STATE.compare = unpricedComparison;
    context.downloadComparisonCsv();
    assert(context.downloadedCsv.includes('"Unknown"'), `${language}: unknown amounts lost in export`);
    assert(context.downloadedCsv.includes('"No preference established"'), `${language}: unpriced trade-off exported as a recommendation`);
    context.SCEN_STATE.compare = comparison;

    // E2: Unknown traffic shows explicit prompt, never 0 EUR
    const needsLabel = language === "en" ? "Needs traffic data" : "Нужни са данни за трафик";
    const unkCards = context.costCardsHtml(unknownTrafficCost, unknownTrafficCost.brief, false);
    assert(unkCards.includes(needsLabel), `${language}: missing unknown traffic label in scenario cards`);
    assert(!/(?<![\d.,\u00a0\u202f])0 €/.test(unkCards), `${language}: scenario cards rendered 0 € for unknown traffic`);
    context.SCEN_STATE.compare = unknownComparison;
    const unkSheet = context.slide4SpreadsheetHtml();
    assert(unkSheet.includes(needsLabel), `${language}: missing unknown traffic label in comparison sheet`);

    // E3: Forced 500 shows stale banner with timestamp + Retry, never stale comparison numbers as current
    const staleWord = language === "en" ? "Stale" : "Остарели данни";
    const retryWord = language === "en" ? "Retry" : "Опитай отново";
    context.SCEN_STATE.error = "HTTP 500";
    const staleCards = context.costCardsHtml(cost, cost.brief, false);
    assert(staleCards.includes(staleWord) && staleCards.includes("HTTP 500") && staleCards.includes('data-action="retryScenario"') && staleCards.includes(retryWord), `${language}: missing stale/retry banner on costCardsHtml`);
    context.SCEN_STATE.compareError = "HTTP 500";
    const staleSheet = context.slide4SpreadsheetHtml();
    assert(staleSheet.includes(staleWord) && staleSheet.includes("HTTP 500") && staleSheet.includes('data-action="retryCompare"') && !staleSheet.includes("opt-card"), `${language}: stale comparison numbers rendered as current on error`);
    context.SCEN_STATE.error = null;
    context.SCEN_STATE.compareError = null;
    context.SCEN_STATE.compare = comparison;

    // F1: Sourced S1 history phases card in BG/EN with explicit statuses, unknown fields, and zero EUR loss figures
    const hist = context.s1HistoryHtml();
    assert(hist.includes("assumed") && hist.includes("established") && hist.includes("announced"), `${language}: missing S1 phase status pills`);
    assert(hist.includes("bta.bg") && hist.includes("bnt.bg"), `${language}: missing S1 phase sources`);
    const unknownFields = [
      ["geometry: unknown", "геометрия: неизвестна"],
      ["exact hours: unknown", "точни часове: неизвестни"],
      ["vehicle restrictions: unknown", "ограничения за МПС: неизвестни"],
    ];
    for (const [en, bg] of unknownFields) {
      assert(hist.includes(language === "en" ? en : bg), `${language}: missing S1 phase field: ${en}`);
      if (language === "bg") assert(!hist.includes(en), `bg: English S1 phase field leaked: ${en}`);
    }
    assert(!hist.includes("€"), `${language}: S1 history card must not display € historical loss`);

    // E1: Minimal "Why this number" breakdown (formula, quantities, rates & owner, method range, data gaps) for c1, c3 & opt1
    const whyFields = language === "en"
      ? ["Formula", "Quantities", "Rates & owner", "Method range", "Data gaps"]
      : ["Формула", "Величини", "Ставки и източник", "Диапазон на метода", "Липсващи данни"];
    context.SCEN_STATE.cost = cost;
    for (const metricKey of ["c1", "c3"]) {
      context.WHY_KEY = metricKey;
      const cardsWithWhy = context.costCardsHtml(cost, cost.brief, false);
      assert(cardsWithWhy.includes('class="card why-card"'), `${language}: missing why-card for ${metricKey}`);
      for (const f of whyFields) assert(cardsWithWhy.includes(f), `${language}: ${metricKey} why-card missing field ${f}`);
    }
    context.ACTIVE_MODE = "s1";
    context.WHY_KEY = "opt1";
    const sheetWithWhy = context.slide4SpreadsheetHtml();
    assert(sheetWithWhy.includes('class="card why-card"'), `${language}: missing why-card for opt1`);
    for (const f of whyFields) assert(sheetWithWhy.includes(f), `${language}: opt1 why-card missing field ${f}`);
    context.WHY_KEY = null;

    // Feed status dots including expired stale feeds in renderSources()
    context.renderSources();
    const st = (bg, en) => (language === "en" ? en : bg);
    assert(sourcesEl.innerHTML.includes(`<span class="dot dot-reported" aria-hidden="true"></span>${st("остарели", "stale")}`), `${language}: stale source should map to dot-reported`);
    assert(sourcesEl.innerHTML.includes(`<span class="dot dot-suspected" aria-hidden="true"></span>${st("частично", "degraded")}`), `${language}: degraded source should map to dot-suspected`);
    assert(sourcesEl.innerHTML.includes(`<span class="dot dot-confirmed" aria-hidden="true"></span>${st("грешка", "error")}`), `${language}: error source should map to dot-confirmed`);
    assert(sourcesEl.innerHTML.includes(`<span class="dot dot-off" aria-hidden="true"></span>${st("не е конфигуриран", "not configured")}`), `${language}: not_configured source should map to dot-off`);
    assert(sourcesEl.innerHTML.includes(`<span class="dot dot-ok" aria-hidden="true"></span>${st("наред", "ok")}`), `${language}: ok source should map to dot-ok`);
    assert(sourcesEl.innerHTML.includes(st("Пътна агенция (DATEX II)", "Road agency (DATEX II)")), `${language}: localized source name`);

    // Stable API codes (tiers, labels, owners, units, interim route) render in the selected language.
    context.DETAIL_DRAWER_OPEN = false;
    const termCards = context.costCardsHtml(unknownTrafficCost, null, false);
    const route = unknownTrafficCost.map_overlay.interim_route;
    assert(route && route.label_bg, "missing Bulgarian interim route label");
    assert(termCards.includes(context.esc(st(route.label_bg, route.label))), `${language}: interim route label not localized`);
    for (const term of [["Жизненоважни", "Life-critical"], ["Общностни / икономически", "Community / economic"], ["души/автомобил", "people/vehicle"], ["€/човек/ден", "EUR/person/day"], ["екип", "team"]]) {
      assert(termCards.includes(context.esc(st(...term))), `${language}: missing term ${term[1]}`);
    }
    if (language === "bg") {
      for (const leak of ["Life-critical", "Community / economic", "people/vehicle", "multiplier range", "Modelled access from", "> min<"]) {
        assert(!termCards.includes(context.esc(leak)), `bg: English term leaked: ${leak}`);
      }
      assert(!context.whyCardHtml("c3", partialCost, null).includes(" h "), "bg: English hour unit leaked in why-card");
    }

    // Incident, evidence and audit-log panels: fusion rules, evidence kinds, confidences and actors.
    context.renderIncidents();
    context.renderLog();
    const inc = incidentsEl.innerHTML, log = logEl.innerHTML;
    for (const term of [
      ["F3 единичен наблюдаван / официален признак за повреда", "F3 single observed / official sign of damage"],
      ["F5 няма активни данни", "F5 no active evidence"],
      ["Пътна агенция (DATEX II)", "Road agency (DATEX II)"], ["Оператор", "Operator"],
      ["опасност на пътя", "hazard on road"], ["сигнал от терен", "report"], ["прогнозна експозиция", "exposure"],
      ["официален", "official"], ["оператор", "operator"], ["моделиран", "modelled"], ["остарял", "stale"],
    ]) {
      assert(inc.includes(context.esc(st(...term))), `${language}: incidents panel missing ${term[1]}`);
    }
    assert(nIncEl.textContent === 1, `${language}: open-incident badge count`);
    assert(log.includes(st("нормално", "normal")) && log.includes(st("вероятно", "reported")) && log.includes(st("автоматично", "automatic")), `${language}: audit log transition/actor`);
    if (language === "bg") {
      for (const leak of ["single observed", "no active evidence", "hazard on road", "(report)", ">official<", ">modelled<", ">operator<", "Road agency", ">automatic<"]) {
        assert(!inc.includes(leak) && !log.includes(leak), `bg: English leaked in incidents/log: ${leak}`);
      }
    }

    // Spatial-data coupling row annotations
    assert(reconciliationCards.includes('class="spatial-row" data-focus-crossing="X027"'), `${language}: missing spatial-row on traffic reconciliation`);
    assert(incCards.includes('class="spatial-row" data-focus-crossing="X1"'), `${language}: missing spatial-row on closure-ev row`);
    assert(crossCards.includes('class="spatial-row" data-focus-place="Edge village" data-action="focusPlace" data-place="Edge village"'), `${language}: missing spatial-row on threshold crossing row`);
    assert(sheet.includes('data-focus-place="Ahtopol" data-action="focusPlace" data-place="Ahtopol"'), `${language}: missing spatial-row on S1 settlement row`);

    // Evidence Provenance Meter ("Truth Bar") + Top Leverage Action
    const sampleLedger = {
      counts: { observed: 1, derived: 2, assumed: 3, unknown: 1 },
      closure_shares: { observed: 0.25, derived: 0.25, assumed: 0.5 },
      top_leverage_actions: [{
        title_bg: "Провери мост <script>",
        title_en: "Inspect bridge <script>",
        detail_bg: "Сваля <b>несигурността</b> с 50%",
        detail_en: "Reduces <b>uncertainty</b> by 50%",
        crossing_id: "X027",
      }],
    };
    const ledgerHtml = context.evidenceLedgerHtml(sampleLedger);
    assert(ledgerHtml.includes('class="truth-box"') && ledgerHtml.includes('class="truth-track"'), `${language}: missing truth-box/track`);
    assert(ledgerHtml.includes('class="truth-seg obs" data-pct="25"') && ledgerHtml.includes('class="truth-seg der" data-pct="25"') && ledgerHtml.includes('class="truth-seg ass" data-pct="50"'), `${language}: wrong truth-seg data-pct`);
    assert(!ledgerHtml.includes("style="), `${language}: inline style= found in truth-box`);
    assert(ledgerHtml.includes('class="leverage-item"') && ledgerHtml.includes('data-focus-crossing="X027"'), `${language}: missing leverage-item`);
    assert(!ledgerHtml.includes("<script>") && !ledgerHtml.includes("<b>несигурността</b>") && ledgerHtml.includes("&lt;script&gt;"), `${language}: evidenceLedgerHtml failed escaping`);
    if (language === "bg") {
      for (const leak of ["Evidence ledger", "Observed", "Derived", "Assumed", "Inspect bridge", "Reduces", " obs ", " der ", " ass ", " unknown"]) {
        assert(!ledgerHtml.includes(leak), `bg: English leaked in evidenceLedgerHtml: ${leak}`);
      }
    } else {
      assert(ledgerHtml.includes("1 obs · 2 der · 3 ass · 1 unknown"), "en: missing counts summary");
    }
    const ledgerCost = structuredClone(cost);
    ledgerCost.evidence_ledger = sampleLedger;
    assert(context.costCardsHtml(ledgerCost, null, false).includes('class="truth-box"'), `${language}: costCardsHtml missing evidenceLedgerHtml`);
    const ledgerCompare = structuredClone(comparison);
    ledgerCompare.evidence_ledger = sampleLedger;
    context.SCEN_STATE.compare = ledgerCompare;
    assert(context.slide4SpreadsheetHtml().includes('class="truth-box"'), `${language}: slide4SpreadsheetHtml missing evidenceLedgerHtml`);
    context.SCEN_STATE.compare = comparison;

    // Review Package Verifier renderer
    const matchHtml = context.verifyResultHtml({
      verdict: "match", integrity_ok: true, run_id_match: true, code_version_match: true, network_version_match: true,
      seal: { status: "valid" }, reason: "The rerun reproduces every stored field exactly.", differences: [],
    });
    assert(matchHtml.includes('class="verify-verdict ok') && matchHtml.includes(st("СЪВПАДЕНИЕ", "MATCH")) && matchHtml.includes(st("валиден", "valid")), `${language}: wrong match verifyResultHtml`);
    if (language === "bg") {
      for (const leak of ["MATCH", ">valid<", "Integrity:", "Run ID:", "Seal:"]) {
        assert(!matchHtml.includes(leak), `bg: English leaked in match verifyResultHtml: ${leak}`);
      }
    }
    const mismatchHtml = context.verifyResultHtml({
      verdict: "mismatch", integrity_ok: true, run_id_match: false, code_version_match: true, network_version_match: true,
      seal: { status: "invalid" }, reason: "2 field(s) differ",
      differences: [{ path: "$.options[0].<script>", expected: "<script>bad</script>", actual: "ok" }],
    });
    assert(mismatchHtml.includes('class="verify-verdict bad') && mismatchHtml.includes(st("РАЗМИНАВАНЕ", "MISMATCH")) && mismatchHtml.includes(st("невалиден", "invalid")), `${language}: wrong mismatch verifyResultHtml`);
    assert(!mismatchHtml.includes("<script>") && mismatchHtml.includes("&lt;script&gt;"), `${language}: verifyResultHtml diff not escaped`);
    const tamperedHtml = context.verifyResultHtml({ verdict: "tampered", integrity_ok: false, seal: { status: "unsealed" }, differences: [] });
    assert(tamperedHtml.includes('class="verify-verdict bad') && tamperedHtml.includes(st("МАНИПУЛИРАН", "TAMPERED")), `${language}: wrong tampered verifyResultHtml`);

    // Traffic Calibration & Held-Out Validation (LOO) renderer
    const calHtml = context.calibrationResultHtml({
      default_beta: 0.05,
      default_loo_mape_pct: 24.6,
      best_beta: 0.12,
      best_loo_mape_pct: 14.2,
      ipf_feasible: true,
      ipf_max_residual_pct: 3.4,
      low_power_warning: true,
      caveat_bg: "Малък брой участъци <script>bg</script>.",
      caveat_en: "Small sample caveat <script>en</script>.",
      loo_rows: [
        { crossing: "X027", observed: 2500, predicted_default: 2100, predicted_best: 2450, error_pct: 2.0 },
        { crossing: "X045", observed: 1000, predicted_default: 1320, predicted_best: 1140, error_pct: 14.0 },
      ],
    });
    assert(calHtml.includes('class="cal-grid"') && calHtml.includes('class="cal-stat"'), `${language}: missing cal-grid/cal-stat`);
    assert(calHtml.includes(`0${dec}12`) && calHtml.includes(`14${dec}2%`), `${language}: missing best_beta or LOO MAPE`);
    assert(calHtml.includes('class="spatial-row" data-focus-crossing="X027"') && calHtml.includes('data-focus-crossing="X045"'), `${language}: missing spatial-row on LOO table`);
    assert(!calHtml.includes("<script>") && calHtml.includes("&lt;script&gt;"), `${language}: calibration caveat not escaped`);
    assert(calHtml.includes(st("Съвместим", "Feasible")) && calHtml.includes(st("Малък брой участъци", "Small sample caveat")), `${language}: calibration caveat/IPF not localized`);
    if (language === "bg") {
      for (const leak of ["Feasible", "Small sample", "Default β", "Best β", "Max residual", ">Crossing<", ">Observed<", "Predicted ("]) {
        assert(!calHtml.includes(leak), `bg: English leaked in calibrationResultHtml: ${leak}`);
      }
    }
    const liveCalHtml = context.calibrationResultHtml(liveCal);
    assert(liveCalHtml.includes('class="cal-grid"') && liveCalHtml.includes('data-focus-crossing="X027"') && liveCalHtml.includes(st(liveCal.caveat_bg, liveCal.caveat_en).slice(0, 24)), `${language}: live /v1/calibrate/traffic rendering failed`);
    assert(cards.includes('class="truth-box"') && sheet.includes('class="truth-box"'), `${language}: live scenario/compare responses missing truth-box`);

    // Progressive Disclosure (#proofDrawer) & Methodology Dossier
    assert(sheet.includes('id="proofDrawer"') && sheet.includes('class="drawer proof-drawer"'), `${language}: missing proofDrawer in slide4SpreadsheetHtml`);
    context.PROOF_DRAWER_OPEN = true;
    assert(context.slide4SpreadsheetHtml().includes('id="proofDrawer" open'), `${language}: PROOF_DRAWER_OPEN failed to open proofDrawer`);
    context.PROOF_DRAWER_OPEN = false;

    const dossier = context.methodologyDossierHtml();
    assert(dossier.includes('class="method-section"') && dossier.includes('class="eq-block"') && dossier.includes('class="table-wrap"'), `${language}: methodologyDossierHtml missing required structure classes`);
    assert(dossier.includes("w_ij") && dossier.includes(st("Бруно", "Bruneau")) && dossier.includes("EVPI") && dossier.includes("SHA-256"), `${language}: methodologyDossierHtml missing required equations/terms`);
    assert(!dossier.includes("style="), `${language}: inline style= found in methodologyDossierHtml`);
    if (language === "bg") {
      for (const leak of ["Fixed no-closure", "Evidence & Verification", "Assumed vs Observed", "Observed", "Derived", "Modelled", "Assumed", "Excluded", "Gravity", "Calibration", "Resilience", "Triage", "Logistics", "Bypass", "Verification"]) {
        assert(!dossier.includes(leak), `bg: English leaked in methodologyDossierHtml: ${leak}`);
      }
    }

    console.log(`PASS ${language}: cost-card, comparison, CSV export, unknown-traffic, stale/retry, S1-phases, E1-why, sources, incidents, log, truth-bar, verify, calibration & dossier renderers`);
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
