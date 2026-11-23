"""Repair-option comparison, detour search and live situation build."""
from __future__ import annotations

import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from app import costs, i18n_bg, network, situation
from app.sources import datex


def test_compare_repair_options_graph_driven_region_and_stock_depletion():
    # Dynamic graph computation on Gabrovo crossings without Tsarevo frozen literals
    net = network.load_region("gabrovo")
    ranked = network.bridges(net)["crossings"]
    c_a, c_b = ranked[0]["id"], ranked[1]["id"]
    dyn = costs.compare_repair_options(
        region="gabrovo",
        crossing_a=c_a,
        crossing_b=c_b,
        stock_depletion_threshold_days=2.0,
        stock_depletion_multiplier=1.5,
    )
    assert dyn["case_study"]["id"].startswith("dynamic_gabrovo_")
    assert dyn["case_study"]["dynamic_from_network"] is True
    assert dyn["parameters"]["stock_depletion_threshold_days"] == 2.0


def test_dynamic_comparison_withholds_unavailable_bypass_values():
    # burgas_south X005 (detour) vs X045 (isolating): computable, but no 4x4 bypass extract is evaluated.
    dyn = costs.compare_repair_options(region="burgas_south", crossing_a="X005", crossing_b="X045", mc_draws=20)
    assert dyn["comparison"]["lower_cost_code"] == "first_b"
    assert [o["available"] for o in dyn["options"]] == [True, True, True, False]
    byp = dyn["options"][3]
    assert byp["code"] == "bypass_b_then_a"
    for key in ("hospital_cut_days", "road_a_closed_days", "bypass_b_active_days", "total_indirect_eur",
                "transport_only_eur", "comprehensive_saved_vs_no_action_eur", "hospital_constraint_breached",
                "permanent_repairs_complete_day", "monte_carlo", "win_probability", "avoided_c3_person_hours"):
        assert byp[key] is None, key
    assert byp["timeline"] == []
    assert all(v is None for v in byp["science_indirect_breakdown"].values())
    assert "regain" not in byp["opportunity_cost"]["banner_en"]
    assert all(v is None for v in dyn["cost_of_delay"]["road_b_bypass_24h"].values())
    assert set(dyn["comparison"]["win_probabilities"]) == {"first_a", "first_b"}
    # Options that exist keep their computed values.
    assert all(o["science_indirect_breakdown"]["comprehensive_indirect_eur"] for o in dyn["options"][:3])

    fixture = costs.compare_repair_options(mc_draws=0)
    assert all(o["available"] for o in fixture["options"])
    assert fixture["cost_of_delay"]["road_b_bypass_24h"]["eur_per_day"] > 0


def test_comparison_caveats_have_aligned_bulgarian_text_and_unambiguous_verdicts():
    cyrillic = lambda s: any("\u0400" <= ch <= "\u04ff" for ch in s)
    dyn = costs.compare_repair_options(region="burgas_south", crossing_a="X005", crossing_b="X045", mc_draws=0, journeys_a=None)
    fixture = costs.compare_repair_options(mc_draws=0)
    for result in (dyn, fixture):
        assert len(result["data_gaps_bg"]) == len(result["data_gaps"]) > 0
        assert all(cyrillic(g) for g in result["data_gaps_bg"])
        dc = result["comparison"]["decision_criteria"]
        assert len(dc["caveats_bg"]) == len(dc["caveats"])
        assert all(cyrillic(c) for c in dc["caveats_bg"])
    assert any("journeys_a" in g for g in dyn["data_gaps_bg"])
    assert any("Option 3 is not modelled" in g for g in dyn["data_gaps"])
    assert fixture["comparison"]["decision_criteria"]["caveats_bg"]
    # A non-lowest verdict must not attach that option's isolation days to the "lowest" comparator.
    loser = next(o for o in fixture["options"] if o["option"] in (1, 2, 3) and not o["is_lower_cost"])
    assert loser["verdict_en"].endswith("vs lowest under these assumptions")
    assert loser["verdict_bg"].endswith("спрямо най-ниския при тези допускания")
    # Bulgarian text uses Bulgarian digit grouping; English and numeric fields are unchanged.
    assert "," in loser["verdict_en"] and "," not in loser["verdict_bg"] and "\u00a0" in loser["verdict_bg"]
    assert isinstance(loser["difference_from_lowest_eur"], int)


