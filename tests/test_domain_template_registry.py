from __future__ import annotations

from typing import Dict

from src.domain_template_registry import DomainTemplateRegistry


def test_tool_type_mapping_contains_transit() -> None:
    registry = DomainTemplateRegistry(auto_reload=False)
    mapping = registry.tool_type_mapping()
    assert mapping.get("amap__maps_direction_transit_integrated") == "transit"
    assert mapping.get("12306__get-tickets") == "tickets"


def test_geo_render_creates_origin_and_destination_plan() -> None:
    registry = DomainTemplateRegistry(auto_reload=False)
    analysis: Dict[str, Dict[str, str]] = {
        "slots": {
            "origin_address": "河南日报报业大厦",
            "origin_city": "郑州市",
            "destination_address": "郑州东站",
            "destination_city": "郑州市",
        }
    }
    session_ctx = {"geo_cache": {}}

    rendered = registry.render("geo", analysis, session_ctx)
    tools = [item["tool"] for block in rendered for item in block.items]
    assert "amap__maps_geo" in tools
    assert "amap__maps_text_search" in tools


def test_geo_render_skips_when_location_present() -> None:
    registry = DomainTemplateRegistry(auto_reload=False)
    analysis: Dict[str, Dict[str, str]] = {
        "slots": {
            "origin_address": "河南日报报业大厦",
            "origin_city": "郑州市",
        }
    }
    session_ctx = {
        "geo_cache": {
            "origin": {"location": "113.65,34.75"}
        }
    }
    rendered = registry.render("geo", analysis, session_ctx)
    tools = [item["tool"] for block in rendered for item in block.items]
    assert tools == []
