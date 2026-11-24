"""Hazard-agnostic footprint interface and geometry matching helpers (WP1)."""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import asdict, dataclass, field, replace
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
    distance_m: float | None = None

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
    # What the closures rest on: {"basis": one of CLOSURE_CLASS, "incident": {...} for live incidents}
    closure_basis: dict[str, Any] = field(default_factory=dict)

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
            "closure_basis": dict(self.closure_basis),
        }


# observed: a record says the crossing is closed. derived: the closure is inferred from a hazard
# observed at the road. assumed: nothing was observed at the road (safety buffer, early warning,
# analyst what-if or a closure list without provenance).
CLOSURE_CLASS = {
    "closure_record": "observed",
    "observed_hazard": "derived",
    "hazard_footprint": "derived",
    "early_warning": "assumed",
    "analyst_selected": "assumed",
    "unspecified": "assumed",
}
_STRONG_HAZARD_KINDS = {"inundation", "hazard_on_road", "restriction", "report"}


def _text(value: Any, limit: int = 300) -> str | None:
    return None if value is None else str(value)[:limit]


def incident_closure_basis(incident: dict[str, Any] | None) -> dict[str, Any]:
    """Closure basis of a live incident from the evidence fusion used (rules F1-F4).

    A closure record or operator confirmation is an observed closure; observed flooding, road
    damage, a restriction or a report is a hazard from which the closure is derived; anything
    else (an early warning or context only) leaves the closure assumed. A record without an
    evidence list falls back to the fusion rule it was opened under.
    """
    if not isinstance(incident, dict):
        return {"basis": "unspecified"}
    evidence = [e for e in incident.get("evidence") or [] if isinstance(e, dict)]
    kinds = {e.get("kind") for e in evidence}
    rule = str(incident.get("rule") or "")
    if "closure" in kinds or (not evidence and rule.startswith("F1")):
        basis = "closure_record"
    elif kinds & _STRONG_HAZARD_KINDS or (not evidence and rule[:2] in ("F2", "F3")):
        basis = "observed_hazard"
    else:
        basis = "early_warning"
    return {
        "basis": basis,
        "incident": {
            "id": _text(incident.get("id"), 80),
            "status": _text(incident.get("status"), 40),
            "rule": _text(incident.get("rule"), 120),
            "opened_at": _text(incident.get("opened_at"), 40),
            "evidence": [
                {k: _text(e.get(k)) for k in ("signal", "source", "kind", "confidence", "observed_at", "ref")}
                for e in evidence[:10]
            ],
        },
    }


def apply_closure_confirmations(net, footprint: HazardFootprint,
                                confirmations: list[dict[str, Any]] | None) -> HazardFootprint:
    """Override the footprint with operator reports, one crossing at a time.

    'closed' keeps the crossing closed (adding any edge the footprint left open) and makes it an
    observed closure; 'open' reopens every edge of the crossing. Each record keeps its source, owner
    and the effect it had, under closure_basis["confirmations"], so the override stays traceable.
    """
    if not confirmations:
        return footprint
    crossings = getattr(net, "crossings", None) or {}
    refs = list(footprint.closed_edges)
    affected = list(footprint.affected_crossings)
    records: list[dict[str, Any]] = []
    seen: set[str] = set()
    for conf in confirmations:
        cid = str(conf.get("crossing") or "")
        if cid in seen:
            raise ValueError(f"Crossing {cid} has more than one closure confirmation")
        seen.add(cid)
        info = crossings.get(cid)
        if info is None:
            raise ValueError(f"Unknown crossing in closure_confirmations: {cid}")
        edges = {int(e) for e in info.get("edges") or ()}
        closed_now = {r.edge_index for r in refs}
        was_closed = bool(edges & closed_now)
        if conf.get("status") == "open":
            refs = [r for r in refs if r.edge_index not in edges]
            affected = [a for a in affected if a != cid]
            effect = "reopened" if was_closed else "already_open"
        else:
            refs += [EdgeRef(edge_index=e, road=str(info.get("road") or ""), crossing_id=cid,
                             reason="operator confirmation") for e in sorted(edges - closed_now)]
            if cid not in affected:
                affected.append(cid)
            effect = "confirmed" if was_closed else "added"
        records.append({
            "crossing": cid, "name": info.get("name"), "road": info.get("road"), "status": conf.get("status"),
            "source": conf.get("source"), "owner": conf.get("owner"), "observed_at": conf.get("observed_at"),
            "effect": effect,
        })
    return replace(footprint, closed_edges=refs, affected_crossings=affected,
                   closure_basis={**(footprint.closure_basis or {}), "confirmations": records})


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


