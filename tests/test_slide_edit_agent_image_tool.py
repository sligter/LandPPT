import json
from types import SimpleNamespace

import pytest

from landppt.ai.base import AIResponse
from landppt.services.slide.edit_agent import images as agent_images
from landppt.services.slide.edit_agent import prompt as agent_prompt
from landppt.services.slide.edit_agent.images import AgentImageGenerator
from landppt.services.slide.edit_agent.protocol import ToolProtocol
from landppt.services.slide.slide_edit_agent_service import (
    SlideDraft,
    SlideEditAgentContext,
    SlideEditAgentRequest,
    SlideEditAgentRun,
    SlideEditAgentService,
    SlideEditToolbox,
    tool_protocol_registry,
)

BASE_HTML = (
    '<div class="slide" style="width:1280px;height:720px">'
    '<h1 class="title">Title</h1>'
    '<div class="visual" style="width:560px;height:420px"></div>'
    "</div>"
)
IMAGE_URL = "http://localhost:8000/api/image/view/img-1?width=1792px&height=1024px"


class _FakeProcessor:
    def __init__(self, fail=False):
        self.fail = fail
        self.requirements = []

    async def _process_ai_generated_images(self, requirement, **kwargs):
        self.requirements.append(requirement)
        if self.fail:
            return []
        n = len(self.requirements)
        return [
            SimpleNamespace(
                absolute_url=IMAGE_URL.replace("img-1", f"img-{n}"),
                image_id=f"img-{n}",
                width=requirement.width,
                height=requirement.height,
            )
        ]


def _generator(fail=False, max_images=4):
    return AgentImageGenerator(
        user_id=1,
        image_config={},
        processor=_FakeProcessor(fail=fail),
        provider_key="dalle",
        sizes=[(1792, 1024), (1024, 1792), (1024, 1024)],
        max_images=max_images,
    )


def _request(**overrides):
    data = {
        "projectId": "p1",
        "slideIndex": 0,
        "userRequest": "给右侧配一张图",
        "slideTitle": "Title",
        "slideContent": BASE_HTML,
        "projectInfo": {"title": "Project", "topic": "Solar", "scenario": "Pitch"},
    }
    data.update(overrides)
    return SlideEditAgentRequest(**data)


def _toolbox(generator=None):
    context = SlideEditAgentContext.from_request(_request())
    draft = SlideDraft(context.base_html)
    return SlideEditToolbox(context, draft, generator), draft


@pytest.fixture(autouse=True)
def _reset_protocol_registry():
    tool_protocol_registry.reset()
    yield
    tool_protocol_registry.reset()


def test_image_tool_is_hidden_unless_a_generator_is_configured():
    assert "generate_image" not in SlideEditToolbox.tool_names()
    assert "generate_image" in SlideEditToolbox.tool_names(True)
    native = {item["function"]["name"] for item in SlideEditToolbox.native_schemas(True)}
    text = {item["name"] for item in SlideEditToolbox.text_reference(True)}
    assert native == text == set(SlideEditToolbox.tool_names(True))

    assert "generate_image" not in agent_prompt.build_system_prompt(ToolProtocol.TEXT)
    assert "generate_image" in agent_prompt.build_system_prompt(ToolProtocol.TEXT, True)


def test_generate_image_without_generator_is_unsupported():
    toolbox, _ = _toolbox()
    result = toolbox.execute("generate_image", {"prompt": "sun"})
    assert result.ok is False
    assert "generate_image" not in result.data["available_tools"]


@pytest.mark.asyncio
async def test_generate_image_returns_url_without_touching_the_draft():
    generator = _generator()
    toolbox, draft = _toolbox(generator)

    result = await toolbox.aexecute(
        "generate_image", {"prompt": "solar farm at dawn", "width": 1024, "height": 1024}
    )

    assert result.ok is True
    assert result.mutated is False
    assert result.data["url"].endswith("width=1792px&height=1024px")
    assert (result.data["width"], result.data["height"]) == (1024, 1024)
    assert result.data["remaining_images"] == 3
    assert draft.changed is False
    assert toolbox.transcript[-1]["tool"] == "generate_image"

    placed = await toolbox.aexecute(
        "insert_html",
        {
            "selector": ".visual",
            "position": "append",
            "html": f'<img src="{result.data["url"]}" style="width:100%;height:100%;object-fit:cover">',
        },
    )
    assert placed.ok is True
    assert toolbox.execute("validate_draft", {}).ok is True
    assert result.data["url"].replace("&", "&amp;") in draft.clean_html()


