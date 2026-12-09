"""超级模板：一个 HTML 文件内含多套共享视觉语言的 1280×720 版式。

结构约定（与「古典与街头」等导入模板一致）::

    <main class="deck-wrapper" data-landppt-template-set="...">
      <section class="slide-frame">
        <article class="slide-container" data-layout="cover" data-layout-role="cover"
                 data-layout-name="封面" data-layout-pages="1">...</article>
      </section>
      ...
    </main>

本模块负责：识别与解析版式、为某一页挑选版式、构造单页生成用的模板上下文，
以及把 ``data-image-prompt`` 配图槽位交给系统图片服务生成并回填。
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from bs4 import BeautifulSoup
from bs4.element import Tag

logger = logging.getLogger(__name__)

TEMPLATE_KIND_SINGLE = "single"
TEMPLATE_KIND_SUPER = "super"
SUPER_TEMPLATE_TAG = "超级模板"

#: 模板生成阶段最多生成的配图数。
MAX_TEMPLATE_IMAGES = 6
#: 同时进行的生图请求数。
IMAGE_CONCURRENCY = 3
#: 超过这个长度，单页生成时只发送共享样式 + 推荐版式，而不是整份模板。
FULL_TEMPLATE_PROMPT_LIMIT = 60_000

LAYOUT_ROLES: Tuple[str, ...] = (
    "cover", "toc", "section", "content", "comparison", "timeline", "process",
    "data", "image", "quote", "team", "summary", "closing",
)

ROLE_LABELS: Dict[str, str] = {
    "cover": "封面", "toc": "目录", "section": "章节过渡", "content": "多要点内容",
    "comparison": "对比", "timeline": "时间线", "process": "流程/步骤", "data": "数据",
    "image": "图文", "quote": "引言/观点", "team": "团队/人物", "summary": "总结",
    "closing": "结尾",
}

# data-layout id 里的关键词 -> 角色，用于没有写 data-layout-role 的导入模板。
_ROLE_ALIASES: Tuple[Tuple[str, str], ...] = (
    ("cover", "cover"), ("title", "cover"), ("hero", "cover"),
    ("toc", "toc"), ("agenda", "toc"), ("contents", "toc"), ("catalog", "toc"),
    ("section", "section"), ("chapter", "section"), ("divider", "section"), ("transition", "section"),
    ("closing", "closing"), ("ending", "closing"), ("end", "closing"), ("thanks", "closing"),
    ("compar", "comparison"), ("versus", "comparison"), ("vs", "comparison"), ("split", "comparison"),
    ("timeline", "timeline"), ("milestone", "timeline"), ("roadmap", "timeline"),
    ("process", "process"), ("step", "process"), ("flow", "process"),
    ("data", "data"), ("chart", "data"), ("stat", "data"), ("metric", "data"), ("kpi", "data"),
    ("gallery", "image"), ("image", "image"), ("photo", "image"), ("visual", "image"), ("editorial", "image"),
    ("quote", "quote"), ("statement", "quote"),
    ("team", "team"), ("people", "team"), ("profile", "team"),
    ("summary", "summary"), ("conclusion", "summary"), ("recap", "summary"),
)

# 本页文字里的关键词 -> 偏好的内容版式角色（按顺序尝试）。
_CONTENT_KEYWORDS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("comparison", ("对比", "比较", "差异", "优劣", "vs", "VS", "前后", "利弊", "异同")),
    ("timeline", ("历程", "时间线", "里程碑", "发展史", "演进", "路线图", "年代", "沿革")),
    ("process", ("流程", "步骤", "阶段", "路径", "方法", "如何", "实施", "闭环")),
    ("data", ("数据", "增长", "%", "指标", "规模", "统计", "占比", "市场", "营收", "趋势")),
    ("team", ("团队", "成员", "组织", "架构", "人物", "嘉宾")),
    ("quote", ("引言", "观点", "金句", "愿景", "使命", "宣言")),
    ("image", ("案例", "展示", "产品", "作品", "场景", "实景", "图集")),
    ("summary", ("总结", "结论", "回顾", "要点", "启示")),
)

_CATALOG_TYPES = {"outline", "catalog", "directory", "agenda", "toc"}
_SECTION_TYPES = {"transition", "section", "chapter", "divider"}
_COVER_TYPES = {"cover", "title"}
_ENDING_TYPES = {"ending", "thankyou", "thanks", "closing"}


@dataclass
class TemplateLayout:
    layout_id: str
    role: str
    name: str
    pages: List[int]
    html: str
    classes: set = field(default_factory=set)

    def describe(self) -> str:
        label = self.name or ROLE_LABELS.get(self.role, self.role)
        pages = f"，页码 {','.join(str(p) for p in self.pages)}" if self.pages else ""
        return f"- {self.layout_id}（{self.role} · {label}{pages}）"


@dataclass
class SuperTemplate:
    layouts: List[TemplateLayout]
    css: str

    def layout_by_id(self, layout_id: str) -> Optional[TemplateLayout]:
        return next((layout for layout in self.layouts if layout.layout_id == layout_id), None)


# ----------------------------------------------------------------------
# 识别与解析
# ----------------------------------------------------------------------
_LAYOUT_ATTR_RE = re.compile(r"""data-layout\s*=\s*["'][^"']+["']""", re.IGNORECASE)


def is_super_template(html: Optional[str]) -> bool:
    """至少两个 data-layout 版式才算超级模板。先用正则快筛，避免每次都解析 DOM。"""
    if not isinstance(html, str) or len(_LAYOUT_ATTR_RE.findall(html)) < 2:
        return False
    return parse_super_template(html) is not None


def parse_super_template(html: Optional[str]) -> Optional[SuperTemplate]:
    if not isinstance(html, str) or len(_LAYOUT_ATTR_RE.findall(html)) < 2:
        return None
    soup = BeautifulSoup(html, "html.parser")
    layouts: List[TemplateLayout] = []
    seen: set = set()
    for node in soup.find_all(attrs={"data-layout": True}):
        if not isinstance(node, Tag):
            continue
        # 嵌套的 data-layout 只取最外层。
        if node.find_parent(attrs={"data-layout": True}) is not None:
            continue
        layout_id = str(node.get("data-layout") or "").strip()
        if not layout_id or layout_id in seen:
            continue
        seen.add(layout_id)
        role = _normalize_role(node.get("data-layout-role"), layout_id)
        layouts.append(
            TemplateLayout(
                layout_id=layout_id,
                role=role,
                name=str(node.get("data-layout-name") or "").strip(),
                pages=_parse_pages(node.get("data-layout-pages")),
                html=str(node),
                classes=_collect_classes(node),
            )
        )
    if len(layouts) < 2:
        return None
    css = "\n".join(style.get_text() for style in soup.find_all("style"))
    return SuperTemplate(layouts=layouts, css=css)


def _normalize_role(raw: Any, layout_id: str) -> str:
    value = str(raw or "").strip().lower()
    if value in LAYOUT_ROLES:
        return value
    probe = f"{value} {layout_id}".lower()
    tokens = set(re.split(r"[^a-z0-9]+", probe))
    for alias, role in _ROLE_ALIASES:
        # 短别名（end / vs）必须整词命中，避免 "trend" 被当成结尾。
        if (len(alias) <= 3 and alias in tokens) or (len(alias) > 3 and alias in probe):
            return role
    return "content"


def _parse_pages(raw: Any) -> List[int]:
    pages: List[int] = []
    for part in re.split(r"[,，\s]+", str(raw or "")):
        if not part:
            continue
        if "-" in part:
            start, _, end = part.partition("-")
            if start.isdigit() and end.isdigit() and int(start) <= int(end) <= int(start) + 200:
                pages.extend(range(int(start), int(end) + 1))
            continue
        if part.isdigit():
            pages.append(int(part))
    return pages


def _collect_classes(node: Tag) -> set:
    classes: set = set()
    for element in [node, *node.find_all(True)]:
        for name in element.get("class") or []:
            classes.add(name)
        element_id = element.get("id")
        if element_id:
            classes.add(f"#{element_id}")
    return classes


# ----------------------------------------------------------------------
# 版式选择
# ----------------------------------------------------------------------
def page_roles(slide_data: Dict[str, Any], page_number: int, total_pages: int) -> List[str]:
    """按优先级返回本页适合的版式角色。"""
    slide_data = slide_data or {}
    slide_type = str(slide_data.get("slide_type") or slide_data.get("type") or "").strip().lower()
    title = str(slide_data.get("title") or "")

    if page_number == 1 or slide_type in _COVER_TYPES:
        return ["cover"]
    if slide_type in _CATALOG_TYPES or any(word in title for word in ("目录", "大纲", "议程")):
        return ["toc", "content"]
    if slide_type in _SECTION_TYPES:
        return ["section", "quote", "cover"]
    if slide_type in _ENDING_TYPES or (page_number == total_pages and total_pages > 1):
        return ["closing", "summary"]

    text = _slide_text(slide_data)
    roles = [role for role, words in _CONTENT_KEYWORDS if any(word in text for word in words)]
    if slide_type == "conclusion":
        roles.insert(0, "summary")
    roles.append("content")
    return list(dict.fromkeys(roles))


def _slide_text(slide_data: Dict[str, Any]) -> str:
    points = slide_data.get("content_points") or slide_data.get("content") or []
    if isinstance(points, list):
        points = " ".join(str(item) for item in points)
    return f"{slide_data.get('title') or ''} {points}"


def select_layout(
    template: SuperTemplate,
    slide_data: Dict[str, Any],
    page_number: int,
    total_pages: int,
) -> TemplateLayout:
    explicit = [layout for layout in template.layouts if page_number in layout.pages]
    if explicit:
        return explicit[0]

    for role in page_roles(slide_data, page_number, total_pages):
        candidates = [layout for layout in template.layouts if layout.role == role]
        if candidates:
            # 同角色有多个版式时按页码轮换，避免连续页面完全同构。
            return candidates[page_number % len(candidates)]

    body_layouts = [
        layout for layout in template.layouts
        if layout.role not in {"cover", "toc", "section", "closing"}
    ]
    pool = body_layouts or template.layouts
    return pool[page_number % len(pool)]


# ----------------------------------------------------------------------
# 单页生成用的模板上下文
# ----------------------------------------------------------------------
def build_page_guidance(
    template_html: str,
    slide_data: Dict[str, Any],
    page_number: int,
    total_pages: int,
) -> Optional[str]:
    """超级模板返回「本页用哪个版式」的说明；普通模板返回 None。"""
    template = parse_super_template(template_html)
    if template is None:
        return None
    layout = select_layout(template, slide_data, page_number, total_pages)
    catalog = "\n".join(item.describe() for item in template.layouts)
    label = layout.name or ROLE_LABELS.get(layout.role, layout.role)
    return f"""**超级模板 · 版式选择**
