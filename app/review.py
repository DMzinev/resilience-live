"""Reproducible review packages (startup-execution-plan section 4.E).

A package stores the validated request, the full engine response, its run manifest and a SHA-256
digest of the canonical response. Anyone with the repository can rerun it offline with
``python scripts/rerun_review.py package.json`` and get MATCH or MISMATCH with the differing fields.

The digest is an integrity checksum, not a signature: it shows whether the stored output was edited
after export and whether a rerun reproduces it, not who produced it. Only wall-clock provenance
timestamps are excluded from the digest; every number, label and data gap is covered.

Each package also carries a reviewer checklist derived from the stored response (unverified and
user-supplied assumptions, data gaps, ranking stress test, caveats and, for scenarios, the smallest
service-access threshold crossing and omitted OD settlements the closure affects), protected by its own
checksum, and a blank ``reviewer_signoff`` block that the reviewer completes and that no digest covers.

Scenarios that follow a live incident also carry a ``source_snapshot``: the incident record and the
closed crossings resolved from it when the package was built, protected by its own checksum. The
verifier reruns against the snapshot instead of the current feed, so such packages are reproducible
offline; it checks the model given that record, not that the record was true.

Digests use canonical number form 2: a whole-valued float is written as an integer, so a package that a
browser or ``jq`` re-saved (both write ``30.0`` as ``30``) still verifies. Packages without
``digest.canonical_version`` were exported before this and are checked in form 1.

When the deployment sets ``REVIEW_SEAL_KEY``, the package also carries an HMAC-SHA256 ``seal`` over the
request, metadata, decision summary and digests. A valid seal shows that a deployment holding the same key
built the package and that nothing it covers changed since. Anyone holding the key can seal, so it does
not identify a person, and it does not cover the reviewer sign-off.
"""
from __future__ import annotations

import hashlib
import hmac
import json
from datetime import datetime, timezone
from typing import Any, Callable

from . import config

SCHEMA = "resilience-live/review-package@1"
KINDS = ("compare", "scenario")
ENDPOINTS = {"compare": "/v1/costs/compare", "scenario": "/v1/costs/scenario"}
MAX_DIFFS = 25
SNAPSHOT_KIND = "live_incident"
_MAX_SNAPSHOT_CROSSINGS = 20
# Wall-clock fields that change on every identical rerun (verified empirically); excluded from the digest.
VOLATILE_RUN_KEYS = ("generated_at",)
VOLATILE_SOURCE_KEYS = ("retrieved_at",)
CANONICAL_VERSION = 2
_MAX_SAFE_INT = 2 ** 53
SEAL_ALGORITHM = "hmac-sha256"
# Fields the deployment seal covers; the verifier always uses this list, never one stored in the package.
SEAL_FIELDS = ("schema", "kind", "endpoint", "created_at", "run_id", "code_version", "network_version",
               "offline_reproducible", "offline_note", "decision", "digest", "request")
_TIER_LABELS_BG = {"life_critical": "жизненоважни", "essential": "основни", "community": "общностни / икономически"}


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


