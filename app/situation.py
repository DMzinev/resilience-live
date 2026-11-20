"""Impact of the current situation: cost clock, isolation, repair priority, rule-based response checklist.

Ported from the prototype (incidents.py). Counters carry a start time and an hourly rate so a browser can tick them.
"""
from datetime import datetime

from . import assumptions, network, sequencing


def _hours(start, end):
    return max(0.0, (end - start).total_seconds() / 3600)


def _clock(item, detour, now):
    start = datetime.fromisoformat(item["failed_at"])
    end = datetime.fromisoformat(item["closed_at"]) if item.get("closed_at") else now
    elapsed = _hours(start, end)
    params = item.get("params") or {}
    row = {"incident": item["id"], "crossing": item["crossing"], "name": item["name"], "failed_at": item["failed_at"],
           "closed_at": item.get("closed_at"), "hours_closed": round(elapsed, 2), "detour_min": detour,
           "expected_hours": params.get("expected_hours"), "rate_per_hour": None, "person_hours": None,
           "trips_prevented": None, "trips_per_hour": None, "projected_person_hours": None, "label": "Modelled"}
    vehicles, occupancy = params.get("vehicles_per_day"), params.get("occupancy")
    if vehicles is None or occupancy is None:
        row["needs"] = "vehicles_per_day and occupancy (no traffic figures are invented)"
        return row
    if detour is None:
        row["trips_per_hour"] = round(vehicles / 24, 2)
        row["trips_prevented"] = round(vehicles / 24 * elapsed)
        return row
    rate = vehicles / 24 * occupancy * detour / 60
    row["rate_per_hour"] = round(rate, 2)
    row["person_hours"] = round(rate * elapsed)
    if row["expected_hours"]:
        row["projected_person_hours"] = round(rate * max(row["expected_hours"], elapsed))
    return row


def _isolation(confirmed, net, now):
    """People x hours cut off from all mapped hospitals, following the order in which closures were confirmed."""
    items = sorted(confirmed, key=lambda i: i["failed_at"])
    total, rate = 0.0, 0
    for k, item in enumerate(items):
        start = datetime.fromisoformat(item["failed_at"])
        end = datetime.fromisoformat(items[k + 1]["failed_at"]) if k + 1 < len(items) else now
        rate = network.scenario([i["crossing"] for i in items[:k + 1]], net=net)["modelled"]["population_disconnected"]
        total += rate * _hours(start, end)
    return round(total), rate


def _repair(ids, impact, net, confirmed=None):
    base = impact["modelled"]
    detours = {c["id"]: c.get("detour_min") for c in impact.get("closed", [])}
    repair_days = {}
    journeys = {}
    for item in confirmed or []:
        p = item.get("params") or {}
        if p.get("expected_hours"):
            repair_days[item["crossing"]] = max(0.1, float(p["expected_hours"]) / 24.0)
        if p.get("vehicles_per_day") is not None:
            journeys[item["crossing"]] = float(p["vehicles_per_day"])

    seq_order: dict[str, int] = {}
    seq_daily_loss: dict[str, int] = {}
    t1_cap = assumptions.SERVICE_TIERS["life_critical"]["threshold_min"]
    if len(ids) >= 2 and len(ids) <= 25:
        try:
            seq = sequencing.sequence_repairs(
                net,
                ids,
                repair_days=repair_days or None,
                journeys_per_crossing=journeys or None,
                max_hospital_min_cap=t1_cap,
            )
            seq_order = {cid: idx for idx, cid in enumerate(seq["optimal_order"], 1)}
            seq_daily_loss = {s["crossing"]: s["daily_loss_during_step_eur"] for s in seq["steps"]}
        except Exception:
            seq_order = {}

    rows = []
    for crossing in ids:
        rest = [x for x in ids if x != crossing]
        after = network.scenario(rest, net=net)["modelled"] if rest else {"population_disconnected": 0,
                                                                          "population_losing_access": 0}
        rows.append({
            "crossing": crossing,
            "name": net.crossings[crossing]["name"],
            "reconnects_people": base["population_disconnected"] - after["population_disconnected"],
            "restores_access_people": base["population_losing_access"] - after["population_losing_access"],
            "detour_min": detours.get(crossing),
            "recommended_rank": seq_order.get(crossing),
            "modelled_daily_loss_eur": seq_daily_loss.get(crossing),
        })
    return sorted(
        rows,
        key=lambda r: (
            r["recommended_rank"] if r["recommended_rank"] is not None else 999,
            -r["reconnects_people"],
            -r["restores_access_people"],
            r["crossing"],
        ),
    )


