"""Flood hazard adapter (WP1, Technical Proposal Section 5.3).

Supports both:
- Closure-driven flood events (DATEX II / operator confirmations, e.g. S1 Tsarevo 2023
  where CEMS EMSR693 had no satellite flood delineation).
- Polygon-driven flood events (CEMS Rapid Mapping DEL / Copernicus GFM GeoJSON)
  using the M3 300 m proximity rule.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .. import assumptions
from .base import DurationEstimate, EdgeRef, HazardFootprint, match_network_to_geometry


def from_closures(
    net,
    crossing_ids: list[str],
    *,
    event_id: str = "flood-closures",
    observed_at: datetime | None = None,
    source: str = "Road agency (DATEX II) / Operator confirmation",
    duration_hours: float | None = 24.0,
    duration_source: str = "operator/assumed",
    p10_hours: float | None = None,
    p90_hours: float | None = None,
    confidence: str = "reported",
    notes: list[str] | None = None,
) -> HazardFootprint:
    """Build a HazardFootprint from reported/confirmed crossing closures."""
    obs = observed_at or datetime.now(timezone.utc)
    if not crossing_ids:
        return HazardFootprint(
            hazard="flood",
            event_id=event_id,
            observed_at=obs,
            source=source,
            geometry={"type": "FeatureCollection", "features": []},
            closed_edges=[],
            confidence="assumed" if confidence not in ("reported", "modelled", "assumed") else confidence,
            duration_hours=DurationEstimate(
                hours=duration_hours,
                source=duration_source,
                p10_hours=p10_hours,
                p90_hours=p90_hours,
                is_unknown=duration_hours is None,
            ),
            notes=list(notes or []) + ["No closed crossings supplied; status unknown without feed input."],
            data_gaps=["No closure or flood polygon inputs supplied."],
        )

    unknown = [cid for cid in crossing_ids if cid not in net.crossings]
    if unknown:
        raise ValueError(f"Unknown crossing id: {', '.join(unknown)}")

    closed_edges: list[EdgeRef] = []
    features: list[dict[str, Any]] = []
    for cid in crossing_ids:
        c = net.crossings[cid]
        for ei in c.get("edges") or []:
            closed_edges.append(EdgeRef(
                edge_index=ei,
                road=str(net.edges[ei].get("road") or ""),
                crossing_id=cid,
                reason=f"Flood closure at {c['name']}",
            ))
        features.append({
            "type": "Feature",
            "properties": {"crossing_id": cid, "name": c["name"], "road": c.get("road")},
            "geometry": {"type": "Point", "coordinates": [c["lon"], c["lat"]]},
        })

    conf = confidence if confidence in ("reported", "modelled", "assumed") else "reported"
    return HazardFootprint(
        hazard="flood",
        event_id=event_id,
        observed_at=obs,
        source=source,
        geometry={"type": "FeatureCollection", "features": features},
        closed_edges=closed_edges,
        confidence=conf,  # type: ignore[arg-type]
        duration_hours=DurationEstimate(
            hours=duration_hours,
            source=duration_source,
            p10_hours=p10_hours,
            p90_hours=p90_hours,
            is_unknown=duration_hours is None,
        ),
        notes=list(notes or []),
        affected_crossings=list(dict.fromkeys(crossing_ids)),
    )


def from_geojson(
    net,
    geojson: dict[str, Any] | None,
    *,
    event_id: str = "flood-polygon",
    observed_at: datetime | None = None,
    source: str = f"Copernicus GFM / CEMS ({assumptions.CEMS_ATTRIBUTION})",
    buffer_m: float | None = None,
    duration_hours: float | None = None,
    duration_source: str = "unknown",
    p10_hours: float | None = None,
    p90_hours: float | None = None,
    confidence: str = "modelled",
    notes: list[str] | None = None,
) -> HazardFootprint:
    """Build a HazardFootprint from a flood delineation GeoJSON polygon (buffer default 300 m, rule M3)."""
    obs = observed_at or datetime.now(timezone.utc)
    buf = assumptions.FLOOD_BUFFER_M if buffer_m is None else float(buffer_m)
    all_notes = list(notes or [])
    gaps: list[str] = []

    if not geojson:
        gaps.append("Flood polygon unavailable (missing satellite delineation); cannot infer road safety.")
        all_notes.append("unknown: no flood delineation geometry supplied.")
        return HazardFootprint(
            hazard="flood",
            event_id=event_id,
            observed_at=obs,
            source=source,
            geometry={"type": "FeatureCollection", "features": []},
            closed_edges=[],
            confidence="assumed",
            duration_hours=DurationEstimate(
                hours=duration_hours,
                source=duration_source,
                p10_hours=p10_hours,
                p90_hours=p90_hours,
                is_unknown=duration_hours is None,
            ),
            notes=all_notes,
            data_gaps=gaps,
            buffer_m=buf,
        )

    closed_edges, affected_crossings, closed_facilities, displaced_places = match_network_to_geometry(
        net, geojson, buffer_m=buf, reason=f"Within {buf:g} m of flood polygon (rule M3)"
    )
    if not (closed_edges or closed_facilities or displaced_places):
        all_notes.append("no_overlap: flood polygon does not overlap any mapped road edge or facility in this extract.")
    if duration_hours is None:
        gaps.append("Flood duration unknown; supply duration_hours or closure end time.")

    conf = confidence if confidence in ("reported", "modelled", "assumed") else "modelled"
    return HazardFootprint(
        hazard="flood",
        event_id=event_id,
        observed_at=obs,
        source=source,
        geometry=geojson,
        closed_edges=closed_edges,
        confidence=conf,  # type: ignore[arg-type]
        duration_hours=DurationEstimate(
            hours=duration_hours,
            source=duration_source,
            p10_hours=p10_hours,
            p90_hours=p90_hours,
            is_unknown=duration_hours is None,
        ),
        notes=all_notes,
        affected_crossings=affected_crossings,
        closed_facilities=closed_facilities,
        displaced_places=displaced_places,
        data_gaps=gaps,
        buffer_m=buf,
    )
