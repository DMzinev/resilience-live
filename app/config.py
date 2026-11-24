"""Settings from environment variables. Nothing here is secret except OPERATOR_KEY, REVIEW_SEAL_KEY and DATABASE_URL."""
import ipaddress
import logging
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _flag(name, default="1"):
    return os.environ.get(name, default).strip().lower() not in ("0", "false", "no", "")


def database_url():
    url = os.environ.get("DATABASE_URL") or f"sqlite+aiosqlite:///{ROOT / 'live.db'}"
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    return url


OPERATOR_KEY = os.environ.get("OPERATOR_KEY", "")
REVIEW_SEAL_MIN_KEY_CHARS = 32


def review_seal_key():
    """Deployment key for sealing review packages (HMAC-SHA256), or None when unset or too short."""
    key = os.environ.get("REVIEW_SEAL_KEY", "").strip()
    if key and len(key) < REVIEW_SEAL_MIN_KEY_CHARS:
        logging.getLogger(__name__).warning(
            "REVIEW_SEAL_KEY is shorter than %d characters; review packages are not sealed", REVIEW_SEAL_MIN_KEY_CHARS
        )
        return None
    return key or None

TRUSTED_PROXIES = frozenset(p.strip() for p in os.environ.get("TRUSTED_PROXIES", "").split(",") if p.strip())


def is_trusted_proxy(host: str) -> bool:
    """True if host matches an exact entry or CIDR network in TRUSTED_PROXIES."""
    if not host or not TRUSTED_PROXIES:
        return False
    if host in TRUSTED_PROXIES:
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    for entry in TRUSTED_PROXIES:
        if "/" not in entry:
            continue
        try:
            if addr in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False
POLLING = _flag("POLLING")              # 0 in tests: no outbound calls
PUBLIC_URL = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("PUBLIC_URL", "")
KEEPALIVE_MIN = float(os.environ.get("KEEPALIVE_MIN", "10"))
FLOOD_EXTENT_URL = os.environ.get("FLOOD_EXTENT_URL", "")
FLOOD_EXTENT_SOURCE = os.environ.get("FLOOD_EXTENT_SOURCE", "Copernicus GFM")
GLOFAS_PERCENTILE = float(os.environ.get("GLOFAS_PERCENTILE", "99"))
RAW_RETENTION_DAYS = int(os.environ.get("RAW_RETENTION_DAYS", "30"))
DATEX_URL_TEMPLATE = os.environ.get("DATEX_URL_TEMPLATE", "https://datasheet.api.bg/files/{day}_{cat}.xml")
MAX_HTTP_BYTES = int(os.environ.get("MAX_HTTP_BYTES", str(15 * 1024 * 1024)))
HTTP_TIMEOUT_S = float(os.environ.get("HTTP_TIMEOUT_S", "20"))
MAX_RAW_BODY_CHARS = int(os.environ.get("MAX_RAW_BODY_CHARS", str(2 * 1024 * 1024)))
MAX_GEOJSON_FEATURES = int(os.environ.get("MAX_GEOJSON_FEATURES", "5000"))
MAX_GEOJSON_VERTICES = int(os.environ.get("MAX_GEOJSON_VERTICES", "200000"))
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ALLOWED_ORIGINS", "").split(",") if o.strip()]
TILE_URL = os.environ.get("TILE_URL", "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png")
TILE_ATTRIBUTION = os.environ.get("TILE_ATTRIBUTION", "© OpenStreetMap contributors")
USER_AGENT = "ResilienceWatch-Live/0.1 (CASSINI hackathon research prototype)"


def code_version() -> str:
    return (os.environ.get("GIT_SHA") or os.environ.get("RENDER_GIT_COMMIT") or "dev").strip() or "dev"