模板是一组共享配色、字体与组件的多版式母版，共 {len(template.layouts)} 个版式：
{catalog}

本页推荐版式：`{layout.layout_id}`（{label}）。以它的分区、锚点、字体层级和装饰母题为骨架构图；内容关系明显更适合其他版式时可以换用，但继续使用同一套 `:root` 变量和公共组件。
- 输出单页：根容器即 1280×720 画布，不输出 deck-wrapper、slide-frame 或其他版式。
- 版式中的示例文案、示例数据和示例人名只示意排版，全部替换为本页内容，不得出现在页面上。
- 模板内已有的真实图片（img src / background-image 为 http 链接）属于主题氛围图，可作装饰或背景沿用；与本页内容不符时不要当作内容配图。"""


def build_page_template_html(
    template_html: str,
    slide_data: Dict[str, Any],
    page_number: int,
    total_pages: int,
) -> str:
    """模板过大时只保留共享样式与推荐版式，其余情况原样返回。"""
    if not isinstance(template_html, str) or len(template_html) <= FULL_TEMPLATE_PROMPT_LIMIT:
        return template_html
    template = parse_super_template(template_html)
    if template is None:
        return template_html
    layout = select_layout(template, slide_data, page_number, total_pages)
    css = filter_css_for_classes(template.css, layout.classes)
    return (
        "<!-- 超级模板节选：共享样式 + 本页推荐版式；完整版式目录见下方说明 -->\n"
        f"<style>\n{css}\n</style>\n{layout.html}"
    )


_GLOBAL_SELECTOR_RE = re.compile(r"(^|[\s,>+~(])(:root|\*|html|body)(?=$|[\s,:>+~.\[{)])")


def filter_css_for_classes(css: str, classes: set) -> str:
    """粗粒度 CSS 裁剪：保留全局规则、@font-face 等，以及引用到已用类名的规则。"""
    kept: List[str] = []
    for prelude, block in _iter_css_rules(css or ""):
        head = prelude.strip()
        lowered = head.lower()
        if lowered.startswith("@media print"):
            continue
        if lowered.startswith("@media") or lowered.startswith("@supports"):
            inner = filter_css_for_classes(block, classes)
            if inner.strip():
                kept.append(f"{head} {{\n{inner}\n}}")
            continue
        if lowered.startswith("@"):
            kept.append(f"{head} {{{block}}}")
            continue
        tokens = set(re.findall(r"\.([A-Za-z_][\w-]*)", head)) | {
            f"#{name}" for name in re.findall(r"#([A-Za-z_][\w-]*)", head)
        }
        if _GLOBAL_SELECTOR_RE.search(head) or not tokens or tokens & classes:
            kept.append(f"{head} {{{block}}}")
    return "\n".join(kept)


def _iter_css_rules(css: str):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    index, length = 0, len(css)
    while index < length:
        open_at = css.find("{", index)
        if open_at < 0:
            break
        prelude = css[index:open_at]
        # @import / @charset 这类没有块的语句会出现在 prelude 前面，单独保留。
        while ";" in prelude and prelude.strip().startswith("@"):
            statement, _, prelude = prelude.partition(";")
            yield statement.strip(), ""
        depth, cursor = 1, open_at + 1
        while cursor < length and depth:
            if css[cursor] == "{":
                depth += 1
            elif css[cursor] == "}":
                depth -= 1
            cursor += 1
        yield prelude, css[open_at + 1: cursor - 1]
        index = cursor


# ----------------------------------------------------------------------
# 生成结果收尾：截断修复 + 配图回填
# ----------------------------------------------------------------------
def repair_truncated_template(html: str) -> str:
    """模型输出被截断时，丢掉最后一个不完整的版式，让文档仍可解析。"""
    if not isinstance(html, str) or "</html>" in html.lower():
        return html
    last_section = html.rfind("</section>")
    if last_section < 0:
        return html
    trimmed = html[: last_section + len("</section>")]
    return trimmed + "\n</main>\n</body>\n</html>"


ImageGenerateFn = Callable[..., Awaitable[Any]]
StatusFn = Callable[[str], Awaitable[None]]

_IMAGE_SLOT_ATTRS = ("data-image-prompt", "data-bg-image-prompt")
_PLACEHOLDER_BG = "linear-gradient(135deg, rgba(127,127,127,0.20), rgba(127,127,127,0.06))"


def count_image_slots(html: str) -> int:
    if not isinstance(html, str) or "image-prompt" not in html:
        return 0
    soup = BeautifulSoup(html, "html.parser")
    return len(_image_slots(soup))


def _image_slots(soup: BeautifulSoup) -> List[Tuple[Tag, str]]:
    slots: List[Tuple[Tag, str]] = []
    for attr in _IMAGE_SLOT_ATTRS:
        for node in soup.find_all(attrs={attr: True}):
            slots.append((node, attr))
    return slots


def _parse_size(raw: Any) -> Tuple[Optional[int], Optional[int]]:
    match = re.match(r"\s*(\d{2,5})\s*[x×*]\s*(\d{2,5})\s*$", str(raw or ""))
    if not match:
        return None, None
    return int(match.group(1)), int(match.group(2))


async def fill_image_slots(
    html: str,
    generate: Optional[ImageGenerateFn],
    *,
    max_images: int = MAX_TEMPLATE_IMAGES,
    on_status: Optional[StatusFn] = None,
) -> Tuple[str, Dict[str, int]]:
    """生成并回填配图槽位。

    ``generate(prompt, width=, height=, description=)`` 返回带 ``url`` 属性的对象；
    为 None（未开启 AI 生图）或失败时，槽位会降级为中性色块，保证版面不塌。
    """
    stats = {"slots": 0, "generated": 0, "failed": 0, "skipped": 0}
    if not isinstance(html, str) or "image-prompt" not in html:
        return html, stats

    soup = BeautifulSoup(html, "html.parser")
    slots = _image_slots(soup)
    stats["slots"] = len(slots)
    if not slots:
        return html, stats

    planned = slots[:max_images] if generate is not None else []
    semaphore = asyncio.Semaphore(IMAGE_CONCURRENCY)
    done = 0

    async def run(index: int, node: Tag, attr: str) -> Optional[str]:
        nonlocal done
        prompt = str(node.get(attr) or "").strip()
        if not prompt:
            return None
        width, height = _parse_size(node.get("data-image-size"))
        async with semaphore:
            try:
                image = await generate(  # type: ignore[misc]
                    prompt,
                    width=width,
                    height=height,
                    description=str(node.get("alt") or node.get("aria-label") or "")[:200],
                    context_html=html,
                )
                url = getattr(image, "url", None) or (image.get("url") if isinstance(image, dict) else None)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Template image slot %s failed: %s", index, exc)
                url = None
        done += 1
        if on_status is not None:
            await on_status(f"正在生成模板配图 {done}/{len(planned)}…")
        return url

    if planned and on_status is not None:
        await on_status(f"正在生成模板配图 0/{len(planned)}…")
    urls = await asyncio.gather(*(run(i, node, attr) for i, (node, attr) in enumerate(planned)))

    for index, (node, attr) in enumerate(slots):
        url = urls[index] if index < len(urls) else None
        if url:
            _apply_image(node, attr, url)
            stats["generated"] += 1
        else:
            _apply_placeholder(soup, node, attr)
            stats["failed" if index < len(planned) else "skipped"] += 1

    return str(soup), stats


def _apply_image(node: Tag, attr: str, url: str) -> None:
    node.attrs.pop(attr, None)
    node.attrs.pop("data-image-size", None)
    node["data-template-image"] = "ai"
    if attr == "data-image-prompt" and node.name == "img":
        node["src"] = url
        return
    style = str(node.get("style") or "").strip().rstrip(";")
    additions = f"background-image:url('{url}');background-size:cover;background-position:center"
    node["style"] = f"{style};{additions}" if style else additions


def _apply_placeholder(soup: BeautifulSoup, node: Tag, attr: str) -> None:
    node.attrs.pop(attr, None)
    node.attrs.pop("data-image-size", None)
    if node.name == "img":
        block = soup.new_tag("div")
        for key, value in node.attrs.items():
            if key not in {"src", "srcset", "alt", "loading", "decoding"}:
                block[key] = value
        if node.get("alt"):
            block["aria-label"] = node["alt"]
            block["role"] = "img"
        node.replace_with(block)
        node = block
    style = str(node.get("style") or "").strip().rstrip(";")
    node["style"] = f"{style};background:{_PLACEHOLDER_BG}" if style else f"background:{_PLACEHOLDER_BG}"
    node["data-image-placeholder"] = "true"


async def finalize_super_template(
    html: str,
    image_generator: Any = None,
    *,
    on_status: Optional[StatusFn] = None,
) -> Tuple[str, Dict[str, int]]:
    """截断修复 + 配图回填。image_generator 需提供 ``generate(prompt, width=, height=, description=)``。"""
    html = repair_truncated_template(html)
    generate = getattr(image_generator, "generate", None) if image_generator is not None else None
    limit = MAX_TEMPLATE_IMAGES
    if image_generator is not None:
        limit = min(limit, int(getattr(image_generator, "max_images", limit) or limit))
    return await fill_image_slots(html, generate, max_images=limit, on_status=on_status)


def normalize_template_kind(value: Any) -> str:
    return TEMPLATE_KIND_SUPER if str(value or "").strip().lower() == TEMPLATE_KIND_SUPER else TEMPLATE_KIND_SINGLE


def with_super_tag(tags: Optional[Sequence[str]]) -> List[str]:
    result = [str(tag) for tag in (tags or []) if tag]
    if SUPER_TEMPLATE_TAG not in result:
        result.append(SUPER_TEMPLATE_TAG)
    return result


async def template_image_generator(user_id: Optional[int]) -> Any:
    """按用户配置创建配图生成器；未开启 AI 生图时返回 None。"""
    try:
        from ..slide.edit_agent.images import AgentImageGenerator

        generator = await AgentImageGenerator.for_user(user_id)
    except Exception:  # noqa: BLE001
        logger.warning("Template image generator unavailable", exc_info=True)
        return None
    if generator is not None:
        generator.max_images = MAX_TEMPLATE_IMAGES
    return generator
