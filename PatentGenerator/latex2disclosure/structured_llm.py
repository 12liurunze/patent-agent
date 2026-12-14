"""Structured JSON calls against OpenAI-compatible Chat Completions endpoints.

本文件在三个包中各有一份完全相同的副本：
  PatentGenerator/latex2disclosure/structured_llm.py
  PatentReviewer/patent_reviewer/structured_llm.py
  PatentDrafter/patent_drafter/structured_llm.py
根目录 tests/test_patentclaw.py 校验三份一致；修改时请同步复制到另外两处。

处理真实端点上常见的情况：
- 限流、5xx、超时、网络中断：按 Retry-After 或指数退避重试；
- 端点不支持 json_schema（或 strict）：自动降级为 json_object，再降级为“提示词约束 + 本地校验”；
- 输出长度参数名或上限不被接受（max_tokens / max_completion_tokens）：按错误信息调整；
- 输入超过上下文：按预算裁剪输入后重试（dict 输入或可按预算重建的输入）；
- 输出被截断（finish_reason=length）、夹带 Markdown 代码块或 <think> 推理、结构校验失败：带上错误说明重试。
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypeVar, Union

import httpx
from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

# 用户消息：固定字符串；dict（自动按预算裁剪）；或接收字符预算、返回字符串的函数（预算为 0 表示不限）。
UserContent = Union[str, dict, Callable[[int], str]]

RESPONSE_MODES = ("json_schema", "json_object", "prompt")
RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 520, 521, 522, 523, 524, 529}
OUTPUT_TOKEN_CEILING = 65_536
MIN_INPUT_BUDGET = 4_000
TRUNCATION_MARK = "…[已按上下文预算截断]"

_CONTEXT_PATTERNS = (
    "context length", "context_length", "context window", "maximum context", "context size",
    "too many tokens", "prompt is too long", "input is too long", "too long", "reduce the length",
    "input length", "max_model_len", "exceeds the model", "tokens exceed", "token limit",
    "上下文", "超出最大", "输入过长", "长度超",
)
_FORMAT_PATTERNS = ("response_format", "json_schema", "json schema", "strict", "schema", "json_object", "structured")
_TOKEN_PARAMS = ("max_completion_tokens", "max_tokens", "max_output_tokens")


class StructuredCallError(RuntimeError):
    """A structured model call failed for good.

    kind: auth | not_found | context | bad_request | exhausted
    """

    def __init__(self, message: str, *, kind: str = "exhausted"):
        super().__init__(message)
        self.kind = kind

    @property
    def is_configuration_error(self) -> bool:
        return self.kind in {"auth", "not_found"}


@dataclass
class LLMOptions:
    api_key: str
    base_url: str
    user_agent: str | None = None
    timeout_seconds: float = 300.0
    # 网络错误、限流、空输出、截断和结构校验失败合计的最大尝试次数
    attempts: int = 4
    # None：OpenAI 官方端点不发送（由服务端取模型上限），其他端点发送 16384；0：从不发送
    max_output_tokens: int | None = None
    # auto | json_schema | json_object | prompt
    response_mode: str = "auto"
    # dict / 函数输入的字符预算，0 表示不限
    max_input_chars: int = 0


# 同一端点 + 模型在一次进程内只需摸索一次：降级后的输出模式与输出长度参数
_MODE_CACHE: dict[tuple[str, str], str] = {}
_TOKEN_CACHE: dict[tuple[str, str], tuple[str, int]] = {}


def reset_endpoint_cache() -> None:
    _MODE_CACHE.clear()
    _TOKEN_CACHE.clear()


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Pydantic schema in the subset that strict structured-output gateways accept."""

    schema = model.model_json_schema()

    def visit(node: Any) -> Any:
        if isinstance(node, list):
            return [visit(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return {"$ref": node["$ref"]}
        result: dict[str, Any] = {}
        for key, value in node.items():
            if key == "default":
                continue
            if key in {"properties", "$defs"} and isinstance(value, dict):
                result[key] = {name: visit(child) for name, child in value.items()}
            else:
                result[key] = visit(value)
        if result.get("type") == "object":
            result["additionalProperties"] = False
            properties = result.get("properties")
            result["required"] = list(properties) if isinstance(properties, dict) else []
        return result

    return visit(schema)


def extract_json(text: str) -> Any:
    """Parse a JSON object from model text that may carry fences, prose or <think> blocks."""

    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S | re.I).strip()
    candidates = [cleaned]
    candidates += [match.strip() for match in re.findall(r"```(?:json|JSON)?\s*(.*?)```", cleaned, flags=re.S)]
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if 0 <= start < end:
        candidates.append(cleaned[start:end + 1])
    for candidate in candidates:
        if not candidate:
            continue
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    raise ValueError(f"模型输出不是合法的 JSON：{cleaned[:200]!r}")


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False))


