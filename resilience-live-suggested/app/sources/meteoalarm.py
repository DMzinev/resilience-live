"""Meteoalarm (official national weather warnings, CAP). Not space data: an early-warning trigger only (F4)."""
from datetime import datetime

from .. import http as feeds
from .. import network
from ..geo import iso

NAME = "Meteoalarm"
INTERVAL_S = 600
MAX_STALE_S = 6 * 3600
URL = "https://feeds.meteoalarm.org/api/v1/warnings/feeds-bulgaria"
NUTS3 = "BG341"  # Burgas province
TYPES = {"rain", "flooding", "thunderstorm", "coastalevent"}
LEVELS = {"orange", "red"}
TOP = 5


def signals_from(data, net, now):
    out = []
    for warning in data.get("warnings") or []:
        for info in (warning.get("alert") or {}).get("info") or []:
            if not str(info.get("language", "")).startswith("en"):
                continue
            params = {p.get("valueName"): str(p.get("value", "")) for p in info.get("parameter") or []}
            level = params.get("awareness_level", "")
            colour = level.split(";")[1].strip().lower() if ";" in level else ""
            kind = params.get("awareness_type", "").split(";")[-1].strip().lower()
            areas = {g.get("value") for a in info.get("area") or [] for g in a.get("geocode") or []}
            try:
                onset, expires = datetime.fromisoformat(info["onset"]), datetime.fromisoformat(info["expires"])
            except (KeyError, ValueError):
                continue
            if colour in LEVELS and kind in TYPES and NUTS3 in areas and expires > now:
                top = [c["id"] for c in network.bridges(net)["crossings"][:TOP]]
                out.append({"id": f"meteoalarm-{kind}-{colour}-{info['onset'][:13]}", "source": NAME, "kind": "warning",
                            "confidence": "official", "crossings": top, "observed_at": iso(min(onset, now)),
                            "valid_from": iso(onset), "valid_until": iso(expires), "ref": URL,
                            "note": f"Official {colour} {kind} warning for Burgas until {info['expires'][:16]}: "
                                    f"inspect the {TOP} highest-consequence crossings."})
    return out


async def poll(http, net, now, ctx):
    text = await feeds.get(http, URL)
    import json
    return signals_from(json.loads(text), net, now), [(URL, text)], []
