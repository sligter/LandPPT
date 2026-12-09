"""Providers return the model's real reasoning so agents can show it, and replay it on tool turns."""

import sys
import types

import pytest

from landppt.ai.base import AIMessage, MessageRole
from landppt.ai.providers import (
    AnthropicProvider,
    OpenAIProvider,
    openai_message_reasoning,
    split_think_content,
)
from landppt.services.db_config_service import _build_user_ai_provider_config


def test_split_think_content_keeps_reasoning_instead_of_discarding_it():
    assert split_think_content("<think>先读页面\n再改标题</think>答案") == ("答案", "先读页面\n再改标题")
    assert split_think_content("推理过程</think>答案") == ("答案", "推理过程")
    assert split_think_content("只有答案") == ("只有答案", "")


def test_openai_compatible_reasoning_fields_are_read():
    assert openai_message_reasoning({"reasoning_content": "R1"}) == "R1"
    assert openai_message_reasoning(types.SimpleNamespace(reasoning=None, model_extra={"reasoning": "R2"})) == "R2"
    assert openai_message_reasoning(types.SimpleNamespace(model_extra={})) == ""


class _BareOpenAI(OpenAIProvider):
    def __init__(self):  # noqa: D107 - no client needed
        self.model = "deepseek-reasoner"
        self.config = {}
        self.enable_reasoning = False
        self.reasoning_effort = "medium"


@pytest.mark.asyncio
async def test_openai_chat_completion_returns_reasoning_and_replays_it_on_tool_turns():
    provider = _BareOpenAI()
    message = types.SimpleNamespace(
        content="答案", tool_calls=None, reasoning_content="先想一想", model_extra={}
    )
    response = types.SimpleNamespace(
        model="deepseek-reasoner",
        choices=[types.SimpleNamespace(message=message, finish_reason="stop")],
        usage=None,
    )

    async def create(**kwargs):
        return response

    provider.client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
    )
    provider._build_chat_completions_request = lambda config, messages: {}
    result = await provider._chat_completion_via_chat_completions({}, [])

    assert result.content == "答案"
    assert result.reasoning == "先想一想"
    assert result.reasoning_blocks == [{"type": "reasoning_content", "text": "先想一想"}]

    replay = provider._convert_message_to_openai(
        AIMessage(
            role=MessageRole.ASSISTANT,
            content="",
            tool_calls=[{"id": "c1", "type": "function", "function": {"name": "x", "arguments": "{}"}}],
            reasoning_blocks=result.reasoning_blocks,
        )
    )
    assert replay["reasoning_content"] == "先想一想"


def _anthropic(monkeypatch, model, calls, content):
    class FakeMessages:
        async def create(self, **kwargs):
            calls.append(kwargs)
            return types.SimpleNamespace(
                model=kwargs["model"],
                content=content,
                stop_reason="tool_use",
                usage=types.SimpleNamespace(input_tokens=10, output_tokens=5),
            )

    class FakeAsyncAnthropic:
        def __init__(self, **kwargs):
            self.messages = FakeMessages()

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(AsyncAnthropic=FakeAsyncAnthropic))
    config = _build_user_ai_provider_config(
        {
            "default_ai_provider": "anthropic",
            "anthropic_api_key": "test-key",
            "anthropic_base_url": "https://api.anthropic.com",
            "anthropic_model": model,
            "anthropic_enable_reasoning": True,
            "anthropic_reasoning_effort": "high",
        }
    )
    config.pop("provider_name")
    return AnthropicProvider(config)