def _capped(value: Any, string_cap: int, list_fraction: float, min_items: int) -> Any:
    if isinstance(value, str):
        if len(value) > string_cap:
            return value[:string_cap] + TRUNCATION_MARK
        return value
    if isinstance(value, list):
        keep = len(value)
        if list_fraction < 1.0 and len(value) > min_items:
            keep = max(min_items, int(len(value) * list_fraction + 0.999))
        return [_capped(item, string_cap, list_fraction, min_items) for item in value[:keep]]
    if isinstance(value, dict):
        return {key: _capped(item, string_cap, list_fraction, min_items) for key, item in value.items()}
    return value


def _longest_string(value: Any) -> int:
    if isinstance(value, str):
        return len(value)
    if isinstance(value, list):
        return max((_longest_string(item) for item in value), default=0)
    if isinstance(value, dict):
        return max((_longest_string(item) for item in value.values()), default=0)
    return 0


def fit_payload(data: dict, max_chars: int) -> dict:
    """Shrink a JSON payload to about max_chars serialized characters.

    先截断超长字符串（如论文全文），不够再按比例保留各列表的前部（证据清单已按相关性排序），
    最后把所有字符串压到 300 字。键和结构不变，被截断处带有明确标记。
    """

    if max_chars <= 0 or _size(data) <= max_chars:
        return data
    data = copy.deepcopy(data)

    def search(make: Callable[[float], Any], low: float, high: float, steps: int = 18) -> Any:
        # 找到满足预算的最宽松参数（size 随参数单调递增）
        best = make(low)
        if _size(best) > max_chars:
            return best
        for _ in range(steps):
            middle = (low + high) / 2
            candidate = make(middle)
            if _size(candidate) <= max_chars:
                best, low = candidate, middle
            else:
                high = middle
        return best

    longest = _longest_string(data)
    stage = search(lambda cap: _capped(data, int(cap), 1.0, 0), 2_000, max(2_000, longest))
    if _size(stage) <= max_chars:
        return stage
    stage = search(lambda fraction: _capped(stage, 2_000, fraction, 3), 0.0, 1.0)
    if _size(stage) <= max_chars:
        return stage
    return search(lambda cap: _capped(stage, int(cap), 0.0, 3), 300, 2_000)


def _error_text(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:1_000]
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        parts = [str(error.get(key) or "") for key in ("message", "code", "type", "param")]
        return " ".join(part for part in parts if part)[:1_000]
    if isinstance(error, str):
        return error[:1_000]
    return json.dumps(body, ensure_ascii=False)[:1_000]


def _mentions(text: str, patterns: tuple[str, ...]) -> bool:
    lowered = text.lower()
    return any(pattern in lowered for pattern in patterns)


def _is_token_param_error(text: str) -> bool:
    lowered = text.lower()
    return any(name in lowered for name in _TOKEN_PARAMS) and not _mentions(text, ("context length", "maximum context", "context window"))


def _token_limit_from(text: str, current: int) -> int | None:
    numbers = [int(value) for value in re.findall(r"\d{3,7}", text)]
    candidates = [value for value in numbers if 256 <= value < current]
    return max(candidates) if candidates else None


def _context_limit_from(text: str) -> int | None:
    match = re.search(r"(?:maximum context length|context length|context window)[^\d]{0,40}(\d{3,7})", text, flags=re.I)
    return int(match.group(1)) if match else None


def _retry_delay(response: httpx.Response | None, failures: int) -> float:
    if response is not None:
        value = response.headers.get("retry-after")
        if value:
            try:
                return min(60.0, max(1.0, float(value)))
            except ValueError:
                pass
    return float(min(30, 2 ** failures))


def _message_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return "".join(
            part.get("text", "") if isinstance(part, dict) else str(part) for part in content
        )
    return content or ""


