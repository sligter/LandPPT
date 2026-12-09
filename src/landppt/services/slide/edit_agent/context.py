"""Context-window management for agent tool loops.

Agent runs have no turn limit, so the message list can outgrow the model's window.
Before every model call the manager estimates the prompt size and, past the
compaction threshold, shrinks history in two stages while keeping the
conversation protocol-valid (assistant tool calls stay paired with their results):

1. Older tool observations and long assistant texts are clipped to a short head.
2. If that is not enough, whole older rounds are dropped and a note is added to the
   system prompt. The first user message (the task) and the latest rounds stay intact.

Token counts are estimates (CJK ~1 token/char, other text ~4 chars/token), calibrated
against the prompt token counts providers report back.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

DEFAULT_CONTEXT_WINDOW = 128_000
MIN_CONTEXT_WINDOW = 8_000
MAX_CONTEXT_WINDOW = 2_000_000
DEFAULT_COMPACT_THRESHOLD = 0.75
MIN_COMPACT_THRESHOLD = 0.3
MAX_COMPACT_THRESHOLD = 0.95

_KEEP_RECENT_ROUNDS = 3
_CLIP_OBSERVATION_CHARS = 400
_CLIP_ASSISTANT_CHARS = 1200
_IMAGE_TOKENS = 1_000
_CJK_RE = re.compile(r"[⺀-鿿가-힯豈-﫿＀-￯]")
_DROPPED_NOTE = (
    "\n\n[上下文已压缩：较早的 {rounds} 轮工具调用已省略。当前状态以最近的工具结果为准，"
    "需要旧信息时请重新调用工具读取。]"
)


def coerce_context_window(value: Any) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return DEFAULT_CONTEXT_WINDOW
    return max(MIN_CONTEXT_WINDOW, min(MAX_CONTEXT_WINDOW, number))


def coerce_compact_threshold(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DEFAULT_COMPACT_THRESHOLD
    return max(MIN_COMPACT_THRESHOLD, min(MAX_COMPACT_THRESHOLD, number))


@dataclass
class ContextSettings:
    window_tokens: int = DEFAULT_CONTEXT_WINDOW
    compact_threshold: float = DEFAULT_COMPACT_THRESHOLD

    @classmethod
    def from_values(cls, window: Any = None, threshold: Any = None) -> "ContextSettings":
        return cls(coerce_context_window(window), coerce_compact_threshold(threshold))

    @property
    def budget_tokens(self) -> int:
        return int(self.window_tokens * self.compact_threshold)


def estimate_text_tokens(text: str) -> int:
    if not text:
        return 0
    cjk = len(_CJK_RE.findall(text))
    return cjk + (len(text) - cjk + 3) // 4


def _content_text(content: Any) -> tuple[str, int]:
    """Return (text, image count) for str or multimodal content."""
    if isinstance(content, str):
        return content, 0
    if isinstance(content, list):
        texts, images = [], 0
        for part in content:
            text = getattr(part, "text", None)
            if text is None and isinstance(part, dict):
                text = part.get("text")
            if text:
                texts.append(str(text))
            elif getattr(part, "image_url", None) or (isinstance(part, dict) and part.get("image_url")):
                images += 1
        return "\n".join(texts), images
    return str(content or ""), 0


def estimate_message_tokens(message: Any) -> int:
    text, images = _content_text(getattr(message, "content", ""))
    tokens = estimate_text_tokens(text) + images * _IMAGE_TOKENS + 4
    calls = getattr(message, "tool_calls", None)
    if calls:
        tokens += estimate_text_tokens(json.dumps(calls, ensure_ascii=False))
    for block in getattr(message, "reasoning_blocks", None) or []:
        tokens += estimate_text_tokens(str(block.get("thinking") or block.get("text") or ""))
    return tokens


def _role(message: Any) -> str:
    role = getattr(message, "role", "")
    return str(getattr(role, "value", role))


def is_observation(message: Any) -> bool:
    """Tool results: native tool messages or text-protocol result messages."""
    role = _role(message)
    if role == "tool":
        return True
    if role != "user" or not isinstance(getattr(message, "content", None), str):
        return False
    content = message.content.lstrip()
    return content.startswith("Tool result:") or content.startswith('{"tool_result"')


class ContextManager:
    def __init__(self, settings: Optional[ContextSettings] = None):
        self.settings = settings or ContextSettings()
        self.compactions = 0
        self.dropped_rounds = 0
        self.last_estimate = 0
        self.last_reported: Optional[int] = None
        self._ratio = 1.0

    # -- measurement ---------------------------------------------------
    def estimate(self, messages: List[Any]) -> int:
        raw = sum(estimate_message_tokens(message) for message in messages)
        return int(raw * self._ratio)

    def observe_usage(self, usage: Any, estimated: int) -> None:
        """Calibrate the estimate with the provider's reported prompt tokens."""
        prompt = None
        if isinstance(usage, dict):
            prompt = usage.get("prompt_tokens") or usage.get("input_tokens")
        try:
            prompt = int(prompt or 0)
        except (TypeError, ValueError):
            prompt = 0
        if prompt <= 0 or estimated <= 0:
            return
        self.last_reported = prompt
        raw = estimated / self._ratio if self._ratio else estimated
        if raw > 0:
            # Smooth to avoid jumps from one unusual turn.
            self._ratio = max(0.3, min(3.0, 0.5 * self._ratio + 0.5 * (prompt / raw)))

    def snapshot(self) -> Dict[str, Any]:
        used = self.last_reported or self.last_estimate
        window = self.settings.window_tokens
        return {
            "usedTokens": used,
            "estimatedTokens": self.last_estimate,
            "reportedTokens": self.last_reported,
            "windowTokens": window,
            "compactThreshold": self.settings.compact_threshold,
            "percent": round(min(100.0, used * 100.0 / window), 1) if window else 0.0,
            "compactions": self.compactions,
            "droppedRounds": self.dropped_rounds,
        }

    # -- compaction ----------------------------------------------------
    def prepare(self, messages: List[Any]) -> Optional[Dict[str, Any]]:
        """Compact ``messages`` in place when over budget. Returns a report when it did."""
        before = self.estimate(messages)
        self.last_estimate = before
        budget = self.settings.budget_tokens
        if before <= budget:
            return None

        head = _head_length(messages)
        cut = _recent_cut(messages, head, _KEEP_RECENT_ROUNDS)
        # Replayed reasoning is only valid on an unedited history; drop it once we edit.
        for message in messages:
            if getattr(message, "reasoning_blocks", None):
                message.reasoning_blocks = None

        for index in range(head, cut):
            _clip_message(messages[index])
        after = self.estimate(messages)
        stage = 1

        rounds = 0
        while after > budget:
            cut = _recent_cut(messages, head, _KEEP_RECENT_ROUNDS)
            end = _first_round_end(messages, head, cut)
            if end is None:
                break
            del messages[head:end]
            rounds += 1
            after = self.estimate(messages)
            stage = 2

        if after > budget:
            # Even the latest rounds are too large: clip everything after the task.
            for index in range(head, len(messages)):
                _clip_message(messages[index], observation_chars=4000, assistant_chars=4000)
            after = self.estimate(messages)
            stage = 3

        if rounds:
            self.dropped_rounds += rounds
            _note_dropped_rounds(messages, self.dropped_rounds)
            after = self.estimate(messages)
        self.compactions += 1
        self.last_estimate = after
        return {"stage": stage, "beforeTokens": before, "afterTokens": after, "droppedRounds": rounds}


