from __future__ import annotations

import importlib
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .config import ResolvedConfig

INSTALL_HINT = "在仓库根目录执行：pip install -e './PatentGenerator[dev]' -e './PatentReviewer[dev]' -e './PatentDrafter[dev]' -e ."
SUPPORTED_INPUT_HINT = "支持 .tex、LaTeX 工程目录、.zip（LaTeX 工程）和带文字层的 .pdf（不支持 Word 和扫描版 PDF，请勿改扩展名）"


@dataclass(frozen=True)
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    fix: str = ""

    @property
    def ok(self) -> bool:
        return self.status != "fail"


def check_python() -> Check:
    version = ".".join(str(part) for part in sys.version_info[:3])
    if sys.version_info < (3, 10):
        return Check("Python 版本", "fail", f"当前 {version}", "需要 Python 3.10 或更高版本")
    return Check("Python 版本", "ok", version)


def check_packages() -> list[Check]:
    checks: list[Check] = []
    for module, label in (
        ("latex2disclosure", "PatentGenerator"), ("patent_reviewer", "PatentReviewer"), ("patent_drafter", "PatentDrafter"),
    ):
        try:
            importlib.import_module(module)
        except ImportError as exc:
            checks.append(Check(f"{label} 已安装", "fail", str(exc), INSTALL_HINT))
        else:
            checks.append(Check(f"{label} 已安装", "ok", module))
    return checks


def check_online(config: ResolvedConfig) -> list[Check]:
    checks: list[Check] = []
    if config.api_key:
        checks.append(Check("API 密钥", "ok", "已配置（不显示内容）"))
    else:
        checks.append(Check("API 密钥", "fail", "未设置 PATENTCLAW_API_KEY", "在 .env 中填写 PATENTCLAW_API_KEY，或加 --offline 只做结构验证"))
    checks.append(Check("接口地址", "ok", config.base_url))
    if config.model:
        checks.append(Check("模型", "ok", f"生成/改稿：{config.model}；独立审查：{config.review_model or config.model}"))
    else:
        checks.append(Check(
            "模型", "warn", "未设置 PATENTCLAW_MODEL，将使用各子项目的默认模型名",
            "使用第三方端点时，请把 PATENTCLAW_MODEL 设为该端点实际提供的模型",
        ))
    return checks


def _tex_count_in_dir(root: Path) -> tuple[int, bool]:
    files = list(root.rglob("*.tex"))
    has_root = any("\\documentclass" in item.read_text(encoding="utf-8", errors="ignore") for item in files)
    return len(files), has_root


def check_input(path: Path) -> list[Check]:
    if not path.exists():
        return [Check("论文输入", "fail", f"找不到 {path}", "检查路径是否正确")]
    suffix = path.suffix.lower()
    if path.is_dir():
        count, has_root = _tex_count_in_dir(path)
        if not count:
            return [Check("论文输入", "fail", "目录中没有 .tex 文件", SUPPORTED_INPUT_HINT)]
        return [Check("论文输入", "ok" if has_root else "warn", f"目录，含 {count} 个 .tex" + ("" if has_root else "，但没找到 \\documentclass 主文件"))]
    if suffix == ".zip":
        try:
            with zipfile.ZipFile(path) as archive:
                tex = [name for name in archive.namelist() if name.lower().endswith(".tex")]
        except zipfile.BadZipFile:
            return [Check("论文输入", "fail", "不是有效的 zip 文件", "重新打包 LaTeX 工程")]
        if not tex:
            return [Check("论文输入", "fail", "zip 中没有 .tex 文件", SUPPORTED_INPUT_HINT)]
        return [Check("论文输入", "ok", f"zip，含 {len(tex)} 个 .tex")]
    if suffix == ".pdf":
        return [_check_pdf(path)]
    if suffix == ".tex":
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "\\documentclass" not in text:
            return [Check("论文输入", "warn", "文件里没有 \\documentclass，可能只是被 \\input 的子文件", "建议传入主文件或整个工程目录")]
        if "\\input{" in text or "\\include{" in text:
            return [Check("论文输入", "warn", "论文引用了 \\input / \\include 子文件，单独传入 .tex 时会缺失这些内容", "建议传入整个工程目录或 .zip")]
        return [Check("论文输入", "ok", ".tex 文件")]
    return [Check("论文输入", "fail", f"不支持的文件类型 {suffix or '(无扩展名)'}", SUPPORTED_INPUT_HINT)]


