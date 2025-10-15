from src.langgraph_app import LangGraphApp


def test_convert_geo_to_text_args_without_city():
    app = object.__new__(LangGraphApp)
    result = LangGraphApp._convert_geo_to_text_args(app, {"address": "河南日报报业大厦"})
    assert result == {"keywords": "河南日报报业大厦", "citylimit": False}


def test_convert_geo_to_text_args_with_city():
    app = object.__new__(LangGraphApp)
    result = LangGraphApp._convert_geo_to_text_args(app, {"address": "郑州东站", "city": "郑州"})
    assert result["keywords"] == "郑州东站"
    assert result["city"] == "郑州"
    assert result["citylimit"] is True
