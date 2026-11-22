"""Galileo EWSS / OSNMA design prototype (WP7, Technical Proposal Section 7).

Honesty boundary:
- Galileo does NOT provide road-closure or traffic data.
- Browser geolocation does not verify which GNSS constellation or OSNMA authentication was used.
- Galileo Emergency Warning Satellite Service (EWSS) is under preparation and NOT operational;
  this module generates a mock Common Alerting Protocol (CAP 1.2) message from confirmed
  incidents to demonstrate the alert-output interface only.
"""
from __future__ import annotations

import html
from datetime import datetime, timedelta, timezone
from typing import Any

from . import config
from .geo import iso

def space_feed_summary() -> str:
    """Report Copernicus/GFM feed support strictly from live configuration."""
    if config.FLOOD_EXTENT_URL.strip():
        return "Copernicus CEMS/EFFIS products + configured GFM Sentinel-1 flood extent"
    return "Copernicus CEMS/EFFIS products (+ GFM Sentinel-1 when FLOOD_EXTENT_URL is configured)"


CAP_XML_TEMPLATE = """<?xml version="1.0" encoding="UTF-8"?>
<alert xmlns="urn:oasis:names:tc:emergency:cap:1.2">
  <identifier>{identifier}</identifier>
  <sender>resilience-watch-prototype@example.invalid</sender>
  <sent>{sent}</sent>
  <status>Test</status>
  <msgType>Alert</msgType>
  <scope>Public</scope>
  <note>DESIGN PROTOTYPE ONLY — Mock CAP 1.2 payload for Galileo EWSS output channel (not an operational alert).</note>
  <info>
    <category>Transport</category>
    <event>{event}</event>
    <urgency>Immediate</urgency>
    <severity>{severity}</severity>
    <certainty>Possible</certainty>
    <expires>{expires}</expires>
    <headline>{headline}</headline>
    <description>{description}</description>
    <area>
      <areaDesc>{area_desc}</areaDesc>
      <circle>{lat},{lon} {radius_km}</circle>
    </area>
  </info>
</alert>"""


def mock_cap_alert(
    *,
    incident_id: str,
    crossing_name: str,
    lat: float,
    lon: float,
    people_isolated: int = 0,
    people_losing_access: int = 0,
    hazard: str = "flood",
    sent_at: datetime | None = None,
    radius_km: float = 5.0,
) -> dict[str, Any]:
    """Build a mock CAP 1.2 alert (JSON + XML) for a what-if closure: modelled impact, not an observed event."""
    t = sent_at or datetime.now(timezone.utc)
    expires = t + timedelta(hours=12)
    severity = "Severe" if people_isolated > 0 else "Moderate"
    headline = f"Modelled {hazard} disruption scenario at {crossing_name}"
    description = (
        f"What-if closure of {crossing_name} ({incident_id}). "
        f"Modelled impact: {people_isolated} residents cut off from life-critical care; "
        f"{people_losing_access} losing 30-min access. "
        f"Mock Galileo EWSS CAP prototype — verify via official civil-protection channels."
    )
    xml_text = CAP_XML_TEMPLATE.format(
        identifier=html.escape(f"RW-MOCK-{incident_id}"),
        sent=html.escape(iso(t) or ""),
        event=html.escape(f"{hazard.title()} road/bridge closure"),
        severity=html.escape(severity),
        expires=html.escape(iso(expires) or ""),
        headline=html.escape(headline),
        description=html.escape(description),
        area_desc=html.escape(crossing_name),
        lat=f"{lat:.5f}",
        lon=f"{lon:.5f}",
        radius_km=f"{radius_km:.1f}",
    )
    return {
        "prototype_only": True,
        "operational": False,
        "galileo_service": "EWSS (Emergency Warning Satellite Service — under preparation, mock output)",
        "osnma_field_auth": "unverified (browser/standard GNSS; requires OSNMA receiver for cryptographic position proof)",
        "cap_status": "Test",
        "identifier": f"RW-MOCK-{incident_id}",
        "sent": iso(t),
        "expires": iso(expires),
        "severity": severity,
        "headline": headline,
        "description": description,
        "area": {"desc": crossing_name, "lat": round(lat, 5), "lon": round(lon, 5), "radius_km": radius_km},
        "space_feed": space_feed_summary(),
        "cap_xml": xml_text,
    }
