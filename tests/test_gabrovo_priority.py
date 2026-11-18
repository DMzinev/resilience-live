"""Tests for the Gabrovo extension: NACH, repair units / cost, hybrid-F ordering and the /v1/priority endpoint.

The offline script unit tests need numpy / scipy / shapely (scripts/requirements-gabrovo.txt); without
them those script-math tests are skipped, while the bundled data & /v1/priority API tests always run.
"""
import importlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = str(ROOT / "scripts")


def _load_nach():
    np = pytest.importorskip("numpy")
    if SCRIPTS_DIR not in sys.path:
        sys.path.insert(0, SCRIPTS_DIR)
    import nach as nach_mod  # noqa: E402
    return np, nach_mod


def _load_rp():
    pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    pytest.importorskip("shapely")
    if SCRIPTS_DIR not in sys.path:
        sys.path.insert(0, SCRIPTS_DIR)
    import repair_priority as rp  # noqa: E402
    return rp


def _edge(a, b, nodes, *, road="residential", highway="residential", way=None, bridge=False, minutes=1.0):
    (la, lo), (lb, lob) = nodes[a], nodes[b]
    km = ((lb - la) * 110.54) ** 2 + ((lob - lo) * 81.0) ** 2
    return {"a": a, "b": b, "km": km ** 0.5, "min": minutes, "oneway": False, "way": way or f"w{a}-{b}",
            "road": road, "highway": highway, "bridge": bridge, "shape": [list(nodes[a]), list(nodes[b])]}


def _line(n):
    nodes = [[42.8, 25.0 + 0.002 * i] for i in range(n + 1)]
    return {"nodes": nodes, "edges": [_edge(i, i + 1, nodes) for i in range(n)]}


# --------------------------------------------------------------------------- NACH
def test_nach_straight_line_choice_matches_hand_count():
    np, nach_mod = _load_nach()
    r = nach_mod.nach(_line(5), workers=1)
    # segment k lies on every shortest path between the segments on its two sides: choice = left * right
    assert list(np.round(r["choice"])) == [0, 3, 4, 3, 0]


def test_nach_is_highest_in_the_middle_and_finite():
    np, nach_mod = _load_nach()
    r = nach_mod.nach(_line(7), workers=1)
    values = r["nach"]
    assert np.isfinite(values).all()
    assert values.argmax() == 3 and values[0] == 0.0 == values[6]


def test_nach_bend_costs_more_than_straight_continuation():
    _, nach_mod = _load_nach()
    nodes = [[42.8, 25.0], [42.8, 25.002], [42.8, 25.004], [42.802, 25.002]]     # 0-1-2 straight, 1-3 branches north
    data = {"nodes": nodes, "edges": [_edge(0, 1, nodes), _edge(1, 2, nodes), _edge(1, 3, nodes)]}
    active, adjacency, _ = nach_mod.build_segment_graph(data)
    cost = {j: c for j, c in adjacency[0]}
    assert cost[1] < cost[2]                    # straight on is cheaper than turning 90 degrees


# --------------------------------------------------------------------------- repair units and costs
def test_units_merge_connected_edges_of_the_same_road_only():
    rp = _load_rp()
    nodes = [[42.8, 25.0 + 0.002 * i] for i in range(7)]
    edges = [_edge(i, i + 1, nodes, road="44", highway="secondary", way=f"w{i}") for i in range(6)]
    data = {"nodes": nodes, "edges": edges, "places": []}
    units = rp.build_units(data, {0, 1, 4, 5}, {})
    assert sorted(len(u["edges"]) for u in units) == [2, 2]         # two separate floods on the same road = two sections


def test_units_of_unnamed_roads_follow_the_osm_way():
    rp = _load_rp()
    nodes = [[42.8, 25.0 + 0.002 * i] for i in range(4)]
    edges = [_edge(0, 1, nodes, way="A"), _edge(1, 2, nodes, way="B"), _edge(2, 3, nodes, way="B")]
    units = rp.build_units({"nodes": nodes, "edges": edges, "places": []}, {0, 1, 2}, {})
    assert sorted(len(u["edges"]) for u in units) == [1, 2]


