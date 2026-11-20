"""Settings from environment variables. Nothing here is secret except OPERATOR_KEY and DATABASE_URL."""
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
TRUSTED_PROXIES = frozenset(p.strip() for p in os.environ.get("TRUSTED_PROXIES", "").split(",") if p.strip())
POLLING = _flag("POLLING")              # 0 in tests: no outbound calls
PUBLIC_URL = os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("PUBLIC_URL", "")
KEEPALIVE_MIN = float(os.environ.get("KEEPALIVE_MIN", "10"))
FLOOD_EXTENT_URL = os.environ.get("FLOOD_EXTENT_URL", "")
FLOOD_EXTENT_SOURCE = os.environ.get("FLOOD_EXTENT_SOURCE", "Copernicus GFM")
GLOFAS_PERCENTILE = float(os.environ.get("GLOFAS_PERCENTILE", "99"))
RAW_RETENTION_DAYS = int(os.environ.get("RAW_RETENTION_DAYS", "30"))
USER_AGENT = "ResilienceWatch-Live/0.1 (CASSINI hackathon research prototype)"