class StructuredLLM:
    """One structured call = one JSON object validated against a Pydantic model."""

    def __init__(
        self,
        options: LLMOptions,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ):
        if not options.api_key:
            raise StructuredCallError("未配置模型 API Key", kind="auth")
        self.options = options
        self._transport = transport
        self._sleep = sleep
        self.base_url = (options.base_url or "https://api.openai.com/v1").rstrip("/")
        self.official = "api.openai.com" in self.base_url

    def _initial_mode(self, key: tuple[str, str]) -> str:
        if key in _MODE_CACHE:
            return _MODE_CACHE[key]
        mode = self.options.response_mode
        return mode if mode in RESPONSE_MODES else "json_schema"

    def _initial_tokens(self, key: tuple[str, str]) -> tuple[str, int]:
        if key in _TOKEN_CACHE:
            return _TOKEN_CACHE[key]
        param = "max_completion_tokens" if self.official else "max_tokens"
        cap = self.options.max_output_tokens
        if cap is None:
            cap = 0 if self.official else 16_384
        return param, max(0, int(cap))

    @staticmethod
    def _user_budget(budget: int, system_prompt: str, mode: str, schema: dict[str, Any]) -> int:
        # 预算针对整个请求：扣除系统提示词（降级模式下还包含 Schema）
        if budget <= 0:
            return 0
        overhead = len(system_prompt) + (len(json.dumps(schema, ensure_ascii=False)) + 120 if mode != "json_schema" else 0)
        return max(MIN_INPUT_BUDGET, budget - overhead)

    def _render_user(self, user: UserContent, budget: int) -> str:
        if isinstance(user, str):
            return user
        if isinstance(user, dict):
            return json.dumps(fit_payload(user, budget), ensure_ascii=False)
        return user(budget)

    async def call(
        self,
        *,
        model: str,
        output_type: type[T],
        system_prompt: str,
        user: UserContent,
    ) -> T:
        key = (self.base_url, model)
        mode = self._initial_mode(key)
        token_param, token_cap = self._initial_tokens(key)
        token_ceiling = OUTPUT_TOKEN_CEILING
        budget = max(0, self.options.max_input_chars)
        schema = strict_json_schema(output_type)
        notes: list[str] = []
        failures = 0
        adaptations = 0
        empty_outputs = 0
        swapped_param = False
        last_error = "未知错误"
        headers = {
            "Authorization": f"Bearer {self.options.api_key}",
            "Content-Type": "application/json",
            "User-Agent": self.options.user_agent or "PatentClaw/0.3",
        }

        async with httpx.AsyncClient(
            timeout=httpx.Timeout(self.options.timeout_seconds), headers=headers, transport=self._transport,
        ) as client:
            while True:
                user_text = self._render_user(user, self._user_budget(budget, system_prompt, mode, schema))
                request = self._request(model, system_prompt, user_text, mode, schema, notes, token_param, token_cap)
                response: httpx.Response | None = None
                try:
                    response = await client.post(f"{self.base_url}/chat/completions", json=request)
                except httpx.TransportError as exc:  # 超时、连接失败、连接中断
                    last_error = f"{type(exc).__name__}: {exc}"
                    failures += 1
                    await self._give_up_or_wait(failures, last_error, None)
                    continue

                status = response.status_code
                if status in {401, 403}:
                    raise StructuredCallError(
                        f"端点拒绝了 API Key（HTTP {status}）：{_error_text(response)}", kind="auth",
                    )
                if status == 404:
                    raise StructuredCallError(
                        f"端点或模型不存在（HTTP 404，模型 {model}，地址 {self.base_url}）：{_error_text(response)}",
                        kind="not_found",
                    )
                if status in RETRYABLE_STATUS or status >= 500:
                    last_error = f"HTTP {status}: {_error_text(response)}"
                    failures += 1
                    await self._give_up_or_wait(failures, last_error, response)
                    continue
                if status >= 400:
                    text = _error_text(response)
                    last_error = f"HTTP {status}: {text}"
                    adaptations += 1
                    if adaptations > 8:
                        raise StructuredCallError(f"请求被端点拒绝且无法自动调整：{last_error}", kind="bad_request")
                    if _mentions(text, _CONTEXT_PATTERNS) and not _is_token_param_error(text):
                        limit = _context_limit_from(text)
                        if limit and token_cap > limit // 3:
                            token_cap = max(1_024, limit // 3)
                        if isinstance(user, str) or len(user_text) <= MIN_INPUT_BUDGET:
                            raise StructuredCallError(f"输入超出模型上下文，且无法继续裁剪：{text}", kind="context")
                        budget = max(MIN_INPUT_BUDGET, int(len(user_text) * 0.6))
                        continue
                    if token_cap and _is_token_param_error(text):
                        limit = _token_limit_from(text, token_cap)
                        if limit:
                            token_cap = token_ceiling = limit
                        elif not swapped_param:
                            swapped_param = True
                            token_param = "max_completion_tokens" if token_param == "max_tokens" else "max_tokens"
                        else:
                            token_cap = 0
                        _TOKEN_CACHE[key] = (token_param, token_cap)
                        continue
                    if mode != "prompt":
                        mode = RESPONSE_MODES[RESPONSE_MODES.index(mode) + 1]
                        _MODE_CACHE[key] = mode
                        continue
                    raise StructuredCallError(f"请求被端点拒绝：{last_error}", kind="bad_request")

                try:
                    body = response.json()
                except ValueError:
                    body = None
                choices = body.get("choices") if isinstance(body, dict) else None
                if not choices:
                    detail = _error_text(response) if isinstance(body, dict) and body.get("error") else str(body)[:300]
                    last_error = f"端点返回中没有 choices：{detail}"
                    failures += 1
                    await self._give_up_or_wait(failures, last_error, None)
                    continue
                choice = choices[0] or {}
                content = _message_text(choice.get("message") or {})
                finish = choice.get("finish_reason")

                if not content.strip() and finish != "length":
                    last_error = "模型返回了空内容"
                    failures += 1
                    empty_outputs += 1
                    if empty_outputs >= 2 and mode != "prompt":
                        # 部分端点接受 json_schema 参数却返回空内容
                        mode = RESPONSE_MODES[RESPONSE_MODES.index(mode) + 1]
                        _MODE_CACHE[key] = mode
                        empty_outputs = 0
                    await self._give_up_or_wait(failures, last_error, None)
                    continue
                try:
                    data = extract_json(content)
                    if not isinstance(data, dict):
                        raise ValueError("模型输出的 JSON 顶层不是对象")
                    return output_type.model_validate(data)
                except (ValueError, ValidationError) as exc:
                    failures += 1
                    if finish == "length":
                        last_error = "输出达到长度上限被截断"
                        if token_cap and token_cap < token_ceiling:
                            token_cap = min(token_ceiling, token_cap * 2)
                        notes = ["上一次输出因长度超限被截断。请在满足结构要求的前提下更精简地输出，避免重复内容。"]
                    else:
                        last_error = f"{type(exc).__name__}: {str(exc)[:600]}"
                        notes = [f"上一次输出未通过结构校验，请修正后重新输出完整 JSON：{str(exc)[:600]}"]
                    await self._give_up_or_wait(failures, last_error, None, wait=False)
                    continue

    async def _give_up_or_wait(
        self, failures: int, last_error: str, response: httpx.Response | None, *, wait: bool = True,
    ) -> None:
        if failures >= max(1, self.options.attempts):
            raise StructuredCallError(
                f"模型调用连续 {failures} 次未得到有效结果：{last_error}", kind="exhausted",
            )
        if wait:
            await self._sleep(_retry_delay(response, failures))

    def _request(
        self,
        model: str,
        system_prompt: str,
        user_text: str,
        mode: str,
        schema: dict[str, Any],
        notes: list[str],
        token_param: str,
        token_cap: int,
    ) -> dict[str, Any]:
        system = system_prompt.strip()
        if mode != "json_schema":
            system = (
                f"{system}\n\n只输出一个 JSON 对象，不要输出解释、Markdown 代码块或其他文字。"
                "JSON 必须符合下面的 JSON Schema，schema 中列出的每个字段都必须出现：\n"
                f"{json.dumps(schema, ensure_ascii=False)}"
            ).strip()
        if notes:
            user_text = f"{user_text}\n\n" + "\n".join(notes)
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": user_text})
        request: dict[str, Any] = {"model": model, "messages": messages}
        if mode == "json_schema":
            request["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": _schema_name(schema), "strict": True, "schema": schema},
            }
        elif mode == "json_object":
            request["response_format"] = {"type": "json_object"}
        if token_cap:
            request[token_param] = token_cap
        return request


def _schema_name(schema: dict[str, Any]) -> str:
    name = re.sub(r"[^A-Za-z0-9_-]", "_", str(schema.get("title") or "Output"))
    return name[:64] or "Output"