def test_only_flooded_metres_are_charged():
    rp = _load_rp()
    a = rp.ASSUMPTIONS
    u = {"highway": "tertiary", "bridge": False, "length_m": 2000, "flooded_m": {"deep": 100.0},
         "bridge_flooded_m": {}, "bridge_length_m": 0, "bridge_count": 0}
    rp.cost_and_time(u)
    frac = a["damage_fraction_by_depth_class"]["deep"]
    assert u["cost_eur"] == round(100 * (a["cleanup_eur_per_m"] + a["repair_cost_eur_per_m"]["tertiary"] * frac))
    assert u["time_days"] == round(a["mobilisation_days"]["road"] + 100 / a["productivity_m_per_day"]["road"] * (1 + a["time_damage_multiplier"] * frac), 1)


def test_bridge_is_charged_as_a_whole_with_longer_mobilisation():
    rp = _load_rp()
    a = rp.ASSUMPTIONS
    u = {"highway": "primary", "bridge": True, "length_m": 60, "flooded_m": {}, "bridge_flooded_m": {"moderate": 20.0},
         "bridge_length_m": 60, "bridge_count": 1}
    rp.cost_and_time(u)
    d = a["damage_fraction_by_depth_class"]["moderate"]
    assert u["cost_eur"] == round(a["bridge_fixed_eur"] + 60 * a["bridge_eur_per_m"] * d)
    assert u["time_days"] >= a["mobilisation_days"]["bridge"]


# --------------------------------------------------------------------------- hybrid F on a toy network
def _toy():
    """A(0) - 1 - H(2) is the only way for A to reach the hospital; 1 - 3 is a dead-end spur."""
    nodes = [[42.80, 25.00], [42.80, 25.01], [42.80, 25.02], [42.81, 25.01]]
    edges = [_edge(0, 1, nodes, minutes=5), _edge(1, 2, nodes, minutes=5), _edge(1, 3, nodes, minutes=5)]
    return {
        "nodes": nodes, "edges": edges,
        "places": [{"name": "A", "kind": "village", "population": 1000, "node": 0, "lat": 42.8, "lon": 25.0},
                   {"name": "H", "kind": "town", "population": 500, "node": 2, "lat": 42.8, "lon": 25.02}],
        "hospitals": [{"name": "Hosp", "node": 2, "lat": 42.8, "lon": 25.02}],
        "services": [],
    }


def _units(data):
    units = [{"id": "U1", "edges": [1]}, {"id": "U2", "edges": [2]}]
    for u in units:
        u.update(cost_eur=1000, time_days=2.0)
    return units


def test_evaluator_counts_people_cut_off_from_the_hospital():
    rp = _load_rp()
    data = _toy()
    units = _units(data)
    ev = rp.Evaluator(data, units)
    assert ev.evaluate(frozenset())["access"]["life_critical"] == 1500
    closed = ev.evaluate(frozenset({"U1"}))
    assert closed["access"]["life_critical"] == 500 and closed["disconnected_pairs"] == 2
    assert ev.evaluate(frozenset({"U2"}))["access"]["life_critical"] == 1500      # the spur is irrelevant


def test_greedy_repairs_the_section_that_reconnects_people_first():
    rp = _load_rp()
    data = _toy()
    units = _units(data)
    ev = rp.Evaluator(data, units)
    obj = rp.Objective(ev, units, {"U1": 0.5, "U2": 0.5}, (0.4, 0.4, 0.2))
    seq = rp.greedy(obj, {u["id"]: u for u in units}, 1000.0, 2.0, workers=1)
    assert [s["unit"] for s in seq] == ["U1", "U2"]
    assert seq[0]["gain_b"] > 0 and seq[0]["gain_c"] > 0 and seq[1]["gain_b"] == 0 == seq[1]["gain_c"]


def test_exact_order_is_never_worse_than_greedy():
    rp = _load_rp()
    data = _toy()
    units = _units(data)
    obj = rp.Objective(rp.Evaluator(data, units), units, {"U1": 0.5, "U2": 0.5}, (0.4, 0.4, 0.2))
    check = rp.exact_order(obj, {u["id"]: u for u in units}, ["U1", "U2"], ["U2", "U1"])
    assert check["optimal_order"] == ["U1", "U2"]
    assert check["optimal_objective"] <= check["greedy_objective"]


