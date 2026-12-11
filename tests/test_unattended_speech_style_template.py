"""Unattended runs can generate speech scripts with a saved style template."""

import asyncio

import pytest

from landppt.services import speech_style_templates as store
from landppt.services.speech_script_service import LanguageComplexity, SpeechTone, TargetAudience
from landppt.services.unattended_service import UnattendedPipelineRunner, build_config

TEMPLATE = dict(
    id=7,
    name="路演说服型",
    settings=dict(
        language="en",
        tone="persuasive",
        custom_tone="",
        target_audience="custom",
        custom_audience="中小企业主",
        language_complexity="simple",
        speaking_pace="fast",
        include_transitions=False,
        custom_style_prompt="多用数据",
    ),
)


@pytest.mark.parametrize("raw, expected", [
    ("7", 7), (7, 7), ("", None), (None, None), ("0", None), ("-3", None), ("abc", None), (True, None),
])
def test_config_keeps_only_a_positive_template_id(raw, expected):
    assert build_config({"speech_template_id": raw})["speech_template_id"] == expected


def test_creation_form_choice_reaches_the_run_config():
    from landppt.web.route_modules.unattended_support import build_unattended_requirements

    block = build_unattended_requirements(
        enabled=True, stop_at_stage="video", notify_in_app=True, notify_email=False,
        speech_template_id="7",
    )
    assert block["speech_template_id"] == 7
    assert build_unattended_requirements(
        enabled=True, stop_at_stage="video", notify_in_app=True, notify_email=False,
    )["speech_template_id"] is None


def test_maybe_start_forwards_the_speech_template(monkeypatch):
    from landppt.web.route_modules import unattended_support as support

    submitted = {}

    async def fake_defaults(user_id):
        return {}

    async def fake_submit(**kwargs):
        submitted.update(kwargs)
        return {"status": "queued", "task_id": "t"}

    monkeypatch.setattr(support, "load_config_defaults", fake_defaults)
    monkeypatch.setattr(support, "submit_unattended_run", fake_submit)
    asyncio.run(support.maybe_start_unattended_run(
        project_id="p", project_topic="t", user_id=1,
        confirmed_requirements={"unattended": {"enabled": True, "stop_after": "video", "speech_template_id": 7}},
    ))
    assert submitted["config"]["speech_template_id"] == 7


def test_template_settings_map_to_customization():
    fields = store.customization_fields(TEMPLATE["settings"], extra_style_prompt="控制在三分钟")
    assert fields["tone"] is SpeechTone.PERSUASIVE
    # A custom audience is not an enum value: default enum, spelled out in the prompt.
    assert fields["target_audience"] is TargetAudience.GENERAL_PUBLIC
    assert fields["language_complexity"] is LanguageComplexity.SIMPLE
    assert fields["speaking_pace"] == "fast"
    assert fields["include_transitions"] is False
    assert fields["custom_style_prompt"] == "多用数据。控制在三分钟。目标受众：中小企业主"
    assert "language" not in fields


def test_no_template_keeps_the_previous_defaults():
    fields = store.customization_fields({}, extra_style_prompt="")
    assert fields == {
        "tone": SpeechTone.CONVERSATIONAL,
        "target_audience": TargetAudience.GENERAL_PUBLIC,
        "language_complexity": LanguageComplexity.MODERATE,
        "speaking_pace": "normal",
        "include_transitions": True,
        "custom_style_prompt": None,
    }


def _runner(**config):
    return UnattendedPipelineRunner(project_id="p", user_id=1, config={"stop_after": "video", **config})


def test_runner_applies_the_users_template(monkeypatch):
    seen = []

    async def fake_get(user_id, template_id):
        seen.append((user_id, template_id))
        return TEMPLATE

    monkeypatch.setattr(store, "get_template", fake_get)
    fields = asyncio.run(_runner(speech_template_id=7, speech_requirements="补充要求")._speech_style_fields())
    assert seen == [(1, 7)]
    assert fields["tone"] is SpeechTone.PERSUASIVE
    assert fields["custom_style_prompt"].startswith("多用数据。补充要求")


@pytest.mark.parametrize("failure", ["missing", "error"])
def test_missing_template_falls_back_without_failing_the_run(monkeypatch, failure):
    async def fake_get(user_id, template_id):
        if failure == "error":
            raise RuntimeError("db down")
        return None

    monkeypatch.setattr(store, "get_template", fake_get)
    fields = asyncio.run(_runner(speech_template_id=7, speech_requirements="补充要求")._speech_style_fields())
    assert fields["tone"] is SpeechTone.CONVERSATIONAL
    assert fields["custom_style_prompt"] == "补充要求"


def test_runner_without_template_does_not_query(monkeypatch):
    async def fail(*args):
        raise AssertionError("should not load a template")

    monkeypatch.setattr(store, "get_template", fail)
    fields = asyncio.run(_runner()._speech_style_fields())
    assert fields["tone"] is SpeechTone.CONVERSATIONAL
