"""Tests for section 11 claim boundaries (D1) and S1 reconciliation (A2)."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from app import config, galileo

ROOT = Path(__file__).resolve().parent.parent

CONFIDENCE_INTERVAL_RE = re.compile(r"(?<!not a )confidence interval")

BANNED_PHRASES = (
    "we process sentinel imagery",
    "real-time satellite monitoring",
    "ai predicts",
    "machine learning",
    "trained model",
    "gdpr compliant",
    "cer compliant",
    "operational galileo",
)


def test_d1_space_feed_depends_on_flood_extent_url(monkeypatch):
    monkeypatch.setattr(config, "FLOOD_EXTENT_URL", "")
    assert (
        galileo.space_feed_summary()
        == "Copernicus CEMS/EFFIS products (+ GFM Sentinel-1 when FLOOD_EXTENT_URL is configured)"
    )
    cap_off = galileo.mock_cap_alert(
        incident_id="CAP-X027",
        crossing_name="Test Bridge",
        lat=42.22,
        lon=27.77,
    )
    assert cap_off["space_feed"] == galileo.space_feed_summary()

    monkeypatch.setattr(config, "FLOOD_EXTENT_URL", "https://example.org/gfm.geojson")
    assert (
        galileo.space_feed_summary()
        == "Copernicus CEMS/EFFIS products + configured GFM Sentinel-1 flood extent"
    )
    cap_on = galileo.mock_cap_alert(
        incident_id="CAP-X027",
        crossing_name="Test Bridge",
        lat=42.22,
        lon=27.77,
    )
    assert cap_on["space_feed"] == galileo.space_feed_summary()
    assert cap_on["space_feed"] != cap_off["space_feed"]


def test_d1_no_banned_claims_in_product_strings():
    assert CONFIDENCE_INTERVAL_RE.search("this is a confidence interval") is not None
    assert CONFIDENCE_INTERVAL_RE.search("this is not a confidence interval") is None

    targets = list((ROOT / "app").rglob("*.py")) + [
        ROOT / "app" / "static" / "app.js",
        ROOT / "app" / "static" / "index.html",
        ROOT / "README.md",
    ]
    hits = []
    for path in targets:
        text = path.read_text(encoding="utf-8").lower()
        for phrase in BANNED_PHRASES:
            if phrase in text:
                hits.append(f"{path.relative_to(ROOT)}: {phrase}")
        if CONFIDENCE_INTERVAL_RE.search(text):
            hits.append(f"{path.relative_to(ROOT)}: confidence interval")
    assert hits == []


def test_a2_reconcile_s1_matches_api_and_labels_scope(client):
    from scripts import reconcile_s1

    table = reconcile_s1.build_s1_table()
    assert table["region"] == "burgas_south_rezovo"
    assert "2,485" in table["scope_note"] and "2,415" in table["scope_note"]

    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "reconcile_s1.py"), "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    cli_data = json.loads(proc.stdout)
    assert cli_data == table
    assert len(table["rows"]) == 3

    for row in table["rows"]:
        resp = client.post(
            "/v1/costs/scenario",
            json={
                "region": "burgas_south_rezovo",
                "crossings": row["crossings"],
                "hours": 24,
                "journeys": 2500,
                "occupancy": 1.5,
                "traffic_mode": "user",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        c1 = body["components"]["C1_detour_delay"]
        c3 = body["components"]["C3_isolation"]
        assert c1["person_hours"] == row["c1_person_hours"]
        assert c1.get("blocked_journeys_per_day") == row["missed_trips_per_day"]
        assert c3["people_isolated"] == row["isolated_people"]
        assert c1.get("unserved_demand") == row["unserved_demand"]
        assert c1.get("c1_method") == row["c1_method"]


def test_a2_no_unserved_demand_wording_guard(client):
    targets = list((ROOT / "app").rglob("*.py")) + [
        ROOT / "app" / "static" / "app.js",
        ROOT / "app" / "static" / "index.html",
    ]
    for path in targets:
        assert "no unserved demand" not in path.read_text(encoding="utf-8").lower()

    for crossings in (["X045"], ["X027", "X045"]):
        resp = client.post(
            "/v1/costs/scenario",
            json={
                "region": "burgas_south_rezovo",
                "crossings": crossings,
                "hours": 24,
                "journeys": 2500,
                "occupancy": 1.5,
                "traffic_mode": "user",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        c1 = body["components"]["C1_detour_delay"]
        c3 = body["components"]["C3_isolation"]
        assert (c1.get("blocked_journeys_per_day") or 0) > 0 or c3["people_isolated"] > 0
        assert "no unserved demand" not in json.dumps(body).lower()
        assert c1.get("unserved_demand") != "none"
