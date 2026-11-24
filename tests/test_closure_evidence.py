"""Closed crossings are labelled observed, derived or assumed from the evidence behind them."""
from __future__ import annotations

import pytest

from app import costs, network, review
from app.agent import tools
from app.hazard_adapters.base import incident_closure_basis


@pytest.mark.parametrize("evidence, rule, basis", [
    ([{"kind": "closure", "source": "Operator"}], "F1 closure record", "closure_record"),
    ([{"kind": "inundation", "source": "GFM"}, {"kind": "warning"}], "F3", "observed_hazard"),
    ([{"kind": "warning", "source": "MeteoAlarm"}], "F4 early warning", "early_warning"),
    ([], "F1 closure record or operator confirmation", "closure_record"),
    ([], "F4 early warning", "early_warning"),
])
def test_incident_basis_follows_the_evidence_the_fusion_used(evidence, rule, basis):
    out = incident_closure_basis({"id": "X1-1", "status": "s", "rule": rule, "evidence": evidence})
    assert out["basis"] == basis and out["incident"]["id"] == "X1-1"
    assert incident_closure_basis(None) == {"basis": "unspecified"}


def test_mapped_fire_extent_splits_inside_closures_from_buffer_only_closures():
    net = network.load_region("emsr738")
    res = costs.evaluate(net, tools.load_replay_fire(net, "EMSR738"), hours=72, journeys=1000, draws=0)
    ce = res["closure_evidence"]
    by_id = {r["id"]: r for r in ce["crossings"]}
    assert ce["basis"] == "hazard_footprint" and ce["buffer_m"] == 500
    assert by_id["X060"]["position"] == "inside" and by_id["X060"]["class"] == "derived"
    assert {by_id[c]["position"] for c in ("X059", "X061")} == {"buffer"}
    assert ce["assumed_crossings"] == ["X059", "X061"] and ce["counts"] == {"observed": 0, "derived": 1, "assumed": 2}
    assert (ce["edges_inside"], ce["edges_buffer_only"]) == (12, 6)
    gap = next(i for i, g in enumerate(res["data_gaps"]) if g.startswith("2 of 3 closed crossing(s) rest on an assumption"))
    assert "(X059)" in res["data_gaps"][gap] and res["data_gaps_bg"][gap].startswith("2 от 3 затворени прехода")


def test_analyst_crossing_list_is_a_what_if_not_a_reported_closure(client):
    res = client.post("/v1/costs/scenario", json={"crossings": ["X027", "X045"], "hours": 24, "draws": 0}).json()
    ce = res["closure_evidence"]
    assert ce["basis"] == "analyst_selected" and ce["confidence"] == "assumed"
    assert "DATEX" not in ce["source"] and ce["counts"]["assumed"] == 2
    assert not any("rest on an assumption" in g for g in res["data_gaps"])
    item = next(i for i in review.review_checklist("scenario", res)["items"] if i["id"] == "closure_evidence")
    assert "what-if" in item["check_en"] and item["evidence"] == "$.closure_evidence"


def test_live_incident_on_an_early_warning_asks_for_operator_confirmation(client):
    eng = client.app.state.engine
    saved = eng.snapshot
    warned = {"id": "INC-W1", "crossing": "X027", "name": "Test crossing", "status": "suspected", "rule": "F4 early warning",
              "opened_at": "2026-11-24T00:00:00Z", "params": {},
              "evidence": [{"signal": "s1", "source": "MeteoAlarm", "kind": "warning", "confidence": "official"}]}
    confirmed = dict(warned, id="INC-C1", status="confirmed", rule="F1",
                     evidence=[{"signal": "op", "source": "Operator", "kind": "closure", "confidence": "operator"}])
    try:
        eng.snapshot = {"version": 902, "incidents": [warned, confirmed]}
        res = client.post("/v1/costs/scenario", json={"event_id": "INC-W1", "hours": 12, "draws": 0}).json()
        ce = res["closure_evidence"]
        assert ce["basis"] == "early_warning" and ce["assumed_crossings"] == ["X027"]
        assert ce["incident"]["evidence"][0]["source"] == "MeteoAlarm" and ce["confidence"] == "assumed"
        assert any(g.startswith("1 of 1 closed crossing(s) rest on an assumption") for g in res["data_gaps"])
        item = next(i for i in review.review_checklist("scenario", res)["items"] if i["id"] == "closure_evidence")
        assert "Confirm these with the road operator" in item["check_en"] and "(X027)" in item["check_en"]

        ok = client.post("/v1/costs/scenario", json={"event_id": "INC-C1", "hours": 12, "draws": 0}).json()
        assert ok["closure_evidence"]["counts"] == {"observed": 1, "derived": 0, "assumed": 0}
        assert ok["closure_evidence"]["confidence"] == "reported"
        assert not any("rest on an assumption" in g for g in ok["data_gaps"])
    finally:
        eng.snapshot = saved