def test_decision_criteria_separate_access_from_assumed_isolation_value():
    base = costs.compare_repair_options()
    zero = costs.compare_repair_options(daily_isolation_eur_per_person=0.0)
    dc, dc0 = base["comparison"]["decision_criteria"], zero["comparison"]["decision_criteria"]

    # Changing only the assumed isolation value flips the monetised winner but not the non-monetary frontier.
    assert base["comparison"]["lower_cost_code"] == "bypass_b_then_a"
    assert zero["comparison"]["lower_cost_code"] == "first_a"
    strip = lambda d: [(o["code"], o["non_isolation_eur"], o["isolated_person_days"]) for o in d["options"]]
    assert strip(dc) == strip(dc0)
    assert dc["pareto_codes"] == dc0["pareto_codes"] == ["first_a", "bypass_b_then_a"]
    assert dc["status"] == "trade_off"

    # B-first is dominated: costlier than A-first and more isolation than the bypass.
    first_b = next(o for o in dc["options"] if o["code"] == "first_b")
    assert first_b["pareto_efficient"] is False

    # Break-even reconciles with the existing switching rate, with and without stock depletion.
    (t,) = dc["trade_offs"]
    assert t["break_even_isolation_eur_per_person_day"] == base["comparison"]["switching_isolation_eur_per_person_day_opt1_vs_opt3"]
    assert t["preferred_at_assumed_rate"] == "bypass_b_then_a"
    assert dc0["trade_offs"][0]["preferred_at_assumed_rate"] == "first_a"
    dep = costs.compare_repair_options(stock_depletion_threshold_days=3.0, stock_depletion_multiplier=2.0)
    dep_dc = dep["comparison"]["decision_criteria"]
    assert dep_dc["trade_offs"][0]["break_even_isolation_eur_per_person_day"] == dep["comparison"]["switching_isolation_eur_per_person_day_opt1_vs_opt3"]
    assert strip(dep_dc) == strip(dc)
    assert "uplift" in dep_dc["statement_en"]

    # Euros exclude the assumed valuation; person-days are population x isolated days.
    pop = base["parameters"]["scaled_isolated_population_b"]
    for o, row in zip([o for o in base["options"] if o["option"] in (1, 2, 3)], dc["options"]):
        sb = o["science_indirect_breakdown"]
        assert row["non_isolation_eur"] == sb["comprehensive_indirect_eur"] - sb["isolation_cost_eur_assumed"] - sb["stock_depletion_surcharge_eur"]
        assert row["isolated_person_days"] == round(pop * o["hospital_cut_days"])


def test_decision_criteria_insufficient_data_without_traffic():
    dc = costs.compare_repair_options(journeys_a=None)["comparison"]["decision_criteria"]
    assert dc["status"] == "insufficient_data"
    assert dc["pareto_codes"] == [] and dc["trade_offs"] == []
    assert all(o["non_isolation_eur"] is None for o in dc["options"])


def test_decision_criteria_do_not_require_an_isolation_price(client):
    base = costs.compare_repair_options(mc_draws=0)
    response = client.post("/v1/costs/compare", json={
        "daily_isolation_eur_per_person": None,
        "stock_depletion_threshold_days": 3.0,
        "stock_depletion_multiplier": 2.0,
        "mc_draws": 0,
    })
    assert response.status_code == 200
    result = response.json()
    dc = result["comparison"]["decision_criteria"]
    assert result["comparison"]["status"] == "insufficient_data"
    assert dc["status"] == "trade_off"
    assert dc["options"] == base["comparison"]["decision_criteria"]["options"]
    assert dc["trade_offs"][0]["break_even_isolation_eur_per_person_day"] == 5.47
    assert dc["trade_offs"][0]["preferred_at_assumed_rate"] is None
    for option in result["options"]:
        sb = option["science_indirect_breakdown"]
        assert sb["comprehensive_indirect_eur"] is None
        assert sb["isolation_cost_eur_assumed"] is None
        assert sb["non_isolation_eur"] == option["transport_only_eur"] + sb["emergency_logistics_eur"]


