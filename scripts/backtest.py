"""Backtest, 3-bound S1 road-completeness comparison, and S2 validation pack (WP6).

Usage:
    python scripts/backtest.py
Writes docs/backtest.md.
"""
from __future__ import annotations

import heapq
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import costs, network
from app.hazard_adapters import fire
from app.sources import datex

BNT_20230907_URL = "https://bnt.bg/news/bulgaria-39s-southern-black-sea-coast-is-recovering-from-the-flooding-320880news.html"
BTA_20230927_URL = "https://www.bta.bg/bg/news/bulgaria/oficial-messages/529197-api-izgraden-e-obhoden-pat-pri-razrusheniya-ot-navodneniyata-most-na-pat-iii-99"
BOLYAROVO_NSI_URL = "https://www.bolyarovo.bg/wp-content/uploads/2025/08/PREBROYaVANE_2021.pdf_.pdf"


def _trace_tier1(net: network.Network, place_name: str, closed: frozenset[int]) -> tuple[float | None, str | None]:
    place = next(p for p in net.data["places"] if p["name"] == place_name)
    t1 = {f["node"]: f["name"] for f in (net.data.get("services") or []) if f["tier"] == "life_critical"}
    best = {place["node"]: 0.0}
    pq = [(0.0, place["node"])]
    while pq:
        d, u = heapq.heappop(pq)
        if u in t1:
            return round(d, 1), t1[u]
        if d > best.get(u, math.inf):
            continue
        for v, ei in net.forward[u]:
            if ei in closed:
                continue
            nd = d + net.edges[ei]["min"]
            if nd < best.get(v, math.inf):
                best[v] = nd
                heapq.heappush(pq, (nd, v))
    return None, None


def compute_backtest_validation() -> dict:
    """Compute closed-edge precision/recall gaps and multi-assumption one-at-a-time sensitivity."""
    net_bs = network.load()
    net_rez = network.load_region("burgas_south_rezovo")
    net_emsr = network.load_region("emsr738")

    fixture_path = ROOT / "data" / "fixtures" / "datex_20230915_roadworks_r02.xml"
    raw = fixture_path.read_bytes()
    txt = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8")
    now = datetime(2023, 9, 15, 12, tzinfo=timezone.utc)
    sigs = datex.records(txt, "roadworks_r02", net_bs, now, "datex_20230915_roadworks_r02.xml")
    predicted = sorted({cid for s in sigs if s["kind"] != "planned" for cid in s["crossings"]})
    reference = ["X027", "X045"]
    tp = sorted(set(predicted) & set(reference))
    fp = sorted(set(predicted) - set(reference))
    fn = sorted(set(reference) - set(predicted))

    s1_val = {
        "fixture": "data/fixtures/datex_20230915_roadworks_r02.xml",
        "predicted_crossings": predicted,
        "reference_crossings": reference,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "precision": round(len(tp) / len(predicted), 4) if predicted else None,
        "recall": round(len(tp) / len(reference), 4) if reference else None,
        "data_gaps": ["missing_datex_r01_full_closure_archive", "emsr693_del_not_produced"],
    }

    emsr_payload = json.loads((ROOT / "data" / "replay" / "emsr738_fire.json").read_text(encoding="utf-8"))
    s2_fp_emsr = fire.from_replay(net_emsr, emsr_payload)
    s2_val = {
        "event_id": "EMSR738",
        "modelled_closed_edges": len(s2_fp_emsr.closed_edges),
        "affected_crossings": list(s2_fp_emsr.affected_crossings),
        "precision": None,
        "recall": None,
        "data_gaps": ["ground_truth_closures_unavailable_for_emsr738"],
    }

    compare_oat = []
    for param, values in [
        ("journeys_a", [1000.0, 2500.0, 5000.0, 6000.0]),
        ("occupancy", [1.1, 1.5, 2.0]),
        ("daily_isolation_eur_per_person", [0.0, 8.5, 15.0, 30.0, 60.0]),
        ("value_of_time_eur", [6.0, 12.5, 25.0]),
    ]:
        for val in values:
            res = costs.compare_repair_options(**{param: val})
            by_opt = {o["option"]: o["science_indirect_breakdown"]["comprehensive_indirect_eur"] for o in res["options"]}
            compare_oat.append({
                "parameter": param,
                "value": val,
                "lower_cost_code": res["comparison"]["lower_cost_code"],
                "opt1_eur": by_opt[1],
                "opt2_eur": by_opt[2],
                "opt3_eur": by_opt[3],
            })

    target_ways = {net_bs.edges[ei]["way"] for cid in ("X045", "X027") for ei in net_bs.crossings[cid]["edges"]}
    closed_rez = frozenset(i for i, e in enumerate(net_rez.edges) if e["way"] in target_ways)
    scenario_oat = []
    for param, values in [
        ("journeys", [1000.0, 2500.0, 5000.0]),
        ("occupancy", [1.1, 1.5, 2.0]),
        ("seasonal_multiplier", [1.0, 2.0, 3.0]),
    ]:
        for val in values:
            kwargs = {"hours": 48.0, "journeys": 2500.0, "occupancy": 1.5, "seasonal_multiplier": 1.0, "draws": 0}
            kwargs[param] = val
            res = costs.evaluate(net_rez, closed_edges=closed_rez, **kwargs)
            scenario_oat.append({
                "parameter": param,
                "value": val,
                "c1_person_hours": res["components"]["C1_detour_delay"]["person_hours"],
                "c3_people_isolated": res["components"]["C3_isolation"]["people_isolated"],
                "c3_person_hours": res["components"]["C3_isolation"]["person_hours"],
            })

    return {
        "s1_closed_edge_validation": s1_val,
        "s2_emsr738_validation": s2_val,
        "multi_assumption_sensitivity": {
            "compare_one_at_a_time": compare_oat,
            "scenario_one_at_a_time": scenario_oat,
        },
    }


