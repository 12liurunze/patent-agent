"""Defects found by running the whole online pipeline on a real paper (a 22-page PDF)."""
from __future__ import annotations

import zipfile
from pathlib import Path
from types import SimpleNamespace

from patent_reviewer.exporters.docx import write_disclosure_docx
from patent_reviewer.exporters.requests import _extra_confirmations
from patent_reviewer.policies import load_policy
from patent_reviewer.revision.applier import apply_global_wording_replacements
from patent_reviewer.rules import RuleEngine
from patent_reviewer.schemas import TechnicalDisclosure

from test_online_context import _large_input


def _codes(review_input) -> set[str]:
    return {item.code for item in RuleEngine(load_policy()).review(review_input).findings}


def _with(review_input, *, unsupported=None, **fields):
    disclosure = review_input.disclosure.model_copy(update=fields)
    metadata = {**review_input.generator_metadata}
    if unsupported is not None:
        metadata["unsupported_items"] = unsupported
    return review_input.model_copy(update={"disclosure": disclosure, "generator_metadata": metadata})


GAP = "论文没有给出融合 CUDA 内核的代码级细节，包括线程和 block 划分、共享内存布局。"


def test_a_gap_listed_as_inventor_confirmation_is_handled() -> None:
    base = _large_input()
    listed = _with(base, unsupported=[GAP], inventor_confirmation_items=["补充融合 CUDA 内核的实现细节：线程与 block 划分、共享内存布局。"])
    assert "KNOWN_TECHNICAL_GAPS" not in _codes(listed)


def test_a_gap_that_the_disclosure_never_mentions_is_still_flagged() -> None:
    base = _large_input()
    missing = _with(base, unsupported=[GAP], inventor_confirmation_items=["确认发明人名单。"])
    assert "KNOWN_TECHNICAL_GAPS" in _codes(missing)


def test_honest_confirmation_items_alone_no_longer_fail_the_gap_check() -> None:
    # previously every non-empty inventor_confirmation_items counted as an unresolved gap, so a
    # disclosure could only pass EN-03 by hiding what it did not know
    base = _large_input()
    only_items = _with(base, unsupported=[], inventor_confirmation_items=["确认发明人名单。", "确认公开日期。"])
    assert "KNOWN_TECHNICAL_GAPS" not in _codes(only_items)


def test_a_slash_inside_a_formula_is_not_a_term_alias() -> None:
    base = _large_input()
    formula = _with(base, terminology=[r"$\tilde{q}$：缩放后的草稿分布，$\tilde{q}\propto q^{1/T}$。"])
    assert not any(code.startswith("TERM_ALIAS_") for code in _codes(formula))
    alias = _with(base, terminology=["草稿模型/drafter：提出候选 token 的模型。"])
    assert any(code.startswith("TERM_ALIAS_") for code in _codes(alias))


def test_notes_to_the_inventor_are_not_rewritten_or_flagged_as_paper_voice() -> None:
    note = "确认发明人名单（论文作者不等于发明人）。"
    base = _large_input()
    flagged = _with(base, inventor_confirmation_items=[note], background=["作者认为现有方法不足。"])
    codes = _codes(flagged)
    assert "PAPER_VOICE_BACKGROUND" in codes and "PAPER_VOICE_INVENTOR_CONFIRMATION_ITEMS" not in codes

    revised, changes = apply_global_wording_replacements(
        flagged.disclosure, allowed_paths=list(TechnicalDisclosure.model_fields), finding_ids=["F"], round_number=1,
    )
    assert revised.inventor_confirmation_items == [note]
    assert revised.background == ["发明人认为现有方法不足。"]
    assert all(change.target_path != "inventor_confirmation_items" for change in changes)


def test_requests_merge_near_duplicates_between_generator_gaps_and_confirmations() -> None:
    job = SimpleNamespace(
        final_disclosure=SimpleNamespace(inventor_confirmation_items=["补充融合 CUDA 内核的实现细节（线程与 block 划分、共享内存布局等）。"]),
        input=SimpleNamespace(generator_metadata={"unsupported_items": [GAP, "论文只评测了一个目标模型和一种 GPU。"]}),
    )
    merged = _extra_confirmations(job)
    assert len(merged) == 2
    assert any("一个目标模型" in item for item in merged)


def test_formulas_in_the_final_word_file_are_native_equations(tmp_path: Path) -> None:
    disclosure = TechnicalDisclosure(
        invention_title="一种方法",
        technical_field="技术领域",
        overall_solution=r"采样 $\tilde{q}(x\mid h)\propto q(x\mid h)^{1/T}$ 并以概率 $\min\left(1,p/\tilde{q}\right)$ 接受。",
        detailed_steps=[r"S101：令 $\mathcal{G}=\mathcal{P}\cup\mathcal{R}$。"],
    )
    target = tmp_path / "final.docx"

    write_disclosure_docx(disclosure, target)

    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert xml.count("<m:oMath>") >= 3
    assert "$" not in xml and "\\tilde" not in xml
