"""Opt-in SpecStream research provider: keyed GET request, data.sources mapping, default unchanged."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI

from landppt.services.research.specstream_provider import (
    DEFAULT_BASE_URL,
    SpecStreamAccessError,
    SpecStreamContentProvider,
    SpecStreamSearchError,
)


class _FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    async def json(self, content_type=None):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


def _session(response):
    session = MagicMock()
    session.get.return_value = response
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=None)
    return session


def _configure(monkeypatch, api_key="test-key", max_results=10, timeout=20, base_url=DEFAULT_BASE_URL):
    from landppt.core.config import ai_config

    monkeypatch.setattr(ai_config, "specstream_api_key", api_key)
    monkeypatch.setattr(ai_config, "specstream_base_url", base_url)
    monkeypatch.setattr(ai_config, "specstream_max_results", max_results)
    monkeypatch.setattr(ai_config, "specstream_timeout", timeout)


def _patched(session):
    return (
        patch("landppt.services.research.specstream_provider.aiohttp.ClientSession", return_value=session),
        patch("landppt.services.research.specstream_provider.aiohttp.ClientTimeout", return_value=SimpleNamespace()),
    )


def test_normalize_results_reads_sources_inside_data():
    payload = {
        "data": {
            "sources": [
                {"title": "A", "url": "https://a.example", "snippet": "body A", "published": "2026-01-02"},
                {"title": "Missing"},
                {"title": "B", "url": "https://b.example", "snippet": "", "highlights": ["one", "two"], "published": None},
            ]
        }
    }
    out = SpecStreamContentProvider._normalize_results(payload, max_results=10)
    assert out == [
        {"title": "A", "url": "https://a.example", "content": "body A", "published_date": "2026-01-02"},
        {"title": "B", "url": "https://b.example", "content": "one two", "published_date": ""},
    ]


def test_normalize_results_ignores_top_level_sources():
    payload = {"sources": [{"title": "A", "url": "https://a.example", "snippet": "body A"}]}
    assert SpecStreamContentProvider._normalize_results(payload, max_results=10) == []


def test_search_sends_keyed_fast_get_request(monkeypatch):
    _configure(monkeypatch, api_key="secret-key", max_results=5)
    provider = SpecStreamContentProvider()
    provider._load_user_config = AsyncMock(return_value={})
    session = _session(_FakeResponse(
        {"data": {"sources": [{"title": "A", "url": "https://a.example", "snippet": "body A"}]}}
    ))

    session_patch, timeout_patch = _patched(session)
    with session_patch, timeout_patch:
        out = asyncio.run(provider.search("hello"))

    assert out == [{"title": "A", "url": "https://a.example", "content": "body A", "published_date": ""}]
    assert session.get.call_args.args[0] == "https://api.specstream.ai/v1/web-search"
    assert session.get.call_args.kwargs["params"] == {"q": "hello", "num": "5", "speed": "fast"}
    assert session.get.call_args.kwargs["headers"]["Authorization"] == "Bearer secret-key"


def test_search_uses_base_url_from_environment(monkeypatch):
    _configure(monkeypatch, base_url="https://proxy.example/v1/")
    provider = SpecStreamContentProvider()
    provider._load_user_config = AsyncMock(return_value={})
    session = _session(_FakeResponse({"data": {"sources": []}}))

    session_patch, timeout_patch = _patched(session)
    with session_patch, timeout_patch:
        asyncio.run(provider.search("hello"))

    assert session.get.call_args.args[0] == "https://proxy.example/v1/web-search"


def test_search_without_a_key_makes_no_request(monkeypatch):
    _configure(monkeypatch, api_key=None)
    provider = SpecStreamContentProvider()
    provider._load_user_config = AsyncMock(return_value={})
    session = _session(_FakeResponse({"data": {"sources": []}}))

    session_patch, timeout_patch = _patched(session)
    with session_patch, timeout_patch, pytest.raises(SpecStreamAccessError):
        asyncio.run(provider.search("hello"))
    session.get.assert_not_called()


@pytest.mark.parametrize("status", [401, 402])
def test_access_errors_surface_the_error_message(monkeypatch, status):
    _configure(monkeypatch)
    provider = SpecStreamContentProvider()
    provider._load_user_config = AsyncMock(return_value={})
    body = {"error": {"code": "denied", "message": "Out of credit", "details": {}}}
    session = _session(_FakeResponse(body, status))

    session_patch, timeout_patch = _patched(session)
    with session_patch, timeout_patch, pytest.raises(SpecStreamAccessError) as caught:
        asyncio.run(provider.search("hello"))

    assert f"HTTP {status}" in str(caught.value)
    assert "Out of credit" in str(caught.value)
    assert "test-key" not in str(caught.value)


def test_busy_error_is_a_search_error(monkeypatch):
    _configure(monkeypatch)
    provider = SpecStreamContentProvider()
    provider._load_user_config = AsyncMock(return_value={})
    session = _session(_FakeResponse({"error": {"code": "busy", "message": "Too many requests"}}, 429))

    session_patch, timeout_patch = _patched(session)
    with session_patch, timeout_patch, pytest.raises(SpecStreamSearchError) as caught:
        asyncio.run(provider.search("hello"))

    assert not isinstance(caught.value, SpecStreamAccessError)
    assert "HTTP 429: Too many requests" in str(caught.value)


def test_settings_precedence_saved_then_environment(monkeypatch):
    _configure(monkeypatch, api_key="env-key", max_results=4, timeout=12)
    provider = SpecStreamContentProvider(user_id=1)

    assert provider._settings({}) == {
        "api_key": "env-key", "base_url": DEFAULT_BASE_URL, "max_results": 4, "timeout": 12,
    }
    # Saved values win; a masked key falls back to the environment key; num is capped at 20.
    assert provider._settings(
        {"specstream_api_key": "********", "specstream_max_results": 50, "specstream_timeout": 30}
    ) == {"api_key": "env-key", "base_url": DEFAULT_BASE_URL, "max_results": 20, "timeout": 30}
    assert provider._settings({"specstream_api_key": "saved-key"})["api_key"] == "saved-key"


def test_schema_defaults_follow_the_environment():
    from landppt.core.config import ai_config
    from landppt.services.db_config_service import DatabaseConfigService

    schema = DatabaseConfigService().config_schema
    assert schema["specstream_max_results"]["default"] == str(ai_config.specstream_max_results)
    assert schema["specstream_timeout"]["default"] == str(ai_config.specstream_timeout)
    assert "specstream_base_url" not in schema


def test_enhanced_research_needs_a_key_for_specstream(monkeypatch):
    from landppt.core.config import ai_config
    from landppt.services.research.enhanced_research_service import EnhancedResearchService

    monkeypatch.setattr(ai_config, "tavily_api_key", None)
    monkeypatch.setattr(EnhancedResearchService, "ai_provider", property(lambda self: object()))
    service = EnhancedResearchService()
    monkeypatch.setattr(service.deep_research_service, "is_tavily_available", lambda: False)
    monkeypatch.setattr(service.deepseek_provider, "is_available", lambda: False)
    monkeypatch.setattr(service.searxng_provider, "is_available", lambda: False)
    monkeypatch.setattr(service.deep_research_service, "_get_research_provider_sync", lambda: "specstream")

    monkeypatch.setattr(service.specstream_provider, "is_available", lambda: False)
    assert service.is_available() is False
    assert service.get_available_providers() == []

    monkeypatch.setattr(service.specstream_provider, "is_available", lambda: True)
    assert service.is_available() is True
    assert service.get_available_providers() == ["specstream"]


def test_default_provider_is_unchanged():
    from landppt.core.config import AIConfig

    assert AIConfig.model_fields["research_provider"].default == "tavily"


def _report():
    return SimpleNamespace(
        topic="t", language="zh", executive_summary="s", key_findings=["k"], recommendations=["r"],
        total_duration=1.0, sources=["https://a.example"], steps=[object(), object()],
    )


@pytest.mark.asyncio
async def test_research_page_endpoints_honor_specstream(monkeypatch):
    from landppt.api import landppt_api
    from landppt.auth.request_context import current_user_id
    from landppt.services import db_config_service

    enhanced = MagicMock()
    enhanced.get_ai_provider_async = AsyncMock(return_value=object())
    enhanced.specstream_provider.get_status = AsyncMock(return_value={"max_results": 7, "has_api_key": True})
    enhanced.conduct_enhanced_research = AsyncMock(return_value=_report())
    settings = MagicMock()
    settings.get_config_value = AsyncMock(side_effect=lambda key, user_id: "specstream" if user_id == 42 else "tavily")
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

    status = status_response.json()
    assert status["available"] is True
    assert status["status"] == {"research_provider": "specstream", "max_results": 7}
    assert status["specstream_configured"] is True

    assert run_response.status_code == 200
    enhanced.conduct_enhanced_research.assert_awaited_once_with("t", "zh", research_provider="specstream")
    assert run_response.json()["report"]["sources_count"] == 1


@pytest.mark.asyncio
async def test_research_page_is_unavailable_without_a_specstream_key(monkeypatch):
    from landppt.api import landppt_api

    enhanced = MagicMock()
    enhanced.get_ai_provider_async = AsyncMock(return_value=object())
    enhanced.specstream_provider.get_status = AsyncMock(return_value={"max_results": 10, "has_api_key": False})
    legacy = MagicMock()
    legacy._get_research_provider_async = AsyncMock(return_value="specstream")
    monkeypatch.setattr(landppt_api, "get_research_service", lambda user_id=None: legacy)
    monkeypatch.setattr(landppt_api, "get_enhanced_research_service", lambda user_id=None: enhanced)

    app = FastAPI()
    app.include_router(landppt_api.router, prefix="/api")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        status = (await client.get("/api/research/status")).json()
        run_response = await client.post("/api/research/conduct", params={"topic": "t"})

    assert status["available"] is False
    assert status["specstream_configured"] is False
    assert run_response.status_code == 503
    enhanced.conduct_enhanced_research.assert_not_called()
    legacy.conduct_deep_research.assert_not_called()


@pytest.mark.asyncio
async def test_specstream_research_keeps_results_from_successful_searches(monkeypatch):
    from landppt.core.config import ai_config
    from landppt.services.research.enhanced_research_service import EnhancedResearchService

    monkeypatch.setattr(ai_config, "research_enable_content_extraction", False)
    service = EnhancedResearchService()
    service._generate_research_plan = AsyncMock(return_value=[
        {"query": "one", "description": "example"},
        {"query": "two", "description": "example"},
    ])
    service.specstream_provider.search = AsyncMock(side_effect=[
        TimeoutError(), [{"url": "https://a.example", "title": "source", "content": "snippet"}],
    ])
    service._collect_llm_response = AsyncMock(return_value="research summary")

    report = await service.conduct_enhanced_research("t", research_provider="specstream")

    assert report.sources == ["https://a.example"]
    assert report.provider_stats["specstream"] == 1


@pytest.mark.asyncio
async def test_specstream_research_stops_after_access_denial(monkeypatch):
    from landppt.services.research.enhanced_research_service import EnhancedResearchService

    _configure(monkeypatch)
    service = EnhancedResearchService()
    service.get_ai_provider_async = AsyncMock(return_value=object())
    service._generate_research_plan = AsyncMock(return_value=[
        {"query": "first", "description": "example"},
        {"query": "second", "description": "example"},
    ])
    service.specstream_provider._load_user_config = AsyncMock(return_value={})
    service._collect_llm_response = AsyncMock()
    session = _session(_FakeResponse({"error": {"code": "unauthorized", "message": "Invalid API key"}}, 401))
    monkeypatch.setattr("landppt.services.research.specstream_provider.aiohttp.ClientSession", lambda **_: session)

    with pytest.raises(SpecStreamAccessError, match="HTTP 401"):
        await service.conduct_enhanced_research("topic", research_provider="specstream")

    session.get.assert_called_once()
    service._collect_llm_response.assert_not_awaited()


@pytest.mark.asyncio
async def test_research_page_reports_when_every_specstream_search_fails(monkeypatch):
    from landppt.api import landppt_api
    from landppt.services.research.enhanced_research_service import EnhancedResearchService

    service = EnhancedResearchService()
    service.get_ai_provider_async = AsyncMock(return_value=object())
    service.specstream_provider.get_status = AsyncMock(return_value={"has_api_key": True})
    service._generate_research_plan = AsyncMock(return_value=[{"query": "example", "description": "example"}])
    service.specstream_provider.search = AsyncMock(side_effect=TimeoutError())
    service._collect_llm_response = AsyncMock()
    legacy = MagicMock()
    legacy._get_research_provider_async = AsyncMock(return_value="specstream")
    monkeypatch.setattr(landppt_api, "get_research_service", lambda user_id=None: legacy)
    monkeypatch.setattr(landppt_api, "get_enhanced_research_service", lambda user_id=None: service)
    monkeypatch.setattr(landppt_api, "get_enhanced_report_generator", MagicMock())

    app = FastAPI()
    app.include_router(landppt_api.router, prefix="/api")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/research/conduct", params={"topic": "t"})

    assert response.status_code == 502
    assert "SpecStream 搜索失败" in response.json()["detail"]
    legacy.conduct_deep_research.assert_not_called()
