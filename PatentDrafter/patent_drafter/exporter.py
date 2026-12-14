from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt
from PIL import Image

from .schemas import ApplicationDraft, FigureSpec

CN_FONT = "宋体"
LATIN_FONT = "Times New Roman"

FILES = {
    "claims": "权利要求书.docx",
    "specification": "说明书.docx",
    "abstract": "说明书摘要.docx",
    "drawings": "说明书附图.docx",
    "request": "请求书信息.docx",
    "combined": "专利申请文件_合并.docx",
    "markdown": "专利申请文件.md",
    "report": "申请文件检查报告.md",
    "json": "application.json",
    "zip": "申请文件.zip",
}

_REPLACEMENTS = (
    (r"\\boldsymbol\{([^{}]*)\}", r"\1"), (r"\\mathbf\{([^{}]*)\}", r"\1"), (r"\\mathcal\{([^{}]*)\}", r"\1"),
    (r"\\mathrm\{([^{}]*)\}", r"\1"), (r"\\text\{([^{}]*)\}", r"\1"),
    (r"\\cdot", "·"), (r"\\times", "×"), (r"\\sum", "∑"), (r"\\leq?", "≤"), (r"\\geq?", "≥"),
    (r"\\alpha", "α"), (r"\\beta", "β"), (r"\\theta", "θ"), (r"\\lambda", "λ"), (r"\\delta", "δ"),
    (r"\^\{([^{}]*)\}", r"^\1"), (r"_\{([^{}]*)\}", r"_\1"),
)


def plain_math(text: str) -> str:
    """Remove LaTeX markup left over from the disclosure; formulas become readable plain text."""

    if "$" not in text and "\\" not in text:
        return text
    for pattern, replacement in _REPLACEMENTS:
        text = re.sub(pattern, replacement, text)
    return text.replace("$", "")


def _set_run_font(run, size: float, bold: bool = False) -> None:
    run.font.name = LATIN_FONT
    properties = run._element.get_or_add_rPr()
    properties.rFonts.set(qn("w:eastAsia"), CN_FONT)
    run.font.size = Pt(size)
    run.bold = bold


def _new_document() -> Document:
    document = Document()
    section = document.sections[0]
    _configure_section(section)
    normal = document.styles["Normal"]
    normal.font.name = LATIN_FONT
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), CN_FONT)
    normal.font.size = Pt(12)
    normal.paragraph_format.line_spacing = 1.5
    normal.paragraph_format.space_after = Pt(0)
    return document


def _configure_section(section) -> None:
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    # 国家知识产权局对申请文件页面的常规要求：上 25mm、下 20mm、左 25mm、右 15mm
    section.top_margin, section.bottom_margin = Cm(2.5), Cm(2.0)
    section.left_margin, section.right_margin = Cm(2.5), Cm(1.5)
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if not footer.runs:
        run = footer.add_run()
        for kind, text in (("begin", None), (None, "PAGE"), ("end", None)):
            if kind:
                element = OxmlElement("w:fldChar")
                element.set(qn("w:fldCharType"), kind)
            else:
                element = OxmlElement("w:instrText")
                element.set(qn("xml:space"), "preserve")
                element.text = text
            run._r.append(element)
        _set_run_font(run, 10.5)
    properties = section._sectPr
    for existing in properties.findall(qn("w:pgNumType")):
        properties.remove(existing)
    number = OxmlElement("w:pgNumType")
    number.set(qn("w:start"), "1")
    properties.append(number)


def _title(document: Document, text: str) -> None:
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.space_after = Pt(12)
    _set_run_font(paragraph.add_run(text), 16, bold=True)


def _heading(document: Document, text: str) -> None:
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(10)
    paragraph.paragraph_format.keep_with_next = True
    _set_run_font(paragraph.add_run(text), 12, bold=True)


def _body(document: Document, text: str, *, indent: bool = True) -> None:
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    if indent:
        paragraph.paragraph_format.first_line_indent = Pt(24)
    _set_run_font(paragraph.add_run(plain_math(text)), 12)


def _figure(document: Document, figure: FigureSpec, *, caption: bool = True, max_width_cm: float = 15.0, max_height_cm: float = 20.0) -> bool:
    if not figure.image_path or not Path(figure.image_path).is_file():
        return False
    with Image.open(figure.image_path) as image:
        width, height = image.size
    natural_w, natural_h = width / 96 * 2.54, height / 96 * 2.54
    width_cm = natural_w * min(max_width_cm / natural_w, max_height_cm / natural_h)
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    paragraph.paragraph_format.first_line_indent = Pt(0)
    paragraph.add_run().add_picture(figure.image_path, width=Cm(width_cm))
    if caption:
        label = document.add_paragraph()
        label.alignment = WD_ALIGN_PARAGRAPH.CENTER
        _set_run_font(label.add_run(f"图{figure.figure_no}"), 12, bold=True)
    return True