def test_ranking_stress_test_names_single_assumption_reversals():
    base = costs.compare_repair_options(mc_draws=0)["comparison"]
    st = base["ranking_stress_test"]
    assert st["status"] == "stable" and st["base_winner_code"] == base["lower_cost_code"] == "bypass_b_then_a"
    rows = {r["parameter"]: r for r in st["rows"]}
    assert (rows["repair_days_b"]["low"]["value"], rows["repair_days_b"]["high"]["value"]) == (4.5, 7.5)
    assert rows["seasonal_multiplier"]["low"]["outcome"] == "not_tested"  # x0.8 is clamped to the 1.0 input floor
    assert "bypass_setup_eur" not in rows and st["tested_endpoints"] == st["held_endpoints"] == 17
    edge = costs.compare_repair_options(repair_days_b=7.5, mc_draws=0)["comparison"]
    assert rows["repair_days_b"]["high"]["margin_eur"] == edge["difference_vs_runner_up_eur"]

    near = costs.compare_repair_options(daily_isolation_eur_per_person=10.0, mc_draws=0)["comparison"]["ranking_stress_test"]
    assert near["status"] == "reverses"
    assert ("daily_isolation_eur_per_person", "low") in {(r["parameter"], r["side"]) for r in near["reversals"]}
    assert all(r["winner_code"] == "first_a" for r in near["reversals"])
    assert costs.compare_repair_options(daily_isolation_eur_per_person=8.0, mc_draws=0)["comparison"]["lower_cost_code"] == "first_a"
    assert "Isolation cost 8 EUR/person-day → A first" in near["statement_en"]
    assert "Разход за изолация 8 €/човеко-ден → Първо А" in near["statement_bg"]

    priced = costs.compare_repair_options(bypass_setup_eur=45000, mc_draws=0)["comparison"]["ranking_stress_test"]
    assert {"bypass_days_b", "bypass_setup_eur"} <= {r["parameter"] for r in priced["rows"]}
    dyn = costs.compare_repair_options(region="burgas_south", crossing_a="X027", crossing_b="X045", mc_draws=0)
    assert not {"bypass_days_b", "bypass_setup_eur"} & {r["parameter"] for r in dyn["comparison"]["ranking_stress_test"]["rows"]}

    tie = costs.compare_repair_options(journeys_a=0, daily_isolation_eur_per_person=0, emergency_logistics_eur_per_person_day=0, mc_draws=0)
    assert tie["comparison"]["ranking_stress_test"]["status"] == "not_applicable"
    assert tie["comparison"]["ranking_stress_test"]["rows"] == []
    assert tie["comparison"]["ranking_stress_test"]["critical_switch"] is None


def test_switching_values_locate_where_the_ranking_changes():
    base = costs.compare_repair_options(mc_draws=0)["comparison"]
    st = base["ranking_stress_test"]
    rows = {r["parameter"]: r for r in st["rows"]}
    iso = rows["daily_isolation_eur_per_person"]["switching"]["low"]
    assert iso["status"] == "found" and iso["winner_code"] == "first_a" and not iso["within_band"]
    assert iso["value"] == base["switching_vs_winner"]["isolation_eur_per_person_day"]  # matches the analytic break-even
    below = costs.compare_repair_options(daily_isolation_eur_per_person=iso["value"] * 0.99, mc_draws=0, _stress=False)
    above = costs.compare_repair_options(daily_isolation_eur_per_person=iso["value"] * 1.01, mc_draws=0, _stress=False)
    assert (below["comparison"]["lower_cost_code"], above["comparison"]["lower_cost_code"]) == ("first_a", "bypass_b_then_a")
    assert rows["seasonal_multiplier"]["switching"]["low"]["status"] == "at_limit"
    assert rows["emergency_logistics_eur_per_person_day"]["switching"]["high"]["status"] == "none_to_limit"
    crit = st["critical_switch"]
    assert crit == st["switching_values"][0]
    assert all(abs(s["change_pct"]) >= abs(crit["change_pct"]) for s in st["switching_values"])
    assert "Smallest single change that alters the ranking" in st["statement_en"]
    assert "Най-малката самостоятелна промяна" in st["statement_bg"]

    priced = costs.compare_repair_options(bypass_setup_eur=45000, mc_draws=0)["comparison"]
    setup = {r["parameter"]: r for r in priced["ranking_stress_test"]["rows"]}["bypass_setup_eur"]["switching"]["high"]
    assert setup["value"] == 45000 + priced["difference_vs_runner_up_eur"]  # setup cost is additive, so the switch is exact

    near = costs.compare_repair_options(daily_isolation_eur_per_person=10.0, mc_draws=0)["comparison"]["ranking_stress_test"]
    for r in near["rows"]:
        for side in ("low", "high"):
            if r[side]["outcome"] == "reverses":
                assert r["switching"][side]["status"] == "found" and r["switching"][side]["within_band"], r["parameter"]
    assert near["critical_switch"]["parameter"] == "journeys_a" and near["critical_switch"]["side"] == "high"


