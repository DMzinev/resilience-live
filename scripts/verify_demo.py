"""Check a running read-only local demo; exits nonzero on any failed contract."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8766")
    parser.add_argument("--launch", action="store_true", help="Start a temporary demo, check API and UI renderers, then stop it")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    if args.launch:
        target = urlparse(base)
        if (target.scheme != "http" or target.hostname != "127.0.0.1" or not target.port
                or target.path or target.query or target.fragment or target.username):
            parser.error("--launch requires http://127.0.0.1:PORT")
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", target.port))
        root = Path(__file__).resolve().parent.parent
        with tempfile.TemporaryFile(mode="w+b") as log:
            process = subprocess.Popen(
                [sys.executable, str(root / "scripts" / "run_demo.py"), "--port", str(target.port)],
                cwd=root, stdout=log, stderr=subprocess.STDOUT,
            )
            try:
                for _ in range(120):
                    if process.poll() is not None:
                        raise RuntimeError("Demo exited during startup")
                    try:
                        with urlopen(base + "/v1/health", timeout=1) as response:
                            if response.status == 200:
                                break
                    except (URLError, TimeoutError):
                        time.sleep(0.25)
                else:
                    raise RuntimeError("Demo did not become ready")
                subprocess.run([sys.executable, __file__, "--url", base], check=True)
                subprocess.run(["node", str(root / "scripts" / "check_ui.cjs"), base], check=True)
            except (OSError, RuntimeError, subprocess.CalledProcessError):
                log.seek(0)
                print(log.read().decode("utf-8", errors="replace")[-6000:], file=sys.stderr)
                raise
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
        return

    def request(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = Request(base + path, data=data, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=120) as response:
            return json.load(response)

    def check(condition, message):
        if not condition:
            raise RuntimeError(message)

    health = request("/v1/health")
    check(health["polling"] is False, "Use scripts/run_demo.py: live polling must be off")
    check(health["database"]["ok"] and health["database"]["kind"] == "sqlite+aiosqlite", "Local SQLite is required")
    check(health["tile_url"] == "", "Offline demo must not request external tiles")
    check(request("/v1/situation")["operator_writes"] is False, "Operator writes must be disabled")
    print("PASS offline settings / SQLite / read-only")
    print("Scenario | C1 person-hours | missed trips/day (assumed) | isolated people")
    s1_missed = {}
    for crossings in (["X027"], ["X045"], ["X027", "X045"]):
        result = request("/v1/costs/scenario", {
            "region": "burgas_south_rezovo", "crossings": crossings, "hours": 24,
            "journeys": 2500, "occupancy": 1.5, "include_brief": True,
        })
        c1 = result["components"]["C1_detour_delay"]
        check(result["brief"]["headline"] == result["headline"], "Brief/card mismatch")
        check(c1["unserved_demand"] != "none" or crossings == ["X027"], "Missed trips hidden")
        key = "+".join(crossings)
        s1_missed[key] = c1["blocked_journeys_per_day"]
        print(f"{key} | {c1['person_hours']} | {c1['blocked_journeys_per_day']} | "
              f"{result['components']['C3_isolation']['people_isolated']}")
    check(
        s1_missed["X027"] <= s1_missed["X027+X045"] and s1_missed["X045"] <= s1_missed["X027+X045"],
        f"Non-monotonic missed trips: {s1_missed}",
    )
    print("NOTE: Fixed no-closure baseline OD assignment ensures monotonicity; OD shares remain assumed, not observed.")
    compare = request("/v1/costs/compare", {})
    options = [o for o in compare["options"] if o["option"] > 0]
    minimum = min(o["science_indirect_breakdown"]["comprehensive_indirect_eur"] for o in options)
    for option in options:
        total = option["science_indirect_breakdown"]["comprehensive_indirect_eur"]
        check(total - minimum == option["difference_from_lowest_eur"], "Verdict/objective mismatch")
    print("PASS comparison objective / deltas")
    start = time.perf_counter()
    fire = request("/v1/costs/scenario", {
        "region": "emsr738", "event_id": "EMSR738", "traffic_mode": "road_class_default", "include_brief": True,
    })
    check(fire["closed_edge_count"] > 0 and fire["map_overlay"]["burnt_geojson"], "Missing S2 overlay")
    check(fire["brief"]["headline"] == fire["headline"], "S2 briefing/card mismatch")
    check(fire["components"]["C3_isolation"]["people_isolated"] == 552, "Unexpected S2 fixture result")
    print(f"PASS S2 overlays / cards / local briefing ({time.perf_counter() - start:.2f}s)")
    print("API checks passed. Still perform the visual checks in docs/stabilization-runbook.md.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, KeyError, ValueError, subprocess.CalledProcessError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
