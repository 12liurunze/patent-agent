from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from patentclaw import cli
from patentclaw.config import load_environment
from patentclaw.doctor import check_input
from patentclaw.runner import archive_notes, slugify

SAMPLE = Path(__file__).resolve().parents[1] / "PatentGenerator" / "examples" / "sample.tex"

from patentclaw.config import _MAPPING

_UNIFIED = tuple(_MAPPING)
_TARGETS = tuple(dict.fromkeys(target for targets in _MAPPING.values() for target in targets))


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    for name in (*_UNIFIED, *_TARGETS):
        # setenv then delenv: load_environment() writes os.environ directly, so make sure the
        # variable is removed again at teardown instead of leaking into later tests
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_unified_variables_fan_out_without_overriding_specific_ones(clean_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (clean_env / ".env").write_text(
        "PATENTCLAW_API_KEY=k-1\nPATENTCLAW_MODEL=m-1\nPATENTCLAW_MAX_ROUNDS=5\n", encoding="utf-8"
    )
    monkeypatch.setenv("PR_OPENAI_MODEL", "reviewer-only")

    load_environment()

    import os
    assert os.environ["OPENAI_API_KEY"] == "k-1"
    assert os.environ["PR_OPENAI_API_KEY"] == "k-1"
    assert os.environ["L2D_MODEL"] == "m-1"
    assert os.environ["PR_OPENAI_MODEL"] == "reviewer-only"
    assert os.environ["PR_MAX_REVISION_ROUNDS"] == "5"


def test_slugify_keeps_chinese_and_drops_symbols() -> None:
    assert slugify("My Paper (v2).zip") == "My-Paper-v2"
    assert slugify("基于注意力的方法.tex") == "基于注意力的方法"
    assert slugify("???.tex") == "paper"


def test_check_input_variants(tmp_path: Path) -> None:
    main = tmp_path / "main.tex"
    main.write_text("\\documentclass{article}\n\\begin{document}x\\end{document}", encoding="utf-8")
    assert check_input(main)[0].status == "ok"

    split = tmp_path / "split.tex"
    split.write_text("\\documentclass{article}\\input{intro}", encoding="utf-8")
    assert check_input(split)[0].status == "warn"

    pdf = tmp_path / "paper.pdf"
    pdf.write_bytes(b"%PDF")
    assert check_input(pdf)[0].status == "fail"

    empty_zip = tmp_path / "empty.zip"
    with zipfile.ZipFile(empty_zip, "w") as archive:
        archive.writestr("readme.txt", "x")
    assert check_input(empty_zip)[0].status == "fail"

    assert check_input(tmp_path / "missing.tex")[0].status == "fail"


def test_archive_notes_accumulates_and_dedupes(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    assert archive_notes(run_dir, None) is None

    first = tmp_path / "a.md"
    first.write_text("## [EN-04] x\n\n**补充内容**:\n\n窗口长度 128。", encoding="utf-8")
    second = tmp_path / "b.md"
    second.write_text("## [EV-02] y\n\n**补充内容**:\n\n样本量 500。", encoding="utf-8")

    archive_notes(run_dir, first)
    archive_notes(run_dir, first)  # same text again: not archived twice
    combined = archive_notes(run_dir, second)

    assert sorted(p.name for p in (run_dir / "notes").glob("notes-*.md")) == ["notes-001.md", "notes-002.md"]
    text = combined.read_text(encoding="utf-8")
    assert "窗口长度 128" in text and "样本量 500" in text


def test_run_without_api_key_stops_before_doing_work(clean_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(["run", str(SAMPLE), "--out", str(clean_env / "runs")])

    assert raised.value.code == 2
    assert "PATENTCLAW_API_KEY" in capsys.readouterr().out
    assert not (clean_env / "runs").exists()


def test_doctor_offline_passes(clean_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(["doctor", str(SAMPLE), "--offline"])

    assert raised.value.code == 0
    assert "全部就绪" in capsys.readouterr().out


def test_offline_run_then_revise_with_inventor_notes(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # _set_mode writes these variables; register them so the test cleans up after itself.
    for name, value in (("L2D_OFFLINE_MODE", "true"), ("L2D_DATA_DIR", "x"), ("PR_MAX_REVISION_ROUNDS", "3")):
        monkeypatch.setenv(name, value)

    with pytest.raises(SystemExit) as first:
        cli.main(["run", str(SAMPLE), "--offline", "--out", str(clean_env / "runs")])
    assert first.value.code == 0

    run_dir = next((clean_env / "runs").iterdir())
    deliverables = run_dir / "deliverables"
    for name in ("00_请先阅读.md", "01_最终技术交底书.docx", "02_最终技术交底书.md", "04_发明人补充材料.md"):
        assert (deliverables / name).is_file(), name
    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert manifest["online"] is False
    assert len(manifest["reviews"]) == 1

    template = deliverables / "04_发明人补充材料.md"
    filled = template.read_text(encoding="utf-8").replace(
        "**补充内容**:\n\n待填写", "**补充内容**:\n\n窗口长度为 128，步长为 64。", 1
    )
    notes = clean_env / "my_notes.md"
    notes.write_text(filled, encoding="utf-8")

    with pytest.raises(SystemExit) as second:
        cli.main(["revise", str(run_dir), "--inventor-notes", str(notes)])
    assert second.value.code == 0

    manifest = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert len(manifest["reviews"]) == 2
    assert manifest["reviews"][1]["base_disclosure"] == manifest["reviews"][0]["final_disclosure_json"]
    assert (run_dir / "notes" / "notes-001.md").is_file()
    review_job = json.loads(Path(manifest["reviews"][1]["review_job_json"]).read_text(encoding="utf-8"))
    assert any(item["origin"] == "inventor" for item in review_job["input"]["evidence"])
    assert "revise" in capsys.readouterr().out


def _pdf_paper(path: Path) -> Path:
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "PatentGenerator" / "tests"))
    from test_pdf_parser import _make_pdf

    _make_pdf(path)
    return path


def _register_mode_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in (("L2D_OFFLINE_MODE", "true"), ("L2D_DATA_DIR", "x"), ("PR_MAX_REVISION_ROUNDS", "3")):
        monkeypatch.setenv(name, value)


def test_pdf_in_application_files_out(clean_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _register_mode_vars(monkeypatch)
    pdf = _pdf_paper(clean_env / "paper.pdf")

    with pytest.raises(SystemExit) as raised:
        cli.main(["run", str(pdf), "--offline", "--out", str(clean_env / "runs")])

    assert raised.value.code == 0
    run_dir = next((clean_env / "runs").iterdir())
    application = run_dir / "deliverables" / "专利申请文件"
    for name in ("权利要求书.docx", "说明书.docx", "说明书摘要.docx", "说明书附图.docx", "请求书信息.docx",
                 "专利申请文件_合并.docx", "申请文件检查报告.md", "申请文件.zip"):
        assert (application / name).is_file(), name
    assert (application / "figures" / "figure-1.png").is_file()
    summary = (run_dir / "deliverables" / "00_请先阅读.md").read_text(encoding="utf-8")
    assert "## 专利申请文件" in summary and "提交前必须人工完成" in summary


def test_review_failure_still_produces_disclosure_and_application(clean_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from patentclaw import runner

    _register_mode_vars(monkeypatch)

    async def broken_review(*args, **kwargs):
        raise RuntimeError("model gateway exploded")

    monkeypatch.setattr(runner, "_review", broken_review)

    result = runner.run_pipeline(SAMPLE, clean_env / "runs", online=False, emit=lambda _m: None)

    assert result.review_error and "exploded" in result.review_error
    assert result.draft_dir is not None and (result.draft_dir / "权利要求书.docx").is_file()
    assert (result.run_dir / "deliverables" / "01_最终技术交底书.docx").is_file()
    assert "失败，已改用生成阶段的初稿继续" in (result.run_dir / "deliverables" / "00_请先阅读.md").read_text(encoding="utf-8")


def test_drafting_failure_does_not_lose_the_disclosure(clean_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from patentclaw import runner

    _register_mode_vars(monkeypatch)

    def broken_export(*args, **kwargs):
        raise OSError("disk full")

    import patent_drafter.exporter as exporter

    monkeypatch.setattr(exporter, "write_application", broken_export)

    result = runner.run_pipeline(SAMPLE, clean_env / "runs", online=False, emit=lambda _m: None)

    assert result.draft_dir is None and "disk full" in (result.draft_error or "")
    assert (result.run_dir / "deliverables" / "01_最终技术交底书.docx").is_file()


def test_no_draft_flag_skips_application(clean_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from patentclaw import runner

    _register_mode_vars(monkeypatch)

    result = runner.run_pipeline(SAMPLE, clean_env / "runs", online=False, draft=False, emit=lambda _m: None)

    assert result.draft_dir is None
    assert not (result.run_dir / "deliverables" / "专利申请文件").exists()


def test_draft_model_takes_precedence_over_general_model(clean_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    monkeypatch.setenv("PATENTCLAW_MODEL", "general")
    monkeypatch.setenv("PATENTCLAW_DRAFT_MODEL", "drafting")

    load_environment()

    assert os.environ["PD_OPENAI_MODEL"] == "drafting"
    assert os.environ["L2D_MODEL"] == "general"


# ---------------------------------------------------------------- 在线测试辅助：probe / draft / 健康度


class _Answer:
    answer = 42
    note = "ok"


def _stub_gateways(monkeypatch: pytest.MonkeyPatch, *, drafter_error: Exception | None = None) -> None:
    import latex2disclosure.agents.base as generator_base
    import patent_drafter.gateway as drafter_gateway
    import patent_reviewer.agents.client as reviewer_client

    for name in ("OPENAI_API_KEY", "PR_OPENAI_API_KEY", "PD_OPENAI_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    monkeypatch.setenv("L2D_OFFLINE_MODE", "true")  # probe_models() must switch this off itself

    async def generator_structured(self, **kwargs):
        return _Answer()

    async def reviewer_parse(self, **kwargs):
        class Parsed:
            output_parsed = _Answer()

        return Parsed()

    async def drafter_structured(self, **kwargs):
        if drafter_error is not None:
            raise drafter_error
        return _Answer()

    monkeypatch.setattr(generator_base.ModelGateway, "structured", generator_structured)
    monkeypatch.setattr(reviewer_client._CompatibleResponses, "parse", reviewer_parse)
    monkeypatch.setattr(drafter_gateway.ModelGateway, "structured", drafter_structured)


def test_probe_exercises_every_model_call_site(clean_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from patentclaw.doctor import probe_models

    _stub_gateways(monkeypatch)

    checks = probe_models()

    names = [item.name for item in checks]
    assert all(item.status == "ok" for item in checks), [(i.name, i.detail) for i in checks]
    assert any("生成模块" in n for n in names) and any("独立审查" in n for n in names)
    assert any("审查改稿" in n for n in names) and any("起草" in n for n in names)


def test_probe_failure_gives_an_actionable_fix(clean_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from patentclaw.doctor import probe_models

    _stub_gateways(monkeypatch, drafter_error=RuntimeError("Error code: 404 - The model `x` does not exist"))

    failed = [item for item in probe_models() if item.status == "fail"]

    assert len(failed) == 1 and "起草" in failed[0].name
    assert "PATENTCLAW_BASE_URL" in failed[0].fix


@pytest.mark.parametrize(
    "message, expected",
    [
        ("Error code: 401 - Incorrect API key provided", "PATENTCLAW_API_KEY"),
        ("Error code: 429 - Rate limit reached", "限流"),
        ("ReadTimeout: timed out", "TIMEOUT_SECONDS"),
        ("ValidationError: 1 validation error for Out", "json_schema"),
    ],
)
def test_error_classification(message: str, expected: str) -> None:
    from patentclaw.doctor import _classify_error

    assert expected in _classify_error(RuntimeError(message))[1]


def test_online_run_stops_before_any_work_when_the_probe_fails(
    clean_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from patentclaw.doctor import Check

    for name in ("OPENAI_API_KEY", "PR_OPENAI_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    monkeypatch.setattr(cli, "probe_models", lambda: [Check("模型调用·起草（x）", "fail", "boom", "检查 PATENTCLAW_BASE_URL")])

    with pytest.raises(SystemExit) as raised:
        cli.main(["run", str(SAMPLE), "--out", str(clean_env / "runs")])

    assert raised.value.code == 2
    assert "模型调用·起草" in capsys.readouterr().out
    assert not (clean_env / "runs").exists()


def test_redraft_reruns_only_the_application(clean_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    from patentclaw import runner

    _register_mode_vars(monkeypatch)
    first = runner.run_pipeline(SAMPLE, clean_env / "runs", online=False, emit=lambda _m: None)
    (first.draft_dir / "权利要求书.docx").unlink()
    review_dirs_before = sorted(p.name for p in (first.run_dir / "review").iterdir())

    with pytest.raises(SystemExit) as raised:
        cli.main(["draft", str(first.run_dir)])

    assert raised.value.code == 0
    assert (first.draft_dir / "权利要求书.docx").is_file()  # regenerated
    assert sorted(p.name for p in (first.run_dir / "review").iterdir()) == review_dirs_before  # no new review
    assert "专利申请文件" in capsys.readouterr().out


def test_redraft_after_a_failed_review_uses_the_generator_draft(clean_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from patentclaw import runner

    _register_mode_vars(monkeypatch)

    async def broken_review(*args, **kwargs):
        raise RuntimeError("model gateway exploded")

    monkeypatch.setattr(runner, "_review", broken_review)
    first = runner.run_pipeline(SAMPLE, clean_env / "runs", online=False, emit=lambda _m: None)
    assert first.review_error

    again = runner.redraft_run(first.run_dir, emit=lambda _m: None)

    assert again.draft_dir is not None and again.review_error and "exploded" in again.review_error


def test_review_stats_count_model_errors() -> None:
    from types import SimpleNamespace

    from patentclaw.runner import _review_stats, stats_line

    job = SimpleNamespace(revision_attempts=[
        SimpleNamespace(outcome="modified", reason=""),
        SimpleNamespace(outcome="blocked", reason="需要材料"),
        SimpleNamespace(outcome="rejected", reason="Issue revision agent failed: ReadTimeout"),
        SimpleNamespace(outcome="rejected", reason="Patch target is outside this issue's allowed fields"),
    ])

    stats = _review_stats(job)

    assert stats == {"modified": 1, "blocked": 1, "rejected": 2, "model_errors": 1}
    assert "被拒绝 2 次（其中模型调用失败 1 次）" in stats_line(stats)


def test_cli_warns_loudly_when_drafting_fell_back(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    from patentclaw.runner import RunResult

    result = RunResult(
        run_dir=tmp_path, online=True, initial_score=50, final_score=70, passed=True,
        deliverables={"summary": tmp_path / "00_请先阅读.md"},
        draft_fallbacks=["说明书：模型调用失败，已回退为规则生成（boom）"],
        review_stats={"modified": 3, "rejected": 2, "model_errors": 2},
        draft_dir=tmp_path, draft_score=76, draft_passed=True,
    )

    cli._print_result(result)

    out = capsys.readouterr().out
    assert "⚠ 起草阶段有 1 处模型调用失败" in out and "说明书：模型调用失败" in out
    assert "⚠ 审查改稿阶段有 2 次模型调用失败" in out


def test_review_model_defaults_to_the_general_model_but_can_be_overridden(clean_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    monkeypatch.setenv("PATENTCLAW_MODEL", "general")
    load_environment()
    assert os.environ["L2D_REVIEW_MODEL"] == "general"

    monkeypatch.delenv("L2D_REVIEW_MODEL")
    monkeypatch.setenv("PATENTCLAW_REVIEW_MODEL", "stronger")
    load_environment()
    assert os.environ["L2D_REVIEW_MODEL"] == "stronger"
