"""Small geometry and time helpers (no GIS dependency: the network is small and held in memory)."""
import math
import re
from datetime import datetime, timezone


def now():
    return datetime.now(timezone.utc)


def km(a, b):
    """Great-circle haversine distance in km between two (lat, lon) pairs (admissible lower bound)."""
    lat1, lon1 = math.radians(a[0]), math.radians(a[1])
    lat2, lon2 = math.radians(b[0]), math.radians(b[1])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    s = math.sin(dlat * 0.5) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon * 0.5) ** 2
    return 12742.0 * math.asin(min(1.0, math.sqrt(s)))


def iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec="seconds") if value else None


def parse_time(text):
    if not text:
        return None
    value = datetime.fromisoformat(re.sub(r"([+-]\d\d)(\d\d)$", r"\1:\2", str(text).strip().replace("Z", "+00:00")))
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def inside(lat, lon, ring):
    hit = False
    for (y1, x1), (y2, x2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def distance_m(lat, lon, line):
    """Metres from a point to a polyline of (lat, lon); local equirectangular projection."""
    ky, kx = 111320.0, 111320.0 * math.cos(math.radians(lat))
    pts = [((b - lon) * kx, (a - lat) * ky) for a, b in line]
    if len(pts) == 1:
        return math.hypot(*pts[0])
    best = math.inf
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        dx, dy = x2 - x1, y2 - y1
        t = max(0.0, min(1.0, -(x1 * dx + y1 * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
        best = min(best, math.hypot(x1 + t * dx, y1 + t * dy))
    return best


def wkt_rings(text):
    """POLYGON / MULTIPOLYGON WKT -> outer rings as (lat, lon)."""
    out = []
    for body in re.findall(r"\(\(([^()]+)\)", str(text or "")):
        ring = [(float(y), float(x)) for x, y in (p.split()[:2] for p in body.split(","))]
        if len(ring) >= 3:
            out.append(ring)
    return out


def percentile(values, q):
    data = sorted(values)
    k = (len(data) - 1) * q / 100
    f = math.floor(k)
    return data[f] if f == k else data[f] + (data[min(f + 1, len(data) - 1)] - data[f]) * (k - f)