def run_backtest() -> str:
    net_bs = network.load()
    net_rez = network.load_region("burgas_south_rezovo")
    net_emsr = network.load_region("emsr738")

    # 1. DATEX II fixture matching
    fixture_path = ROOT / "data" / "fixtures" / "datex_20230915_roadworks_r02.xml"
    raw = fixture_path.read_bytes()
    txt = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8")
    now = datetime(2023, 9, 15, 12, tzinfo=timezone.utc)
    sigs = datex.records(txt, "roadworks_r02", net_bs, now, "datex_20230915_roadworks_r02.xml")
    datex_crossings = sorted({cid for s in sigs if s["kind"] != "planned" for cid in s["crossings"]})

    target_ways = {net_bs.edges[ei]["way"] for cid in ("X045", "X027") for ei in net_bs.crossings[cid]["edges"]}

    # 2. S1 three road-network bounds (48 h emergency-response anchor, 2,500 veh/day assumed, occupancy 1.5)
    bounds = []
    for key, label in [
        ("burgas_south_rezovo", "Upper bound (`unclassified`+, standard vehicles & buses)"),
        ("burgas_south_4x4_tracks", "Passability-weighted (`unclassified`+ & `track` @ 10 km/h, 4x4 only)"),
        ("burgas_south_all_roads", "Lower bound (all drivable roads incl. `residential`/`service`/`track`)"),
    ]:
        n = network.load_region(key)
        closed = frozenset(i for i, e in enumerate(n.edges) if e["way"] in target_ways)
        res = costs.evaluate(n, closed_edges=closed, hours=48.0, journeys=2500, occupancy=1.5)
        a_before, t_before = _trace_tier1(n, "Ahtopol", frozenset())
        a_after, t_after = _trace_tier1(n, "Ahtopol", closed)
        r_after, _ = _trace_tier1(n, "Rezovo", closed)
        bounds.append((label, res, a_before, t_before, a_after, t_after, r_after))

    # 3. Duration scenario table (2 days vs 22 days) & 1,000 / 2,500 / 5,000 veh/day tornado on standard-vehicle bound
    closed_rez = frozenset(i for i, e in enumerate(net_rez.edges) if e["way"] in target_ways)
    dur_scenarios = [
        ("Scenario A: 48 h (2 days; 7 Sept temporary-bridge announcement window)", 48.0),
        ("Scenario B: 528 h (22 days; 5 Sept collapse to 27 Sept two-way bypass opening)", 528.0),
    ]
    dur_rows = []
    for label, hrs in dur_scenarios:
        r = costs.evaluate(net_rez, closed_edges=closed_rez, hours=hrs, journeys=2500, occupancy=1.5)
        c1, c3 = r["components"]["C1_detour_delay"], r["components"]["C3_isolation"]
        dur_rows.append((label, c1["person_hours"], c1["p10"], c1["p50"], c1["p90"], c3["person_hours"], c3["p10"], c3["p50"], c3["p90"], c3["people_isolated"]))

    tornado_rows = []
    for vpd in (1000, 2500, 5000):
        r48 = costs.evaluate(net_rez, closed_edges=closed_rez, hours=48.0, journeys=vpd, occupancy=1.5)
        r528 = costs.evaluate(net_rez, closed_edges=closed_rez, hours=528.0, journeys=vpd, occupancy=1.5)
        c1_48, c1_528 = r48["components"]["C1_detour_delay"], r528["components"]["C1_detour_delay"]
        tornado_rows.append((vpd, c1_48["person_hours"], c1_48["p10"], c1_48["p90"], c1_528["person_hours"], c1_528["p10"], c1_528["p90"]))

    # 4. S2 EMSR738 fire end-to-end on NSI-2021-enriched extract with CEMS 72 h duration
    emsr_payload = json.loads((ROOT / "data" / "replay" / "emsr738_fire.json").read_text(encoding="utf-8"))
    s2_fp_bs = fire.from_replay(net_bs, emsr_payload)
    s2_fp_emsr = fire.from_replay(net_emsr, emsr_payload)
    s2_res = costs.evaluate(net_emsr, s2_fp_emsr, traffic_mode="road_class_default", seasonal_multiplier=1.0)

    x045, x027 = net_bs.crossings["X045"], net_bs.crossings["X027"]

    lines = [
        "# Backtest, Three-Bound S1 Sensitivity, and S2 Validation Report (WP6)",
        "",
        "Generated automatically by `scripts/backtest.py` from bundled replay fixtures and Geofabrik Bulgaria OSM extracts.",
        "All P10–P90 bands are **assumption-sensitivity ranges** from seeded Monte Carlo (non-statistical), shown alongside the unperturbed **Base** estimate.",
        "",
        "## 1. S1 Crossing Evidence & Ahtopol → Nearest Tier 1 Path (`X045` + `X027`)",
        "",
        f"- **`X045` (`{x045['name']}`):** `road={x045['road']}`, `lat={x045['lat']}`, `lon={x045['lon']}`, `length_m={x045['length_m']}` (OSM way `670137442` on `III-9901`). "
        "Not in `roadworks_r02.xml` (full closures are in `roadworks_r01`); evidenced by CEMS `EMSR693` reason text (*\"The main road Tsarevo - Sinemoretz is closed\"*) "
        "and RIA/BNT/BTA primary reports on the destroyed III-9901 Izgrevsko dere bridge between Tsarevo and Ahtopol.",
        f"- **`X027` (`{x027['name']}`):** `road={x027['road']}`, `lat={x027['lat']}`, `lon={x027['lon']}`, `length_m={x027['length_m']}` (OSM way `226292502` on `II-99`). "
        f"Matched in archived RIA DATEX II `data/fixtures/datex_20230915_roadworks_r02.xml` (`e112dbae67649aedcb8982d3edb95e95`, `2023-09-04` to `2023-10-06`, >12 t restriction; `{datex_crossings}`).",
        "",
        "### Three-Bound S1 Headline (`X045` + `X027` closed, bbox extended to `41.97–42.52 N, 27.35–28.05 E` incl. Rezovo)",
        "",
        "| Network bound | Ahtopol → Tier 1 (before → after) | Rezovo → Tier 1 (after) | Isolated settlements (standard vehicles vs bound) | C1 OD (β=0.05; band 0.02–0.10) | C1 proxy (Base) | C3 isolation 48 h scenario (Base / P50, P10–P90) |",
        "|---|---|---|---|---|---|---|",
    ]
    for label, res, ab, tb, aa, ta, ra in bounds:
        c1 = res["components"]["C1_detour_delay"]
        c2 = res["components"]["C2_access_loss"]
        c3 = res["components"]["C3_isolation"]
        od = c1.get("od") or {}
        band = od.get("beta_band") or {}
        b_lo = band.get(0.02)
        b_hi = band.get(0.10)
        # C1 is not monotonic in beta on every bound, so print the band as min-max, not in beta order
        od_str = (f"{c1['person_hours']:,} ({min(b_lo, b_hi):,}–{max(b_lo, b_hi):,})"
                  if (b_lo is not None and b_hi is not None) else f"{c1['person_hours']:,}")
        proxy_str = f"{c1.get('proxy_person_hours', c1['person_hours']):,}"
        after_str = f"{aa} min ({ta})" if aa is not None else "Cut off (no path)"
        rez_str = f"{ra} min" if ra is not None else "Cut off (no path)"
        iso_str = f"{c3['people_isolated']:,}: {', '.join(c3['disconnected_settlements'])}" if c3["people_isolated"] else f"0 in bound (C2 T1 lost={c2['life_critical_people']:,}; 2,485 remain isolated for standard buses/sedans)"
        lines.append(
            f"| {label} | {ab} min ({tb}) → {after_str} | {rez_str} | {iso_str} | "
            f"{od_str} | {proxy_str} | "
            f"{c3['person_hours']:,} / {c3['p50']:,} ({c3['p10']:,}–{c3['p90']:,}) |"
        )
    lines.append("")
    lines.append(
        "> **C1 OD validation boundary:** Modelled; validated for internal consistency only; external validation requires "
        "AADT counts or mobile/ANPR OD from API Bulgaria / municipal sources (data gap). "
        "Gravity decay `β = 0.05 /min` (band `0.02–0.10`) is **Assumed**; through-traffic is not modelled (data gap)."
    )

    lines.extend([
        "",
        "## 2. S1 Duration Scenarios (Labelled Scenario, Not Reported) & Primary Sources",
        "",
        f"- **2-day scenario (`48 h`):** BNT (`{BNT_20230907_URL}`, 7 Sept 2023 15:33) reported verbatim: *\"The road from Sinemorets to Ahtopol is open. Construction of the temporary bridge between Tsarevo and Ahtopol is expected to start today, September 7. ... Within two days, metal bridge will be built on the main road between Tsarevo and Ahtopol\"*.",
        f"- **22-day scenario (`528 h`):** Official BTA / Road Infrastructure Agency bulletin (`{BTA_20230927_URL}`) stated verbatim: *\"...разрушения от наводненията в началото на септември мост на третокласния път III-9901 Царево – Ахтопол. Движението по него ще бъде пуснато на 27 септември т. г. до обяд. ... Трафикът ще преминава по новоизградения временен път – брод над река Изгревско дере.\"*",
        "- **Historical boundary:** The 26 Sept BTA/RIA release explicitly says transit towards Ahtopol would *no longer pass through Tsarevo* after the 27 Sept opening. An interim route therefore existed; its precise start time, geometry and vehicle restrictions are not established here. The modelled forestry tracks are a sensitivity bound, not that verified route. Neither 48 h nor 528 h establishes continuous historical isolation. Both are hypothetical fixed-closure stress tests, not observed loss estimates.",
        "",
        "| Scenario (2,500 veh/day assumed, occupancy 1.5) | C1 Base | C1 P10–P90 (P50) | C3 Base (people×h) | C3 P10–P90 (P50) | Isolated (standard vehicles) |",
        "|---|---:|---|---:|---|---:|",
    ])
    for label, c1b, c110, c150, c190, c3b, c310, c350, c390, iso_p in dur_rows:
        lines.append(f"| {label} | {c1b:,} | {c110:,}–{c190:,} ({c150:,}) | {c3b:,} | {c310:,}–{c390:,} ({c350:,}) | {iso_p:,} |")

    lines.extend([
        "",
        "### S1 Traffic Tornado (`1,000 / 2,500 / 5,000` veh/day assumed, standard-vehicle bound)",
        "",
        "| Traffic (veh/day) | C1 48 h Base (P10–P90) | C1 528 h Base (P10–P90) |",
        "|---:|---|---|",
    ])
    for vpd, b48, l48, h48, b528, l528, h528 in tornado_rows:
        lines.append(f"| {vpd:,} | {b48:,} ({l48:,}–{h48:,}) | {b528:,} ({l528:,}–{h528:,}) |")

    s2_c1 = s2_res["components"]["C1_detour_delay"]
    s2_c3 = s2_res["components"]["C3_isolation"]
    s2_c4 = s2_res["components"]["C4_service_outage"]
    s2_c5 = s2_res["components"]["C5_displacement"]

    lines.extend([
        "",
        "## 3. S2 Fire Scenario (`EMSR738`, CEMS-Derived 72 h Duration + NSI 2021 Bolyarovo Populations)",
        "",
        "- **Duration derived from CEMS Rapid Mapping image acquisitions (not a placeholder):**",
        "  - `DEL_PRODUCT` (Sentinel-2 `2024-07-18T09:05Z`, `4,846.6 ha`) → `DEL_MONIT01` (GeoEye-1 `2024-07-19T09:02Z`, `6,821.3 ha`, `24.0 h` = `P10`) → `DEL_MONIT02` (WorldView-3 `2024-07-21T09:11Z`, final `7,703.4 ha`, **`72.1 h` = active spread duration**) → `GRA_PRODUCT` (WorldView-3 `2024-07-26T08:50Z`, `7,703.4 ha`, `191.8 h` = `P90`). Context: EFFIS `#234291` started `2024-07-16T09:02Z`; Bolyarovo partial state of emergency declared `2024-07-17` (BTA). RIA DATEX II has no public July 2024 archive.",
        "- **Burnt-area reconciliation:** `7,709.57 ha` (`GRA_PRODUCT` polygon `area` sum) vs `7,703.4 ha` (CEMS `GRA 0` & `DEL 2` stats) vs `7,793 ha` (EFFIS `#234291`).",
        f"- **Missing OSM village populations filled from official NSI 2021 Census PDF (`{BOLYAROVO_NSI_URL}`, matched by EKATTE + settlement name inside Bolyarovo municipality):** Voden (`11658`: `273`), Sharkovo (`83051`: `77`), Gorska Polyana (`17097`: `50`), Kraynovo (`39356`: `21`), Strandzha (`69674`: `17`), Iglika (`32264`: `10`), plus OSM `Golyam Dervent` (`104`).",
        f"- **Against `data/burgas_south.json` (`27.35–28.00 E`):** `has_overlap = {s2_fp_bs.to_dict()['has_overlap']}` (`no_overlap`).",
        "- **End-to-end on `data/emsr738_yambol_burgas.json`:**",
        f"  - **Closed road edges:** {len(s2_fp_emsr.closed_edges)} edges (`affected_crossings`: `{s2_fp_emsr.affected_crossings}`)",
        f"  - **C1 Detour delay:** `{s2_c1['person_hours']}` person-h (`{s2_c1['status']}`)",
        f"  - **C3 Isolation (`72 h` base, `24–192 h` CEMS sensitivity):** {s2_c3['people_isolated']} people ({', '.join(s2_c3['disconnected_settlements'])}); Base `{s2_c3['person_hours']:,}` people×h, Median `P50 = {s2_c3['p50']:,}`, P10–P90 `{s2_c3['p10']:,}–{s2_c3['p90']:,}` (P50 > Base reflects the right-skewed `24 / 72 / 192 h` CEMS window).",
        f"  - **C4 Service outage:** {s2_c4['facilities_closed']} facilities (Base `{s2_c4['service_hours']}` service-h, `P50 = {s2_c4['p50']}`, P10–P90 `{s2_c4['p10']}–{s2_c4['p90']}`)",
        f"  - **C5 Displacement (inside footprint + 500 m buffer):** {s2_c5['places_affected']} settlements ({', '.join(s2_c5['places'])}) = **{s2_c5['population_displaced']} residents**, Base `{s2_c5['person_days']}` person-days (`P50 = {s2_c5['p50']}`, P10–P90 `{s2_c5['p10']}–{s2_c5['p90']}`).",
        f"  - **Data gaps:** `{s2_res['data_gaps']}`",
        "",
        "| S2 Tier | Threshold | Mapped facilities | Open facilities | People losing access | Isolated people |",
        "|---|---:|---:|---:|---:|---:|",
    ])
    for tier in s2_res["components"]["C2_access_loss"]["tiers"].values():
        lines.append(
            f"| {tier['label']} | {tier['threshold_min']:g} min | {tier['facility_count']} | {tier['open_facility_count']} | "
            f"{tier['people_losing_access']:,} | {tier['people_isolated']:,} |"
        )

    val = compute_backtest_validation()
    s1_val = val["s1_closed_edge_validation"]
    s2_val = val["s2_emsr738_validation"]
    sens = val["multi_assumption_sensitivity"]

    lines.extend([
        "",
        "## 4. Closed-Edge Precision / Recall & Ground-Truth Data Gaps",
        "",
        f"- **S1 (`Tsarevo 2023`):** Bundled fixture `{s1_val['fixture']}` (`roadworks_r02`) matches `{s1_val['predicted_crossings']}` against primary-source reported closures `{s1_val['reference_crossings']}` → Precision = `{s1_val['precision']:.2f}`, Recall = `{s1_val['recall']:.2f}` (`FN = {s1_val['false_negatives']}`). Data gaps: `{s1_val['data_gaps']}`.",
        f"- **S2 (`EMSR738`):** Modelled `{s2_val['modelled_closed_edges']}` closed road edges (`{s2_val['affected_crossings']}`). Closed-edge precision/recall is **Unknown** (`data_gaps = {s2_val['data_gaps']}`): no public July 2024 RIA DATEX II archive exists in the repository; no ground truth is fabricated.",
        "",
        "## 5. Multi-Assumption One-at-a-Time Sensitivity",
        "",
        "### A/B Repair Sequence Ledger (one assumption varied at a time, all others at defaults)",
        "",
        "| Parameter | Value | Lower-cost code | Opt 1 (EUR) | Opt 2 (EUR) | Opt 3 (EUR) |",
        "|---|---:|---|---:|---:|---:|",
    ])
    for row in sens["compare_one_at_a_time"]:
        lines.append(
            f"| `{row['parameter']}` | {row['value']:g} | `{row['lower_cost_code']}` | "
            f"{row['opt1_eur']:,} | {row['opt2_eur']:,} | {row['opt3_eur']:,} |"
        )

    lines.extend([
        "",
        "### S1 `costs.evaluate()` 48 h Standard-Vehicle Bound (one assumption varied at a time)",
        "",
        "| Parameter | Value | C1 (person-h) | C3 isolated (people) | C3 (people×h) |",
        "|---|---:|---:|---:|---:|",
    ])
    for row in sens["scenario_one_at_a_time"]:
        lines.append(
            f"| `{row['parameter']}` | {row['value']:g} | {row['c1_person_hours']:,} | "
            f"{row['c3_people_isolated']:,} | {row['c3_person_hours']:,} |"
        )

    lines.extend([
        "",
        "## Attribution",
        "- © European Union, Copernicus Emergency Management Service",
        "- © OpenStreetMap contributors (ODbL)",
        "",
    ])
    report = "\n".join(lines)
    out = ROOT / "docs" / "backtest.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report, encoding="utf-8")
    return report


if __name__ == "__main__":
    run_backtest()
    print("Wrote docs/backtest.md")