def _page_break(document: Document) -> None:
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


def build_claims(document: Document, draft: ApplicationDraft) -> None:
    _title(document, "权  利  要  求  书")
    for claim in draft.claims.claims:
        _body(document, f"{claim.number}. {claim.text}")


def build_specification(document: Document, draft: ApplicationDraft) -> None:
    spec = draft.specification
    _title(document, "说  明  书")
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run_font(paragraph.add_run(draft.title), 14, bold=True)
    counter = 0

    def numbered(items: list[str]) -> None:
        nonlocal counter
        for item in items:
            counter += 1
            _body(document, f"[{counter:04d}] {item}")

    _heading(document, "技术领域")
    numbered(spec.technical_field)
    _heading(document, "背景技术")
    numbered(spec.background)
    _heading(document, "发明内容")
    numbered(spec.technical_problem)
    numbered(spec.technical_solution)
    numbered(spec.beneficial_effects)
    if spec.drawing_descriptions:
        _heading(document, "附图说明")
        numbered(spec.drawing_descriptions)
    _heading(document, "具体实施方式")
    numbered(spec.embodiments)
    if spec.reference_numerals:
        _heading(document, "附图标记说明")
        numbered(["；".join(f"{item.numeral}—{item.name}" for item in spec.reference_numerals) + "。"])


def build_abstract(document: Document, draft: ApplicationDraft) -> None:
    _title(document, "说  明  书  摘  要")
    _body(document, draft.abstract.text)
    figure = next((f for f in draft.figures if f.figure_no == draft.abstract.figure_no), None)
    if figure is not None:
        _heading(document, "摘要附图")
        _figure(document, figure, max_width_cm=10, max_height_cm=12)


def build_drawings(document: Document, draft: ApplicationDraft) -> None:
    _title(document, "说  明  书  附  图")
    first = True
    for figure in draft.figures:
        if not figure.image_path or not Path(figure.image_path).is_file():
            continue
        if not first:
            _page_break(document)
        first = False
        _figure(document, figure)


def build_request(document: Document, draft: ApplicationDraft) -> None:
    _title(document, "发明专利请求书信息（草稿，须按国家知识产权局表格正式填写）")
    table = document.add_table(rows=0, cols=2)
    table.style = "Table Grid"
    for key, value in draft.request_form.items():
        cells = table.add_row().cells
        for cell, text, bold in ((cells[0], key, True), (cells[1], value, False)):
            cell.paragraphs[0].paragraph_format.first_line_indent = Pt(0)
            _set_run_font(cell.paragraphs[0].add_run(text), 11, bold=bold)


_BUILDERS = {
    "claims": build_claims,
    "specification": build_specification,
    "abstract": build_abstract,
    "drawings": build_drawings,
    "request": build_request,
}
_ORDER = ("request", "claims", "specification", "abstract", "drawings")


def application_markdown(draft: ApplicationDraft) -> str:
    spec = draft.specification
    lines = [f"# {draft.title}", "", "## 权利要求书", ""]
    lines.extend(f"{claim.number}. {plain_math(claim.text)}" for claim in draft.claims.claims)
    lines.extend(["", "## 说明书", ""])
    counter = 0

    def numbered(items: list[str]) -> None:
        nonlocal counter
        for item in items:
            counter += 1
            lines.extend([f"[{counter:04d}] {plain_math(item)}", ""])

    for heading, groups in (
        ("技术领域", [spec.technical_field]),
        ("背景技术", [spec.background]),
        ("发明内容", [spec.technical_problem, spec.technical_solution, spec.beneficial_effects]),
        ("附图说明", [spec.drawing_descriptions]),
        ("具体实施方式", [spec.embodiments]),
    ):
        if not any(groups):
            continue
        lines.extend([f"### {heading}", ""])
        for group in groups:
            numbered(group)
    if spec.reference_numerals:
        lines.extend(["### 附图标记说明", "", "；".join(f"{n.numeral}—{n.name}" for n in spec.reference_numerals) + "。", ""])
    lines.extend(["## 说明书摘要", "", draft.abstract.text, ""])
    if draft.abstract.figure_no:
        lines.extend([f"摘要附图：图{draft.abstract.figure_no}", ""])
    lines.extend(["## 说明书附图", ""])
    for figure in draft.figures:
        lines.extend([f"![图{figure.figure_no}](figures/figure-{figure.figure_no}.png)", "", f"图{figure.figure_no}", ""])
    return "\n".join(lines)