@pytest.mark.asyncio
async def test_anthropic_requests_summarized_thinking_and_replays_signed_blocks(monkeypatch):
    calls = []
    content = [
        types.SimpleNamespace(type="thinking", thinking="先定位标题", signature="sig-1"),
        types.SimpleNamespace(type="tool_use", id="t1", name="find", input={"q": "h1"}),
    ]
    provider = _anthropic(monkeypatch, "claude-opus-4-6", calls, content)
    tools = [{"name": "find", "input_schema": {"type": "object"}}]

    result = await provider.chat_completion([AIMessage(role=MessageRole.USER, content="改标题")], tools=tools)

    assert calls[0]["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert "temperature" not in calls[0]
    assert result.reasoning == "先定位标题"
    assert result.reasoning_blocks == [{"type": "thinking", "thinking": "先定位标题", "signature": "sig-1"}]

    assistant = AIMessage(
        role=MessageRole.ASSISTANT,
        content="",
        tool_calls=result.tool_calls,
        reasoning_blocks=result.reasoning_blocks,
    )
    converted = provider._convert_message_to_anthropic(assistant)
    assert converted["content"][0] == {"type": "thinking", "thinking": "先定位标题", "signature": "sig-1"}
    assert converted["content"][1]["type"] == "tool_use"


@pytest.mark.asyncio
async def test_anthropic_older_models_keep_effort_only(monkeypatch):
    calls = []
    provider = _anthropic(
        monkeypatch, "claude-sonnet-4-5", calls, [types.SimpleNamespace(type="text", text="ok")]
    )
    await provider.chat_completion(
        [AIMessage(role=MessageRole.USER, content="hi")],
        tools=[{"name": "noop", "input_schema": {"type": "object"}}],
    )
    assert "thinking" not in calls[0]
    assert calls[0]["output_config"] == {"effort": "high"}


def _chunk(reasoning=None, content=None, tool_calls=None, finish=None, usage=None):
    delta = types.SimpleNamespace(
        reasoning_content=reasoning, content=content, tool_calls=tool_calls, model_extra={}
    )
    return types.SimpleNamespace(
        model="deepseek-reasoner",
        usage=usage,
        choices=[types.SimpleNamespace(index=0, delta=delta, finish_reason=finish)],
    )


def _call_part(index, id=None, name=None, arguments=None):
    return types.SimpleNamespace(
        index=index, id=id, function=types.SimpleNamespace(name=name, arguments=arguments)
    )


class _FakeStream:
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    def __aiter__(self):
        async def gen():
            for chunk in self.chunks:
                yield chunk

        return gen()

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_openai_streams_reasoning_live_and_assembles_tool_calls():
    provider = _BareOpenAI()
    provider.config = {}
    stream = _FakeStream([
        _chunk(reasoning="先读"),
        _chunk(reasoning=" 页面"),
        _chunk(tool_calls=[_call_part(0, id="c1", name="read_", arguments='{"a"')]),
        _chunk(tool_calls=[_call_part(0, name="slide", arguments=": 1}")], finish="tool_calls"),
    ])
    requests = []

    async def create(**kwargs):
        requests.append(kwargs)
        return stream

    provider.client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
    )
    seen = []

    async def on_reasoning(text):
        seen.append(text)

    result = await provider._chat_completion_streaming_reasoning(
        {"model": "deepseek-reasoner", "tools": [{"type": "function"}]}, [], on_reasoning
    )

    assert requests[0]["stream"] is True and requests[0]["tools"]
    assert seen == ["先读", " 页面"]  # whitespace between chunks is preserved
    assert result.reasoning == "先读 页面"
    assert result.tool_calls == [
        {"id": "c1", "type": "function", "function": {"name": "read_slide", "arguments": '{"a": 1}'}}
    ]
    assert stream.closed


@pytest.mark.asyncio
async def test_openai_reasoning_stream_falls_back_when_sse_is_rejected():
    provider = _BareOpenAI()
    calls = []

    async def create(**kwargs):
        calls.append(kwargs)
        if kwargs.get("stream"):
            raise RuntimeError("gateway does not support stream")
        message = types.SimpleNamespace(content="ok", tool_calls=None, model_extra={})
        return types.SimpleNamespace(
            model="m", usage=None,
            choices=[types.SimpleNamespace(message=message, finish_reason="stop")],
        )

    provider.client = types.SimpleNamespace(
        chat=types.SimpleNamespace(completions=types.SimpleNamespace(create=create))
    )

    async def on_reasoning(text):
        pass

    result = await provider._chat_completion_streaming_reasoning({"model": "m"}, [], on_reasoning)
    assert result.content == "ok"
    assert [bool(c.get("stream")) for c in calls] == [True, False]


@pytest.mark.asyncio
async def test_anthropic_streams_thinking_when_asked(monkeypatch):
    final = types.SimpleNamespace(
        model="claude-opus-4-6",
        content=[
            types.SimpleNamespace(type="thinking", thinking="先定位标题", signature="s"),
            types.SimpleNamespace(type="tool_use", id="t1", name="find", input={}),
        ],
        stop_reason="tool_use",
        usage=types.SimpleNamespace(input_tokens=3, output_tokens=2),
    )
    events = [
        types.SimpleNamespace(type="content_block_delta", delta=types.SimpleNamespace(type="thinking_delta", thinking="先定位")),
        types.SimpleNamespace(type="content_block_delta", delta=types.SimpleNamespace(type="thinking_delta", thinking="标题")),
    ]

    class FakeStream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def __aiter__(self):
            async def gen():
                for event in events:
                    yield event

            return gen()

        async def get_final_message(self):
            return final

    class FakeMessages:
        def stream(self, **kwargs):
            return FakeStream()

    class FakeAsyncAnthropic:
        def __init__(self, **kwargs):
            self.messages = FakeMessages()

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(AsyncAnthropic=FakeAsyncAnthropic))
    config = _build_user_ai_provider_config({
        "default_ai_provider": "anthropic", "anthropic_api_key": "k",
        "anthropic_base_url": "https://api.anthropic.com", "anthropic_model": "claude-opus-4-6",
        "anthropic_enable_reasoning": True,
    })
    config.pop("provider_name")
    provider = AnthropicProvider(config)
    seen = []

    async def on_reasoning(text):
        seen.append(text)

    result = await provider.chat_completion(
        [AIMessage(role=MessageRole.USER, content="改标题")],
        tools=[{"name": "find", "input_schema": {"type": "object"}}],
        on_reasoning=on_reasoning,
    )
    assert seen == ["先定位", "标题"]
    assert result.reasoning == "先定位标题"
    assert result.tool_calls[0]["function"]["name"] == "find"
