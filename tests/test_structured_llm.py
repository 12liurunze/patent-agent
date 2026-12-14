"""Tests for the shared structured-output client (one copy per package, kept identical)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from latex2disclosure import structured_llm as llm

ROOT = Path(__file__).resolve().parents[1]
COPIES = (
    ROOT / "PatentGenerator/latex2disclosure/structured_llm.py",
    ROOT / "PatentReviewer/patent_reviewer/structured_llm.py",
    ROOT / "PatentDrafter/patent_drafter/structured_llm.py",
)


class Item(BaseModel):
    name: str
    note: str | None = None


class Out(BaseModel):
    value: int
    items: list[Item] = []


def ok(content: str, finish: str = "stop") -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish}]})


class Endpoint:
    """Scripted endpoint: each request is answered by the next responder in the list."""

    def __init__(self, *responders):
        self.responders = list(responders)
        self.requests: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        responder = self.responders.pop(0)
        if isinstance(responder, Exception):
            raise responder
        return responder(self.requests[-1]) if callable(responder) else responder


def client(endpoint: Endpoint, sleeps: list[float] | None = None, **options) -> llm.StructuredLLM:
    async def fake_sleep(seconds: float) -> None:
        if sleeps is not None:
            sleeps.append(seconds)

    settings = {"api_key": "k", "base_url": "https://gw.example.com/v1", **options}
    return llm.StructuredLLM(llm.LLMOptions(**settings), transport=httpx.MockTransport(endpoint), sleep=fake_sleep)


@pytest.fixture(autouse=True)
def _fresh_cache():
    llm.reset_endpoint_cache()
    yield
    llm.reset_endpoint_cache()


def test_the_three_copies_are_identical() -> None:
    texts = {path.read_text(encoding="utf-8") for path in COPIES}
    assert len(texts) == 1, "structured_llm.py 的三份副本不一致，请把修改同步到三个包"


async def test_plain_success_sends_strict_schema_and_output_cap() -> None:
    endpoint = Endpoint(ok('{"value": 1, "items": [{"name": "a", "note": null}]}'))
    result = await client(endpoint).call(model="m", output_type=Out, system_prompt="sys", user={"x": 1})
    assert result.value == 1 and result.items[0].name == "a"
    body = endpoint.requests[0]
    schema = body["response_format"]["json_schema"]["schema"]
    assert body["response_format"]["json_schema"]["strict"] is True
    assert schema["additionalProperties"] is False and schema["required"] == ["value", "items"]
    assert "default" not in json.dumps(schema)
    assert body["max_tokens"] == 16_384
    assert body["messages"][0] == {"role": "system", "content": "sys"}


async def test_official_endpoint_uses_max_completion_tokens_only_when_configured() -> None:
    endpoint = Endpoint(ok('{"value": 1}'), ok('{"value": 2}'))
    official = {"base_url": "https://api.openai.com/v1"}
    await client(endpoint, **official).call(model="m", output_type=Out, system_prompt="", user="u")
    assert "max_tokens" not in endpoint.requests[0] and "max_completion_tokens" not in endpoint.requests[0]
    await client(endpoint, max_output_tokens=9000, **official).call(model="m2", output_type=Out, system_prompt="", user="u")
    assert endpoint.requests[1]["max_completion_tokens"] == 9000


async def test_rate_limits_and_server_errors_are_retried_with_backoff() -> None:
    sleeps: list[float] = []
    endpoint = Endpoint(
        httpx.Response(429, headers={"retry-after": "7"}, json={"error": {"message": "slow down"}}),
        httpx.Response(502, text="bad gateway"),
        httpx.ConnectError("reset"),
        ok('{"value": 3}'),
    )
    result = await client(endpoint, sleeps).call(model="m", output_type=Out, system_prompt="", user="u")
    assert result.value == 3
    assert sleeps[0] == 7.0 and len(sleeps) == 3


async def test_gives_up_after_the_configured_attempts() -> None:
    endpoint = Endpoint(*[httpx.Response(503, text="down") for _ in range(3)])
    with pytest.raises(llm.StructuredCallError) as caught:
        await client(endpoint, attempts=3).call(model="m", output_type=Out, system_prompt="", user="u")
    assert caught.value.kind == "exhausted" and "503" in str(caught.value)
    assert len(endpoint.requests) == 3


async def test_auth_and_missing_model_fail_fast() -> None:
    for status, kind in ((401, "auth"), (404, "not_found")):
        endpoint = Endpoint(httpx.Response(status, json={"error": {"message": "nope"}}))
        with pytest.raises(llm.StructuredCallError) as caught:
            await client(endpoint).call(model="m", output_type=Out, system_prompt="", user="u")
        assert caught.value.kind == kind and caught.value.is_configuration_error
        assert len(endpoint.requests) == 1


async def test_rejected_json_schema_falls_back_to_json_object_then_prompt_and_is_remembered() -> None:
    reject = httpx.Response(400, json={"error": {"message": "response_format type json_schema is not supported"}})
    reject_object = httpx.Response(400, json={"error": {"message": "unknown parameter: response_format"}})
    endpoint = Endpoint(reject, reject_object, ok('```json\n{"value": 4}\n```'), ok('{"value": 5}'))
    first = await client(endpoint).call(model="m", output_type=Out, system_prompt="sys", user="u")
    assert first.value == 4
    modes = [body.get("response_format", {}).get("type") for body in endpoint.requests]
    assert modes == ["json_schema", "json_object", None]
    # 降级后的系统提示词里附带 JSON Schema
    assert '"required"' in endpoint.requests[2]["messages"][0]["content"]
    second = await client(endpoint).call(model="m", output_type=Out, system_prompt="sys", user="u")
    assert second.value == 5 and "response_format" not in endpoint.requests[3]


async def test_output_cap_rejected_by_gateway_is_lowered_to_its_limit() -> None:
    reject = httpx.Response(400, json={"error": {"message": "Invalid max_tokens value, the valid range of max_tokens is [1, 8192]"}})
    endpoint = Endpoint(reject, ok('{"value": 6}'))
    result = await client(endpoint).call(model="m", output_type=Out, system_prompt="", user="u")
    assert result.value == 6 and endpoint.requests[1]["max_tokens"] == 8192
    assert endpoint.requests[1]["response_format"]["type"] == "json_schema"


async def test_unsupported_token_parameter_is_swapped_then_dropped() -> None:
    reject = lambda name: httpx.Response(400, json={"error": {"message": f"Unsupported parameter: '{name}'"}})  # noqa: E731
    endpoint = Endpoint(reject("max_tokens"), reject("max_completion_tokens"), ok('{"value": 7}'))
    result = await client(endpoint).call(model="m", output_type=Out, system_prompt="", user="u")
    assert result.value == 7
    assert "max_tokens" in endpoint.requests[0]
    assert "max_completion_tokens" in endpoint.requests[1]
    assert not ({"max_tokens", "max_completion_tokens"} & set(endpoint.requests[2]))


async def test_context_overflow_shrinks_dict_input_and_retries() -> None:
    overflow = httpx.Response(400, json={"error": {"message": "This model's maximum context length is 32768 tokens. Please reduce the length of the messages."}})
    endpoint = Endpoint(overflow, ok('{"value": 8}'))
    payload = {"paper": "论文" * 30_000, "evidence": [{"id": i, "text": "证据" * 50} for i in range(200)]}
    result = await client(endpoint).call(model="m", output_type=Out, system_prompt="", user=payload)
    assert result.value == 8
    first, second = (len(body["messages"][-1]["content"]) for body in endpoint.requests)
    assert second <= first * 0.62
    assert llm.TRUNCATION_MARK in endpoint.requests[1]["messages"][-1]["content"]
    assert endpoint.requests[1]["max_tokens"] <= 32768 // 3


async def test_context_overflow_with_a_fixed_string_is_reported() -> None:
    overflow = httpx.Response(400, json={"error": {"message": "prompt is too long"}})
    endpoint = Endpoint(overflow)
    with pytest.raises(llm.StructuredCallError) as caught:
        await client(endpoint).call(model="m", output_type=Out, system_prompt="", user="x" * 50_000)
    assert caught.value.kind == "context"


async def test_context_overflow_rebuilds_a_callable_prompt_with_a_smaller_budget() -> None:
    overflow = httpx.Response(400, json={"error": {"message": "context_length_exceeded"}})
    endpoint = Endpoint(overflow, ok('{"value": 9}'))
    budgets: list[int] = []

    def build(budget: int) -> str:
        budgets.append(budget)
        return "x" * (budget or 20_000)

    result = await client(endpoint).call(model="m", output_type=Out, system_prompt="", user=build)
    assert result.value == 9 and budgets == [0, 12_000]


async def test_input_budget_is_applied_before_the_first_request() -> None:
    endpoint = Endpoint(ok('{"value": 1}'))
    payload = {"paper": "a" * 50_000, "evidence": [{"text": "b" * 100} for _ in range(300)]}
    await client(endpoint, max_input_chars=20_000).call(model="m", output_type=Out, system_prompt="", user=payload)
    sent = json.loads(endpoint.requests[0]["messages"][-1]["content"])
    assert len(json.dumps(sent, ensure_ascii=False)) <= 20_000
    assert set(sent) == {"paper", "evidence"} and sent["evidence"]


async def test_truncated_output_is_retried_with_a_larger_cap_and_a_note() -> None:
    endpoint = Endpoint(ok('{"value": 1, "items": [{"na', finish="length"), ok('{"value": 2}'))
    result = await client(endpoint, max_output_tokens=4000).call(model="m", output_type=Out, system_prompt="", user="u")
    assert result.value == 2
    assert endpoint.requests[1]["max_tokens"] == 8000
    assert "截断" in endpoint.requests[1]["messages"][-1]["content"]


async def test_length_finish_with_complete_json_is_accepted() -> None:
    endpoint = Endpoint(ok('{"value": 3}', finish="length"))
    result = await client(endpoint).call(model="m", output_type=Out, system_prompt="", user="u")
    assert result.value == 3 and len(endpoint.requests) == 1


async def test_invalid_output_is_retried_with_the_validation_error() -> None:
    endpoint = Endpoint(ok('{"value": "abc"}'), ok('<think>先想一想</think>结果如下：{"value": 10}'))
    result = await client(endpoint).call(model="m", output_type=Out, system_prompt="", user={"x": 1})
    assert result.value == 10
    assert "结构校验" in endpoint.requests[1]["messages"][-1]["content"]


async def test_empty_content_twice_downgrades_the_response_mode() -> None:
    endpoint = Endpoint(ok(""), ok(""), ok('{"value": 11}'))
    result = await client(endpoint).call(model="m", output_type=Out, system_prompt="", user="u")
    assert result.value == 11
    assert endpoint.requests[2]["response_format"]["type"] == "json_object"


async def test_gateway_error_in_a_200_body_is_retried() -> None:
    endpoint = Endpoint(httpx.Response(200, json={"error": {"message": "upstream busy"}}), ok('{"value": 12}'))
    result = await client(endpoint).call(model="m", output_type=Out, system_prompt="", user="u")
    assert result.value == 12


async def test_content_as_a_list_of_parts_is_joined() -> None:
    parts = httpx.Response(200, json={"choices": [{"message": {"content": [{"type": "text", "text": '{"value"'}, {"type": "text", "text": ": 13}"}]}}]})
    result = await client(Endpoint(parts)).call(model="m", output_type=Out, system_prompt="", user="u")
    assert result.value == 13


def test_missing_api_key_is_a_configuration_error() -> None:
    with pytest.raises(llm.StructuredCallError) as caught:
        llm.StructuredLLM(llm.LLMOptions(api_key="", base_url="https://gw.example.com/v1"))
    assert caught.value.kind == "auth"


def test_fit_payload_keeps_structure_and_respects_the_budget() -> None:
    payload = {"title": "标题", "paper": "正文" * 40_000, "evidence": [{"id": f"E{i}", "text": "证据" * 80} for i in range(400)]}
    for budget in (60_000, 20_000, 6_000):
        fitted = llm.fit_payload(payload, budget)
        assert len(json.dumps(fitted, ensure_ascii=False)) <= budget
        assert fitted["title"] == "标题" and fitted["evidence"][0]["id"] == "E0"
    assert llm.fit_payload(payload, 0) is payload
    small = {"a": "b"}
    assert llm.fit_payload(small, 100) is small


def test_strict_schema_keeps_a_field_named_default_and_strips_ref_siblings() -> None:
    from pydantic import Field

    class Inner(BaseModel):
        x: int = 1

    class Weird(BaseModel):
        default: str
        inner: Inner = Field(description="说明")

    schema = llm.strict_json_schema(Weird)
    assert schema["required"] == ["default", "inner"] and "default" in schema["properties"]
    assert schema["properties"]["inner"] == {"$ref": "#/$defs/Inner"}
    assert schema["$defs"]["Inner"]["required"] == ["x"]


async def test_input_budget_covers_the_system_prompt_and_the_schema_in_prompt_mode() -> None:
    endpoint = Endpoint(ok('{"value": 1}'))
    payload = {"paper": "a" * 50_000}
    system = "s" * 5_000
    await client(endpoint, max_input_chars=20_000, response_mode="prompt").call(
        model="m", output_type=Out, system_prompt=system, user=payload,
    )
    total = sum(len(message["content"]) for message in endpoint.requests[0]["messages"])
    assert total <= 20_000