def test_joint_stress_test_redraws_all_assumptions_and_reports_regret():
    base = costs.compare_repair_options(mc_draws=60)["comparison"]
    js = base["joint_stress_test"]
    assert js["method"] == "joint_band_draws_full_rerun" and js["seed"] == 42 and js["evaluated"] == 60
    assert js["status"] == "holds_in_all_draws" and js["held_share"] == 1.0 and js["min_margin_eur"] > 0
    assert js["robust_code"] == js["base_winner_code"] == base["lower_cost_code"] and js["robust_matches_base"]
    leader = next(r for r in js["regret_by_option"] if r["code"] == js["base_winner_code"])
    assert leader["max_regret_eur"] == 0 and leader["lowest_share"] == 1.0
    assert js == costs.compare_repair_options(mc_draws=60)["comparison"]["joint_stress_test"]  # seeded, reproducible

    # The legacy comparison Monte Carlo scales value of time and isolation by one shared factor, so it cannot vary
    # their ratio; full joint re-runs can, and here they disagree with the legacy share.
    near = costs.compare_repair_options(daily_isolation_eur_per_person=10.0, mc_draws=200)
    jn = near["comparison"]["joint_stress_test"]
    assert jn["status"] == "changes_in_some_draws" and set(jn["winner_shares"]) == {"bypass_b_then_a", "first_a"}
    regret = {r["code"]: r for r in jn["regret_by_option"]}
    assert jn["robust_code"] == "bypass_b_then_a"
    assert regret["bypass_b_then_a"]["p90_regret_eur"] < regret["first_a"]["p90_regret_eur"]
    legacy = {o["code"]: o["win_probability"] for o in near["options"]}
    assert abs(legacy["bypass_b_then_a"] - regret["bypass_b_then_a"]["lowest_share"]) > 0.05
    assert {d["parameter"] for d in jn["drivers"][:2]} & {"journeys_a", "daily_isolation_eur_per_person"}
    assert "90th-percentile regret" in jn["statement_en"] and "съжаление" in jn["statement_bg"]

    split = costs.compare_repair_options(daily_isolation_eur_per_person=9.0, journeys_a=2500, mc_draws=60)["comparison"]
    js2 = split["joint_stress_test"]
    assert split["lower_cost_code"] == "first_a" and js2["robust_code"] == "bypass_b_then_a"
    assert not js2["robust_matches_base"] and "lower 90th-percentile regret (" in js2["statement_en"]
    assert "than the central-value leader" in js2["statement_en"]

    assert costs.compare_repair_options(mc_draws=0)["comparison"]["joint_stress_test"]["status"] == "not_applicable"
    assert costs._spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert costs._spearman([1, 2, 3], [5, 5, 5]) is None


