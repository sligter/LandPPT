"""Use local fixtures for Context.dev configuration, search and research reports."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from landppt.core.config import ai_config
from landppt.services import db_config_service
from landppt.services.research import contextdev_provider
from landppt.services.research.contextdev_provider import ContextDevContentProvider, ContextDevSearchError
from landppt.services.research.enhanced_research_service import EnhancedResearchService
from landppt.services.research_config import redact_inherited_research_keys


@pytest.fixture
def config(monkeypatch):
    settings = MagicMock()
    settings.get_all_config = AsyncMock(return_value={"context_dev_api_key": "test-key"})
    settings.get_all_config_sync.return_value = settings.get_all_config.return_value
    settings.get_config_value = AsyncMock(return_value="contextdev")
    settings.get_config_value_sync.return_value = "contextdev"
    monkeypatch.setattr(db_config_service, "get_db_config_service", lambda: settings)
    monkeypatch.setattr(ai_config, "context_dev_api_key", None)
    monkeypatch.setattr(ai_config, "context_dev_domains", "")
    return settings


@pytest.fixture
def session(monkeypatch):
    client = MagicMock()
    client.__aenter__.return_value = client
    response = client.post.return_value.__aenter__.return_value
    response.status = 200
    response.json = AsyncMock(return_value={"results": []})
    monkeypatch.setattr(contextdev_provider, "shared_http_session", lambda **kwargs: client)
    return client


@pytest.mark.asyncio
async def test_contextdev_scoped_search_and_report(config, session, monkeypatch):
    monkeypatch.setattr(ai_config, "context_dev_domains", " Example.org, example.com ")
    monkeypatch.setattr(ai_config, "context_dev_api_key", "env-key")
    monkeypatch.setattr(ai_config, "research_enable_content_extraction", True)
    session.post.return_value.__aenter__.return_value.json.return_value = {"results": [
        None, {"url": "https://[bad"}, {"url": "javascript:void(0)"},
        {"url": "https://notexample.org"}, {"url": "https://example.org.evil.test"},
        {"url": "https://evil.test\\@example.org"}, {"url": "https://user@example.com"},
        {"url": "https://example.org", "title": "test-key"},
        {"url": "https://docs.example.org/news", "title": "Notes", "description": "First release"},
        {"url": "https://example.com", "title": None, "description": None},
    ]}
    service = EnhancedResearchService(user_id=42)
    service._generate_research_plan = AsyncMock(return_value=[{"query": "news", "description": "sources"}])
    service._collect_llm_response = AsyncMock(return_value="summary")
    service.content_extractor.extract_multiple = AsyncMock()
    events = []
    report = await service.conduct_enhanced_research("topic", event_callback=events.append)
    session.post.assert_called_once_with(
        "https://api.context.dev/v1/search", headers={"Authorization": "Bearer test-key"},
        json={"query": "news", "limit": 10, "index": {"id": "web", "includeDomains": ["example.org", "example.com"]}},
        allow_redirects=False,
    )
    config.get_all_config.assert_any_await(user_id=42)
    service.content_extractor.extract_multiple.assert_not_awaited()
    assert report.sources == ["https://docs.example.org/news", "https://example.com"]
    assert report.provider_stats["contextdev"] == 1
    assert report.content_analysis["content_stats"]["contextdev_results"] == 2
    assert "First release" in service._collect_llm_response.await_args_list[0].kwargs["prompt"]
    assert any(e.get("contextdev_results") for e in events)
    assert "test-key" not in repr(events)


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 302, 401, 429, 503])
async def test_contextdev_stops_on_failure_and_hides_body(config, session, status, caplog):
    response = session.post.return_value.__aenter__.return_value
    response.status = status
    response.json.return_value = {"error": "test-key"}
    service = EnhancedResearchService()
    service._generate_research_plan = AsyncMock(return_value=[
        {"query": "first", "description": "one"}, {"query": "second", "description": "two"},
    ])
    with pytest.raises(ContextDevSearchError) as error:
        await service.conduct_enhanced_research("topic", research_provider="contextdev")
    assert "test-key" not in str(error.value) + caplog.text
    session.post.assert_called_once()


@pytest.mark.asyncio
async def test_contextdev_stops_after_failed_step_but_keeps_completed_work(config):
    service = EnhancedResearchService()
    service._generate_research_plan = AsyncMock(return_value=[
        {"query": word, "description": "example"} for word in ("first", "second", "third")
    ])
    service.contextdev_provider.search = AsyncMock(side_effect=[
        [{"title": "Notes", "url": "https://example.org", "content": "Summary"}],
        ContextDevSearchError("HTTP 429"),
    ])
    service._collect_llm_response = AsyncMock(return_value="summary")
    report = await service.conduct_enhanced_research("topic", research_provider="contextdev")
    assert service.contextdev_provider.search.await_count == 2
    assert report.sources == ["https://example.org"]
    assert report.provider_stats["contextdev"] == 1


@pytest.mark.asyncio
async def test_contextdev_local_checks_and_env_fallback(config, session, monkeypatch):
    provider = ContextDevContentProvider()
    config.get_all_config.return_value["context_dev_api_key"] = "********"
    assert not provider.is_available()
    browser = await redact_inherited_research_keys(
        config.get_all_config.return_value, SimpleNamespace(id=1, is_admin=True), config
    )
    assert not browser["context_dev_api_key_configured"]
    with pytest.raises(ContextDevSearchError):
        await provider.search("query")
    monkeypatch.setattr(ai_config, "context_dev_api_key", "env-key")
    assert provider.is_available()
    assert await provider.get_status() == {"has_api_key": True, "max_results": 10}
    for query, hosts in [("", ""), ("x" * 501, ""), ("q", "https://example.org"), ("q", "example.org,")]:
        monkeypatch.setattr(ai_config, "context_dev_domains", hosts)
        with pytest.raises(ContextDevSearchError):
            await provider.search(query)
    session.post.assert_not_called()
    monkeypatch.setattr(ai_config, "context_dev_domains", "")
    assert await provider.search("query") == []
    assert session.post.call_args.kwargs["headers"]["Authorization"] == "Bearer env-key"
    assert session.post.call_args.kwargs["json"]["index"] == {"id": "web"}


@pytest.mark.asyncio
@pytest.mark.parametrize("admin,override", [(True, False), (False, True), (False, False)])
async def test_contextdev_browser_never_receives_key(config, admin, override):
    user = SimpleNamespace(id=42, is_admin=admin)
    config.is_user_override = AsyncMock(return_value=override)
    result = await redact_inherited_research_keys({"context_dev_api_key": "test-key"}, user, config)
    assert result["context_dev_api_key_configured"]
    assert "test-key" not in repr(result)


@pytest.mark.asyncio
async def test_contextdev_config_preserves_blank_keys_and_redacts_database_errors(monkeypatch, caplog):
    from landppt.database import database

    client = MagicMock()
    session = client.return_value.__aenter__.return_value
    session.execute = AsyncMock(side_effect=RuntimeError("test-only-key"))
    session.commit = AsyncMock()
    monkeypatch.setattr(database, "AsyncSessionLocal", client)
    service = db_config_service.DatabaseConfigService()
    assert await service.update_config({"context_dev_api_key": ""}, user_id=42)
    session.execute.assert_not_awaited()
    session.commit.side_effect = RuntimeError("test-only-key")
    assert not await service.update_config({"context_dev_api_key": "test-only-key"}, user_id=42)
    session.execute.assert_awaited_once()
    assert "test-only-key" not in caplog.text


@pytest.mark.asyncio
async def test_contextdev_standalone_status_and_run_respect_user(config, session, monkeypatch):
    from landppt.api import landppt_api
    from landppt.auth.request_context import current_user_id

    enhanced = EnhancedResearchService(user_id=42)
    enhanced.get_ai_provider_async = AsyncMock(return_value=object())
    enhanced.conduct_enhanced_research = AsyncMock(return_value=SimpleNamespace(
        topic="t", language="zh", executive_summary="summary", key_findings=[], recommendations=[],
        total_duration=1.0, sources=[], steps=[],
    ))
    get_service = MagicMock(return_value=enhanced)
    monkeypatch.setattr(landppt_api, "get_enhanced_research_service", get_service)
    monkeypatch.setattr(landppt_api, "get_enhanced_report_generator", lambda: None)
    app = FastAPI()
    app.include_router(landppt_api.router, prefix="/api")
    token = current_user_id.set(42)
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            status = await client.get("/api/research/status")
            assert status.json()["available"] and status.json()["contextdev_configured"]
            assert "test-key" not in status.text
            assert (await client.post("/api/research/conduct?topic=t")).status_code == 200
            enhanced.conduct_enhanced_research.assert_awaited_once_with("t", "zh", research_provider="contextdev")
            get_service.assert_called_with(42)
            enhanced.conduct_enhanced_research.side_effect = ContextDevSearchError("search failed")
            failure = await client.post("/api/research/conduct?topic=t&language=en")
            assert failure.status_code == 502
            assert "Context.dev search failed" in failure.json()["detail"]
            config.get_all_config.return_value.clear()
            assert not (await client.get("/api/research/status")).json()["available"]
            assert (await client.post("/api/research/conduct?topic=t")).status_code == 503
    finally:
        current_user_id.reset(token)
    session.post.assert_not_called()
