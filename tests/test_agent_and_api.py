"""Tests for WP5 (AI Analyst Agent + Guardrails), WP7 (Galileo mock CAP), and new v1 API endpoints."""
from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from app import galileo, network
from app.agent import analyst, tools, validator


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("POLLING", "0")
    monkeypatch.setenv("OPERATOR_KEY", "test-key")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 't2.db'}")
    from app import config, main
    importlib.reload(config)
    importlib.reload(main)
    with TestClient(main.app) as c:
        yield c


def test_acceptance_4_validator_rejects_hallucinated_number_unsafe_claim_and_missing_evidence():
    net = network.load()
    scen = tools.run_scenario(net=net, crossings=["X045"], hours=24.0, journeys=1000, occupancy=1.5)
    tool_outputs = {"scenario": scen, "data_gaps": scen["data_gaps"]}
    p50 = scen["headline"]["person_hours_p50"]

    # Valid response passes
    good = {
        "headline": {"person_hours_p50": p50, "p10": scen["headline"]["person_hours_p10"],
                     "p90": scen["headline"]["person_hours_p90"], "unit": "person-hours"},
        "top_settlements": [],
        "priority_actions": [{"action": "Verify X045", "reason": "Confirmed impact", "evidence_ids": ["X045"]}],
        "assumptions": [],
        "data_gaps": scen["data_gaps"],
        "confidence": "medium",
        "narrative": f"Modelled headline impact for X045 is {p50} person-hours.",
    }
    assert validator.validate_response(good, tool_outputs)

    # Hallucinated number 987654 absent from tool outputs MUST fail
    bad_num = dict(good, narrative=f"Modelled impact is 987654 person-hours across {p50} cases.")
    with pytest.raises(validator.ValidationError, match="Numeric guardrail failed"):
        validator.validate_response(bad_num, tool_outputs)

    # Claiming "safe" while data_gaps exist MUST fail
    bad_safe = dict(good, data_gaps=["Missing Tier 2 facilities"], narrative=f"Other routes are safe with {p50} person-hours.")
    with pytest.raises(validator.ValidationError, match="Safety-claim guardrail failed"):
        validator.validate_response(bad_safe, tool_outputs)

    # Missing or bogus evidence_id MUST fail
    bad_ev = dict(good, priority_actions=[{"action": "Do something", "reason": "Because", "evidence_ids": ["FAKE-999"]}])
    with pytest.raises(validator.ValidationError, match="unknown evidence_ids"):
        validator.validate_response(bad_ev, tool_outputs)


def test_analyst_with_mocked_llm_and_deterministic_fallback():
    net = network.load()
    # Deterministic fallback works without any LLM key
    brief = analyst.explain_scenario(net=net, crossings=["X027"], hours=24.0, journeys=1500, occupancy=1.5, use_cache=False)
    assert brief["mode"] == "deterministic_explainer"
    assert brief["headline"]["person_hours_p50"] is not None
    assert brief["priority_actions"]

    # Mocked LLM returning grounded response passes
    def good_llm(_prompt, tool_outputs):
        sc = tool_outputs["scenario"]
        p50 = sc["headline"]["person_hours_p50"]
        return {
            "headline": {"person_hours_p50": p50, "p10": sc["headline"]["person_hours_p10"],
                         "p90": sc["headline"]["person_hours_p90"], "unit": "person-hours"},
            "top_settlements": [],
            "priority_actions": [{"action": "Inspect X027", "reason": "Detour delay", "evidence_ids": ["X027"]}],
            "assumptions": [],
            "data_gaps": sc["data_gaps"],
            "confidence": "medium",
            "narrative": f"Closure of X027 produces {p50} person-hours.",
        }

    llm_brief = analyst.explain_scenario(
        net=net, crossings=["X027"], hours=24.0, journeys=1500, occupancy=1.5, llm_fn=good_llm, use_cache=False
    )
    assert llm_brief["mode"] == "llm_validated"

    # Mocked LLM inventing a number is rejected
    def bad_llm(_prompt, tool_outputs):
        r = good_llm(_prompt, tool_outputs)
        r["narrative"] = "Closure costs 777777 person-hours."
        return r

    with pytest.raises(validator.ValidationError):
        analyst.explain_scenario(
            net=net, crossings=["X027"], hours=24.0, journeys=1500, occupancy=1.5, llm_fn=bad_llm, use_cache=False
        )


def test_compare_tool_and_galileo_cap_prototype():
    net = network.load()
    cmp = tools.compare({"crossings": ["X045"], "hours": 24}, {"crossings": ["X027"], "hours": 24}, net=net)
    assert cmp["lower_consequence"] in ("scenario_a", "scenario_b", "equal_or_unknown")

    cap = galileo.mock_cap_alert(incident_id="INC-1", crossing_name="Test bridge", lat=42.15, lon=27.85, people_isolated=120)
    assert cap["prototype_only"] is True
    assert cap["operational"] is False
    assert "<status>Test</status>" in cap["cap_xml"]
    assert "Test bridge" in cap["cap_xml"]


def test_new_v1_endpoints(client):
    r_assump = client.get("/v1/assumptions")
    assert r_assump.status_code == 200
    assert r_assump.json()["assumptions"]
    assert any("Copernicus" in a for a in r_assump.json()["attribution"])

    r_haz = client.get("/v1/hazards")
    assert r_haz.status_code == 200
    assert any(h["event_id"] == "EMSR738" for h in r_haz.json()["hazards"])

    r_fp = client.get("/v1/hazards/EMSR738/footprint")
    assert r_fp.status_code == 200
    assert r_fp.json()["hazard"] == "fire"
    assert r_fp.json()["has_overlap"] is False

    r_cost = client.post("/v1/costs/scenario", json={
        "crossings": ["X045"], "hours": 48, "traffic_mode": "road_class_default", "seasonal_multiplier": 2.0
    })
    assert r_cost.status_code == 200
    body = r_cost.json()
    assert body["headline"]["person_hours_p50"] > 0
    assert body["components"]["C3_isolation"]["people_isolated"] > 0

    r_exp = client.post("/v1/analyst/explain", json={"crossings": ["X045"], "hours": 24, "journeys": 1000, "occupancy": 1.5})
    assert r_exp.status_code == 200
    assert r_exp.json()["narrative"]
    assert r_exp.json()["priority_actions"]

    r_cap = client.get("/v1/galileo/cap/X045")
    assert r_cap.status_code == 200
    assert r_cap.json()["prototype_only"] is True
