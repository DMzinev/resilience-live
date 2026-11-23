"""Registry of the assumed modelling constants, returned by `assumptions_report()` and GET /v1/assumptions.

Covers service tiers, hazard buffers, demand and traffic defaults, Monte Carlo bands and economic values.
Search and engine limits (detour search pairs, OD place cap, Tsarevo case-study values in costs.py) live
next to the code that uses them.
"""
from __future__ import annotations

import math
from typing import Any

# ---------------------------------------------------------------------------
# Service-access tiers (WP3, Technical Proposal Section 4.3)
# ---------------------------------------------------------------------------
SERVICE_TIERS: dict[str, dict[str, Any]] = {
    "life_critical": {
        "tier": 1,
        "label": "Life-critical",
        "osm_tags": ["amenity=hospital", "amenity=clinic", "emergency=ambulance_station", "amenity=fire_station"],
        "threshold_min": 30.0,
        "weight": 1.0,
        "owner": "team",
        "provenance_status": "team_assumption_unverified",
        "source": "Technical Proposal Section 4.3 (team engineering assumption; not empirically calibrated)",
        "note": "Emergency medical/rescue access; 30-minute threshold and weight 1.0 are non-empirical assumptions.",
    },
    "essential": {
        "tier": 2,
        "label": "Essential",
        "osm_tags": ["amenity=pharmacy", "amenity=school", "shop=supermarket", "amenity=fuel"],
        "threshold_min": 45.0,
        "weight": 0.5,
        "owner": "team",
        "provenance_status": "team_assumption_unverified",
        "source": "Technical Proposal Section 4.3 (team engineering assumption; not empirically calibrated)",
        "note": "Daily necessities and fuel; 45-minute threshold and 0.5 weight are non-empirical assumptions.",
    },
    "community": {
        "tier": 3,
        "label": "Community / economic",
        "osm_tags": ["amenity=bank", "amenity=post_office", "amenity=townhall", "public_transport=station"],
        "threshold_min": 60.0,
        "weight": 0.2,
        "owner": "team",
        "provenance_status": "team_assumption_unverified",
        "source": "Technical Proposal Section 4.3 (team engineering assumption; not empirically calibrated)",
        "note": "Municipal, postal, banking and transit access; 60-minute threshold and 0.2 weight are assumptions.",
    },
}

# ---------------------------------------------------------------------------
# Spatial buffers for hazard footprints (WP1, Section 5.3 - 5.5)
# ---------------------------------------------------------------------------
FLOOD_BUFFER_M = 300.0       # Rule M3 in app/sources/flood_extent.py (GFM/CEMS permanent-water river mask)
FIRE_BUFFER_M = 500.0        # Team assumption: smoke/safety clearance buffer around burnt perimeter
EARTHQUAKE_BUFFER_M = 200.0  # Team assumption: clearance buffer around shaking/damage footprint

# ---------------------------------------------------------------------------
# Demand & traffic defaults (WP4, Section 4.4)
# Only used when the user/caller explicitly opts into fallback defaults.
# ---------------------------------------------------------------------------
SETTLEMENT_POPULATION_SOURCE = (
    "OpenStreetMap place=city|town|village population=* tags "
    "(derived from historical Bulgarian census tags; NSI 2021 cross-check pending)"
)
SEASONAL_MULTIPLIER_DEFAULT = 1.0
SEASONAL_MULTIPLIER_PEAK_COASTAL = 2.5
SEASONAL_MULTIPLIER_RANGE = (1.0, 5.0)

DEFAULT_OCCUPANCY = 1.5
OCCUPANCY_BOUNDS = (1.0, 5.0)
OD_GRAVITY_BETA = 0.05
OD_GRAVITY_BETA_BAND = (0.02, 0.10)
OD_UNSERVED_PENALTY_MIN = 480.0
DEFAULT_VALUE_OF_TIME_EUR = 12.5
DEFAULT_DAILY_ISOLATION_COST_EUR = 30.0
DEFAULT_VEHICLE_OPERATING_COST_EUR_KM = 0.28
DEFAULT_CO2_G_PER_VEH_KM = 170.0
DEFAULT_CARBON_PRICE_EUR_PER_TONNE = 100.0
DEFAULT_EMERGENCY_LOGISTICS_EUR_PER_PERSON_DAY = 8.0

