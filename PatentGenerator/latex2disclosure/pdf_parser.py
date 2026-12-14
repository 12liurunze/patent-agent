from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from .latex_parser import _build_evidence
from .schemas import EvidenceSpan, FigureRecord, LatexPaper

# PDF 论文没有 LaTeX 的结构信息，这里依据字号、粗体和编号规则恢复标题、摘要和章节。
# 公式和表格只能得到文本近似，PDF 版论文的公式细节以 LaTeX 源文件为准。

MIN_TEXT_CHARS = 500
HEADER_FOOTER_RATIO = 0.06

# 编号后的空格在 PDF 文本层里经常丢失（如“1.Introduction”“2.1投机解码”），所以空格可有可无，
# 但编号后必须紧跟字母或汉字，避免把“3.876”这类表格数字当成标题。
_HEADING_NUMBERED = re.compile(
    r"^(?:\d{1,2}(?:\.\d{1,2}){0,2}\.?\s*(?=[\u4e00-\u9fffA-Za-z（(])"
    r"|[A-Z]\.\d{1,2}\.?\s*(?=[\u4e00-\u9fffA-Za-z（(])"
    r"|[A-Z]\.\s+\S|[IVX]{1,5}\.\s*(?=[A-Za-z\u4e00-\u9fff])"
    r"|(?:Appendix|附录)\s*[A-Z]?[.:：]?\s*\S)"
)
_HEADING_CN = re.compile(r"^(?:第[一二三四五六七八九十\d]+[章节]|[一二三四五六七八九十]+[、．.])\s*\S")
# 比较时去掉全部空白（PDF 里英文标题常丢失词间空格，如“ProblemFormulation”）
_KNOWN_HEADINGS = {
    "abstract", "introduction", "background", "relatedwork", "relatedworks", "preliminaries", "method", "methods",
    "methodology", "approach", "problemformulation", "theoreticalguarantees", "analysis", "experiments",
    "experimentalresults", "results", "discussion", "conclusion", "conclusions", "limitations",
    "ethicsstatement", "broaderimpact", "acknowledgments", "acknowledgements", "appendix", "references",
    "bibliography", "摘要", "引言", "绪论", "相关工作", "方法", "实验", "结果", "结论", "局限", "参考文献", "致谢", "附录",
}
_ABSTRACT_NAMES = {"abstract", "摘要"}
_REFERENCE_NAMES = {"references", "bibliography", "参考文献"}
# 图注与“引用图表的正文句子”的区别：英文图注是 “Figure 2: …/Figure 2. …/Fig. 2 Overall …（后接大写）”，
# 中文图注必须在编号后有标点（“图1. …”）。“图3和表D2使用……”“Figure 2 and Table 3 use …”都是正文。
_FIGURE_EN = re.compile(r"^(?i:Figure|Fig\.)\s*(\d+)(?:\s*[:.：．]\s*|\s+(?=[A-Z]))(.*)")
_FIGURE_CN = re.compile(r"^图\s*(\d+)\s*[:.：．]\s*(.*)")
_TABLE_EN = re.compile(r"^(?i:Table)\s*(\d+)(?:\s*[:.：．]\s*|\s+(?=[A-Z]))(.*)")
_TABLE_CN = re.compile(r"^表\s*(\d+)\s*[:.：．]\s*(.*)")


def _match_figure(text: str):
    return _FIGURE_EN.match(text) or _FIGURE_CN.match(text)


def _match_table(text: str):
    return _TABLE_EN.match(text) or _TABLE_CN.match(text)


_EQUATION_RE = re.compile(r"^(?P<body>.+?=.+?)\s*[（(]\s*\d{1,3}\s*[)）]\s*$")
_PAGE_NUMBER_RE = re.compile(r"^\s*(?:[-–—]?\s*\d{1,4}\s*[-–—]?|第\s*\d+\s*页|page\s*\d+(?:\s*of\s*\d+)?)\s*$", re.IGNORECASE)


