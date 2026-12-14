from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace

from pydantic import BaseModel

from ..config import Settings
from ..structured_llm import LLMOptions, StructuredLLM


class _CompatibleResponses:
    """Keeps the `responses.parse(...)` call shape used by the agents; the work is done by StructuredLLM.

    input 可以是完整提示词字符串，也可以是“字符预算 -> 提示词”的函数：端点报告输入超出上下文时，
    会用更小的预算重新构造提示词后重试。
    """

    def __init__(self, settings: Settings, transport=None, sleep=None):
        self._settings = settings
        self._transport = transport
        self._sleep = sleep

    async def parse(
        self,
        *,
        model: str,
        input: str | Callable[[int], str],
        text_format: type[BaseModel],
        store: bool = False,
    ):
        settings = self._settings
        options = LLMOptions(
            api_key=settings.openai_api_key or "",
            base_url=settings.openai_base_url,
            user_agent=settings.openai_user_agent,
            timeout_seconds=settings.openai_timeout_seconds,
            attempts=settings.call_attempts,
            max_output_tokens=settings.max_output_tokens,
            response_mode=settings.response_mode,
            max_input_chars=0,
        )
        user = input
        if callable(input):
            build = input
            user = lambda budget: build(budget or settings.max_source_chars)  # noqa: E731 - 0 表示使用默认预算
        extra = {"sleep": self._sleep} if self._sleep is not None else {}
        parsed = await StructuredLLM(options, transport=self._transport, **extra).call(
            model=model, output_type=text_format, system_prompt="", user=user,
        )
        return SimpleNamespace(output_parsed=parsed)


class _CompatibleClient:
    def __init__(self, settings: Settings, transport=None, sleep=None):
        self.responses = _CompatibleResponses(settings, transport, sleep)


def build_client(settings: Settings, *, transport=None, sleep=None) -> _CompatibleClient:
    if not settings.openai_api_key:
        raise ValueError("Online mode requires PR_OPENAI_API_KEY")
    return _CompatibleClient(settings, transport, sleep)