INPUT_BOUNDS: dict[str, dict[str, Any]] = {
    "hours": {"min": 0.0, "exclusive_min": True, "max": 2160.0, "unit": "hours"},
    "journeys": {"min": 0.0, "max": 200000.0, "unit": "vehicles/day"},
    "journeys_a": {"min": 0.0, "max": 200000.0, "unit": "vehicles/day"},
    "occupancy": {"min": OCCUPANCY_BOUNDS[0], "max": OCCUPANCY_BOUNDS[1], "unit": "people/vehicle"},
    "seasonal_multiplier": {"min": SEASONAL_MULTIPLIER_RANGE[0], "max": SEASONAL_MULTIPLIER_RANGE[1], "unit": "multiplier"},
    "value_of_time": {"min": 0.0, "max": 200.0, "unit": "EUR/person-hour"},
    "value_of_time_eur": {"min": 0.0, "max": 200.0, "unit": "EUR/person-hour"},
    "daily_isolation_eur_per_person": {"min": 0.0, "max": 500.0, "unit": "EUR/person-day"},
    "repair_days_a": {"min": 0.0, "exclusive_min": True, "max": 90.0, "unit": "days"},
    "repair_days_b": {"min": 0.0, "exclusive_min": True, "max": 90.0, "unit": "days"},
    "bypass_days_b": {"min": 0.0, "exclusive_min": True, "max": 90.0, "unit": "days"},
    "voc_eur_per_km": {"min": 0.0, "max": 5.0, "unit": "EUR/km"},
    "co2_g_per_km": {"min": 0.0, "max": 2000.0, "unit": "g/km"},
    "carbon_eur_per_tonne": {"min": 0.0, "max": 1000.0, "unit": "EUR/tonne"},
    "emergency_logistics_eur_per_person_day": {"min": 0.0, "max": 200.0, "unit": "EUR/person-day"},
    "stock_depletion_threshold_days": {"min": 0.0, "exclusive_min": True, "max": 90.0, "unit": "days"},
    "stock_depletion_multiplier": {"min": 1.0, "max": 5.0, "unit": "multiplier"},
    "bypass_setup_eur": {"min": 0.0, "max": 50_000_000.0, "unit": "EUR"},
    "mc_draws": {"min": 0, "max": 2000, "unit": "draws"},
    "buffer_m": {"min": 0.0, "max": 5000.0, "unit": "metres"},
    "crews": {"min": 1, "max": 10, "unit": "crews"},
    "budget_eur": {"min": 0.0, "max": 500_000_000.0, "unit": "EUR"},
}


def check_bound(name: str, value: float | int | None, *, max_override: float | None = None) -> None:
    """Validate one numeric input against INPUT_BOUNDS, raising ValueError with clear range."""
    if value is None:
        return
    spec = INPUT_BOUNDS[name]
    lo = spec["min"]
    hi = max_override if max_override is not None else spec["max"]
    exclusive_min = bool(spec.get("exclusive_min"))
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        raise ValueError(f"{name} must be a finite number between {lo} and {hi}")
    num = float(value)
    too_low = (num <= lo) if exclusive_min else (num < lo)
    if too_low or num > hi:
        bracket = f"({lo}, {hi}]" if exclusive_min else f"[{lo}, {hi}]"
        raise ValueError(f"{name} must be within {bracket} ({spec['unit']})")

# Assumed daily vehicles by OSM road class (used ONLY when traffic_mode='road_class_default')
ROAD_CLASS_DEFAULT_TRAFFIC: dict[str, int] = {
    "motorway": 8000,
    "trunk": 4000,
    "primary": 2500,
    "secondary": 1200,
    "tertiary": 600,
    "unclassified": 250,
    "fallback": 400,
}

