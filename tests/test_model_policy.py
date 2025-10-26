import json
from pathlib import Path

from src.model_policy import ModelPolicy, ModelDecision


class StubModel:
    def __init__(self, name: str) -> None:
        self.name = name
        self.display_name = name


class StubLLMManager:
    def __init__(self, available):
        self.available_models = [StubModel(name) for name in available]
        self._current = None

    def get_current_model(self):
        return self._current

    def set_model_by_name(self, name: str):
        for model in self.available_models:
            if model.name == name:
                self._current = model
                return


def create_policy(tmp_path: Path, payload: dict) -> ModelPolicy:
    cfg_path = tmp_path / "policy.json"
    cfg_path.write_text(json.dumps(payload), encoding="utf-8")
    return ModelPolicy(path=cfg_path)


def test_select_model_by_rule(tmp_path):
    policy = create_policy(
        tmp_path,
        {
            "default_model": "deepseek-chat",
            "task_models": {"travel_itinerary": "deepseek-reasoner"},
            "rules": [
                {
                    "category": "travel_itinerary",
                    "features": ["transit"],
                    "model": "deepseek-reasoner",
                    "reason": "rule-match",
                }
            ],
        },
    )
    manager = StubLLMManager(["deepseek-chat", "deepseek-reasoner"])
    decision = policy.select_model("travel_itinerary", ["transit"], manager)
    assert isinstance(decision, ModelDecision)
    assert decision.applied is True
    assert decision.new_model == "deepseek-reasoner"
    assert decision.reason == "rule-match"


def test_select_model_falls_back_to_default(tmp_path):
    policy = create_policy(
        tmp_path,
        {
            "default_model": "deepseek-chat",
            "task_models": {"weather": "qwen-plus"},
        },
    )
    manager = StubLLMManager(["deepseek-chat"])
    decision = policy.select_model("weather", [], manager)
    # qwen-plus 不可用，应回退到默认模型
    assert decision.applied is True
    assert decision.new_model == "deepseek-chat"
    assert "默认模型" in decision.reason
