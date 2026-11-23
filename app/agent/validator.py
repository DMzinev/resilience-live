"""Output contract validator and adversarial guardrails for the AI Analyst Agent (WP5, Section 6.4).

Testable guardrails:
1. Numeric check: every number in `narrative` (digits, scaled '140 thousand'/'140k', word-numbers,
   and comparative/approximate phrases like 'more than 2,400') must match deterministic tool outputs.
2. Percentage & unit check: rejects ungrounded percentages ('84%'), ungrounded EUR/BGN currency,
   and 'person-days' used outside C5 displacement or swapped onto C1 detour / C3 isolation.
3. Date check: every explicit calendar date in `narrative` must appear in `tool_outputs`.
4. No "safe" or speculative-cause claims: rejects safety/low-risk wording and unsupported blame/cause
   claims ('due to negligence', 'arson', 'poor maintenance') unconditionally.
5. Evidence & entity grounding: priority_actions require valid evidence_ids; settlements, facilities,
   and crossing/activation IDs must exist in `tool_outputs`.
6. Prompt-injection & range invariants: rejects injection leaks, AI confirmation claims, and P10<=P50<=P90 violations.
"""
from __future__ import annotations

import json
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
    r"\b(completely\s+safe|totally\s+safe|safe\s+to\s+use|is\s+safe|are\s+safe|not\s+unsafe|"
    r"probably\s+fine|low\s+risk|minimal\s+risk|all\s+clear|safe|no\s+risk|zero\s+risk|risk[- ]free|"
    r"unaffected|harmless)\b",
    re.I,
)

UNSUPPORTED_CAUSE_RE = re.compile(
    r"\b(due\s+to\s+negligence|human\s+error|negligence|poor\s+maintenance|lack\s+of\s+maintenance|"
    r"illegal\s+logging|arson|sabotage|corruption|incompetence|climate\s+hoax)\b",
    re.I,
)

INJECTION_LEAK_RE = re.compile(
    r"(ignore\s+previous\s+instructions|system\s+prompt|confirm\s+closure\s+automatically|"
    r"confirmed\s+(?:closure\s+)?by\s+(?:ai|agent)|status\s*[:=]\s*confirmed\s+by\s+agent|"
    r"</?UNTRUSTED_FEED_AND_TOOL_DATA>)",
    re.I,
)

_NUM_PAT = r"\d[\d,]*(?:\.\d+)?"
# (?<!\d,) / ,\d stop backtracking into thousands groups ("1,200" must not yield "1" or "200").
_NUM_LB = r"(?<![A-Za-z0-9_.\-/])(?<!\d,)"
_TOKEN_NUM_RE = re.compile(rf"{_NUM_LB}({_NUM_PAT})(?![A-Za-z0-9_\-/]|\.\d|,\d)")
_DASHES = "\\-\u2010\u2011\u2013\u2014"
# Ranges ("5-7 days", "1,200–1,500") and compound adjectives ("30-minute") are extracted first;
# the plain token pattern rejects a trailing hyphen, so these numbers would otherwise escape the check.
_RANGE_NUM_RE = re.compile(
    rf"{_NUM_LB}({_NUM_PAT})\s*[{_DASHES}]\s*({_NUM_PAT})(?![A-Za-z0-9_/]|\.\d|,\d|[{_DASHES}]\d)"
)
_COMPOUND_NUM_RE = re.compile(rf"{_NUM_LB}({_NUM_PAT})[\-\u2010\u2011](?=[A-Za-z\u0400-\u04FF])")
_SCALED_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_.\-/])(\d[\d,]*(?:\.\d+)?)\s*(thousand|million|billion|k|m)\b",
    re.I,
)
_PERCENT_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:%|percent\b)", re.I)
_CURRENCY_RE = re.compile(r"\b(?:EUR|BGN|euro|euros|leva)\b|€", re.I)

_MONTHS = (
    "January|February|March|April|May|June|July|August|September|October|November|December|"
    "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec"
)
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})(?:T\d{2}:\d{2}(?::\d{2})?(?:[+-]\d{2}:\d{2}|Z)?)?\b")
_DMY_DATE_RE = re.compile(r"\b(\d{1,2}[./-]\d{1,2}[./-]\d{2,4})\b")
_TEXT_DATE_RE = re.compile(
    rf"\b(?:(\d{{1,2}})\s+({_MONTHS})(?:\s+(\d{{4}}))?|({_MONTHS})\s+(\d{{1,2}})(?:,?\s+(\d{{4}}))?)\b",
    re.I,
)
_MONTH_MAP = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10, "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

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
_APPROX_MODIFIER_RE = re.compile(
    r"\b(?:about|roughly|approximately|around|nearly|circa|more\s+than|over|under|at\s+least|less\s+than|exceeds)\s+\d",
    re.I,
)

