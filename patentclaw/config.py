from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

# 统一变量 -> 子项目变量。子项目自己的变量已经设置时不覆盖。
_MAPPING: dict[str, tuple[str, ...]] = {
    "PATENTCLAW_API_KEY": ("OPENAI_API_KEY", "PR_OPENAI_API_KEY", "PD_OPENAI_API_KEY"),
    "PATENTCLAW_BASE_URL": ("OPENAI_BASE_URL", "PR_OPENAI_BASE_URL", "PD_OPENAI_BASE_URL"),
    "PATENTCLAW_DRAFT_MODEL": ("PD_OPENAI_MODEL",),  # 先于 PATENTCLAW_MODEL 处理，使专用模型优先
    "PATENTCLAW_MODEL": ("L2D_MODEL", "PR_OPENAI_MODEL", "PD_OPENAI_MODEL"),
    "PATENTCLAW_REVIEW_MODEL": ("L2D_REVIEW_MODEL",),
    "PATENTCLAW_USER_AGENT": ("L2D_OPENAI_USER_AGENT", "PR_OPENAI_USER_AGENT", "PD_OPENAI_USER_AGENT"),
    "PATENTCLAW_MAX_ROUNDS": ("PR_MAX_REVISION_ROUNDS",),
    "PATENTCLAW_MAX_OUTPUT_TOKENS": ("L2D_MAX_OUTPUT_TOKENS", "PR_MAX_OUTPUT_TOKENS", "PD_MAX_OUTPUT_TOKENS"),
    "PATENTCLAW_MAX_INPUT_CHARS": ("L2D_MAX_INPUT_CHARS", "PR_MAX_SOURCE_CHARS", "PD_MAX_INPUT_CHARS"),
    "PATENTCLAW_RESPONSE_MODE": ("L2D_RESPONSE_MODE", "PR_RESPONSE_MODE", "PD_RESPONSE_MODE"),
    "PATENTCLAW_CALL_ATTEMPTS": ("L2D_CALL_ATTEMPTS", "PR_CALL_ATTEMPTS", "PD_CALL_ATTEMPTS"),
    "PATENTCLAW_TIMEOUT_SECONDS": ("L2D_OPENAI_TIMEOUT_SECONDS", "PR_OPENAI_TIMEOUT_SECONDS", "PD_OPENAI_TIMEOUT_SECONDS"),
    "PATENTCLAW_CONCURRENCY": ("PR_MAX_CONCURRENCY",),
}


@dataclass(frozen=True)
class ResolvedConfig:
    api_key: str
    base_url: str
    model: str
    review_model: str
    max_rounds: int

    @property
    def online_ready(self) -> bool:
        return bool(self.api_key)


def load_environment(env_file: Path | None = None) -> list[str]:
    """Load .env and fan the unified PATENTCLAW_* variables out to both sub-projects.

    Returns the names of the variables that were set from the unified ones.
    """

    path = env_file or Path.cwd() / ".env"
    if path.is_file():
        for key, value in dotenv_values(path).items():
            if value is not None and value != "":
                os.environ.setdefault(key, value)
    applied: list[str] = []
    for unified, targets in _MAPPING.items():
        value = os.environ.get(unified, "").strip()
        if not value:
            continue
        for target in targets:
            if not os.environ.get(target):
                os.environ[target] = value
                applied.append(target)
    # 独立审查模型留空时与主模型相同（子项目自己的默认值是 gpt-5.4，在第三方端点上通常不存在）
    general = os.environ.get("PATENTCLAW_MODEL", "").strip()
    if general and not os.environ.get("L2D_REVIEW_MODEL"):
        os.environ["L2D_REVIEW_MODEL"] = general
        applied.append("L2D_REVIEW_MODEL")
    return applied


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name) or default)
    except ValueError:
        return default


def resolve_config() -> ResolvedConfig:
    environ = os.environ
    return ResolvedConfig(
        api_key=environ.get("OPENAI_API_KEY") or environ.get("PR_OPENAI_API_KEY") or "",
        base_url=environ.get("OPENAI_BASE_URL") or environ.get("PR_OPENAI_BASE_URL") or "https://api.openai.com/v1",
        model=environ.get("L2D_MODEL") or environ.get("PR_OPENAI_MODEL") or "",
        review_model=environ.get("L2D_REVIEW_MODEL") or "",
        max_rounds=_int_env("PR_MAX_REVISION_ROUNDS", 3),
    )
