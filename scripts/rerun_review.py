"""Independently rerun a Resilience Live review package and report MATCH or MISMATCH.

Usage:
    python scripts/rerun_review.py resilience-review-<run>.json [--json] [--require-seal]

The API starts in-process with live polling off, the LLM analyst off and a throwaway SQLite
database, so no network access or server is needed. The package goes to POST /v1/review/verify,
which checks the stored digest, reruns the stored request without caches on the same code path
as the live API and compares every output field. A scenario that followed a live incident is rerun
against the incident record pinned in the package (``source_snapshot``), not the current feed.

Exit codes: 0 match, 1 mismatch or tampered package (or, with --require-seal, a seal that
REVIEW_SEAL_KEY does not verify), 2 not reproducible offline or invalid input.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXIT_CODES = {"match": 0, "mismatch": 1, "tampered": 1, "not_reproducible_offline": 2}


def _verify(raw: bytes) -> tuple[int, dict]:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        os.environ["POLLING"] = "0"
        os.environ["ANALYST_LLM_ENABLED"] = "0"
        os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{(Path(tmp) / 'review.db').as_posix()}"
        sys.path.insert(0, str(ROOT))
        logging.disable(logging.WARNING)
        warnings.simplefilter("ignore")
        from fastapi.testclient import TestClient

        from app import main as api

        with TestClient(api.app) as client:
            resp = client.post("/v1/review/verify", content=raw, headers={"Content-Type": "application/json"})
        return resp.status_code, resp.json()


def _fmt(v) -> str:
    return json.dumps(v, ensure_ascii=False) if not isinstance(v, str) else v


def _print_report(report: dict) -> None:
    print(f"Review package : {report.get('kind')}  run_id {str(report.get('run_id') or '?')[:16]}")
    print(f"Code version   : package {report.get('package_code_version')} / verifier {report.get('verifier_code_version')}")
    print(f"Integrity      : {'OK' if report.get('integrity_ok') else 'FAILED'} "
          f"(sha256 {str(report.get('expected_output_sha256'))[:16]})")
    if report.get("checklist_ok") is not None:
        print(f"Checklist      : {report.get('checklist_items')} checks, "
              f"{'intact' if report['checklist_ok'] else 'EDITED'}")
    snap = report.get("source_snapshot")
    if snap:
        print(f"Source pinned  : incident {snap.get('event_id')} (situation version {snap.get('situation_version')}, "
              f"captured {snap.get('captured_at')}), closed crossings {', '.join(snap.get('affected_crossings') or [])}")
    elif report.get("source_snapshot_ok") is False:
        print("Source pinned  : EDITED or removed")
    signoff = report.get("reviewer_signoff")
    if signoff:
        print(f"Sign-off       : {signoff.get('outcome') or 'no outcome'} by {signoff.get('reviewer') or '?'} "
              f"({signoff.get('reviewed_at') or 'undated'}; not covered by the digest)")
    seal = report.get("seal") or {}
    if seal.get("status") and seal["status"] != "unsealed":
        print(f"Seal           : {seal['status'].upper()} (key {seal.get('key_id')}) - {seal.get('reason')}")
    elif seal.get("status"):
        print("Seal           : none")
    print(f"Verdict        : {str(report.get('verdict')).upper()} - {report.get('reason')}")
    if "decision_reproduced" in report:
        print(f"Decision       : {'reproduced' if report['decision_reproduced'] else 'CHANGED'} "
              f"{_fmt(report.get('actual_decision'))}")
    diffs = report.get("differences") or []
    if diffs:
        print(f"Differences    : {report.get('differing_fields')} (first {len(diffs)} shown)")
        for d in diffs:
            print(f"  {d['path']}: expected {_fmt(d['expected'])} -> got {_fmt(d['actual'])}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("package", type=Path, help="review package JSON downloaded from the app")
    parser.add_argument("--json", action="store_true", help="print the full verification report as JSON")
    parser.add_argument("--require-seal", action="store_true",
                        help="exit 1 unless the package carries a seal that REVIEW_SEAL_KEY verifies")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        raw = args.package.read_bytes()
    except OSError as err:
        print(f"Cannot read {args.package}: {err}", file=sys.stderr)
        return 2
    status, body = _verify(raw)
    if status != 200:
        print(f"Invalid review package (HTTP {status}): {body.get('detail', body)}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(body, ensure_ascii=False, indent=2))
    else:
        _print_report(body)
    code = EXIT_CODES.get(body.get("verdict"), 2)
    seal_state = (body.get("seal") or {}).get("status")
    if args.require_seal and seal_state != "valid":
        print(f"Seal required but {seal_state or 'not reported'}.", file=sys.stderr)
        return max(code, 1)
    return code


if __name__ == "__main__":
    sys.exit(main())
