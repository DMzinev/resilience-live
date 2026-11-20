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
    LANG: "en", ACTIVE_MODE: "s2", SELECTED_OPT: 3, ADV_DRAWER_OPEN: false, EU_SPACE_OPEN: false,
    SCEN_STATE: { loading: false, error: null, compare: comparison },
    fmt: n => n == null ? "–" : Math.round(n).toLocaleString("en-GB"),
    esc: s => String(s ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;").replaceAll('"', "&quot;"),
    tr: (bg, en) => context.LANG === "bg" ? bg : en,
  };
  context.fmtEur = n => n == null ? context.tr("Неизвестно", "Unknown") : `${context.fmt(n)} €`;
  vm.createContext(context);
  vm.runInContext(
    section("function computeS1Economics()", "const map =") +
    section("function slide4SpreadsheetHtml()", "window.focusSlide4Option =") +
    section("function costCardsHtml(", "// ---------------------------------------------------------------- panels"),
    context,
  );
  for (const language of ["en", "bg"]) {
    context.LANG = language;
    const cards = context.costCardsHtml(cost, cost.brief, false);
    assert(cards.includes("552") && cards.includes("C3"), `${language}: missing S2 cards`);
    assert(cards.includes(language === "en" ? "people × hours" : "души × часове"), "Missing C3 units");
    const sheet = context.slide4SpreadsheetHtml();
    const rows = [...sheet.matchAll(/<tr class="[^"]*"[^>]*>([\s\S]*?)<\/tr>/g)];
    for (const option of comparison.options) {
      const name = context.esc(language === "en" ? option.name : option.name_bg);
      const row = rows.find(r => r[1].includes(name));
      assert(row, `Missing option ${option.option}`);
      assert(row[1].includes(context.fmtEur(option.science_indirect_breakdown.comprehensive_indirect_eur)),
        `${language}: row price differs from objective`);
    }
    console.log(`PASS ${language}: actual cost-card and comparison renderers`);
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
