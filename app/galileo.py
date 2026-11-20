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

from .geo import iso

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
    <certainty>Observed</certainty>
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
    """Build a mock CAP 1.2 alert (JSON + XML) for a confirmed incident."""
    t = sent_at or datetime.now(timezone.utc)
    expires = t + timedelta(hours=12)
    severity = "Severe" if people_isolated > 0 else "Moderate"
    headline = f"Confirmed {hazard} disruption at {crossing_name}"
    description = (
        f"Confirmed disruption at {crossing_name} ({incident_id}). "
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
        "cap_xml": xml_text,
    }


def eu_space_resilience_frontier(net=None) -> dict[str, Any]:
    """Structured EU Space & Civil Resilience metadata (Copernicus + Galileo prototype + routing)."""
    region_crossings = len(net.data["crossings"]) if net is not None else 74
    region_places = len(net.data["places"]) if net is not None else 21
    return {
        "mission": "European Space-Enabled Municipal & Civil Resilience Prototype",
        "eu_frameworks": [
            "Union Civil Protection Mechanism (UCPM) / ERCC context",
            "Copernicus Emergency Management Service (CEMS) & EFAS / GFM",
            "Galileo EWSS CAP 1.2 Mock Alert Channel Prototype (status=Test)",
        ],
        "architecture_layers": [
            {
                "layer": "1. Space Earth Observation & Hydrological Early Watch",
                "systems": ["Copernicus Sentinel-1 SAR (Global Flood Monitoring)", "EFAS / GloFAS Discharge Forecasts"],
                "danube_and_national_scope": (
                    "Flood/discharge screening along the Danube basin (Vidin, Lom, Oryahovo, Ruse, Silistra), "
                    "Black Sea coastal flash-flood basins (Burgas/Tsarevo), and Balkan mountain valleys (Gabrovo/Yantra)."
                ),
                "honesty_boundary": "Satellite revisit & processing latency (hours) is tracked separately from ms routing.",
            },
            {
                "layer": "2. Alert Output & Simulated Crew Trace Prototype",
                "systems": [
                    "Mock CAP 1.2 Alert Output Prototype (Galileo EWSS interface design)",
                    "Simulated Field Crew Map Traces (standard/unauthenticated GNSS placeholder)",
                ],
                "operational_role": (
                    "Demonstrates the alert output schema (CAP 1.2 status=Test XML) and map overlay pattern "
                    "without claiming active Galileo service reception or responder authentication."
                ),
                "honesty_boundary": (
                    "Prototype only (/v1/galileo/cap/{crossing}); Galileo does not provide road or damage data, "
                    "and browser geolocation does not verify GNSS constellation or authentication."
                ),
            },
            {
                "layer": "3. Shortest-Path Routing (A* / Dijkstra) & Conditional Indirect-Cost Engine",
                "systems": ["Admissible A* / Dijkstra Shortest-Time Router", "C1-C5 + VOC/CO2/Logistics Indirect Cost Model"],
                "active_pilot": {
                    "region": "burgas_south / gabrovo / emsr738",
                    "crossings_monitored": region_crossings,
                    "settlements_monitored": region_places,
                    "routing_note": (
                        "A* and Dijkstra compute identical shortest-path travel times; repair-sequence "
                        "comparisons are conditional on stated assumptions via POST /v1/costs/compare."
                    ),
                },
            },
        ],
        "future_design_targets": [
            {
                "id": "galileo-has-osnma",
                "name": "Galileo High Accuracy Service (HAS) & OSNMA Responder Authentication",
                "status": "future_design_target",
                "implemented": False,
                "note": "Requires compatible OSNMA GNSS receivers for cryptographic position proof during field checks (Baseline Section 7).",
            },
            {
                "id": "galileo-ewss-live",
                "name": "Operational Galileo Emergency Warning Satellite Service (EWSS)",
                "status": "future_design_target",
                "implemented": False,
                "note": "EWSS remains under EU preparation; currently only a non-operational mock CAP 1.2 XML prototype is generated.",
            },
            {
                "id": "eu-cer-2022-2557",
                "name": "EU Directive 2022/2557 (CER Directive) Critical Entity Resilience Reporting",
                "status": "future_design_target",
                "implemented": False,
                "note": "Targeted regulatory alignment for municipal/national resilience reporting; not verified as compliant.",
            },
        ],
        "corridors": [
            {
                "id": "EU-BG-DANUBE",
                "name": "Danube Floodplain Early-Watch Corridor (Vidin–Ruse–Silistra)",
                "space_feed": "EFAS / GloFAS river-level thresholds + Copernicus GFM",
                "status": "early_watch_architecture",
                "economic_focus": "Pre-disaster indirect diversion screening before ferry/bridge closure",
            },
            {
                "id": "EU-BG-BLACKSEA-S1",
                "name": "South Black Sea Flash-Flood Corridor (Tsarevo: II-99 vs III-9901)",
                "space_feed": "Copernicus Sentinel-1 + Meteoalarm + simulated crew trace prototype",
                "status": "active_pilot_case_study",
                "economic_focus": "Shortest-path detour (+106.3 km vs +7.54 km bypass) conditional sequence ledger",
            },
            {
                "id": "EU-BG-YANTRA-NACH",
                "name": "Gabrovo / Yantra Repair-Order Model (187 Flooded Sections)",
                "space_feed": "Copernicus Flood Mask + OSM Space Syntax NACH",
                "status": "active_regional_model",
                "economic_focus": "Greedy/weighted restoration priority P_s = (w1*dL + w2*dA + w3*NACH) / effort",
            },
        ],
    }