def test_joint_stress_linked_run_moves_related_assumptions_together():
    js = costs.compare_repair_options(daily_isolation_eur_per_person=10.0, mc_draws=200)["comparison"]["joint_stress_test"]
    linked = js["linked"]
    assert [g["group"] for g in linked["groups"]] == ["valuation", "season", "works"]
    assert linked["groups"][1]["parameters"] == ["journeys_a", "seasonal_multiplier"]
    # Linked, higher seasonal traffic (favours A first) comes with more residents (favours the bypass), so the
    # leader is more stable than the independent draws suggest; the conclusion does not change.
    assert linked["evaluated"] == js["evaluated"] == 200
    assert linked["held_share"] > js["held_share"] + 0.1 and not linked["changes_conclusion"]
    assert linked["robust_code"] == js["robust_code"] == "bypass_b_then_a"
    assert "When related assumptions move together" in js["statement_en"]
    assert "Linking them does not change the conclusion." in js["statement_en"]
    assert "Свързването им не променя извода." in js["statement_bg"]
    # The linked sampler maps the same uniforms to the same band values (common random numbers).
    r1, r2 = random.Random(7), random.Random(7)
    for _ in range(500):
        assert abs(r1.triangular(0.8, 1.25, 1.0) - costs._triangular_at(r2.random(), 0.8, 1.25, 1.0)) < 1e-12
    assert costs.compare_repair_options(mc_draws=0)["comparison"]["joint_stress_test"]["linked"] is None


def test_hospital_isolation_warning_preserves_unknown_inputs():
    missing_duration = costs.compare_repair_options(repair_days_b=None, mc_draws=0)
    assert [o["hospital_constraint_breached"] for o in missing_duration["options"]] == [None, None, None, True]
    missing_population = costs.compare_repair_options(seasonal_multiplier=None, mc_draws=0)
    assert all(o["hospital_constraint_breached"] is None for o in missing_population["options"])


def test_detour_metrics_prioritizes_arterial_roads_before_truncation():
    net = network.load_region("burgas_south")
    # Pick 42 unclassified/minor edges at low indices PLUS primary/2-digit arterial edges at higher indices
    minor = [i for i, e in enumerate(net.edges) if str(e.get("road") or "") in ("unclassified", "residential", "")][:42]
    arterial = [i for i, e in enumerate(net.edges) if str(e.get("road") or "") == "99" or e.get("road") == "primary"]
    assert arterial and len(minor) >= 15
    # Fill remaining minor slots with 4-digit tertiary roads (e.g. 9901) at lower priority than 2-digit '99'
    if len(minor) < 42:
        extra_minor = [i for i, e in enumerate(net.edges) if str(e.get("road") or "").isdigit() and len(str(e.get("road"))) >= 4][: 42 - len(minor)]
        minor.extend(extra_minor)
    assert len(minor) >= 40
    dm = net.detour_metrics(frozenset(minor + arterial[:2]))
    assert dm["truncated"] is True
    assert "99" in dm["road_classes"] or "primary" in dm["road_classes"]


def test_situation_build_stays_fast_with_many_incidents():
    # situation.build runs on the event loop on every tick; it must not block it for seconds
    net = network.load_region("burgas_south")
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    ids = [c["id"] for c in network.bridges(net)["crossings"][:25]]

    def item(cid, status, rule):
        return {"id": cid, "crossing": cid, "name": net.crossings[cid]["name"], "status": status, "rule": rule,
                "opened_at": now.isoformat(), "failed_at": now.isoformat() if status == "confirmed" else None,
                "evidence": [{"source": "meteoalarm", "kind": "warning"}], "params": {}}

    items = [item(c, "confirmed", "F1") for c in ids[:10]] + [item(c, "suspected", "F4") for c in ids[10:]]
    started = time.perf_counter()
    built = situation.build(items, [], net, now)
    assert time.perf_counter() - started < 1.5
    assert len(built["repair_priority"]) == 10
    assert "inspection_voi" not in built


