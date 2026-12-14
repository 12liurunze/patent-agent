from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .agents import DraftAgents
from .config import Settings, get_settings
from .gateway import DraftError, Gateway, ModelGateway
from .normalize import (
    ABSTRACT_LIMIT,
    clean_title,
    normalize_abstract,
    normalize_claims,
    normalize_specification,
    truncate_abstract,
)
from .offline import offline_abstract, offline_claims, offline_specification
from .request_form import build_request_form
from .rules import group_by_part, run_checks
from .schemas import (
    ApplicationDraft,
    CheckReport,
    ClaimSet,
    DraftInput,
    PatentAbstract,
    RepairRecord,
    Specification,
)

Emit = Callable[[str], None]


@dataclass
class _State:
    title: str
    claims: ClaimSet
    spec: Specification
    abstract: PatentAbstract


def _check(state: _State, draft_input: DraftInput) -> CheckReport:
    return run_checks(
        title=state.title, claims=state.claims, spec=state.spec, abstract=state.abstract, figures=draft_input.figures
    )


def _severe(report: CheckReport) -> int:
    return sum(1 for item in report.findings if item.severity in ("critical", "major"))


async def draft_application(
    draft_input: DraftInput,
    *,
    online: bool,
    settings: Settings | None = None,
    gateway: Gateway | None = None,
    on_event: Emit | None = None,
) -> ApplicationDraft:
    """Draft claims, specification and abstract, then check and repair until they pass.

    Online: model agents write each part; a failed model call falls back to the rule-based
    draft for that part (recorded in `fallbacks`) so the run never stops for a transient error.
    The check-and-repair loop keeps a model revision only if the weighted check score improves.
    """

    emit = on_event or (lambda _message: None)
    settings = settings or get_settings()
    notes: list[str] = []
    fallbacks: list[str] = []
    repairs: list[RepairRecord] = []
    title = clean_title(draft_input.disclosure.invention_title or draft_input.source_title or "")
    agents = DraftAgents(gateway or ModelGateway(settings), settings.max_evidence_chars) if online else None

    async def attempt(label: str, online_call, offline_value):
        if agents is None:
            return offline_value()
        try:
            return await online_call()
        except DraftError as exc:
            fallbacks.append(f"{label}：模型调用失败，已回退为规则生成（{exc}）")
            emit(f"{label}：模型调用失败，回退为规则生成")
            return offline_value()

    if agents is not None and len(title) > 25:
        try:
            title = await agents.title(draft_input, title) or title
        except DraftError:
            notes.append("发明名称超过25字，自动缩写失败，请人工缩短")

    emit("撰写权利要求书")
    claims = normalize_claims(await attempt(
        "权利要求书",
        lambda: agents.claims(draft_input, title),  # type: ignore[union-attr]
        lambda: offline_claims(draft_input, title),
    ))
    emit("撰写说明书")
    spec = normalize_specification(await attempt(
        "说明书",
        lambda: agents.specification(draft_input, title, claims),  # type: ignore[union-attr]
        lambda: offline_specification(draft_input, title, claims),
    ))
    emit("撰写说明书摘要")
    abstract = normalize_abstract(await attempt(
        "说明书摘要",
        lambda: agents.abstract(draft_input, title, claims, spec),  # type: ignore[union-attr]
        lambda: offline_abstract(draft_input, title, draft_input.figures),
    ))
    state = _State(title, claims, spec, abstract)

    initial = _check(state, draft_input)
    emit(f"初检：{initial.score}/100，严重问题 {_severe(initial)} 项")
    report = initial

    if agents is not None:
        for round_number in range(1, settings.max_repair_rounds + 1):
            grouped = group_by_part(report.findings)
            targets = [
                part for part in ("title", "claims", "specification", "abstract")
                if any(f.severity in ("critical", "major") for f in grouped.get(part, []))
            ]
            # 附图缺失无法由模型修复，单独说明
            if not targets:
                break
            progressed = False
            for part in targets:
                findings = grouped[part]
                before = report
                try:
                    candidate = await _repair(agents, part, state, findings, draft_input)
                except DraftError as exc:
                    repairs.append(RepairRecord(
                        round_number=round_number, part=part, before_score=before.score, after_score=before.score,
                        accepted=False, finding_codes=[f.code for f in findings], note=f"模型调用失败：{exc}",
                    ))
                    continue
                after = _check(candidate, draft_input)
                accepted = after.score > before.score or (after.score == before.score and _severe(after) < _severe(before))
                repairs.append(RepairRecord(
                    round_number=round_number, part=part, before_score=before.score, after_score=after.score,
                    accepted=accepted, finding_codes=[f.code for f in findings],
                ))
                emit(f"第{round_number}轮修复“{_PART_LABELS[part]}”：{before.score}→{after.score}（{'采纳' if accepted else '放弃'}）")
                if accepted:
                    state, report, progressed = candidate, after, True
            if not progressed:
                break

    compact = len(state.abstract.text)
    if compact > ABSTRACT_LIMIT:
        state.abstract = state.abstract.model_copy(update={"text": truncate_abstract(state.abstract.text)})
        notes.append(f"摘要原为{compact}字，已按句子边界自动截断到{ABSTRACT_LIMIT}字以内，建议人工润色")
        report = _check(state, draft_input)
    if state.spec.reference_numerals == [] and draft_input.figures:
        notes.append("说明书未列出附图标记表，请对照附图核对标记")
    notes.append("公式以文本形式呈现；如含复杂公式，请在 Word 中用公式编辑器重排")
    unresolved = [f for f in report.findings if f.severity in ("critical", "major")]
    if unresolved:
        notes.append(f"仍有 {len(unresolved)} 项严重问题未能自动解决，详见检查报告")

    request_form = build_request_form(draft_input, state.title, state.claims, state.abstract)
    emit(f"终检：{report.score}/100，{'通过' if report.passed else '仍有严重问题'}")
    return ApplicationDraft(
        title=state.title,
        claims=state.claims,
        specification=state.spec,
        abstract=state.abstract,
        figures=draft_input.figures,
        request_form=request_form,
        initial_report=initial,
        final_report=report,
        repairs=repairs,
        mode="online" if online else "offline",
        fallbacks=fallbacks,
        notes=notes,
    )


_PART_LABELS = {"title": "发明名称", "claims": "权利要求书", "specification": "说明书", "abstract": "说明书摘要"}


async def _repair(agents: DraftAgents, part: str, state: _State, findings, draft_input: DraftInput) -> _State:
    if part == "title":
        return _State(await agents.title(draft_input, state.title) or state.title, state.claims, state.spec, state.abstract)
    if part == "claims":
        context = {"specification": state.spec.model_dump(mode="json")}
        fixed = await agents.repair("claims", state.claims, findings, draft_input, state.title, context)
        return _State(state.title, normalize_claims(fixed), state.spec, state.abstract)  # type: ignore[arg-type]
    if part == "specification":
        context = {"claims": [c.model_dump(mode="json") for c in state.claims.claims]}
        fixed = await agents.repair("specification", state.spec, findings, draft_input, state.title, context)
        return _State(state.title, state.claims, normalize_specification(fixed), state.abstract)  # type: ignore[arg-type]
    context = {"claims": [c.model_dump(mode="json") for c in state.claims.claims]}
    fixed = await agents.repair("abstract", state.abstract, findings, draft_input, state.title, context)
    return _State(state.title, state.claims, state.spec, normalize_abstract(fixed))  # type: ignore[arg-type]
