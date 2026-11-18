"""Backtest, road-completeness sensitivity, and S1/S2 validation pack (WP6).

Usage:
    py -3 scripts/backtest.py
Writes docs/backtest.md.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import costs, network
from app.hazard_adapters import fire, flood
from app.sources import datex


def run_backtest() -> str:
    net_bs = network.load()
    net_all = network.load(ROOT / "data" / "burgas_south_all_roads.json")
    net_emsr = network.load_region("emsr738")

    # 1. S1 physical check: DATEX II 2023-09-15 fixture
    fixture_path = ROOT / "data" / "fixtures" / "datex_20230915_roadworks_r02.xml"
    raw = fixture_path.read_bytes()
    txt = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8")
    now = datetime(2023, 9, 15, 12, tzinfo=timezone.utc)
    sigs = datex.records(txt, "roadworks_r02", net_bs, now, "datex_20230915_roadworks_r02.xml")
    datex_crossings = sorted({cid for s in sigs if s["kind"] != "planned" for cid in s["crossings"]})

    # 2. S1 indirect-cost baseline (split C1 vs C3, 48h emergency window & 528h temporary bypass window)
    s1_fp = flood.from_closures(
        net_bs,
        ["X045", "X027"],
        event_id="S1-TSAREVO-2023",
        observed_at=datetime(2023, 9, 5, 12, tzinfo=timezone.utc),
        source="CEMS EMSR693 reason text + RIA/BNT reports (X045) & DATEX II 2023-09-15 (X027)",
        duration_hours=48.0,
        p10_hours=24.0,
        p90_hours=96.0,
        duration_source="48 h emergency-response anchor (temporary bridge announced ~7 Sept 2023)",
    )
    s1_48h = costs.evaluate(net_bs, s1_fp, hours=48.0, journeys=2500, occupancy=1.5, seasonal_multiplier=1.0)
    s1_528h = costs.evaluate(net_bs, s1_fp, hours=528.0, journeys=2500, occupancy=1.5, seasonal_multiplier=1.0)

    # 3. Road-completeness sensitivity (unclassified+ vs tracks+local roads)
    target_ways = {net_bs.edges[ei]["way"] for cid in ("X045", "X027") for ei in net_bs.crossings[cid]["edges"]}
    all_road_edges = frozenset(i for i, e in enumerate(net_all.edges) if e["way"] in target_ways)
    s1_all_48h = costs.evaluate(net_all, closed_edges=all_road_edges, hours=48.0, journeys=2500, occupancy=1.5)

    # 4. S1 one-at-a-time sensitivity table (split C1 vs C3)
    sens_cases = [
        ("Duration 24 h (1 day)", dict(hours=24.0, journeys=2500, occupancy=1.5, seasonal_multiplier=1.0)),
        ("Duration 48 h (base, announcement)", dict(hours=48.0, journeys=2500, occupancy=1.5, seasonal_multiplier=1.0)),
        ("Duration 528 h (22 days to 27 Sept bypass)", dict(hours=528.0, journeys=2500, occupancy=1.5, seasonal_multiplier=1.0)),
        ("Traffic 1,000 veh/day (48 h)", dict(hours=48.0, journeys=1000, occupancy=1.5, seasonal_multiplier=1.0)),
        ("Traffic 5,000 veh/day (48 h)", dict(hours=48.0, journeys=5000, occupancy=1.5, seasonal_multiplier=1.0)),
        ("Seasonal multiplier 2.5x (48 h)", dict(hours=48.0, journeys=2500, occupancy=1.5, seasonal_multiplier=2.5)),
        ("Occupancy 1.2 (48 h)", dict(hours=48.0, journeys=2500, occupancy=1.2, seasonal_multiplier=1.0)),
        ("Occupancy 2.5 (48 h)", dict(hours=48.0, journeys=2500, occupancy=2.5, seasonal_multiplier=1.0)),
    ]
    sens_rows = []
    for label, kw in sens_cases:
        res = costs.evaluate(net_bs, s1_fp, **kw)
        c1r = res["components"]["C1_detour_delay"]
        c3r = res["components"]["C3_isolation"]
        sens_rows.append((label, c1r["p10"], c1r["p50"], c1r["p90"], c3r["p10"], c3r["p50"], c3r["p90"], c3r["people_isolated"]))

    # 5. S2 EMSR738 fire end-to-end on Geofabrik Yambol-Burgas extract + no-overlap check on burgas_south
    emsr_payload = json.loads((ROOT / "data" / "replay" / "emsr738_fire.json").read_text(encoding="utf-8"))
    s2_fp_bs = fire.from_replay(net_bs, emsr_payload)
    s2_fp_emsr = fire.from_replay(net_emsr, emsr_payload)
    s2_res = costs.evaluate(net_emsr, s2_fp_emsr, traffic_mode="road_class_default", seasonal_multiplier=1.0)

    c1_b = s1_48h["components"]["C1_detour_delay"]
    c3_b = s1_48h["components"]["C3_isolation"]
    c1_a = s1_all_48h["components"]["C1_detour_delay"]
    c3_a = s1_all_48h["components"]["C3_isolation"]

    lines = [
        "# Backtest, Validation, and Sensitivity Report (WP6)",
        "",
        "Generated automatically by `scripts/backtest.py` from bundled replay fixtures and Geofabrik Bulgaria OSM extracts.",
        "",
        "## 1. S1 Modelled vs Reported Facts (Tsarevo Flood, Sept 2023)",
        "",
        "**Evidence for closed crossings in S1:**",
        f"- **`X027` (Road 99 bridge over Kitenska river):** Observed in archived RIA DATEX II fixture "
        f"`data/fixtures/datex_20230915_roadworks_r02.xml` (record `e112dbae67649aedcb8982d3edb95e95`, "
        f"`2023-09-04` to `2023-10-06`, >12 t restriction after rain/flood damage; matched `{datex_crossings}`).",
        "- **`X045` (Road III-9901 bridge near Tsarevo / Nestinarka / Izgrevsko dere):** NOT in `roadworks_r02.xml` "
        "(full closures are published in `roadworks_r01` / emergency bulletins); evidenced by CEMS EMSR693 activation "
        "reason text (*\"The main road Tsarevo - Sinemoretz is closed\"*) and public RIA / BNT / BGonAir / Za Istinata reports "
        "confirming collapse on 5 Sept 2023.",
        "",
        "| Dimension | Modelled (unclassified+ extract) | Modelled (+tracks & local roads) | Reported (EMSR693 / RIA / BNT / BGonAir) |",
        "|---|---|---|---|",
        f"| Cut-off settlements | 4: {', '.join(c3_b['disconnected_settlements'])} ({c3_b['people_isolated']:,} residents) | 0 isolated | Ahtopol, Varvara, Sinemorets, Rezovo cut off (Rezovo lies south of extract bbox `42.0 N`); Brodilovo also hit with flood/access disruptions; interior forestry dirt tracks used for 4x4/emergency transit |",
        f"| C1 detour delay (48 h, 2,500 veh/day assumed) | {c1_b['person_hours']:,} person-h (P10–P90: {c1_b['p10']:,}–{c1_b['p90']:,}; max detour {c1_b['max_detour_min']} min on X027, X045 severed) | {c1_a['person_hours']:,} person-h (P10–P90: {c1_a['p10']:,}–{c1_a['p90']:,}; max detour {c1_a['max_detour_min']} min) | Heavy (>12 t) traffic banned at Kitenska bridge (`X027`); light traffic diverted onto forest/local tracks where passable |",
        f"| C3 wall-clock isolation (48 h vs 22 days) | 48 h: {c3_b['person_hours']:,} people×h (P10–P90: {c3_b['p10']:,}–{c3_b['p90']:,})<br>528 h: {s1_528h['components']['C3_isolation']['person_hours']:,} people×h | 0 people×h (if tracks are passable) | Temporary metal bridge plans announced ~7 Sept (~48 h); temporary two-way bypass ford (`временен обходен път – брод`) opened ~27 Sept 2023 (~22 days / 528 h) |",
        "| Direct vs indirect cost | Indirect person-hours only (not EUR/BGN) | Indirect person-hours only | Eco-ministry ~BGN 38M direct damage (different quantity; never compared directly) |",
        "",
        "## 2. S1 Service-Access Tiers (Tier 1 / 2 / 3 on `burgas_south.json`, 48 h)",
        "",
        "| Tier | Threshold | Mapped facilities | Open facilities | People losing access | Isolated people |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for tier in s1_48h["components"]["C2_access_loss"]["tiers"].values():
        lines.append(
            f"| {tier['label']} | {tier['threshold_min']:g} min | {tier['facility_count']} | {tier['open_facility_count']} | "
            f"{tier['people_losing_access']:,} | {tier['people_isolated']:,} |"
        )

    lines.extend([
        "",
        "## 3. S1 Sensitivity Analysis (Split C1 Detour vs C3 Isolation)",
        "",
        "C1 (active vehicle detour person-hours) and C3 (wall-clock isolation people × hours, including nights) are reported separately and never summed.",
        "",
        "| Case | C1 P10 | C1 P50 | C1 P90 | C3 P10 | C3 P50 | C3 P90 | Isolated people |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ])
    for label, c1_10, c1_50, c1_90, c3_10, c3_50, c3_90, iso_p in sens_rows:
        lines.append(f"| {label} | {c1_10:,} | {c1_50:,} | {c1_90:,} | {c3_10:,} | {c3_50:,} | {c3_90:,} | {iso_p:,} |")

    s2_c1 = s2_res["components"]["C1_detour_delay"]
    s2_c3 = s2_res["components"]["C3_isolation"]
    s2_c4 = s2_res["components"]["C4_service_outage"]
    s2_c5 = s2_res["components"]["C5_displacement"]

    lines.extend([
        "",
        "## 4. S2 Fire Scenario End-to-End (`EMSR738`, Gorska Polyana, Yambol Region, July 2024)",
        "",
        "- **Extent & area reconciliation:**",
        "  - CEMS list `centroid` metadata reads `POINT (27.794037 42.024048)` (erroneous coastal point), whereas `EMSR738` `record.extent` / `AOI01` spans `26.801212–27.032978 E, 41.974487–42.161941 N`.",
        f"  - Polygon `area` attribute sum in `GRA_PRODUCT` (`data/replay/emsr738_fire.json`): **{emsr_payload['total_burnt_ha_reported']} ha** (40 polygons).",
        "  - CEMS `GRA_PRODUCT` & `DEL_MONIT02` published stats (`Burnt area`): **7,703.4 ha** (`-6.2 ha` / `-0.08%`, matching sum of affected land-use classes; `record.stats.max_extent` = `8,585.9 ha`).",
        "  - EFFIS NRT burnt-area API (`id=234291`, `Ямбол / Болярово`, `firedate 2024-07-16`): **7,793 ha** (`+1.16%` vs CEMS `7,703.4 ha`).",
        f"- **Against `data/burgas_south.json` (`27.35–28.00 E`):** `has_overlap = {s2_fp_bs.to_dict()['has_overlap']}` (`no_overlap`).",
        f"- **End-to-end against `data/emsr738_yambol_burgas.json` (Geofabrik extract `41.90–42.54 N, 26.68–28.02 E`):**",
        f"  - **Closed road edges:** {len(s2_fp_emsr.closed_edges)} edges (`affected_crossings`: `{s2_fp_emsr.affected_crossings}`)",
        f"  - **C1 Detour delay (`road_class_default` assumed, 600 veh/day):** {s2_c1['person_hours']} person-h (`status={s2_c1['status']}`, all 18 matched edges severed in `unclassified+` graph)",
        f"  - **C3 Isolation (Tier 1):** {s2_c3['people_isolated']} known residents (`{s2_c3['person_hours']:,}` people×h; P10–P90 `{s2_c3['p10']:,}`–`{s2_c3['p90']:,}`; disconnected: {', '.join(s2_c3['disconnected_settlements'])})",
        f"  - **C4 Service outage:** {s2_c4['facilities_closed']} facilities ({s2_c4['service_hours']} service-h, P10–P90 `{s2_c4['p10']}`–`{s2_c4['p90']}`)",
        f"  - **C5 Displacement:** {s2_c5['places_affected']} settlements inside footprint ({', '.join(s2_c5['places'])}); OSM population = {s2_c5['population_displaced']} (`data_gaps` flag missing OSM population tags; CEMS GRA stats estimate `100` affected)",
        "",
        "| S2 Tier | Threshold | Mapped facilities | Open facilities | People losing access | Isolated people |",
        "|---|---:|---:|---:|---:|---:|",
    ])
    for tier in s2_res["components"]["C2_access_loss"]["tiers"].values():
        lines.append(
            f"| {tier['label']} | {tier['threshold_min']:g} min | {tier['facility_count']} | {tier['open_facility_count']} | "
            f"{tier['people_losing_access']:,} | {tier['people_isolated']:,} |"
        )
    if s2_res["data_gaps"]:
        lines.extend(["", "**S2 Data Gaps:**"] + [f"- {g}" for g in s2_res["data_gaps"]])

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
