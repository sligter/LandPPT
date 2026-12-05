"""Visual design rules shared by HTML slides and master templates.

The creative principles are the default. The restrained editorial rules are an
opt-in style preset (``ppt_style == "editorial"``): applying them to every
project made all decks look the same regardless of topic or chosen style.
"""

from typing import Any, Dict, Optional

EDITORIAL_STYLE = "editorial"

STYLE_LABELS = {
    "general": "通用（由主题推导视觉方向）",
    "keynote": "发布会",
    EDITORIAL_STYLE: "编辑极简",
    "custom": "自定义",
}

CREATIVE_DESIGN_PRINCIPLES = """**设计原则**
- 优先级：用户明确的风格与要求 > 从主题提炼的视觉主张 > 以下通用原则。
- 视觉主张：从主题提炼一个标志性视觉母题（形状、纹理、光影、线条、材质或排版手法），在标题、背景、分隔和数据呈现中反复变奏，让整套一眼可辨。
- 装饰的标准是「是否属于这个主题」，而不是「有没有装饰」：科技主题的光效与网格、自然主题的有机曲线、金融主题的精密刻度都可以大胆使用；只避免与主题无关、随手套用的效果。
- 构图：用强烈的尺度对比、非对称布局、出血图形、超大数字或标题制造视觉张力，每页焦点明确、动线清楚。
- 色彩与字体：建立有性格的配色，可以是深色底、高饱和强调色或与主题相关的渐变；用色有节制但不怯懦。字重、字号与字距体现主题气质。
- 节奏：整套气质一致、版式多变；封面、章节过渡和结尾是展示视觉主张的高光页，可以更有戏剧性。
- 避免俗套：不每页都套「标题 + 三栏等宽卡片 + 底部总结」，不用千篇一律的蓝紫渐变、成排的线性小图标和无差别的圆角阴影卡片。"""

EDITORIAL_DESIGN_RULES = """**编辑式设计规范**
以国际设计杂志和高端品牌提案为参照：秩序主要来自排版本身，容器和装饰只在有用时出现。

- 层级：先用留白、对齐、字号对比和细分割线区分信息。只有内容本身是彼此独立、需要并列比较的单元（方案、案例、产品、人物）时，才用卡片或底色块划出边界；排版能分清的不加框。并列单元也要分出主次，不排成一排等大等距的格子。
- 构图：在统一的基线网格上做非对称布局，用有张力的字号对比和有意识的负空间引导视线，避免机械居中和平均分布。
- 版式：每页按自身的叙事目的和信息结构设计，焦点明确、动线清楚。整套节奏有变化、气质一致，不反复套用「标题 + 副标题 + 三栏卡片 + 底部总结」。
- 色彩与字体：全套只用一种主色、一种强调色和中性色，字体家族不超过两种。信息区分靠位置和字号，不靠新增颜色、字重或装饰。
- 克制：每个视觉元素都要承担信息表达。用了容器就保持简洁统一，不叠加侧边强调色条、悬浮阴影或渐变底色；不用无意义渐变、发光、玻璃拟态、装饰几何、胶囊标签和成排的线性图标。"""


def design_rules_for(requirements: Optional[Dict[str, Any]]) -> str:
    """Pick the rule set for a project: editorial only when the user chose it."""
    style = str((requirements or {}).get("ppt_style") or "").strip().lower()
    return EDITORIAL_DESIGN_RULES if style == EDITORIAL_STYLE else CREATIVE_DESIGN_PRINCIPLES


def style_label(style: Any) -> str:
    """Human-readable style for prompts; raw ids like "general" read as no direction."""
    value = str(style or "").strip()
    return STYLE_LABELS.get(value.lower(), value)
