from __future__ import annotations

import asyncio
from typing import Protocol, TypeVar

import httpx
from pydantic import BaseModel

from .config import Settings
from .structured_llm import LLMOptions, StructuredCallError, StructuredLLM

T = TypeVar("T", bound=BaseModel)


class DraftError(RuntimeError):
    """A model call failed after all attempts."""


class Gateway(Protocol):
    async def structured(
        self, *, output_type: type[T], system_prompt: str, payload: dict[str, object]
    ) -> T: ...


class ModelGateway:
    """Structured-output gateway; retries, fallbacks and self-correction live in structured_llm."""

    def __init__(self, settings: Settings, *, sleep=asyncio.sleep, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self._sleep = sleep
        self._transport = transport

    async def structured(self, *, output_type: type[T], system_prompt: str, payload: dict[str, object]) -> T:
        settings = self.settings
        options = LLMOptions(
            api_key=settings.openai_api_key or "",
            base_url=settings.openai_base_url,
            user_agent=settings.openai_user_agent,
            timeout_seconds=settings.openai_timeout_seconds,
            attempts=settings.call_attempts,
            max_output_tokens=settings.max_output_tokens,
            response_mode=settings.response_mode,
            max_input_chars=settings.max_input_chars,
        )
        try:
            llm = StructuredLLM(options, transport=self._transport, sleep=self._sleep)
            return await llm.call(
                model=settings.openai_model, output_type=output_type, system_prompt=system_prompt, user=dict(payload),
            )
        except StructuredCallError as exc:
            raise DraftError(str(exc)) from exc
