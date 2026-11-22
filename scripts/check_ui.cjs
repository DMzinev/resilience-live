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
  const cost = await post("/v1/costs/scenario", {
    region: "emsr738", event_id: "EMSR738", traffic_mode: "road_class_default", include_brief: true,
  });
  const source = fs.readFileSync(path.join(__dirname, "..", "app", "static", "app.js"), "utf8");
  function section(start, end) {
    const i = source.indexOf(start), j = source.indexOf(end, i + start.length);
    assert(i >= 0 && j > i, `Renderer boundaries missing: ${start}`);
    return source.slice(i, j);
  }
  const context = {
    LANG: "en", ACTIVE_MODE: "s2", SELECTED_OPT: 1, ADV_DRAWER_OPEN: false, SETTLE_DRAWER_OPEN: false,
    SCEN_STATE: { loading: false, error: null, compare: comparison },
    S1_PRESETS: {},
    S1_SETTLEMENTS: [],
    C: { ok: "#27b660", hospital: "#3872c8", reported: "#e5711c", confirmed: "#d43333", muted: "#8aa0b6", line: "#26364a" },
    fmt: n => n == null ? "–" : Math.round(n).toLocaleString(context.LANG === "bg" ? "bg-BG" : "en-GB"),
    esc: s => String(s ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;"),
    tr: (bg, en) => context.LANG === "bg" ? bg : en,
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
    section("function activeS1Preset()", "// Coordinates fallback") +
    section("function computeS1Economics()", "const map =") +
    section("function delayCurveSvg(", "function slide4SpreadsheetHtml()") +
    section("function slide4SpreadsheetHtml()", "function focusSlide4Option(") +
    section("function costCardsHtml(", "// ---------------------------------------------------------------- panels"),
    context,
  );
  for (const language of ["en", "bg"]) {
    context.LANG = language;
    const cards = context.costCardsHtml(cost, cost.brief, false);
    assert(cards.includes("552") && cards.includes("C3"), `${language}: missing S2 cards`);
    assert(cards.includes(language === "en" ? "people × hours" : "души × часове"), "Missing C3 units");
    assert(cards.includes(language === "en" ? "Method range:" : "Разлика между методите:"), "Missing method range");
    const sheet = context.slide4SpreadsheetHtml();
    assert(sheet.includes(language === "en" ? "Case-study fixture" : "Казус-образец (фиксирани данни)"), `${language}: missing fixture badge`);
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
    console.log(`PASS ${language}: actual cost-card and comparison renderers`);
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
