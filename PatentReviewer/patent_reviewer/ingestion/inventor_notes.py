from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..schemas import EvidenceSpan

# 发明人补充材料文件的约定：
#   * 用 "## [CHECK_ID] 标题" 为每条补充内容分节，CHECK_ID 可省略；
#   * 若节内含 "**补充内容**" 标记，只读取该标记之后的文字（这是
#     inventor_requests.md 模板的格式）；否则读取整节正文；
#   * 空内容或仍为“待填写”的节会被忽略；
#   * 没有任何 "## " 标题时，每个不少于 MIN_PARAGRAPH_CHARS 个字符的段落作为一条补充。

FILL_MARKER = "**补充内容**"
PLACEHOLDERS = {"", "待填写", "待补充", "（待填写）", "(待填写)", "todo", "tbd"}
MIN_PARAGRAPH_CHARS = 8
SECTION_LABEL = "发明人补充"

_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_CHECK_ID_RE = re.compile(r"\[([A-Z]{2}-\d{2})\]")
_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_MARKER_RE = re.compile(re.escape(FILL_MARKER) + r"\s*[:：]?")


@dataclass
class InventorNotes:
    path: str
    evidence: list[EvidenceSpan] = field(default_factory=list)
    by_check: dict[str, list[str]] = field(default_factory=dict)

    @property
    def evidence_ids(self) -> list[str]:
        return [item.evidence_id for item in self.evidence]


def _is_placeholder(text: str) -> bool:
    return text.strip().strip("。.").strip().lower() in PLACEHOLDERS


def _fill_text(body: str) -> str:
    marker = _MARKER_RE.search(body)
    if marker:
        body = body[marker.end():]
    lines = [line for line in body.splitlines() if not line.lstrip().startswith(">")]
    return "\n".join(lines).strip()


def parse_inventor_notes(text: str, source_name: str = "inventor_notes.md") -> InventorNotes:
    text = _COMMENT_RE.sub("", text.replace("\r\n", "\n"))
    notes = InventorNotes(path=source_name)
    headings = list(_HEADING_RE.finditer(text))
    entries: list[tuple[str, str]] = []
    if headings:
        for index, match in enumerate(headings):
            end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
            entries.append((match.group(1), _fill_text(text[match.end():end])))
    else:
        for paragraph in re.split(r"\n\s*\n", text):
            cleaned = _fill_text(paragraph)
            if len(cleaned) >= MIN_PARAGRAPH_CHARS:
                entries.append(("", cleaned))

    for title, content in entries:
        if _is_placeholder(content):
            continue
        check = _CHECK_ID_RE.search(title)
        check_id = check.group(1) if check else ""
        evidence_id = f"N{len(notes.evidence) + 1:04d}"
        label = title.strip() or "补充说明"
        notes.evidence.append(EvidenceSpan(
            evidence_id=evidence_id,
            source_file=source_name,
            section=f"{SECTION_LABEL}：{label}",
            text=content,
            locator=f"{source_name} / 第{len(notes.evidence) + 1}条" + (f" [{check_id}]" if check_id else ""),
            origin="inventor",
        ))
        if check_id:
            notes.by_check.setdefault(check_id, []).append(evidence_id)
    return notes


def load_inventor_notes(path: str | Path) -> InventorNotes:
    note_path = Path(path)
    if not note_path.is_file():
        raise FileNotFoundError(f"找不到发明人补充材料文件：{note_path}")
    notes = parse_inventor_notes(note_path.read_text(encoding="utf-8"), note_path.name)
    notes.path = str(note_path.resolve())
    return notes