def _check_pdf(path: Path) -> Check:
    try:
        import pymupdf

        with pymupdf.open(path) as document:
            if document.needs_pass:
                return Check("论文输入", "fail", "PDF 已加密", "先解除密码再提交")
            pages = document.page_count
            chars = sum(len(document[i].get_text()) for i in range(min(pages, 5)))
    except ImportError:
        return Check("论文输入", "warn", "PDF，但无法检查文字层（PyMuPDF 未安装）")
    except Exception as exc:  # noqa: BLE001 - PyMuPDF raises several unrelated types
        return Check("论文输入", "fail", f"无法打开 PDF：{exc}", "确认文件未损坏")
    if chars < 500:
        return Check(
            "论文输入", "fail", f"PDF 共 {pages} 页，但前几页几乎没有可提取的文字（可能是扫描件）",
            "当前不含 OCR：请提供带文字层的 PDF，或直接提供 LaTeX 源文件",
        )
    return Check("论文输入", "warn", f"PDF，共 {pages} 页。章节和公式由字号、编号推断，质量不如 LaTeX 源文件", "如有 LaTeX 源文件，优先使用它")


def check_notes(path: Path) -> Check:
    from patent_reviewer.ingestion.inventor_notes import load_inventor_notes

    try:
        notes = load_inventor_notes(path)
    except FileNotFoundError as exc:
        return Check("发明人补充材料", "fail", str(exc))
    if not notes.evidence:
        return Check("发明人补充材料", "warn", "文件中没有有效条目（空白或“待填写”的会被忽略）", "在“**补充内容**”下写入真实的技术事实后再运行")
    return Check("发明人补充材料", "ok", f"{len(notes.evidence)} 条有效补充，其中 {sum(len(v) for v in notes.by_check.values())} 条指定了检查项")


def check_font() -> Check:
    try:
        from latex2disclosure.patent_figures import find_cjk_font
    except ImportError:
        return Check("附图中文字体", "warn", "无法检查（PatentGenerator 未安装）")
    font = find_cjk_font()
    if font is not None:
        try:
            from PIL import ImageFont

            from latex2disclosure.patent_figures import has_glyph

            if not has_glyph(ImageFont.truetype(str(font), 24), "汉"):
                return Check("附图中文字体", "warn", f"{font} 没有汉字字形，附图里的中文会显示为方块",
                             "安装 Noto Sans CJK / 文泉驿，或在 .env 中设置 L2D_FONT_PATH 指向含汉字的字体文件")
        except Exception as exc:  # noqa: BLE001 - a broken font file is reported, not fatal
            return Check("附图中文字体", "warn", f"{font} 无法加载：{exc}", "更换字体文件或设置 L2D_FONT_PATH")
    if font is None:
        return Check(
            "附图中文字体", "warn", "没有找到中文字体，附图里的中文会显示为方块",
            "安装 Noto Sans CJK / 文泉驿，或在 .env 中设置 L2D_FONT_PATH 指向中文字体文件",
        )
    return Check("附图中文字体", "ok", str(font))


