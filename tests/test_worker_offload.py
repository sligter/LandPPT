"""Queue mode: heavy rendering runs on workers, with bounded per-worker concurrency."""

import asyncio
import time
from types import SimpleNamespace

import pytest

from landppt.services.background_tasks import TaskStatus
from landppt.services.project_cover_service import ProjectCoverService
from landppt.services.project_cover_source import CoverSource
from landppt.tasks import worker as worker_module
from landppt.tasks.queue import QueueMessage, RenderJob


@pytest.fixture
def quiet_worker_runtime(monkeypatch):
    async def _noop(*args, **kwargs):
        return None

    monkeypatch.setattr(worker_module, "init_db", _noop)
    monkeypatch.setattr(worker_module, "close_db", _noop)
    monkeypatch.setattr(worker_module, "close_cache_service", _noop)
    # run_forever() marks the process as a worker; undo that after the test.
    from landppt.core import process_role

    monkeypatch.setattr(process_role, "_is_worker", False)


class _FakeTaskManager:
    def __init__(self):
        self.executed = []

    async def get_task_async(self, task_id):
        return SimpleNamespace(task_id=task_id, status=TaskStatus.PENDING)

    async def execute_task(self, task_id, handler, task):
        self.executed.append(task_id)
        await handler(task)

    async def update_task_status_async(self, *args, **kwargs):
        return None


@pytest.mark.asyncio
async def test_worker_runs_tasks_in_parallel_up_to_concurrency(monkeypatch, quiet_worker_runtime):
    messages = [QueueMessage("t1", "slow"), QueueMessage("t2", "slow"), QueueMessage("t3", "slow")]

    async def fake_dequeue(queue_name=None, timeout_seconds=None):
        if messages:
            return messages.pop(0)
        await asyncio.sleep(0.01)
        return None

    running = 0
    peak = 0
    both_running = asyncio.Event()

    async def slow_handler(task):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        if running == 2:
            both_running.set()
        await both_running.wait()
        await asyncio.sleep(0.01)
        running -= 1

    worker = worker_module.Worker(concurrency=2, render_concurrency=0)
    worker.task_manager = _FakeTaskManager()
    monkeypatch.setattr(worker_module, "dequeue_task", fake_dequeue)
    monkeypatch.setattr(worker_module, "get_handler", lambda task_type: slow_handler)

    async def stop_when_drained():
        while len(worker.task_manager.executed) < 3 or running:
            await asyncio.sleep(0.01)
        worker.request_stop()

    await asyncio.wait_for(asyncio.gather(worker.run_forever(), stop_when_drained()), timeout=5)

    assert peak == 2
    assert worker.task_manager.executed == ["t1", "t2", "t3"]


@pytest.mark.asyncio
async def test_render_lane_runs_fresh_jobs_and_drops_stale_ones(monkeypatch, quiet_worker_runtime):
    jobs = [
        RenderJob("cover", {"id": "stale"}, time.time() - worker_module.RENDER_JOB_MAX_AGE_SECONDS - 1),
        RenderJob("cover", {"id": "fresh"}, time.time()),
    ]
    handled = []

    async def fake_dequeue_render(queue_name=None, timeout_seconds=None):
        if jobs:
            return jobs.pop(0)
        await asyncio.sleep(0.01)
        return None

    async def handler(payload):
        handled.append(payload["id"])

    worker = worker_module.Worker(concurrency=1, render_concurrency=1)
    worker.task_manager = _FakeTaskManager()

    async def no_tasks(queue_name=None, timeout_seconds=None):
        await asyncio.sleep(0.01)
        return None

    monkeypatch.setattr(worker_module, "dequeue_task", no_tasks)
    monkeypatch.setattr(worker_module, "dequeue_render_job", fake_dequeue_render)
    monkeypatch.setattr(worker_module, "get_render_job_handler", lambda job_type: handler)

    async def stop_when_drained():
        while jobs or not handled:
            await asyncio.sleep(0.01)
        worker.request_stop()

    await asyncio.wait_for(asyncio.gather(worker.run_forever(), stop_when_drained()), timeout=5)

    assert handled == ["fresh"]


