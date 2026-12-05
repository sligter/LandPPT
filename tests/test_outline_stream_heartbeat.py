"""Outline SSE keeps the connection alive while the model is silent, and a dropped
connection leaves the outline stage retryable instead of "running" forever."""
import asyncio
from types import SimpleNamespace

import pytest

from test_stream_consumer_cleanup import _disconnect_response, _FakeProjectManager, _project


def _route(monkeypatch, outline_stream):
    import landppt.web.route_modules.outline_generation_routes as routes

    manager = _FakeProjectManager(_project())

    class FakeService:
        project_manager = manager

        async def get_role_provider_async(self, _role):
            return None, {"provider": "openai"}

        def generate_outline_streaming(self, project_id, *, force_regenerate=False):
            return outline_stream()

    service = FakeService()
    interrupted = []

    async def allow_credits(*_args, **_kwargs):
        return True, 0, 100

    async def no_charge(*_args, **_kwargs):
        return None

    async def mark_interrupted(project_id, user_id):
        interrupted.append((project_id, user_id))

    monkeypatch.setattr(routes, "ppt_service", service)
    monkeypatch.setattr(routes, "get_ppt_service_for_user", lambda _user_id: service)
    monkeypatch.setattr(routes, "check_credits_for_operation", allow_credits)
    monkeypatch.setattr(routes, "consume_credits_for_operation", no_charge)
    monkeypatch.setattr(routes, "_mark_outline_stream_interrupted", mark_interrupted)
    return routes, manager, interrupted


@pytest.mark.asyncio
async def test_outline_stream_sends_heartbeat_while_model_is_silent(monkeypatch):
    async def outline_stream():
        await asyncio.sleep(0.3)  # model has not produced a token yet
        yield 'data: {"content": "x"}\n\n'
        yield 'data: {"done": true, "llm_call_count": 1}\n\n'

    routes, manager, interrupted = _route(monkeypatch, outline_stream)
    monkeypatch.setattr(routes, "OUTLINE_HEARTBEAT_SECONDS", 0.05)
    response = await routes.stream_outline_generation("project-1", False, SimpleNamespace(id=1))

    frames = [frame async for frame in response.body_iterator]

    first_content = frames.index('data: {"content": "x"}\n\n')
    assert ": heartbeat\n\n" in frames[:first_content]
    assert frames[-1].startswith('data: {"done": true')
    assert manager.stage_updates[0][1:3] == ("outline_generation", "running")
    assert interrupted == []


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["send_error", "disconnect", "cancel"])
async def test_outline_stream_disconnect_marks_run_retryable(monkeypatch, mode):
    async def outline_stream():
        yield 'data: {"content": "x"}\n\n'
        await asyncio.Event().wait()  # model stalls; client drops

    routes, _manager, interrupted = _route(monkeypatch, outline_stream)
    response = await routes.stream_outline_generation("project-1", False, SimpleNamespace(id=1))

    await _disconnect_response(response, mode, body_marker=b'"content"')

    assert interrupted == [("project-1", 1)]


@pytest.mark.asyncio
async def test_outline_stream_disconnect_after_done_keeps_completed_run(monkeypatch):
    async def outline_stream():
        yield 'data: {"done": true, "llm_call_count": 0}\n\n'
        await asyncio.Event().wait()

    routes, _manager, interrupted = _route(monkeypatch, outline_stream)
    response = await routes.stream_outline_generation("project-1", False, SimpleNamespace(id=1))

    await _disconnect_response(response, "send_error", body_marker=b'"done"')

    assert interrupted == []


@pytest.mark.asyncio
@pytest.mark.parametrize("status, expect_update", [("running", True), ("completed", False)])
async def test_mark_interrupted_only_fails_unfinished_stage(monkeypatch, status, expect_update):
    import landppt.web.route_modules.outline_support as support

    updates = []
    project = SimpleNamespace(todo_board=SimpleNamespace(stages=[SimpleNamespace(id="outline_generation", status=status)]))

    class FakeManager:
        async def get_project(self, project_id, user_id=None):
            return project

        async def update_stage_status(self, *args, **kwargs):
            updates.append((args, kwargs))
            return True

    monkeypatch.setattr(support, "DatabaseProjectManager", FakeManager)

    await support._mark_outline_stream_interrupted("project-1", 7)

    if not expect_update:
        assert updates == []
        return
    (args, kwargs), = updates
    assert args[:3] == ("project-1", "outline_generation", "failed")
    assert args[4]["retryable"] is True and args[4]["message"] == support.OUTLINE_INTERRUPTED_MESSAGE
    assert kwargs == {"user_id": 7}
