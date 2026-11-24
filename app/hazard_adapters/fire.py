"""Wildfire hazard adapter (WP1, Technical Proposal Section 5.4).

Derives closed road edges, affected bridge crossings, out-of-service facilities (C4),
and displaced settlement populations (C5) from a burnt-area perimeter GeoJSON
(CEMS Rapid Mapping DEL/GRA or EFFIS nrt.ba.poly) plus a configurable safety buffer.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .. import assumptions
from ..geo import parse_time
from .base import DurationEstimate, HazardFootprint, match_network_to_geometry


def from_geojson(
    net,
    geojson: dict[str, Any] | None,
    *,
    event_id: str = "fire-event",
    observed_at: datetime | None = None,
    source: str = f"Copernicus EMS Rapid Mapping ({assumptions.CEMS_ATTRIBUTION})",
    buffer_m: float | None = None,
    duration_hours: float | None = None,
    duration_source: str = "unknown",
    p10_hours: float | None = None,
    p90_hours: float | None = None,
    confidence: str = "modelled",
    notes: list[str] | None = None,
) -> HazardFootprint:
    """Build a wildfire HazardFootprint from burnt-area polygons and a safety buffer."""
    obs = observed_at or datetime.now(timezone.utc)
    buf = assumptions.FIRE_BUFFER_M if buffer_m is None else float(buffer_m)
    all_notes = list(notes or [])
    gaps: list[str] = []

    if not geojson or not (geojson.get("features") or geojson.get("coordinates") or geojson.get("geometries")):
        gaps.append("Burnt-area perimeter missing or empty; impact is unknown (never assumed safe).")
        all_notes.append("unknown: no burnt-area geometry supplied.")
        return HazardFootprint(
            hazard="fire",
            event_id=event_id,
            observed_at=obs,
            source=source,
            geometry=geojson or {"type": "FeatureCollection", "features": []},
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
        net,
        geojson,
        buffer_m=buf,
        reason=f"Inside burnt perimeter or within {buf:g} m smoke/safety buffer",
    )

    if not (closed_edges or closed_facilities or displaced_places):
        all_notes.append(
            "no_overlap: fire perimeter does not overlap any mapped road edge, facility, or settlement in this network."
        )
    else:
        all_notes.append(
            f"Derived {len(closed_edges)} closed road edges, {len(closed_facilities)} out-of-service facilities, "
            f"and {len(displaced_places)} settlements within {buf:g} m of burnt perimeter."
        )

    if duration_hours is None:
        gaps.append("Fire closure duration not observed; supply duration_hours or monitoring window.")

    conf = confidence if confidence in ("reported", "modelled", "assumed") else "modelled"
    return HazardFootprint(
        hazard="fire",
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
        closure_basis={"basis": "hazard_footprint"},
    )


def from_replay(net, payload: dict[str, Any], buffer_m: float | None = None) -> HazardFootprint:
    """Build a wildfire HazardFootprint from a saved CEMS/EFFIS replay JSON bundle."""
    obs = parse_time(payload.get("observed_at")) or datetime.now(timezone.utc)
    dur = payload.get("duration_hours")
    return from_geojson(
        net,
        payload.get("geometry"),
        event_id=str(payload.get("event_id") or "fire-replay"),
        observed_at=obs,
        source=str(payload.get("source") or f"Copernicus EMS Rapid Mapping ({assumptions.CEMS_ATTRIBUTION})"),
        buffer_m=buffer_m if buffer_m is not None else payload.get("buffer_m"),
        duration_hours=float(dur) if dur is not None else None,
        duration_source=str(payload.get("duration_source") or "CEMS monitoring sequence"),
        p10_hours=payload.get("p10_hours"),
        p90_hours=payload.get("p90_hours"),
        confidence=str(payload.get("confidence") or "modelled"),
        notes=list(payload.get("notes") or []),
    )