def test_worker_concurrency_defaults_come_from_config(monkeypatch):
    from landppt.core.config import app_config

    monkeypatch.setattr(app_config, "task_worker_concurrency", 3)
    monkeypatch.setattr(app_config, "task_worker_render_concurrency", 0)

    worker = worker_module.Worker()

    assert worker.concurrency == 3
    assert worker.render_concurrency == 0


def test_render_job_handlers_are_registered():
    from landppt.tasks.registry import get_render_job_handler

    assert get_render_job_handler("project_cover_render").__name__ == "render_project_cover"


@pytest.mark.asyncio
async def test_web_process_offloads_cover_render_to_worker(tmp_path, monkeypatch):
    async def must_not_render(source, base_url):
        raise AssertionError("the web process must not run Chromium in queue mode")

    service = ProjectCoverService(tmp_path, must_not_render, offload=lambda: True)
    source = CoverSource("p1", 7, "<div>cover</div>")
    queued = []

    async def fake_enqueue(job_type, payload, queue_name=None):
        queued.append((job_type, payload))
        # Simulate the worker writing into the shared cache directory.
        service._store(service._path(source), b"webp-bytes")

    monkeypatch.setattr("landppt.tasks.queue.enqueue_render_job", fake_enqueue)

    image = await service.get_cover(source, "http://testserver/")

    assert image == b"webp-bytes"
    assert queued == [
        (
            "project_cover_render",
            {"project_id": "p1", "user_id": 7, "version": source.version, "base_url": "http://testserver/"},
        )
    ]


@pytest.mark.asyncio
async def test_worker_renders_cover_into_shared_cache(tmp_path):
    rendered = []

    async def render(source, base_url):
        rendered.append(source.project_id)
        return b"img"

    service = ProjectCoverService(tmp_path, render, offload=lambda: False)
    source = CoverSource("p1", 7, "<div>cover</div>")

    await service.render_for_worker(source, "http://testserver/")
    await service.render_for_worker(source, "http://testserver/")  # cached: no second render

    assert rendered == ["p1"]
    assert service._path(source).read_bytes() == b"img"


@pytest.mark.asyncio
async def test_sync_pdf_export_waits_for_worker_and_streams_artifact(monkeypatch):
    from landppt.web.route_modules import export_routes

    submitted = []
    polls = []

    class _Manager:
        async def submit_queued_task(self, task_type, metadata=None, queue_name=None):
            submitted.append((task_type, metadata))
            return "task-1"

        async def get_task_async(self, task_id):
            polls.append(task_id)
            if len(polls) < 2:
                return SimpleNamespace(status=TaskStatus.RUNNING, result=None, error=None)
            return SimpleNamespace(status=TaskStatus.COMPLETED, result={"artifact_id": "a1"}, error=None)

    artifact = SimpleNamespace(id="a1", filename="deck.pdf", content_type="application/pdf")

    class _Artifacts:
        async def get_artifact(self, artifact_id):
            assert artifact_id == "a1"
            return artifact

        async def open_stream(self, item):
            yield b"%PDF"

    monkeypatch.setattr("landppt.services.background_tasks.get_task_manager", lambda: _Manager())
    monkeypatch.setattr(export_routes, "get_artifact_service", lambda: _Artifacts())
    monkeypatch.setattr(export_routes, "SYNC_EXPORT_POLL_SECONDS", 0)

    project = SimpleNamespace(project_id="p1", topic="Deck", slides_data=[{}, {}])
    user = SimpleNamespace(id=5)

    response = await export_routes._export_pdf_via_worker(project, user, individual=True)

    assert response.headers["X-Task-Id"] == "task-1"
    assert response.media_type == "application/pdf"
    assert submitted == [
        (
            "pdf_generation",
            {"project_id": "p1", "project_topic": "Deck", "slide_count": 2, "user_id": 5, "individual": True},
        )
    ]
