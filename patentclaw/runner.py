from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from . import __version__

Emit = Callable[[str], None]

MANIFEST = "run.json"
DELIVERABLES = "deliverables"

# review 产物键 -> 交付文件名
_DELIVERABLE_NAMES = {
    "final_disclosure_docx": "01_最终技术交底书.docx",
    "final_disclosure_markdown": "02_最终技术交底书.md",
    "final_review_markdown": "03_终审意见.md",
    "inventor_requests_markdown": "04_发明人补充材料.md",
    "initial_review_markdown": "05_初审意见.md",
    "final_figures_zip": "06_附图.zip",
    "change_log_json": "07_变更记录.json",
}


class RunError(RuntimeError):
    """A failure the user can act on; the message is shown as-is."""


@dataclass
class RunResult:
    run_dir: Path
    online: bool
    initial_score: int | None = None
    final_score: int | None = None
    passed: bool | None = None
    unresolved: list[dict[str, str]] = field(default_factory=list)
    request_count: int = 0
    deliverables: dict[str, Path] = field(default_factory=dict)
    review_error: str | None = None
    draft_dir: Path | None = None
    draft_score: int | None = None
    draft_passed: bool | None = None
    draft_error: str | None = None
    draft_severe: list[str] = field(default_factory=list)
    draft_fallbacks: list[str] = field(default_factory=list)
    generator_fallbacks: list[str] = field(default_factory=list)
    review_stats: dict[str, int] = field(default_factory=dict)

    @property
    def requests_file(self) -> Path | None:
        return self.deliverables.get("inventor_requests_markdown")


def slugify(name: str, limit: int = 40) -> str:
    stem = Path(name).stem or "paper"
    slug = re.sub(r"[^0-9A-Za-z一-鿿]+", "-", stem).strip("-")
    return (slug or "paper")[:limit]


def _read_manifest(run_dir: Path) -> dict[str, Any]:
    path = run_dir / MANIFEST
    if not path.is_file():
        raise RunError(f"{run_dir} 不是 patentclaw 的运行目录（找不到 {MANIFEST}）")
    return json.loads(path.read_text(encoding="utf-8"))


