"""Opt-in Automatio research provider: web search with an API key, default unchanged."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from landppt.services.research import automatio_provider
from landppt.services.research.automatio_provider import (
    SEARCH_URL,
    AutomatioAccessError,
    AutomatioContentProvider,
    AutomatioSearchError,
)


class _FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    async def json(self, content_type=None):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


def _session(search_response):
    session = MagicMock()
    session.post.return_value = search_response
    return session


def _patch_session(monkeypatch, session):
    @asynccontextmanager
    async def fake_shared_http_session(timeout=None, headers=None):
        yield session

    monkeypatch.setattr(automatio_provider, "shared_http_session", fake_shared_http_session)


def _provider(monkeypatch, api_key="test-key", max_results=10):
    from landppt.core.config import ai_config

    monkeypatch.setattr(ai_config, "automatio_api_key", api_key)
    monkeypatch.setattr(ai_config, "automatio_max_results", max_results)
    monkeypatch.setattr(ai_config, "automatio_timeout", 60)
    provider = AutomatioContentProvider()
    provider._load_user_config = AsyncMock(return_value={})
    return provider


_RESULTS = {
    "success": True,
    "data": {
        "results": [
            {"title": "A", "url": "https://a.example/page", "description": "body A", "content": ""},
            {"title": "Missing link"},
            {"title": "B", "url": "https://b.example/page", "description": None},
        ]
    },
}


def test_search_sends_the_query_and_language_with_a_bearer_key_and_maps_the_rows(monkeypatch):
    provider = _provider(monkeypatch)
    session = _session(_FakeResponse(_RESULTS))
    _patch_session(monkeypatch, session)

    out = asyncio.run(provider.search("hello", "en"))

    assert session.post.call_args.args[0] == SEARCH_URL
    assert session.post.call_args.kwargs["json"] == {"query": "hello", "language": "en"}
    assert session.post.call_args.kwargs["headers"]["Authorization"] == "Bearer test-key"
    assert out == [
        {"title": "A", "url": "https://a.example/page", "content": "body A"},
        {"title": "B", "url": "https://b.example/page", "content": ""},
    ]


@pytest.mark.parametrize("language", [None, "zh", "zh-CN"])
def test_search_sends_only_the_query_without_a_usable_language_and_caps_the_results(monkeypatch, language):
    provider = _provider(monkeypatch, max_results=1)
    session = _session(_FakeResponse(_RESULTS))
    _patch_session(monkeypatch, session)

    assert len(asyncio.run(provider.search("hello", language))) == 1
    assert session.post.call_args.kwargs["json"] == {"query": "hello"}


def test_zero_results_is_an_empty_list(monkeypatch):
    provider = _provider(monkeypatch)
    _patch_session(monkeypatch, _session(_FakeResponse({"success": True, "data": {"results": []}})))

    assert asyncio.run(provider.search("hello")) == []


@pytest.mark.parametrize("response, message", [
    (_FakeResponse({"error": "Rate limit exceeded"}, 429), "HTTP 429: Rate limit exceeded"),
    (_FakeResponse(ValueError("bad json"), 502), "HTTP 502"),
    (_FakeResponse(ValueError("bad json")), "unreadable response"),
    (_FakeResponse({"success": True}), "unreadable response"),
    (_FakeResponse({"success": False, "data": {"results": []}}), "search failed"),
])
def test_failed_or_unreadable_answers_are_search_failures(monkeypatch, response, message):
    provider = _provider(monkeypatch)
    _patch_session(monkeypatch, _session(response))

    with pytest.raises(AutomatioSearchError, match=message):
        asyncio.run(provider.search("hello"))


def test_invalid_key_raises_access_error(monkeypatch):
    provider = _provider(monkeypatch)
    _patch_session(monkeypatch, _session(_FakeResponse({"error": "Invalid API key."}, 401)))

    with pytest.raises(AutomatioAccessError, match="HTTP 401"):
        asyncio.run(provider.search("hello"))


def test_search_without_a_key_raises_access_error_before_any_request(monkeypatch):
    provider = _provider(monkeypatch, api_key=None)
    session = _session(_FakeResponse(_RESULTS))
    _patch_session(monkeypatch, session)

    with pytest.raises(AutomatioAccessError):
        asyncio.run(provider.search("hello"))
    session.post.assert_not_called()


def test_settings_precedence_saved_then_environment(monkeypatch):
    from landppt.core.config import ai_config

    monkeypatch.setattr(ai_config, "automatio_api_key", "env-key")
    monkeypatch.setattr(ai_config, "automatio_max_results", 4)
    monkeypatch.setattr(ai_config, "automatio_timeout", 12)
    provider = AutomatioContentProvider(user_id=1)

    nothing_saved = provider._settings(
        {"automatio_api_key": None, "automatio_max_results": None, "automatio_timeout": None}
    )
    assert (nothing_saved["api_key"], nothing_saved["max_results"], nothing_saved["timeout"]) == ("env-key", 4, 12)
    # Saved values win; a masked key falls back to the environment key; one search returns at most 10.
    saved = provider._settings({"automatio_api_key": "********", "automatio_max_results": 25, "automatio_timeout": 30})
    assert (saved["api_key"], saved["max_results"], saved["timeout"]) == ("env-key", 10, 30)


def test_schema_defaults_follow_the_environment():
    from landppt.core.config import ai_config
    from landppt.services.db_config_service import DatabaseConfigService

    schema = DatabaseConfigService().config_schema
    assert schema["automatio_max_results"]["default"] == str(ai_config.automatio_max_results)
    assert schema["automatio_timeout"]["default"] == str(ai_config.automatio_timeout)


def test_enhanced_research_automatio_needs_a_key(monkeypatch):
    from landppt.services.research.enhanced_research_service import (
        EnhancedResearchService,
    )

    monkeypatch.setattr(EnhancedResearchService, "ai_provider", property(lambda self: object()))
    service = EnhancedResearchService()
    monkeypatch.setattr(service.deep_research_service, "is_tavily_available", lambda: False)
    monkeypatch.setattr(service.deepseek_provider, "is_available", lambda: False)
    monkeypatch.setattr(service.searxng_provider, "is_available", lambda: False)
    monkeypatch.setattr(service.deep_research_service, "_get_research_provider_sync", lambda: "automatio")
    monkeypatch.setattr(service.automatio_provider, "is_available", lambda: False)
    assert service.is_available() is False

    monkeypatch.setattr(service.automatio_provider, "is_available", lambda: True)
    assert service.is_available() is True
    assert service.get_available_providers() == ["automatio"]


def _report():
    return SimpleNamespace(
        topic="t", language="zh", executive_summary="s", key_findings=["k"], recommendations=["r"],
        total_duration=1.0, sources=["https://a.example"], steps=[object(), object()],
    )


@pytest.mark.asyncio
async def test_research_page_endpoints_honor_the_current_users_automatio_choice(monkeypatch):
    from landppt.api import landppt_api
    from landppt.auth.request_context import current_user_id
    from landppt.services import db_config_service

    enhanced = MagicMock()
    enhanced.get_ai_provider_async = AsyncMock(return_value=object())
    enhanced.automatio_provider.get_status = AsyncMock(return_value={"max_results": 7, "has_api_key": True})
    enhanced.conduct_enhanced_research = AsyncMock(return_value=_report())
    settings = MagicMock()
    settings.get_config_value = AsyncMock(side_effect=lambda key, user_id: "automatio" if user_id == 42 else "tavily")
    get_enhanced_service = MagicMock(return_value=enhanced)
    generator = MagicMock()
    generator.save_report_to_file.return_value = "research_reports/t.md"
    monkeypatch.setattr(db_config_service, "get_db_config_service", lambda: settings)
    monkeypatch.setattr(landppt_api, "get_enhanced_research_service", get_enhanced_service)
    monkeypatch.setattr(landppt_api, "get_enhanced_report_generator", lambda: generator)

    app = FastAPI()
    app.include_router(landppt_api.router, prefix="/api")
    token = current_user_id.set(42)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            status_response = await client.get("/api/research/status")
            run_response = await client.post("/api/research/conduct", params={"topic": "t"})
    finally:
        current_user_id.reset(token)

    assert status_response.status_code == 200
    status = status_response.json()
    assert status["available"] is True
    assert status["status"] == {"research_provider": "automatio", "max_results": 7}
    assert status["automatio_configured"] is True

    assert run_response.status_code == 200
    enhanced.conduct_enhanced_research.assert_awaited_once_with("t", "zh", research_provider="automatio")
    assert run_response.json()["report_path"] == "research_reports/t.md"


@pytest.mark.asyncio
async def test_research_page_fails_when_every_automatio_search_fails(monkeypatch):
    from landppt.api import landppt_api
    from landppt.services.research.enhanced_research_service import (
        EnhancedResearchService,
    )

    service = EnhancedResearchService()
    service.get_ai_provider_async = AsyncMock(return_value=object())
    service._generate_research_plan = AsyncMock(return_value=[{"query": "example", "description": "example"}])
    service.automatio_provider.get_status = AsyncMock(return_value={"has_api_key": True, "max_results": 10})
    service.automatio_provider.search = AsyncMock(side_effect=TimeoutError())
    service._collect_llm_response = AsyncMock()
    legacy = MagicMock()
    legacy._get_research_provider_async = AsyncMock(return_value="automatio")
    report_generator = MagicMock()
    monkeypatch.setattr(landppt_api, "get_research_service", lambda user_id=None: legacy)
    monkeypatch.setattr(landppt_api, "get_enhanced_research_service", lambda user_id=None: service)
    monkeypatch.setattr(landppt_api, "get_enhanced_report_generator", report_generator)

    app = FastAPI()
    app.include_router(landppt_api.router, prefix="/api")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/research/conduct", params={"topic": "t"})

    assert response.status_code == 502
    assert "Automatio 搜索失败" in response.json()["detail"]
    service._collect_llm_response.assert_not_awaited()
    legacy.conduct_deep_research.assert_not_called()
    report_generator.assert_not_called()


@pytest.mark.asyncio
async def test_automatio_research_keeps_results_from_successful_searches(monkeypatch):
    from landppt.core.config import ai_config
    from landppt.services.research.enhanced_research_service import (
        EnhancedResearchService,
    )

    monkeypatch.setattr(ai_config, "research_enable_content_extraction", False)
    service = EnhancedResearchService()
    service._generate_research_plan = AsyncMock(return_value=[
        {"query": "one", "description": "example"},
        {"query": "two", "description": "example"},
    ])
    service.automatio_provider.search = AsyncMock(side_effect=[
        TimeoutError(), [{"url": "https://a.example", "title": "source", "content": "snippet"}],
    ])
    service._collect_llm_response = AsyncMock(return_value="research summary")

    report = await service.conduct_enhanced_research("t", research_provider="automatio")

    assert report.sources == ["https://a.example"]
    assert report.provider_stats["automatio"] == 1


@pytest.mark.asyncio
async def test_automatio_research_stops_after_access_denial(monkeypatch):
    from landppt.services.research.enhanced_research_service import (
        EnhancedResearchService,
    )

    service = EnhancedResearchService()
    service.get_ai_provider_async = AsyncMock(return_value=object())
    service._generate_research_plan = AsyncMock(return_value=[
        {"query": "first", "description": "example"},
        {"query": "second", "description": "example"},
    ])
    service.automatio_provider._load_user_config = AsyncMock(return_value={"automatio_api_key": "test-key"})
    service._collect_llm_response = AsyncMock()
    session = _session(_FakeResponse({"error": "Invalid API key."}, 401))
    _patch_session(monkeypatch, session)

    with pytest.raises(AutomatioAccessError, match="HTTP 401"):
        await service.conduct_enhanced_research("topic", research_provider="automatio")

    session.post.assert_called_once()
    service._collect_llm_response.assert_not_awaited()


@pytest.mark.asyncio
async def test_enhanced_provider_endpoint_exposes_automatio(monkeypatch):
    from landppt.api import landppt_api

    service = MagicMock()
    service.get_available_providers.return_value = ["automatio"]
    service.is_available.return_value = True
    monkeypatch.setattr(landppt_api, "get_enhanced_research_service", lambda: service)

    app = FastAPI()
    app.include_router(landppt_api.router, prefix="/api")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/research/enhanced/providers")

    assert response.status_code == 200
    payload = response.json()
    assert payload["providers"]["automatio"] is True
    assert payload["enhanced_service_available"] is True


def test_admin_system_defaults_include_automatio_fields():
    from pathlib import Path

    script = Path("src/landppt/web/templates/components/admin/community/script_1.html").read_text(encoding="utf-8")
    definitions = script.split("const systemDefaultFieldDefinitions = [", 1)[1].split("\n        ];", 1)[0]

    for key in ("automatio_api_key", "automatio_max_results", "automatio_timeout"):
        assert f"key: '{key}'" in definitions
        assert f"id: 'system_{key}'" in definitions
