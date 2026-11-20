"""Local, read-only replay demo: no external database, feed calls, tiles or LLM."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")

    root = Path(__file__).resolve().parent.parent
    sys.path.insert(0, str(root))
    os.environ.update({
        "DATABASE_URL": f"sqlite+aiosqlite:///{root / 'demo.db'}",
        "POLLING": "0",
        "KEEPALIVE_MIN": "0",
        "ANALYST_LLM_ENABLED": "0",
        "OPERATOR_KEY": "",
        "TILE_URL": "",
        "TRUSTED_PROXIES": "",
    })
    import uvicorn

    print(f"Read-only offline replay: http://127.0.0.1:{args.port}")
    print("Bundled overlays work without tiles. Local demo.db stores state; operator writes are disabled.")
    uvicorn.run("app.main:app", host="127.0.0.1", port=args.port, proxy_headers=False)


if __name__ == "__main__":
    main()
