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
    """Structured EU Space & Civil Resilience Frontier architecture (Copernicus + Galileo + A* Economics)."""
    region_crossings = len(net.data["crossings"]) if net is not None else 74
    region_places = len(net.data["places"]) if net is not None else 21
    return {
        "mission": "European Space-Enabled Municipal & Civil Resilience Frontier",
        "eu_frameworks": [
            "Union Civil Protection Mechanism (UCPM) / ERCC",
            "Copernicus Emergency Management Service (CEMS) & EFAS / GFM",
            "Galileo OSNMA & Emergency Warning Satellite Service (EWSS / CAP 1.2)",
            "EU Directive 2022/2557 on the Resilience of Critical Entities (CER)",
        ],
        "architecture_layers": [
            {
                "layer": "1. Space Earth Observation & Hydrological Early Watch",
                "systems": ["Copernicus Sentinel-1 SAR (Global Flood Monitoring)", "EFAS / GloFAS Discharge Forecasts"],
                "danube_and_national_scope": (
                    "Early water-level anomaly screening along the Danube basin (Vidin, Lom, Oryahovo, Ruse, Silistra), "
                    "Black Sea coastal flash-flood basins (Burgas/Tsarevo), and Balkan mountain valleys (Gabrovo/Yantra) "
                    "so direct asset damage checks trigger pre-emptive indirect opportunity-cost modelling."
                ),
                "honesty_boundary": "Satellite revisit & processing latency (hours) is reported separately from ms routing.",
            },
            {
                "layer": "2. Galileo GNSS Positioning & Sovereign Warning Channel",
                "systems": ["Galileo High Accuracy / OSNMA (design target)", "Galileo EWSS CAP 1.2 Alert Output"],
                "operational_role": (
                    "Links emergency engineer crew locations and temporary pontoon/bypass opening milestones "
                    "to live rerouting graphs; emits mock CAP 1.2 alerts for cut-off settlements."
                ),
                "honesty_boundary": "EWSS & browser-side OSNMA verification remain design prototypes (/v1/galileo/cap/{crossing}).",
            },
            {
                "layer": "3. A* Shortest-Route & Indirect Opportunity-Cost Engine",
                "systems": ["Admissible A* Haversine Router", "C1-C5 + VOC/CO2/Logistics Indirect Economics"],
                "active_pilot": {
                    "region": "burgas_south / gabrovo / emsr738",
                    "crossings_monitored": region_crossings,
                    "settlements_monitored": region_places,
                    "optimal_sequence_rule": (
                        "Option 3 (1-day temporary bypass on Road B followed by Road A repair) "
                        "minimizes hospital isolation and total indirect economic loss."
                    ),
                },
            },
        ],
        "corridors": [
            {
                "id": "EU-BG-DANUBE",
                "name": "Danube Floodplain Early-Watch Corridor (Vidin–Ruse–Silistra)",
                "space_feed": "EFAS / GloFAS river-level thresholds + Copernicus GFM",
                "status": "early_watch_architecture",
                "economic_focus": "Pre-disaster indirect diversion cost before ferry/bridge closure",
            },
            {
                "id": "EU-BG-BLACKSEA-S1",
                "name": "South Black Sea Flash-Flood Corridor (Tsarevo: II-99 vs III-9901)",
                "space_feed": "Copernicus Sentinel-1 + Meteoalarm + Galileo crew prototype",
                "status": "active_pilot_calibrated",
                "economic_focus": "A* detour (+106.3 km vs +7.54 km bypass) & repair-sequence optimization",
            },
            {
                "id": "EU-BG-YANTRA-NACH",
                "name": "Gabrovo / Yantra Repair-Order Model (187 Flooded Sections)",
                "space_feed": "Copernicus Flood Mask + OSM Space Syntax NACH",
                "status": "active_regional_model",
                "economic_focus": "Greedy/exact weighted restoration P_s = (w1*dL + w2*dA + w3*NACH) / effort",
            },
        ],
    }
