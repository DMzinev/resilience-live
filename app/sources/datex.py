"""Bulgarian Road Infrastructure Agency national access point: DATEX II 2.3 SituationPublication.

One file per day and category, regenerated about every 10-15 minutes during the day (measured 5 Nov 2026).
Record locations are points; the hazard is only in Bulgarian free text, so a wording gate (HAZARD_WORDS)
separates damage from planned works. Matching follows README rules M1/M2.
"""
import asyncio
import re
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
from datetime import timedelta, timezone

import httpx

from .. import config, http as feeds
from ..geo import distance_m, iso, parse_time

NAME = "Road agency (DATEX II)"
INTERVAL_S = 300
MAX_STALE_S = 6 * 3600
DEFAULT_URL = "https://datasheet.api.bg/files/{day}_{cat}.xml"
URL = DEFAULT_URL
CATEGORIES = {  # category -> kind when the hazard wording matches (otherwise 'planned' or the fallback below)
    "roadworks_r01": "closure",
    "roadworks_r02": "restriction",
    "roadworks_r03": "restriction",
    "danger_d02": "hazard_on_road",
    "danger_d01": "incident",       # accidents
    "other_o05": "hazard_on_road",  # bad road conditions
}
FALLBACK = {"danger_d01": "incident", "other_o05": "incident"}
NS = "{http://datex2.eu/schema/2/2_0}"
ROAD_REF = re.compile(r"\b[IІ]{1,3}\s*-\s*(\d{1,5})")
HAZARD_WORDS = re.compile(r"наводн|валеж|пороен|авари|свлач|срут|компрометир|бедств|ерози|пропад|подкоп|flood|landslide", re.I)
MATCH_ON_ROAD_M = 400
MATCH_ANY_M = 150
CHRONIC = timedelta(days=60)
STRENGTH = {"closure": 5, "hazard_on_road": 4, "restriction": 3, "chronic": 2, "incident": 1, "planned": 0}
_last_text = {}

try:
    from zoneinfo import ZoneInfo
    SOFIA = ZoneInfo("Europe/Sofia")
except Exception:  # no tz database: winter offset
    SOFIA = timezone(timedelta(hours=2))


def bbox(net, pad=0.05):
    lats = [c["lat"] for c in net.crossings.values()]
    lons = [c["lon"] for c in net.crossings.values()]
    return min(lats) - pad, min(lons) - pad, max(lats) + pad, max(lons) + pad


def _safe_xml_fromstring(data: bytes) -> ET.Element:
    """Reject DTD and entity declarations (billion-laughs / XXE) before ElementTree parse."""
    guard = expat.ParserCreate()

    def _reject(*_args):
        raise ET.ParseError("DTD and entity declarations are disallowed in XML feeds")

    guard.StartDoctypeDeclHandler = _reject
    guard.EntityDeclHandler = _reject
    try:
        guard.Parse(data, True)
    except expat.ExpatError as exc:
        raise ET.ParseError(str(exc)) from exc
    return ET.fromstring(data)


