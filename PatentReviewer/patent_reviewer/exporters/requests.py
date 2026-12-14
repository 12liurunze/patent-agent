from __future__ import annotations

from typing import Any

from ..ingestion.normalizer import tokenize_technical_text
from ..reporting import FAILING_STATUSES
from ..schemas import ReviewJob, Severity

_SEVERITY_ORDER = {Severity.critical: 0, Severity.major: 1, Severity.minor: 2, Severity.note: 3}
_STATUS_LABELS = {"fail": "未通过", "needs_human_review": "需人工复核"}

PLACEHOLDER = "待填写"


def build_inventor_requests(job: ReviewJob) -> list[dict[str, Any]]:
    """Collect what only the inventor can supply, one entry per unresolved checklist item."""

    report = job.final_report
    if report is None:
        return []
    findings_by_check: dict[str, list] = {}
    for finding in report.findings:
        findings_by_check.setdefault(finding.check_id, []).append(finding)
    latest_attempt = {}
    for attempt in job.revision_attempts:
        latest_attempt[attempt.check_id] = attempt

    requests: list[dict[str, Any]] = []
    unresolved = [item for item in report.checklist if item.status in FAILING_STATUSES]
    for item in sorted(unresolved, key=lambda value: (_SEVERITY_ORDER[value.severity], value.check_id)):
        findings = findings_by_check.get(item.check_id, [])
        attempt = latest_attempt.get(item.check_id)
        materials = list(dict.fromkeys(attempt.requested_materials)) if attempt else []
        if not materials:
            materials = [
                finding.suggested_revision for finding in findings if finding.suggested_revision
            ][:3]
        requests.append({
            "check_id": item.check_id,
            # “问题”写仍然存在的问题（终审判定的理由），而不是上一次改稿 Agent 做了什么
            "reason": item.reason or (findings[0].issue if findings else "") or (attempt.reason if attempt else ""),
            "last_attempt": attempt.reason if attempt and attempt.reason else "",
            "title": item.title,
            "severity": item.severity.value,
            "status": item.status.value,
            "requested_materials": materials,
            "target_paths": list(dict.fromkeys(f.target_path for f in findings)),
            "outcome": attempt.outcome if attempt else "",
        })
    return requests


def _extra_confirmations(job: ReviewJob) -> list[str]:
    """Open points for the inventor; near-duplicates (the same gap worded twice) are merged."""

    items: list[str] = []
    if job.final_disclosure is not None:
        items.extend(job.final_disclosure.inventor_confirmation_items)
    items.extend(str(x) for x in job.input.generator_metadata.get("unsupported_items", []))
    kept: list[str] = []
    kept_tokens: list[set[str]] = []
    for item in dict.fromkeys(value.strip() for value in items if value.strip()):
        tokens = tokenize_technical_text(item)
        if any(tokens and other and len(tokens & other) / min(len(tokens), len(other)) >= 0.6 for other in kept_tokens):
            continue
        kept.append(item)
        kept_tokens.append(tokens)
    return kept


def inventor_requests_markdown(job: ReviewJob) -> str:
    requests = build_inventor_requests(job)
    extras = _extra_confirmations(job)
    lines = [
        "# 发明人补充材料",
        "",
        "> 这是系统无法仅凭论文原文解决的问题清单。请在每一节“**补充内容**”下面写下论文之外的**真实**技术事实：",
        "> 参数、实现步骤、系统结构、数据来源、实验数据及其出处等。不要编造；暂时无法确认的条目保留“待填写”，系统会忽略。",
        "> 保存后重新运行：",
        ">",
        "> - 一键流程：`patentclaw revise <运行目录> --inventor-notes inventor_requests.md`",
        "> - 单独使用审查模块：`patent-reviewer run ... --inventor-notes inventor_requests.md`",
        "> ",
        "> 每一节标题中的 `[检查项编号]` 请保留，系统据此把材料优先交给对应问题的改稿 Agent。",
        "",
    ]
    if not requests and not extras:
        lines.append("当前没有需要发明人补充的材料。")
        return "\n".join(lines) + "\n"
    for item in requests:
        lines.extend([
            f"## [{item['check_id']}] {item['title']}",
            "",
            f"- 严重程度：{item['severity']}；状态：{_STATUS_LABELS.get(item['status'], item['status'])}",
        ])
        if item["reason"]:
            lines.append(f"- 问题：{item['reason']}")
        if item["last_attempt"] and item["outcome"] != "blocked":
            lines.append(f"- 上一轮改稿已做：{item['last_attempt']}")
        if item["target_paths"]:
            lines.append(f"- 涉及字段：{', '.join(item['target_paths'])}")
        lines.extend(["", "**需要补充**:", ""])
        lines.extend([f"- {material}" for material in item["requested_materials"]] or ["- 请补充能使该检查项通过的事实依据"])
        lines.extend(["", "**补充内容**:", "", PLACEHOLDER, ""])
    if extras:
        lines.extend(["## 其他需要发明人确认的事项", "", "**需要补充**:", ""])
        lines.extend([f"- {item}" for item in extras])
        lines.extend(["", "**补充内容**:", "", PLACEHOLDER, ""])
    return "\n".join(lines)