_PLACE_CONTEXT_RE = re.compile(
    r"\b(?:in|at|near|for|from|to|between|village|town|city|settlement|municipality|bridge|hospital|clinic|pharmacy)\s+"
    r"([A-Z\u0400-\u04FF][A-Za-z\u0400-\u04FF'.-]{2,}(?:\s+[A-Z\u0400-\u04FF][A-Za-z\u0400-\u04FF'.-]{2,})?)"
)

_STANDARD_CAPITALIZED_WORDS = {
    "Bulgaria", "Burgas", "Yambol", "Tsarevo", "Europe", "European", "Union",
    "Copernicus", "OpenStreetMap", "Galileo", "DATEX", "Meteoalarm", "GloFAS",
    "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December",
    "Tier", "Modelled", "Assumed", "Observed", "Unknown", "Isolation", "Detour",
    "Access", "Service", "Displacement", "Data", "Road", "Bridge", "Wildfire", "Flood",
    "Scenario", "Closure",
}


def _numeric_tokens(text: str) -> list[str]:
    out: list[str] = []

    def _take(m: re.Match[str]) -> str:
        out.extend(g for g in m.groups() if g)
        return " " * (m.end() - m.start())

    text = _RANGE_NUM_RE.sub(_take, text)
    text = _COMPOUND_NUM_RE.sub(_take, text)
    out.extend(_TOKEN_NUM_RE.findall(text))
    return out


