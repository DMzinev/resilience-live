"""Multi-hazard footprint adapters (WP1)."""
from .base import DurationEstimate, EdgeRef, HazardFootprint, match_network_to_geometry
from . import fire, flood

__all__ = [
    "DurationEstimate",
    "EdgeRef",
    "HazardFootprint",
    "fire",
    "flood",
    "match_network_to_geometry",
]
