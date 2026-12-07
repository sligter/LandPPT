"""从模板 / 页面 HTML 提取视觉风格，让 AI 配图与页面融为一体。

配图生硬的根源是生图提示词对页面一无所知：不知道主色、明暗基调和形状语言，
于是默认生成高饱和、白底、图库感的画面。这里不调用 LLM，只做确定性的 CSS 解析：

- ``style_digest``：中文摘要，交给写提示词的 LLM 参考；
- ``style_prompt_suffix``：英文色调/光线约束，无条件追加到每条生图提示词，
  即使上游 LLM 忘了配色，整套图片也保持同一色调。
"""

from __future__ import annotations

import colorsys
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

_HEX_RE = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_RGB_RE = re.compile(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*([\d.]+))?\s*\)")
_BG_DECL_RE = re.compile(r"background(?:-color)?\s*:\s*([^;}{]+)", re.IGNORECASE)
_FONT_RE = re.compile(r"font-family\s*:\s*([^;}{]+)", re.IGNORECASE)
_RADIUS_RE = re.compile(r"border-radius\s*:\s*([\d.]+)px", re.IGNORECASE)
_STYLE_BLOCK_RE = re.compile(r"<style[^>]*>(.*?)</style>", re.IGNORECASE | re.DOTALL)
_INLINE_STYLE_RE = re.compile(r"""style\s*=\s*["']([^"']*)["']""", re.IGNORECASE)
_DATA_URL_RE = re.compile(r"data:[^\s\"')]+")

RGB = Tuple[int, int, int]

#: 写生图提示词的共同要求：给规划配图的 LLM 看。
IMAGE_PROMPT_GUIDE = """**生图提示词写法（英文，≤120 词）**
- 先写画面：具体主体、场景与构图，主体直接服务本页信息；避免握手、地球、蓝色光线等图库套路。
- 再写融合：明暗基调跟随页面底色（深色页用低调光、暗部沉入底色；浅色页用柔和高调光、通透留白），色调取自页面主色/强调色，饱和度克制。
- 为排版留位：写明主体位置和留白方向（如 subject on the right, calm negative space on the left）；背景用图要低细节、低对比，便于压字。
- 主体图的背景写成与页面底色一致或渐隐（background fading into <颜色>），不要纯白底卡在深色页上。
- 全套同一画风：按页面气质选定一种媒介（editorial photography、cinematic still、soft 3D render、flat vector illustration、ink wash 等），每张图沿用。
- 不出现文字、Logo、水印和界面截图。"""

#: 把图片放进页面的共同要求：给生成/修改 HTML 的 LLM 看，需保持精简。
IMAGE_EMBED_GUIDE = """**图片融合**
图片是版面的一部分，不是贴上去的方块。
- 先定角色：主视觉出血或占半幅；背景图铺满并叠加与底色同色的渐变；辅助图嵌入已有栏位。
- object-fit:cover 配合 object-position 保住主体；容器比例贴近图片比例，不拉伸、不留空边。
- 边缘与底色衔接：贴边出血或用 mask-image/渐变过渡；圆角、描边沿用页面组件，不加厚边框和浓投影。
- 色调不一致时用 filter 或半透明主色叠层统一；文字压图时保证对比度。"""


@dataclass
class VisualStyle:
    background: Optional[RGB] = None
    accents: List[RGB] = field(default_factory=list)
    dark: Optional[bool] = None
    font_character: str = ""
    shape: str = ""
    has_gradient: bool = False

    @property
    def empty(self) -> bool:
        return self.background is None and not self.accents