def _actions(result, confirmed, reported, suspected):
    actions = []
    impact = result["impact"]
    if impact:
        for s in impact["settlements"]:
            people = f"{s['population']:,} people" if s["population"] else "population unknown"
            if s["disconnected"]:
                actions.append({"priority": "critical", "kind": "isolated", "text":
                                f"{s['name']} ({people}) has no road access to a mapped hospital. Establish air or sea "
                                f"medical evacuation capability, inform the mayor, check vulnerable residents and "
                                f"consider a temporary medical post."})
            elif (s["hospital_delta"] or 0) >= 10:
                route = f" via {', '.join(s['route_after'])}" if s.get("route_after") else ""
                actions.append({"priority": "high", "kind": "detour", "text":
                                f"Ambulances for {s['name']} ({people}): route{route} to {s['hospital_after_name']}, "
                                f"now {s['hospital_after']} min (+{s['hospital_delta']} min)."})
        top = result["repair_priority"][0] if result["repair_priority"] else None
        if top and len(result["repair_priority"]) > 1 and (top["reconnects_people"] or top["restores_access_people"]):
            actions.append({"priority": "high", "kind": "repair", "text":
                            f"Repair or provide a temporary crossing at {top['name']} first: it reconnects "
                            f"{top['reconnects_people']:,} people and restores 30-minute access for "
                            f"{top['restores_access_people']:,}."})
        for i in confirmed:
            actions.append({"priority": "medium", "kind": "closure", "text":
                            f"Keep {i['name']} closed and signposted; place police at the approach junctions."})
    voi = result.get("inspection_voi")
    if voi and voi.get("top_to_inspect"):
        top_c = voi["candidates"][0]
        if top_c.get("evpi_cap_person_days"):
            voi_detail = f"avoids ~{top_c['evpi_cap_person_days']:,} hospital-cap person-days"
        elif top_c["evpi_eur"]:
            voi_detail = f"expected avoidable regret {top_c['evpi_eur']:,} EUR"
        else:
            voi_detail = f"{top_c['isolated_pop_if_closed']:,} isolated if closed"
        actions.append({
            "priority": "high",
            "kind": "inspect_voi",
            "crossing": top_c["crossing"],
            "text": f"Inspect {top_c['name']} first (VOI): {voi_detail}.",
        })
    for i in reported:
        actions.append({"priority": "high", "kind": "verify", "text":
                        f"Verify {i['name']} on site ({i['rule']}) and confirm or reopen it."})
    groups = {}
    for i in suspected:
        reason = (i["evidence"][0]["source"] + ": " + i["evidence"][0]["kind"]) if i["evidence"] else "automatic flag"
        groups.setdefault(reason, []).append(i["name"])
    for reason, all_names in groups.items():
        names = list(dict.fromkeys(all_names))
        listed = ", ".join(names[:5]) + (" and others" if len(names) > 5 else "")
        actions.append({"priority": "medium", "kind": "inspect", "text":
                        f"Inspect {len(names)} crossing{'s' if len(names) > 1 else ''} ({listed}). Reason: {reason}."})
    order = {"critical": 0, "high": 1, "medium": 2}
    return sorted(actions, key=lambda a: order[a["priority"]])


def build(open_items, closed_items, net, now):
    confirmed = [i for i in open_items if i["status"] == "confirmed"]
    reported = [i for i in open_items if i["status"] == "reported"]
    suspected = [i for i in open_items if i["status"] == "suspected"]
    result = {"impact": None, "if_reports_confirmed": None, "cost": [], "isolation": None,
              "repair_priority": [], "inspection_voi": None, "actions": []}
    ids = [i["crossing"] for i in confirmed]
    if ids:
        impact = network.scenario(ids, net=net)
        result["impact"] = impact
        detours = {c["id"]: c["detour_min"] for c in impact["closed"]}
        for i in confirmed:
            i["detour_min"] = detours[i["crossing"]]
        result["cost"] = [_clock(i, detours[i["crossing"]], now) for i in confirmed]
        total, rate = _isolation(confirmed, net, now)
        result["isolation"] = {"person_hours": total, "people_now": rate, "as_of": now.isoformat(timespec="seconds"),
                               "label": "Modelled", "unit": "people x hours without road access to a mapped hospital"}
        result["repair_priority"] = _repair(ids, impact, net, confirmed)
    unverified = {i["crossing"]: i["status"] for i in (reported + suspected)[:15]}
    if unverified:
        try:
            result["inspection_voi"] = sequencing.rank_inspection_voi(
                net,
                ids,
                unverified,
                max_hospital_min_cap=assumptions.SERVICE_TIERS["life_critical"]["threshold_min"],
            )
        except Exception:
            result["inspection_voi"] = None
    if reported:
        extra = network.scenario(ids + [i["crossing"] for i in reported], net=net)["modelled"]
        result["if_reports_confirmed"] = {k: extra[k] for k in ("population_losing_access", "population_disconnected",
                                                                "disconnected_settlements")}
    for i in closed_items:
        if i.get("failed_at"):
            result["cost"].append(_clock(i, i.get("detour_min"), now) | {"final": True})
    result["actions"] = _actions(result, confirmed, reported, suspected)
    return result