def _ring_bbox(pts: list[tuple[float, float]], lat_pad: float, lon_pad: float | None = None) -> tuple[float, float, float, float]:
    lp = lat_pad if lon_pad is None else lon_pad
    lats = [p[0] for p in pts]
    lons = [p[1] for p in pts]
    return min(lats) - lat_pad, min(lons) - lp, max(lats) + lat_pad, max(lons) + lp


def _pad_deg(buffer_m: float, lat_ref: float = 42.0) -> tuple[float, float]:
    """Convert metre buffer to conservative (lat_deg, lon_deg) bbox padding at lat_ref (cos(42°) ≈ 0.7431)."""
    cos_lat = max(0.1, math.cos(math.radians(lat_ref)))
    lat_pad = buffer_m / 111320.0 + 0.001
    lon_pad = buffer_m / (111320.0 * cos_lat) + 0.001
    return lat_pad, lon_pad


def _segments_intersect(a1: tuple[float, float], a2: tuple[float, float], b1: tuple[float, float], b2: tuple[float, float]) -> bool:
    """Exact 2D segment-segment intersection in (lat, lon) coordinates."""
    def _orient(p, q, r):
        return (q[1] - p[1]) * (r[0] - q[0]) - (q[0] - p[0]) * (r[1] - q[1])

    def _on_seg(p, q, r):
        return min(p[0], r[0]) - 1e-12 <= q[0] <= max(p[0], r[0]) + 1e-12 and min(p[1], r[1]) - 1e-12 <= q[1] <= max(p[1], r[1]) + 1e-12

    o1, o2 = _orient(a1, a2, b1), _orient(a1, a2, b2)
    o3, o4 = _orient(b1, b2, a1), _orient(b1, b2, a2)
    if ((o1 > 0) != (o2 > 0)) and ((o3 > 0) != (o4 > 0)):
        return True
    if abs(o1) <= 1e-12 and _on_seg(a1, b1, a2):
        return True
    if abs(o2) <= 1e-12 and _on_seg(a1, b2, a2):
        return True
    if abs(o3) <= 1e-12 and _on_seg(b1, a1, b2):
        return True
    if abs(o4) <= 1e-12 and _on_seg(b1, a2, b2):
        return True
    return False


def _bbox_overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return not (a[2] < b[0] or a[0] > b[2] or a[3] < b[1] or a[1] > b[3])


def _point_near_ring(
    lat: float,
    lon: float,
    ring: list[tuple[float, float]],
    buffer_m: float,
    lat_pad: float,
    lon_pad: float,
) -> bool:
    if inside(lat, lon, ring):
        return True
    if buffer_m <= 0:
        return False
    ps, pw, pn, pe = lat - lat_pad, lon - lon_pad, lat + lat_pad, lon + lon_pad
    near_segs = [
        (a, b) for a, b in zip(ring, ring[1:] + ring[:1])
        if not (max(a[0], b[0]) < ps or min(a[0], b[0]) > pn or max(a[1], b[1]) < pw or min(a[1], b[1]) > pe)
    ]
    if not near_segs:
        return False
    return any(distance_m(lat, lon, [a, b]) <= buffer_m for a, b in near_segs)