@pytest.mark.asyncio
async def test_generate_image_enforces_per_run_limit_and_reports_failures():
    toolbox, _ = _toolbox(_generator(max_images=1))
    assert (await toolbox.aexecute("generate_image", {"prompt": "a"})).ok is True
    limited = await toolbox.aexecute("generate_image", {"prompt": "b"})
    assert limited.ok is False
    assert "limit" in limited.summary

    failing, _ = _toolbox(_generator(fail=True))
    failed = await failing.aexecute("generate_image", {"prompt": "c"})
    assert failed.ok is False
    assert "failed" in failed.summary

    empty = await failing.aexecute("generate_image", {"prompt": "  "})
    assert empty.ok is False


def test_pick_size_prefers_exact_then_nearest_aspect_ratio():
    generator = _generator()
    assert generator.pick_size(1024, 1792) == (1024, 1792)
    assert generator.pick_size(1600, 900) == (1792, 1024)
    assert generator.pick_size(600, 1000) == (1024, 1792)
    assert generator.pick_size(500, 520) == (1024, 1024)
    assert generator.pick_size(None, "x") == (1792, 1024)


@pytest.mark.asyncio
async def test_for_user_returns_none_when_ai_generation_is_disabled(monkeypatch):
    configs = {"image_service": {"enable_image_service": True, "enable_ai_generation": False}}

    class _Config:
        async def get_config_by_category(self, category, user_id=None):
            return configs[category]

    import landppt.services.db_config_service as db_config_service

    monkeypatch.setattr(db_config_service, "get_db_config_service", lambda: _Config())

    assert await AgentImageGenerator.for_user(1) is None
    assert await AgentImageGenerator.for_user(None) is None
    assert await AgentImageGenerator.for_user(SimpleNamespace()) is None

    configs["image_service"]["enable_ai_generation"] = True
    generator = await AgentImageGenerator.for_user(1)
    assert generator is not None
    assert generator.describe()["max_images_per_run"] == agent_images.MAX_IMAGES_PER_RUN


def _response(content="", tool_calls=None):
    return AIResponse(content=content, model="fake", usage={}, tool_calls=tool_calls or [])


def _native_call(call_id, name, arguments):
    return {"id": call_id, "function": {"name": name, "arguments": json.dumps(arguments)}}


class _ScriptedPPTService:
    user_id = None

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    async def get_role_provider_async(self, role):
        return None, {"provider": "openai", "model": "m"}

    async def _chat_completion_for_role(self, role, **kwargs):
        self.calls.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.script.pop(0)


@pytest.mark.asyncio
async def test_agent_generates_and_places_an_image():
    service = _ScriptedPPTService(
        [
            _response(
                "",
                [_native_call("c1", "generate_image", {"prompt": "solar panels", "width": 1024, "height": 1024})],
            ),
            _response(
                "",
                [
                    _native_call(
                        "c2",
                        "insert_html",
                        {"selector": ".visual", "html": f'<img src="{IMAGE_URL}" style="object-fit:cover">'},
                    )
                ],
            ),
            _response("已在右侧加入配图。"),
        ]
    )
    events = []

    async def emit(event):
        events.append(event)

    context = SlideEditAgentContext.from_request(_request())
    run = SlideEditAgentRun(context, service, event_callback=emit, image_generator=_generator())
    result = await run.execute()

    assert result.status == "completed"
    assert IMAGE_URL.replace("&", "&amp;") in result.proposal.html_content
    assert result.proposal.validation.valid is True

    first_call = service.calls[0]
    assert "generate_image" in {tool["function"]["name"] for tool in first_call["tools"]}
    assert '"image_generation"' in first_call["messages"][1].content
    assert "generate_image" in events[0]["tools"]
    finished = [e for e in events if e["type"] == "tool_finished" and e["tool"] == "generate_image"]
    assert finished and finished[0]["ok"] is True


@pytest.mark.asyncio
async def test_service_without_user_id_offers_no_image_tool():
    service = _ScriptedPPTService([_response("Nothing to do.")])
    result = await SlideEditAgentService().run_agent(_request(), service)

    assert result.status == "completed"
    assert "generate_image" not in {tool["function"]["name"] for tool in service.calls[0]["tools"]}
