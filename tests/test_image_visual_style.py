"""配图与页面融合：风格提取、提示词协调与各提示词入口。"""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from landppt.services.image import visual_style as vs
from landppt.services.models.slide_image_info import ImagePurpose, ImageRequirement, ImageSource
from landppt.services.ppt_image_processor import PPTImageProcessor
from landppt.services.prompts.design_prompts import DesignPrompts

DARK = """<html><head><style>
:root { --bg: #0b1d2a; --accent: #2fd3c3; --font: "Inter", "PingFang SC", sans-serif; }
html, body { background: #000; }
.slide-container { background: var(--bg); font-family: var(--font); border-radius: 2px; }
.tag { color: var(--accent); border: 1px solid #2fd3c3; font-family: "SF Mono", monospace; }
.tag2 { font-family: "SF Mono", monospace; } .tag3 { font-family: "SF Mono", monospace; }
.hl { color: #ffb347; }
</style></head><body><div class="slide-container"></div></body></html>"""

LIGHT_SERIF = """<style>
body { background-color: #383028; }
.slide-container { background-color: #f7f3e9; border-radius: 6px; }
h1 { font-family: 'Songti SC', serif; } p { font-family: 'Georgia', serif; }
.mark { color: #b23a2e; } .stamp { background: linear-gradient(#b23a2e, #8a2a20); }
</style>"""


def test_canvas_background_wins_over_preview_body():
    dark = vs.extract_visual_style(DARK)
    assert dark.background == (0x0B, 0x1D, 0x2A) and dark.dark is True
    assert (0x2F, 0xD3, 0xC3) in dark.accents and (0xFF, 0xB3, 0x47) in dark.accents
    assert dark.font_character == "sans" and dark.shape == "sharp"

    light = vs.extract_visual_style(LIGHT_SERIF)
    assert light.background == (0xF7, 0xF3, 0xE9) and light.dark is False
    assert light.font_character == "serif" and light.shape == "soft" and light.has_gradient


def test_digest_and_suffix_describe_tone_and_palette():
    digest = vs.style_digest(vs.extract_visual_style(DARK))
    assert "深色底 #0b1d2a" in digest and "#2fd3c3" in digest and "无衬线" in digest
    suffix = vs.style_prompt_suffix(vs.extract_visual_style(LIGHT_SERIF))
    assert "high-key" in suffix and "light slide" in suffix and "crimson red" in suffix
    assert vs.style_digest(vs.extract_visual_style("<div>no css</div>")) == ""
    assert vs.style_prompt_suffix(vs.VisualStyle()) == ""


def test_harmonize_appends_once_and_keeps_subject_within_limit():
    style = vs.extract_visual_style(DARK)
    once = vs.harmonize_generation_prompt("A wind turbine at dusk", style)
    assert once.startswith("A wind turbine at dusk. ")
    assert "low-key lighting" in once and once.endswith("no text, no logo, no watermark")
    assert vs.harmonize_generation_prompt(once, style) == once

    long_prompt = "detailed subject " * 80
    clipped = vs.harmonize_generation_prompt(long_prompt, style, max_chars=600)
    assert len(clipped) <= 600 and "cohesive color grading" in clipped

    plain = vs.harmonize_generation_prompt("A cat", vs.VisualStyle())
    assert plain == "A cat. no text, no logo, no watermark"


def test_color_names_avoid_duplicate_adjectives():
    assert vs.color_name((0x0B, 0x1D, 0x2A), english=True).count("deep") <= 1
    assert vs.color_name((8, 8, 8)) == "近黑"
    assert vs.color_name((250, 248, 240), english=True) == "off-white ivory"


@pytest.mark.asyncio
async def test_every_ai_generation_prompt_carries_page_palette(monkeypatch):
    sent = []

    async def generate_image(request):
        sent.append(request)
        return SimpleNamespace(success=False, image_info=None, message="stub")

    service = SimpleNamespace(generate_image=generate_image, reload_providers_for_user=AsyncMock())
    processor = PPTImageProcessor(service, None, None)
    for prompts in (["A solar farm seen from above"], None):
        requirement = ImageRequirement(
            purpose=ImagePurpose.BACKGROUND, description="能源转型", priority=1,
            source=ImageSource.AI_GENERATED, count=1, width=1792, height=1024,
            generation_prompts=prompts,
        )
        await processor._process_ai_generated_images(
            requirement, "能源", "汇报", "能源转型", "", {}, 1, 3, template_html=DARK,
        )
    assert sent[0].prompt.startswith("A solar farm seen from above")
    fallback = sent[1].prompt
    assert "business slide" not in fallback and "low detail and low contrast" in fallback
    for request in sent:
        assert "low-key lighting" in request.prompt and "teal cyan" in request.prompt
        assert "no text" in request.prompt


def test_slide_prompt_embedding_guidance_is_concrete():
    guide = DesignPrompts._build_image_usage_context()
    assert guide == vs.IMAGE_EMBED_GUIDE
    for marker in ("object-fit:cover", "mask-image", "渐变", "不加厚边框"):
        assert marker in guide


def test_edit_agent_prompt_mentions_blending_rules():
    from landppt.services.slide.edit_agent import prompt as agent_prompt
    from landppt.services.slide.edit_agent.protocol import ToolProtocol

    text = agent_prompt.build_system_prompt(ToolProtocol.NATIVE, True)
    assert "渐隐到页面底色" in text and "mask-image" in text