def check_output_dir(path: Path) -> Check:
    target = path
    while not target.exists() and target != target.parent:
        target = target.parent
    try:
        probe = target / ".patentclaw-write-test"
        probe.write_text("x", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        return Check("输出目录可写", "fail", f"{path}：{exc}", "换一个可写目录（--out）")
    return Check("输出目录可写", "ok", str(path))


def check_endpoint(config: ResolvedConfig, timeout: float = 10.0) -> Check:
    """Cheap reachability probe: a GET on <base>/models. It does not run any model."""

    import httpx

    url = config.base_url.rstrip("/") + "/models"
    try:
        response = httpx.get(url, headers={"Authorization": f"Bearer {config.api_key}"}, timeout=timeout)
    except httpx.HTTPError as exc:
        return Check("接口连通性", "fail", f"{url}：{exc}", "检查网络、代理和 PATENTCLAW_BASE_URL")
    if response.status_code in (401, 403):
        return Check("接口连通性", "fail", f"服务可达，但密钥被拒绝（HTTP {response.status_code}）", "检查 PATENTCLAW_API_KEY")
    if response.status_code >= 500:
        return Check("接口连通性", "warn", f"服务返回 HTTP {response.status_code}")
    return Check("接口连通性", "ok", f"HTTP {response.status_code}")


def _classify_error(exc: Exception) -> tuple[str, str]:
    text = f"{type(exc).__name__}: {exc}"
    lowered = text.lower()
    detail = text if len(text) <= 240 else text[:240] + "…"
    if any(key in lowered for key in ("401", "403", "unauthorized", "incorrect api key", "invalid api key", "permission")):
        return detail, "密钥无效或无权访问：检查 PATENTCLAW_API_KEY 是否属于该端点，账户是否有该模型的权限"
    if "429" in lowered or "rate limit" in lowered or "quota" in lowered:
        return detail, "触发限流或额度不足：稍后重试，或检查账户额度"
    if "404" in lowered or ("model" in lowered and ("not found" in lowered or "does not exist" in lowered)):
        return detail, "找不到接口或模型：确认 PATENTCLAW_BASE_URL（通常以 /v1 结尾）和模型名都是该端点实际提供的"
    if "timeout" in lowered or "timed out" in lowered:
        return detail, "请求超时：换更快的模型，或调大 L2D_OPENAI_TIMEOUT_SECONDS / PR_OPENAI_TIMEOUT_SECONDS / PD_OPENAI_TIMEOUT_SECONDS"
    if any(key in lowered for key in ("json", "validation", "schema", "response_format", "output_parsed", "structured")):
        return detail, "模型多次没有输出符合结构的 JSON（已自动尝试 json_schema → json_object → 提示词约束）：换用指令遵循更强的模型"
    return detail, "检查网络、代理、PATENTCLAW_BASE_URL 和模型名"


def probe_models() -> list[Check]:
    """Make one tiny structured call through each model call site of the pipeline.

    This is the real online test of the endpoint: it exercises the same gateway code as
    PatentGenerator, PatentReviewer and PatentDrafter (structured_llm: strict JSON schema with
    automatic fallback to json_object / prompt-only). Cost: a handful of very short requests.
    """

    import asyncio
    import time

    from pydantic import BaseModel

    class ConnectivityProbe(BaseModel):
        answer: int
        note: str

    system_prompt = "你是接口连通性测试，只按要求输出结构化结果。"
    payload = {"要求": "answer 填整数 42，note 填 ok"}
    checks: list[Check] = []

    def run(name: str, factory) -> None:
        started = time.monotonic()
        try:
            value = asyncio.run(factory())
        except Exception as exc:  # noqa: BLE001 - every failure mode becomes an actionable message
            detail, fix = _classify_error(exc)
            checks.append(Check(name, "fail", detail, fix))
            return
        elapsed = time.monotonic() - started
        if getattr(value, "answer", None) != 42:
            checks.append(Check(name, "warn", f"{elapsed:.1f} 秒，能返回结构化结果，但内容与要求不符：{value!r}"[:200],
                                "模型指令遵循较弱，可能影响撰写质量"))
        else:
            checks.append(Check(name, "ok", f"{elapsed:.1f} 秒"))

    # 探测只做一次快速尝试，失败要尽快报告；这里用构造参数覆盖而不改环境变量，不影响随后的正式运行。
    # PatentGenerator：5 个撰写 Agent + 独立审查 Agent（审查可使用另一个模型）
    try:
        from latex2disclosure.agents.base import ModelGateway as GeneratorGateway
        from latex2disclosure.config import Settings as GeneratorSettings

        generator_settings = GeneratorSettings(L2D_OFFLINE_MODE=False, L2D_CALL_ATTEMPTS=2)
        generator_gateway = GeneratorGateway(generator_settings)
        models = [("生成模块", generator_settings.model)]
        if generator_settings.enable_review and generator_settings.review_model != generator_settings.model:
            models.append(("独立审查", generator_settings.review_model))
        for label, model in models:
            run(f"模型调用·{label}（{model}）", lambda model=model: generator_gateway.structured(
                model=model, output_type=ConnectivityProbe, system_prompt=system_prompt, payload=payload,
            ))
    except ImportError as exc:
        checks.append(Check("模型调用·生成模块", "fail", str(exc), INSTALL_HINT))

    # PatentReviewer：语义审查与逐问题改稿
    try:
        from patent_reviewer.agents.client import build_client
        from patent_reviewer.config import Settings as ReviewerSettings

        reviewer_settings = ReviewerSettings(call_attempts=2)

        async def reviewer_call():
            response = await build_client(reviewer_settings).responses.parse(
                model=reviewer_settings.openai_model,
                input=f"{system_prompt}\n{payload['要求']}",
                text_format=ConnectivityProbe,
                store=False,
            )
            return response.output_parsed

        run(f"模型调用·审查改稿（{reviewer_settings.openai_model}）", reviewer_call)
    except ImportError as exc:
        checks.append(Check("模型调用·审查改稿", "fail", str(exc), INSTALL_HINT))
    except ValueError as exc:
        checks.append(Check("模型调用·审查改稿", "fail", str(exc), "检查 PATENTCLAW_API_KEY"))

    # PatentDrafter：权利要求书、说明书、摘要和修复
    try:
        from patent_drafter.config import Settings as DrafterSettings
        from patent_drafter.gateway import ModelGateway as DrafterGateway

        drafter_settings = DrafterSettings(call_attempts=2)
        drafter_gateway = DrafterGateway(drafter_settings)
        run(f"模型调用·起草（{drafter_settings.openai_model}）", lambda: drafter_gateway.structured(
            output_type=ConnectivityProbe, system_prompt=system_prompt, payload=payload,
        ))
    except ImportError as exc:
        checks.append(Check("模型调用·起草", "fail", str(exc), INSTALL_HINT))
    checks.extend(_mode_notes())
    return checks


_MODE_LABELS = {"json_object": "json_object（JSON 模式）", "prompt": "仅提示词约束"}


def _mode_notes() -> list[Check]:
    """Report endpoints that do not accept strict json_schema (the probe has already adapted to them)."""

    notes: list[Check] = []
    seen: set[tuple[str, str]] = set()
    for module in ("latex2disclosure.structured_llm", "patent_reviewer.structured_llm", "patent_drafter.structured_llm"):
        try:
            cache = __import__(module, fromlist=["_MODE_CACHE"])._MODE_CACHE
        except ImportError:
            continue
        for (base_url, model), mode in cache.items():
            if mode == "json_schema" or (base_url, model) in seen:
                continue
            seen.add((base_url, model))
            notes.append(Check(
                f"结构化输出·{model}", "warn",
                f"端点不接受 json_schema 严格模式，已自动改用{_MODE_LABELS.get(mode, mode)}",
                "可以正常运行：输出由本地按 Schema 校验，不合格会带错误说明重试；若重试频繁，换用支持 json_schema 的模型",
            ))
    return notes


def render_checks(checks: list[Check]) -> str:
    symbols = {"ok": "✔", "warn": "!", "fail": "✖"}
    lines: list[str] = []
    for item in checks:
        lines.append(f"[{symbols[item.status]}] {item.name}：{item.detail}")
        if item.fix and item.status != "ok":
            lines.append(f"      → {item.fix}")
    return "\n".join(lines)
