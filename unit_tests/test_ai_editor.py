import asyncio
import json

import httpx
import pytest

from app.core.config import settings
from app.services.ai_editor import (
    AIEditorInvalidResponse,
    AIEditorUnavailable,
    rewrite_with_brand,
)


PROFILE = {
    "brand_name": "Northwind",
    "industry": "Education",
    "voice_tone": "Clear and helpful",
    "products_services": ["Language classes"],
    "verified_facts": ["Online and in-person classes"],
    "contact_info": {},
    "prohibited_keywords": ["guaranteed fluency"],
}


def ai_response(body: str, **overrides):
    result = {
        "title": "A practical way to learn",
        "body": body,
        "cta": "Learn more",
        "hashtags": ["LanguageLearning"],
        "image_suggestion": "A learner reviewing notes",
        "topic": "Language learning",
        "marketing_goal": "Awareness",
        "source_inspiration": "Practice consistently",
        "missing_information": [],
        "facts_to_confirm": [],
        "warnings": [],
        **overrides,
    }
    return {"choices": [{"message": {"content": json.dumps(result)}}]}


def test_ai_editor_is_disabled_without_server_configuration(monkeypatch):
    monkeypatch.setattr(settings, "ai_content_enabled", False)
    monkeypatch.setattr(settings, "openai_api_key", "")
    with pytest.raises(AIEditorUnavailable):
        asyncio.run(rewrite_with_brand(source_text="A permitted source text.", brand_profile=PROFILE, goal="Educate"))


def test_ai_request_uses_brand_profile_and_returns_a_reviewable_new_draft(monkeypatch):
    monkeypatch.setattr(settings, "ai_content_enabled", True)
    monkeypatch.setattr(settings, "openai_api_key", "test-server-only-key")
    monkeypatch.setattr(settings, "openai_model", "test-model")
    requests = []

    async def handler(request):
        requests.append(request)
        return httpx.Response(200, json=ai_response(
            "Build a small daily habit with short lessons, useful practice, and a pace that fits your routine."
        ))

    transport = httpx.MockTransport(handler)
    result = asyncio.run(rewrite_with_brand(
        source_text="A permitted source text about learning every day.",
        brand_profile=PROFILE,
        goal="Educate",
        transport=transport,
    ))

    assert result.body.startswith("Build a small daily habit")
    assert len(requests) == 1
    assert requests[0].url == "https://api.openai.com/v1/chat/completions"
    assert requests[0].headers["Authorization"] == "Bearer test-server-only-key"
    sent = json.loads(requests[0].content)
    prompt = sent["messages"][1]["content"]
    assert "Northwind" in prompt
    assert "A permitted source text" in prompt


def test_ai_editor_rejects_near_copy_and_prohibited_claims(monkeypatch):
    monkeypatch.setattr(settings, "ai_content_enabled", True)
    monkeypatch.setattr(settings, "openai_api_key", "test-server-only-key")

    async def copied(_request):
        return httpx.Response(200, json=ai_response(
            "A careful source message explains how people can improve their language through practice every day."
        ))

    with pytest.raises(AIEditorInvalidResponse, match="too close"):
        asyncio.run(rewrite_with_brand(
            source_text="A careful source message explains how people can improve their language through practice every day.",
            brand_profile=PROFILE,
            goal="Educate",
            transport=httpx.MockTransport(copied),
        ))

    async def prohibited(_request):
        return httpx.Response(200, json=ai_response(
            "Build a small daily habit with useful practice and guaranteed fluency."
        ))

    with pytest.raises(AIEditorInvalidResponse, match="prohibited"):
        asyncio.run(rewrite_with_brand(
            source_text="A permitted source text.",
            brand_profile=PROFILE,
            goal="Educate",
            transport=httpx.MockTransport(prohibited),
        ))


def test_ai_numeric_claims_are_flagged_and_provider_errors_are_not_retried(monkeypatch):
    monkeypatch.setattr(settings, "ai_content_enabled", True)
    monkeypatch.setattr(settings, "openai_api_key", "test-server-only-key")
    calls = 0

    async def numeric(_request):
        return httpx.Response(200, json=ai_response(
            "Build a small daily habit with useful practice. Call 555-0100 for details."
        ))

    result = asyncio.run(rewrite_with_brand(
        source_text="A permitted source text.",
        brand_profile=PROFILE,
        goal="Educate",
        transport=httpx.MockTransport(numeric),
    ))
    assert result.facts_to_confirm
    assert result.warnings

    async def unavailable(_request):
        nonlocal calls
        calls += 1
        return httpx.Response(503, json={"error": "private provider detail"})

    with pytest.raises(AIEditorUnavailable, match="temporarily unavailable"):
        asyncio.run(rewrite_with_brand(
            source_text="A permitted source text.",
            brand_profile=PROFILE,
            goal="Educate",
            transport=httpx.MockTransport(unavailable),
        ))
    assert calls == 1
