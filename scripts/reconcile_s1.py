"""Produce the single reconciled S1 scenario table directly from the road graph and cost engine (A2)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import costs, network
from app.hazard_adapters import flood

SCENARIOS: tuple[tuple[str, list[str]], ...] = (
    ("X027", ["X027"]),
    ("X045", ["X045"]),
    ("X027+X045", ["X027", "X045"]),
)


def build_s1_table() -> dict[str, Any]:
    """Evaluate X027, X045 and X027+X045 on burgas_south_rezovo with identical API parameters."""
    base = network.load()
    net = network.load_region("burgas_south_rezovo")
    rows: list[dict[str, Any]] = []
    for label, cids in SCENARIOS:
        mapped = network.region_crossings(base, "burgas_south_rezovo", net, cids)
        fp = flood.from_closures(net, mapped, event_id=",".join(cids), duration_hours=24.0)
        res = costs.evaluate(
            net,
            fp,
            hours=24.0,
            journeys=2500.0,
            occupancy=1.5,
            traffic_mode="user",
        )
        c1 = res["components"]["C1_detour_delay"]
        c3 = res["components"]["C3_isolation"]
        rows.append({
            "scenario": label,
            "crossings": cids,
            "mapped_crossings": mapped,
            "c1_person_hours": c1["person_hours"],
            "missed_trips_per_day": c1.get("blocked_journeys_per_day"),
            "isolated_people": c3["people_isolated"],
            "unserved_demand": c1.get("unserved_demand"),
            "c1_method": c1.get("c1_method"),
        })
    return {
        "region": "burgas_south_rezovo",
        "scope_note": "Includes Rezovo (2,485 residents isolated on X045 vs 2,415 on base burgas_south without Rezovo).",
        "assumptions": {
            "hours": 24.0,
            "journeys_per_day": 2500.0,
            "occupancy": 1.5,
            "traffic_mode": "user",
        },
        "rows": rows,
    }


def format_table(data: dict[str, Any]) -> str:
    lines = [
        f"Region: {data['region']} | Assumptions: 24h, 2500 journeys/day, occupancy 1.5, traffic_mode=user",
        f"Scope: {data['scope_note']}",
        "Scenario | Mapped | C1 person-h | Missed trips/d | Isolated | Unserved | Method",
    ]
    for r in data["rows"]:
        lines.append(
            f"{r['scenario']} | {','.join(r['mapped_crossings'])} | {r['c1_person_hours']} | "
            f"{r['missed_trips_per_day']} | {r['isolated_people']} | {r['unserved_demand']} | {r['c1_method']}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the reconciled S1 indirect-cost table.")
    parser.add_argument("--json", action="store_true", help="Emit JSON output.")
    args = parser.parse_args(argv)
    data = build_s1_table()
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(format_table(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