def _integral_floats_as_int(obj: Any) -> Any:
    if isinstance(obj, float) and obj.is_integer() and abs(obj) <= _MAX_SAFE_INT:
        return int(obj)
    if isinstance(obj, dict):
        return {k: _integral_floats_as_int(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_integral_floats_as_int(v) for v in obj]
    return obj


def _canonical_text(obj: Any, version: int) -> str:
    if version >= 2:
        obj = _integral_floats_as_int(obj)
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_json(response: dict[str, Any], version: int = CANONICAL_VERSION) -> str:
    """Sorted-key, compact JSON of the response without volatile timestamps."""
    return _canonical_text(_normalise(response), version)


def output_digest(response: dict[str, Any], version: int = CANONICAL_VERSION) -> str:
    return hashlib.sha256(canonical_json(response, version).encode("utf-8")).hexdigest()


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
        joint = comp.get("joint_stress_test") or {}
        return {
            "lower_cost_code": comp.get("lower_cost_code"),
            "status": comp.get("status"),
            "ranking_stress_status": stress.get("status"),
            "joint_stress_status": joint.get("status"),
            "lowest_p90_regret_code": joint.get("robust_code"),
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


def _check(check_id: str, en: str, bg: str, evidence: str) -> dict[str, str]:
    return {"id": check_id, "check_en": en, "check_bg": bg, "evidence": evidence}


def review_checklist(kind: str, response: dict[str, Any], source_snapshot: dict[str, Any] | None = None) -> dict[str, Any]:
    """Reviewer checklist derived only from the stored response (and its source snapshot, if any)."""
    raw = response.get("assumptions")
    rows = raw if isinstance(raw, list) else (raw or {}).get("report") or []
    rows = [r for r in rows if isinstance(r, dict)]
    unverified = sorted({r.get("name") for r in rows if "unverified" in str(r.get("provenance_status") or "")} - {None})
    supplied = sorted({r.get("name") for r in rows if r.get("provenance_status") == "user_supplied"} - {None})
    gaps = [g for g in response.get("data_gaps") or [] if isinstance(g, str)]
    assumptions_path = "$.assumptions" if isinstance(raw, list) else "$.assumptions.report"

    items = [_check(
        "rerun",
        "Rerun this package offline with scripts/rerun_review.py and confirm the verdict is MATCH; "
        "record any differing fields.",
        "Изпълнете пакета повторно офлайн със scripts/rerun_review.py и потвърдете резултат MATCH; "
        "опишете всички различаващи се полета.",
        "$.digest",
    )]
    if kind == "compare":
        items.append(_check(
            "inputs",
            "Confirm the stored inputs (journeys, occupancy, repair and bypass days, cost rates) against "
            "operator, municipal or contractor records.",
            "Сверете съхранените входни данни (пътувания, заетост, дни за ремонт и обход, ценови ставки) "
            "с данните на оператора, общината или изпълнителя.",
            "$.request",
        ))
    else:
        source = str((raw or {}).get("traffic_input_source") or "unknown") if isinstance(raw, dict) else "unknown"
        items.append(_check(
            "inputs",
            f"Confirm the closed crossings or hazard event, the closure duration and the traffic source "
            f"({source}) against the incident record and traffic counts.",
            f"Сверете затворените съоръжения или събитието, продължителността на затварянето и източника "
            f"на трафик ({source}) с данните за инцидента и преброяванията на трафика.",
            "$.request",
        ))
        operator = response.get("operator_inputs")
        used = operator.get("used") if isinstance(operator, dict) else None
        if isinstance(used, dict) and used:
            labels_en = {"expected_hours": "expected closure hours", "vehicles_per_day": "vehicles per day",
                         "occupancy": "occupancy"}
            labels_bg = {"expected_hours": "очаквани часове затваряне", "vehicles_per_day": "превозни средства на ден",
                         "occupancy": "заетост"}
            values_en = ", ".join(f"{labels_en.get(k, k)} {v:g}" for k, v in sorted(used.items())
                                  if isinstance(v, (int, float)))
            values_bg = ", ".join(f"{labels_bg.get(k, k)} {v:g}" for k, v in sorted(used.items())
                                  if isinstance(v, (int, float)))
            items.append(_check(
                "operator_inputs",
                f"The totals use values from the operator report on incident '{operator.get('event_id')}' "
                f"({values_en}). Confirm them with the operator who entered them and against a traffic count.",
                f"Сумите използват стойности от доклада на оператора за инцидент '{operator.get('event_id')}' "
                f"({values_bg}). Потвърдете ги с оператора, който ги е въвел, и с преброяване на трафика.",
                "$.operator_inputs",
            ))
        if source_snapshot is not None:
            inc = source_snapshot.get("incident") if isinstance(source_snapshot.get("incident"), dict) else {}
            crossings = ", ".join(source_snapshot.get("affected_crossings") or []) or "none"
            items.append(_check(
                "source_snapshot",
                f"The rerun uses the pinned incident record '{source_snapshot.get('event_id')}' (status "
                f"{inc.get('status') or 'unknown'}, rule {inc.get('rule') or 'unknown'}, closed crossings {crossings}, "
                f"situation version {source_snapshot.get('situation_version')}), not the current feed. Confirm that "
                "record against the road authority's own log for that time, and check operator notes for personal "
                "data before sharing the package outside the organisation.",
                f"Повторното изпълнение използва фиксирания запис за инцидента '{source_snapshot.get('event_id')}' "
                f"(статус {inc.get('status') or 'неизвестен'}, правило {inc.get('rule') or 'неизвестно'}, затворени "
                f"съоръжения {crossings}, версия на ситуацията {source_snapshot.get('situation_version')}), а не "
                "текущия поток. Сверете този запис с дневника на пътната администрация за същия момент и проверете "
                "бележките на оператора за лични данни, преди да споделите пакета извън организацията.",
                "$.source_snapshot",
            ))
    if unverified:
        items.append(_check(
            "unverified_assumptions",
            f"Check the {len(unverified)} assumptions marked unverified against a cited source or a local "
            "record before relying on the totals.",
            f"Проверете {len(unverified)} непотвърдени допускания спрямо цитиран източник или местни данни, "
            "преди да разчитате на сумите.",
            assumptions_path,
        ))
    if supplied:
        items.append(_check(
            "user_supplied_inputs",
            f"Confirm the {len(supplied)} user-supplied values came from the responsible team and match "
            "their source.",
            f"Потвърдете, че {len(supplied)} въведени от потребителя стойности идват от отговорния екип "
            "и съвпадат с източника си.",
            assumptions_path,
        ))
    if gaps:
        items.append(_check(
            "data_gaps",
            f"Confirm each of the {len(gaps)} data gaps is reported as unknown rather than zero and does "
            "not hide a material cost.",
            f"Потвърдете, че всеки от {len(gaps)} пропуска в данните е отчетен като неизвестен, а не като "
            "нула, и не скрива съществен разход.",
            "$.data_gaps",
        ))

    checklist: dict[str, Any] = {
        "derived_from": "stored response",
        "unverified_assumptions": unverified,
        "user_supplied_inputs": supplied,
        "data_gaps": gaps,
        "data_gaps_bg": [g for g in response.get("data_gaps_bg") or [] if isinstance(g, str)],
    }
    if kind == "compare":
        comp = response.get("comparison") or {}
        stress = comp.get("ranking_stress_test") or {}
        sensitive = [
            {
                "parameter": r.get("parameter"),
                "label_en": r.get("label_en"),
                "label_bg": r.get("label_bg"),
                "base_value": r.get("base_value"),
                "unit_en": r.get("unit_en"),
                "unit_bg": r.get("unit_bg"),
                "low_outcome": (r.get("low") or {}).get("outcome"),
                "high_outcome": (r.get("high") or {}).get("outcome"),
            }
            for r in stress.get("rows") or []
            if isinstance(r, dict) and {(r.get("low") or {}).get("outcome"), (r.get("high") or {}).get("outcome")}
            & {"tie", "reverses"}
        ]
        status = stress.get("status") or "not_available"
        if sensitive:
            items.append(_check(
                "ranking_stress",
                f"Ranking stress test status '{status}': {len(sensitive)} parameters tie or reverse the ranking "
                "inside their tested band; obtain local evidence for them before acting on the decision.",
                f"Стрес тест на класирането, статус '{status}': {len(sensitive)} параметъра изравняват или обръщат "
                "класирането в тествания диапазон; осигурете местни данни за тях, преди да действате по решението.",
                "$.comparison.ranking_stress_test",
            ))
        else:
            items.append(_check(
                "ranking_stress",
                f"Ranking stress test status '{status}': confirm the tested bands are wide enough for local "
                "conditions; no tested parameter ties or reverses the ranking.",
                f"Стрес тест на класирането, статус '{status}': потвърдете, че тестваните диапазони са достатъчно "
                "широки за местните условия; нито един тестван параметър не изравнява или обръща класирането.",
                "$.comparison.ranking_stress_test",
            ))
        crit = stress.get("critical_switch") if isinstance(stress.get("critical_switch"), dict) else None
        if crit is not None:
            pct = crit.get("change_pct")
            pct_txt = f" ({pct:+.1f}%)" if isinstance(pct, (int, float)) else ""
            below = crit.get("side") == "low"
            items.append(_check(
                "switching_value",
                f"The smallest single change that alters the ranking is {crit.get('label_en')} "
                f"{'below' if below else 'above'} {crit.get('value')} {crit.get('unit_en')}{pct_txt}. Confirm that "
                "local evidence keeps this input on the base side of that value.",
                f"Най-малката самостоятелна промяна, която променя класирането, е {crit.get('label_bg')} "
                f"{'под' if below else 'над'} {crit.get('value')} {crit.get('unit_bg')}{pct_txt}. Потвърдете, че "
                "местните данни държат тази входна стойност от страната на базата спрямо този праг.",
                "$.comparison.ranking_stress_test.critical_switch",
            ))
        joint = comp.get("joint_stress_test") if isinstance(comp.get("joint_stress_test"), dict) else {}
        joint_summary = None
        if joint.get("regret_by_option"):
            joint_summary = {
                k: joint.get(k) for k in ("status", "evaluated", "seed", "held_share", "robust_code", "robust_matches_base")
            }
            linked = joint.get("linked") if isinstance(joint.get("linked"), dict) else None
            if linked:
                joint_summary.update({
                    "linked_held_share": linked.get("held_share"),
                    "linked_robust_code": linked.get("robust_code"),
                    "linked_changes_conclusion": linked.get("changes_conclusion"),
                })
            share = joint.get("held_share")
            share_txt = f"{share * 100:.0f}%" if isinstance(share, (int, float)) else "?"
            l_share = (linked or {}).get("held_share")
            linked_en = linked_bg = ""
            if isinstance(l_share, (int, float)):
                linked_en = f" and in {l_share * 100:.0f}% when related assumptions move together"
                linked_bg = f" и в {l_share * 100:.0f}%, когато свързаните допускания се променят заедно"
            if linked and linked.get("changes_conclusion"):
                linked_en += " (the conclusion changes; agree how these assumptions are related)"
                linked_bg += " (изводът се променя; съгласувайте как са свързани тези допускания)"
            robust_note_en = (
                "" if joint.get("robust_matches_base") else
                f" Another option ({joint.get('robust_code')}) has a lower 90th-percentile regret; justify the choice."
            )
            robust_note_bg = (
                "" if joint.get("robust_matches_base") else
                f" Друг вариант ({joint.get('robust_code')}) има по-ниско съжаление при 90-ия процентил; обосновете избора."
            )
            items.append(_check(
                "joint_stress",
                f"Joint stress test '{joint.get('status')}': the lower-cost option stays lowest in {share_txt} of "
                f"{joint.get('evaluated')} draws (seed {joint.get('seed')}){linked_en}. Check that the team bands and "
                f"the assumed links between inputs fit local conditions, and report regret, not only the central "
                f"ranking." + robust_note_en,
                f"Съвместен стрес тест '{joint.get('status')}': вариантът с по-нисък разход остава най-нисък в "
                f"{share_txt} от {joint.get('evaluated')} тегления (начално число {joint.get('seed')}){linked_bg}. "
                "Проверете дали диапазоните на екипа и допуснатите връзки между входните данни отговарят на местните "
                "условия и докладвайте съжалението, а не само централното класиране." + robust_note_bg,
                "$.comparison.joint_stress_test",
            ))
        criteria = comp.get("decision_criteria") or {}
        caveats = [c for c in criteria.get("caveats") or [] if isinstance(c, str)]
        if caveats:
            items.append(_check(
                "caveats",
                f"Carry the {len(caveats)} decision caveats into any recommendation that uses this comparison.",
                f"Включете {len(caveats)} уговорки към решението във всяка препоръка, която използва това сравнение.",
                "$.comparison.decision_criteria.caveats",
            ))
        checklist.update(
            decision_sensitive_parameters=sensitive,
            critical_switching_value=crit,
            joint_stress=joint_summary,
            caveats=caveats,
            caveats_bg=[c for c in criteria.get("caveats_bg") or [] if isinstance(c, str)],
        )
    else:
        mc = raw if isinstance(raw, dict) else {}
        items.append(_check(
            "uncertainty",
            f"Quote ranges with their Monte Carlo draws ({mc.get('monte_carlo_draws')}) and seed "
            f"({mc.get('monte_carlo_seed')}), not a single central figure.",
            f"Цитирайте диапазоните заедно с броя тегления Монте Карло ({mc.get('monte_carlo_draws')}) и "
            f"началното число ({mc.get('monte_carlo_seed')}), а не само централна стойност.",
            "$.assumptions",
        ))
        crossing = _smallest_threshold_crossing(response)
        if crossing is not None:
            tier_bg = _TIER_LABELS_BG.get(crossing["tier"], crossing["tier"])
            items.append(_check(
                "threshold_crossings",
                f"{crossing['count']} settlement–tier pair(s) cross a service-access threshold. The smallest change "
                f"is {crossing['name']} ({crossing['tier_label']}, {crossing['threshold_min']:g}-minute threshold): "
                f"{crossing['before_min']:g} to {crossing['after_min']:g} min (+{crossing['delta_min']:g}). A whole "
                "settlement switches at the threshold, so confirm base travel times near it with local routing or "
                "ambulance records before relying on C2.",
                f"{crossing['count']} двойки селище–ниво преминават прага за достъп до услуга. Най-малката промяна е "
                f"{crossing['name']} ({tier_bg}, праг {crossing['threshold_min']:g} мин): от "
                f"{crossing['before_min']:g} на {crossing['after_min']:g} мин (+{crossing['delta_min']:g}). Цялото "
                "селище преминава прага наведнъж, затова потвърдете базовите времена за пътуване около прага с "
                "местно маршрутизиране или данни на спешната помощ, преди да разчитате на C2.",
                "$.components.C2_access_loss.tiers",
            ))
            checklist["smallest_threshold_crossing"] = crossing
        od = ((response.get("components") or {}).get("C1_detour_delay") or {}).get("od") or {}
        cov = od.get("coverage") if isinstance(od, dict) else None
        omitted = cov.get("excluded_places_affected") if isinstance(cov, dict) else None
        if isinstance(omitted, list) and omitted:
            names = ", ".join(str(r.get("name")) for r in omitted[:5]) + (", …" if len(omitted) > 5 else "")
            items.append(_check(
                "od_coverage",
                f"C1 covers the {cov['modelled_places']} most populous of {cov['populated_places']} populated places. "
                f"{len(omitted)} omitted settlement(s) (population {cov['excluded_population_affected']}) are cut off "
                f"from or delayed to the nearest modelled place: {names}. Their trips are not in C1; check whether "
                "local traffic there matters before comparing options on C1.",
                f"C1 обхваща {cov['modelled_places']} най-населени от {cov['populated_places']} населени места. "
                f"{len(omitted)} пропуснати селища (население {cov['excluded_population_affected']}) губят връзка "
                f"или пътуват по-дълго до най-близкото моделирано място: {names}. Пътуванията им не са в C1; "
                "проверете дали местният трафик там е важен, преди да сравнявате варианти по C1.",
                "$.components.C1_detour_delay.od.coverage",
            ))
        ce = response.get("closure_evidence")
        rows = ce.get("crossings") if isinstance(ce, dict) else None
        confs = [c for c in (ce.get("confirmations") if isinstance(ce, dict) else None) or [] if isinstance(c, dict)]
        if isinstance(rows, list) and rows:
            counts = ce.get("counts") or {}
            assumed = [r for r in rows if isinstance(r, dict) and r.get("class") == "assumed"]
            names = ", ".join(f"{r.get('name') or r.get('id')} ({r.get('id')})" for r in assumed[:5])
            names += ", …" if len(assumed) > 5 else ""
            split_en = (f"{counts.get('observed', 0)} observed, {counts.get('derived', 0)} derived from the hazard "
                        f"extent and {counts.get('assumed', 0)} assumed")
            split_bg = (f"{counts.get('observed', 0)} наблюдавани, {counts.get('derived', 0)} изведени от обхвата "
                        f"на бедствието и {counts.get('assumed', 0)} допуснати")
            if ce.get("basis") == "analyst_selected" and (assumed or not confs):
                act_en = ("All closures were chosen by the analyst. Label the result as a what-if or a historical "
                          "reconstruction and state where the closure list came from.")
                act_bg = ("Всички затваряния са избрани от анализатора. Обозначете резултата като хипотеза или "
                          "историческа реконструкция и посочете откъде е списъкът със затваряния.")
            elif ce.get("basis") == "analyst_selected":
                act_en = ("The analyst chose the closures and an operator report confirms each one. "
                          "Keep the original reports with the result.")
                act_bg = ("Затварянията са избрани от анализатора и доклад от оператора потвърждава всяко от тях. "
                          "Пазете оригиналните доклади заедно с резултата.")
            elif assumed:
                act_en = (f"Confirm these with the road operator before quoting the cost as observed: {names}. "
                          "Until then, report the cost as resting partly on assumed closures.")
                act_bg = (f"Потвърдете ги с пътния оператор, преди да представяте разхода като наблюдаван: {names}. "
                          "Дотогава посочвайте, че разходът отчасти почива на допуснати затваряния.")
            else:
                act_en = "Keep the evidence references with the result so the closures can be traced."
                act_bg = "Пазете препратките към доказателствата заедно с резултата, за да може затварянията да се проследят."
            eo = ce.get("evidence_only") if isinstance(ce.get("evidence_only"), dict) else {}
            shares = sorted(
                (m for m in eo.get("metrics") or [] if isinstance(m, dict) and m.get("assumed_share")),
                key=lambda m: -float(m["assumed_share"]),
            )
            if shares and (ce.get("basis") != "analyst_selected" or confs):
                # Hour totals scale with their people/facility counts, so one row per component is enough here.
                top = [m for m in shares if m.get("key") not in ("service_hours", "isolation_person_hours")][:4]

                def _v(x: Any, sep: str = ".") -> str:
                    f = float(x)
                    return (str(int(f)) if f.is_integer() else f"{f:.1f}").replace(".", sep)

                def _pct(m: dict[str, Any], sep: str = ".") -> str:
                    return f"{100 * float(m['assumed_share']):g}".replace(".", sep)

                cond_en = "Without the buffer-only closures" if eo.get("method") == "zero_buffer" else "If the assumed closures stay open"
                cond_bg = "Без затварянията само от буфера" if eo.get("method") == "zero_buffer" else "Ако допуснатите затваряния останат отворени"
                act_en += " " + cond_en + ": " + "; ".join(
                    f"{m.get('label')} {_v(m.get('full'))} → {_v(m.get('evidence_only'))} "
                    f"({_pct(m)}% rests on them)" for m in top) + "."
                act_bg += " " + cond_bg + ": " + "; ".join(
                    f"{m.get('label_bg') or m.get('label')} {_v(m.get('full'), ',')} → {_v(m.get('evidence_only'), ',')} "
                    f"({_pct(m, ',')}% почива на тях)" for m in top) + "."
            items.append(_check(
                "closure_evidence",
                f"Closed crossings: {split_en}. {act_en}",
                f"Затворени преходи: {split_bg}. {act_bg}",
                "$.closure_evidence",
            ))
            checklist["closure_evidence"] = {"basis": ce.get("basis"), "counts": counts,
                                             "assumed_crossings": [r.get("id") for r in assumed]}
            if shares:
                checklist["closure_evidence"]["assumed_shares"] = {
                    m.get("key"): m.get("assumed_share") for m in shares}
        if confs:
            items.append(_closure_confirmations_check(confs))
            checklist["closure_confirmations"] = {
                "closed": [c.get("crossing") for c in confs if c.get("status") == "closed"],
                "open": [c.get("crossing") for c in confs if c.get("status") == "open"],
                "undated": [c.get("crossing") for c in confs if not c.get("observed_at")],
            }
    checklist["items"] = items
    return checklist


def _closure_confirmations_check(confs: list[dict[str, Any]]) -> dict[str, Any]:
    """Checklist item listing each operator report so a reviewer can trace it to its original record."""
    def _line(c: dict[str, Any], bg: bool) -> str:
        if c.get("status") == "closed":
            status = "затворен" if bg else "closed"
        else:
            status = "отворен" if bg else "open"
        when = c.get("observed_at") or ("без час" if bg else "no time given")
        return f"{c.get('name') or c.get('crossing')} ({c.get('crossing')}) {status}, {c.get('owner')}, {c.get('source')}, {when}"

    undated = [str(c.get("crossing")) for c in confs if not c.get("observed_at")]
    en = (f"{len(confs)} operator report(s) override the closure list: "
          + "; ".join(_line(c, False) for c in confs)
          + ". A report is a statement, not an independent observation: keep the original record (log entry, "
            "message or call note) with this package.")
    bg = (f"{len(confs)} доклад(а) от оператора променят списъка със затваряния: "
          + "; ".join(_line(c, True) for c in confs)
          + ". Докладът е изявление, а не независимо наблюдение: пазете оригиналния запис (дневник, съобщение "
            "или бележка от разговор) заедно с пакета.")
    if undated:
        en += f" Ask for the observation time of: {', '.join(undated)}."
        bg += f" Поискайте часа на наблюдението за: {', '.join(undated)}."
    return _check("closure_confirmations", en, bg, "$.closure_evidence.confirmations")


def _smallest_threshold_crossing(response: dict[str, Any]) -> dict[str, Any] | None:
    """Smallest travel-time change that moves a settlement across a service-access threshold."""
    c2 = (response.get("components") or {}).get("C2_access_loss") or {}
    tiers = c2.get("tiers") if isinstance(c2.get("tiers"), dict) else {}
    count = 0
    best: dict[str, Any] | None = None
    for key, tier in sorted(tiers.items()):
        rows = tier.get("threshold_crossings") if isinstance(tier, dict) else None
        if not isinstance(rows, list) or not isinstance(tier.get("threshold_min"), (int, float)):
            continue
        count += len(rows)
        for row in rows:
            if not isinstance(row, dict) or not isinstance(row.get("delta_min"), (int, float)):
                continue
            if best is None or row["delta_min"] < best["delta_min"]:
                best = {
                    "tier": key,
                    "tier_label": tier.get("label") or key,
                    "threshold_min": tier.get("threshold_min"),
                    "name": row.get("name"),
                    "before_min": row.get("before_min"),
                    "after_min": row.get("after_min"),
                    "delta_min": row["delta_min"],
                }
    if best is None:
        return None
    best["count"] = count
    return best


def checklist_digest(checklist: Any, version: int = CANONICAL_VERSION) -> str:
    return hashlib.sha256(_canonical_text(json.loads(json.dumps(checklist)), version).encode("utf-8")).hexdigest()


def snapshot_digest(snapshot: Any, version: int = CANONICAL_VERSION) -> str:
    return checklist_digest(snapshot, version)


def seal_key_id(key: str) -> str:
    """Short public fingerprint of a seal key, so a verifier can tell which key sealed a package."""
    return hashlib.sha256(b"resilience-live/review-seal-key-id\n" + key.encode("utf-8")).hexdigest()[:16]


def _seal_value(package: dict[str, Any], key: str) -> str:
    body = {k: package.get(k) for k in SEAL_FIELDS}
    text = _canonical_text(json.loads(json.dumps(body, ensure_ascii=False, allow_nan=False)), 2)
    return hmac.new(key.encode("utf-8"), text.encode("utf-8"), hashlib.sha256).hexdigest()


def seal_status(package: dict[str, Any], key: str | None) -> dict[str, Any]:
    """valid / invalid when this verifier holds the sealing key; unverifiable or unsealed otherwise."""
    seal = package.get("seal")
    if seal is None:
        return {"status": "unsealed", "reason": "The package carries no deployment seal."}
    info = {"algorithm": seal["algorithm"], "key_id": seal["key_id"]}
    if not key:
        return {**info, "status": "unverifiable",
                "reason": "This verifier has no REVIEW_SEAL_KEY, so the seal was not checked."}
    own = seal_key_id(key)
    if not hmac.compare_digest(seal["key_id"], own):
        return {**info, "status": "unverifiable",
                "reason": f"Sealed with key {seal['key_id']}; this verifier holds key {own}."}
    if hmac.compare_digest(seal["value"], _seal_value(package, key)):
        return {**info, "status": "valid",
                "reason": "Built by a deployment holding this key; the request, metadata and digests are unchanged. "
                          "Anyone holding the key can seal, so this does not identify a person."}
    return {**info, "status": "invalid",
            "reason": "The request, metadata or digests were edited after the package was sealed."}


def live_incident_snapshot(
    event_id: str,
    incident: dict[str, Any],
    affected_crossings: list[str],
    situation_version: Any,
) -> dict[str, Any]:
    """Pin the live incident record a scenario followed, so the package reruns without the feed."""
    record = json.loads(json.dumps(incident, default=str))
    return {
        "kind": SNAPSHOT_KIND,
        "event_id": event_id,
        "situation_version": situation_version,
        "captured_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "affected_crossings": [str(c) for c in affected_crossings],
        "incident": record,
        "note": "Incident record and closed crossings as resolved from the live feed when the package "
                "was built. The rerun uses these, not the current feed.",
    }


def snapshot_crossings(snapshot: dict[str, Any]) -> list[str]:
    return [str(c) for c in snapshot.get("affected_crossings") or []]


SIGNOFF_OUTCOMES = ("accepted", "accepted_with_caveats", "rejected")


def blank_signoff() -> dict[str, Any]:
    return {
        "note": "Completed by the reviewer after export; not covered by the digest and not a signature.",
        "reviewer": None,
        "organisation": None,
        "reviewed_at": None,
        "outcome": None,
        "outcome_options": list(SIGNOFF_OUTCOMES),
        "notes": None,
    }


def build_package(
    kind: str,
    request: dict[str, Any],
    response: dict[str, Any],
    *,
    offline_reproducible: bool,
    offline_note: str | None = None,
    source_snapshot: dict[str, Any] | None = None,
    seal_key: str | None = None,
) -> dict[str, Any]:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    request = json.loads(json.dumps(request, ensure_ascii=False, allow_nan=False, default=str))
    run = response.get("run") or {}
    checklist = review_checklist(kind, _normalise(response), source_snapshot)
    package = {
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
            "canonical_version": CANONICAL_VERSION,
            "scope": "canonical response JSON (sorted keys, whole-valued numbers written as integers) excluding "
                     "run.generated_at and run.hazard_sources[].retrieved_at",
            "output_sha256": output_digest(response),
            "checklist_sha256": checklist_digest(checklist),
        },
        "decision": decision_summary(kind, response),
        "verify_with": "python scripts/rerun_review.py <this-file>.json",
        "review_checklist": checklist,
        "reviewer_signoff": blank_signoff(),
        "request": request,
        "response": response,
    }
    if source_snapshot is not None:
        package["source_snapshot"] = source_snapshot
        package["digest"]["source_snapshot_sha256"] = snapshot_digest(source_snapshot)
    if seal_key:
        package["seal"] = {
            "algorithm": SEAL_ALGORITHM,
            "key_id": seal_key_id(seal_key),
            "covers": list(SEAL_FIELDS),
            "note": "HMAC by the deployment that built this package. Valid only for verifiers holding the same "
                    "key; it does not identify a person and does not cover reviewer_signoff.",
            "value": _seal_value(package, seal_key),
        }
    return package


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
    version = digest.get("canonical_version", 1)
    if isinstance(version, bool) or version not in (1, CANONICAL_VERSION):
        raise ValueError(f"digest.canonical_version must be 1 or {CANONICAL_VERSION}")
    seal = package.get("seal")
    if seal is not None and (
        not isinstance(seal, dict) or seal.get("algorithm") != SEAL_ALGORITHM
        or not all(isinstance(seal.get(k), str) and seal.get(k) for k in ("key_id", "value"))
    ):
        raise ValueError(f"seal must be an object with algorithm '{SEAL_ALGORITHM}', key_id and value")
    signoff = package.get("reviewer_signoff")
    if signoff is not None:
        if not isinstance(signoff, dict):
            raise ValueError("reviewer_signoff must be an object")
        if signoff.get("outcome") not in (None, *SIGNOFF_OUTCOMES):
            raise ValueError(f"reviewer_signoff.outcome must be one of {SIGNOFF_OUTCOMES} or null")
    snapshot = package.get("source_snapshot")
    if snapshot is not None:
        if package["kind"] != "scenario":
            raise ValueError("source_snapshot is only valid for scenario packages")
        if not isinstance(snapshot, dict) or snapshot.get("kind") != SNAPSHOT_KIND:
            raise ValueError(f"source_snapshot.kind must be '{SNAPSHOT_KIND}'")
        crossings = snapshot.get("affected_crossings")
        if (not isinstance(crossings, list) or not crossings or len(crossings) > _MAX_SNAPSHOT_CROSSINGS
                or not all(isinstance(c, str) and c for c in crossings)):
            raise ValueError(
                f"source_snapshot.affected_crossings must list 1-{_MAX_SNAPSHOT_CROSSINGS} crossing ids"
            )


def _signoff_summary(package: dict[str, Any]) -> dict[str, Any] | None:
    signoff = package.get("reviewer_signoff")
    if not isinstance(signoff, dict):
        return None
    fields = ("reviewer", "organisation", "reviewed_at", "outcome", "notes")
    if not any(signoff.get(k) for k in fields):
        return None
    return {k: _short(signoff.get(k)) for k in fields}


def _canonical_version(package: dict[str, Any]) -> int:
    return package["digest"].get("canonical_version", 1)


def _checklist_status(package: dict[str, Any]) -> tuple[bool | None, int | None]:
    """(integrity, item count); integrity is None for packages exported before checklists existed."""
    expected = package["digest"].get("checklist_sha256")
    checklist = package.get("review_checklist")
    count = len(checklist.get("items") or []) if isinstance(checklist, dict) else None
    if expected is None:
        return (None if checklist is None else False), count
    return checklist is not None and checklist_digest(checklist, _canonical_version(package)) == expected, count


def _snapshot_status(package: dict[str, Any]) -> bool | None:
    """True/False when the package claims a source snapshot; None when it has neither part."""
    expected = package["digest"].get("source_snapshot_sha256")
    snapshot = package.get("source_snapshot")
    if expected is None and snapshot is None:
        return None
    return (expected is not None and snapshot is not None
            and snapshot_digest(snapshot, _canonical_version(package)) == expected)


def verify_package(
    package: dict[str, Any],
    rerun: Callable[..., dict[str, Any]],
    seal_key: str | None = None,
) -> dict[str, Any]:
    """Recheck integrity, rerun the stored request and compare against the stored output.

    Verdicts: ``match`` (rerun reproduces the stored output exactly), ``mismatch`` (it does not;
    differing fields listed), ``tampered`` (stored output no longer matches its own digest, so it was
    edited after export) and ``not_reproducible_offline`` (depends on live incident state that was
    not pinned). ``rerun(kind, request)`` is called with a third ``source_snapshot`` argument only
    when the package pins a live incident record. A sealed package whose seal fails under ``seal_key``
    is ``tampered``; a seal this verifier cannot check is reported but does not change the verdict.
    """
    validate_package(package)
    kind = package["kind"]
    stored = package["response"]
    stored_digest = package["digest"]["output_sha256"]
    version = _canonical_version(package)
    recomputed = output_digest(stored, version)
    integrity_ok = recomputed == stored_digest
    stored_run = stored.get("run") or {}
    checklist_ok, checklist_items = _checklist_status(package)
    snapshot_ok = _snapshot_status(package)
    snapshot = package.get("source_snapshot") if snapshot_ok else None
    seal = seal_status(package, seal_key)
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "kind": kind,
        "run_id": stored_run.get("run_id"),
        "integrity_ok": (integrity_ok and checklist_ok is not False and snapshot_ok is not False
                         and seal["status"] != "invalid"),
        "expected_output_sha256": stored_digest,
        "stored_output_sha256": recomputed,
        "canonical_version": version,
        "checklist_ok": checklist_ok,
        "checklist_items": checklist_items,
        "seal": seal,
        "reviewer_signoff": _signoff_summary(package),
        "package_code_version": stored_run.get("code_version"),
        "verifier_code_version": config.code_version(),
        "expected_decision": decision_summary(kind, stored),
        "source_snapshot_ok": snapshot_ok,
    }
    if snapshot is not None:
        report["source_snapshot"] = {
            "event_id": snapshot.get("event_id"),
            "situation_version": snapshot.get("situation_version"),
            "captured_at": snapshot.get("captured_at"),
            "affected_crossings": snapshot_crossings(snapshot),
        }
    if not integrity_ok:
        report.update(verdict="tampered", reason="The stored response no longer matches its own digest.")
        return report
    if checklist_ok is False:
        report.update(verdict="tampered", reason="The reviewer checklist was edited or removed after export.")
        return report
    if snapshot_ok is False:
        report.update(verdict="tampered", reason="The pinned source snapshot was edited or removed after export.")
        return report
    if seal["status"] == "invalid":
        report.update(verdict="tampered", reason="The deployment seal does not match: the request, metadata or "
                                                 "digests were edited after the package was sealed.")
        return report
    if not package.get("offline_reproducible", True) and snapshot is None:
        report.update(
            verdict="not_reproducible_offline",
            reason=package.get("offline_note") or "The run depends on live incident state.",
        )
        return report

    if snapshot is not None:
        actual = rerun(kind, package["request"], snapshot)
    else:
        actual = rerun(kind, package["request"])
    actual_run = actual.get("run") or {}
    actual_digest = output_digest(actual, version)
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
