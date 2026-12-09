import unittest

try:  # this experiment's own test stack is not in requirements.txt; skip instead of erroring
    import fastapi  # noqa: F401
    import pytest  # noqa: F401
except ImportError:
    raise unittest.SkipTest("workflow_experiment needs pytest and fastapi, which are not installed")

import json
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from .api import create_app
from .menu_trial import ExtractedMenu, MenuTrial, _strict_response_schema
from .providers import LiveProviders


def test_menu_checkpoint_reuses_research_across_extractions_and_restart():
    calls = []
    url = "https://example.com/menu"

    def response(provider, method, endpoint, headers, operation, **kwargs):
        calls.append(operation)
        body = kwargs["json"]
        assert provider == "OpenAI" and method == "POST"
        if operation == "Find official menu":
            assert body["tools"][0]["filters"]["allowed_domains"] == ["example.com"]
            result = {"text": "Burger $12\nHouse Salad, no price shown.",
                      "annotations": [{"type": "url_citation", "url": url}]}
        else:
            assert "tools" not in body
            assert body["max_output_tokens"] == 12000
            data = json.loads(body["input"])
            assert "Burger $12" in data["evidence"]
            item = {"name": "House Salad", "price": "$12"} if data["focus"] else {"name": "Burger", "price": "$12"}
            result = {"text": json.dumps({"items": [{**item, "source_url": url, "section": None}]})}
        return {"status": "completed", "output": [{"type": "message",
                "content": [{"type": "output_text", **result}]}]}

    with TemporaryDirectory() as cache_dir, patch.object(LiveProviders, "request", side_effect=response):
        credentials = {"OPENAI_API_KEY": "test"}
        client = TestClient(create_app(credentials, cache_dir))
        base = "/menu-trials/subject"
        website = {"website": "https://www.example.com/"}
        assert client.post(base + "/extract", json={}).status_code == 409
        assert client.post(base + "/research", json=website).json()["reused"] is False
        first = client.post(base + "/extract", json={}).json()
        assert first["items"][0]["price"] == "$12"
        assert first["reused"] is False
        saved_url = base + "/menus/" + first["menu_id"]
        restarted = TestClient(create_app({}, cache_dir))
        again = restarted.post(base + "/extract", json={}).json()
        assert again["reused"] is True
        assert again["provider_requests"] == []
        assert again["menu_id"] == first["menu_id"]
        assert again["extracted_at"] == first["extracted_at"]
        saved = restarted.get(saved_url).json()
        assert saved["items"] == first["items"]
        assert saved["sources"] == [url]
        assert restarted.get(saved_url.replace("/subject/", "/different/")).status_code == 404
        assert calls == ["Find official menu", "Extract saved menu"]
        client = TestClient(create_app(credentials, cache_dir))
        assert client.post(base + "/research", json=website).json()["reused"] is True
        second = client.post(base + "/extract", json={"focus": "Salads"})
        assert second.json()["items"][0]["price"] is None
        assert second.json()["researched_at"] == first["researched_at"]
        assert second.json()["menu_id"] != first["menu_id"]
        assert calls == ["Find official menu", "Extract saved menu", "Extract saved menu"]
        assert client.post(base + "/research", json={**website, "refresh": True}).json()["reused"] is False
        assert calls[-1] == "Find official menu"
        refreshed = client.post(base + "/extract", json={}).json()
        assert refreshed["research_version"] != first["research_version"]
        assert refreshed["reused"] is False
        assert client.get(saved_url).json() == saved


def test_menu_provider_toggle_uses_same_evidence_and_refresh_keeps_other_menus():
    lunch = "https://www.example.com/lunch"
    breakfast = "https://www.example.com/breakfast"
    inputs = []
    research_inputs = []

    def response(provider, method, endpoint, headers, operation, **kwargs):
        body = kwargs["json"]
        if operation == "Find official menu":
            data = json.loads(body["input"])
            research_inputs.append(data)
            url, note = (lunch, "Burger $12") if not data["known_menu_urls"] else (breakfast, "Pancakes $10")
            part = {"type": "output_text", "text": note,
                    "annotations": [{"type": "url_citation", "url": url}]}
        else:
            assert "tools" not in body
            result = json.dumps({"items": [
                {"name": "Burger", "section": None, "price": "$12", "source_url": lunch},
            ]})
            if provider == "Gemini":
                assert endpoint.endswith("/gemini-3.8-flash:generateContent")
                assert headers == {"x-goog-api-key": "gemini-test"}
                assert body["generationConfig"]["responseMimeType"] == "application/json"
                assert body["generationConfig"]["responseJsonSchema"]["required"] == ["items"]
                inputs.append(body["contents"][0]["parts"][0]["text"])
                return {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": result}]}}]}
            inputs.append(body["input"])
            part = {"type": "output_text", "text": result}
        return {"status": "completed", "output": [{"type": "message", "content": [part]}]}

    credentials = {"OPENAI_API_KEY": "test", "GEMINI_API_KEY": "gemini-test"}
    with TemporaryDirectory() as cache_dir, patch.object(LiveProviders, "request", side_effect=response):
        client = TestClient(create_app(credentials, cache_dir))
        base = "/menu-trials/subject"
        assert client.post(base + "/research", json={"website": lunch}).json()["sources"] == [lunch]
        refreshed = client.post(base + "/research", json={"website": breakfast, "refresh": True})
        assert refreshed.json()["sources"] == [lunch, breakfast]
        openai = client.post(base + "/extract", json={"provider": "openai"}).json()
        gemini = client.post(base + "/extract", json={"provider": "gemini"}).json()
        assert openai["model"] == "gpt-5-mini"
        assert gemini["model"] == "gemini-3.8-flash"
        assert openai["items"] == gemini["items"]
        assert openai["researched_at"] == gemini["researched_at"]
        assert openai["menu_id"] != gemini["menu_id"]
        assert inputs[0] == inputs[1]
        assert "Burger $12" in inputs[0] and "Pancakes $10" in inputs[0]
        assert research_inputs[-1]["known_menu_urls"] == [lunch]
        assert len(research_inputs) == 2


def test_openai_menu_schema_requires_all_item_properties():
    schema = _strict_response_schema(ExtractedMenu.model_json_schema())
    item_schema = schema["$defs"]["MenuItem"]
    assert item_schema["required"] == list(item_schema["properties"])
    assert {"type": "null"} in item_schema["properties"]["description"]["anyOf"]


def test_background_menu_extraction_uses_openai_background_response():
    class Providers:
        credentials = {"OPENAI_API_KEY": "test", "OPENAI_DEFAULT_MODEL": "gpt-5-mini"}

        def openai_response(self, **kwargs):
            assert kwargs["operation"] == "Extract saved menu"
            assert kwargs["background"] is True
            assert kwargs["payload"]["max_output_tokens"] == 12000
            return {"status": "completed", "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": "ok"}],
            }]}

    parts = MenuTrial(Providers()).response("Extract saved menu", background=True, input="{}")
    assert parts[0]["text"] == "ok"
