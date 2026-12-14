from __future__ import annotations

import json

import httpx
import pytest
from pydantic import BaseModel

from patent_drafter.config import Settings
from patent_drafter.gateway import DraftError, ModelGateway
from patent_drafter.structured_llm import reset_endpoint_cache


class Out(BaseModel):
    value: int


def _gateway(replies: list, sleeps: list[float], seen: list[dict], **settings) -> ModelGateway:
    reset_endpoint_cache()

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    config = Settings(openai_api_key="k", openai_base_url="https://gateway.example.com/v1", call_attempts=3, **settings)
    return ModelGateway(config, sleep=fake_sleep, transport=httpx.MockTransport(handler))


def _ok(content: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})


@pytest.mark.asyncio
async def test_invalid_output_is_retried_with_the_error_fed_back() -> None:
    sleeps: list[float] = []
    seen: list[dict] = []
    gateway = _gateway([_ok('{"value": "not-a-number"}'), _ok('{"value": 7}')], sleeps, seen)

    result = await gateway.structured(output_type=Out, system_prompt="p", payload={"x": 1})

    assert result.value == 7
    assert "结构校验" not in seen[0]["messages"][-1]["content"]
    assert "结构校验" in seen[1]["messages"][-1]["content"]
    assert json.loads(seen[1]["messages"][-1]["content"].split("\n\n")[0]) == {"x": 1}


@pytest.mark.asyncio
async def test_network_errors_are_retried_then_reported_as_draft_error() -> None:
    sleeps: list[float] = []
    seen: list[dict] = []
    gateway = _gateway([httpx.ConnectError("down") for _ in range(3)], sleeps, seen)

    with pytest.raises(DraftError, match="连续 3 次"):
        await gateway.structured(output_type=Out, system_prompt="p", payload={})

    assert len(seen) == 3 and len(sleeps) == 2


@pytest.mark.asyncio
async def test_third_party_gateway_uses_strict_chat_completions() -> None:
    seen: list[dict] = []
    gateway = _gateway([_ok('{"value": 5}')], [], seen)

    result = await gateway.structured(output_type=Out, system_prompt="p", payload={"x": 1})

    assert result.value == 5
    schema = seen[0]["response_format"]["json_schema"]
    assert schema["strict"] is True and schema["schema"]["additionalProperties"] is False
    assert seen[0]["model"] == "gpt-5.5"


@pytest.mark.asyncio
async def test_missing_key_is_a_draft_error() -> None:
    gateway = ModelGateway(Settings(openai_api_key=None))
    with pytest.raises(DraftError):
        await gateway.structured(output_type=Out, system_prompt="p", payload={})