_SEVERITY_LABELS = {"critical": "严重", "major": "重要", "minor": "一般", "note": "提示"}
_PART_LABELS = {"title": "发明名称", "claims": "权利要求书", "specification": "说明书", "abstract": "说明书摘要", "drawings": "说明书附图"}


def check_report_markdown(draft: ApplicationDraft) -> str:
    final = draft.final_report
    lines = [
        "# 申请文件检查报告",
        "",
        f"- 运行模式：{'在线（模型撰写）' if draft.mode == 'online' else '离线（规则生成，仅结构验证）'}",
        f"- 检查得分：初检 {draft.initial_report.score} → 终检 {final.score}（满分 100）",
        f"- 结论：{'未发现严重或重要的形式问题' if final.passed else '仍有严重或重要问题，见下表'}",
        "",
    ]
    if draft.mode == "offline":
        lines.extend(["> 离线草稿只是把交底书按申请文件格式重新排列，权利要求和说明书的文字质量未经模型撰写，**不能**直接提交。", ""])
    if draft.fallbacks:
        lines.extend(["## 回退说明", "", *[f"- {item}" for item in draft.fallbacks], ""])
    lines.extend(["## 检查发现", ""])
    if not final.findings:
        lines.append("没有发现问题。")
    else:
        lines.extend(["| 严重程度 | 文件 | 位置 | 问题 | 建议 |", "| --- | --- | --- | --- | --- |"])
        for item in final.findings:
            lines.append(
                f"| {_SEVERITY_LABELS[item.severity]} | {_PART_LABELS[item.part]} | {item.location} | "
                f"{item.message.replace('|', '／')} | {item.suggestion.replace('|', '／')} |"
            )
    if draft.repairs:
        lines.extend(["", "## 自动修复记录", "", "| 轮次 | 文件 | 分数变化 | 结果 | 说明 |", "| --- | --- | --- | --- | --- |"])
        for item in draft.repairs:
            lines.append(
                f"| {item.round_number} | {_PART_LABELS.get(item.part, item.part)} | {item.before_score}→{item.after_score} | "
                f"{'采纳' if item.accepted else '放弃'} | {item.note} |"
            )
    lines.extend(["", "## 备注", "", *[f"- {item}" for item in draft.notes], ""])
    lines.extend([
        "## 提交前仍需人工完成的事项",
        "",
        "- 填写申请人、发明人、联系人等信息（见请求书信息）；发明人按创造性贡献确认，不等同于论文作者。",
        "- 由专利代理师完成专利检索、核实论文/代码公开日期对新颖性的影响，并确定最终的权利要求保护范围。",
        "- 由发明人逐项核对技术事实、参数和附图；本工具不对新颖性、创造性、授权概率作结论。",
        "- 按国家知识产权局电子申请要求核对文件格式后提交。",
        "",
    ])
    return "\n".join(lines)


def write_application(draft: ApplicationDraft, out_dir: Path) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    figures_dir = out_dir / "figures"
    shutil.rmtree(figures_dir, ignore_errors=True)
    figures_dir.mkdir()
    copied: list[FigureSpec] = []
    for figure in draft.figures:
        copy = figure.model_copy(deep=True)
        if figure.image_path and Path(figure.image_path).is_file():
            destination = figures_dir / f"figure-{figure.figure_no}.png"
            shutil.copy2(figure.image_path, destination)
            copy.image_path = str(destination.resolve())
        copied.append(copy)
    draft = draft.model_copy(update={"figures": copied})

    paths: dict[str, Path] = {key: out_dir / name for key, name in FILES.items()}
    for key in _ORDER:
        document = _new_document()
        _BUILDERS[key](document, draft)
        document.save(paths[key])

    combined = _new_document()
    for index, key in enumerate(_ORDER):
        if index:
            section = combined.add_section(WD_SECTION.NEW_PAGE)
            _configure_section(section)
        _BUILDERS[key](combined, draft)
    combined.save(paths["combined"])

    paths["markdown"].write_text(application_markdown(draft), encoding="utf-8")
    paths["report"].write_text(check_report_markdown(draft), encoding="utf-8")
    with zipfile.ZipFile(paths["zip"], "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for key in _ORDER:
            archive.write(paths[key], arcname=FILES[key])
        for image in sorted(figures_dir.iterdir()):
            archive.write(image, arcname=f"figures/{image.name}")
    artifacts = {key: str(path.resolve()) for key, path in paths.items()}
    artifacts["figures_dir"] = str(figures_dir.resolve())
    paths["json"].write_text(draft.model_copy(update={"artifacts": artifacts}).model_dump_json(indent=2), encoding="utf-8")
    return artifacts
