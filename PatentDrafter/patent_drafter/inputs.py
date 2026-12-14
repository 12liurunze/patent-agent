from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .schemas import Disclosure, DraftInput, EvidenceItem, FigureSpec


def _locate_job(path: Path) -> Path:
    if path.is_file():
        return path
    for candidate in (path / "job.json", path / "artifacts" / "job.json"):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"找不到 Generator 的 job.json：{path}")


def load_draft_input(
    disclosure_path: str | Path,
    generator_job_path: str | Path | None = None,
    extra_evidence: list[EvidenceItem] | None = None,
) -> DraftInput:
    """Build the drafting input from a reviewed disclosure and (optionally) the Generator job.

    disclosure_path: PatentReviewer 的 final_disclosure.json；也接受含 "disclosure" 字段的 job.json。
    generator_job_path: PatentGenerator 的 job.json，提供证据账本、方案步骤和重绘附图。
    """

    path = Path(disclosure_path)
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data.get("disclosure"), dict):
        generator_job_path = generator_job_path or path
        data = data["disclosure"]
    disclosure = Disclosure.model_validate(data)

    job: dict[str, Any] = {}
    if generator_job_path:
        job_file = _locate_job(Path(generator_job_path))
        job = json.loads(job_file.read_text(encoding="utf-8"))

    solution = job.get("solution") if isinstance(job.get("solution"), dict) else {}
    invention = job.get("invention") if isinstance(job.get("invention"), dict) else {}
    package = job.get("evidence_package") if isinstance(job.get("evidence_package"), dict) else {}
    paper = job.get("paper") if isinstance(job.get("paper"), dict) else {}

    figures = [
        FigureSpec.model_validate({key: value for key, value in item.items() if key in FigureSpec.model_fields})
        for item in package.get("patent_figures", [])
        if isinstance(item, dict)
    ]
    evidence = [
        EvidenceItem(evidence_id=str(item.get("evidence_id", "")), section=str(item.get("section", "")), text=str(item.get("text", "")))
        for item in job.get("evidence", [])
        if isinstance(item, dict) and item.get("evidence_id")
    ]
    evidence.extend(extra_evidence or [])
    return DraftInput(
        disclosure=disclosure,
        method_steps=[str(item) for item in solution.get("method_steps", [])],
        components=[str(item) for item in solution.get("components", [])],
        features=[item for item in invention.get("features", []) if isinstance(item, dict)],
        figures=figures,
        evidence=evidence,
        evidence_mapping={str(k): [str(i) for i in v] for k, v in (package.get("evidence_mapping") or {}).items() if isinstance(v, list)},
        source_title=str(paper.get("title", "")),
        source_name=str(job.get("input_name", "")),
    )