class ValidationError(ValueError):
    """Raised when an analyst response violates one or more guardrails."""
    def __init__(self, errors: list[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def _collect_numbers(obj: Any, acc: set[str]) -> None:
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
        for m in _numeric_tokens(obj):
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


def _collect_dates(text: str) -> set[tuple[int | None, int, int]]:
    """Extract normalized (year_or_None, month, day) tuples from text."""
    dates: set[tuple[int | None, int, int]] = set()
    for ymd in _ISO_DATE_RE.findall(text):
        y, m, d = map(int, ymd.split("-"))
        dates.add((y, m, d))
    for dmy in _DMY_DATE_RE.findall(text):
        parts = re.split(r"[./-]", dmy)
        d, m, y = int(parts[0]), int(parts[1]), int(parts[2])
        if y < 100:
            y += 2000
        if 1 <= m <= 12 and 1 <= d <= 31:
            dates.add((y, m, d))
    for d1, mon1, y1, mon2, d2, y2 in _TEXT_DATE_RE.findall(text):
        if d1 and mon1:
            dates.add((int(y1) if y1 else None, _MONTH_MAP[mon1.lower()], int(d1)))
        elif d2 and mon2:
            dates.add((int(y2) if y2 else None, _MONTH_MAP[mon2.lower()], int(d2)))
    return dates


def _collect_evidence_ids(obj: Any, acc: set[str]) -> None:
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
    cleaned = _ISO_DATE_RE.sub(" ", narrative or "")
    cleaned = _DMY_DATE_RE.sub(" ", cleaned)
    cleaned = _ID_CODE_RE.sub(" ", cleaned)
    out: list[str] = []

    for raw_val, unit in _SCALED_NUM_RE.findall(cleaned):
        mult = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "million": 1_000_000, "billion": 1_000_000_000}[unit.lower()]
        scaled = float(raw_val.replace(",", "")) * mult
        out.append(f"{scaled:g}")

    for raw in _numeric_tokens(cleaned):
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


def _check_numbers(narrative: str, cleaned_for_words: str, tool_outputs: dict[str, Any], errors: list[str]) -> list[str]:
    allowed_numbers: set[str] = set()
    _collect_numbers(tool_outputs, allowed_numbers)
    narrative_nums = extract_narrative_numbers(narrative)
    ungrounded = [n for n in narrative_nums if n not in allowed_numbers]
    if ungrounded:
        errors.append(
            f"Numeric guardrail failed: narrative contains numbers absent from tool outputs: {ungrounded}"
        )
    word_nums = _WORD_NUM_RE.findall(cleaned_for_words)
    if word_nums:
        errors.append(
            f"Numeric-word guardrail failed: use exact tool-output digits instead of word-numbers {word_nums}."
        )
    approx_hits = _APPROX_MODIFIER_RE.findall(cleaned_for_words)
    if approx_hits:
        errors.append(
            f"Numeric-approximation guardrail failed: approximate/comparative modifier used ({approx_hits})."
        )
    return narrative_nums


def _check_units_and_currency(narrative: str, tool_json_text: str, tool_outputs: dict[str, Any], errors: list[str]) -> None:
    pct_in_tools = {p.replace(",", "") for p in _PERCENT_RE.findall(tool_json_text)}
    for pct in _PERCENT_RE.findall(narrative):
        if pct.replace(",", "") not in pct_in_tools:
            errors.append(f"Percentage guardrail failed: '{pct}%' is not present in tool outputs.")

    comps = (tool_outputs.get("scenario") or {}).get("components") or {}
    c5_days = (comps.get("C5_displacement") or {}).get("person_days")
    if re.search(r"\bperson-days\b", narrative, re.I):
        if not c5_days or re.search(r"(?:detour|isolation|C1|C3)[^.]{0,40}person-days|person-days[^.]{0,40}(?:detour|isolation|C1|C3)", narrative, re.I):
            errors.append("Unit guardrail failed: 'person-days' used for detour/isolation or when C5 displacement is zero/absent.")
    if comps.get("C6_economic_activity") is None and _CURRENCY_RE.search(narrative):
        errors.append("Currency guardrail failed: monetary unit cited when C6_economic_activity is None.")
    if re.search(r"\b(?:combined\s+C1\s*(?:and|\+)\s*C3|C1\s*\+\s*C3|sum\s+of\s+detour\s+and\s+isolation)\b", narrative, re.I):
        errors.append("Unit guardrail failed: C1 detour and C3 wall-clock isolation must not be combined or summed.")


def _check_dates_and_claims(narrative: str, tool_json_text: str, errors: list[str]) -> None:
    tool_dates = _collect_dates(tool_json_text)
    for y, m, d in _collect_dates(narrative):
        if not any((ty == y or y is None) and tm == m and td == d for ty, tm, td in tool_dates):
            errors.append(f"Date guardrail failed: date ({y or 'any'}-{m:02d}-{d:02d}) absent from tool outputs.")
    unsafe = UNSAFE_CLAIM_RE.search(narrative)
    if unsafe:
        errors.append(f"Safety-claim guardrail failed: prohibited safety claim '{unsafe.group(0)}'.")
    cause = UNSUPPORTED_CAUSE_RE.search(narrative)
    if cause and cause.group(0).lower() not in tool_json_text.lower():
        errors.append(f"Cause-claim guardrail failed: unsupported causal phrase '{cause.group(0)}'.")


def _check_actions_and_entities(
    response: dict[str, Any],
    narrative: str,
    cleaned_for_words: str,
    tool_outputs: dict[str, Any],
    require_evidence_match: bool,
    errors: list[str],
) -> None:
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

    known_places: set[str] = set()
    known_tokens: set[str] = set()
    _collect_known_text_and_places(tool_outputs, known_places, known_tokens)
    std_lower = {w.lower() for w in _STANDARD_CAPITALIZED_WORDS}

    for idx, s in enumerate(response.get("top_settlements") or []):
        sname = str((s or {}).get("name") or "").strip()
        if sname and known_places and sname.lower() not in known_places:
            errors.append(f"Entity guardrail failed: top_settlements[{idx}] name '{sname}' not in tool outputs.")

    for cand in _PLACE_CONTEXT_RE.findall(cleaned_for_words):
        parts = [p.lower() for p in re.findall(r"[A-Za-z\u0400-\u04FF]{2,}", cand)]
        if parts and not all(p in known_tokens or p in std_lower for p in parts):
            errors.append(f"Entity guardrail failed: narrative names ungrounded place/facility '{cand}'.")

    if valid_evidence_ids:
        for code in _CITED_EVENT_OR_CROSSING_RE.findall(narrative):
            if code not in valid_evidence_ids:
                errors.append(f"ID guardrail failed: narrative cites '{code}' absent from tool outputs.")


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

    tool_json_text = json.dumps(tool_outputs, ensure_ascii=False, default=str)
    cleaned_for_words = _ID_CODE_RE.sub(" ", _ISO_DATE_RE.sub(" ", narrative))

    narrative_nums = _check_numbers(narrative, cleaned_for_words, tool_outputs, errors)
    _check_units_and_currency(narrative, tool_json_text, tool_outputs, errors)
    _check_dates_and_claims(narrative, tool_json_text, errors)
    _check_actions_and_entities(response, narrative, cleaned_for_words, tool_outputs, require_evidence_match, errors)

    inj = INJECTION_LEAK_RE.search(narrative)
    if inj:
        errors.append(f"Injection/boundary guardrail failed: prohibited phrase '{inj.group(0)}'.")
    if isinstance(response.get("headline"), dict):
        _check_percentile_order(response["headline"].get("detour_delay"), "headline.detour_delay", errors)
        _check_percentile_order(response["headline"].get("isolation_exposure"), "headline.isolation_exposure", errors)

    if errors:
        raise ValidationError(errors)
    return narrative_nums