def extract_visual_style(html: Optional[str]) -> VisualStyle:
    if not isinstance(html, str) or not html.strip():
        return VisualStyle()
    css = _css_text(html)
    if not css:
        return VisualStyle()

    background = _dominant_background(css)
    colors = Counter(_colors_in(css))
    accents: List[RGB] = []
    for color, _ in colors.most_common(40):
        if _saturation(color) < 0.28 or _is_near_any(color, accents + ([background] if background else [])):
            continue
        accents.append(color)
        if len(accents) == 3:
            break

    canvas_font = _canvas_declaration(css, _FONT_RE)
    if canvas_font:
        font_character = _font_character(canvas_font)
    else:
        stacks = Counter(_font_character(_resolve_vars(css, decl)) for decl in _FONT_RE.findall(css))
        font_character = stacks.most_common(1)[0][0] if stacks else "sans"

    radii = [float(value) for value in _RADIUS_RE.findall(css)]
    if radii:
        median = sorted(radii)[len(radii) // 2]
        shape = "rounded" if median >= 12 else "soft" if median >= 4 else "sharp"
    else:
        shape = "sharp"

    return VisualStyle(
        background=background,
        accents=accents,
        dark=None if background is None else _luminance(background) < 0.35,
        font_character=font_character,
        shape=shape,
        has_gradient="gradient(" in css.lower(),
    )


def style_digest(style: VisualStyle) -> str:
    """给 LLM 看的中文风格摘要；风格未知时返回空串。"""
    if style.empty:
        return ""
    parts = []
    if style.background is not None:
        tone = "深色" if style.dark else "浅色"
        parts.append(f"页面基调：{tone}底 {_hex(style.background)}（{color_name(style.background)}）")
    if style.accents:
        accents = "、".join(f"{_hex(c)}（{color_name(c)}）" for c in style.accents)
        parts.append(f"主色/强调色：{accents}")
    character = {"serif": "衬线、典雅", "mono": "等宽、技术感", "sans": "无衬线、现代"}.get(style.font_character)
    if character:
        parts.append(f"字体气质：{character}")
    shape = {"rounded": "大圆角、柔和", "soft": "小圆角", "sharp": "直角、硬朗"}.get(style.shape)
    if shape:
        parts.append(f"形状语言：{shape}" + ("，使用渐变" if style.has_gradient else ""))
    return "；".join(parts)


def style_prompt_suffix(style: VisualStyle) -> str:
    """追加到英文生图提示词末尾的色调约束。"""
    if style.empty:
        return ""
    clauses = []
    names = [color_name(c, english=True) for c in style.accents[:2]]
    if style.background is not None:
        bg = color_name(style.background, english=True)
        if style.dark:
            clauses.append(f"low-key lighting, shadows fading into {bg} so the image blends into a dark slide")
        else:
            clauses.append(f"soft high-key lighting, airy tones fading into {bg} so the image blends into a light slide")
    if names:
        clauses.append(f"restrained color palette with {' and '.join(names)} accents")
    clauses.append("cohesive color grading, muted saturation, uncluttered edges")
    return "; ".join(clauses)


def harmonize_generation_prompt(prompt: str, style: VisualStyle, max_chars: int = 900) -> str:
    """把风格约束接到提示词后面；已带上的不重复，总长受限时优先保留原始画面描述。"""
    prompt = " ".join(str(prompt or "").split())
    suffix = style_prompt_suffix(style)
    guard = "no text, no logo, no watermark"
    lowered = prompt.lower()
    tail = []
    if suffix and "cohesive color grading" not in lowered:
        tail.append(suffix)
    if "no text" not in lowered:
        tail.append(guard)
    if not tail:
        return prompt[:max_chars]
    addition = ". " + "; ".join(tail)
    room = max_chars - len(addition)
    if room < 80:
        return prompt[:max_chars]
    return prompt[:room].rstrip(" ,;.") + addition


# ----------------------------------------------------------------------
# 颜色工具
# ----------------------------------------------------------------------
def _css_text(html: str) -> str:
    html = _DATA_URL_RE.sub("", html)
    blocks = _STYLE_BLOCK_RE.findall(html)
    inline = _INLINE_STYLE_RE.findall(html)
    return "\n".join(blocks + inline)


def _parse_color(token: str) -> Optional[RGB]:
    token = token.strip()
    match = _HEX_RE.search(token)
    if match:
        value = match.group(1)
        if len(value) == 3:
            value = "".join(ch * 2 for ch in value)
        return tuple(int(value[i: i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]
    match = _RGB_RE.search(token)
    if match:
        alpha = float(match.group(4)) if match.group(4) else 1.0
        if alpha < 0.5:
            return None
        return tuple(min(255, int(match.group(i))) for i in (1, 2, 3))  # type: ignore[return-value]
    return None


def _colors_in(css: str) -> List[RGB]:
    colors: List[RGB] = []
    for match in _HEX_RE.finditer(css):
        color = _parse_color(match.group(0))
        if color:
            colors.append(color)
    for match in _RGB_RE.finditer(css):
        color = _parse_color(match.group(0))
        if color:
            colors.append(color)
    return colors


#: 画布容器优先于 body：很多模板的 body 只是预览外框（深色），真正的页面底色在画布上。
_CANVAS_SELECTORS = (
    r"\.slide-container", r"\.slide-canvas", r"\.slide(?![\w-])", r"\.ppt-slide",
    r"\.page(?![\w-])", r"body", r"html",
)


def _resolve_vars(css: str, value: str) -> str:
    variables = dict(re.findall(r"(--[\w-]+)\s*:\s*([^;}{]+)", css))
    for _ in range(3):
        var = re.search(r"var\(\s*(--[\w-]+)[^)]*\)", value)
        if not var or var.group(1) not in variables:
            break
        value = value.replace(var.group(0), variables[var.group(1)])
    return value


def _canvas_declaration(css: str, pattern: "re.Pattern[str]", parse=None):
    """按画布优先级查找声明；parse 返回 None 的值会被跳过。"""
    for selector in _CANVAS_SELECTORS:
        for rule in re.finditer(r"(?:^|[},\s])" + selector + r"[^{}]*\{([^}]*)\}", css):
            for decl in pattern.findall(rule.group(1)):
                value = _resolve_vars(css, decl)
                result = parse(value) if parse else value
                if result:
                    return result
    return None


def _dominant_background(css: str) -> Optional[RGB]:
    color = _canvas_declaration(css, _BG_DECL_RE, _parse_color)
    if color:
        return color
    counts = Counter(filter(None, (_parse_color(_resolve_vars(css, d)) for d in _BG_DECL_RE.findall(css))))
    return counts.most_common(1)[0][0] if counts else None


_SERIF_WORDS = ("serif", "song", "宋", "明朝", "mincho", "didot", "bodoni", "georgia", "playfair", "garamond", "times", "kai", "楷")
_MONO_WORDS = ("monospace", "mono", "consolas", "courier", "menlo")


def _font_character(stack: str) -> str:
    first = (stack.split(",")[0] if stack else "").strip().strip("'\"").lower()
    if not first:
        return "sans"
    if any(word in first for word in _MONO_WORDS):
        return "mono"
    if "sans" not in first and any(word in first for word in _SERIF_WORDS):
        return "serif"
    return "sans"


def _luminance(color: RGB) -> float:
    r, g, b = (c / 255 for c in color)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _saturation(color: RGB) -> float:
    _, lightness, saturation = colorsys.rgb_to_hls(*(c / 255 for c in color))
    if lightness < 0.12 or lightness > 0.92:
        return 0.0
    return saturation


def _is_near_any(color: RGB, others: List[RGB], threshold: int = 60) -> bool:
    return any(sum(abs(a - b) for a, b in zip(color, other)) < threshold for other in others)


def _hex(color: RGB) -> str:
    return "#%02x%02x%02x" % color


_HUES = (
    (15, "红", "crimson red"), (40, "橙", "amber orange"), (65, "金黄", "golden yellow"),
    (90, "黄绿", "olive green"), (150, "绿", "emerald green"), (185, "青", "teal cyan"),
    (215, "天蓝", "azure blue"), (250, "蓝", "deep blue"), (285, "紫", "violet"),
    (330, "品红", "magenta"), (360, "红", "crimson red"),
)


def color_name(color: RGB, english: bool = False) -> str:
    hue, lightness, saturation = colorsys.rgb_to_hls(*(c / 255 for c in color))
    if saturation < 0.15 or lightness < 0.08 or lightness > 0.95:
        if lightness < 0.12:
            return "near-black charcoal" if english else "近黑"
        if lightness > 0.9:
            return "off-white ivory" if english else "米白"
        if english:
            return "warm gray" if color[0] > color[2] else "cool slate gray"
        return "暖灰" if color[0] > color[2] else "冷灰"
    degrees = hue * 360
    zh, en = next((zh, en) for limit, zh, en in _HUES if degrees <= limit)
    if lightness < 0.3:
        return f"deep {en}" if english else f"深{zh}"
    if lightness > 0.75:
        return f"pale {en}" if english else f"浅{zh}"
    return en if english else zh
