from __future__ import annotations
from typing import Any, Dict, List, Tuple, Set

class PlanProvider:
    name: str = "base"

    def can_handle(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> Tuple[float, str]:
        """Return (score, reason). score in [0,1]."""
        return 0.0, "not-applicable"

    def requires(self) -> Set[str]:
        """Return required capability keys, e.g., {'geo','date'}"""
        return set()

    def produce_plan(self, analysis: Dict[str, Any], state: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Return list of plan items (dict). Add metadata.source='subgraph:<name>'."""
        return []