def test_schedule_with_two_crews_overlaps_work():
    rp = _load_rp()
    units = {"U1": {"time_days": 4.0}, "U2": {"time_days": 3.0}, "U3": {"time_days": 2.0}}
    one = rp.schedule(["U1", "U2", "U3"], units, 1)
    two = rp.schedule(["U1", "U2", "U3"], units, 2)
    assert max(e for _, e in one.values()) == 9.0
    assert max(e for _, e in two.values()) == 5.0


# --------------------------------------------------------------------------- generated data and API
GABROVO = ROOT / "data" / "gabrovo.json"
PRIORITY = ROOT / "data" / "gabrovo_priority.json"


@pytest.mark.skipif(not GABROVO.exists(), reason="data/gabrovo.json not built")
def test_gabrovo_region_loads_with_its_own_regional_hospital():
    from app import network
    net = network.load_region("gabrovo")
    assert net.regional and "Габрово" in net.regional[0]["name"]
    assert len(net.data["nodes"]) > 5000 and net.data["crossings"]


@pytest.mark.skipif(not PRIORITY.exists(), reason="data/gabrovo_priority.json not built")
def test_priority_file_is_consistent_and_honestly_labelled():
    d = json.loads(PRIORITY.read_text(encoding="utf-8"))
    assert d["schema"] == "resilience-priority-v1"
    assert "NOT an observed" in d["hazard"]["label"] and d["hazard"]["confidence"] == "modelled"
    assert [r["step"] for r in d["sequence"]] == list(range(1, len(d["sequence"]) + 1))
    assert {r["unit"] for r in d["sequence"]} == {u["id"] for u in d["units"]}
    assert d["curve"][0]["harm"] == 1.0 and d["curve"][-1]["harm"] == 0.0
    assert abs(sum(d["weights"].values()) - 1.0) < 1e-6
    assert d["limitations"] and d["assumptions"]["provenance"].startswith("team_assumption")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("POLLING", "0")
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 't.db'}")
    from fastapi.testclient import TestClient
    from app import config, main
    importlib.reload(config)
    importlib.reload(main)
    with TestClient(main.app) as c:
        yield c


def test_priority_endpoint_validates_the_region(client):
    assert client.get("/v1/priority?region=nope").status_code == 404
    assert client.get("/v1/priority?region=burgas_south").status_code == 404      # no repair model for the pilot region


@pytest.mark.skipif(not PRIORITY.exists(), reason="data/gabrovo_priority.json not built")
def test_priority_endpoint_serves_the_gabrovo_result(client):
    r = client.get("/v1/priority?region=gabrovo")
    assert r.status_code == 200 and r.json()["region_key"] == "gabrovo" and r.json()["sequence"]


@pytest.mark.skipif(not GABROVO.exists(), reason="data/gabrovo.json not built")
def test_gabrovo_network_endpoint_and_cached_scenario_switch(client):
    r_net = client.get("/v1/network?region=gabrovo")
    assert r_net.status_code == 200
    assert len(r_net.json()["crossings"]) >= 300

    s1_payload = {"region": "burgas_south_rezovo", "crossings": ["X045", "X027"], "hours": 48, "journeys": 2500, "occupancy": 1.5}
    s2_payload = {"region": "emsr738", "event_id": "EMSR738", "traffic_mode": "road_class_default"}
    assert client.post("/v1/costs/scenario", json=s1_payload).status_code == 200
    assert client.post("/v1/costs/scenario", json=s2_payload).status_code == 200
    assert client.post("/v1/analyst/explain", json=s2_payload).status_code == 200
    # Cached repeat switch returns identical result cleanly
    r_s1_repeat = client.post("/v1/costs/scenario", json=s1_payload)
    r_s2_repeat = client.post("/v1/analyst/explain", json=s2_payload)
    assert r_s1_repeat.status_code == 200 and r_s1_repeat.json()["components"]["C3_isolation"]["people_isolated"] == 2485
    assert r_s2_repeat.status_code == 200 and r_s2_repeat.json()["narrative"]
