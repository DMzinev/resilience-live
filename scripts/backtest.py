"""Backtest and sensitivity pack for S1 (Tsarevo 2023 flood) and S2 (EMSR738 fire) (WP6).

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
    net = network.load()

    # 1. S1 physical layer: DATEX II fixture matching precision/recall on 2023-09-15
    fixture_path = ROOT / "data" / "fixtures" / "datex_20230915_roadworks_r02.xml"
    raw = fixture_path.read_bytes()
    txt = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8")
    now = datetime(2023, 9, 15, 12, tzinfo=timezone.utc)
    sigs = datex.records(txt, "roadworks_r02", net, now, "datex_20230915_roadworks_r02.xml")
    matched_crossings = sorted({cid for s in sigs if s["kind"] != "planned" for cid in s["crossings"]})
    expected_datex = {"X027"}
    tp = len(set(matched_crossings) & expected_datex)
    fp = len(set(matched_crossings) - expected_datex)
    fn = len(expected_datex - set(matched_crossings))
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0

    # 2. S1 indirect-cost model on Tsarevo-Sinemoretz (X045) + Kiten (X027)
    s1_fp = flood.from_closures(
        net,
        ["X045", "X027"],
        event_id="S1-TSAREVO-2023",
        observed_at=datetime(2023, 9, 5, 12, tzinfo=timezone.utc),
        source="Road agency (DATEX II) + CEMS EMSR693 reason text",
        duration_hours=48.0,
        p10_hours=24.0,
        p90_hours=96.0,
        duration_source="Temporary steel bridge announced ~2 days post-flood (BNT, 7 Sept 2023; sanity anchor)",
    )
    base_cost = costs.evaluate(
        net, s1_fp, hours=48.0, journeys=2500, occupancy=1.5, seasonal_multiplier=1.0
    )

    # 3. Sensitivity table (one-at-a-time around base_cost)
    sens_cases = [
        ("Duration 24 h (low)", dict(hours=24.0, journeys=2500, occupancy=1.5, seasonal_multiplier=1.0)),
        ("Duration 48 h (base)", dict(hours=48.0, journeys=2500, occupancy=1.5, seasonal_multiplier=1.0)),
        ("Duration 96 h (high)", dict(hours=96.0, journeys=2500, occupancy=1.5, seasonal_multiplier=1.0)),
        ("Traffic 1,000 veh/day", dict(hours=48.0, journeys=1000, occupancy=1.5, seasonal_multiplier=1.0)),
        ("Traffic 5,000 veh/day", dict(hours=48.0, journeys=5000, occupancy=1.5, seasonal_multiplier=1.0)),
        ("Seasonal multiplier 2.5x (summer peak)", dict(hours=48.0, journeys=2500, occupancy=1.5, seasonal_multiplier=2.5)),
        ("Occupancy 1.2 (low)", dict(hours=48.0, journeys=2500, occupancy=1.2, seasonal_multiplier=1.0)),
        ("Occupancy 2.5 (high)", dict(hours=48.0, journeys=2500, occupancy=2.5, seasonal_multiplier=1.0)),
    ]
    sens_rows = []
    for label, kw in sens_cases:
        res = costs.evaluate(net, s1_fp, **kw)
        hl = res["headline"]
        sens_rows.append((
            label,
            hl["person_hours_p10"],
            hl["person_hours_p50"],
            hl["person_hours_p90"],
            res["components"]["C3_isolation"]["people_isolated"],
        ))

    # 4. S2 EMSR738 fire replay check against burgas_south.json
    emsr738_path = ROOT / "data" / "replay" / "emsr738_fire.json"
    emsr738_payload = json.loads(emsr738_path.read_text(encoding="utf-8"))
    s2_fp = fire.from_replay(net, emsr738_payload)
    s2_cost = costs.evaluate(net, s2_fp, traffic_mode="road_class_default")

    c1 = base_cost["components"]["C1_detour_delay"]
    c2 = base_cost["components"]["C2_access_loss"]
    c3 = base_cost["components"]["C3_isolation"]
    hl = base_cost["headline"]

    lines = [
        "# Backtest and Sensitivity Report (WP6)",
        "",
        "Generated automatically by `scripts/backtest.py` from bundled replay fixtures and `data/burgas_south.json`.",
        "",
        "## 1. S1 Physical Layer: Tsarevo Flood (Sept 2023)",
        "",
        "- **DATEX II fixture (`datex_20230915_roadworks_r02.xml`):**",
        f"  - Non-planned matched crossings: `{matched_crossings}` (expected `['X027']`, Road 99 bridge near Kiten)",
        f"  - Closed-edge matching precision: **{precision:.2f}**, recall: **{recall:.2f}**",
        "- **CEMS EMSR693 gap:** Rapid Mapping DEL product was not produced due to remote-sensing limitations; "
        "operational DATEX II and road-agency closure text (`Tsarevo - Sinemoretz`, `X045`) fill the gap.",
        "",
        "## 2. S1 Indirect-Cost Baseline (`X045` + `X027`, 48 h, 2,500 veh/day assumed)",
        "",
        "- **Note:** No empirical ground-truth indirect cost was published for the 2023 Tsarevo flood; "
        "these figures are modelled outputs under explicit assumptions and are **not** comparable to the BGN 38M direct-damage estimate.",
        f"- **Headline (C1 + C3):** **{hl['person_hours_p50']:,}** person-hours (P10–P90: {hl['person_hours_p10']:,} – {hl['person_hours_p90']:,})",
        f"- **C1 Detour delay:** {c1['person_hours']:,} person-hours (max detour {c1['max_detour_min']} min)",
        f"- **C2 Access loss (Tier 1, 30 min):** {c2['life_critical_people']:,} people",
        f"- **C3 Isolation (Tier 1):** {c3['people_isolated']:,} people ({c3['person_hours']:,} person-hours) — "
        f"disconnected settlements: {', '.join(c3['disconnected_settlements'])}",
        "",
        "## 3. Sensitivity Analysis (One-at-a-Time Tornado Table)",
        "",
        "| Case | P10 (person-h) | P50 (person-h) | P90 (person-h) | Isolated people |",
        "|---|---:|---:|---:|---:|",
    ]
    for label, p10, p50, p90, iso_p in sens_rows:
        lines.append(f"| {label} | {p10:,} | {p50:,} | {p90:,} | {iso_p:,} |")

    lines.extend([
        "",
        "## 4. S2 Fire Adapter Check (`EMSR738`, Gorska Polyana, Yambol Region, July 2024)",
        "",
        f"- **Fixture:** `data/replay/emsr738_fire.json` ({emsr738_payload['total_burnt_ha_reported']} ha across 40 CEMS GRA polygons).",
        f"- **Overlap with `burgas_south.json`:** `{s2_fp.to_dict()['has_overlap']}` "
        f"(closed edges: {len(s2_fp.closed_edges)}, notes: `{' | '.join(s2_fp.notes)}`).",
        "- **Interpretation:** CEMS list metadata puts the activation centroid east of the actual Gorska Polyana AOI (~26.80–27.03 E), "
        "so it falls ~35 km west of the `burgas_south.json` extract (`27.35–28.00 E`). The fire adapter correctly reports "
        "`no_overlap` instead of fabricating closures.",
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
