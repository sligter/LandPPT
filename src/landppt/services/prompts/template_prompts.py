"""
模板生成相关提示词

职责：
- 集中维护 HTML PPT 母版生成的通用约束
- 组装自由模板的项目专属上下文
"""

from typing import Any, Dict, List

from .editorial_design import CREATIVE_DESIGN_PRINCIPLES, design_rules_for, style_label
from .system_prompts import SystemPrompts
from .prompt_utils import apply_page_number_prompt_filter

# How to read a reference slide before drawing a master from it. Distilled from
# the MIT-licensed ref-to-pptx skill (references/reference-analysis.md).
REFERENCE_ANALYSIS_GUIDE = """**拆解参考图**
- 只分析幻灯片本身：照片或样机截图先找出真实页面边界，忽略设备外框、透视、桌面和投影。
- 版心与对齐：内容有效边界、页边距、标题起线、栏缝，哪些元素有意出血或越界。
- 字体层级：标题、正文、注释的字号比例、字重、行距和对齐，以及字体气质（衬线、无衬线、手写等）。
- 配色角色：底色、正文色、主色、强调色分别用在哪里，不只记色值。
- 背景与图片：底面是纯色、渐变、纹理、光斑还是照片；渐变或压暗的方向和范围；图片的裁幅、蒙版、叠色；文字落在哪片安静区域。
- 密度与留白：哪里密、哪里有意留空，留白用来分组、衬托主体还是让视线停顿。
- 重复线索：标题位置、装饰母题、分隔线、页码和章节标记。
- 分三类处理：固定线索（如左上标题、细横线、两种字重）沿用；可调项（栏数、图片数量、模块方向）随新内容变化；原稿身份内容（Logo、人名、机构名、具体文案、数据、内容照片）不描摹不照抄，系统已提供的图片资源 URL 可按说明引用。
- 多张参考时，比较同一角色在不同页的处理，提炼共同规律；只有一张时，重复规律只是推断，母版要能容纳更长或更短的新内容。"""


