"""Reproducible review packages: export, offline rerun, tamper and mismatch detection (plan section 4.E)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from app import costs, review

ROOT = Path(__file__).resolve().parent.parent


def _package(client, kind: str, request: dict) -> dict:
    r = client.post("/v1/review/package", json={"kind": kind, "request": request})
    assert r.status_code == 200, r.text
    return r.json()


def test_compare_package_reruns_to_exact_match(client):
    pkg = _package(client, "compare", {"daily_isolation_eur_per_person": 30})
    assert pkg["schema"] == review.SCHEMA and pkg["offline_reproducible"] is True
    assert pkg["request"]["mc_draws"] == 200  # API defaults are stored explicitly
    assert pkg["digest"]["output_sha256"] == review.output_digest(pkg["response"])
    assert pkg["decision"]["lower_cost_code"] == "bypass_b_then_a"

    report = client.post("/v1/review/verify", json=pkg).json()
    assert report["verdict"] == "match", report
    assert report["integrity_ok"] and report["run_id_match"] and report["decision_reproduced"]
    assert report["differing_fields"] == 0


def test_edited_output_is_reported_as_tampered(client):
    pkg = _package(client, "compare", {})
    pkg["response"]["options"][0]["science_indirect_breakdown"]["comprehensive_indirect_eur"] += 1
    report = client.post("/v1/review/verify", json=pkg).json()
    assert report["verdict"] == "tampered"
    assert report["integrity_ok"] is False


def test_changed_inputs_give_mismatch_with_field_level_diffs(client):
    pkg = _package(client, "compare", {})
    pkg["request"]["daily_isolation_eur_per_person"] = 10
    report = client.post("/v1/review/verify", json=pkg).json()
    assert report["verdict"] == "mismatch"
    assert report["run_id_match"] is False and "run inputs differ" in report["reason"]
    assert report["differing_fields"] > 0
    paths = {d["path"] for d in report["differences"]}
    assert "$.comparison.decision_criteria.assumed_isolation_eur_per_person_day" in paths
    long_text = [d for d in report["differences"] if d["path"].endswith("statement_en")]
    assert long_text and long_text[0]["expected"] != long_text[0]["actual"]


def test_scenario_verify_reruns_without_cache(client):
    with patch.object(costs, "evaluate", wraps=costs.evaluate) as evaluate:
        pkg = _package(client, "scenario", {"crossings": ["X027"], "hours": 48, "include_brief": True})
        assert pkg["request"]["include_brief"] is False and "brief" not in pkg["response"]
        report = client.post("/v1/review/verify", json=pkg).json()
    assert evaluate.call_count == 2
    assert report["verdict"] == "match", report
    assert report["differing_fields"] == 0


def test_invalid_packages_are_rejected(client):
    assert client.post("/v1/review/verify", json={"schema": "other"}).status_code == 422
    assert client.post("/v1/review/verify", content=b"not json",
                       headers={"Content-Type": "application/json"}).status_code == 422
    assert client.post("/v1/review/package", json={"kind": "compare",
                                                   "request": {"repair_days_a": -1}}).status_code == 422


def test_cli_reruns_package_offline(client, tmp_path):
    pkg = _package(client, "compare", {})
    good = tmp_path / "good.json"
    good.write_text(json.dumps(pkg), encoding="utf-8")
    pkg["response"]["comparison"]["lower_cost_code"] = "first_a"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(pkg), encoding="utf-8")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    script = str(ROOT / "scripts" / "rerun_review.py")

    ok = subprocess.run([sys.executable, script, str(good)], capture_output=True, text=True,
                        encoding="utf-8", env=env, cwd=tmp_path, timeout=180)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "Verdict        : MATCH" in ok.stdout

    tampered = subprocess.run([sys.executable, script, str(bad)], capture_output=True, text=True,
                              encoding="utf-8", env=env, cwd=tmp_path, timeout=180)
    assert tampered.returncode == 1
    assert "TAMPERED" in tampered.stdout
