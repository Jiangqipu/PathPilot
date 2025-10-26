from src.commands import CommandRegistry


def test_command_registry_parameters_loaded():
    registry = CommandRegistry()
    schema = registry.parameters_override("amap__maps_geo")
    assert isinstance(schema, dict)
    assert schema.get("type") == "object"
    assert "address" in schema.get("properties", {})
    assert "address" in schema.get("required", [])


def test_command_registry_examples_present():
    registry = CommandRegistry()
    examples = registry.examples("12306__get-tickets")
    assert isinstance(examples, list)
    assert examples, "expected ticket command examples"
    first = examples[0]
    assert "arguments" in first
    assert "date" in first["arguments"]
