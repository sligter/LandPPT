"""Per-user speech style templates: validation, isolation and CRUD."""

import asyncio

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from landppt.database.models import SpeechStyleTemplate, User
from landppt.services import speech_style_templates as store


@pytest.fixture
def db(tmp_path, monkeypatch):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'templates.db'}")

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(User.__table__.create)
            await conn.run_sync(SpeechStyleTemplate.__table__.create)

    asyncio.run(setup())
    monkeypatch.setattr(store, "AsyncSessionLocal", async_sessionmaker(engine, expire_on_commit=False))
    yield
    asyncio.run(engine.dispose())


def run(coro):
    return asyncio.run(coro)


SETTINGS = {
    "language": "en",
    "tone": "custom",
    "custom_tone": "  幽默风趣  ",
    "target_audience": "investors",
    "language_complexity": "advanced",
    "speaking_pace": "fast",
    "include_transitions": False,
    "custom_style_prompt": "多用数据",
    "unknown_field": "dropped",
}


def test_template_round_trip_is_normalized(db):
    created = run(store.create_template(1, "  路演 ", SETTINGS))
    assert created["name"] == "路演"
    assert created["settings"] == {
        "language": "en",
        "tone": "custom",
        "custom_tone": "幽默风趣",
        "target_audience": "investors",
        "custom_audience": "",
        "language_complexity": "advanced",
        "speaking_pace": "fast",
        "include_transitions": False,
        "custom_style_prompt": "多用数据",
    }
    assert run(store.list_templates(1)) == [created]


def test_templates_are_private_to_each_user(db):
    mine = run(store.create_template(1, "A", {}))
    assert run(store.list_templates(2)) == []
    assert run(store.update_template(2, mine["id"], name="hijack")) is None
    assert run(store.delete_template(2, mine["id"])) is False
    # Another user may reuse the same name.
    run(store.create_template(2, "A", {}))
    assert [t["name"] for t in run(store.list_templates(1))] == ["A"]


def test_duplicate_names_are_rejected_with_conflict(db):
    run(store.create_template(1, "A", {}))
    other = run(store.create_template(1, "B", {}))
    with pytest.raises(store.SpeechStyleTemplateError) as created:
        run(store.create_template(1, "A", {}))
    assert created.value.status_code == 409
    with pytest.raises(store.SpeechStyleTemplateError) as renamed:
        run(store.update_template(1, other["id"], name="A"))
    assert renamed.value.status_code == 409


def test_update_replaces_settings_and_delete_removes(db):
    created = run(store.create_template(1, "A", {"tone": "formal"}))
    updated = run(store.update_template(1, created["id"], settings={"tone": "casual"}))
    assert updated["name"] == "A" and updated["settings"]["tone"] == "casual"
    assert run(store.delete_template(1, created["id"])) is True
    assert run(store.list_templates(1)) == []


@pytest.mark.parametrize("settings, message", [
    ({"tone": "custom"}, "语调"),
    ({"target_audience": "custom", "custom_audience": " "}, "受众"),
    ({"custom_style_prompt": "x" * (store.MAX_STYLE_PROMPT + 1)}, "风格要求"),
    ("not a dict", "格式"),
])
def test_invalid_settings_are_rejected(db, settings, message):
    with pytest.raises(store.SpeechStyleTemplateError, match=message):
        run(store.create_template(1, "A", settings))


def test_unknown_choice_values_fall_back_to_defaults():
    settings = store.normalize_settings({"tone": "shouting", "speaking_pace": 3, "language": "fr"})
    assert settings["tone"] == "conversational"
    assert settings["speaking_pace"] == "normal"
    assert settings["language"] == "zh"


@pytest.mark.parametrize("name", ["", "   ", "x" * (store.MAX_NAME_LENGTH + 1)])
def test_invalid_names_are_rejected(db, name):
    with pytest.raises(store.SpeechStyleTemplateError):
        run(store.create_template(1, name, {}))


def test_per_user_template_limit(db, monkeypatch):
    monkeypatch.setattr(store, "MAX_TEMPLATES_PER_USER", 2)
    run(store.create_template(1, "A", {}))
    run(store.create_template(1, "B", {}))
    with pytest.raises(store.SpeechStyleTemplateError, match="最多"):
        run(store.create_template(1, "C", {}))
