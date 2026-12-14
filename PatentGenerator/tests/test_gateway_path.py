from __future__ import annotations

import json

import httpx
import pytest
from pydantic import BaseModel

from latex2disclosure.agents.base import ModelGateway
from latex2disclosure.config import Settings
from latex2disclosure.structured_llm import reset_endpoint_cache


class Out(BaseModel):
    value: int


def _settings(**extra) -> Settings:
    return Settings(L2D_OFFLINE_MODE=False, OPENAI_API_KEY="k", OPENAI_BASE_URL="https://gateway.example.com/v1", **extra)


@pytest.mark.asyncio
async def test_third_party_gateway_goes_straight_to_chat_completions() -> None:
    reset_endpoint_cache()
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"value": 3}'}}]})

    gateway = ModelGateway(_settings(), transport=httpx.MockTransport(handler))
    result = await gateway.structured(model="m", output_type=Out, system_prompt="p", payload={"x": 1})

    assert result.value == 3 and len(seen) == 1
    assert str(seen[0].url) == "https://gateway.example.com/v1/chat/completions"
    body = json.loads(seen[0].content)
    assert body["model"] == "m" and body["max_tokens"] == 16_384


@pytest.mark.asyncio
async def test_gateway_retries_rate_limits_instead_of_failing_the_run() -> None:
    reset_endpoint_cache()
    replies = [httpx.Response(429, json={"error": {"message": "busy"}}), httpx.Response(200, json={"choices": [{"message": {"content": '{"value": 4}'}}]})]

    async def no_sleep(_seconds: float) -> None:
        return None

    gateway = ModelGateway(_settings(), transport=httpx.MockTransport(lambda request: replies.pop(0)), sleep=no_sleep)
    result = await gateway.structured(model="m", output_type=Out, system_prompt="p", payload={})
    assert result.value == 4


@pytest.mark.asyncio
async def test_offline_mode_refuses_model_calls() -> None:
    gateway = ModelGateway(Settings(L2D_OFFLINE_MODE=True))
    with pytest.raises(RuntimeError):
        await gateway.structured(model="m", output_type=Out, system_prompt="p", payload={})
