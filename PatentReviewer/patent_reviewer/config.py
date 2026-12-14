from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PR_", env_file=".env", extra="ignore")

    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-5.5"
    openai_user_agent: str | None = "Mozilla/5.0"
    openai_timeout_seconds: float = 240.0
    openai_max_retries: int = 2
    # 每次模型调用（网络错误、限流、截断、结构校验失败合计）的最大尝试次数
    call_attempts: int = Field(default=4, ge=1, le=10)
    # 输出长度上限；不设置时第三方端点发送 16384、OpenAI 官方端点不发送；0 表示从不发送
    max_output_tokens: int | None = Field(default=None, ge=0)
    # auto | json_schema | json_object | prompt
    response_mode: str = "auto"
    # 逐问题改稿 Agent 的并发数
    max_concurrency: int = Field(default=4, ge=1, le=16)
    enable_semantic_review: bool = False
    output_root: Path = Field(default=Path("data"))
    max_source_chars: int = 100_000
    max_revision_rounds: int = Field(default=3, ge=1, le=10)


def get_settings() -> Settings:
    return Settings()