def _write_manifest(run_dir: Path, manifest: dict[str, Any]) -> None:
    (run_dir / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def _set_mode(online: bool, rounds: int | None) -> None:
    os.environ["L2D_OFFLINE_MODE"] = "false" if online else "true"
    if rounds is not None:
        os.environ["PR_MAX_REVISION_ROUNDS"] = str(rounds)


async def _generate(input_path: Path, run_dir: Path, emit: Emit):
    from latex2disclosure.config import Settings
    from latex2disclosure.pipeline import DisclosurePipeline
    from latex2disclosure.storage import JobStore

    os.environ["L2D_DATA_DIR"] = str(run_dir / "generator")
    settings = Settings().prepare()
    store = JobStore(settings.data_dir / "jobs")
    pipeline = DisclosurePipeline(settings, store)
    job = pipeline.create(input_path.name, input_path)

    seen = 0

    def flush(current) -> None:
        nonlocal seen
        for event in current.events[seen:]:
            mark = {"started": "▶", "completed": "✔", "failed": "✖", "fallback": "⚠"}.get(event.status, "·")
            emit(f"[生成] {mark} {event.message}")
        seen = len(current.events)

    task = asyncio.create_task(pipeline.run(job.job_id))
    while not task.done():
        await asyncio.sleep(0.5)
        current = store.get(job.job_id)
        if current is not None:
            flush(current)
    finished = await task
    flush(finished)
    if finished.status.value != "completed":
        raise RunError(f"生成阶段失败：{finished.error or '未知错误'}")
    return finished


async def _review(
    generator_job: Path,
    source: Path,
    run_dir: Path,
    emit: Emit,
    *,
    online: bool,
    inventor_notes: Path | None,
    base_disclosure: Path | None,
):
    from patent_reviewer.config import Settings
    from patent_reviewer.pipeline import run_review

    return await run_review(
        generator_path=generator_job,
        source_path=source,
        output_root=run_dir / "review",
        online=online,
        settings=Settings(),
        inventor_notes=inventor_notes,
        base_disclosure=base_disclosure,
        on_event=lambda message: emit(f"[审查] {message}"),
    )


def archive_notes(run_dir: Path, notes: Path | None) -> Path | None:
    """Keep every round's inventor notes and return a combined file for the Reviewer.

    Facts supplied in an earlier round must stay available as evidence in later rounds,
    otherwise the content already written into the draft would look unsupported again.
    The template in deliverables/ is rewritten on every run, so the filled-in text is
    archived here before anything is overwritten.
    """

    notes_dir = run_dir / "notes"
    if notes is not None:
        notes_dir.mkdir(exist_ok=True)
        text = notes.read_text(encoding="utf-8")
        existing = sorted(notes_dir.glob("notes-*.md"))
        if not any(item.read_text(encoding="utf-8") == text for item in existing):
            (notes_dir / f"notes-{len(existing) + 1:03d}.md").write_text(text, encoding="utf-8")
    archived = sorted(notes_dir.glob("notes-*.md")) if notes_dir.is_dir() else []
    if not archived:
        return None
    combined = notes_dir / "combined.md"
    combined.write_text("\n\n".join(item.read_text(encoding="utf-8") for item in archived), encoding="utf-8")
    return combined


def _deliver(run_dir: Path, artifacts: dict[str, str]) -> dict[str, Path]:
    target = run_dir / DELIVERABLES
    target.mkdir(exist_ok=True)
    delivered: dict[str, Path] = {}
    for key, name in _DELIVERABLE_NAMES.items():
        source = artifacts.get(key)
        if source and Path(source).is_file():
            shutil.copy2(source, target / name)
            delivered[key] = target / name
    figures = artifacts.get("final_figures_dir")
    if figures and Path(figures).is_dir():
        shutil.rmtree(target / "figures", ignore_errors=True)
        shutil.copytree(figures, target / "figures")
    return delivered


APPLICATION_DIR = "专利申请文件"
_APPLICATION_COPY = (
    "claims", "specification", "abstract", "drawings", "request", "combined", "markdown", "report", "zip",
)


@dataclass
class DraftOutcome:
    draft: Any = None
    artifacts: dict[str, str] = field(default_factory=dict)
    error: str | None = None


def _notes_evidence(notes: Path | None):
    if notes is None or not notes.is_file():
        return []
    from patent_drafter.schemas import EvidenceItem
    from patent_reviewer.ingestion.inventor_notes import parse_inventor_notes

    parsed = parse_inventor_notes(notes.read_text(encoding="utf-8"), notes.name)
    return [EvidenceItem(evidence_id=e.evidence_id, section=e.section, text=e.text) for e in parsed.evidence]


def _draft_application(
    run_dir: Path, manifest: dict[str, Any], review, notes: Path | None, online: bool, emit: Emit
) -> DraftOutcome:
    """Draft the patent application files. Never raises: failure is reported, not fatal."""

    try:
        from patent_drafter.config import Settings
        from patent_drafter.exporter import write_application
        from patent_drafter.inputs import load_draft_input
        from patent_drafter.pipeline import draft_application

        disclosure = review.artifacts["final_disclosure_json"] if review is not None else manifest["generator_job"]
        draft_input = load_draft_input(disclosure, manifest["generator_job"], _notes_evidence(notes))
        draft = asyncio.run(draft_application(
            draft_input,
            online=online,
            settings=Settings(),
            on_event=lambda message: emit(f"[起草] {message}"),
        ))
        artifacts = write_application(draft, run_dir / "application")
        return DraftOutcome(draft=draft, artifacts=artifacts)
    except Exception as exc:  # noqa: BLE001 - keep the disclosure deliverables even if drafting fails
        emit(f"[起草] ✖ 申请文件起草失败：{exc}")
        return DraftOutcome(error=f"{type(exc).__name__}: {exc}")


def _deliver_application(run_dir: Path, outcome: DraftOutcome) -> Path | None:
    if outcome.draft is None:
        return None
    target = run_dir / DELIVERABLES / APPLICATION_DIR
    shutil.rmtree(target, ignore_errors=True)
    target.mkdir(parents=True)
    for key in _APPLICATION_COPY:
        source = outcome.artifacts.get(key)
        if source and Path(source).is_file():
            shutil.copy2(source, target / Path(source).name)
    figures = outcome.artifacts.get("figures_dir")
    if figures and Path(figures).is_dir():
        shutil.copytree(figures, target / "figures")
    return target


def _summary_markdown(
    manifest: dict[str, Any], job, requests: list[dict[str, Any]], run_dir: Path, online: bool,
    outcome: DraftOutcome, review_error: str | None,
) -> str:
    lines = [
        "# 请先阅读",
        "",
        f"- 输入：`{manifest['input']}`",
        f"- 运行模式：{'在线（调用大模型）' if online else '离线（仅结构验证，不调用模型）'}",
    ]
    if job is not None:
        final = job.final_report
        lines.extend([
            f"- 交底书固定检查表得分：初审 {job.initial_report.score} → 终审 {final.score}（满分 100）",
            f"- 交底书结论：{'通过固定检查表基线' if final.passed else '仍有待处理问题'}",
            f"- 改稿轮数：{job.metadata.get('revision_rounds', 0)}；终止原因：{job.metadata.get('revision_termination_reason', '-')}",
        ])
        stats = _review_stats(job)
        if stats:
            lines.append("- " + _stats_text(stats))
    else:
        lines.append(f"- 交底书审查改稿：**失败，已改用生成阶段的初稿继续**（{review_error}）")
    generator_fallbacks = manifest.get("generator_fallbacks") or []
    if generator_fallbacks:
        lines.append(f"- ⚠ 生成阶段有 {len(generator_fallbacks)} 个环节的模型调用失败，已改用离线规则完成（该部分质量较低，建议检查网络或端点后重跑）：")
        lines.extend(f"  - {item[:200]}" for item in generator_fallbacks)
    lines.append("")
    if not online:
        lines.extend([
            "> 离线模式只验证流程和文件结构：交底书只执行 18 项确定性规则，申请文件由规则按交底书字段排版，",
            "> 文字质量不是模型撰写的，**不能**作为正式申请文件使用。请配置 API 后以在线模式重新运行。",
            "",
        ])

    lines.extend(["## 专利申请文件", ""])
    if outcome.draft is not None:
        draft = outcome.draft
        report = draft.final_report
        lines.extend([
            f"- 位置：`deliverables/{APPLICATION_DIR}/`（含权利要求书、说明书、说明书摘要、说明书附图、请求书信息，以及合并版 Word）",
            f"- 形式与一致性检查：初检 {draft.initial_report.score} → 终检 {report.score}；"
            f"{'未发现严重或重要问题' if report.passed else '仍有严重或重要问题，见《申请文件检查报告.md》'}",
            f"- 权利要求 {len(draft.claims.claims)} 项；说明书附图 {len(draft.figures)} 幅；摘要 {len(draft.abstract.text)} 字",
        ])
        for item in draft.fallbacks:
            lines.append(f"- 回退：{item}")
        severe = [f for f in report.findings if f.severity in ("critical", "major")]
        if severe:
            lines.extend(["", "仍需处理的严重/重要问题：", ""])
            lines.extend(f"- [{f.location}] {f.message}" for f in severe[:10])
        lines.append("")
    else:
        lines.extend([f"申请文件起草失败：{outcome.error}。交底书不受影响。", ""])

    if requests:
        lines.extend([
            "## 还需要你补充的内容",
            "",
            "下列检查项缺少论文以外的原始事实，系统不会替你编造（不补充也能得到完整的申请文件，补充后质量更高）：",
            "",
            "| 检查项 | 严重程度 | 状态 | 说明 |",
            "| --- | --- | --- | --- |",
        ])
        for item in requests:
            reason = (item["reason"] or "").replace("|", "／").replace("\n", " ")
            lines.append(f"| `{item['check_id']}` {item['title']} | {item['severity']} | {item['status']} | {reason[:120]} |")
        lines.extend([
            "",
            "**下一步（可选）**：打开 `deliverables/04_发明人补充材料.md`，在每节“补充内容”下写入真实的技术事实，然后运行：",
            "",
            "```bash",
            f"patentclaw revise {run_dir} --inventor-notes {run_dir / DELIVERABLES / '04_发明人补充材料.md'}",
            "```",
            "",
            "该命令会重跑审查与改稿并重新起草申请文件（不会重新解析和生成初稿）。",
            "",
        ])
    lines.extend([
        "## 提交前必须人工完成",
        "",
        "- 填写申请人、发明人、联系人等（`请求书信息.docx`）；发明人按创造性贡献确认，不等同于论文作者。",
        "- 由专利代理师做专利检索，核实论文、预印本和开源代码的公开日期对新颖性的影响，确定最终保护范围。",
        "- 由发明人核对全部技术事实、参数和附图。",
        "",
        "## 交付文件（`deliverables/`）",
        "",
        "| 文件 | 内容 |",
        "| --- | --- |",
        f"| `{APPLICATION_DIR}/` | 专利申请文件全套（权利要求书、说明书、摘要、附图、请求书信息、检查报告、合并版、压缩包） |",
        "| `01_最终技术交底书.docx` / `02_….md` | 技术交底书最终稿 |",
        "| `03_终审意见.md` / `05_初审意见.md` | 30 项固定检查表的终审与初审结果 |",
        "| `04_发明人补充材料.md` | 待发明人补充的材料模板 |",
        "| `06_附图.zip` / `figures/` | 重绘的专利附图 |",
        "| `07_变更记录.json` | 交底书每处修改的前后对比 |",
        "| `08_生成初稿.docx` | 生成阶段的交底书初稿 |",
        "",
        "评分只用于定位材料风险，不代表授权概率；本工具不替代专利代理师的检索、权利要求把关和法律意见。",
        "",
    ])
    return "\n".join(lines)


def _review_stats(job) -> dict[str, int]:
    """Outcome counts of the per-issue revision agents; model_errors counts agent calls that raised."""

    stats: dict[str, int] = {}
    for attempt in job.revision_attempts:
        stats[attempt.outcome] = stats.get(attempt.outcome, 0) + 1
        if attempt.outcome == "rejected" and attempt.reason.startswith("Issue revision agent failed"):
            stats["model_errors"] = stats.get("model_errors", 0) + 1
    return stats


def stats_line(stats: dict[str, int]) -> str:
    return _stats_text(stats)


def _stats_text(stats: dict[str, int]) -> str:
    return (
        f"改稿记录：修改 {stats.get('modified', 0)} 次、阻塞 {stats.get('blocked', 0)} 次（需发明人补充）、"
        f"无需修改 {stats.get('no_change', 0)} 次、被拒绝 {stats.get('rejected', 0)} 次"
        f"（其中模型调用失败 {stats.get('model_errors', 0)} 次）"
    )


def _finish(
    run_dir: Path, manifest: dict[str, Any], job, online: bool, outcome: DraftOutcome, review_error: str | None = None
) -> RunResult:
    from patent_reviewer.exporters.requests import build_inventor_requests

    requests = build_inventor_requests(job) if job is not None else []
    delivered = _deliver(run_dir, job.artifacts) if job is not None else {}
    target = run_dir / DELIVERABLES
    target.mkdir(exist_ok=True)
    gen = manifest.get("generator_artifacts", {})
    if job is None:
        # 审查失败：把生成阶段的初稿作为交底书交付
        for key, name in (("docx", "01_最终技术交底书.docx"), ("markdown", "02_最终技术交底书.md")):
            if gen.get(key) and Path(gen[key]).is_file():
                shutil.copy2(gen[key], target / name)
                delivered[f"generator_{key}"] = target / name
    if gen.get("docx") and Path(gen["docx"]).is_file():
        shutil.copy2(gen["docx"], target / "08_生成初稿.docx")
    application_dir = _deliver_application(run_dir, outcome)
    summary = target / "00_请先阅读.md"
    summary.write_text(_summary_markdown(manifest, job, requests, run_dir, online, outcome, review_error), encoding="utf-8")
    delivered["summary"] = summary
    result = RunResult(
        run_dir=run_dir,
        online=online,
        initial_score=job.initial_report.score if job else None,
        final_score=job.final_report.score if job else None,
        passed=job.final_report.passed if job else None,
        unresolved=[
            {"check_id": r["check_id"], "title": r["title"], "severity": r["severity"], "status": r["status"]}
            for r in requests
        ],
        request_count=len(requests),
        deliverables=delivered,
        review_error=review_error,
        draft_dir=application_dir,
        draft_error=outcome.error,
        review_stats=_review_stats(job) if job is not None else {},
        draft_fallbacks=list(outcome.draft.fallbacks) if outcome.draft is not None else [],
        generator_fallbacks=list(manifest.get("generator_fallbacks") or []),
    )
    if outcome.draft is not None:
        report = outcome.draft.final_report
        result.draft_score = report.score
        result.draft_passed = report.passed
        result.draft_severe = [f.message for f in report.findings if f.severity in ("critical", "major")]
    return result


def _review_record(job, notes: Path | None, base: Path | None) -> dict[str, Any]:
    return {
        "review_job_id": job.job_id,
        "review_job_json": job.artifacts["job_json"],
        "final_disclosure_json": job.artifacts["final_disclosure_json"],
        "inventor_notes": str(notes) if notes else None,
        "base_disclosure": str(base) if base else None,
        "initial_score": job.initial_report.score,
        "final_score": job.final_report.score,
        "passed": job.final_report.passed,
        "unresolved_check_ids": job.metadata.get("unresolved_check_ids", []),
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }


def run_pipeline(
    input_path: Path,
    out_dir: Path,
    *,
    online: bool,
    rounds: int | None = None,
    inventor_notes: Path | None = None,
    draft: bool = True,
    emit: Emit = print,
) -> RunResult:
    input_path = input_path.resolve()
    run_dir = (out_dir / f"{datetime.now():%Y%m%d-%H%M%S}-{slugify(input_path.name)}").resolve()
    run_dir.mkdir(parents=True)
    _set_mode(online, rounds)
    manifest: dict[str, Any] = {
        "patentclaw_version": __version__,
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "input": str(input_path),
        "online": online,
        "generator_job": None,
        "generator_artifacts": {},
        "reviews": [],
    }
    _write_manifest(run_dir, manifest)
    emit(f"运行目录：{run_dir}")

    generated = asyncio.run(_generate(input_path, run_dir, emit))
    manifest["generator_job"] = generated.artifacts["json"]
    manifest["generator_artifacts"] = dict(generated.artifacts)
    manifest["generator_fallbacks"] = [
        f"{item['agent']}：{item['reason']}" for item in generated.metadata.get("fallback_stages", [])
    ]
    _write_manifest(run_dir, manifest)

    combined = archive_notes(run_dir, inventor_notes)
    review = None
    review_error: str | None = None
    try:
        review = asyncio.run(_review(
            Path(generated.artifacts["json"]), input_path, run_dir, emit,
            online=online, inventor_notes=combined, base_disclosure=None,
        ))
        manifest["reviews"].append(_review_record(review, combined, None))
    except Exception as exc:  # noqa: BLE001 - fall back to the Generator draft instead of stopping
        review_error = f"{type(exc).__name__}: {exc}"
        manifest["review_error"] = review_error
        emit(f"[审查] ✖ 审查改稿失败：{exc}；改用生成阶段的初稿继续")
    outcome = _draft_application(run_dir, manifest, review, combined, online, emit) if draft else DraftOutcome(error="已用 --no-draft 跳过")
    manifest["application"] = outcome.artifacts or None
    _write_manifest(run_dir, manifest)
    return _finish(run_dir, manifest, review, online, outcome, review_error)


def revise_run(
    run_dir: Path,
    *,
    inventor_notes: Path | None,
    rounds: int | None = None,
    fresh: bool = False,
    source: Path | None = None,
    draft: bool = True,
    emit: Emit = print,
) -> RunResult:
    run_dir = run_dir.resolve()
    manifest = _read_manifest(run_dir)
    online = bool(manifest["online"])
    if not manifest.get("generator_job") or not Path(manifest["generator_job"]).is_file():
        raise RunError("该运行目录缺少生成阶段的 job.json，无法继续改稿；请重新执行 patentclaw run")
    source_path = (source or Path(manifest["input"])).resolve()
    if not source_path.exists():
        raise RunError(f"找不到原始论文 {source_path}；可用 --source 指定新位置")
    base: Path | None = None
    if not fresh and manifest["reviews"]:
        candidate = Path(manifest["reviews"][-1]["final_disclosure_json"])
        if candidate.is_file():
            base = candidate
    _set_mode(online, rounds)
    emit(f"运行目录：{run_dir}")
    combined = archive_notes(run_dir, inventor_notes)
    review = asyncio.run(_review(
        Path(manifest["generator_job"]), source_path, run_dir, emit,
        online=online, inventor_notes=combined, base_disclosure=base,
    ))
    manifest["reviews"].append(_review_record(review, combined, base))
    outcome = _draft_application(run_dir, manifest, review, combined, online, emit) if draft else DraftOutcome(error="已用 --no-draft 跳过")
    manifest["application"] = outcome.artifacts or None
    _write_manifest(run_dir, manifest)
    return _finish(run_dir, manifest, review, online, outcome)


def redraft_run(run_dir: Path, *, emit: Emit = print) -> RunResult:
    """Re-run only the application drafting on an existing run (no parsing, generation or review)."""

    from patent_reviewer.schemas import ReviewJob

    run_dir = run_dir.resolve()
    manifest = _read_manifest(run_dir)
    online = bool(manifest["online"])
    if not manifest.get("generator_job") or not Path(manifest["generator_job"]).is_file():
        raise RunError("该运行目录缺少生成阶段的 job.json，无法起草；请重新执行 patentclaw run")
    review = None
    if manifest["reviews"]:
        review_job = Path(manifest["reviews"][-1]["review_job_json"])
        if review_job.is_file():
            review = ReviewJob.model_validate_json(review_job.read_text(encoding="utf-8"))
    _set_mode(online, None)
    emit(f"运行目录：{run_dir}")
    combined = archive_notes(run_dir, None)
    outcome = _draft_application(run_dir, manifest, review, combined, online, emit)
    manifest["application"] = outcome.artifacts or None
    _write_manifest(run_dir, manifest)
    return _finish(run_dir, manifest, review, online, outcome, manifest.get("review_error") if review is None else None)
