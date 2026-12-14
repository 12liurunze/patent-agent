from __future__ import annotations

import json
from pathlib import Path

import pytest

from patent_reviewer.agents.context import issue_revision_payload, semantic_payload
from patent_reviewer.exporters.requests import build_inventor_requests, inventor_requests_markdown
from patent_reviewer.ingestion.inventor_notes import load_inventor_notes, parse_inventor_notes
from patent_reviewer.pipeline import run_review
from patent_reviewer.schemas import ChecklistEvaluation

from test_online_context import _large_input
from test_pipeline import write_fixture


def test_template_style_notes_keep_only_filled_sections() -> None:
    text = """# 发明人补充材料

> 说明文字，不应进入证据

## [EN-04] 核心算法和运行步骤可重复实施

- 严重程度：major
**需要补充**:

- 归一化方法

**补充内容**:

归一化采用按通道的 z-score，窗口长度 128，步长 64。

## [EV-02] 数值与实验结论可逐项追溯

**需要补充**:

- 样本量出处

**补充内容**:

待填写

## 其他需要发明人确认的事项

**补充内容**:

训练集来自公司内部产线 A，共 12 条产线。
"""
    notes = parse_inventor_notes(text)

    assert [item.evidence_id for item in notes.evidence] == ["N0001", "N0002"]
    assert all(item.origin == "inventor" for item in notes.evidence)
    assert "z-score" in notes.evidence[0].text
    assert "需要补充" not in notes.evidence[0].text
    assert notes.by_check == {"EN-04": ["N0001"]}
    assert "EN-04" in notes.evidence[0].locator


def test_free_form_notes_use_paragraphs_and_skip_short_ones() -> None:
    notes = parse_inventor_notes("采样频率为 1 kHz，窗口 128 点。\n\n好\n\n控制器通过 CAN 总线接收异常类别。")

    assert len(notes.evidence) == 2
    assert notes.by_check == {}


def test_load_inventor_notes_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_inventor_notes(tmp_path / "nope.md")


def test_inventor_evidence_survives_a_tight_budget_and_is_marked() -> None:
    review_input = _large_input()
    notes = parse_inventor_notes("## [EN-04] 算法\n\n**补充内容**:\n\n窗口长度为 128。")
    review_input = review_input.model_copy(update={
        "evidence": [*review_input.evidence, *notes.evidence],
        "generator_metadata": {
            **review_input.generator_metadata,
            "inventor_notes": {"evidence_ids": notes.evidence_ids, "by_check": notes.by_check},
        },
    })

    payload = semantic_payload(review_input, max_chars=20_000)
    entry = next(item for item in payload["evidence"] if item["evidence_id"] == "N0001")
    assert entry["origin"] == "inventor"
    assert all("origin" not in item for item in payload["evidence"] if item["evidence_id"] != "N0001")

    evaluation = ChecklistEvaluation(
        check_id="EN-04", dimension="充分公开", title="t", severity="major", status="fail", evaluator="llm",
    )
    issue_payload = issue_revision_payload(review_input, evaluation, [], ["detailed_steps"], 20_000)
    assert issue_payload["evidence"][0]["evidence_id"] == "N0001"


@pytest.mark.asyncio
async def test_run_review_adds_notes_as_evidence_and_writes_request_template(tmp_path: Path) -> None:
    generator, source = write_fixture(tmp_path)
    notes_file = tmp_path / "notes.md"
    notes_file.write_text("## [CS-02] 替代方式\n\n**补充内容**:\n\n卷积层可替换为一维时间卷积网络，窗口 64 至 256。\n", encoding="utf-8")
    events: list[str] = []

    job = await run_review(
        generator, source, output_root=tmp_path / "out", online=False,
        inventor_notes=notes_file, on_event=events.append,
    )

    assert any(item.evidence_id == "N0001" and item.origin == "inventor" for item in job.input.evidence)
    assert job.metadata["inventor_notes"]["entries"] == 1
    assert any("发明人补充材料" in message for message in events)
    assert any("初审完成" in message for message in events)

    template = Path(job.artifacts["inventor_requests_markdown"]).read_text(encoding="utf-8")
    assert template.startswith("# 发明人补充材料")
    assert "**补充内容**" in template
    structured = json.loads(Path(job.artifacts["inventor_requests_json"]).read_text(encoding="utf-8"))
    assert structured == build_inventor_requests(job)


@pytest.mark.asyncio
async def test_request_template_round_trips_into_notes(tmp_path: Path) -> None:
    generator, source = write_fixture(tmp_path)
    first = await run_review(generator, source, output_root=tmp_path / "out", online=False)
    requests = build_inventor_requests(first)
    assert requests, "fixture is expected to leave at least one unresolved item"
    target = requests[0]["check_id"]

    template = inventor_requests_markdown(first)
    filled = template.replace("**补充内容**:\n\n待填写", "**补充内容**:\n\n发明人确认：窗口长度 128。", 1)
    notes = parse_inventor_notes(filled)

    assert len(notes.evidence) == 1
    assert notes.by_check == {target: ["N0001"]}


@pytest.mark.asyncio
async def test_base_disclosure_is_used_as_starting_point(tmp_path: Path) -> None:
    generator, source = write_fixture(tmp_path)
    first = await run_review(generator, source, output_root=tmp_path / "out", online=False)
    revised = first.final_disclosure.model_copy(update={"invention_title": "一种设备异常检测神经网络方法"})
    base = tmp_path / "base.json"
    base.write_text(revised.model_dump_json(), encoding="utf-8")

    second = await run_review(generator, source, output_root=tmp_path / "out2", online=False, base_disclosure=base)

    assert second.input.disclosure.invention_title == "一种设备异常检测神经网络方法"
    assert second.final_disclosure.invention_title == "一种设备异常检测神经网络方法"

    with pytest.raises(FileNotFoundError):
        await run_review(generator, source, output_root=tmp_path / "out3", online=False,
                         base_disclosure=tmp_path / "missing.json")
