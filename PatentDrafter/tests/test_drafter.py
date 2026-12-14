from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from docx import Document

from patent_drafter.agents import TitleFix
from patent_drafter.config import Settings
from patent_drafter.exporter import write_application
from patent_drafter.gateway import DraftError
from patent_drafter.normalize import normalize_claims, parse_references, truncate_abstract
from patent_drafter.pipeline import draft_application
from patent_drafter.rules import check_abstract, check_claims, check_specification
from patent_drafter.schemas import (
    Claim,
    ClaimSet,
    PatentAbstract,
    Specification,
)


def _claims(*texts: tuple[str, bool, list[int]]) -> ClaimSet:
    return ClaimSet(claims=[
        Claim(number=index, category="method", independent=independent, refers_to=refs, text=text)
        for index, (text, independent, refs) in enumerate(texts, start=1)
    ])


def _codes(findings) -> set[str]:
    return {item.code for item in findings}


class FakeGateway:
    """Scripted model: returns queued outputs (or raises queued errors) per output type."""

    def __init__(self, script: dict[type, list]):
        self.script = {key: list(value) for key, value in script.items()}
        self.calls: list[tuple[type, dict]] = []

    async def structured(self, *, output_type, system_prompt, payload):
        self.calls.append((output_type, payload))
        queue = self.script.get(output_type, [])
        if not queue:
            raise DraftError(f"no scripted output for {output_type.__name__}")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_parse_references_handles_ranges_and_any_of() -> None:
    assert parse_references("根据权利要求1所述的方法") == ([1], False)
    assert parse_references("根据权利要求1至3中任一项所述的方法") == ([1, 2, 3], True)
    assert parse_references("如权利要求2或权利要求4所述") == ([2, 4], True)


def test_normalize_claims_renumbers_fixes_periods_and_rebuilds_references() -> None:
    claims = ClaimSet(claims=[
        Claim(number=5, category="method", independent=False, refers_to=[], text="3. 根据权利要求2所述的方法，其特征在于，窗口长度固定。"),
        Claim(number=2, category="method", independent=True, text="1、一种方法，其特征在于，包括：步骤S101，获取数据。步骤S102，输出结果"),
    ])

    fixed = normalize_claims(claims)

    assert [c.number for c in fixed.claims] == [1, 2]
    assert fixed.claims[0].text == "一种方法，其特征在于，包括：步骤S101，获取数据；步骤S102，输出结果。"
    assert fixed.claims[1].text == "根据权利要求1所述的方法，其特征在于，窗口长度固定。"
    assert fixed.claims[1].refers_to == [1] and fixed.claims[1].independent is False


def test_claim_rules_flag_the_classic_defects(draft_input) -> None:
    spec = Specification(embodiments=["对传感器时序数据进行归一化并通过卷积层提取特征。"])
    claims = ClaimSet(claims=[
        Claim(number=1, category="method", independent=True,
              text="一种方法，其特征在于，包括：如图1所示获取数据，可能采用世界领先的算法。输出结果。"),
        Claim(number=2, category="method", independent=False, refers_to=[1, 3],
              text="根据权利要求1或权利要求3所述的方法，其特征在于，窗口较大。"),
        Claim(number=3, category="method", independent=False, refers_to=[1, 2],
              text="根据权利要求1或权利要求2所述的方法，其特征在于，使用所述阈值判断。"),
    ])

    codes = _codes(check_claims(claims, spec))

    assert {"C03", "C07", "C08", "C05", "C06"} <= codes


def test_unsupported_claim_feature_is_flagged() -> None:
    spec = Specification(embodiments=["对传感器时序数据进行归一化并通过卷积层提取特征，输出异常类别。"])
    claims = _claims(("一种方法，其特征在于，包括以下步骤：对传感器时序数据进行归一化；利用图神经网络对设备拓扑结构进行消息传递以估计剩余寿命。", True, []))

    findings = check_claims(claims, spec)

    assert any(item.code == "C13" and "图神经网络" in item.message for item in findings)


def test_abstract_limit_and_truncation() -> None:
    long_text = "本发明公开了一种方法。" * 40
    findings = check_abstract(PatentAbstract(text=long_text, figure_no=1), [])
    assert any(item.code == "A02" and item.severity == "major" for item in findings)
    assert len(truncate_abstract(long_text)) <= 300 and truncate_abstract(long_text).endswith("。")


def test_specification_checks_figures_and_missing_sections() -> None:
    from patent_drafter.schemas import FigureSpec

    figures = [FigureSpec(figure_no=1, title="流程图"), FigureSpec(figure_no=2, title="结构图")]
    spec = Specification(technical_field=["领域"], embodiments=["如图3所示，本文给出实施方式。"])

    codes = _codes(check_specification(spec, "一种方法", figures))

    assert {"S01", "S03", "S05", "S07"} <= codes