# ---------------------------------------------------------------------------
# Monte Carlo uncertainty parameters (WP2, Section 4.5)
# ---------------------------------------------------------------------------
MONTE_CARLO_DRAWS = 250
MONTE_CARLO_SEED = 42
DURATION_FACTOR_BOUNDS = (0.75, 1.25)     # Symmetric +-25% team band when explicit P10/P90 bounds are absent
POPULATION_FACTOR_BOUNDS = (0.80, 1.20)   # Symmetric +-20% team band for census lag / seasonal presence
TRAFFIC_FACTOR_BOUNDS = (0.75, 1.25)      # Symmetric +-25% team band around daily traffic volume
SPEED_FACTOR_BOUNDS = (0.85, 1.15)        # Symmetric +-15% team band for effective speed / detour time
OCCUPANCY_JITTER_BOUNDS = (0.85, 1.15)    # Symmetric +-15% team band for vehicle occupancy, clamped to [1.0, 5.0]

# ---------------------------------------------------------------------------
# Standard attribution strings (Appendix A, rule 7)
# ---------------------------------------------------------------------------
CEMS_ATTRIBUTION = "© European Union, Copernicus Emergency Management Service"
OSM_ATTRIBUTION = "© OpenStreetMap contributors (ODbL)"


def supplied_overrides(**values: tuple[Any, Any]) -> dict[str, Any]:
    """Keep only (value, default) pairs whose value differs from the documented default.

    API models fill defaults before the engine runs, so presence alone cannot show a user choice; a value
    equal to the default stays labelled as the unverified team assumption it is.
    """
    return {k: v for k, (v, default) in values.items() if v is not None and v != default}