class PdfError(ValueError):
    """The PDF cannot be turned into a paper; the message is shown to the user."""


@dataclass
class _Line:
    text: str
    size: float
    bold: bool
    page: int
    margin: bool = False
    x0: float = 0.0


def _normalise_heading(text: str) -> str:
    stripped = re.sub(r"^(?:\d{1,2}(?:\.\d{1,2}){0,2}\.?|[A-Z]\.|[IVX]{1,5}\.|第[一二三四五六七八九十\d]+[章节]|[一二三四五六七八九十]+[、．.])\s*", "", text)
    return re.sub(r"\s+", "", stripped).strip(":：").lower()


def _extract_lines(path: Path, max_pages: int) -> tuple[list[_Line], int]:
    import pymupdf

    try:
        document = pymupdf.open(path)
    except Exception as exc:  # PyMuPDF raises several unrelated types for broken files
        raise PdfError(f"无法打开 PDF：{exc}") from exc
    lines: list[_Line] = []
    with document:
        if document.needs_pass:
            raise PdfError("PDF 已加密，请先解除密码后再提交")
        page_count = document.page_count
        for index in range(min(page_count, max_pages)):
            page = document[index]
            height = page.rect.height
            data = page.get_text("dict")
            for block in data.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = [span for span in line.get("spans", []) if span.get("text", "").strip()]
                    if not spans:
                        continue
                    top = line["bbox"][1]
                    bottom = line["bbox"][3]
                    text = "".join(span["text"] for span in spans).strip()
                    in_margin = top < height * HEADER_FOOTER_RATIO or bottom > height * (1 - HEADER_FOOTER_RATIO)
                    if in_margin and _PAGE_NUMBER_RE.match(text):
                        continue
                    size = max(span["size"] for span in spans)
                    bold = all(bool(span["flags"] & 16) or "bold" in span["font"].lower() for span in spans)
                    lines.append(_Line(
                        text=text, size=round(size, 1), bold=bold, page=index + 1,
                        margin=in_margin and len(text) < 80, x0=float(line["bbox"][0]),
                    ))
    # 页眉页脚：出现在页边且在多页重复的短行。只出现一次的（如首页标题）保留。
    repeats: Counter[str] = Counter()
    for line in lines:
        if line.margin:
            repeats[line.text] += 1
    lines = [line for line in lines if not (line.margin and repeats[line.text] >= 3)]
    return lines, page_count


def _body_size(lines: list[_Line]) -> float:
    counter: Counter[float] = Counter()
    for line in lines:
        counter[line.size] += len(line.text)
    return counter.most_common(1)[0][0] if counter else 10.0


def _looks_like_heading_text(text: str) -> bool:
    """Heading by wording alone (known section name or a numbering pattern), regardless of font."""

    text = text.strip()
    return bool(
        _normalise_heading(text) in _KNOWN_HEADINGS or _HEADING_NUMBERED.match(text) or _HEADING_CN.match(text)
    )


def _is_heading(line: _Line, body: float) -> bool:
    text = line.text.strip()
    if not text or len(text) > 90 or text.endswith(("。", ",", "，", ";")):
        return False
    bigger = line.size >= body + 0.8
    # 加粗但比正文小的行多半是图表内部文字（如图中的“1.Batched Drafting”），不是章节标题
    bold_ok = line.bold and line.size >= body - 0.5
    if _normalise_heading(text) in _KNOWN_HEADINGS and (bigger or bold_ok or text.isupper() or _HEADING_NUMBERED.match(text)):
        return True
    if (_HEADING_NUMBERED.match(text) or _HEADING_CN.match(text)) and (bigger or bold_ok) and len(text.split()) <= 14:
        return True
    # 未编号的加粗大字短行（如“Limitations”“伦理声明”）
    return bigger and line.bold and len(text) <= 40


def _join(lines: list[str]) -> str:
    text = ""
    for line in lines:
        if not text:
            text = line
        elif text.endswith("-") and line[:1].islower():
            text = text[:-1] + line
        elif re.search(r"[一-鿿]$", text) and re.match(r"[一-鿿]", line):
            text += line
        else:
            text += " " + line
    return re.sub(r"\s+", " ", text).strip()