def test_situation_actions_carry_bulgarian_text_and_rule_labels():
    net = network.load_region("burgas_south")
    now = datetime(2026, 11, 20, 12, tzinfo=timezone.utc)
    ids = [c["id"] for c in network.bridges(net)["crossings"][:4]]

    def item(cid, status, rule, evidence):
        return {"id": cid, "crossing": cid, "name": net.crossings[cid]["name"], "status": status, "rule": rule,
                "opened_at": now.isoformat(), "failed_at": now.isoformat() if status == "confirmed" else None,
                "evidence": evidence, "params": {}}

    items = [
        item(ids[0], "confirmed", "F1 closure record or operator confirmation", [{"source": "Operator", "kind": "closure"}]),
        item(ids[1], "reported", "F3 single observed / official sign of damage", [{"source": "Road agency (DATEX II)", "kind": "restriction"}]),
        item(ids[2], "suspected", "F4 early warning or context only", [{"source": "Meteoalarm", "kind": "warning"}]),
        item(ids[3], "suspected", "F4 early warning or context only", []),
    ]
    actions = situation.build(items, [], net, now)["actions"]
    assert {"verify", "inspect"} <= {a["kind"] for a in actions}
    for a in actions:
        assert re.search("[\u0400-\u04FF]", a["text_bg"]), a
        assert set(re.findall(r"\d+", a["text"].replace(",", ""))) == set(re.findall(r"\d+", a["text_bg"].replace("\u00a0", ""))), a
    verify = next(a for a in actions if a["kind"] == "verify")
    assert "F3 единичен наблюдаван / официален признак за повреда" in verify["text_bg"]
    inspect_bg = [a["text_bg"] for a in actions if a["kind"] == "inspect"]
    assert any("Причина: Meteoalarm: предупреждение." in t for t in inspect_bg)
    assert any("Причина: автоматичен сигнал." in t for t in inspect_bg)

    # Bulgarian labels stay in sync with the fusion rules, the adapters' evidence kinds and the frontend map.
    root = Path(__file__).resolve().parents[1]
    assert set(re.findall(r'"(F\d) ', (root / "app" / "fusion.py").read_text(encoding="utf-8"))) == set(i18n_bg.RULE_BG)
    assert set(datex.STRENGTH) | {"report", "warning", "exposure", "inundation", "aoi"} <= set(i18n_bg.KIND_BG)
    app_js = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    for label in [*i18n_bg.RULE_BG.values(), *i18n_bg.KIND_BG.values()]:
        assert label in app_js, label


def test_bypass_setup_cost_and_exact_total_differences(client):
    base = costs.compare_repair_options()
    opts = {o["option"]: o for o in base["options"]}
    lowest = base["comparison"]["lowest_comprehensive_indirect_eur"]
    for n in (1, 2, 3):
        comp = opts[n]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
        assert opts[n]["difference_from_lowest_eur"] == comp - lowest

    ceiling = base["comparison"]["bypass_max_affordable_eur"]
    assert ceiling == opts[1]["science_indirect_breakdown"]["comprehensive_indirect_eur"] - opts[3]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
    assert ceiling > 0

    # Adding a bypass setup cost above the break-even ceiling flips the lower-cost option from 3 to 1
    expensive = costs.compare_repair_options(bypass_setup_eur=ceiling + 10_000)
    assert expensive["comparison"]["lower_cost_option"] == 1
    assert expensive["options"][3]["science_indirect_breakdown"]["bypass_setup_eur"] == ceiling + 10_000
    assert expensive["options"][1]["science_indirect_breakdown"]["bypass_setup_eur"] == 0

    # API route accepts valid bypass_setup_eur and rejects negative values
    ok = client.post("/v1/costs/compare", json={"bypass_setup_eur": 120000})
    assert ok.status_code == 200
    assert ok.json()["parameters"]["bypass_setup_eur"] == 120000
    bad = client.post("/v1/costs/compare", json={"bypass_setup_eur": -1})
    assert bad.status_code == 422