def _point_near_shapes(
    lat: float,
    lon: float,
    ring_boxes: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]],
    line_boxes: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]],
    points: list[tuple[float, float]],
    buffer_m: float,
) -> bool:
    lat_pad, lon_pad = _pad_deg(buffer_m, lat)
    for (s, w, n, e), ring in ring_boxes:
        if not (s <= lat <= n and w <= lon <= e):
            continue
        if _point_near_ring(lat, lon, ring, buffer_m, lat_pad, lon_pad):
            return True
    for (s, w, n, e), line in line_boxes:
        if s <= lat <= n and w <= lon <= e and distance_m(lat, lon, line) <= max(buffer_m, 1.0):
            return True
    for plat, plon in points:
        if abs(plat - lat) <= lat_pad and abs(plon - lon) <= lon_pad:
            if distance_m(lat, lon, [(plat, plon)]) <= max(buffer_m, 1.0):
                return True
    return False


def _any_segment_crosses(
    road_segs: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float, float, float]]],
    edge_box: tuple[float, float, float, float],
    shapes: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]],
    close_ring: bool,
) -> bool:
    for _sb, pts in shapes:
        pairs = zip(pts, pts[1:] + pts[:1]) if close_ring else zip(pts, pts[1:])
        for b1, b2 in pairs:
            bs, bw, bn, be = min(b1[0], b2[0]), min(b1[1], b2[1]), max(b1[0], b2[0]), max(b1[1], b2[1])
            if bn < edge_box[0] or bs > edge_box[2] or be < edge_box[1] or bw > edge_box[3]:
                continue
            for a1, a2, (rs, rw, rn, re) in road_segs:
                if not (rn < bs or rs > bn or re < bw or rw > be) and _segments_intersect(a1, a2, b1, b2):
                    return True
    return False


def _any_vertex_within_buffer(
    poly_pts: list[tuple[float, float]],
    ext_box: tuple[float, float, float, float],
    shapes: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]],
    tol: float,
) -> bool:
    es, ew, en, ee = ext_box
    for _sb, pts in shapes:
        if any(es <= plat <= en and ew <= plon <= ee and distance_m(plat, plon, poly_pts) <= tol for plat, plon in pts):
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
    edge_box = _ring_bbox(poly_pts, 0.0, 0.0)
    lat_ref = (edge_box[0] + edge_box[2]) / 2.0
    lat_pad, lon_pad = _pad_deg(buffer_m, lat_ref)
    cand_rings = [(rb, r) for rb, r in ring_boxes if _bbox_overlap(edge_box, rb)]
    cand_lines = [(lb, l) for lb, l in line_boxes if _bbox_overlap(edge_box, lb)]
    ext_box = (edge_box[0] - lat_pad, edge_box[1] - lon_pad, edge_box[2] + lat_pad, edge_box[3] + lon_pad)
    es, ew, en, ee = ext_box
    cand_pts = [(plat, plon) for plat, plon in points if es <= plat <= en and ew <= plon <= ee]
    if not (cand_rings or cand_lines or cand_pts):
        return False

    # 1) Check vertices and segment midpoints of the road edge against candidate shapes
    sample_pts = list(poly_pts) + [((y1 + y2) / 2.0, (x1 + x2) / 2.0) for (y1, x1), (y2, x2) in zip(poly_pts, poly_pts[1:])]
    if any(_point_near_shapes(lat, lon, cand_rings, cand_lines, cand_pts, buffer_m) for lat, lon in sample_pts):
        return True

    # 2) Exact segment-segment intersection (pre-filtered by edge bbox so large polygons stay fast)
    road_segs = [
        (a1, a2, (min(a1[0], a2[0]), min(a1[1], a2[1]), max(a1[0], a2[0]), max(a1[1], a2[1])))
        for a1, a2 in zip(poly_pts, poly_pts[1:])
    ]
    if _any_segment_crosses(road_segs, edge_box, cand_rings, True) or _any_segment_crosses(road_segs, edge_box, cand_lines, False):
        return True

    # 3) Check if any candidate shape vertex falls within buffer_m of the road polyline
    tol = max(buffer_m, 1.0)
    if _any_vertex_within_buffer(poly_pts, ext_box, cand_rings, tol) or _any_vertex_within_buffer(poly_pts, ext_box, cand_lines, tol):
        return True
    return any(distance_m(plat, plon, poly_pts) <= tol for plat, plon in cand_pts)


