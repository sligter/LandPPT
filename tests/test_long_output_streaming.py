"""Long-output role completions stream so idle-timeout gateways keep the connection."""

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import openai
import pytest
from openai import AsyncOpenAI

from landppt.ai.providers import OpenAIProvider
from landppt.services.runtime.runtime_provider_service import RuntimeProviderService


def _sse(content):
    base = {"id": "c1", "object": "chat.completion.chunk", "created": 1, "model": "m"}
    chunks = [
        {**base, "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}]},
        {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"


def _completion(content):
    return {
        "id": "c1", "object": "chat.completion", "created": 1, "model": "m",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": "stop"}],
    }


@asynccontextmanager
async def runtime_with(stream_status=200):
    requests = []

    async def handle(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if payload.get("stream"):
            if stream_status != 200:
                return httpx.Response(stream_status, json={"error": {"message": "no sse"}})
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, text=_sse("<html>流式</html>")
            )
        return httpx.Response(200, json=_completion("<html>非流式</html>"))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        async with AsyncOpenAI(
            api_key="test", base_url="https://model.test/v1", http_client=client, max_retries=0
        ) as sdk:
            with patch("openai.AsyncOpenAI", return_value=sdk):
                provider = OpenAIProvider({"model": "m", "use_responses_api": False})
            runtime = RuntimeProviderService(SimpleNamespace(user_id=None))
            runtime._get_role_provider_async = AsyncMock(return_value=(provider, {"model": "m"}))
            runtime._get_user_generation_config = AsyncMock(
                return_value={"temperature": 0.5, "top_p": 0.9}
            )
            yield runtime, requests


@pytest.mark.asyncio
@pytest.mark.parametrize("system_prompt", ["", "你是设计师"])
async def test_text_completion_with_stream_response_uses_streaming_http(system_prompt):
    async with runtime_with() as (runtime, requests):
        response = await runtime._text_completion_for_role(
            "slide_generation", prompt="生成页面", system_prompt=system_prompt,
            stream_response=True,
        )
    assert response.content == "<html>流式</html>"
    assert len(requests) == 1 and requests[0]["stream"] is True
    assert "stream_response" not in requests[0]
    assert requests[0]["messages"][-1]["role"] == "user"


@pytest.mark.asyncio
async def test_text_completion_without_flag_keeps_non_streaming_path():
    async with runtime_with() as (runtime, requests):
        response = await runtime._text_completion_for_role("outline", prompt="短问题")
    assert response.content == "<html>非流式</html>"
    assert len(requests) == 1 and not requests[0].get("stream")


@pytest.mark.asyncio
async def test_stream_rejected_before_first_packet_falls_back_once():
    async with runtime_with(stream_status=400) as (runtime, requests):
        response = await runtime._text_completion_for_role(
            "slide_generation", prompt="生成页面", stream_response=True
        )
    assert response.content == "<html>非流式</html>"
    assert [bool(r.get("stream")) for r in requests] == [True, False]


@pytest.mark.asyncio
async def test_provider_without_native_stream_is_not_requested_twice():
    from landppt.ai.base import AIProvider
    from landppt.ai.streaming_completion import complete_with_stream_fallback

    class NoStreamProvider(AIProvider):
        calls = 0

        async def chat_completion(self, messages, **kwargs):
            NoStreamProvider.calls += 1
            raise ConnectionError("down")

        async def text_completion(self, prompt, **kwargs):
            raise AssertionError("unused")

    with pytest.raises(ConnectionError):
        await complete_with_stream_fallback(NoStreamProvider({"model": "m"}), [])
    assert NoStreamProvider.calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [401, 429])
async def test_auth_and_rate_limit_errors_do_not_fall_back(status):
    async with runtime_with(stream_status=status) as (runtime, requests):
        with pytest.raises(openai.APIStatusError):
            await runtime._text_completion_for_role(
                "slide_generation", prompt="生成页面", stream_response=True
            )
    assert len(requests) == 1