def test_compare_timeline_uncertainty_transport_and_stock_depletion():
    base = costs.compare_repair_options()
    o0_comp = base["options"][0]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
    for opt in base["options"]:
        sb = opt["science_indirect_breakdown"]
        comp = sb["comprehensive_indirect_eur"]
        tl = opt["timeline"]
        # One crew: options 0-2 end at A+B (9 d); the bypass option ends at setup+A+B (10 d).
        end_day = 10 if opt["code"] == "bypass_b_then_a" else 9
        assert len(tl) == end_day + 1
        assert tl[0]["day"] == 0
        assert tl[-1]["day"] == end_day
        assert tl[-1]["cumulative_eur"] == comp
        assert all(tl[i]["cumulative_eur"] <= tl[i + 1]["cumulative_eur"] for i in range(len(tl) - 1))

        rng = sb["uncertainty_range_eur"]
        assert rng["low"] <= rng["base"] == comp <= rng["high"]
        assert opt["transport_only_eur"] <= comp
        assert opt["comprehensive_saved_vs_no_action_eur"] == o0_comp - comp
        assert opt["hospital_constraint_breached"] is True

    # Stock-depletion threshold increases daily slope after the threshold day
    dep = costs.compare_repair_options(stock_depletion_threshold_days=3.0, stock_depletion_multiplier=2.0)
    tl0 = dep["options"][0]["timeline"]
    assert (tl0[6]["cumulative_eur"] - tl0[5]["cumulative_eur"]) > (tl0[3]["cumulative_eur"] - tl0[2]["cumulative_eur"])
    base_tl1 = base["options"][1]["timeline"]
    dep_tl1 = dep["options"][1]["timeline"]
    assert (dep_tl1[6]["cumulative_eur"] - dep_tl1[5]["cumulative_eur"]) > (base_tl1[6]["cumulative_eur"] - base_tl1[5]["cumulative_eur"])
    assert dep_tl1[-1]["cumulative_eur"] == dep["options"][1]["science_indirect_breakdown"]["comprehensive_indirect_eur"]

    # Missing inputs leave timeline empty and uncertainty_range_eur as None
    missing = costs.compare_repair_options(journeys_a=None)
    assert missing["options"][1]["timeline"] == []
    assert missing["options"][1]["science_indirect_breakdown"]["uncertainty_range_eur"] is None
    assert missing["options"][1]["transport_only_eur"] is None


def test_bypass_timeline_starts_at_commissioning_and_runs_to_permanent_repair():
    def steps(tl):
        return [tl[i + 1]["cumulative_eur"] - tl[i]["cumulative_eur"] for i in range(len(tl) - 1)]

    base = costs.compare_repair_options()
    first_a, bypass = base["options"][1], base["options"][3]
    assert [o["permanent_repairs_complete_day"] for o in base["options"]] == [None, 9.0, 9.0, 10.0]
    # Day 1 (setup): A detours + B isolation, exactly as option 1's first day; no bypass traffic yet.
    assert abs(steps(bypass["timeline"])[0] - steps(first_a["timeline"])[0]) <= 1
    # Days 9-10: only bypass detours remain until permanent B repair completes on day 10.
    tail = steps(bypass["timeline"])[-5:]
    assert max(tail) - min(tail) <= 2 and tail[-1] > 0
    assert bypass["timeline"][-1]["cumulative_eur"] == bypass["science_indirect_breakdown"]["comprehensive_indirect_eur"]

    frac = costs.compare_repair_options(bypass_days_b=2.5, bypass_setup_eur=45000)
    opt3 = frac["options"][3]
    tl = opt3["timeline"]
    assert opt3["permanent_repairs_complete_day"] == 11.5
    assert tl[-1]["day"] == 12 and tl[0]["cumulative_eur"] == 45000
    # The forced final point only absorbs rounding: day 12 carries the remaining half bypass day.
    rate_byp = steps(bypass["timeline"])[-1]
    assert abs(steps(tl)[-1] - rate_byp / 2) <= 2


def test_switching_isolation_rate_accounts_for_stock_depletion():
    dep = costs.compare_repair_options(stock_depletion_threshold_days=3.0, stock_depletion_multiplier=2.0)
    sw = dep["comparison"]["switching_isolation_eur_per_person_day_opt1_vs_opt3"]
    assert sw is not None and 0 < sw < 10.0
    at_sw = costs.compare_repair_options(
        daily_isolation_eur_per_person=sw,
        stock_depletion_threshold_days=3.0,
        stock_depletion_multiplier=2.0,
    )
    o1 = at_sw["options"][1]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
    o3 = at_sw["options"][3]["science_indirect_breakdown"]["comprehensive_indirect_eur"]
    assert abs(o1 - o3) <= 500
