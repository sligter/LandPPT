"""Opt-in SearchApi research provider: Google search, redirect resolution, default unchanged."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from landppt.services.research import searchapi_provider
from landppt.services.research.searchapi_provider import (
    SEARCH_URL,
    SearchApiAccessError,
    SearchApiContentProvider,
    SearchApiSearchError,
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


def _session(search_response, resolve_response=None):
    session = MagicMock()
    session.get.return_value = search_response
    session.post.return_value = resolve_response or _FakeResponse({"results": []})
    return session


def _patch_session(monkeypatch, session):
    @asynccontextmanager
    async def fake_shared_http_session(timeout=None, headers=None):
        yield session

    monkeypatch.setattr(searchapi_provider, "shared_http_session", fake_shared_http_session)


def _provider(monkeypatch, api_key="test-key", max_results=10, resolve_links=True):
    from landppt.core.config import ai_config

    monkeypatch.setattr(ai_config, "searchapi_api_key", api_key)
    monkeypatch.setattr(ai_config, "searchapi_max_results", max_results)
    monkeypatch.setattr(ai_config, "searchapi_timeout", 20)
    monkeypatch.setattr(ai_config, "searchapi_resolve_links", resolve_links)
    provider = SearchApiContentProvider()
    provider._load_user_config = AsyncMock(return_value={})
    return provider


_ORGANIC = {
    "organic_results": [
        {"title": "A", "link": "https://a.example/page", "snippet": "body A", "domain": "a.example"},
        {"title": "Missing link"},
        {
            "title": "B",
            "link": "https://www.google.com/goto?url=CAES-b",
            "link_token": "token-b",
            "snippet": "body B",
            "domain": "b.example",
        },
        {
            "title": "C",
            "link": "https://www.google.com/goto?url=CAES-c",
            "link_token": "token-c",
            "snippet": "body C",
        },
    ]
}


def test_normalize_results_maps_organic_results_and_skips_blank_links():
    out = SearchApiContentProvider._normalize_results(_ORGANIC, max_results=10)
    assert [r["title"] for r in out] == ["A", "B", "C"]
    assert out[0] == {"title": "A", "url": "https://a.example/page", "content": "body A"}
    assert out[1]["link_token"] == "token-b"
    assert SearchApiContentProvider._normalize_results(_ORGANIC, max_results=1) == [out[0]]


def test_search_sends_google_query_with_bearer_key_and_mapped_language(monkeypatch):
    provider = _provider(monkeypatch, max_results=10, resolve_links=False)
    session = _session(_FakeResponse(_ORGANIC))
    _patch_session(monkeypatch, session)

    out = asyncio.run(provider.search("hello", "zh"))

    assert session.get.call_args.args[0] == SEARCH_URL
    assert session.get.call_args.kwargs["params"] == {"engine": "google", "q": "hello", "hl": "zh-cn"}
    assert session.get.call_args.kwargs["headers"]["Authorization"] == "Bearer test-key"
    session.post.assert_not_called()
    # With resolution off the redirects stay, and the internal token never leaves the provider.
    assert [r["url"] for r in out] == [
        "https://a.example/page",
        "https://www.google.com/goto?url=CAES-b",
        "https://www.google.com/goto?url=CAES-c",
    ]
    assert all("link_token" not in r for r in out)


def test_search_omits_unknown_languages_and_never_sends_num(monkeypatch):
    provider = _provider(monkeypatch, max_results=3, resolve_links=False)
    session = _session(_FakeResponse(_ORGANIC))
    _patch_session(monkeypatch, session)

    out = asyncio.run(provider.search("hello", "xx"))

    assert session.get.call_args.kwargs["params"] == {"engine": "google", "q": "hello"}
    assert len(out) == 3


def test_search_resolves_redirects_in_one_batch_and_keeps_failed_ones(monkeypatch):
    provider = _provider(monkeypatch)
    resolve = _FakeResponse({"results": [
        {"id": "1", "link": "https://b.example/article"},
        {"id": "2", "link_token": "token-c", "error": "no destination"},
    ]})
    session = _session(_FakeResponse(_ORGANIC), resolve)
    _patch_session(monkeypatch, session)

    out = asyncio.run(provider.search("hello", "en"))

    session.post.assert_called_once()
    assert session.post.call_args.kwargs["params"] == {"engine": "google_resolve"}
    assert session.post.call_args.kwargs["json"] == {"results": [
        {"link_token": "token-b", "id": "1"},
        {"link_token": "token-c", "id": "2"},
    ]}
    assert [r["url"] for r in out] == [
        "https://a.example/page",
        "https://b.example/article",
        "https://www.google.com/goto?url=CAES-c",
    ]


def _patch_sleep(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(searchapi_provider.asyncio, "sleep", sleep)
    return sleep


def test_links_that_are_not_ready_are_sent_again(monkeypatch):
    provider = _provider(monkeypatch)
    session = _session(_FakeResponse(_ORGANIC))
    session.post.side_effect = [
        _FakeResponse({"retry_after": 7, "results": [
            {"id": "1", "link": "https://b.example/article"},
            {"id": "2", "link_token": "token-c"},
        ]}),
        _FakeResponse({"results": [{"id": "2", "link": "https://c.example/article"}]}),
    ]
    _patch_session(monkeypatch, session)
    sleep = _patch_sleep(monkeypatch)

    out = asyncio.run(provider.search("hello"))

    assert session.post.call_args.kwargs["json"] == {"results": [{"link_token": "token-c", "id": "2"}]}
    sleep.assert_awaited_once_with(7)
    assert [r["url"] for r in out[1:]] == ["https://b.example/article", "https://c.example/article"]


@pytest.mark.parametrize("retry_after, calls", [(0, 2), (600, 1)])
def test_resending_stops_without_progress_or_past_the_budget(monkeypatch, retry_after, calls):
    provider = _provider(monkeypatch)
    not_ready = _FakeResponse({"retry_after": retry_after, "results": [
        {"id": "1", "link_token": "token-b"},
        {"id": "2", "link_token": "token-c"},
    ]})
    session = _session(_FakeResponse(_ORGANIC), not_ready)
    _patch_session(monkeypatch, session)
    _patch_sleep(monkeypatch)

    out = asyncio.run(provider.search("hello"))

    assert session.post.call_count == calls
    assert out[1]["url"] == "https://www.google.com/goto?url=CAES-b"


@pytest.mark.parametrize("resolve", [_FakeResponse({"error": "boom"}, 500), _FakeResponse(ValueError("bad json"))])
def test_resolution_failure_keeps_the_redirects(monkeypatch, resolve):
    provider = _provider(monkeypatch)
    session = _session(_FakeResponse(_ORGANIC), resolve)
    _patch_session(monkeypatch, session)

    out = asyncio.run(provider.search("hello"))

    assert out[1]["url"] == "https://www.google.com/goto?url=CAES-b"


@pytest.mark.parametrize("payload", [
    {"error": "Google didn't return any results.", "search_metadata": {"status": "Success"}},
    {"search_metadata": {"status": "Success"}},
])
def test_zero_results_is_an_empty_list(monkeypatch, payload):
    provider = _provider(monkeypatch)
    session = _session(_FakeResponse(payload))
    _patch_session(monkeypatch, session)

    assert asyncio.run(provider.search("hello")) == []
    session.post.assert_not_called()


def test_other_error_on_http_200_is_a_search_failure(monkeypatch):
    provider = _provider(monkeypatch)
    _patch_session(monkeypatch, _session(_FakeResponse({"error": "Something went wrong."})))

    with pytest.raises(SearchApiSearchError, match="Something went wrong"):
        asyncio.run(provider.search("hello"))


def test_invalid_key_raises_access_error(monkeypatch):
    provider = _provider(monkeypatch)
    _patch_session(monkeypatch, _session(_FakeResponse({"error": "Invalid API key."}, 401)))

    with pytest.raises(SearchApiAccessError, match="HTTP 401"):
        asyncio.run(provider.search("hello"))


def test_search_without_a_key_raises_access_error_before_any_request(monkeypatch):
    provider = _provider(monkeypatch, api_key=None)
    session = _session(_FakeResponse(_ORGANIC))
    _patch_session(monkeypatch, session)

    with pytest.raises(SearchApiAccessError):
        asyncio.run(provider.search("hello"))
    session.get.assert_not_called()


def test_settings_precedence_saved_then_environment(monkeypatch):
    from landppt.core.config import ai_config

    monkeypatch.setattr(ai_config, "searchapi_api_key", "env-key")
    monkeypatch.setattr(ai_config, "searchapi_max_results", 4)
    monkeypatch.setattr(ai_config, "searchapi_timeout", 12)
    provider = SearchApiContentProvider(user_id=1)

    nothing_saved = provider._settings(
        {"searchapi_api_key": None, "searchapi_max_results": None, "searchapi_timeout": None}
    )
    assert (nothing_saved["api_key"], nothing_saved["max_results"], nothing_saved["timeout"]) == ("env-key", 4, 12)
    # Saved values win; a masked key falls back to the environment key; Google caps a page at 10.
    saved = provider._settings({"searchapi_api_key": "********", "searchapi_max_results": 25, "searchapi_timeout": 30})
    assert (saved["api_key"], saved["max_results"], saved["timeout"]) == ("env-key", 10, 30)


def test_schema_defaults_follow_the_environment():
    from landppt.core.config import ai_config
    from landppt.services.db_config_service import DatabaseConfigService

    schema = DatabaseConfigService().config_schema
    assert schema["searchapi_max_results"]["default"] == str(ai_config.searchapi_max_results)
    assert schema["searchapi_timeout"]["default"] == str(ai_config.searchapi_timeout)


def test_enhanced_research_searchapi_needs_a_key(monkeypatch):
    from landppt.services.research.enhanced_research_service import (
        EnhancedResearchService,
    )

    monkeypatch.setattr(EnhancedResearchService, "ai_provider", property(lambda self: object()))
    service = EnhancedResearchService()
    monkeypatch.setattr(service.deep_research_service, "is_tavily_available", lambda: False)
    monkeypatch.setattr(service.deepseek_provider, "is_available", lambda: False)
    monkeypatch.setattr(service.searxng_provider, "is_available", lambda: False)
    monkeypatch.setattr(service.deep_research_service, "_get_research_provider_sync", lambda: "searchapi")
    monkeypatch.setattr(service.searchapi_provider, "is_available", lambda: False)
    assert service.is_available() is False

    monkeypatch.setattr(service.searchapi_provider, "is_available", lambda: True)
    assert service.is_available() is True
    assert service.get_available_providers() == ["searchapi"]


def _report():
    return SimpleNamespace(
        topic="t", language="zh", executive_summary="s", key_findings=["k"], recommendations=["r"],
        total_duration=1.0, sources=["https://a.example"], steps=[object(), object()],
    )


@pytest.mark.asyncio
async def test_research_page_endpoints_honor_the_current_users_searchapi_choice(monkeypatch):
    from landppt.api import landppt_api
    from landppt.auth.request_context import current_user_id
    from landppt.services import db_config_service

    enhanced = MagicMock()
    enhanced.get_ai_provider_async = AsyncMock(return_value=object())
    enhanced.searchapi_provider.get_status = AsyncMock(return_value={"max_results": 7, "has_api_key": True})
    enhanced.conduct_enhanced_research = AsyncMock(return_value=_report())
    settings = MagicMock()
    settings.get_config_value = AsyncMock(side_effect=lambda key, user_id: "searchapi" if user_id == 42 else "tavily")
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
    assert status["status"] == {"research_provider": "searchapi", "max_results": 7}
    assert status["searchapi_configured"] is True

    assert run_response.status_code == 200
    enhanced.conduct_enhanced_research.assert_awaited_once_with("t", "zh", research_provider="searchapi")
    assert run_response.json()["report_path"] == "research_reports/t.md"


@pytest.mark.asyncio
async def test_research_page_fails_when_every_searchapi_search_fails(monkeypatch):
    from landppt.api import landppt_api
    from landppt.services.research.enhanced_research_service import (
        EnhancedResearchService,
    )

    service = EnhancedResearchService()
    service.get_ai_provider_async = AsyncMock(return_value=object())
    service._generate_research_plan = AsyncMock(return_value=[{"query": "example", "description": "example"}])
    service.searchapi_provider.get_status = AsyncMock(return_value={"has_api_key": True, "max_results": 10})
    service.searchapi_provider.search = AsyncMock(side_effect=TimeoutError())
    service._collect_llm_response = AsyncMock()
    legacy = MagicMock()
    legacy._get_research_provider_async = AsyncMock(return_value="searchapi")
    report_generator = MagicMock()
    monkeypatch.setattr(landppt_api, "get_research_service", lambda user_id=None: legacy)
    monkeypatch.setattr(landppt_api, "get_enhanced_research_service", lambda user_id=None: service)
    monkeypatch.setattr(landppt_api, "get_enhanced_report_generator", report_generator)

    app = FastAPI()
    app.include_router(landppt_api.router, prefix="/api")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/research/conduct", params={"topic": "t"})

    assert response.status_code == 502
    assert "SearchApi 搜索失败" in response.json()["detail"]
    service._collect_llm_response.assert_not_awaited()
    legacy.conduct_deep_research.assert_not_called()
    report_generator.assert_not_called()


@pytest.mark.asyncio
async def test_searchapi_research_keeps_results_from_successful_searches(monkeypatch):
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
    service.searchapi_provider.search = AsyncMock(side_effect=[
        TimeoutError(), [{"url": "https://a.example", "title": "source", "content": "snippet"}],
    ])
    service._collect_llm_response = AsyncMock(return_value="research summary")

    report = await service.conduct_enhanced_research("t", research_provider="searchapi")

    assert report.sources == ["https://a.example"]
    assert report.provider_stats["searchapi"] == 1


@pytest.mark.asyncio
async def test_searchapi_research_stops_after_access_denial(monkeypatch):
    from landppt.services.research.enhanced_research_service import (
        EnhancedResearchService,
    )

    service = EnhancedResearchService()
    service.get_ai_provider_async = AsyncMock(return_value=object())
    service._generate_research_plan = AsyncMock(return_value=[
        {"query": "first", "description": "example"},
        {"query": "second", "description": "example"},
    ])
    service.searchapi_provider._load_user_config = AsyncMock(return_value={"searchapi_api_key": "test-key"})
    service._collect_llm_response = AsyncMock()
    session = _session(_FakeResponse({"error": "Invalid API key."}, 401))
    _patch_session(monkeypatch, session)

    with pytest.raises(SearchApiAccessError, match="HTTP 401"):
        await service.conduct_enhanced_research("topic", research_provider="searchapi")

    session.get.assert_called_once()
    service._collect_llm_response.assert_not_awaited()


@pytest.mark.asyncio
async def test_enhanced_provider_endpoint_exposes_searchapi(monkeypatch):
    from landppt.api import landppt_api

    service = MagicMock()
    service.get_available_providers.return_value = ["searchapi"]
    service.is_available.return_value = True
    monkeypatch.setattr(landppt_api, "get_enhanced_research_service", lambda user_id=None: service)

    app = FastAPI()
    app.include_router(landppt_api.router, prefix="/api")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/research/enhanced/providers")

    assert response.status_code == 200
    payload = response.json()
    assert payload["providers"]["searchapi"] is True
    assert payload["enhanced_service_available"] is True


def test_admin_system_defaults_include_searchapi_fields():
    from pathlib import Path

    script = Path("src/landppt/web/templates/components/admin/community/script_1.html").read_text(encoding="utf-8")
    definitions = script.split("const systemDefaultFieldDefinitions = [", 1)[1].split("\n        ];", 1)[0]

    for key in ("searchapi_api_key", "searchapi_max_results", "searchapi_timeout"):
        assert f"key: '{key}'" in definitions
        assert f"id: 'system_{key}'" in definitions