class TemplatePrompts:
    """模板生成提示词构建器。"""

    @staticmethod
    def build_video_explainer_template_prompt(
        project: Any,
        outline: Dict[str, Any],
        requirements: Dict[str, Any],
    ) -> str:
        slides = outline.get("slides", [])
        topic = getattr(project, "topic", "") or outline.get("title", "")
        style = requirements.get("ppt_style")
        project_context = {
            "主题": topic,
            "受众": requirements.get("target_audience") or requirements.get("custom_audience"),
            "项目说明": requirements.get("description"),
            "用户补充要求": requirements.get("requirements"),
            "风格偏好": style_label(style) if style not in ("general", "custom") else None,
            "画面设计要求": requirements.get("custom_style_prompt"),
        }
        context = "\n".join(f"{label}：{value}" for label, value in project_context.items() if value)
        content_samples = "\n".join(TemplatePrompts.build_outline_slide_lines(slides)) or "（暂无）"
        return f"""为这期讲解 PPT 从头设计一张只在本项目内复用的 HTML 母版。

{context}

逐页大纲：
{TemplatePrompts._build_compact_outline_summary(slides)}
内容摘录：
{content_samples}

{design_rules_for(requirements)}

用户指定的风格和版式优先，再运用上述原则。其余设计从这期内容中推导：选出最能说明主题的对象、证据或关系，构思与之呼应的视觉表达，并把它写入母版的 HTML 结构和 CSS。
按主题决定标题锚点、主视觉与版面分区的关系，以及配色、字体层级、背景和留白。主题差异应体现在母版的版面结构和阅读路径上，避免只换颜色和纹理或默认使用顶部标题加下方图解区。
保留能代表本期的跨页视觉元素，并让内容容器支持证据、引语、图解和其他表述按需变化。装饰应有内容依据，且不能占用正文空间。

画布固定为 1280×720，底部约 15% 留作字幕安全区；标题、正文及关键图形均放在安全区之外。
输出自包含的 HTML 和 CSS，根容器使用 position:relative 和 overflow:hidden。省去页码及无内容作用的徽章、标语。
标题和正文容器分别使用 `{{{{ page_title }}}}` 和 `{{{{ page_content }}}}` 占位，各出现一次，不写示例文案或模板控制语法。
只输出 HTML 代码块。"""

    @staticmethod
    def build_outline_slide_lines(slides: List[Dict[str, Any]]) -> List[str]:
        """从大纲中提取少量摘要行，用于感知内容类型。"""
        slide_lines: List[str] = []
        for idx, slide in enumerate(slides[:3], start=1):
            if not isinstance(slide, dict):
                continue

            title = slide.get("title") or f"第{idx}页"
            slide_type = slide.get("slide_type") or slide.get("type") or ""
            points = slide.get("content_points") or slide.get("content") or []

            if isinstance(points, list):
                points = [str(item) for item in points[:4]]
                points_text = "；".join([item for item in points if item])
            else:
                points_text = str(points)[:120]

            extra = f"（{slide_type}）" if slide_type else ""
            slide_lines.append(f"{idx}. {title}{extra}：{points_text}".strip("："))

        return slide_lines

    # ------------------------------------------------------------------
    # 大纲分析辅助方法
    # ------------------------------------------------------------------

    @staticmethod
    def _build_compact_outline_summary(slides: List[Dict[str, Any]]) -> str:
        """全部幻灯片的紧凑摘要，每页一行：序号. 标题（类型）。"""
        lines: List[str] = []
        for idx, slide in enumerate(slides, start=1):
            if not isinstance(slide, dict):
                continue
            title = slide.get("title") or f"第{idx}页"
            slide_type = slide.get("slide_type") or slide.get("type") or ""
            tag = f"（{slide_type}）" if slide_type else ""
            lines.append(f"{idx}. {title}{tag}")
        return "\n".join(lines) if lines else "(暂无大纲)"

    @staticmethod
    def _build_slide_type_distribution(slides: List[Dict[str, Any]]) -> str:
        """统计页面类型分布，如 '封面1页 / 内容8页 / 结尾1页'。"""
        type_labels = {
            "cover": "封面", "title": "封面",
            "catalog": "目录", "outline": "目录", "directory": "目录", "agenda": "目录",
            "ending": "结尾", "thankyou": "结尾", "conclusion": "结尾",
        }
        counts: Dict[str, int] = {}
        for slide in slides:
            if not isinstance(slide, dict):
                continue
            raw = (slide.get("slide_type") or slide.get("type") or "content").strip().lower()
            label = type_labels.get(raw, "内容")
            counts[label] = counts.get(label, 0) + 1
        if not counts:
            return "暂无"
        return " / ".join(f"{label}{n}页" for label, n in counts.items())

    @staticmethod
    def _build_narrative_arc_summary(slides: List[Dict[str, Any]]) -> str:
        """从幻灯片标题序列推导一句话叙事弧线。"""
        titles = []
        for slide in slides:
            if not isinstance(slide, dict):
                continue
            t = slide.get("title") or ""
            if t:
                titles.append(t)
        if len(titles) <= 2:
            return ""
        mid_count = len(titles) - 2
        mid_preview = "→".join(titles[1:4]) if mid_count <= 3 else f"{'→'.join(titles[1:3])}→…→{titles[-2]}"
        return f"{titles[0]} → {mid_preview} → {titles[-1]}"

    @staticmethod
    def build_free_template_user_prompt(
        project: Any,
        outline: Dict[str, Any],
        confirmed: Dict[str, Any],
    ) -> str:
        """构建自由模板的项目专属需求，提供丰富的项目上下文和创意催化。"""
        slides = outline.get("slides", []) if isinstance(outline, dict) else []

        topic = getattr(project, "topic", "") or outline.get("title") or ""
        scenario = getattr(project, "scenario", "") or confirmed.get("scenario", "")
        target_audience = confirmed.get("target_audience") or ""
        ppt_style = confirmed.get("ppt_style") or ""
        custom_style_prompt = confirmed.get("custom_style_prompt") or ""
        description = confirmed.get("description") or ""
        requirements = confirmed.get("requirements") or ""
        focus_content = confirmed.get("focus_content") or []
        if isinstance(focus_content, list):
            focus_content = "、".join(str(item) for item in focus_content if item)

        prompt_parts = [
            "===== 项目信息 =====",
            f"主题：{topic}" if topic else "",
            f"场景：{scenario}" if scenario else "",
            f"受众：{target_audience}" if target_audience else "",
            f"风格偏好：{style_label(ppt_style)}" if ppt_style else "",
            f"自定义风格补充：{custom_style_prompt}" if custom_style_prompt else "",
            f"项目说明：{description}" if description else "",
            f"内容重点：{focus_content}" if focus_content else "",
            f"补充要求：{requirements}" if requirements else "",
        ]

        prompt_parts.append("")
        prompt_parts.append(
            TemplatePrompts.get_template_atmosphere_prompt_text(
                topic=topic, scenario=scenario,
                target_audience=target_audience, ppt_style=style_label(ppt_style),
            )
        )

        total_pages = len(slides)
        type_dist = TemplatePrompts._build_slide_type_distribution(slides)
        arc = TemplatePrompts._build_narrative_arc_summary(slides)
        compact_outline = TemplatePrompts._build_compact_outline_summary(slides)

        prompt_parts.append("")
        prompt_parts.append("===== 大纲全貌（用于推导内容节奏与视觉密度变化） =====")
        prompt_parts.append(f"总页数：{total_pages}")
        prompt_parts.append(f"页面类型分布：{type_dist}")
        if arc:
            prompt_parts.append(f"叙事弧线：{arc}")
        prompt_parts.append(compact_outline)

        topic_label = topic or "本项目"
        prompt_parts.append("")
        prompt_parts.append("===== 自由模板设计方向 =====")
        prompt_parts.append(
            f"- 这是为「{topic_label}」量身定制的视觉系统，不是换了标题的通用商务皮肤。"
        )
        prompt_parts.append(
            f"- 思考：什么视觉隐喻最能传达「{topic_label}」的本质？将它编码为跨页复现的设计语汇。"
        )
        prompt_parts.append(
            "- 生成一个通用单页母版，不为封面、目录、过渡、内容、标题、结尾分别输出变体。"
        )
        prompt_parts.append(
            "- 如果项目信息不足以建立强方向，从大纲的叙事弧线和内容类型中主动推导视觉主张。"
        )

        prompt = "\n".join([part for part in prompt_parts if part]).strip()
        return apply_page_number_prompt_filter(prompt, confirmed)

    # ------------------------------------------------------------------
    # 角色定义与创意催化
    # ------------------------------------------------------------------

    @staticmethod
    def _get_role_framing() -> str:
        """附带创意方法论的角色定义。"""
        return """你是一位视觉系统设计师，为每个主题建造它专属的视觉世界，而不是给内容套一层通用商务皮肤。

你的设计方法论：
1. 先感受——这个主题让人联想到什么材质、光线、空间气质？
2. 再提炼——从联想中提取可编码为 CSS 的设计语汇：色彩逻辑、字体性格、标志性几何语言、空间节奏。
3. 然后构建——将语汇编织成一套母版系统：稳定的锚点让人安心，灵活的主舞台让内容呼吸。
4. 最后检验——这套系统能否让 10+ 页内容各不相同却一眼同源？

你要交付的是一个**通用单页母版**——一个 HTML 文件中只包含一个可复用的 1280×720 页面模板，形成稳定、可持续复用的视觉系统。"""

    @staticmethod
    def get_template_atmosphere_prompt_text(
        topic: str = "", scenario: str = "",
        target_audience: str = "", ppt_style: str = "",
    ) -> str:
        """根据主题信息动态生成氛围感知问题，引导模型建立情绪基调和视觉隐喻。"""
        parts = ["===== 氛围感知（在写代码前先回答） ====="]

        questions: List[str] = []
        topic_label = topic or "这个主题"
        questions.append(f"如果「{topic_label}」是一个物理空间，它的光线、材质和温度是什么样的？")
        questions.append("这套演示的情绪基调应该是什么？（庄重 / 轻快 / 前卫 / 温暖 / 沉浸 / 其他）")
        questions.append(
            f"什么视觉隐喻最能代表「{topic_label}」的内在逻辑？"
            "（例如：数据流、年轮、星图、积木、水墨、晶格……）"
        )
        questions.append("什么色彩组合能同时传递专业感和这个主题独有的情绪？")
        if scenario:
            questions.append(
                f"在「{scenario}」场景下，演示者和观众之间的关系如何？这种关系应该反映在视觉节奏上吗？"
            )
        if target_audience:
            questions.append(
                f"面向「{target_audience}」，视觉系统应该偏向哪种气质——权威、亲和、激励、沉浸？"
            )

        for i, q in enumerate(questions, 1):
            parts.append(f"{i}. {q}")

        parts.append("")
        parts.append(
            "将你的回答内化为设计决策的依据——不需要在输出中写出答案，"
            "但每一个配色、字体、几何图形和空间关系的选择都应该能追溯到这些问题。"
        )
        return "\n".join(parts)

    # ------------------------------------------------------------------
    # 资源与画布护栏
    # ------------------------------------------------------------------

    @staticmethod
    def get_template_resource_performance_prompt_text() -> str:
        """统一模板生成阶段的资源可达性与性能约束。"""
        return SystemPrompts.get_resource_performance_prompt()

    @staticmethod
    def get_template_annotation_prompt_text() -> str:
        """固定画布与单页母版职责分层提示。"""
        return """
**母版/设计系统骨架**
- 只生成一个 1280×720 的通用页面模板，不输出多页面类型变体。
- 画布根容器负责 `position:relative` 与 1280×720 裁切，整个页面不允许出现滚动条。
- 模板内部建立标题锚点区、主舞台区、编号锚点区三类职责层；编号锚点可以 `absolute` 脱流，也可以嵌入稳定容器。
- 页码结构必须兼容“页码 absolute 脱离文档流 + 内容层预留安全区”的固定画布骨架。
- 如果使用纵向 `flex` 骨架，标题锚点和编号锚点 `flex:none`，主舞台 `flex:1; min-height:0; min-width:0; overflow:hidden`。
- 如果使用 `grid` 骨架，主舞台轨道写成 `minmax(0,1fr)`。
- 所有承载正文的 flex/grid item 显式写 `min-height:0; min-width:0`。
- 主舞台可占满剩余高度，但舞台内的内容模块按内容定高，不被 stretch 成等高空壳。
- 内容较少时的气场靠放大焦点字号、加强主视觉、加大模块间距，而非纵向拉满；内容较多时不能崩坏。
- 类名仅用于说明结构关系，使用 inline style 做等价实现同样有效。
""".strip()

    # ------------------------------------------------------------------
    # 创意与方法
    # ------------------------------------------------------------------

    @staticmethod
    def get_template_generation_creative_prompt_text() -> str:
        """母版创意愿景：标志性母题 + 可复用系统。"""
        return """
**创意愿景——单页母版**
- 在一个 HTML 文件中只输出一个通用页面模板，形成可复用的视觉语言系统。
- 模板需要兼容封面、目录、过渡、内容、标题、结尾等不同实际页面的内容替换，但不要分别生成页面类型变体。
- 从主题内涵中提取视觉隐喻，让配色、几何语言和空间节奏都有「为什么是这样」的理由。
- 标题区是整套系统的签名：用字重、尺度、排版手法和母题元素赋予它辨识度。
- 背景、分隔和留白也是表达的一部分：可以用与主题相关的纹理、光影、几何或图形层营造氛围，但不能遮挡正文。
- 用稳定的标题锚点、主舞台和编号锚点承载不同内容密度，让单个模板在多页复用时仍有空间弹性。
- 聚焦胜于堆叠：一个贯穿全套、充分展开的视觉母题，胜过多个互不相干的装饰效果。
""".strip()

    @staticmethod
    def get_template_generation_method_prompt_text() -> str:
        """模板创作过程，以创意思考驱动而非工程流水线。"""
        return """
**创作过程**
1. 感知 — 阅读项目信息和大纲全貌，感受这个主题的情绪重心、节奏和内在张力。
2. 提炼视觉主张 — 用一句话定义这套母版的灵魂（例如：「用数据流的透明层叠感传递 AI 的理性与可能性」）。
3. 建立设计语汇 — 从视觉主张推导出核心色彩逻辑、字体性格组合、标志性几何语言和空间节奏。
4. 构建系统骨架 — 定义标题锚点、主舞台、编号锚点三类职责层，让单个模板可承载不同页面内容。
5. 设计通用构图 — 平衡标题表达、正文承载和页码安全区，避免只能服务某一种页面类型。
6. 编码落地 — 将以上决策转化为一个完整 HTML/CSS 模板，共享 `:root` 变量和 `<style>` 样式。
""".strip()

    # ------------------------------------------------------------------
    # 技术要求（合并护栏层，避免与系统级约束重复）
    # ------------------------------------------------------------------

    @staticmethod
    def get_template_generation_requirements_prompt_text(
        include_page_numbers: bool = True,
    ) -> str:
        """母版生成技术要求——聚焦实现细节，系统级约束（CDN/画布/overflow）由 SystemPrompts.CACHE_STABLE_PREFIX 覆盖。"""
        placeholders = "`{{{{ page_title }}}}`、`{{{{ page_content }}}}`"
        if include_page_numbers:
            placeholders += "、`{{{{ current_page_number }}}}`、`{{{{ total_page_count }}}}`"

        prompt = f"""
**技术要求**
- 只输出一个 1280×720 的通用页面模板，画布根容器 `position:relative; overflow:hidden`。
- 输出完整 HTML，自包含 `<style>`，优先使用 `:root` 变量。
- 模板内部使用以下占位符：{placeholders}。它们会在渲染时被真实内容替换。
- 不要输出 cover/toc/transition/content/title/ending 等多页面类型变体，不要生成多个 `<section data-slide-type="xxx">`。
- 模板需要包含稳定的标题锚点区、主舞台区和编号锚点区；编号锚点可省略或极简，但不能挤占正文。
- 主舞台需要同时兼容标题页式的大留白和内容页式的信息密度，避免只能服务某一种页面类型。
- **禁止使用模板条件语法**：不要输出 `{{% if %}}` / `{{% endif %}}` / `{{% for %}}` 等 Jinja/模板控制结构。
- **禁止硬编码示例文案**：不要在模板中写入具体标题文字、口号或段落内容。所有会变化的文字必须使用占位符。如需辅助理解，放在 `<!-- 注释 -->` 中。
- 图标优先内联 SVG/CSS/Unicode；图表、公式、代码高亮按需启用。
- 如果使用纵向 `flex` 骨架，标题锚点和编号锚点 `flex:none`，主舞台 `flex:1; min-height:0; min-width:0; overflow:hidden`。
- 如果使用 `grid` 骨架，主舞台轨道写成 `minmax(0,1fr)`。
- 所有承载正文的 flex/grid item 显式写 `min-height:0; min-width:0`。
- 内容页兼容"内容较少时有气场"和"内容较多时不崩坏"；气场靠放大焦点与间距实现，舞台内模块按内容定高，不做纵向 stretch 撑空。
""".strip()
        return apply_page_number_prompt_filter(
            prompt,
            {"include_page_numbers": include_page_numbers},
        )

    # ------------------------------------------------------------------
    # 超级模板（多版式母版组）
    # ------------------------------------------------------------------

    @staticmethod
    def build_outline_layout_plan(slides: List[Dict[str, Any]], max_points_chars: int = 60) -> str:
        """逐页列出大纲，让模型把页面归并到版式并标注 data-layout-pages。"""
        lines: List[str] = []
        for idx, slide in enumerate(slides, start=1):
            if not isinstance(slide, dict):
                continue
            title = slide.get("title") or f"第{idx}页"
            slide_type = slide.get("slide_type") or slide.get("type") or ""
            points = slide.get("content_points") or []
            if isinstance(points, list):
                points_text = "；".join(str(item) for item in points if item)
            else:
                points_text = str(points)
            if len(points_text) > max_points_chars:
                points_text = points_text[: max_points_chars - 1] + "…"
            tag = f"（{slide_type}）" if slide_type else ""
            lines.append(f"{idx}. {title}{tag}" + (f"：{points_text}" if points_text else ""))
        if not lines:
            return TemplatePrompts.default_layout_plan()
        return (
            "逐页大纲：\n" + "\n".join(lines) + "\n\n"
            "把信息关系相近的页面归并到同一版式，通常 6–10 个版式：封面、目录（大纲有目录页时）、"
            "章节过渡（有过渡页时）、结尾各一个；内容页按信息关系（多要点、对比、流程、时间线、数据、图文、引言、团队等）"
            "设计 3–6 个结构明显不同的内容版式。\n"
            "每个版式用 data-layout-pages 标注它服务的页码（逗号分隔），每一页恰好归属一个版式；"
            "示例文案取自这些页面的标题和要点，展示真实内容密度。"
        )

    @staticmethod
    def default_layout_plan(outline_text: str = "") -> str:
        outline_text = (outline_text or "").strip()
        if outline_text:
            return (
                "参考以下大纲或内容样例推导需要的版式（通常 6–10 个），不写 data-layout-pages：\n"
                f"{outline_text[:4000]}\n\n"
                "至少包含封面、目录、章节过渡、结尾，以及覆盖样例中各类信息关系的内容版式；示例文案取自样例。"
            )
        return (
            "没有具体大纲，设计一套通用版式（8–10 个），不写 data-layout-pages：封面 cover、目录 toc、章节过渡 section、"
            "多要点内容 content、对比 comparison、流程或时间线 process/timeline、数据 data、图文 image、引言 quote、结尾 closing。"
            "示例文案贴合用户描述的主题。"
        )

    @staticmethod
    def get_super_template_image_prompt_text(image_capability: Dict[str, Any] = None) -> str:
        if image_capability and image_capability.get("enabled"):
            sizes = "、".join(image_capability.get("sizes") or []) or "1024x1024"
            limit = min(int(image_capability.get("max_images") or 6), 6)
            return f"""**内嵌配图**
系统已接入 AI 生图（可选尺寸：{sizes}），整套模板最多 {limit} 张，优先用在封面主视觉、章节氛围和图文版式。
- 图片写成：`<img data-image-prompt="英文画面描述" data-image-size="宽x高" alt="中文说明" style="width:…;height:…;object-fit:cover">`，不写 src，系统生成后回填。
- 背景图写在容器上：`data-bg-image-prompt="…" data-image-size="…"`。
- 画面描述写清主体、构图与留白方向；全套选定同一种画风，明暗跟随版式底色，色调取自模板主色，主体背景渐隐到底色（系统会自动补上配色约束）；不要求图中出现文字、Logo、水印。
- 尺寸选比例最接近图片容器的一档；容器给出明确宽高。图片要融进版面：主视觉贴边出血或占半幅，边缘用 mask-image 或与底色同色的渐变过渡，压字处叠加遮罩保证对比度；不加厚边框和浓投影。
- 图标、图表、几何装饰继续用内联 SVG/CSS，不占用图片名额。"""
        return """**内嵌配图**
系统未开启 AI 生图：主视觉、插画与图标用内联 SVG 和 CSS 绘制（剪影、几何构成、渐变光斑、纹理等），
与主题呼应且不遮挡文字；不要引用外部图片 URL，不要写 data-image-prompt。"""

    @staticmethod
    def get_super_template_contract_text(include_page_numbers: bool = True) -> str:
        page_number_line = (
            "- 页码锚点（如 `01 / 12`）在所有内容版式中位置一致；封面、目录和结尾可以省略。"
            if include_page_numbers else "- 不显示页码。"
        )
        return f"""**结构契约（必须遵守）**
- 输出完整 HTML 文档；`<head>` 内一个 `<style>`，在 `:root` 定义配色角色、字体栈、字号阶梯和间距变量，所有版式共享这些变量与公共组件类。
- `<body>` 内放 `<main class="deck-wrapper" data-landppt-template-set="英文短名">`，每个版式写成：
  `<section class="slide-frame"><article class="slide-container" data-layout="英文短横线id" data-layout-role="角色" data-layout-name="中文名">…</article></section>`
- data-layout 唯一；data-layout-role 取值：cover / toc / section / content / comparison / timeline / process / data / image / quote / team / summary / closing。
- `.slide-container` 固定 `width:1280px;height:720px;position:relative;overflow:hidden`；`.deck-wrapper` 纵向排列各版式、间距 32px，供预览浏览。
- 主题字体：分别为标题、正文、数字/英文定义字体栈（含中文回退字体），用字重、字号对比和字距建立层级，跨版式一致。
- 关键文字容器加 data-slot（title、subtitle、body、items、caption、metric 等），便于后续替换。
- 每个版式填写简短而有代表性的示例文案，展示真实排版效果；不用 {{{{ }}}} 占位符，不写模板控制语法。
- 不写 `<script>`，不放预览工具栏或导航按钮。
{page_number_line}
- 控制体积：公共样式抽成类复用，单个版式结构精炼，整份文件尽量不超过 30KB，避免输出被截断。"""

    @staticmethod
    def build_super_template_prompt(
        user_prompt: str,
        layout_plan: str,
        image_capability: Dict[str, Any] = None,
        mode_instruction: str = "",
        include_page_numbers: bool = True,
        design_rules: str = CREATIVE_DESIGN_PRINCIPLES,
    ) -> str:
        """超级模板：一个 HTML 文件内含覆盖整套演示所需版式的母版组。"""
        mode_section = f"{mode_instruction.strip()}\n\n" if mode_instruction else ""
        prompt = f"""你是一位视觉系统设计师。请交付一套「超级模板」：一个 HTML 文件内含多套共享同一视觉语言的 1280×720 版式，覆盖整套演示需要的页面类型。
它们要一眼同源（配色、字体、母题、锚点一致），又在版面结构上明显不同（分栏、焦点位置、图文关系、信息密度）。

{mode_section}用户需求：
{user_prompt}

{design_rules}

用户需求优先；在此基础上运用上述原则，并提取参考素材中可复用的风格。

**版式规划**
{layout_plan}

**设计方法**
1. 先从主题提炼一句视觉主张，推导配色角色、字体性格、标志性母题和空间节奏。
2. 定义共享骨架：标题锚点、主舞台、编号锚点在各版式中的规则，以及卡片、标签、分隔线、数字等公共组件。
3. 逐个设计版式：封面与结尾有仪式感并互相呼应；目录体现结构；过渡页留白聚焦；内容版式按信息关系选择构图。
4. 自检：每个版式在 1280×720 内无溢出、无滚动；文字与背景对比清晰；不同版式结构差异明显。

{TemplatePrompts.get_super_template_contract_text(include_page_numbers)}

{TemplatePrompts.get_super_template_image_prompt_text(image_capability)}

直接输出完整 HTML，使用```html```代码块返回，不要附加解释。"""
        return apply_page_number_prompt_filter(
            prompt.strip(),
            {"include_page_numbers": include_page_numbers},
        )

    @staticmethod
    def build_free_super_template_user_prompt(
        project: Any,
        outline: Dict[str, Any],
        confirmed: Dict[str, Any],
    ) -> str:
        """自由超级模板的项目信息部分（版式规划单独给出）。"""
        topic = getattr(project, "topic", "") or (outline or {}).get("title") or ""
        scenario = getattr(project, "scenario", "") or confirmed.get("scenario", "")
        focus_content = confirmed.get("focus_content") or []
        if isinstance(focus_content, list):
            focus_content = "、".join(str(item) for item in focus_content if item)
        ppt_style = confirmed.get("ppt_style") or ""
        fields = [
            ("主题", topic),
            ("场景", scenario),
            ("受众", confirmed.get("target_audience")),
            ("风格偏好", style_label(ppt_style) if ppt_style else ""),
            ("自定义风格补充", confirmed.get("custom_style_prompt")),
            ("项目说明", confirmed.get("description")),
            ("内容重点", focus_content),
            ("补充要求", confirmed.get("requirements")),
        ]
        lines = [f"{label}：{value}" for label, value in fields if value]
        lines.append(f"这是为「{topic or '本项目'}」量身定制的视觉系统，不是换了标题的通用商务皮肤。")
        return apply_page_number_prompt_filter("\n".join(lines), confirmed)

    @staticmethod
    def build_template_generation_prompt(
        user_prompt: str,
        mode_instruction: str = "",
        include_page_numbers: bool = True,
        design_rules: str = CREATIVE_DESIGN_PRINCIPLES,
    ) -> str:
        """组装完整母版生成提示词——创意优先，技术护栏在后。"""
        mode_section = f"{mode_instruction.strip()}\n\n" if mode_instruction else ""
        prompt = f"""
{TemplatePrompts._get_role_framing()}

{mode_section}用户需求：
{user_prompt}

{design_rules}

用户需求优先；在此基础上运用上述原则，并提取参考素材中可复用的风格。

{TemplatePrompts.get_template_generation_creative_prompt_text()}

{TemplatePrompts.get_template_generation_method_prompt_text()}

{TemplatePrompts.get_template_generation_requirements_prompt_text(include_page_numbers=include_page_numbers)}

直接输出完整的单页母版 HTML（只包含一个通用 1280×720 页面模板），使用```html```代码块返回，不要附加解释。
""".strip()
        return apply_page_number_prompt_filter(
            prompt,
            {"include_page_numbers": include_page_numbers},
        )
