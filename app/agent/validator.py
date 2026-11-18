"""Output contract validator and guardrails for the AI Analyst Agent (WP5, Section 6.4).

Testable guardrails:
1. Numeric check: every standalone number in `narrative` must appear in the deterministic
   tool outputs of the same run (Acceptance Test 4).
2. No "safe" claims: rejects phrases like "safe" or "no risk" when data gaps / missing inputs exist.
3. Evidence required: every priority_action must cite >= 1 valid evidence_id present in tool outputs.
4. Schema completeness: validates required keys and types of the analyst JSON contract.
"""
from __future__ import annotations

import re
from typing import Any

REQUIRED_KEYS = {
    "headline",
    "top_settlements",
    "priority_actions",
    "assumptions",
    "data_gaps",
    "confidence",
    "narrative",
}

UNSAFE_CLAIM_RE = re.compile(
    r"\b(completely\s+safe|totally\s+safe|safe\s+to\s+use|is\s+safe|are\s+safe|safe|no\s+risk|zero\s+risk|risk[- ]free|unaffected)\b",
    re.I,
)

# Standalone numbers (excluding identifiers like X045, EMSR738, C1, P50, F1, M3, 2024-07-18)
_TOKEN_NUM_RE = re.compile(r"(?<![A-Za-z0-9_.\-/])(\d[\d,]*(?:\.\d+)?)(?![A-Za-z0-9_.\-/])")
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2}|Z)?)?\b")
_ID_CODE_RE = re.compile(r"\b(?:EMSR\d+|X\d{3}|C[1-6]|P10|P50|P90|F[1-7]|M[1-3]|Tier\s*[1-3]|S[1-3])\b", re.I)


class ValidationError(ValueError):
    """Raised when an analyst response violates one or more guardrails."""
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def _collect_numbers(obj: Any, acc: set[str]) -> None:
    """Recursively collect every numeric representation present in deterministic tool outputs."""
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, (int, float)):
        fval = float(obj)
        acc.add(f"{fval:g}")
        acc.add(str(int(round(fval))))
        acc.add(f"{fval:.1f}".rstrip("0").rstrip("."))
        acc.add(f"{fval:.2f}".rstrip("0").rstrip("."))
        return
    if isinstance(obj, str):
        for m in _TOKEN_NUM_RE.findall(obj):
            norm = m.replace(",", "")
            try:
                fval = float(norm)
                acc.add(norm)
                acc.add(f"{fval:g}")
                acc.add(str(int(round(fval))))
            except ValueError:
                pass
        return
    if isinstance(obj, dict):
        for v in obj.values():
            _collect_numbers(v, acc)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            _collect_numbers(v, acc)


def _collect_evidence_ids(obj: Any, acc: set[str]) -> None:
    """Collect valid evidence/incident/event/crossing identifiers from tool outputs."""
    if isinstance(obj, dict):
        for k in ("event_id", "id", "crossing", "crossing_id", "signal"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                acc.add(v.strip())
        for k in ("evidence_ids", "affected_crossings", "crossings"):
            vals = obj.get(k)
            if isinstance(vals, list):
                for item in vals:
                    if isinstance(item, str) and item.strip():
                        acc.add(item.strip())
        for v in obj.values():
            _collect_evidence_ids(v, acc)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _collect_evidence_ids(v, acc)


def extract_narrative_numbers(narrative: str) -> list[str]:
    """Extract normalized standalone numbers from narrative text (excluding IDs and ISO dates)."""
    cleaned = _ISO_DATE_RE.sub(" ", narrative or "")
    cleaned = _ID_CODE_RE.sub(" ", cleaned)
    out = []
    for raw in _TOKEN_NUM_RE.findall(cleaned):
        norm = raw.replace(",", "")
        try:
            fval = float(norm)
            out.append(f"{fval:g}")
        except ValueError:
            out.append(norm)
    return out


def validate_response(
    response: dict[str, Any],
    tool_outputs: dict[str, Any],
    *,
    require_evidence_match: bool = True,
) -> list[str]:
    """Validate an analyst response against all guardrails. Raises ValidationError if invalid."""
    errors: list[str] = []
    if not isinstance(response, dict):
        raise ValidationError(["Analyst response must be a JSON object."])

    missing = sorted(REQUIRED_KEYS - set(response.keys()))
    if missing:
        errors.append(f"Missing required keys: {', '.join(missing)}")

    if response.get("confidence") not in ("low", "medium", "high"):
        errors.append("confidence must be 'low', 'medium', or 'high'.")

    narrative = str(response.get("narrative") or "")
    if not narrative.strip():
        errors.append("narrative must be non-empty.")

    # Guardrail 1: Numeric check
    allowed_numbers: set[str] = set()
    _collect_numbers(tool_outputs, allowed_numbers)
    narrative_nums = extract_narrative_numbers(narrative)
    ungrounded = [n for n in narrative_nums if n not in allowed_numbers]
    if ungrounded:
        errors.append(
            f"Numeric guardrail failed: narrative contains numbers absent from tool outputs: {ungrounded}"
        )

    # Guardrail 2: No "safe" claims when any data gap exists
    gaps = list(response.get("data_gaps") or []) + list(tool_outputs.get("data_gaps") or [])
    if gaps:
        m = UNSAFE_CLAIM_RE.search(narrative)
        if m:
            errors.append(
                f"Safety-claim guardrail failed: narrative uses '{m.group(0)}' despite open data gaps."
            )

    # Guardrail 3: Evidence required for every priority_action
    valid_evidence_ids: set[str] = set()
    _collect_evidence_ids(tool_outputs, valid_evidence_ids)
    actions = response.get("priority_actions")
    if not isinstance(actions, list):
        errors.append("priority_actions must be a list.")
    else:
        for idx, act in enumerate(actions):
            if not isinstance(act, dict):
                errors.append(f"priority_actions[{idx}] must be an object.")
                continue
            ev_ids = act.get("evidence_ids")
            if not isinstance(ev_ids, list) or not ev_ids:
                errors.append(f"priority_actions[{idx}] missing required non-empty evidence_ids.")
                continue
            if require_evidence_match and valid_evidence_ids:
                unknown = [eid for eid in ev_ids if eid not in valid_evidence_ids]
                if unknown:
                    errors.append(
                        f"priority_actions[{idx}] cites unknown evidence_ids not in tool outputs: {unknown}"
                    )

    if errors:
        raise ValidationError(errors)
    return narrative_nums
