"""超级模板：解析、版式选择、配图回填，以及两条生成链路的接入。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from landppt.services.prompts.design_prompts import DesignPrompts
from landppt.services.prompts.template_prompts import TemplatePrompts
from landppt.services.template import super_template as st
from landppt.services.template.global_master_template_service import GlobalMasterTemplateService
from landppt.services.template.template_selection_service import TemplateSelectionService

SUPER_HTML = """<!DOCTYPE html><html><head><title>t</title><style>
:root { --red: #e40b19; }
* { box-sizing: border-box; }
.deck-wrapper { display: flex; }
.slide-container { width: 1280px; height: 720px; }
.cover-title { font-size: 64px; }
.cmp-grid { display: grid; }
.flow-step { color: var(--red); }
@media print { .deck-wrapper { gap: 0; } }
</style></head><body><main class="deck-wrapper" data-landppt-template-set="demo">
<section class="slide-frame"><article class="slide-container" data-layout="cover" data-layout-role="cover" data-layout-name="封面" data-layout-pages="1">
<h1 class="cover-title" data-slot="title">示例标题</h1>
<img data-image-prompt="misty mountains at dawn" data-image-size="1792x1024" alt="封面主视觉" style="width:600px;height:400px">
</article></section>
<section class="slide-frame"><article class="slide-container" data-layout="vs-split" data-layout-name="对比">
<div class="cmp-grid" data-bg-image-prompt="soft paper texture"></div></article></section>
<section class="slide-frame"><article class="slide-container" data-layout="steps" data-layout-role="process" data-layout-pages="3-4">
<div class="flow-step">01</div></article></section>
<section class="slide-frame"><article class="slide-container" data-layout="thanks-end">
<p>谢谢</p></article></section>
</main></body></html>"""

SINGLE_HTML = "<!DOCTYPE html><html><body><div data-layout='only'>{{ page_title }}</div></body></html>"


def _image(url):
    return SimpleNamespace(url=url)


def test_parse_reads_layouts_roles_pages_and_infers_missing_roles():
    template = st.parse_super_template(SUPER_HTML)
    assert [(l.layout_id, l.role, l.pages) for l in template.layouts] == [
        ("cover", "cover", [1]),
        ("vs-split", "comparison", []),
        ("steps", "process", [3, 4]),
        ("thanks-end", "closing", []),
    ]
    assert st.is_super_template(SUPER_HTML)
    assert not st.is_super_template(SINGLE_HTML)
    assert not st.is_super_template(None)


def test_short_role_aliases_need_whole_words():
    assert st._normalize_role(None, "market-trend") == "content"
    assert st._normalize_role(None, "the-end") == "closing"


def test_select_layout_prefers_explicit_pages_then_role_then_keywords():
    template = st.parse_super_template(SUPER_HTML)
    pick = lambda slide, page, total=8: st.select_layout(template, slide, page, total).layout_id
    assert pick({"title": "开场"}, 1) == "cover"
    assert pick({"title": "任意"}, 4) == "steps"
    assert pick({"title": "新旧方案对比"}, 5) == "vs-split"
    assert pick({"title": "实施步骤"}, 6) == "steps"
    assert pick({"title": "谢谢"}, 8) == "thanks-end"
    # 没有匹配角色时落到正文版式，而不是封面或结尾
    assert pick({"title": "背景介绍"}, 2) in {"vs-split", "steps"}


def test_page_guidance_names_the_recommended_layout_and_bans_sample_copy():
    guidance = st.build_page_guidance(SUPER_HTML, {"title": "方案对比"}, 5, 8)
    assert "本页推荐版式：`vs-split`" in guidance
    assert "示例文案" in guidance
    assert st.build_page_guidance(SINGLE_HTML, {}, 1, 3) is None


def test_large_template_is_condensed_to_shared_css_and_one_layout(monkeypatch):
    monkeypatch.setattr(st, "FULL_TEMPLATE_PROMPT_LIMIT", 100)
    condensed = st.build_page_template_html(SUPER_HTML, {"title": "实施步骤"}, 6, 8)
    assert 'data-layout="steps"' in condensed
    assert 'data-layout="cover"' not in condensed
    assert ".flow-step" in condensed and ":root" in condensed
    assert ".cover-title" not in condensed and "@media print" not in condensed


def test_small_template_is_sent_whole():
    assert st.build_page_template_html(SUPER_HTML, {}, 2, 8) == SUPER_HTML


def test_slide_prompt_uses_super_guidance_instead_of_single_master_hint():
    prompt = DesignPrompts._build_slide_html_prompt(
        {"title": "新旧方案对比", "content_points": ["a"]}, SUPER_HTML, "新旧方案对比", "content",
        5, 8, "brief", "ctx", "", "", "",
    )
    assert "本页推荐版式：`vs-split`" in prompt
    assert "不照搬示例的内容密度" not in prompt


def test_repair_truncated_template_drops_partial_layout():
    truncated = SUPER_HTML[: SUPER_HTML.index('data-layout="thanks-end"') + 30]
    repaired = st.repair_truncated_template(truncated)
    assert repaired.endswith("</html>")
    assert [l.layout_id for l in st.parse_super_template(repaired).layouts] == ["cover", "vs-split", "steps"]
    assert st.repair_truncated_template(SUPER_HTML) == SUPER_HTML


@pytest.mark.asyncio
async def test_fill_image_slots_generates_and_falls_back_to_placeholders():
    calls = []

    async def generate(prompt, **kwargs):
        calls.append((prompt, kwargs))
        if "paper" in prompt:
            raise RuntimeError("provider down")
        return _image("https://img.test/a.png")

    statuses = []

    async def on_status(message):
        statuses.append(message)

    html, stats = await st.fill_image_slots(SUPER_HTML, generate, on_status=on_status)
    assert stats == {"slots": 2, "generated": 1, "failed": 1, "skipped": 0}
    assert calls[0][1]["width"] == 1792 and calls[0][1]["height"] == 1024
    assert 'src="https://img.test/a.png"' in html
    assert "data-image-prompt" not in html and "data-bg-image-prompt" not in html
    assert 'data-image-placeholder="true"' in html
    assert statuses[0].endswith("0/2…") and statuses[-1].endswith("2/2…")


@pytest.mark.asyncio
async def test_fill_image_slots_without_generator_keeps_layout_with_placeholder_blocks():
    html, stats = await st.fill_image_slots(SUPER_HTML, None)
    assert stats["skipped"] == 2 and stats["generated"] == 0
    assert "<img" not in html
    assert 'role="img"' in html and 'aria-label="封面主视觉"' in html
    assert "width:600px" in html


@pytest.mark.asyncio
async def test_fill_image_slots_respects_limit():
    generate = AsyncMock(return_value=_image("https://img.test/b.png"))
    _, stats = await st.fill_image_slots(SUPER_HTML, generate, max_images=1)
    assert generate.await_count == 1
    assert stats == {"slots": 2, "generated": 1, "failed": 0, "skipped": 1}


def test_super_prompt_switches_image_section_on_capability():
    with_images = TemplatePrompts.build_super_template_prompt(
        "红黑先锋", TemplatePrompts.default_layout_plan(),
        image_capability={"enabled": True, "sizes": ["1792x1024"], "max_images": 6},
    )
    assert "data-image-prompt" in with_images and "1792x1024" in with_images
    assert 'data-layout-role' in with_images and "{{ }}" in with_images

    without = TemplatePrompts.build_super_template_prompt("红黑先锋", TemplatePrompts.default_layout_plan())
    assert "不要写 data-image-prompt" in without


def test_free_super_prompt_plans_layouts_from_every_outline_page():
    project = SimpleNamespace(topic="城市更新", scenario="汇报")
    outline = {"slides": [
        {"title": "城市更新", "slide_type": "title"},
        {"title": "目录", "slide_type": "agenda"},
        {"title": "改造前后对比", "content_points": ["老旧小区", "新社区"]},
        {"title": "谢谢", "slide_type": "thankyou"},
    ]}
    service = TemplateSelectionService(SimpleNamespace())
    prompt = service._build_free_template_prompt(project, outline, {}, template_kind="super")
    assert "data-layout-pages" in prompt
    assert "3. 改造前后对比：老旧小区；新社区" in prompt
    assert "城市更新" in prompt
    single = service._build_free_template_prompt(project, outline, {})
    assert "data-layout-pages" not in single


@pytest.mark.asyncio
async def test_global_super_generation_fills_images_and_tags_result(monkeypatch):
    service = GlobalMasterTemplateService(user_id=7)
    generator = SimpleNamespace(
        max_images=6,
        describe=lambda: {"enabled": True, "sizes": ["1024x1024"], "provider": "x"},
        generate=AsyncMock(return_value=_image("https://img.test/c.png")),
    )
    monkeypatch.setattr(
        "landppt.services.template.global_master_template_service.template_image_generator",
        AsyncMock(return_value=generator),
    )
    chat = AsyncMock(return_value=SimpleNamespace(content=f"```html\n{SUPER_HTML}\n```"))
    monkeypatch.setattr(service, "_chat_completion", chat)

    result = await service.generate_template_with_ai(
        prompt="红黑", template_name="超级", template_kind="super", outline_text="1. 封面\n2. 对比",
    )

    prompt_text = chat.await_args.kwargs["messages"][0].content[0].text
    assert "1. 封面" in prompt_text and "data-image-prompt" in prompt_text
    assert result["template_kind"] == "super"
    assert st.SUPER_TEMPLATE_TAG in result["tags"]
    assert result["html_template"].count("https://img.test/c.png") == 2
    assert result["image_stats"]["generated"] == 2


@pytest.mark.asyncio
async def test_single_generation_does_not_touch_image_service(monkeypatch):
    service = GlobalMasterTemplateService(user_id=7)
    factory = AsyncMock()
    monkeypatch.setattr(
        "landppt.services.template.global_master_template_service.template_image_generator", factory,
    )
    monkeypatch.setattr(service, "_chat_completion", AsyncMock(return_value=SimpleNamespace(content=f"```html\n{SUPER_HTML}\n```")))
    result = await service.generate_template_with_ai(prompt="p", template_name="n")
    factory.assert_not_awaited()
    assert "data-image-prompt" in result["html_template"]


class _ProjectManager:
    def __init__(self, project):
        self.project = project
        self.updates = []

    async def get_project(self, project_id, user_id=None):
        return self.project

    async def update_project_metadata(self, project_id, metadata):
        self.updates.append(dict(metadata))
        self.project.project_metadata = dict(metadata)


@pytest.mark.asyncio
async def test_free_super_stream_passes_kind_and_persists_it(monkeypatch):
    project = SimpleNamespace(
        topic="城市更新", outline={"slides": [{"title": "封面"}, {"title": "谢谢"}]},
        confirmed_requirements={}, project_metadata={"template_mode": "free"},
    )
    calls = []

    async def stream(**kwargs):
        calls.append(kwargs)
        yield {"type": "status", "message": "正在生成模板配图 1/1…"}
        yield {"type": "complete", "html_template": SUPER_HTML, "template_name": kwargs["template_name"]}

    stub = SimpleNamespace(
        project_manager=_ProjectManager(project),
        global_template_service=SimpleNamespace(generate_template_with_ai_stream=stream),
        _free_template_generation_locks={},
        clear_cached_style_genes=lambda project_id=None: None,
    )
    monkeypatch.setattr(
        "landppt.services.template.template_selection_service.template_image_generator",
        AsyncMock(return_value=None),
    )
    service = TemplateSelectionService(stub)
    events = [e async for e in service.stream_free_template_generation("proj12345678", user_id=3, template_kind="super")]

    assert calls[0]["template_kind"] == "super"
    assert "data-layout-pages" in calls[0]["prompt"]
    assert any(e.get("message") == "正在生成模板配图 1/1…" for e in events)
    final = stub.project_manager.updates[-1]
    assert final["free_template_kind"] == "super"
    assert events[-1]["template"]["template_kind"] == "super"
    assert st.SUPER_TEMPLATE_TAG in events[-1]["template"]["tags"]


@pytest.mark.asyncio
async def test_switching_free_template_kind_discards_the_old_template():
    project = SimpleNamespace(project_metadata={
        "template_mode": "free", "free_template_html": SINGLE_HTML, "free_template_confirmed": True,
    })
    stub = SimpleNamespace(project_manager=_ProjectManager(project), clear_cached_style_genes=lambda project_id=None: None)
    service = TemplateSelectionService(stub)

    await service.select_free_template_for_project("p", template_kind="super")
    metadata = stub.project_manager.updates[-1]
    assert metadata["free_template_kind"] == "super"
    assert "free_template_html" not in metadata
    assert metadata["free_template_status"] == "pending"

    # 同类型再次选择不会丢弃已生成的模板
    project.project_metadata = {**metadata, "free_template_html": SUPER_HTML}
    await service.select_free_template_for_project("p", template_kind="super")
    assert stub.project_manager.updates[-1]["free_template_html"] == SUPER_HTML