def records(text, category, net, now, ref):
    root = _safe_xml_fromstring(re.sub(r'encoding="[^"]+"', "", text, count=1).encode("utf-8"))
    south, west, north, east = bbox(net)
    out = []
    for rec in root.iter(NS + "situationRecord"):
        pts = []
        for p in rec.iter(NS + "pointCoordinates"):
            try:
                pts.append((float(p.findtext(NS + "latitude")), float(p.findtext(NS + "longitude"))))
            except (TypeError, ValueError):
                continue
        if not any(south <= a <= north and west <= b <= east for a, b in pts):
            continue
        start = parse_time(rec.findtext(f".//{NS}overallStartTime"))
        end = parse_time(rec.findtext(f".//{NS}overallEndTime"))
        if end and end < now:
            continue
        texts = [v.text.strip() for v in rec.iter(NS + "value") if v.text and v.text.strip()]
        joined = " ".join(texts)
        roads = set(ROAD_REF.findall(joined))
        trigger = HAZARD_WORDS.search(joined)
        kind = CATEGORIES[category] if trigger else FALLBACK.get(category, "planned")
        long_term = (end and start and end - start > CHRONIC) or (not end and start and now - start > CHRONIC)
        if kind in ("restriction", "hazard_on_road") and long_term:
            kind = "chronic"  # long-term restriction: a known weakness, not a new failure (assumption F7)
        hit = []
        for cid, c in net.crossings.items():
            d = min(distance_m(c["lat"], c["lon"], [p]) for p in pts)  # never interpolate between record points
            if (c.get("road") in roads and d <= MATCH_ON_ROAD_M) or (not roads and d <= MATCH_ANY_M):
                hit.append(cid)
        created = parse_time(rec.findtext(NS + "situationRecordCreationTime")) or start or now
        summary = max(texts, key=len)[:140] if texts else ""
        out.append({"id": f"datex-{rec.get('id')}", "source": NAME, "kind": kind, "confidence": "official",
                    "crossings": hit, "observed_at": iso(min(created, now)), "valid_from": iso(start),
                    "valid_until": iso(end), "ref": ref, "category": category, "points": pts[:6],
                    "trigger": trigger.group(0) if trigger else None,
                    "note": f"Road agency {category.split('_')[1].upper()} ({kind.replace('_', ' ')}): {summary}"})
    return out


async def poll(http, net, now, ctx):
    local = now.astimezone(SOFIA)
    tpl = URL if URL != DEFAULT_URL else config.DATEX_URL_TEMPLATE
    gate = asyncio.Semaphore(3)

    async def _poll_category(category):
        cat_signals, cat_raws, cat_errors = [], [], []
        fatal = False
        async with gate:
            last_err = None
            fetched = False
            for back in (0, 1, 2):
                url = tpl.format(day=(local - timedelta(days=back)).strftime("%Y%m%d"), cat=category)
                try:
                    text = await feeds.get(http, url, conditional=True, attempts=2)
                    _last_text[category] = (url, text)
                    cat_raws.append((url, text))
                except feeds.NotModified:
                    url, text = _last_text.get(category, (url, None))
                    if text is None:
                        continue
                except (feeds.FeedError, httpx.ConnectTimeout, httpx.ConnectError) as e:
                    last_err = e
                    if isinstance(e, (httpx.ConnectTimeout, httpx.ConnectError)) or isinstance(
                        e.__cause__, (httpx.ConnectTimeout, httpx.ConnectError)
                    ):
                        break
                    continue
                try:
                    cat_signals += records(text, category, net, now, url)
                except ET.ParseError as e:
                    cat_errors.append(f"{category}: invalid XML ({e})")
                fetched = True
                break
            if not fetched and last_err is not None:
                cached = _last_text.get(category)
                if cached and cached[1]:
                    c_url, c_text = cached
                    try:
                        cat_signals += records(c_text, category, net, now, c_url)
                        cat_errors.append(f"{category}: cached fallback ({last_err})")
                    except ET.ParseError as e:
                        cat_errors.append(f"{category}: {last_err}; cached invalid XML ({e})")
                        fatal = True
                else:
                    cat_errors.append(f"{category}: {last_err}")
                    fatal = True
        return cat_signals, cat_raws, cat_errors, fatal

    per_cat = await asyncio.gather(*(_poll_category(c) for c in CATEGORIES))
    signals, raws, errors = [], [], []
    fatal_count = 0
    for cat_signals, cat_raws, cat_errors, fatal in per_cat:
        signals += cat_signals
        raws += cat_raws
        errors += cat_errors
        if fatal:
            fatal_count += 1
    if errors and fatal_count == len(CATEGORIES):
        raise feeds.FeedError("; ".join(errors[:3]))
    best = {}
    for s in signals:  # the same record is often published in several categories: keep its strongest reading
        if s["id"] not in best or STRENGTH[s["kind"]] > STRENGTH[best[s["id"]]["kind"]]:
            best[s["id"]] = s
    return list(best.values()), raws, errors
