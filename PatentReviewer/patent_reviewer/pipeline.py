from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .agents import apply_issue_decision, decide_issue_online, revise_issue_online, semantic_review_online
from .checklist import CHECKLIST_VERSION
from .config import Settings, get_settings
from .exporters import export_job_bundle
from .ingestion.generator_adapter import load_review_input
from .ingestion.inventor_notes import load_inventor_notes
from .ingestion.input_validator import validate_review_input
from .policies import load_policy
from .reporting import FAILING_STATUSES, add_resolutions, expand_occurrence_findings, merge_semantic_results
from .revision import apply_revision_plan, build_revision_plan
from .revision.applier import SAFE_REPLACEMENTS, apply_global_wording_replacements
from .rules import RuleEngine
from .schemas import (
    IssueRevisionAttempt,
    ReviewInput,
    ReviewJob,
    ReviewMode,
    ReviewReport,
    RevisionPlan,
    TechnicalDisclosure,
)


async def run_review(generator_path: str | Path, source_path: str | Path,
                     output_root: str | Path | None = None, online: bool = False,
                     settings: Settings | None = None,
                     inventor_notes: str | Path | None = None,
                     base_disclosure: str | Path | None = None,
                     on_event: Callable[[str], None] | None = None) -> ReviewJob:
    """Review and revise a Generator draft.

    inventor_notes: 发明人补充材料文件，其条目作为带 N 编号的证据参与审查与改稿。
    base_disclosure: 以该 final_disclosure.json 作为起点继续改稿，而不是 Generator 初稿。
    on_event: 接收中文进度提示的回调（用于命令行展示）。
    """
    emit = on_event or (lambda _message: None)
    settings = settings or get_settings()
    online = online or settings.enable_semantic_review
    review_input = load_review_input(generator_path, source_path)
    notes_summary: dict[str, object] = {}
    if inventor_notes:
        notes = load_inventor_notes(inventor_notes)
        review_input = review_input.model_copy(update={
            "evidence": [*review_input.evidence, *notes.evidence],
            "generator_metadata": {
                **review_input.generator_metadata,
                "inventor_notes": {
                    "path": notes.path,
                    "evidence_ids": notes.evidence_ids,
                    "by_check": notes.by_check,
                },
            },
        })
        notes_summary = {"path": notes.path, "entries": len(notes.evidence), "by_check": notes.by_check}
        emit(f"已载入发明人补充材料 {len(notes.evidence)} 条（{notes.path}）")
        if not notes.evidence:
            emit("提示：补充材料文件中没有有效条目（空白或仍为“待填写”的条目会被忽略）")
    if base_disclosure:
        base_path = Path(base_disclosure)
        if not base_path.is_file():
            raise FileNotFoundError(f"找不到作为起点的交底书：{base_path}")
        review_input = review_input.model_copy(update={
            "disclosure": TechnicalDisclosure.model_validate_json(base_path.read_text(encoding="utf-8")),
        })
        emit(f"以上一轮最终稿为起点继续改稿：{base_path}")
    errors = validate_review_input(review_input)
    if errors:
        raise ValueError("; ".join(errors))

    policy = load_policy()
    engine = RuleEngine(policy)
    pass_score = int(policy.get("pass_score", 75))
    report = engine.review(review_input)
    if online:
        report = await _online_review(review_input, engine, settings, pass_score)
    else:
        report.limitations.append("离线模式未执行大模型语义核查；事实一致性、无依据扩写和复杂单一性须结合在线模式或人工复核。")
    report = expand_occurrence_findings(report, review_input.disclosure)
    plan = build_revision_plan(report)
    emit(f"初审完成：{report.score}/100，未通过或待复核 {sum(1 for c in report.checklist if c.status in FAILING_STATUSES)} 项")

    revision_attempts: list[IssueRevisionAttempt] = []
    termination_reason = "offline"
    revision_rounds = 0
    if online:
        current_input = review_input
        current_report = report
        changes = []
        termination_reason = "max_rounds_reached"
        best_input, best_report, best_change_count = current_input, current_report, 0
        for round_number in range(1, settings.max_revision_rounds + 1):
            failed_checks = [
                item for item in current_report.checklist
                if item.status in FAILING_STATUSES
            ]
            if not failed_checks:
                termination_reason = "all_checks_resolved"
                break

            revision_rounds = round_number
            emit(f"第 {round_number} 轮改稿：{len(failed_checks)} 个检查项逐项处理")
            current_input, round_attempts, round_changes = await _revise_round(
                current_input, current_report, failed_checks, settings, round_number, emit,
            )
            revision_attempts.extend(round_attempts)
            changes.extend(round_changes)

            if not round_changes:
                termination_reason = "no_safe_changes"
                break
            current_report = await _online_review(
                current_input, engine, settings, pass_score,
            )
            emit(f"第 {round_number} 轮复审：{current_report.score}/100")
            if current_report.score < best_report.score:
                # 本轮改稿让得分下降：回到改稿前的版本并停止，不把更差的稿子交付出去
                emit(f"第 {round_number} 轮改稿后得分从 {best_report.score} 降到 {current_report.score}，已回滚本轮修改")
                current_input, current_report = best_input, best_report
                del changes[best_change_count:]
                termination_reason = "score_regressed"
                break
            best_input, best_report, best_change_count = current_input, current_report, len(changes)

        if not any(item.status in FAILING_STATUSES for item in current_report.checklist):
            termination_reason = "all_checks_resolved"

        final_disclosure = current_input.disclosure
        final_report = current_report
    else:
        global_findings = [
            item for item in report.findings
            if item.check_id == "WR-01" and item.original_text in SAFE_REPLACEMENTS
        ]
        if global_findings:
            final_disclosure, changes = apply_global_wording_replacements(
                review_input.disclosure,
                allowed_paths=list(TechnicalDisclosure.model_fields),
                finding_ids=[item.finding_id for item in global_findings],
                round_number=0,
                terms=list(dict.fromkeys(item.original_text for item in global_findings)),
            )
            remaining_plan = RevisionPlan(actions=[
                action for action in plan.actions
                if not (
                    action.target_path in TechnicalDisclosure.model_fields
                    and action.before in SAFE_REPLACEMENTS
                )
            ], blocked_actions=plan.blocked_actions)
            revised, safe_changes = apply_revision_plan(final_disclosure, remaining_plan)
            final_disclosure, changes = revised, [*changes, *safe_changes]
        else:
            final_disclosure, changes = apply_revision_plan(review_input.disclosure, plan)
        final_input = review_input.model_copy(update={"disclosure": final_disclosure})
        final_report = engine.review(final_input)
        final_report.limitations.append("离线模式未执行大模型语义终审；当前终审结论仅表示未发现额外的确定性规则问题。")
    final_report = add_resolutions(report, final_report)
    unresolved_findings = [
        item.finding_id for item in final_report.findings
        if any(
            check.check_id == item.check_id and check.status in FAILING_STATUSES
            for check in final_report.checklist
        )
    ]
    unresolved_checks = [
        item.check_id for item in final_report.checklist
        if item.status in FAILING_STATUSES
    ]
    root = Path(output_root) if output_root is not None else settings.output_root
    job = ReviewJob(
        job_id=f"review-{uuid4().hex[:12]}", mode=ReviewMode.online if online else ReviewMode.offline,
        input=review_input, initial_report=report, revision_plan=plan,
        final_disclosure=final_disclosure, final_report=final_report, changes=changes,
        revision_attempts=revision_attempts,
        completed_at=datetime.now(timezone.utc),
        metadata={"policy_id": policy.get("policy_id"), "checklist_version": CHECKLIST_VERSION,
                  "model": settings.openai_model if online else None,
                  "max_revision_rounds": settings.max_revision_rounds if online else 0,
                  "revision_rounds": revision_rounds,
                  "revision_termination_reason": termination_reason,
                  "unresolved_check_ids": unresolved_checks,
                  "unresolved_finding_ids": unresolved_findings,
                  "inventor_notes": notes_summary or None,
                  "base_disclosure": str(base_disclosure) if base_disclosure else None},
    )
    export_job_bundle(job, root / job.job_id)
    return job


