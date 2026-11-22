"""Tests for section 11 claim boundaries (D1) and S1 reconciliation (A2)."""
from __future__ import annotations

import re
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
