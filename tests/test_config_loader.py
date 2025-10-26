import json
import time
from pathlib import Path

from src.configuration import get_config_loader


def test_config_loader_hot_reload(tmp_path):
    loader = get_config_loader()
    cfg_path = tmp_path / "sample.json"
    cfg_path.write_text(json.dumps({"value": 1}), encoding="utf-8")

    loader.register("sample", cfg_path, refresh_interval=0.01)
    assert loader.get("sample")["value"] == 1

    cfg_path.write_text(json.dumps({"value": 2}), encoding="utf-8")
    time.sleep(0.02)
    assert loader.get("sample")["value"] == 2


def test_config_loader_defaults(tmp_path):
    loader = get_config_loader()
    cfg_path = tmp_path / "missing.json"
    loader.register("sample_default", cfg_path, default={"flag": True})
    assert loader.get("sample_default") == {"flag": True}

    # ensure deep copy
    data = loader.get("sample_default")
    data["flag"] = False
    assert loader.get("sample_default")["flag"] is True
