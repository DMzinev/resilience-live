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
        res = client.post("/v1/costs/scenario", json={"event_id": "INC-W1", "hours": 12, "draws": 0,
                                                     "traffic_mode": "road_class_default", "include_brief": True}).json()
        assert "If they stay open, C1 detour delay falls from" in res["brief"]["narrative"]
        assert res["brief"]["narrative_bg"] and "Ако останат отворени, C1" in res["brief"]["narrative_bg"]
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
        assert "evidence_only" not in ok["closure_evidence"]

        eo = ce["evidence_only"]
        c1 = next(m for m in eo["metrics"] if m["key"] == "c1_person_hours")
        assert eo["method"] == "no_closure" and c1["full"] > 0 and c1["evidence_only"] == 0 and c1["assumed_share"] == 1.0
    finally:
        eng.snapshot = saved


def test_evidence_only_rerun_shows_how_much_rests_on_the_buffer(client):
    res = client.post("/v1/costs/scenario", json={"region": "emsr738", "event_id": "EMSR738",
                                                 "traffic_mode": "road_class_default", "include_brief": True}).json()
    eo = res["closure_evidence"]["evidence_only"]
    rows = {m["key"]: m for m in eo["metrics"]}
    assert eo["method"] == "zero_buffer" and eo["buffer_m_removed"] == 500
    assert (rows["isolated_people"]["full"], rows["isolated_people"]["evidence_only"]) == (552, 279)
    assert rows["isolated_people"]["assumed_share"] == 0.495 and rows["life_critical_people"]["assumed_share"] == 0.682
    assert (rows["facilities_closed"]["evidence_only"], rows["facilities_closed"]["assumed_share"]) == (0, 1.0)
    assert res["headline"]["isolation_exposure"]["people_base"] == 552

    assert "Without the buffer, C3 isolation falls from 552 to 279 residents" in res["brief"]["narrative"]
    assert res["brief"]["narrative_bg"] and "Без буфера C3 изолацията спада от 552 на 279 жители" in res["brief"]["narrative_bg"]
    cl = review.review_checklist("scenario", res)
    item = next(i for i in cl["items"] if i["id"] == "closure_evidence")
    assert "C2 residents losing life-critical access 400 → 127 (68.2% rests on them)" in item["check_en"]
    assert "(68,2% почива на тях)" in item["check_bg"] and "service_hours" in cl["closure_evidence"]["assumed_shares"]


def test_analyst_crossing_list_has_no_evidence_only_rerun(client):
    res = client.post("/v1/costs/scenario", json={"crossings": ["X027"], "hours": 12, "draws": 0}).json()
    assert "evidence_only" not in res["closure_evidence"]


def test_uploaded_footprint_gets_the_evidence_only_rerun(client):
    c = network.load().crossings["X027"]
    lat, lon = c["lat"], c["lon"]
    box = [[lon - d1, lat - d2] for d1, d2 in ((0.004, 0.004), (-0.004, 0.004), (-0.004, -0.004), (0.004, -0.004), (0.004, 0.004))]
    gj = {"type": "Polygon", "coordinates": [box]}

    def upload(buffer_m):
        return client.post("/v1/hazards/upload", json={"geojson": gj, "hours": 24, "buffer_m": buffer_m,
                                                       "traffic_mode": "road_class_default"}).json()["closure_evidence"]

    wide = upload(1500)
    rows = {m["key"]: m for m in wide["evidence_only"]["metrics"]}
    assert wide["counts"]["assumed"] == 2 and wide["evidence_only"]["buffer_m_removed"] == 1500
    assert rows["isolated_people"]["evidence_only"] == 0 and rows["isolated_people"]["assumed_share"] == 1.0
    assert rows["c1_person_hours"]["evidence_only"] > rows["c1_person_hours"]["full"]
    assert rows["c1_person_hours"]["assumed_share"] is None
    assert "evidence_only" not in upload(0)


def test_fewer_closures_raising_a_value_gets_no_share():
    full = {"headline": {"detour_delay": {"base": 50.0}, "isolation_exposure": {"people_base": 10}}}
    ev = {"headline": {"detour_delay": {"base": 80.0}, "isolation_exposure": {"people_base": 0}}}
    rows = {m["key"]: m for m in costs.evidence_only_comparison(full, ev, "zero_buffer", 500)["metrics"]}
    assert rows["c1_person_hours"]["assumed_share"] is None and rows["c1_person_hours"]["comparable"] is False
    assert rows["isolated_people"]["assumed_share"] == 1.0
    assert rows["facilities_closed"]["full"] is None and rows["facilities_closed"]["comparable"] is False
