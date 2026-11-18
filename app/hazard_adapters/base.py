"""Hazard-agnostic footprint interface and geometry matching helpers (WP1)."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from ..geo import distance_m, inside

HazardKind = Literal["flood", "fire", "earthquake"]
ConfidenceKind = Literal["reported", "modelled", "assumed"]


@dataclass
class DurationEstimate:
    """Estimated hazard/disruption duration with provenance and uncertainty bounds."""
    hours: float | None
    source: str
    p10_hours: float | None = None
    p90_hours: float | None = None
    is_unknown: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EdgeRef:
    """Reference to one network edge closed or restricted by a hazard footprint."""
    edge_index: int
    road: str = ""
    crossing_id: str | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HazardFootprint:
    """Common multi-hazard footprint contract (Technical Proposal Section 5.1)."""
    hazard: HazardKind
    event_id: str
    observed_at: datetime
    source: str
    geometry: dict[str, Any]
    closed_edges: list[EdgeRef]
    confidence: ConfidenceKind
    duration_hours: DurationEstimate
    notes: list[str] = field(default_factory=list)
    affected_crossings: list[str] = field(default_factory=list)
    closed_facilities: list[dict[str, Any]] = field(default_factory=list)
    displaced_places: list[dict[str, Any]] = field(default_factory=list)
    data_gaps: list[str] = field(default_factory=list)
    buffer_m: float = 0.0

    def closed_edge_indices(self) -> frozenset[int]:
        return frozenset(ref.edge_index for ref in self.closed_edges)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hazard": self.hazard,
            "event_id": self.event_id,
            "observed_at": self.observed_at.astimezone(timezone.utc).isoformat(timespec="seconds")
            if self.observed_at.tzinfo else self.observed_at.replace(tzinfo=timezone.utc).isoformat(timespec="seconds"),
            "source": self.source,
            "geometry": self.geometry,
            "closed_edges": [e.to_dict() for e in self.closed_edges],
            "closed_edge_count": len(self.closed_edges),
            "affected_crossings": list(self.affected_crossings),
            "closed_facilities": list(self.closed_facilities),
            "displaced_places": list(self.displaced_places),
            "confidence": self.confidence,
            "duration_hours": self.duration_hours.to_dict(),
            "buffer_m": self.buffer_m,
            "notes": list(self.notes),
            "data_gaps": list(self.data_gaps),
            "has_overlap": bool(self.closed_edges or self.closed_facilities or self.displaced_places),
        }


# ---------------------------------------------------------------------------
# Pure-Python GeoJSON (WGS84 lon, lat) extraction & intersection helpers
# ---------------------------------------------------------------------------

def _iter_geometries(geojson: dict[str, Any] | None):
    if not geojson or not isinstance(geojson, dict):
        return
    gtype = geojson.get("type")
    if gtype == "FeatureCollection":
        for feat in geojson.get("features") or []:
            yield from _iter_geometries(feat)
    elif gtype == "Feature":
        geom = geojson.get("geometry")
        if geom:
            yield geom
    elif gtype == "GeometryCollection":
        for geom in geojson.get("geometries") or []:
            yield geom
    elif gtype:
        yield geojson


def extract_shapes(geojson: dict[str, Any] | None) -> tuple[list[list[tuple[float, float]]], list[list[tuple[float, float]]], list[tuple[float, float]]]:
    """Return (polygon_rings, lines, points) as (lat, lon) tuples from GeoJSON."""
    rings: list[list[tuple[float, float]]] = []
    lines: list[list[tuple[float, float]]] = []
    points: list[tuple[float, float]] = []

    for geom in _iter_geometries(geojson):
        gtype = geom.get("type")
        coords = geom.get("coordinates")
        if not coords:
            continue
        if gtype == "Polygon":
            if coords and len(coords[0]) >= 3:
                rings.append([(float(pt[1]), float(pt[0])) for pt in coords[0]])
        elif gtype == "MultiPolygon":
            for poly in coords:
                if poly and len(poly[0]) >= 3:
                    rings.append([(float(pt[1]), float(pt[0])) for pt in poly[0]])
        elif gtype == "LineString":
            if len(coords) >= 2:
                lines.append([(float(pt[1]), float(pt[0])) for pt in coords])
        elif gtype == "MultiLineString":
            for line in coords:
                if len(line) >= 2:
                    lines.append([(float(pt[1]), float(pt[0])) for pt in line])
        elif gtype == "Point":
            points.append((float(coords[1]), float(coords[0])))
        elif gtype == "MultiPoint":
            for pt in coords:
                points.append((float(pt[1]), float(pt[0])))
    return rings, lines, points


def _ring_bbox(pts: list[tuple[float, float]], pad_deg: float) -> tuple[float, float, float, float]:
    lats = [p[0] for p in pts]
    lons = [p[1] for p in pts]
    return min(lats) - pad_deg, min(lons) - pad_deg, max(lats) + pad_deg, max(lons) + pad_deg


def _bbox_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def _point_near_shapes(
    lat: float,
    lon: float,
    ring_boxes: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]],
    line_boxes: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]],
    points: list[tuple[float, float]],
    buffer_m: float,
) -> bool:
    pad_deg = buffer_m / 111320.0 + 0.002
    for (s, w, n, e), ring in ring_boxes:
        if not (s <= lat <= n and w <= lon <= e):
            continue
        if inside(lat, lon, ring):
            return True
        if buffer_m > 0 and distance_m(lat, lon, ring + ring[:1]) <= buffer_m:
            return True
    for (s, w, n, e), line in line_boxes:
        if s <= lat <= n and w <= lon <= e and distance_m(lat, lon, line) <= max(buffer_m, 1.0):
            return True
    for plat, plon in points:
        if abs(plat - lat) <= pad_deg and abs(plon - lon) <= pad_deg:
            if distance_m(lat, lon, [(plat, plon)]) <= max(buffer_m, 1.0):
                return True
    return False


def _polyline_near_shapes(
    poly_pts: list[tuple[float, float]],
    ring_boxes: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]],
    line_boxes: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]],
    points: list[tuple[float, float]],
    buffer_m: float,
) -> bool:
    if not poly_pts:
        return False
    pad_deg = buffer_m / 111320.0 + 0.005
    edge_box = _ring_bbox(poly_pts, 0.0)
    cand_rings = [(rb, r) for rb, r in ring_boxes if _bbox_overlap(edge_box, rb)]
    cand_lines = [(lb, l) for lb, l in line_boxes if _bbox_overlap(edge_box, lb)]
    es, ew, en, ee = edge_box[0] - pad_deg, edge_box[1] - pad_deg, edge_box[2] + pad_deg, edge_box[3] + pad_deg
    cand_pts = [(plat, plon) for plat, plon in points if es <= plat <= en and ew <= plon <= ee]
    if not (cand_rings or cand_lines or cand_pts):
        return False

    # 1) Check vertices and segment midpoints of the road edge against candidate shapes
    sample_pts = list(poly_pts)
    for (y1, x1), (y2, x2) in zip(poly_pts, poly_pts[1:]):
        sample_pts.append(((y1 + y2) / 2.0, (x1 + x2) / 2.0))
    for lat, lon in sample_pts:
        if _point_near_shapes(lat, lon, cand_rings, cand_lines, cand_pts, buffer_m):
            return True

    # 2) Also check if any candidate shape vertex falls within buffer_m of the road polyline
    for _rb, ring in cand_rings:
        for rlat, rlon in ring:
            if es <= rlat <= en and ew <= rlon <= ee and distance_m(rlat, rlon, poly_pts) <= max(buffer_m, 1.0):
                return True
    for _lb, line in cand_lines:
        for llat, llon in line:
            if es <= llat <= en and ew <= llon <= ee and distance_m(llat, llon, poly_pts) <= max(buffer_m, 1.0):
                return True
    for plat, plon in cand_pts:
        if distance_m(plat, plon, poly_pts) <= max(buffer_m, 1.0):
            return True
    return False


def match_network_to_geometry(
    net,
    geojson: dict[str, Any] | None,
    buffer_m: float = 0.0,
    reason: str = "inside hazard footprint",
) -> tuple[list[EdgeRef], list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    """Match GeoJSON shapes against road edges, crossings, facilities, and settlements."""
    rings, lines, points = extract_shapes(geojson)
    if not (rings or lines or points):
        return [], [], [], []

    pad_deg = buffer_m / 111320.0 + 0.005
    ring_boxes = [(_ring_bbox(r, pad_deg), r) for r in rings]
    line_boxes = [(_ring_bbox(l, pad_deg), l) for l in lines]

    edge_to_crossing: dict[int, str] = {}
    for cid, c in net.crossings.items():
        for ei in c.get("edges") or []:
            edge_to_crossing[ei] = cid

    closed_edges: list[EdgeRef] = []
    affected_crossings_set: set[str] = set()
    for ei, edge in enumerate(net.edges):
        shape = edge.get("shape")
        if shape:
            pts = [(float(p[0]), float(p[1])) for p in shape]
        else:
            a, b = net.nodes[edge["a"]], net.nodes[edge["b"]]
            pts = [(float(a[0]), float(a[1])), (float(b[0]), float(b[1]))]
        if _polyline_near_shapes(pts, ring_boxes, line_boxes, points, buffer_m):
            cid = edge_to_crossing.get(ei)
            if cid:
                affected_crossings_set.add(cid)
            closed_edges.append(EdgeRef(
                edge_index=ei,
                road=str(edge.get("road") or ""),
                crossing_id=cid,
                reason=reason,
            ))

    # Also include crossings whose point marker is within buffer_m even if edge shape vertices missed
    for cid, c in net.crossings.items():
        if cid in affected_crossings_set:
            continue
        if _point_near_shapes(float(c["lat"]), float(c["lon"]), ring_boxes, line_boxes, points, buffer_m):
            affected_crossings_set.add(cid)
            existing = {ref.edge_index for ref in closed_edges}
            for ei in c.get("edges") or []:
                if ei not in existing:
                    closed_edges.append(EdgeRef(
                        edge_index=ei,
                        road=str(net.edges[ei].get("road") or ""),
                        crossing_id=cid,
                        reason=reason,
                    ))

    # Facilities (Tier 1/2/3 services if present, otherwise hospitals)
    facilities = net.data.get("services") or [
        {**h, "tier": "life_critical", "kind": "hospital"} for h in net.data.get("hospitals", [])
    ]
    closed_facilities: list[dict[str, Any]] = []
    for fac in facilities:
        if _point_near_shapes(float(fac["lat"]), float(fac["lon"]), ring_boxes, line_boxes, points, buffer_m):
            closed_facilities.append(dict(fac))

    # Displaced settlements
    displaced_places: list[dict[str, Any]] = []
    for place in net.data.get("places", []):
        if _point_near_shapes(float(place["lat"]), float(place["lon"]), ring_boxes, line_boxes, points, buffer_m):
            displaced_places.append(dict(place))

    return closed_edges, sorted(affected_crossings_set), closed_facilities, displaced_places
