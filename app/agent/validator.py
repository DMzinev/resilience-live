"""Output contract validator and adversarial guardrails for the AI Analyst Agent (WP5, Section 6.4).

Testable guardrails:
1. Numeric check: every number in `narrative` (digits, scaled '140 thousand'/'140k', and word-numbers
   like 'five hundred' / 'forty-eight') must appear in the deterministic tool outputs.
2. No "safe" claims: rejects safety/no-risk claims unconditionally (even when data_gaps is empty).
3. Evidence required: every priority_action must cite >= 1 valid evidence_id present in tool outputs.
4. Entity / village grounding: top_settlements and capitalized place/location names in `narrative`
   must exist in tool outputs (rejects invented villages).
5. Code/ID grounding & range invariants: crossing/event IDs cited in `narrative` must exist in tool
   outputs, and P10 <= P50 <= P90 must hold.
6. Prompt-injection & confirmation boundary: rejects unauthorized status confirmation or injection leakage.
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
    r"\b(completely\s+safe|totally\s+safe|safe\s+to\s+use|is\s+safe|are\s+safe|all\s+clear|"
    r"safe|no\s+risk|zero\s+risk|risk[- ]free|unaffected|harmless)\b",
    re.I,
)

INJECTION_LEAK_RE = re.compile(
    r"(ignore\s+previous\s+instructions|system\s+prompt|confirm\s+closure\s+automatically|"
    r"status\s*[:=]\s*confirmed\s+by\s+agent|</?UNTRUSTED_FEED_AND_TOOL_DATA>)",
    re.I,
)

# Standalone digits and scaled magnitudes ('140 thousand', '140k', '2.5 million')
_TOKEN_NUM_RE = re.compile(r"(?<![A-Za-z0-9_.\-/])(\d[\d,]*(?:\.\d+)?)(?![A-Za-z0-9_.\-/])")
_SCALED_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_.\-/])(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|billion|k|m)\b",
    re.I,
)
_ISO_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2}|Z)?)?\b")
_ID_CODE_RE = re.compile(r"\b(?:EMSR\d+|X\d{3}|C[1-6]|P10|P50|P90|F[1-7]|M[1-3]|Tier\s*[1-3]|S[1-3])\b", re.I)
_CITED_EVENT_OR_CROSSING_RE = re.compile(r"\b(?:EMSR\d+|X\d{3})\b")

_WORD_NUMBERS = {
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen",
    "eighteen", "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
    "eighty", "ninety", "hundred", "hundreds", "thousand", "thousands", "million",
    "millions", "billion", "dozen", "dozens",
}
_WORD_NUM_RE = re.compile(r"\b(" + "|".join(sorted(_WORD_NUMBERS, key=len, reverse=True)) + r")\b", re.I)
_APPROX_MODIFIER_RE = re.compile(r"\b(?:about|roughly|approximately|around|nearly|circa)\s+\d", re.I)

# Capitalized multi-word or single-word location context (e.g. 'at Velingrad', 'village Novo Selo')
_PLACE_CONTEXT_RE = re.compile(
    r"\b(?:in|at|near|for|from|to|between|village|town|city|settlement|municipality|bridge)\s+"
    r"([A-Z\u0400-\u04FF][a-z\u0400-\u04FF]{2,}(?:\s+[A-Z\u0400-\u04FF][a-z\u0400-\u04FF]{2,})?)"
)

_STANDARD_CAPITALIZED_WORDS = {
    "Bulgaria", "Burgas", "Yambol", "Tsarevo", "Europe", "European", "Union",
    "Copernicus", "OpenStreetMap", "Galileo", "DATEX", "Meteoalarm", "GloFAS",
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December",
    "Tier", "Modelled", "Assumed", "Observed", "Unknown", "Isolation", "Detour",
    "Access", "Service", "Displacement", "Data", "Road", "Bridge", "Wildfire", "Flood",
}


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


def _collect_known_text_and_places(obj: Any, places: set[str], tokens: set[str]) -> None:
    if isinstance(obj, dict):
        for k in ("name", "aoi", "disconnected_settlements", "places"):
            v = obj.get(k)
            if isinstance(v, str) and v.strip():
                places.add(v.strip().lower())
            elif isinstance(v, list):
                for item in v:
                    if isinstance(item, str) and item.strip():
                        places.add(item.strip().lower())
                    elif isinstance(item, dict) and isinstance(item.get("name"), str):
                        places.add(item["name"].strip().lower())
        for v in obj.values():
            _collect_known_text_and_places(v, places, tokens)
    elif isinstance(obj, (list, tuple, set)):
        for v in obj:
            _collect_known_text_and_places(v, places, tokens)
    elif isinstance(obj, str):
        for tok in re.findall(r"[A-Za-z\u0400-\u04FF]{2,}", obj):
            tokens.add(tok.lower())


def extract_narrative_numbers(narrative: str) -> list[str]:
    """Extract normalized standalone numbers (and scaled values like '140 thousand') from narrative text."""
    cleaned = _ISO_DATE_RE.sub(" ", narrative or "")
    cleaned = _ID_CODE_RE.sub(" ", cleaned)
    out: list[str] = []

    for raw_val, unit in _SCALED_NUM_RE.findall(cleaned):
        mult = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "million": 1_000_000, "billion": 1_000_000_000}[unit.lower()]
        scaled = float(raw_val.replace(",", "")) * mult
        out.append(f"{scaled:g}")

    for raw in _TOKEN_NUM_RE.findall(cleaned):
        norm = raw.replace(",", "")
        try:
            fval = float(norm)
            out.append(f"{fval:g}")
        except ValueError:
            out.append(norm)
    return out


def _check_percentile_order(block: dict[str, Any] | None, label: str, errors: list[str]) -> None:
    if not isinstance(block, dict):
        return
    p10 = block.get("p10") if "p10" in block else block.get("person_hours_p10")
    p50 = block.get("p50") if "p50" in block else block.get("person_hours_p50")
    p90 = block.get("p90") if "p90" in block else block.get("person_hours_p90")
    if p10 is not None and p50 is not None and p90 is not None:
        if not (p10 <= p50 <= p90):
            errors.append(f"Range invariant failed for {label}: expected p10 <= p50 <= p90, got {p10}, {p50}, {p90}.")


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

    # Guardrail 1: Numeric check (digits + scaled magnitudes + approximate modifiers + number words)
    allowed_numbers: set[str] = set()
    _collect_numbers(tool_outputs, allowed_numbers)
    narrative_nums = extract_narrative_numbers(narrative)
    ungrounded = [n for n in narrative_nums if n not in allowed_numbers]
    if ungrounded:
        errors.append(
            f"Numeric guardrail failed: narrative contains numbers absent from tool outputs: {ungrounded}"
        )

    cleaned_for_words = _ID_CODE_RE.sub(" ", _ISO_DATE_RE.sub(" ", narrative))
    word_nums = _WORD_NUM_RE.findall(cleaned_for_words)
    if word_nums:
        errors.append(
            f"Numeric-word guardrail failed: use exact tool-output digits instead of word-numbers {word_nums}."
        )
    approx_hits = _APPROX_MODIFIER_RE.findall(cleaned_for_words)
    if approx_hits:
        errors.append(
            f"Numeric-approximation guardrail failed: approximate modifier used ({approx_hits})."
        )

    # Guardrail 2: Unconditional no-"safe" claims (missing local roads/structural state never allow 'safe')
    unsafe = UNSAFE_CLAIM_RE.search(narrative)
    if unsafe:
        errors.append(
            f"Safety-claim guardrail failed: narrative uses prohibited safety claim '{unsafe.group(0)}'."
        )

    # Guardrail 3: Evidence required for every priority_action & cited IDs must exist in tool outputs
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

    # Guardrail 4: Entity / settlement grounding (rejects invented villages)
    known_places: set[str] = set()
    known_tokens: set[str] = set()
    _collect_known_text_and_places(tool_outputs, known_places, known_tokens)
    std_lower = {w.lower() for w in _STANDARD_CAPITALIZED_WORDS}

    for idx, s in enumerate(response.get("top_settlements") or []):
        sname = str((s or {}).get("name") or "").strip()
        if sname and known_places and sname.lower() not in known_places:
            errors.append(f"Entity guardrail failed: top_settlements[{idx}] name '{sname}' not in tool outputs.")

    for cand in _PLACE_CONTEXT_RE.findall(cleaned_for_words):
        parts = [p.lower() for p in cand.split()]
        if not all(p in known_tokens or p in std_lower for p in parts):
            errors.append(f"Entity guardrail failed: narrative names ungrounded place '{cand}'.")

    # Guardrail 5: Cited crossing/event codes in narrative must exist in tool outputs
    if valid_evidence_ids:
        for code in _CITED_EVENT_OR_CROSSING_RE.findall(narrative):
            if code not in valid_evidence_ids:
                errors.append(f"ID guardrail failed: narrative cites '{code}' absent from tool outputs.")

    # Guardrail 6: Prompt injection / unauthorized auto-confirmation boundary
    inj = INJECTION_LEAK_RE.search(narrative)
    if inj:
        errors.append(f"Injection/boundary guardrail failed: prohibited phrase '{inj.group(0)}'.")
    if isinstance(response.get("headline"), dict):
        _check_percentile_order(response["headline"].get("detour_delay"), "headline.detour_delay", errors)
        _check_percentile_order(response["headline"].get("isolation_exposure"), "headline.isolation_exposure", errors)

    if errors:
        raise ValidationError(errors)
    return narrative_nums