_CELL_DEG = 0.02


def _grid_span(box: tuple[float, float, float, float]) -> tuple[int, int, int, int]:
    s, w, n, e = box
    return (
        math.floor(s / _CELL_DEG),
        math.floor(n / _CELL_DEG),
        math.floor(w / _CELL_DEG),
        math.floor(e / _CELL_DEG),
    )


def _index_boxes(boxes: list[tuple[tuple[float, float, float, float], Any]]) -> tuple[dict[tuple[int, int], list[int]], list[Any]]:
    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    large: list[Any] = []
    for idx, item in enumerate(boxes):
        r0, r1, c0, c1 = _grid_span(item[0])
        if (r1 - r0 + 1) * (c1 - c0 + 1) > 100:
            large.append(item)
            continue
        for r in range(r0, r1 + 1):
            for c in range(c0, c1 + 1):
                grid[(r, c)].append(idx)
    return grid, large


def _query_boxes(
    box: tuple[float, float, float, float],
    boxes: list[tuple[tuple[float, float, float, float], Any]],
    grid: dict[tuple[int, int], list[int]],
    large: list[Any],
) -> list[Any]:
    r0, r1, c0, c1 = _grid_span(box)
    seen: set[int] = set()
    out: list[Any] = list(large)
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            for idx in grid.get((r, c), ()):
                if idx not in seen:
                    seen.add(idx)
                    out.append(boxes[idx])
    return out


