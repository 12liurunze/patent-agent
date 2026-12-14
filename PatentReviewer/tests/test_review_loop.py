"""Revision loop behaviour: rollback on score regression, concurrent agents, stale patches."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from patent_reviewer.agents.revision_agent import DisclosureFragmentPatch, IssueRevisionDecision
from patent_reviewer.config import Settings
from patent_reviewer.pipeline import run_review
from patent_reviewer.schemas import (
    CheckStatus,
    ChecklistEvaluation,
    ReviewDimension,
    ReviewFinding,
    ReviewReport,
    Severity,
)

from test_pipeline import write_fixture


def _report(score: int, failing: dict[str, str]) -> ReviewReport:
    """failing: check_id -> target_path for each failed check."""

    checklist, findings = [], []
    for check_id, path in failing.items():
        checklist.append(ChecklistEvaluation(
            check_id=check_id, dimension=ReviewDimension.patent_style, title=check_id,
            severity=Severity.minor, status=CheckStatus.failed, evaluator="llm", reason="待修订",
        ))
        findings.append(ReviewFinding(
            finding_id=f"F-{check_id}", check_id=check_id, dimension=ReviewDimension.patent_style,
            severity=Severity.minor, code=check_id, target_section=path, target_path=path,
            issue="待修订", risk="-",
        ))
    if not failing:
        checklist.append(ChecklistEvaluation(
            check_id="WR-03", dimension=ReviewDimension.patent_style, title="WR-03",
            severity=Severity.minor, status=CheckStatus.passed, evaluator="llm",
        ))
    return ReviewReport(legal_baseline="test", score=score, passed=not failing, findings=findings, checklist=checklist)


def _settings(tmp_path: Path, **extra) -> Settings:
    return Settings(openai_api_key="test", output_root=tmp_path / "out", **extra)


def _patch(check_id: str, path: str, before: str, after: str) -> IssueRevisionDecision:
    return IssueRevisionDecision(check_id=check_id, outcome="modified", patches=[DisclosureFragmentPatch(
        target_path=path, original_fragment=before, replacement_fragment=after, finding_ids=[f"F-{check_id}"],
    )])


@pytest.mark.asyncio
async def test_a_round_that_lowers_the_score_is_rolled_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    generator, source = write_fixture(tmp_path)
    scores = iter([80, 60])  # 初审 80，改稿后复审 60

    async def fake_online_review(*args, **kwargs):
        return _report(next(scores), {"WR-03": "background"})

    async def fake_decide(review_input, evaluation, findings, settings):
        before = review_input.disclosure.background[0]
        return _patch("WR-03", "background", before, before + "（改坏了）")

    monkeypatch.setattr("patent_reviewer.pipeline._online_review", fake_online_review)
    monkeypatch.setattr("patent_reviewer.pipeline.decide_issue_online", fake_decide)

    job = await run_review(generator, source, online=True, settings=_settings(tmp_path, max_revision_rounds=3))

    assert job.metadata["revision_termination_reason"] == "score_regressed"
    assert job.final_report.score == 80
    assert "改坏了" not in job.final_disclosure.background[0]
    assert job.changes == []


@pytest.mark.asyncio
async def test_issue_agents_run_concurrently_and_stale_patches_are_redone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    generator, source = write_fixture(tmp_path)
    reports = iter([
        _report(70, {"WR-03": "background", "WR-04": "background", "CO-01": "technical_field"}),
        _report(100, {}),
    ])
    active = 0
    peak = 0
    calls: list[tuple[str, str]] = []

    async def fake_online_review(*args, **kwargs):
        return next(reports)

    async def fake_decide(review_input, evaluation, findings, settings):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        background = review_input.disclosure.background[0]
        calls.append((evaluation.check_id, background))
        if evaluation.check_id == "CO-01":
            field = review_input.disclosure.technical_field
            return _patch("CO-01", "technical_field", field, field + "（领域已改）")
        # WR-03 改写了这句话，WR-04 基于旧文本的补丁随之失效，需要基于新文本重做
        if evaluation.check_id == "WR-03":
            return _patch("WR-03", "background", background, background.replace("有限", "不足"))
        return _patch("WR-04", "background", background, background + "（WR-04）")

    monkeypatch.setattr("patent_reviewer.pipeline._online_review", fake_online_review)
    monkeypatch.setattr("patent_reviewer.pipeline.decide_issue_online", fake_decide)
    monkeypatch.setattr("patent_reviewer.agents.revision_agent.decide_issue_online", fake_decide)

    job = await run_review(generator, source, online=True, settings=_settings(tmp_path, max_revision_rounds=1))

    assert peak == 3
    background = job.final_disclosure.background[0]
    assert background == "现有设备异常检测对复杂时序模式的识别能力不足。（WR-04）"
    assert job.final_disclosure.technical_field.endswith("（领域已改）")
    outcomes = {attempt.check_id: attempt.outcome for attempt in job.revision_attempts}
    assert outcomes == {"WR-03": "modified", "WR-04": "modified", "CO-01": "modified"}
    # WR-04 第一次基于旧文本，重做时基于已含 WR-03 修改的文本
    assert [check for check, _ in calls].count("WR-04") == 2
    assert calls[-1] == ("WR-04", background.removesuffix("（WR-04）"))


@pytest.mark.asyncio
async def test_a_failing_issue_agent_does_not_stop_the_others(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    generator, source = write_fixture(tmp_path)
    reports = iter([_report(70, {"WR-03": "background", "CO-01": "technical_field"}), _report(90, {"WR-03": "background"})])

    async def fake_online_review(*args, **kwargs):
        return next(reports)

    async def fake_decide(review_input, evaluation, findings, settings):
        if evaluation.check_id == "WR-03":
            raise RuntimeError("endpoint down")
        field = review_input.disclosure.technical_field
        return _patch("CO-01", "technical_field", field, field + "（已改）")

    monkeypatch.setattr("patent_reviewer.pipeline._online_review", fake_online_review)
    monkeypatch.setattr("patent_reviewer.pipeline.decide_issue_online", fake_decide)

    job = await run_review(generator, source, online=True, settings=_settings(tmp_path, max_revision_rounds=1))

    attempts = {attempt.check_id: attempt for attempt in job.revision_attempts}
    assert attempts["WR-03"].outcome == "rejected" and "endpoint down" in attempts["WR-03"].reason
    assert attempts["CO-01"].outcome == "modified"
    assert job.final_report.score == 90
