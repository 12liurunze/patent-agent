from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PD_", env_file=".env", extra="ignore")

    openai_api_key: str | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-5.5"
    openai_user_agent: str | None = "Mozilla/5.0"
    openai_timeout_seconds: float = 300.0
    openai_max_retries: int = 2
    # 每次模型调用在结构校验失败或网络错误时的最大尝试次数
    call_attempts: int = Field(default=4, ge=1, le=10)
    # 输出长度上限；不设置时第三方端点发送 16384、OpenAI 官方端点不发送；0 表示从不发送
    max_output_tokens: int | None = Field(default=None, ge=0)
    # auto | json_schema | json_object | prompt
    response_mode: str = "auto"
    # 单次请求的输入字符预算，0 表示不限
    max_input_chars: int = Field(default=100_000, ge=0)
    # 检查—修复循环的最大轮数
    max_repair_rounds: int = Field(default=3, ge=0, le=6)
    output_root: Path = Field(default=Path("data"))
    max_evidence_chars: int = 60_000


def get_settings() -> Settings:
    return Settings()
