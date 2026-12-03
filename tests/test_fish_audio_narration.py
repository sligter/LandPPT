"""Fish Audio requests, persistence and failure behavior at the TTS entry point."""

from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from landppt.services import db_config_service, narration_audio_repository
from landppt.services import narration_service as narration


@pytest.fixture
def fish_audio(monkeypatch, tmp_path):
    config_values = {
        "fish_audio_api_key": "user-test-key",
        "fish_audio_model_id": "s2.1-pro",
        "fish_audio_reference_id": "user-voice",
    }
    config = SimpleNamespace(
        get_config_value=AsyncMock(side_effect=lambda key, *, user_id: config_values.get(key))
    )
    monkeypatch.setattr(db_config_service, "get_db_config_service", lambda: config)
    monkeypatch.setattr(narration.app_config, "fish_audio_api_key", "env-test-key")
    monkeypatch.setattr(narration.app_config, "fish_audio_model_id", "s2.1-pro-free")
    monkeypatch.setattr(narration.app_config, "fish_audio_reference_id", "")
    service = narration.NarrationService(user_id=42)
    scripts = [SimpleNamespace(slide_index=0, script_content="测试讲解。")]
    monkeypatch.setattr(service, "_ensure_speech_scripts", AsyncMock(return_value=scripts))
    monkeypatch.setattr(narration, "ffprobe_duration_ms", AsyncMock(return_value=1200))
    monkeypatch.setattr(narration, "build_cues_json_for_audio", AsyncMock(return_value="[]"))
    repo = SimpleNamespace(
        get_cached_audio=AsyncMock(return_value=None), upsert_audio=AsyncMock(), close=Mock()
    )
    monkeypatch.setattr(narration_audio_repository, "NarrationAudioRepository", lambda: repo)
    response = SimpleNamespace(
        status=200, content_type="audio/mpeg", read=AsyncMock(return_value=b"test audio")
    )

    @asynccontextmanager
    async def request(*args, **kwargs):
        yield response

    post = Mock(side_effect=request)

    @asynccontextmanager
    async def session(**kwargs):
        yield SimpleNamespace(post=post)

    monkeypatch.setattr(narration, "shared_http_session", session)
    return SimpleNamespace(
        service=service, config=config, values=config_values, repo=repo, response=response,
        post=post, args={"project_id": "fish-test", "provider": "fish_audio", "uploads_dir": str(tmp_path)},
    )


@pytest.mark.asyncio
async def test_fish_audio_synthesizes_mp3_and_reuses_cache(fish_audio):
    tts = fish_audio
    progress = AsyncMock()
    generated, = await tts.service.generate_project_slide_audios(
        **tts.args, rate="+25%", progress_callback=progress
    )
    tts.post.assert_called_once_with(
        "https://api.fish.audio/v1/tts",
        json={
            "text": "测试讲解。", "format": "mp3",
            "prosody": {"speed": 1.25}, "reference_id": "user-voice",
        },
        headers={"Authorization": "Bearer user-test-key", "model": "s2.1-pro"},
        allow_redirects=False,
    )
    assert all(call.kwargs["user_id"] == 42 for call in tts.config.get_config_value.await_args_list)
    assert Path(generated.audio_path).suffix == ".mp3"
    assert Path(generated.audio_path).read_bytes() == b"test audio"
    assert generated.duration_ms == 1200 and not generated.cached
    saved = tts.repo.upsert_audio.await_args.kwargs
    assert (saved["provider"], saved["audio_format"], saved["cues_json"]) == ("fish_audio", "mp3", "[]")
    progress.assert_awaited_once_with(1, 1)

    tts.repo.get_cached_audio.side_effect = lambda **key: (
        SimpleNamespace(**saved) if key["content_hash"] == saved["content_hash"] else None
    )
    cached, = await tts.service.generate_project_slide_audios(**tts.args, rate="+25%")
    assert cached.cached and cached.audio_path == generated.audio_path
    assert tts.post.call_count == 1

    tts.values["fish_audio_model_id"] = "s3-pro"
    changed, = await tts.service.generate_project_slide_audios(**tts.args, rate="+25%")
    assert not changed.cached and changed.audio_path != generated.audio_path
    assert tts.post.call_args.kwargs["headers"]["model"] == "s3-pro"


@pytest.mark.asyncio
@pytest.mark.parametrize("voice", [None, "request-voice"])
async def test_fish_audio_uses_environment_defaults(fish_audio, voice):
    tts = fish_audio
    tts.values.clear()
    await tts.service.generate_project_slide_audios(**tts.args, voice=voice)
    assert tts.post.call_args.kwargs["headers"] == {
        "Authorization": "Bearer env-test-key", "model": "s2.1-pro-free"
    }
    payload = tts.post.call_args.kwargs["json"]
    assert payload.get("reference_id") == voice
    assert ("reference_id" in payload) == bool(voice)


@pytest.mark.asyncio
@pytest.mark.parametrize("status,content_type,error", [
    (401, "application/json", "HTTP 401"),
    (200, "application/json", "有效的 MP3"),
])
async def test_fish_audio_failed_response_is_never_persisted(fish_audio, status, content_type, error):
    tts = fish_audio
    tts.response.status = status
    tts.response.content_type = content_type
    with pytest.raises(RuntimeError, match=error):
        await tts.service.generate_project_slide_audios(**tts.args)
    tts.repo.upsert_audio.assert_not_awaited()
    tts.repo.close.assert_called_once()
    assert not list(Path(tts.args["uploads_dir"]).rglob("*.mp3"))


@pytest.mark.asyncio
async def test_fish_audio_missing_key_fails_before_generation(fish_audio, monkeypatch):
    tts = fish_audio
    tts.values.pop("fish_audio_api_key")
    monkeypatch.setattr(narration.app_config, "fish_audio_api_key", None)
    with pytest.raises(RuntimeError, match="FISH_AUDIO_API_KEY"):
        await tts.service.generate_project_slide_audios(**tts.args)
    tts.service._ensure_speech_scripts.assert_not_awaited()
    tts.post.assert_not_called()