async def _revise_round(
    current_input: ReviewInput,
    current_report: ReviewReport,
    failed_checks: list,
    settings: Settings,
    round_number: int,
    emit: Callable[[str], None],
) -> tuple[ReviewInput, list[IssueRevisionAttempt], list]:
    """One revision round: deterministic wording fixes, then one isolated agent per failed check.

    The agents run concurrently against the same starting text; their patches are then applied
    one by one in checklist order. A patch whose fragment was changed by an earlier patch is
    stale, so that agent is asked again against the current text.
    """

    attempts: list[IssueRevisionAttempt] = []
    changes: list = []
    pending: list[tuple] = []
    for evaluation in failed_checks:
        findings = [item for item in current_report.findings if item.check_id == evaluation.check_id]
        global_findings = [
            item for item in findings
            if item.check_id == "WR-01" and item.original_text in SAFE_REPLACEMENTS
        ]
        if global_findings:
            global_ids = [item.finding_id for item in global_findings]
            revised, global_changes = apply_global_wording_replacements(
                current_input.disclosure,
                allowed_paths=list(TechnicalDisclosure.model_fields),
                finding_ids=global_ids,
                round_number=round_number,
                terms=list(dict.fromkeys(item.original_text for item in global_findings)),
            )
            if global_changes:
                attempts.append(IssueRevisionAttempt(
                    round_number=round_number,
                    check_id=evaluation.check_id,
                    finding_ids=global_ids,
                    allowed_target_paths=list(TechnicalDisclosure.model_fields),
                    outcome="modified",
                    reason="对纯专利文体术语执行跨字段确定性替换。",
                    changes=global_changes,
                ))
                current_input = current_input.model_copy(update={"disclosure": revised})
                changes.extend(global_changes)
                findings = [item for item in findings if item.finding_id not in set(global_ids)]
                if not findings:
                    continue
        pending.append((evaluation, findings))

    round_base = current_input
    semaphore = asyncio.Semaphore(max(1, settings.max_concurrency))

    async def decide(evaluation, findings):
        async with semaphore:
            try:
                return await decide_issue_online(round_base, evaluation, findings, settings)
            except Exception as exc:  # Keep one failed issue agent from aborting all other issues.
                return exc

    decisions = await asyncio.gather(*(decide(evaluation, findings) for evaluation, findings in pending))

    for (evaluation, findings), decision in zip(pending, decisions):
        result = None
        if not isinstance(decision, Exception):
            result = apply_issue_decision(current_input, evaluation, findings, decision, round_number)
            stale = (
                result.attempt.outcome == "rejected"
                and current_input.disclosure != round_base.disclosure
            )
            if stale:
                try:
                    result = await revise_issue_online(current_input, evaluation, findings, settings, round_number)
                except Exception as exc:  # noqa: BLE001
                    decision, result = exc, None
        if result is None:
            attempts.append(IssueRevisionAttempt(
                round_number=round_number,
                check_id=evaluation.check_id,
                finding_ids=[item.finding_id for item in findings],
                allowed_target_paths=list(dict.fromkeys(
                    item.target_path for item in findings
                    if item.target_path in TechnicalDisclosure.model_fields
                )),
                outcome="rejected",
                reason=f"Issue revision agent failed: {decision}",
            ))
            emit(f"  {evaluation.check_id}：模型调用失败")
            continue
        attempts.append(result.attempt)
        emit(f"  {evaluation.check_id}：{_OUTCOME_LABELS.get(result.attempt.outcome, result.attempt.outcome)}")
        if result.attempt.changes:
            changes.extend(result.attempt.changes)
            current_input = current_input.model_copy(update={"disclosure": result.disclosure})
    return current_input, attempts, changes


_OUTCOME_LABELS = {
    "modified": "已修改",
    "blocked": "需发明人补充材料",
    "no_change": "无需修改",
    "rejected": "补丁被拒绝",
}


async def _online_review(
    review_input: ReviewInput,
    engine: RuleEngine,
    settings: Settings,
    pass_score: int,
) -> ReviewReport:
    report = engine.review(review_input)
    semantic = await semantic_review_online(review_input, settings)
    report = merge_semantic_results(
        report,
        semantic.evaluations,
        semantic.findings,
        pass_score,
    )
    return expand_occurrence_findings(report, review_input.disclosure)