def _paragraphs(lines: list[_Line], body: float) -> str:
    """Re-flow lines into paragraphs: a short line before a larger gap in size ends one."""

    paragraphs: list[list[str]] = [[]]
    for line in lines:
        text = line.text
        if re.match(r"^(?:\d+\.|[•\-–]|\(\d+\))\s+", text) and paragraphs[-1]:
            paragraphs.append([])
        paragraphs[-1].append(text)
        if text.endswith(("。", ".", "！", "？", "?", "!")) and len(text) < 40:
            paragraphs.append([])
    return "\n\n".join(_join(item) for item in paragraphs if item)


_TICK_RE = re.compile(r"^[\d.,+\-−–%·×±\s]+$")
_CAPTION_END = ("。", ".", "！", "？", "”")


def _drop_figure_text(lines: list[_Line], body: float) -> list[_Line]:
    """Remove text that lives inside figures: axis ticks, legends and node labels use much smaller type."""

    kept = []
    for line in lines:
        if line.size < body * 0.76:
            continue
        if line.size < body - 1.0 and _TICK_RE.match(line.text):
            continue
        kept.append(line)
    return kept


def _merge_references(lines: list[_Line]) -> list[str]:
    """Rebuild reference entries from lines; many styles indent the first line of each entry."""

    lines = [line for line in lines if len(line.text) > 3]
    if not lines:
        return []
    left = min(line.x0 for line in lines)
    indented = [line for line in lines if line.x0 > left + 8]
    entries: list[list[str]] = []
    if indented and len(indented) < len(lines):
        for line in lines:
            if line.x0 > left + 8 or not entries:
                entries.append([])
            entries[-1].append(line.text)
    else:  # no hanging indent: fall back to fixed-size chunks
        chunk, size = [], 0
        for line in lines:
            chunk.append(line.text)
            size += len(line.text)
            if size > 320 and line.text.endswith((".", "。")):
                entries.append(chunk)
                chunk, size = [], 0
        if chunk:
            entries.append(chunk)
    merged = []
    for entry in entries:
        text = _join(entry)
        merged.append(re.sub(r",(?=[A-Za-z])", ", ", text))
    return merged


