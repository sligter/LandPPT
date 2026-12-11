"""A "running" PPT stage whose background task died must not be waited on forever."""

import asyncio
import time

import pytest

from landppt.services.slide import slide_streaming_service as streaming
from landppt.services.slide.slide_streaming_service import SlideStreamingService


class _FakeDbManager:
    def __init__(self, stage):
        self.stage = stage
        self.updates = []

    async def get_stage_status(self, project_id, stage_id):
        return self.stage

    async def update_stage_status(self, project_id, stage_id, status, progress=None, result=None):
        self.updates.append((stage_id, status, result))
        return True


def _service(alive):
    service = SlideStreamingService.__new__(SlideStreamingService)

    async def is_alive(project_id):
        return alive

    service._is_slides_generation_alive = is_alive
    return service


@pytest.fixture
def db(monkeypatch):
    holder = {}

    def factory():
        return holder["db"]

    import landppt.services.db_project_manager as dbpm
    monkeypatch.setattr(dbpm, "DatabaseProjectManager", factory)
    return holder


def _run(service, project_id="p1"):
    return asyncio.run(service.reconcile_stale_slides_generation(project_id))


def test_orphaned_running_stage_is_marked_interrupted(db):
    db["db"] = _FakeDbManager({
        "status": "running", "updated_at": time.time() - 120,
        "result": {"slides_count": 6, "processed_slides": 5},
    })
    assert _run(_service(alive=False)) is True
    stage_id, status, result = db["db"].updates[0]
    assert (stage_id, status) == ("ppt_creation", "failed")
    assert result["interrupted"] is True
    assert result["processed_slides"] == 5
    assert result["message"] == streaming.INTERRUPTED_GENERATION_MESSAGE


@pytest.mark.parametrize("alive", [True, None])
def test_live_or_unknown_runs_are_left_alone(db, alive):
    db["db"] = _FakeDbManager({"status": "running", "updated_at": time.time() - 120})
    assert _run(_service(alive=alive)) is False
    assert db["db"].updates == []


def test_recently_started_run_gets_a_grace_period(db):
    db["db"] = _FakeDbManager({"status": "running", "updated_at": time.time()})
    assert _run(_service(alive=False)) is False
    assert db["db"].updates == []


@pytest.mark.parametrize("status", ["completed", "failed", "cancelled", "pending"])
def test_non_running_stages_are_untouched(db, status):
    db["db"] = _FakeDbManager({"status": status, "updated_at": time.time() - 120})
    assert _run(_service(alive=False)) is False
    assert db["db"].updates == []


def test_in_process_task_counts_as_alive():
    service = SlideStreamingService.__new__(SlideStreamingService)
    streaming._ACTIVE_SLIDE_GENERATIONS.add("p-live")
    try:
        assert asyncio.run(service._is_slides_generation_alive("p-live")) is True
    finally:
        streaming._ACTIVE_SLIDE_GENERATIONS.discard("p-live")


def test_lock_ttl_frees_crashed_runs_quickly():
    # Renewed every ttl/3 seconds; a long TTL keeps a dead run "alive" for minutes.
    assert streaming.SLIDES_GENERATION_LOCK_TTL <= 120
