import json
import time
from pathlib import Path

from src.rules_registry import RulesRegistry


def test_rules_registry_loads_lists(tmp_path):
    cfg = tmp_path / "rules.json"
    payload = {
        "transit_triggers": ["A", "B"],
        "poi_suffixes": ["X"],
        "hotel_features": ["pool"],
        "city_suffixes": ["市"],
    }
    cfg.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    registry = RulesRegistry(cfg, auto_reload=False)
    assert registry.transit_triggers() == ("A", "B")
    assert registry.poi_suffixes() == ("X",)
    assert registry.hotel_features() == ("pool",)
    assert registry.city_suffixes() == ("市",)


def test_rules_registry_auto_reload(tmp_path):
    cfg = tmp_path / "rules.json"
    cfg.write_text(json.dumps({"transit_triggers": ["old"]}, ensure_ascii=False), encoding="utf-8")

    registry = RulesRegistry(cfg, auto_reload=True, refresh_interval=0.0)
    assert registry.transit_triggers() == ("old",)

    time.sleep(0.01)
    cfg.write_text(json.dumps({"transit_triggers": ["new"]}, ensure_ascii=False), encoding="utf-8")
    assert registry.transit_triggers() == ("new",)
