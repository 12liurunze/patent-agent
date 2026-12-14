from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ClaimCategory = Literal["method", "system", "medium", "other"]
Severity = Literal["critical", "major", "minor", "note"]
Part = Literal["title", "claims", "specification", "abstract", "drawings"]


class Disclosure(BaseModel):
    """Reviewed technical disclosure (PatentReviewer final_disclosure.json)."""

    invention_title: str = ""
    technical_field: str = ""
    background: list[str] = Field(default_factory=list)
    prior_art_defects: list[str] = Field(default_factory=list)
    technical_problem: list[str] = Field(default_factory=list)
    overall_solution: str = ""
    detailed_steps: list[str] = Field(default_factory=list)
    key_innovations: list[str] = Field(default_factory=list)
    beneficial_effects: list[str] = Field(default_factory=list)
    embodiments: list[str] = Field(default_factory=list)
    experimental_evidence: list[str] = Field(default_factory=list)
    drawing_descriptions: list[str] = Field(default_factory=list)
    terminology: list[str] = Field(default_factory=list)
    system_implementation: list[str] = Field(default_factory=list)
    data_and_interfaces: list[str] = Field(default_factory=list)
    implementation_boundaries: list[str] = Field(default_factory=list)
    alternatives: list[str] = Field(default_factory=list)
    inventor_confirmation_items: list[str] = Field(default_factory=list)


class FigureSpec(BaseModel):
    figure_no: int = Field(ge=1)
    title: str = ""
    kind: str = "flowchart"
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    image_path: str | None = None


class EvidenceItem(BaseModel):
    evidence_id: str
    section: str = ""
    text: str = ""


class DraftInput(BaseModel):
    disclosure: Disclosure
    method_steps: list[str] = Field(default_factory=list)
    components: list[str] = Field(default_factory=list)
    features: list[dict[str, Any]] = Field(default_factory=list)
    figures: list[FigureSpec] = Field(default_factory=list)
    evidence: list[EvidenceItem] = Field(default_factory=list)
    evidence_mapping: dict[str, list[str]] = Field(default_factory=dict)
    source_title: str = ""
    source_name: str = ""


class Claim(BaseModel):
    number: int = Field(ge=1)
    category: ClaimCategory = "method"
    independent: bool = True
    # 引用的在先权利要求编号；由正文解析得到，不信任模型自报
    refers_to: list[int] = Field(default_factory=list)
    text: str


class ClaimSet(BaseModel):
    claims: list[Claim]


class ReferenceNumeral(BaseModel):
    numeral: str
    name: str


class Specification(BaseModel):
    technical_field: list[str] = Field(default_factory=list)
    background: list[str] = Field(default_factory=list)
    technical_problem: list[str] = Field(default_factory=list)
    technical_solution: list[str] = Field(default_factory=list)
    beneficial_effects: list[str] = Field(default_factory=list)
    drawing_descriptions: list[str] = Field(default_factory=list)
    embodiments: list[str] = Field(default_factory=list)
    reference_numerals: list[ReferenceNumeral] = Field(default_factory=list)


class PatentAbstract(BaseModel):
    text: str = ""
    figure_no: int | None = None


class Finding(BaseModel):
    code: str
    part: Part
    severity: Severity
    message: str
    location: str = ""
    suggestion: str = ""


class CheckReport(BaseModel):
    findings: list[Finding] = Field(default_factory=list)
    score: int = 100
    passed: bool = True


class RepairRecord(BaseModel):
    round_number: int
    part: str
    before_score: int
    after_score: int
    accepted: bool
    finding_codes: list[str] = Field(default_factory=list)
    note: str = ""


class ApplicationDraft(BaseModel):
    title: str
    claims: ClaimSet
    specification: Specification
    abstract: PatentAbstract
    figures: list[FigureSpec] = Field(default_factory=list)
    request_form: dict[str, str] = Field(default_factory=dict)
    initial_report: CheckReport
    final_report: CheckReport
    repairs: list[RepairRecord] = Field(default_factory=list)
    mode: Literal["online", "offline"] = "offline"
    fallbacks: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    artifacts: dict[str, str] = Field(default_factory=dict)