def parse_pdf_paper(
    input_path: Path,
    workspace: Path,
    max_pages: int = 80,
    max_chars: int = 300_000,
) -> tuple[LatexPaper, list[EvidenceSpan]]:
    input_path = input_path.resolve()
    lines, page_count = _extract_lines(input_path, max_pages)
    total_chars = sum(len(line.text) for line in lines)
    if total_chars < MIN_TEXT_CHARS:
        raise PdfError(
            "PDF 中几乎没有可提取的文字，可能是扫描件或图片 PDF。当前版本不含 OCR，"
            "请提供带文字层的 PDF，或直接提供 LaTeX 源文件"
        )
    warnings = ["论文由 PDF 解析：章节依据字号和编号推断，公式与表格仅为文本近似；技术细节请以源文件为准"]
    if page_count > max_pages:
        warnings.append(f"PDF 共 {page_count} 页，仅解析前 {max_pages} 页")

    body = _body_size(lines)
    lines = _drop_figure_text(lines, body)
    first_page = [line for line in lines if line.page == 1]
    title_size = max((line.size for line in first_page[:12]), default=body)
    title_lines = []
    for line in first_page[:12]:
        if line.size >= title_size - 0.3 and line.size > body + 1.0:
            title_lines.append(line.text)
        elif title_lines:
            break
    # 首页最大的字可能只是“Abstract”之类的章节标题（匿名投稿版、无标题页的 PDF）：此时论文没有标题行
    if title_lines and all(_looks_like_heading_text(text) for text in title_lines):
        title_lines = []
    if title_lines:
        title = _join(title_lines)
    else:
        title = input_path.stem
        warnings.append("PDF 首页没有识别到论文标题（可能是匿名稿或无标题页），暂以文件名代替；发明名称由后续步骤依据内容拟定")

    sections: dict[str, list[_Line]] = {}
    order: list[str] = []
    current: str | None = None
    seen_title = False
    preface: list[_Line] = []
    for line in lines:
        if not seen_title and title_lines and line.text in title_lines:
            continue
        if title_lines and not seen_title and line.size < title_size - 0.3:
            seen_title = True
        if _is_heading(line, body):
            name = re.sub(r"\s+", " ", line.text).strip()
            if name in sections:
                name = f"{name} ({line.page})"
            sections[name] = []
            order.append(name)
            current = name
            continue
        if current is None:
            preface.append(line)
        else:
            sections[current].append(line)

    abstract = ""
    abstract_key = next((key for key in order if _normalise_heading(key) in _ABSTRACT_NAMES), None)
    if abstract_key:
        abstract = _paragraphs(sections.pop(abstract_key), body)
        order.remove(abstract_key)
    elif preface:
        # 无独立“Abstract”标题时，首个标题之前的正文通常就是摘要
        abstract = _paragraphs([line for line in preface if line.size <= body + 0.5], body)[:1800]

    bibliography: list[str] = []
    reference_key = next((key for key in order if _normalise_heading(key) in _REFERENCE_NAMES), None)
    if reference_key:
        bibliography = _merge_references(sections.pop(reference_key))
        order.remove(reference_key)

    figures: list[FigureRecord] = []
    tables: list[str] = []
    equations: list[str] = []
    section_text: dict[str, str] = {}
    for key in order:
        kept: list[_Line] = []
        pending = list(sections[key])
        while pending:
            line = pending.pop(0)
            figure = _match_figure(line.text)
            table = _match_table(line.text)
            equation = _EQUATION_RE.match(line.text)
            if (figure and figure.group(2)) or (table and table.group(2)):
                # 图表标题常跨多行：吸收同字号、同左边界的后续行，直到句末
                parts = [line.text]
                while pending and not parts[-1].endswith(_CAPTION_END) and len(parts) < 8:
                    following = pending[0]
                    if abs(following.size - line.size) > 0.3 or abs(following.x0 - line.x0) > 40 or following.bold != line.bold:
                        break
                    parts.append(pending.pop(0).text)
                full = _join(parts)
                if figure:
                    figures.append(FigureRecord(label=f"fig:{figure.group(1)}", caption=_match_figure(full).group(2), source_file=input_path.name))
                else:
                    tables.append(f"表{table.group(1)} {_match_table(full).group(2)}")
            elif equation:
                equations.append(equation.group("body"))
                kept.append(line)
            else:
                kept.append(line)
        text = _paragraphs(kept, body)
        if text:
            section_text[key] = text
    if not section_text:
        section_text = {"正文": _paragraphs([line for line in lines if line.text not in title_lines], body)}
        warnings.append("没有识别出章节标题，全文按单一章节处理")

    plain = "\n\n".join([title, abstract, *[f"{name}\n{text}" for name, text in section_text.items()]])
    if len(plain) > max_chars:
        plain = plain[:max_chars]
        warnings.append(f"文本超过 {max_chars} 字符，已截断")
    paper = LatexPaper(
        root_file=input_path.name,
        title=title or input_path.stem,
        abstract=abstract,
        sections=section_text,
        equations=equations[:100],
        tables=tables[:50],
        algorithms=[],
        figures=figures[:100],
        bibliography=bibliography[:100],
        plain_text=plain,
        source_files=[input_path.name],
        warnings=warnings,
    )
    evidence = _build_evidence(
        section_text,
        paper.root_file,
        equations=paper.equations,
        tables=paper.tables,
        algorithms=paper.algorithms,
        figures=paper.figures,
        bibliography=[],  # 参考文献不是技术证据，保留在 paper.bibliography 中但不进入证据账本
    )
    return paper, evidence