def _head_length(messages: List[Any]) -> int:
    """System messages plus the first user message (the task) are never compacted."""
    index = 0
    while index < len(messages) and _role(messages[index]) == "system":
        index += 1
    if index < len(messages) and _role(messages[index]) == "user":
        index += 1
    return index


def _round_starts(messages: List[Any], head: int) -> List[int]:
    return [index for index in range(head, len(messages)) if _role(messages[index]) == "assistant"]


def _recent_cut(messages: List[Any], head: int, keep_rounds: int) -> int:
    starts = _round_starts(messages, head)
    if len(starts) <= keep_rounds:
        return head
    return starts[-keep_rounds]


def _first_round_end(messages: List[Any], head: int, cut: int) -> Optional[int]:
    """End index of the oldest droppable round (an assistant turn plus what follows it)."""
    if cut <= head:
        return None
    starts = [index for index in _round_starts(messages, head) if index < cut]
    if not starts:
        # Only non-assistant messages (e.g. old chat history) before the cut.
        return cut if cut > head else None
    first = starts[0]
    if first > head:
        return first  # drop leading non-assistant messages first
    following = [index for index in _round_starts(messages, head) if index > first]
    return following[0] if following and following[0] <= cut else cut


def _clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}…[已压缩，原长 {len(text)} 字；需要时请重新调用工具读取]"


def _clip_message(message: Any, *, observation_chars: int = _CLIP_OBSERVATION_CHARS,
                  assistant_chars: int = _CLIP_ASSISTANT_CHARS) -> None:
    content = getattr(message, "content", None)
    if not isinstance(content, str):
        return
    if is_observation(message):
        message.content = _clip(content, observation_chars)
    elif _role(message) == "assistant":
        message.content = _clip(content, assistant_chars)


def _note_dropped_rounds(messages: List[Any], total_rounds: int) -> None:
    for message in messages:
        if _role(message) == "system" and isinstance(message.content, str):
            base = re.sub(r"\n\n\[上下文已压缩：[^\]]*\]$", "", message.content)
            message.content = base + _DROPPED_NOTE.format(rounds=total_rounds)
            return