def _min_distance_to_shapes(
    pts: list[tuple[float, float]],
    ring_boxes: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]],
    line_boxes: list[tuple[tuple[float, float, float, float], list[tuple[float, float]]]],
    points: list[tuple[float, float]],
    buffer_m: float | None = None,
) -> float:
    """Minimum distance in metres from polyline/point(s) to candidate hazard shapes (0.0 if inside/intersecting)."""
    if not pts:
        return 0.0
    for lat, lon in pts:
        for _rb, ring in ring_boxes:
            if inside(lat, lon, ring):
                return 0.0
    if len(pts) >= 2:
        ebox = _ring_bbox(pts, 0.0, 0.0)
        road_segs = [
            (a1, a2, (min(a1[0], a2[0]), min(a1[1], a2[1]), max(a1[0], a2[0]), max(a1[1], a2[1])))
            for a1, a2 in zip(pts, pts[1:])
        ]
        if _any_segment_crosses(road_segs, ebox, ring_boxes, True) or _any_segment_crosses(road_segs, ebox, line_boxes, False):
            return 0.0
    segments = []
    query_box = None
    if buffer_m is not None:
        box = _ring_bbox(pts, 0.0, 0.0)
        lat_pad, lon_pad = _pad_deg(max(buffer_m, 1.0) * 1.05, (box[0] + box[2]) / 2.0)
        query_box = (box[0] - lat_pad, box[1] - lon_pad, box[2] + lat_pad, box[3] + lon_pad)
    # A matched edge's nearest boundary is within its buffer. Distant segments cannot
    # improve that distance; discard them once rather than scan full rings per vertex.
    for shapes, closed in ((ring_boxes, True), (line_boxes, False)):
        for _shape_box, shape in shapes:
            path = shape + shape[:1] if closed else shape
            for a, b in zip(path, path[1:]):
                seg_box = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
                if query_box is None or _bbox_overlap(query_box, seg_box):
                    segments.append([a, b])
    best = math.inf
    for lat, lon in pts:
        for segment in segments:
            best = min(best, distance_m(lat, lon, segment))
        for plat, plon in points:
            best = min(best, distance_m(lat, lon, [(plat, plon)]))
    for segment in segments:
        for plat, plon in segment:
            best = min(best, distance_m(plat, plon, pts))
    return round(best, 1) if math.isfinite(best) else 0.0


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

    def _padded_box(pts: list[tuple[float, float]]) -> tuple[float, float, float, float]:
        lat_ref = sum(p[0] for p in pts) / len(pts)
        lat_pad, lon_pad = _pad_deg(buffer_m, lat_ref)
        return _ring_bbox(pts, lat_pad, lon_pad)

    ring_boxes = [(_padded_box(r), r) for r in rings]
    line_boxes = [(_padded_box(l), l) for l in lines]
    point_boxes = [((lat - _pad_deg(buffer_m, lat)[0], lon - _pad_deg(buffer_m, lat)[1],
                     lat + _pad_deg(buffer_m, lat)[0], lon + _pad_deg(buffer_m, lat)[1]), (lat, lon))
                   for lat, lon in points]
    ring_grid, ring_large = _index_boxes(ring_boxes)
    line_grid, line_large = _index_boxes(line_boxes)
    pt_grid, pt_large = _index_boxes(point_boxes)

    def _cands_for_box(qbox: tuple[float, float, float, float]):
        return (
            _query_boxes(qbox, ring_boxes, ring_grid, ring_large),
            _query_boxes(qbox, line_boxes, line_grid, line_large),
            [p for _pb, p in _query_boxes(qbox, point_boxes, pt_grid, pt_large)],
        )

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
        ebox = _ring_bbox(pts, 0.0, 0.0)
        c_rings, c_lines, c_pts = _cands_for_box(ebox)
        if _polyline_near_shapes(pts, c_rings, c_lines, c_pts, buffer_m):
            cid = edge_to_crossing.get(ei)
            if cid:
                affected_crossings_set.add(cid)
            dist_m = _min_distance_to_shapes(pts, c_rings, c_lines, c_pts, buffer_m)
            closed_edges.append(EdgeRef(
                edge_index=ei,
                road=str(edge.get("road") or ""),
                crossing_id=cid,
                reason=reason,
                distance_m=dist_m,
            ))

    # Also include crossings whose point marker is within buffer_m even if edge shape vertices missed
    for cid, c in net.crossings.items():
        if cid in affected_crossings_set:
            continue
        clat, clon = float(c["lat"]), float(c["lon"])
        c_rings, c_lines, c_pts = _cands_for_box((clat, clon, clat, clon))
        if _point_near_shapes(clat, clon, c_rings, c_lines, c_pts, buffer_m):
            affected_crossings_set.add(cid)
            dist_m = _min_distance_to_shapes([(clat, clon)], c_rings, c_lines, c_pts, buffer_m)
            existing = {ref.edge_index for ref in closed_edges}
            for ei in c.get("edges") or []:
                if ei not in existing:
                    closed_edges.append(EdgeRef(
                        edge_index=ei,
                        road=str(net.edges[ei].get("road") or ""),
                        crossing_id=cid,
                        reason=reason,
                        distance_m=dist_m,
                    ))

    # Facilities (Tier 1/2/3 services if present, otherwise hospitals)
    facilities = net.data.get("services") or [
        {**h, "tier": "life_critical", "kind": "hospital"} for h in net.data.get("hospitals", [])
    ]
    closed_facilities: list[dict[str, Any]] = []
    for fac in facilities:
        flat, flon = float(fac["lat"]), float(fac["lon"])
        c_rings, c_lines, c_pts = _cands_for_box((flat, flon, flat, flon))
        if _point_near_shapes(flat, flon, c_rings, c_lines, c_pts, buffer_m):
            closed_facilities.append(dict(fac))

    # Displaced settlements
    displaced_places: list[dict[str, Any]] = []
    for place in net.data.get("places", []):
        plat, plon = float(place["lat"]), float(place["lon"])
        c_rings, c_lines, c_pts = _cands_for_box((plat, plon, plat, plon))
        if _point_near_shapes(plat, plon, c_rings, c_lines, c_pts, buffer_m):
            displaced_places.append(dict(place))

    return closed_edges, sorted(affected_crossings_set), closed_facilities, displaced_places
