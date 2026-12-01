"""Sync DB work reached from async code must not run on the event loop thread."""

import threading

import pytest

from landppt.database import database as database_module
from landppt.services import db_config_service as config_module
from landppt.services.narration_audio_repository import NarrationAudioRepository
from landppt.services.speech_script_repository import SpeechScriptRepository


class _ThreadRecordingQuery:
    def __init__(self, threads, result):
        self._threads = threads
        self._result = result

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def first(self):
        self._threads.append(threading.get_ident())
        return self._result

    def all(self):
        self._threads.append(threading.get_ident())
        return [self._result]


class _FakeDb:
    def __init__(self, result="row"):
        self.threads = []
        self.result = result

    def query(self, *args, **kwargs):
        return _ThreadRecordingQuery(self.threads, self.result)

    def close(self):
        pass


@pytest.mark.asyncio
async def test_narration_repository_queries_run_in_thread_pool():
    db = _FakeDb()
    repo = NarrationAudioRepository(db)

    row = await repo.get_latest_for_slide(project_id="p", slide_index=0)

    assert row == "row"
    assert db.threads and db.threads[0] != threading.get_ident()


@pytest.mark.asyncio
async def test_speech_script_repository_queries_run_in_thread_pool():
    db = _FakeDb()
    repo = SpeechScriptRepository(db)

    scripts = await repo.get_current_speech_scripts_by_project("p")

    assert scripts == ["row"]
    assert db.threads and db.threads[0] != threading.get_ident()


def test_sync_config_value_is_cached_until_invalidated(monkeypatch):
    executes = []

    class _Result:
        def scalar_one_or_none(self):
            return "openai"

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, stmt):
            executes.append(stmt)
            return _Result()

    monkeypatch.setattr(database_module, "SessionLocal", _Session)
    monkeypatch.setenv("LANDPPT_CONFIG_CACHE_TTL_SECONDS", "60")
    config_module.invalidate_sync_config_cache()
    service = config_module.get_db_config_service()

    try:
        assert service.get_config_value_sync("default_ai_provider", user_id=42) == "openai"
        assert service.get_config_value_sync("default_ai_provider", user_id=42) == "openai"
        assert len(executes) == 1

        config_module.invalidate_sync_config_cache()
        service.get_config_value_sync("default_ai_provider", user_id=42)
        assert len(executes) == 2
    finally:
        config_module.invalidate_sync_config_cache()


def test_sync_config_cache_can_be_disabled(monkeypatch):
    executes = []

    class _Result:
        def scalar_one_or_none(self):
            return "openai"

    class _Session:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, stmt):
            executes.append(stmt)
            return _Result()

    monkeypatch.setattr(database_module, "SessionLocal", _Session)
    monkeypatch.setenv("LANDPPT_CONFIG_CACHE_TTL_SECONDS", "0")
    config_module.invalidate_sync_config_cache()
    service = config_module.get_db_config_service()

    service.get_config_value_sync("default_ai_provider", user_id=42)
    service.get_config_value_sync("default_ai_provider", user_id=42)
    assert len(executes) == 2
