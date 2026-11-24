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


def test_live_incident_package_pins_the_record_and_reruns_after_the_feed_moves(client):
    eng = client.app.state.engine
    saved = eng.snapshot
    incident = {"id": "INC-T1", "crossing": "X027", "name": "Test crossing", "status": "confirmed",
                "rule": "F1", "opened_at": "2026-11-24T00:00:00Z", "params": {"expected_hours": 12},
                "evidence": []}
    try:
        eng.snapshot = {"version": 7, "incidents": [incident]}
        pkg = _package(client, "scenario", {"event_id": "INC-T1", "hours": 24})
        snap = pkg["source_snapshot"]
        assert pkg["offline_reproducible"] is True and "pins that incident record" in pkg["offline_note"]
        assert snap["kind"] == "live_incident" and snap["event_id"] == "INC-T1"
        assert snap["affected_crossings"] == ["X027"] and snap["situation_version"] == 7
        assert snap["incident"]["status"] == "confirmed"
        assert pkg["digest"]["source_snapshot_sha256"] == review.snapshot_digest(snap)
        item = next(i for i in pkg["review_checklist"]["items"] if i["id"] == "source_snapshot")
        assert "INC-T1" in item["check_en"] and "X027" in item["check_bg"]

        eng.snapshot = {"version": 8, "incidents": []}  # the incident has since closed
        report = client.post("/v1/review/verify", json=pkg).json()
        assert report["verdict"] == "match", report
        assert report["source_snapshot_ok"] is True
        assert report["source_snapshot"]["situation_version"] == 7

        edited = json.loads(json.dumps(pkg))
        edited["source_snapshot"]["affected_crossings"] = ["X028"]
        assert client.post("/v1/review/verify", json=edited).json()["verdict"] == "tampered"
        removed = json.loads(json.dumps(pkg))
        del removed["source_snapshot"]
        report = client.post("/v1/review/verify", json=removed).json()
        assert report["verdict"] == "tampered" and report["integrity_ok"] is False

        crossing_pkg = _package(client, "scenario", {"crossings": ["X027"], "hours": 24})
        assert "source_snapshot" not in crossing_pkg
        crossing_pkg["source_snapshot"] = snap
        crossing_pkg["digest"]["source_snapshot_sha256"] = review.snapshot_digest(snap)
        assert client.post("/v1/review/verify", json=crossing_pkg).status_code == 422
    finally:
        eng.snapshot = saved


def test_live_incident_package_pins_operator_params_and_rejects_edited_ones(client):
    eng = client.app.state.engine
    saved = eng.snapshot
    incident = {"id": "INC-T3", "crossing": "X027", "name": "Test crossing", "status": "confirmed",
                "rule": "F1", "opened_at": "2026-11-24T00:00:00Z",
                "params": {"vehicles_per_day": 3000, "occupancy": 1.8, "expected_hours": 30}, "evidence": []}
    try:
        eng.snapshot = {"version": 3, "incidents": [incident]}
        pkg = _package(client, "scenario", {"event_id": "INC-T3", "draws": 0})
        assert pkg["response"]["operator_inputs"]["used"] == {"expected_hours": 30, "vehicles_per_day": 3000,
                                                              "occupancy": 1.8}
        item = next(i for i in pkg["review_checklist"]["items"] if i["id"] == "operator_inputs")
        assert "vehicles per day 3000" in item["check_en"] and "заетост 1.8" in item["check_bg"]

        eng.snapshot = {"version": 4, "incidents": []}
        assert client.post("/v1/review/verify", json=pkg).json()["verdict"] == "match"

        edited = json.loads(json.dumps(pkg))
        edited["source_snapshot"]["incident"]["params"]["vehicles_per_day"] = 999999
        assert client.post("/v1/review/verify", json=edited).json()["verdict"] == "tampered"
        edited["digest"]["source_snapshot_sha256"] = review.snapshot_digest(edited["source_snapshot"])
        r = client.post("/v1/review/verify", json=edited)
        assert r.status_code == 422 and "vehicles_per_day" in r.text
    finally:
        eng.snapshot = saved


