"""Shared rules for projects planned as illustrated video scenes."""

import re
from html.parser import HTMLParser
from typing import Any, Literal, Mapping, Sequence

ContentMode = Literal["presentation", "video_explainer"]
VIDEO_EXPLAINER = "video_explainer"
MIN_VIDEO_EXPLAINER_PAGES = 3
VIDEO_EXPLAINER_PAGE_COUNT_ERROR = "技术图解至少需要封面、正文和结论三页"
VIDEO_OPENING_AND_CONCLUSION_RULE = (
    '第 1 页为独立首页，slide_type 必须为 "title"。用标题点明本期主题或核心问题，'
    '在 description 用简短副标题说明观众会得到什么判断，用具体场景引入问题，机制留在后续正文。'
    '中间各页的 slide_type 必须为 "content"，沿同一个例子讲清问题、机制和证据。'
    '最后一页为独立结论页，slide_type 必须为 "conclusion"。标题直接回答首页问题，'
    '要点归纳正文已说明的证据与适用边界。封面和结论页都计入总页数，整套至少三页。'
    '省略目录、转场和致谢页。'
)


def video_explainer_has_page_budget(
    mode: str, *, fixed_pages: int | None, max_pages: int | None
) -> bool:
    limit = {"fixed": fixed_pages, "custom_range": max_pages}.get(mode)
    return limit is None or limit >= MIN_VIDEO_EXPLAINER_PAGES


def is_video_explainer(requirements: Mapping[str, Any] | None) -> bool:
    return bool(requirements and requirements.get("content_mode") == VIDEO_EXPLAINER)


class _CueLabels(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.labels: dict[int, str] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        fields = dict(attrs)
        step, label = fields.get("data-video-step"), fields.get("data-video-cue")
        if step is not None and step in {"1", "2", "3", "4"}:
            step_number = int(step)
            if label and label.strip():
                self.labels[step_number] = self.labels.get(step_number) or label.strip()[:80]
            else:
                self.labels.setdefault(step_number, "")


def _video_steps(html: str) -> dict[int, str]:
    parser = _CueLabels()
    parser.feed(html)
    return dict(sorted(parser.labels.items()))


def video_cue_labels(html: str) -> list[str]:
    return [label for label in _video_steps(html).values() if label]


def _cue_text(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def build_reveal_schedule(
    html: str, cues: Sequence[tuple[int, str]], duration_ms: int
) -> dict[int, int]:
    """Match steps to spoken cue starts, with evenly spaced timing when a cue is missing."""
    steps = _video_steps(html)
    if not steps or duration_ms <= 0:
        return {}
    spoken_cues = tuple(sorted((start, _cue_text(text)) for start, text in cues))
    spacing = min(350, duration_ms // (len(steps) + 1))
    schedule: dict[int, int] = {}
    earliest = 0
    for index, (step, label) in enumerate(steps.items()):
        phrase = _cue_text(label)
        latest = duration_ms - (len(steps) - index) * spacing
        fallback = duration_ms * index // len(steps)
        matched = next(
            (start for start, text in spoken_cues if earliest <= start <= latest and phrase and phrase in text),
            fallback,
        )
        schedule[step] = min(max(matched, earliest), latest)
        earliest = schedule[step] + spacing
    return schedule