@pytest.mark.asyncio
async def test_offline_draft_passes_format_checks_and_exports_all_files(draft_input, tmp_path: Path) -> None:
    draft = await draft_application(draft_input, online=False, settings=Settings())

    assert draft.mode == "offline"
    assert draft.final_report.passed, [f.message for f in draft.final_report.findings if f.severity in ("critical", "major")]
    assert [c.category for c in draft.claims.claims][-2:] == ["system", "medium"]
    assert 0 < len(draft.abstract.text) <= 300

    artifacts = write_application(draft, tmp_path / "out")
    for key in ("claims", "specification", "abstract", "drawings", "request", "combined", "markdown", "report", "json", "zip"):
        assert Path(artifacts[key]).is_file(), key
    claims_text = "\n".join(p.text for p in Document(artifacts["claims"]).paragraphs)
    assert "权  利  要  求  书" in claims_text and "1. 一种设备异常检测方法" in claims_text
    spec_text = "\n".join(p.text for p in Document(artifacts["specification"]).paragraphs)
    assert "[0001]" in spec_text and "具体实施方式" in spec_text
    with zipfile.ZipFile(artifacts["zip"]) as archive:
        assert {"权利要求书.docx", "说明书.docx", "说明书摘要.docx", "说明书附图.docx", "figures/figure-1.png"} <= set(archive.namelist())
    assert any(p.text.startswith("发明名称") or "待填写" in p.text for p in Document(artifacts["request"]).paragraphs) or Document(artifacts["request"]).tables


@pytest.mark.asyncio
async def test_online_draft_repairs_defects_and_keeps_only_improvements(draft_input) -> None:
    good = _offline_parts(draft_input)
    bad_claims = _claims(
        ("一种设备异常检测方法，其特征在于，包括：如图1所示获取数据。输出结果", True, []),
    )
    bad_spec = good["spec"].model_copy(update={"embodiments": ["太短。"]})
    too_long = PatentAbstract(text="本发明公开了一种方法。" * 40, figure_no=1)
    gateway = FakeGateway({
        type(good["claims"]): [bad_claims, good["claims"]],
        Specification: [bad_spec, good["spec"]],
        PatentAbstract: [too_long, good["abstract"]],
    })

    draft = await draft_application(draft_input, online=True, settings=Settings(max_repair_rounds=2), gateway=gateway)

    assert draft.initial_report.score < draft.final_report.score
    assert draft.final_report.passed
    accepted = [r for r in draft.repairs if r.accepted]
    assert {r.part for r in accepted} >= {"claims", "specification", "abstract"}
    repair_payloads = [payload for output_type, payload in gateway.calls if "findings" in payload]
    assert repair_payloads and all(payload["findings"] for payload in repair_payloads)


@pytest.mark.asyncio
async def test_a_worse_repair_is_rejected(draft_input) -> None:
    good = _offline_parts(draft_input)
    bad_spec = good["spec"].model_copy(update={"embodiments": ["太短。"]})
    worse_spec = good["spec"].model_copy(update={"embodiments": [], "technical_field": []})
    gateway = FakeGateway({
        type(good["claims"]): [good["claims"]],
        Specification: [bad_spec, worse_spec],
        PatentAbstract: [good["abstract"]],
    })

    draft = await draft_application(draft_input, online=True, settings=Settings(max_repair_rounds=1), gateway=gateway)

    spec_repairs = [r for r in draft.repairs if r.part == "specification"]
    assert spec_repairs and not spec_repairs[0].accepted
    assert draft.specification.embodiments == ["太短。"]


@pytest.mark.asyncio
async def test_model_failure_falls_back_to_rule_based_part_instead_of_stopping(draft_input) -> None:
    gateway = FakeGateway({})  # every call raises DraftError

    draft = await draft_application(draft_input, online=True, settings=Settings(max_repair_rounds=1), gateway=gateway)

    assert len(draft.fallbacks) == 3
    assert draft.claims.claims and draft.abstract.text
    assert draft.final_report.passed


@pytest.mark.asyncio
async def test_long_title_is_shortened_by_the_title_agent(draft_input) -> None:
    draft_input.disclosure.invention_title = "一种基于卷积神经网络和按通道归一化的多传感器时序数据设备异常检测方法及系统"
    good = _offline_parts(draft_input)
    gateway = FakeGateway({
        TitleFix: [TitleFix(title="一种设备异常检测方法")],
        type(good["claims"]): [good["claims"]],
        Specification: [good["spec"]],
        PatentAbstract: [good["abstract"]],
    })

    draft = await draft_application(draft_input, online=True, settings=Settings(max_repair_rounds=0), gateway=gateway)

    assert draft.title == "一种设备异常检测方法"


def _offline_parts(draft_input):
    from patent_drafter.offline import offline_abstract, offline_claims, offline_specification

    title = draft_input.disclosure.invention_title
    claims = normalize_claims(offline_claims(draft_input, title))
    return {
        "claims": claims,
        "spec": offline_specification(draft_input, title, claims),
        "abstract": offline_abstract(draft_input, title, draft_input.figures),
    }


def test_antecedent_check_handles_nested_so_called_terms_from_a_real_claim_set(draft_input) -> None:
    """Real claims 4, 5 and 8 were flagged for “所述主干时所述主” style fragments."""

    spec = Specification(embodiments=["主干节点和验证过程的详细描述，包含主干标记、路径得分、排序键和字典序。" * 8])
    claims = _claims(
        ("一种方法，其特征在于，包括：从缩放草稿分布中采样一个token形成主干，按排序键选出节点，目标模型向下验证；。", True, []),
        ("根据权利要求1所述的方法，其特征在于，节点属于所述主干时所述主干标记为1，所述主干包含L个节点，所述验证采用广义traversal verification。", False, [1]),
    )
    claims = normalize_claims(claims)

    assert "C06" not in _codes(check_claims(claims, spec))

    # a really missing antecedent is still reported
    missing = normalize_claims(_claims(
        ("一种方法，其特征在于，包括：获取前缀。", True, []),
        ("根据权利要求1所述的方法，其特征在于，使用所述阈值判断是否继续。", False, [1]),
    ))
    assert "C06" in _codes(check_claims(missing, spec))