def test_compare_checklist_names_parameters_that_reverse_the_ranking(client):
    pkg = _package(client, "compare", {"daily_isolation_eur_per_person": 10, "mc_draws": 0})
    checklist = pkg["review_checklist"]
    items = {i["id"]: i for i in checklist["items"]}
    assert {"rerun", "inputs", "unverified_assumptions", "user_supplied_inputs", "data_gaps",
            "ranking_stress", "caveats"} <= set(items)
    assert "'reverses'" in items["ranking_stress"]["check_en"] and "'reverses'" in items["ranking_stress"]["check_bg"]
    sensitive = {p["parameter"]: p for p in checklist["decision_sensitive_parameters"]}
    assert sensitive["daily_isolation_eur_per_person"]["low_outcome"] == "reverses"
    assert checklist["caveats"] == pkg["response"]["comparison"]["decision_criteria"]["caveats"]
    assert checklist["user_supplied_inputs"] == ["economic.default_daily_isolation_cost_eur"]  # defaults stay team-owned
    crit = pkg["response"]["comparison"]["ranking_stress_test"]["critical_switch"]
    assert checklist["critical_switching_value"] == crit and crit["parameter"] == "journeys_a"
    assert f"above {crit['value']}" in items["switching_value"]["check_en"]
    assert f"над {crit['value']}" in items["switching_value"]["check_bg"]
    assert "joint_stress" not in items and checklist["joint_stress"] is None  # mc_draws=0 skips the joint test


def test_compare_checklist_flags_lower_regret_alternative(client):
    pkg = _package(client, "compare", {"daily_isolation_eur_per_person": 9.0, "journeys_a": 2500, "mc_draws": 60})
    checklist = pkg["review_checklist"]
    item = {i["id"]: i for i in checklist["items"]}["joint_stress"]
    assert checklist["joint_stress"]["robust_code"] == "bypass_b_then_a" and not checklist["joint_stress"]["robust_matches_base"]
    assert "(bypass_b_then_a) has a lower 90th-percentile regret" in item["check_en"]
    assert "по-ниско съжаление" in item["check_bg"] and item["evidence"] == "$.comparison.joint_stress_test"
    assert pkg["decision"]["lowest_p90_regret_code"] == "bypass_b_then_a"
    linked = pkg["response"]["comparison"]["joint_stress_test"]["linked"]
    assert checklist["joint_stress"]["linked_held_share"] == linked["held_share"]
    assert checklist["joint_stress"]["linked_changes_conclusion"] is linked["changes_conclusion"]
    assert f"and in {linked['held_share'] * 100:.0f}% when related assumptions move together" in item["check_en"]
    assert "когато свързаните допускания се променят заедно" in item["check_bg"]

def test_scenario_checklist_is_tamper_checked_and_signoff_is_reported(client):
    pkg = _package(client, "scenario", {"crossings": ["X045", "X027"], "hours": 48, "journeys": 2500,
                                        "occupancy": 1.5, "traffic_mode": "user"})
    checklist = pkg["review_checklist"]
    items = {i["id"]: i for i in checklist["items"]}
    assert {"rerun", "inputs", "unverified_assumptions", "data_gaps", "uncertainty"} <= set(items)
    assert "(journeys)" in items["inputs"]["check_en"] and "(journeys)" in items["inputs"]["check_bg"]
    assert checklist["data_gaps"] == pkg["response"]["data_gaps"]
    assert len(checklist["data_gaps_bg"]) == len(checklist["data_gaps"]) > 0
    assert checklist["user_supplied_inputs"] == [] and "user_supplied_inputs" not in items  # 1.0 is the default
    assert pkg["reviewer_signoff"]["outcome"] is None

    pkg["reviewer_signoff"].update(reviewer="A. Reviewer", outcome="accepted_with_caveats")
    report = client.post("/v1/review/verify", json=pkg).json()
    assert report["verdict"] == "match" and report["checklist_ok"] is True, report
    assert report["reviewer_signoff"]["outcome"] == "accepted_with_caveats"

    pkg["review_checklist"]["data_gaps"] = []
    report = client.post("/v1/review/verify", json=pkg).json()
    assert report["verdict"] == "tampered" and report["checklist_ok"] is False
    del pkg["review_checklist"]
    assert client.post("/v1/review/verify", json=pkg).json()["verdict"] == "tampered"

    pkg["reviewer_signoff"]["outcome"] = "approved"
    assert client.post("/v1/review/verify", json=pkg).status_code == 422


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
    assert "checks, intact" in ok.stdout

    tampered = subprocess.run([sys.executable, script, str(bad)], capture_output=True, text=True,
                              encoding="utf-8", env=env, cwd=tmp_path, timeout=180)
    assert tampered.returncode == 1
    assert "TAMPERED" in tampered.stdout

    env.pop("REVIEW_SEAL_KEY", None)
    unsealed = subprocess.run([sys.executable, script, str(good), "--require-seal"], capture_output=True,
                              text=True, encoding="utf-8", env=env, cwd=tmp_path, timeout=180)
    assert unsealed.returncode == 1, unsealed.stdout + unsealed.stderr
    assert "Verdict        : MATCH" in unsealed.stdout and "Seal           : none" in unsealed.stdout
    assert "Seal required but unsealed" in unsealed.stderr


