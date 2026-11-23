"""Reproducible review packages (startup-execution-plan section 4.E).

A package stores the validated request, the full engine response, its run manifest and a SHA-256
digest of the canonical response. Anyone with the repository can rerun it offline with
``python scripts/rerun_review.py package.json`` and get MATCH or MISMATCH with the differing fields.

The digest is an integrity checksum, not a signature: it shows whether the stored output was edited
after export and whether a rerun reproduces it, not who produced it. Only wall-clock provenance
timestamps are excluded from the digest; every number, label and data gap is covered.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Callable

from . import config

SCHEMA = "resilience-live/review-package@1"
KINDS = ("compare", "scenario")
ENDPOINTS = {"compare": "/v1/costs/compare", "scenario": "/v1/costs/scenario"}
MAX_DIFFS = 25
# Wall-clock fields that change on every identical rerun (verified empirically); excluded from the digest.
VOLATILE_RUN_KEYS = ("generated_at",)
VOLATILE_SOURCE_KEYS = ("retrieved_at",)


def _strip_volatile(response: dict[str, Any]) -> dict[str, Any]:
    out = dict(response)
    run = out.get("run")
    if isinstance(run, dict):
        run = {k: v for k, v in run.items() if k not in VOLATILE_RUN_KEYS}
        sources = run.get("hazard_sources")
        if isinstance(sources, list):
            run["hazard_sources"] = [
                {k: v for k, v in s.items() if k not in VOLATILE_SOURCE_KEYS} if isinstance(s, dict) else s
                for s in sources
            ]
        out["run"] = run
    return out


def _normalise(response: dict[str, Any]) -> Any:
    """JSON round-trip so in-process results (float dict keys, tuples) compare like exported ones."""
    try:
        return json.loads(json.dumps(_strip_volatile(response), ensure_ascii=False, allow_nan=False, default=str))
    except ValueError as err:
        raise ValueError(f"Review output must be plain JSON: {err}") from err


def canonical_json(response: dict[str, Any]) -> str:
    """Sorted-key, compact JSON of the response without volatile timestamps."""
    return json.dumps(_normalise(response), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def output_digest(response: dict[str, Any]) -> str:
    return hashlib.sha256(canonical_json(response).encode("utf-8")).hexdigest()


def _diff(expected: Any, actual: Any, path: str, out: list[dict[str, Any]], counter: list[int]) -> None:
    if isinstance(expected, dict) and isinstance(actual, dict):
        for key in sorted(set(expected) | set(actual)):
            if key not in actual:
                _record(f"{path}.{key}", expected[key], "<missing>", out, counter)
            elif key not in expected:
                _record(f"{path}.{key}", "<missing>", actual[key], out, counter)
            else:
                _diff(expected[key], actual[key], f"{path}.{key}", out, counter)
        return
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            _record(f"{path}.length", len(expected), len(actual), out, counter)
        for i, (e, a) in enumerate(zip(expected, actual)):
            _diff(e, a, f"{path}[{i}]", out, counter)
        return
    if type(expected) is not type(actual) and not (
        isinstance(expected, (int, float)) and isinstance(actual, (int, float))
        and not isinstance(expected, bool) and not isinstance(actual, bool)
    ):
        _record(path, expected, actual, out, counter)
    elif expected != actual:
        _record(path, expected, actual, out, counter)


def _short(v: Any) -> Any:
    if isinstance(v, (dict, list)):
        text = json.dumps(v, ensure_ascii=False, sort_keys=True)
        return text if len(text) <= 120 else text[:117] + "..."
    if isinstance(v, str) and len(v) > 120:
        return v[:117] + "..."
    return v


def _string_windows(expected: str, actual: str, width: int = 120) -> tuple[str, str]:
    """Show both strings around their first differing character, so long texts stay comparable."""
    i = next((n for n, (a, b) in enumerate(zip(expected, actual)) if a != b), min(len(expected), len(actual)))
    start = max(0, i - 40)

    def window(s: str) -> str:
        chunk = s[start:start + width]
        return ("..." if start else "") + chunk + ("..." if start + width < len(s) else "")

    return window(expected), window(actual)


def _record(path: str, expected: Any, actual: Any, out: list[dict[str, Any]], counter: list[int]) -> None:
    counter[0] += 1
    if len(out) < MAX_DIFFS:
        if isinstance(expected, str) and isinstance(actual, str) and max(len(expected), len(actual)) > 120:
            exp_s, act_s = _string_windows(expected, actual)
        else:
            exp_s, act_s = _short(expected), _short(actual)
        out.append({"path": path, "expected": exp_s, "actual": act_s})


def diff_outputs(expected: dict[str, Any], actual: dict[str, Any]) -> tuple[int, list[dict[str, Any]]]:
    """Return (total differing leaves, first MAX_DIFFS of them) between two canonicalised outputs."""
    out: list[dict[str, Any]] = []
    counter = [0]
    _diff(_normalise(expected), _normalise(actual), "$", out, counter)
    return counter[0], out


def decision_summary(kind: str, response: dict[str, Any]) -> dict[str, Any]:
    """Headline result a reviewer checks first; kept small so the report reads at a glance."""
    if kind == "compare":
        comp = response.get("comparison") or {}
        stress = comp.get("ranking_stress_test") or {}
        return {
            "lower_cost_code": comp.get("lower_cost_code"),
            "status": comp.get("status"),
            "ranking_stress_status": stress.get("status"),
            "comprehensive_indirect_eur": {
                o.get("code"): (o.get("science_indirect_breakdown") or {}).get("comprehensive_indirect_eur")
                for o in response.get("options") or []
            },
        }
    headline = response.get("headline") or {}
    detour = headline.get("detour_delay") or {}
    isolation = headline.get("isolation_exposure") or {}
    return {
        "event_id": response.get("event_id"),
        "closed_edge_count": response.get("closed_edge_count"),
        "detour_person_hours_p50": detour.get("p50"),
        "isolated_people_base": isolation.get("people_base"),
        "isolation_person_hours_p50": isolation.get("person_hours_p50"),
    }


def build_package(
    kind: str,
    request: dict[str, Any],
    response: dict[str, Any],
    *,
    offline_reproducible: bool,
    offline_note: str | None = None,
) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    run = response.get("run") or {}
    return {
        "schema": SCHEMA,
        "kind": kind,
        "endpoint": ENDPOINTS[kind],
        "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "run_id": run.get("run_id"),
        "code_version": run.get("code_version"),
        "network_version": run.get("network_version"),
        "offline_reproducible": offline_reproducible,
        "offline_note": offline_note,
        "digest": {
            "algorithm": "sha256",
            "scope": "canonical response JSON (sorted keys) excluding run.generated_at and "
                     "run.hazard_sources[].retrieved_at",
            "output_sha256": output_digest(response),
        },
        "decision": decision_summary(kind, response),
        "verify_with": "python scripts/rerun_review.py <this-file>.json",
        "request": request,
        "response": response,
    }


def validate_package(package: Any) -> None:
    if not isinstance(package, dict):
        raise ValueError("Review package must be a JSON object")
    if package.get("schema") != SCHEMA:
        raise ValueError(f"Unsupported review package schema: {package.get('schema')!r} (expected {SCHEMA})")
    if package.get("kind") not in KINDS:
        raise ValueError(f"Review package kind must be one of {KINDS}")
    for key in ("request", "response"):
        if not isinstance(package.get(key), dict):
            raise ValueError(f"Review package field '{key}' must be an object")
    digest = package.get("digest")
    if not isinstance(digest, dict) or not isinstance(digest.get("output_sha256"), str):
        raise ValueError("Review package is missing digest.output_sha256")


def verify_package(
    package: dict[str, Any],
    rerun: Callable[[str, dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    """Recheck integrity, rerun the stored request and compare against the stored output.

    Verdicts: ``match`` (rerun reproduces the stored output exactly), ``mismatch`` (it does not;
    differing fields listed), ``tampered`` (stored output no longer matches its own digest, so it was
    edited after export) and ``not_reproducible_offline`` (depends on live incident state).
    """
    validate_package(package)
    kind = package["kind"]
    stored = package["response"]
    stored_digest = package["digest"]["output_sha256"]
    recomputed = output_digest(stored)
    integrity_ok = recomputed == stored_digest
    stored_run = stored.get("run") or {}
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "kind": kind,
        "run_id": stored_run.get("run_id"),
        "integrity_ok": integrity_ok,
        "expected_output_sha256": stored_digest,
        "stored_output_sha256": recomputed,
        "package_code_version": stored_run.get("code_version"),
        "verifier_code_version": config.code_version(),
        "expected_decision": decision_summary(kind, stored),
    }
    if not integrity_ok:
        report.update(verdict="tampered", reason="The stored response no longer matches its own digest.")
        return report
    if not package.get("offline_reproducible", True):
        report.update(
            verdict="not_reproducible_offline",
            reason=package.get("offline_note") or "The run depends on live incident state.",
        )
        return report

    actual = rerun(kind, package["request"])
    actual_run = actual.get("run") or {}
    actual_digest = output_digest(actual)
    total, diffs = diff_outputs(stored, actual)
    report.update(
        rerun_output_sha256=actual_digest,
        rerun_run_id=actual_run.get("run_id"),
        run_id_match=actual_run.get("run_id") == stored_run.get("run_id"),
        code_version_match=actual_run.get("code_version") == stored_run.get("code_version"),
        network_version_match=actual_run.get("network_version") == stored_run.get("network_version"),
        actual_decision=decision_summary(kind, actual),
        differing_fields=total,
        differences=diffs,
    )
    report["decision_reproduced"] = report["actual_decision"] == report["expected_decision"]
    if actual_digest == stored_digest:
        report.update(verdict="match", reason="The rerun reproduces every stored field exactly.")
    else:
        causes = [
            label for label, ok in (
                ("code version differs", report["code_version_match"]),
                ("network data version differs", report["network_version_match"]),
                ("run inputs differ", report["run_id_match"]),
            ) if not ok
        ]
        report.update(
            verdict="mismatch",
            reason=f"{total} field(s) differ" + (f"; likely cause: {', '.join(causes)}" if causes else ""),
        )
    return report
