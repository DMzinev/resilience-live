"""Signal contract and fusion rules F1-F5. All rules are labelled assumptions (see README, 'Assumptions').

A signal is one piece of evidence from one source about zero or more crossings:
  id, source, kind, confidence, crossings, observed_at, valid_from, valid_until, ref, note
kind:        closure | restriction | hazard_on_road | inundation | exposure | aoi | warning | planned | chronic | incident | report
confidence:  official | observed | modelled | operator
"""
from datetime import datetime

RANK = {"normal": 0, "suspected": 1, "reported": 2, "confirmed": 3}
EARLY = {"exposure", "aoi", "warning", "planned", "incident", "chronic"}


def fuse(evidence):
    """Status of one crossing from its active evidence. Returns (status, rule)."""
    if not evidence:
        return "normal", "F5 no active evidence"
    kinds = {}
    for e in evidence:
        kinds.setdefault(e["kind"], set()).add(e["source"])
    if "closure" in kinds:
        return "confirmed", "F1 closure record or operator confirmation"
    strong = kinds.get("inundation", set()) | kinds.get("hazard_on_road", set())
    support = strong | kinds.get("exposure", set()) | kinds.get("restriction", set()) | kinds.get("report", set())
    if strong and len(support) >= 2:
        return "confirmed", "F2 observed flooding or road damage + independent source"
    if strong or "restriction" in kinds or "report" in kinds:
        return "reported", "F3 single observed / official sign of damage"
    return "suspected", "F4 early warning or context only"


def _t(value):
    return datetime.fromisoformat(value) if value else None


def active_evidence(signals, crossing, now, reopened_at=None):
    """Signals that apply to a crossing now. An operator reopening suppresses evidence observed before it."""
    out = []
    for s in signals:
        if crossing not in s["crossings"]:
            continue
        until = _t(s.get("valid_until"))
        if until and until < now:
            continue
        frm = _t(s.get("valid_from"))
        if frm and frm > now:
            continue
        observed = _t(s.get("observed_at"))
        if reopened_at and s.get("confidence") != "operator" and observed and observed <= reopened_at:
            continue
        out.append(s)
    return out