def _verify(client, pkg) -> dict:
    return client.post("/v1/review/verify", json=pkg).json()


def test_browser_resaved_packages_still_verify(client):
    """The UI saves with JSON.stringify(pkg, null, 2): 30.0 becomes 30 and the map geometry is indented."""
    def js_resave(pkg: dict) -> bytes:
        def js_number(s: str):
            return int(float(s)) if float(s).is_integer() else float(s)
        return json.dumps(json.loads(json.dumps(pkg), parse_float=js_number), ensure_ascii=False,
                          indent=2).encode("utf-8")

    for kind, request in (("compare", {}), ("scenario", {"region": "emsr738", "event_id": "EMSR738",
                                                          "traffic_mode": "road_class_default"})):
        raw = js_resave(_package(client, kind, request))
        r = client.post("/v1/review/verify", content=raw, headers={"Content-Type": "application/json"})
        assert r.status_code == 200, (kind, r.status_code)
        report = r.json()
        assert report["verdict"] == "match" and report["canonical_version"] == 2, (kind, report.get("reason"))
    assert len(raw) > 4_000_000


def test_packages_exported_before_canonical_numbers_still_verify(client):
    pkg = _package(client, "compare", {})
    digest = pkg["digest"]
    del digest["canonical_version"]
    digest["output_sha256"] = review.output_digest(pkg["response"], version=1)
    digest["checklist_sha256"] = review.checklist_digest(pkg["review_checklist"], version=1)
    assert digest["output_sha256"] != review.output_digest(pkg["response"])
    report = _verify(client, pkg)
    assert report["verdict"] == "match" and report["canonical_version"] == 1, report.get("reason")
    digest["canonical_version"] = 3
    assert client.post("/v1/review/verify", json=pkg).status_code == 422


def test_sealed_package_detects_request_edits_but_not_signoff(client, monkeypatch):
    key = "k" * 40
    monkeypatch.setenv("REVIEW_SEAL_KEY", key)
    pkg = _package(client, "compare", {})
    assert pkg["seal"]["algorithm"] == "hmac-sha256" and pkg["seal"]["key_id"] == review.seal_key_id(key)
    assert key not in json.dumps(pkg)

    pkg["reviewer_signoff"].update(reviewer="A. Reviewer", outcome="accepted")
    report = _verify(client, pkg)
    assert report["verdict"] == "match" and report["seal"]["status"] == "valid", report

    edited = json.loads(json.dumps(pkg))
    edited["request"]["daily_isolation_eur_per_person"] = 10
    report = _verify(client, edited)
    assert report["verdict"] == "tampered" and report["seal"]["status"] == "invalid"
    assert report["integrity_ok"] is False

    monkeypatch.setenv("REVIEW_SEAL_KEY", "z" * 40)
    report = _verify(client, pkg)
    assert report["verdict"] == "match" and report["seal"]["status"] == "unverifiable"
    assert review.seal_key_id("z" * 40) in report["seal"]["reason"]
    monkeypatch.delenv("REVIEW_SEAL_KEY")
    assert _verify(client, pkg)["seal"]["status"] == "unverifiable"

    monkeypatch.setenv("REVIEW_SEAL_KEY", "too-short")
    assert "seal" not in _package(client, "compare", {})
    pkg["seal"]["algorithm"] = "none"
    assert client.post("/v1/review/verify", json=pkg).status_code == 422
