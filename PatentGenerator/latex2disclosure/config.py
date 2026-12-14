from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings. Credentials are server-side only."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    offline_mode: bool = Field(default=True, alias="L2D_OFFLINE_MODE")
    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    openai_base_url: str | None = Field(default=None, alias="OPENAI_BASE_URL")
    openai_user_agent: str | None = Field(default=None, alias="L2D_OPENAI_USER_AGENT")
    openai_max_retries: int = Field(default=6, alias="L2D_OPENAI_MAX_RETRIES")
    openai_timeout_seconds: float = Field(default=300.0, alias="L2D_OPENAI_TIMEOUT_SECONDS")
    # 每次模型调用（网络错误、限流、截断、结构校验失败合计）的最大尝试次数
    call_attempts: int = Field(default=4, ge=1, le=10, alias="L2D_CALL_ATTEMPTS")
    # 输出长度上限；不设置时第三方端点发送 16384、OpenAI 官方端点不发送；0 表示从不发送
    max_output_tokens: int | None = Field(default=None, ge=0, alias="L2D_MAX_OUTPUT_TOKENS")
    # auto | json_schema | json_object | prompt；auto 从 json_schema 开始，被拒绝时自动降级
    response_mode: str = Field(default="auto", alias="L2D_RESPONSE_MODE")
    # 单次请求的输入字符预算（超出时裁剪论文全文和证据清单），0 表示不限
    max_input_chars: int = Field(default=100_000, ge=0, alias="L2D_MAX_INPUT_CHARS")
    # 某个阶段的模型调用最终失败时，用离线规则完成该阶段并继续（配置错误除外）
    stage_fallback: bool = Field(default=True, alias="L2D_STAGE_FALLBACK")
    model: str = Field(default="gpt-5.4-mini", alias="L2D_MODEL")
    review_model: str = Field(default="gpt-5.4", alias="L2D_REVIEW_MODEL")
    enable_review: bool = Field(default=True, alias="L2D_ENABLE_REVIEW")
    data_dir: Path = Field(default=Path("data"), alias="L2D_DATA_DIR")
    max_upload_mb: int = Field(default=50, alias="L2D_MAX_UPLOAD_MB")
    max_expanded_mb: int = Field(default=150, alias="L2D_MAX_EXPANDED_MB")
    max_latex_chars: int = Field(default=300_000, alias="L2D_MAX_LATEX_CHARS")
    max_pdf_pages: int = Field(default=80, alias="L2D_MAX_PDF_PAGES")

    def prepare(self) -> "Settings":
        self.data_dir.mkdir(parents=True, exist_ok=True)
        (self.data_dir / "jobs").mkdir(parents=True, exist_ok=True)
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings().prepare()