def assumptions_report(overrides: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Return every assumed constant with its current value, unit, owner, and provenance."""
    ov = overrides or {}
    rows: list[dict[str, Any]] = []
    for key, spec in SERVICE_TIERS.items():
        rows.append({
            "name": f"service_tier.{key}.threshold_min",
            "value": ov.get(f"threshold_{key}", spec["threshold_min"]),
            "unit": "minutes",
            "owner": spec["owner"],
            "provenance_status": spec["provenance_status"],
            "source": spec["source"],
            "note": spec["note"],
        })
        rows.append({
            "name": f"service_tier.{key}.weight",
            "value": spec["weight"],
            "unit": "dimensionless",
            "owner": spec["owner"],
            "provenance_status": spec["provenance_status"],
            "source": spec["source"],
            "note": f"Relative importance weight for {spec['label']} tier (not empirical).",
        })
    rows.extend([
        {
            "name": "hazard.flood.buffer_m",
            "value": ov.get("flood_buffer_m", FLOOD_BUFFER_M),
            "unit": "metres",
            "owner": "team",
            "provenance_status": "source_rule",
            "source": "Rule M3 (app/sources/flood_extent.py NEAR_M=300)",
            "note": "Distance from flood polygon within which crossings/roads are flagged (rivers masked in GFM).",
        },
        {
            "name": "hazard.fire.buffer_m",
            "value": ov.get("fire_buffer_m", FIRE_BUFFER_M),
            "unit": "metres",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Technical Proposal Section 5.4 (team engineering assumption)",
            "note": "Smoke and firefighting safety clearance buffer around burnt area perimeter.",
        },
        {
            "name": "hazard.earthquake.buffer_m",
            "value": ov.get("earthquake_buffer_m", EARTHQUAKE_BUFFER_M),
            "unit": "metres",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Technical Proposal Section 5.5 (team engineering assumption)",
            "note": "Clearance buffer around earthquake damage/shaking footprint.",
        },
        {
            "name": "demand.settlement_population_source",
            "value": "OSM population tags",
            "unit": "people",
            "owner": "source",
            "provenance_status": "observed_osm_unverified_census",
            "source": SETTLEMENT_POPULATION_SOURCE,
            "note": "Per-settlement population comes from bundled OSM node tags; may lag 2021 NSI census.",
        },
        {
            "name": "demand.seasonal_multiplier",
            "value": ov.get("seasonal_multiplier", SEASONAL_MULTIPLIER_DEFAULT),
            "unit": "multiplier",
            "owner": "user" if "seasonal_multiplier" in ov else "team",
            "provenance_status": "user_supplied" if "seasonal_multiplier" in ov else "team_assumption_unverified",
            "source": "Technical Proposal Section 4.4 (default 1.0; summer coastal peak 2.5 unverified team estimate)",
            "note": (
                f"Scales permanent OSM settlement population (1.0 = permanent; "
                f"reference peak {SEASONAL_MULTIPLIER_PEAK_COASTAL} is unverified against tourism occupancy data)."
            ),
        },
        {
            "name": "demand.default_occupancy",
            "value": ov.get("occupancy", DEFAULT_OCCUPANCY),
            "unit": "people/vehicle",
            "owner": "user" if "occupancy" in ov else "team",
            "provenance_status": "user_supplied" if "occupancy" in ov else "team_assumption_unverified",
            "source": "app/static/app.js operator prompt default (1.5; European passenger-car rule of thumb, unverified for Bulgaria)",
            "note": "Used only if caller supplies occupancy or opts into road_class_default traffic.",
        },
        {
            "name": "demand.road_class_default_traffic",
            "value": dict(ROAD_CLASS_DEFAULT_TRAFFIC),
            "unit": "vehicles/day",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Technical Proposal Section 4.4 (unverified engineering fallback; no RIA traffic counts yet)",
            "note": "Never applied silently; only used when traffic_mode='road_class_default'.",
        },
        {
            "name": "demand.od_gravity_beta",
            "value": ov.get("od_beta", OD_GRAVITY_BETA),
            "unit": "1/min",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Technical Proposal Section 4.2 (gravity decay parameter; sensitivity band [0.02, 0.10])",
            "note": "Exponential distance-decay exponent in w_ij = pop_i * pop_j * exp(-beta * t0_ij). Through-traffic is not modelled.",
        },
        {
            "name": "uncertainty.monte_carlo_draws",
            "value": ov.get("draws", MONTE_CARLO_DRAWS),
            "unit": "draws",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Technical Proposal Section 4.5",
            "note": "Seeded Monte Carlo sample size for P10/P50/P90 indirect-cost ranges.",
        },
        {
            "name": "uncertainty.monte_carlo_seed",
            "value": ov.get("seed", MONTE_CARLO_SEED),
            "unit": "integer",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Acceptance test 2 (deterministic reproducibility)",
            "note": "Fixed seed guarantees identical P10/P50/P90 outputs for identical inputs.",
        },
        {
            "name": "uncertainty.duration_factor_bounds",
            "value": list(DURATION_FACTOR_BOUNDS),
            "unit": "multiplier range",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Technical Proposal Section 4.5 (team engineering band)",
            "note": "Applied when explicit P10/P90 duration bounds are not supplied.",
        },
        {
            "name": "uncertainty.population_factor_bounds",
            "value": list(POPULATION_FACTOR_BOUNDS),
            "unit": "multiplier range",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Technical Proposal Section 4.4 / 4.5 (team uncertainty band for OSM tag lag & seasonal presence)",
            "note": "Varies exposed/isolated population across Monte Carlo draws so C3 ranges reflect demographic uncertainty.",
        },
        {
            "name": "uncertainty.traffic_factor_bounds",
            "value": list(TRAFFIC_FACTOR_BOUNDS),
            "unit": "multiplier range",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Technical Proposal Section 4.5 (team engineering band)",
            "note": "Symmetric +-25% uncertainty band around traffic count.",
        },
        {
            "name": "uncertainty.speed_factor_bounds",
            "value": list(SPEED_FACTOR_BOUNDS),
            "unit": "multiplier range",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Technical Proposal Section 4.5 (team engineering band)",
            "note": "Scales detour travel times and access-threshold travel times (+-15%).",
        },
        {
            "name": "uncertainty.occupancy_jitter_bounds",
            "value": list(OCCUPANCY_JITTER_BOUNDS),
            "unit": "multiplier range",
            "owner": "team",
            "provenance_status": "team_assumption_unverified",
            "source": "Technical Proposal Section 4.5 (team engineering band)",
            "note": "Scales occupancy (+-15%, clamped to [1.0, 5.0]).",
        },
        {
            "name": "economic.default_value_of_time_eur",
            "value": ov.get("value_of_time", DEFAULT_VALUE_OF_TIME_EUR),
            "unit": "EUR/person-hour",
            "owner": "user" if "value_of_time" in ov else "team",
            "provenance_status": "user_supplied" if "value_of_time" in ov else "team_assumption_unverified",
            "source": "Blended EU/Bulgarian passenger & utility detour value-of-time reference",
            "note": "Applied exclusively to C1 active detour person-hours, never multiplied against C3 wall-clock hours.",
        },
        {
            "name": "economic.default_daily_isolation_cost_eur",
            "value": ov.get("daily_isolation_eur_per_person", DEFAULT_DAILY_ISOLATION_COST_EUR),
            "unit": "EUR/person/day",
            "owner": "user" if "daily_isolation_eur_per_person" in ov else "team",
            "provenance_status": "user_supplied" if "daily_isolation_eur_per_person" in ov else "team_assumption_unverified",
            "source": "Municipal local output & emergency supply disruption allowance per completely isolated resident per day",
            "note": "Applied per full day of settlement isolation (hospital & road cut-off); never multiplied by 24h sleep/wake hours.",
        },
        {
            "name": "economic.vehicle_operating_cost_eur_per_km",
            "value": ov.get("voc_eur_per_km", DEFAULT_VEHICLE_OPERATING_COST_EUR_KM),
            "unit": "EUR/vehicle-km",
            "owner": "user" if "voc_eur_per_km" in ov else "team",
            "provenance_status": "user_supplied" if "voc_eur_per_km" in ov else "team_assumption_unverified",
            "source": "EU DG MOVE Handbook on the External Costs of Transport (fuel, tires & maintenance reference)",
            "note": "Applied along A* shortest-alternative extra vehicle-km on open detour routes.",
        },
        {
            "name": "economic.co2_g_per_vehicle_km",
            "value": ov.get("co2_g_per_km", DEFAULT_CO2_G_PER_VEH_KM),
            "unit": "gCO2/vehicle-km",
            "owner": "user" if "co2_g_per_km" in ov else "team",
            "provenance_status": "user_supplied" if "co2_g_per_km" in ov else "team_assumption_unverified",
            "source": "EEA / EU fleet average passenger & light-commercial CO2 emission factor on mountain/secondary detours",
            "note": "Multiplied by A* extra detour vehicle-km to quantify excess disaster greenhouse emissions.",
        },
        {
            "name": "economic.carbon_price_eur_per_tonne",
            "value": ov.get("carbon_eur_per_tonne", DEFAULT_CARBON_PRICE_EUR_PER_TONNE),
            "unit": "EUR/tCO2",
            "owner": "user" if "carbon_eur_per_tonne" in ov else "team",
            "provenance_status": "user_supplied" if "carbon_eur_per_tonne" in ov else "team_assumption_unverified",
            "source": "EIB / EU ETS shadow price of carbon reference (100 EUR/tCO2)",
            "note": "Monetizes A* detour excess CO2 emissions in the comprehensive indirect-cost ledger.",
        },
        {
            "name": "economic.emergency_logistics_eur_per_person_day",
            "value": ov.get("emergency_logistics_eur_per_person_day", DEFAULT_EMERGENCY_LOGISTICS_EUR_PER_PERSON_DAY),
            "unit": "EUR/person/day",
            "owner": "user" if "emergency_logistics_eur_per_person_day" in ov else "team",
            "provenance_status": "user_supplied" if "emergency_logistics_eur_per_person_day" in ov else "team_assumption_unverified",
            "source": "EU Civil Protection Mechanism (UCPM) mobile medical, water & relief logistics allowance",
            "note": "Applied per resident-day of complete settlement cut-off alongside municipal economic disruption.",
        },
    ])
    return rows
