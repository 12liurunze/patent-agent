from __future__ import annotations

import csv
import json
import math
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .schemas import PatentFigure, PatentFigureEdge, PatentFigureNode, TechnicalSolution


CANVAS_WIDTH = 1600
NODE_WIDTH = 1080
NODE_HEIGHT = 150
VERTICAL_GAP = 105
MARGIN_Y = 130
LINE_WIDTH = 4


@dataclass(frozen=True)
class ExperimentSeries:
    name: str
    labels: tuple[str, ...]
    values: tuple[float, ...]


_SUMMARY_RESULT_RE = re.compile(
    r"(?P<name>[A-Za-z0-9][A-Za-z0-9._+\-]*)\s*上[，,]\s*"
    r"(?P<labels>.+?)的(?:六任务|多任务)?平均(?:准确率|精度|得分)"
    r"(?:依次为|分别为)(?P<values>[^。；;]+)"
)


def extract_experiment_series(items: list[str]) -> list[ExperimentSeries]:
    """Extract comparable disclosed metrics without reading or reusing paper images."""

    groups: dict[tuple[str, ...], list[ExperimentSeries]] = {}
    for item in items:
        match = _SUMMARY_RESULT_RE.search(item)
        if not match:
            continue
        labels = tuple(
            part.strip()
            for part in re.split(r"\s*(?:、|，|,|和|及)\s*", match.group("labels"))
            if part.strip()
        )
        values = tuple(float(value) for value in re.findall(r"([+-]?\d+(?:\.\d+)?)\s*%", match.group("values")))
        if len(labels) < 2 or len(labels) != len(values):
            continue
        groups.setdefault(labels, []).append(
            ExperimentSeries(name=match.group("name"), labels=labels, values=values)
        )
    if not groups:
        return []
    return max(groups.values(), key=lambda series: (len(series), len(series[0].labels)))[:3]


def _contains_chinese(value: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", value))


def _clean_text(value: str, limit: int = 48) -> str:
    value = re.sub(r"\s+", " ", value).strip(" 。；;:")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _step_node(step: str, index: int) -> PatentFigureNode:
    match = re.match(r"\s*(S\d{3})\s*[：:]?\s*(.*)", step, re.IGNORECASE)
    code = match.group(1).upper() if match else f"S{100 + index}"
    body = match.group(2) if match else step
    description = _clean_text(body) if _contains_chinese(body) else "执行对应技术处理"
    return PatentFigureNode(node_id=f"step_{index}", label=f"{code}  {description}")


def build_default_patent_figures(solution: TechnicalSolution) -> list[PatentFigure]:
    """Create patent-oriented figure specifications without reading source image bytes."""

    method_nodes = [
        PatentFigureNode(node_id="method_input", label="获取输入数据", kind="data"),
        *[_step_node(step, index) for index, step in enumerate(solution.method_steps[:8], start=1)],
        PatentFigureNode(node_id="method_output", label="输出处理结果", kind="data"),
    ]
    method_edges = [
        PatentFigureEdge(source=left.node_id, target=right.node_id)
        for left, right in zip(method_nodes, method_nodes[1:])
    ]
    figures = [
        PatentFigure(
            figure_no=1,
            title="本发明方法的总体流程图",
            kind="flowchart",
            nodes=method_nodes,
            edges=method_edges,
        )
    ]

    if solution.components:
        component_nodes = [
            PatentFigureNode(node_id="system_input", label="输入数据接口", kind="data"),
        ]
        for index, component in enumerate(solution.components[:6], start=1):
            name = component.split("：", 1)[0].split(":", 1)[0]
            label = _clean_text(name, 24) if _contains_chinese(name) else f"第{index}处理模块"
            component_nodes.append(
                PatentFigureNode(
                    node_id=f"component_{index}",
                    label=f"{100 + index * 10}  {label}",
                    kind="component",
                )
            )
        component_nodes.append(PatentFigureNode(node_id="system_output", label="输出数据接口", kind="data"))
        figures.append(
            PatentFigure(
                figure_no=2,
                title="本发明系统的结构示意图",
                kind="system",
                nodes=component_nodes,
                edges=[
                    PatentFigureEdge(source=left.node_id, target=right.node_id)
                    for left, right in zip(component_nodes, component_nodes[1:])
                ],
            )
        )
    return figures


def ensure_patent_figures(
    figures: list[PatentFigure], solution: TechnicalSolution
) -> list[PatentFigure]:
    valid = [figure for figure in figures if len(figure.nodes) >= 2]
    result = valid[:4] or build_default_patent_figures(solution)
    for index, figure in enumerate(result, start=1):
        figure.figure_no = index
        if not _contains_chinese(figure.title):
            figure.title = "本发明方法的总体流程图" if figure.kind == "flowchart" else "本发明系统的结构示意图"
        original_to_normalized: dict[str, str] = {}
        normalized_nodes: list[PatentFigureNode] = []
        for node_index, node in enumerate(figure.nodes[:10], start=1):
            node_id = f"node_{node_index}"
            original_to_normalized.setdefault(node.node_id, node_id)
            if not _contains_chinese(node.label):
                prefix = f"S{100 + node_index}" if figure.kind == "flowchart" else str(100 + node_index * 10)
                node.label = f"{prefix}  执行对应技术处理"
            node.node_id = node_id
            normalized_nodes.append(node)
        if figure.kind == "flowchart":
            step_number = 101
            for node in normalized_nodes:
                if re.match(r"^S\d{3}\b", node.label, re.IGNORECASE):
                    node.label = re.sub(r"^S\d{3}\b", f"S{step_number}", node.label, count=1, flags=re.IGNORECASE)
                    step_number += 1
        normalized_edges: list[PatentFigureEdge] = []
        for edge in figure.edges:
            source = original_to_normalized.get(edge.source)
            target = original_to_normalized.get(edge.target)
            if source and target and source != target:
                normalized_edges.append(PatentFigureEdge(source=source, target=target, label=edge.label))
        figure.nodes = normalized_nodes
        figure.edges = normalized_edges or [
            PatentFigureEdge(source=left.node_id, target=right.node_id)
            for left, right in zip(normalized_nodes, normalized_nodes[1:])
        ]
        figure.image_path = None
        figure.mermaid_path = None
    return result


def drawing_descriptions(figures: list[PatentFigure]) -> list[str]:
    return [f"图{figure.figure_no}为{figure.title.rstrip('。')}。" for figure in figures]


_WINDOWS_FONTS = os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts")
_CJK_FONT_CANDIDATES = (
    f"{_WINDOWS_FONTS}/msyh.ttc",
    f"{_WINDOWS_FONTS}/msyh.ttf",
    f"{_WINDOWS_FONTS}/simhei.ttf",
    f"{_WINDOWS_FONTS}/simsun.ttc",
    f"{_WINDOWS_FONTS}/Deng.ttf",
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
    "/System/Library/Fonts/STHeiti Medium.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
    "/System/Library/Fonts/Supplemental/Songti.ttc",
    "/Library/Fonts/Arial Unicode.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/source-han-sans/SourceHanSansSC-Regular.otf",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
    "/usr/share/fonts/wqy-microhei/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
)
# 固定路径都不存在时，在这些字体目录里按文件名查找
_FONT_DIRS = (
    _WINDOWS_FONTS,
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Windows", "Fonts"),
    "/System/Library/Fonts", "/Library/Fonts", os.path.expanduser("~/Library/Fonts"),
    "/usr/share/fonts", "/usr/local/share/fonts", os.path.expanduser("~/.local/share/fonts"), os.path.expanduser("~/.fonts"),
)
_CJK_NAME_HINTS = (
    "cjk", "sourcehan", "notosanssc", "notoserifsc", "wqy", "msyh", "simhei", "simsun", "deng",
    "pingfang", "hiragino", "stheiti", "songti", "droidsansfallback", "arialuni", "arial unicode",
)


def _font_files_in(directory: str) -> list[Path]:
    root = Path(directory)
    if not directory or not root.is_dir():
        return []
    found: list[Path] = []
    try:
        for path in root.rglob("*"):
            name = path.name.lower()
            if path.suffix.lower() in {".ttf", ".ttc", ".otf"} and any(hint in name for hint in _CJK_NAME_HINTS):
                found.append(path)
    except OSError:
        return found
    return sorted(found)


def _fontconfig_candidates() -> list[Path]:
    import shutil
    import subprocess

    if not shutil.which("fc-list"):
        return []
    try:
        output = subprocess.run(
            ["fc-list", ":lang=zh", "file"], capture_output=True, text=True, timeout=10, check=False,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [Path(line.split(":")[0].strip()) for line in output.splitlines() if line.strip()]


def _draws_chinese(path: Path) -> bool:
    try:
        font = ImageFont.truetype(str(path), size=24)
    except (OSError, ValueError):
        return False
    return has_glyph(font, "汉")


@lru_cache(maxsize=8)
def _locate_cjk_font(override: str) -> Path | None:
    if override:
        path = Path(override).expanduser()
        if path.is_file() and _draws_chinese(path):
            return path
    seen: set[Path] = set()

    def candidates():
        yield from (Path(item) for item in _CJK_FONT_CANDIDATES)
        for directory in _FONT_DIRS:
            yield from _font_files_in(directory)
        yield from _fontconfig_candidates()

    for path in candidates():
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        if _draws_chinese(path):
            return path
    return None


def find_cjk_font() -> Path | None:
    """Return a font able to draw Chinese labels, or None if the system has none.

    Set L2D_FONT_PATH to force a specific font file. Known locations on Windows, macOS and
    Linux are tried first, then font directories by file name, then fontconfig (fc-list).
    A candidate is only accepted if it really contains Chinese glyphs.
    """

    return _locate_cjk_font(os.environ.get("L2D_FONT_PATH", "").strip())


_MISSING_GLYPH = "\U0010fffd"


def has_glyph(font: ImageFont.FreeTypeFont, char: str) -> bool:
    """True if the font really contains a glyph for char (not just its .notdef box)."""

    try:
        glyph = font.getmask(char)
        missing = font.getmask(_MISSING_GLYPH)
    except Exception:  # noqa: BLE001 - a font that cannot even measure is unusable for this character
        return False
    return glyph.getbbox() is not None and (glyph.size, bytes(glyph)) != (missing.size, bytes(missing))


class _Fonts:
    """A CJK font plus a Latin fallback.

    Many CJK-only fonts (for example Droid Sans Fallback, the only Chinese font on some Linux
    systems) have no ASCII glyphs, so step numbers such as S101, reference numerals such as 110
    and words such as token were drawn as empty boxes. Each character is drawn with the first
    font that actually has its glyph; Pillow's built-in vector font covers the Latin side.
    """

    def __init__(self, cjk: ImageFont.FreeTypeFont | None, latin: ImageFont.FreeTypeFont):
        self.cjk, self.latin = cjk, latin
        self._cache: dict[str, ImageFont.FreeTypeFont] = {}
        cjk_ascent, cjk_descent = cjk.getmetrics() if cjk is not None else (0, 0)
        latin_ascent, latin_descent = latin.getmetrics()
        self.ascent, self.descent = max(cjk_ascent, latin_ascent), max(cjk_descent, latin_descent)

    def pick(self, char: str) -> ImageFont.FreeTypeFont:
        if char not in self._cache:
            use_cjk = self.cjk is not None and not char.isspace() and has_glyph(self.cjk, char)
            self._cache[char] = self.cjk if use_cjk else self.latin  # type: ignore[assignment]
        return self._cache[char]

    def runs(self, text: str) -> list[tuple[ImageFont.FreeTypeFont, str]]:
        runs: list[tuple[ImageFont.FreeTypeFont, str]] = []
        for char in text:
            font = self.pick(char)
            if runs and runs[-1][0] is font:
                runs[-1] = (font, runs[-1][1] + char)
            else:
                runs.append((font, char))
        return runs

    def length(self, text: str) -> float:
        return sum(font.getlength(run) for font, run in self.runs(text))


def _font(size: int) -> _Fonts:
    path = find_cjk_font()
    cjk = ImageFont.truetype(str(path), size=size) if path is not None else None
    return _Fonts(cjk, ImageFont.load_default(size=size))


def _draw_text(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, fonts: _Fonts, *, fill="black", anchor="ls") -> None:
    """Draw one line with per-character font fallback; supports the PIL anchors used in this module."""

    x, y = xy
    width = fonts.length(text)
    horizontal, vertical = anchor[0], anchor[1]
    x -= {"l": 0, "m": width / 2, "r": width}[horizontal]
    baseline = y + {
        "a": fonts.ascent, "t": fonts.ascent, "m": (fonts.ascent - fonts.descent) / 2, "s": 0, "b": -fonts.descent,
    }[vertical]
    for font, run in fonts.runs(text):
        draw.text((x, baseline), run, fill=fill, font=font, anchor="ls")
        x += font.getlength(run)


def _draw_lines(
    draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str, fonts: _Fonts, *, fill="black", anchor="mm", spacing=8
) -> None:
    """Centered multi-line text; vertical anchor 'm' centres the whole block, 'a' puts its top at y."""

    lines = text.split("\n")
    line_height = fonts.ascent + fonts.descent + spacing
    block = line_height * len(lines) - spacing
    top = xy[1] - block / 2 if anchor[1] == "m" else xy[1]
    for index, line in enumerate(lines):
        _draw_text(draw, (xy[0], top + index * line_height), line, fonts, fill=fill, anchor=anchor[0] + "a")


def _is_word_char(char: str) -> bool:
    return char.isascii() and char.isalnum()


def _wrap(draw: ImageDraw.ImageDraw, value: str, font: _Fonts, width: int) -> str:
    """Wrap to at most 3 lines; never split inside an ASCII word such as token or S101."""

    lines: list[str] = []
    current = ""
    for char in value:
        candidate = current + char
        if current and font.length(candidate) > width:
            cut = len(current)
            if _is_word_char(char) and _is_word_char(current[-1]):
                # the overflow lands inside a word: move the whole word to the next line
                while cut > 0 and _is_word_char(current[cut - 1]):
                    cut -= 1
            if 0 < cut < len(current):
                lines.append(current[:cut])
                current = current[cut:] + char
            else:
                lines.append(current)
                current = char
        else:
            current = candidate
    if current:
        lines.append(current)
    return "\n".join(lines[:3])


def _draw_node(
    draw: ImageDraw.ImageDraw,
    node: PatentFigureNode,
    box: tuple[int, int, int, int],
    font: _Fonts,
) -> None:
    left, top, right, bottom = box
    if node.kind == "start_end":
        draw.rounded_rectangle(box, radius=55, fill="white", outline="black", width=LINE_WIDTH)
    elif node.kind == "decision":
        center_x = (left + right) // 2
        center_y = (top + bottom) // 2
        draw.polygon(
            [(center_x, top), (right, center_y), (center_x, bottom), (left, center_y)],
            fill="white",
            outline="black",
            width=LINE_WIDTH,
        )
    elif node.kind == "data":
        offset = 45
        draw.polygon(
            [(left + offset, top), (right, top), (right - offset, bottom), (left, bottom)],
            fill="white",
            outline="black",
        )
        draw.line(
            [(left + offset, top), (right, top), (right - offset, bottom), (left, bottom), (left + offset, top)],
            fill="black",
            width=LINE_WIDTH,
            joint="curve",
        )
    else:
        draw.rectangle(box, fill="white", outline="black", width=LINE_WIDTH)
        if node.kind == "component":
            draw.rectangle((left + 12, top + 12, right - 12, bottom - 12), outline="black", width=2)

    text = _wrap(draw, _clean_text(node.label, 52), font, right - left - 150)
    _draw_lines(draw, ((left + right) / 2, (top + bottom) / 2), text, font, anchor="mm", spacing=8)


def _arrow_head(draw: ImageDraw.ImageDraw, start: tuple[int, int], end: tuple[int, int]) -> None:
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    length = 24
    spread = 0.55
    points = [
        end,
        (int(end[0] - length * math.cos(angle - spread)), int(end[1] - length * math.sin(angle - spread))),
        (int(end[0] - length * math.cos(angle + spread)), int(end[1] - length * math.sin(angle + spread))),
    ]
    draw.polygon(points, fill="black")


def _draw_edge(
    draw: ImageDraw.ImageDraw,
    start_box: tuple[int, int, int, int],
    end_box: tuple[int, int, int, int],
    label: str,
    font: ImageFont.ImageFont,
) -> None:
    source_center = ((start_box[0] + start_box[2]) // 2, (start_box[1] + start_box[3]) // 2)
    target_center = ((end_box[0] + end_box[2]) // 2, (end_box[1] + end_box[3]) // 2)
    if abs(source_center[1] - target_center[1]) < NODE_HEIGHT:
        if source_center[0] < target_center[0]:
            start = (start_box[2], source_center[1])
            end = (end_box[0], target_center[1])
        else:
            start = (start_box[0], source_center[1])
            end = (end_box[2], target_center[1])
        points = [start, end]
    else:
        start = (source_center[0], start_box[3])
        end = (target_center[0], end_box[1])
        if abs(start[0] - end[0]) > 80:
            bend_y = (start[1] + end[1]) // 2
            points = [start, (start[0], bend_y), (end[0], bend_y), end]
        else:
            points = [start, end]
    draw.line(points, fill="black", width=LINE_WIDTH, joint="curve")
    _arrow_head(draw, points[-2], points[-1])
    if label:
        midpoint = ((points[0][0] + points[1][0]) // 2 + 16, (points[0][1] + points[1][1]) // 2)
        _draw_text(draw, midpoint, _clean_text(label, 12), font, anchor="lm")


def _optional_branch(
    nodes: list[PatentFigureNode], edges: list[PatentFigureEdge]
) -> tuple[str, str, str] | None:
    node_ids = {node.node_id for node in nodes}
    edge_pairs = {(edge.source, edge.target) for edge in edges}
    for node in nodes:
        if node.kind != "decision":
            continue
        targets = [edge.target for edge in edges if edge.source == node.node_id and edge.target in node_ids]
        if len(targets) != 2:
            continue
        first, second = targets
        if (first, second) in edge_pairs:
            return node.node_id, first, second
        if (second, first) in edge_pairs:
            return node.node_id, second, first
    return None


def _render_png(figure: PatentFigure, output_path: Path) -> None:
    nodes = figure.nodes[:10]
    branch = _optional_branch(nodes, figure.edges)
    branch_node_id = branch[1] if branch else None
    main_nodes = [node for node in nodes if node.node_id != branch_node_id]
    extra_branch_row = 1 if branch else 0
    height = (
        MARGIN_Y * 2
        + (len(main_nodes) + extra_branch_row) * NODE_HEIGHT
        + max(0, len(main_nodes) + extra_branch_row - 1) * VERTICAL_GAP
    )
    canvas_width = 2200 if branch else CANVAS_WIDTH
    image = Image.new("L", (canvas_width, height), color="white")
    draw = ImageDraw.Draw(image)
    node_font = _font(34)
    edge_font = _font(25)
    left = 180 if branch else (canvas_width - NODE_WIDTH) // 2
    boxes: dict[str, tuple[int, int, int, int]] = {}
    top = MARGIN_Y
    for node in main_nodes:
        boxes[node.node_id] = (left, top, left + NODE_WIDTH, top + NODE_HEIGHT)
        top += NODE_HEIGHT + VERTICAL_GAP
        if branch and node.node_id == branch[0]:
            top += NODE_HEIGHT + VERTICAL_GAP
    if branch:
        decision_box = boxes[branch[0]]
        branch_width = 720
        branch_top = decision_box[3] + VERTICAL_GAP
        boxes[branch[1]] = (canvas_width - branch_width - 90, branch_top, canvas_width - 90, branch_top + NODE_HEIGHT)

    valid_edges = [edge for edge in figure.edges if edge.source in boxes and edge.target in boxes]
    if not valid_edges:
        valid_edges = [
            PatentFigureEdge(source=left_node.node_id, target=right_node.node_id)
            for left_node, right_node in zip(nodes, nodes[1:])
        ]
    for edge in valid_edges:
        _draw_edge(draw, boxes[edge.source], boxes[edge.target], edge.label, edge_font)
    for node in nodes:
        _draw_node(draw, node, boxes[node.node_id], node_font)
    image.save(output_path, format="PNG", dpi=(300, 300), optimize=True)


def _mermaid_node(node: PatentFigureNode) -> str:
    label = _clean_text(node.label, 52).replace('"', "'").replace("\n", "<br/>")
    if node.kind == "start_end":
        return f'{node.node_id}(["{label}"])'
    if node.kind == "decision":
        return f'{node.node_id}{{"{label}"}}'
    if node.kind == "data":
        return f'{node.node_id}[/"{label}"/]'
    return f'{node.node_id}["{label}"]'


def _mermaid(figure: PatentFigure) -> str:
    direction = "TD"
    lines = [
        "%% 专利附图可编辑源文件；由技术方案重新生成，未复用论文原图",
        f"flowchart {direction}",
    ]
    node_ids = {node.node_id for node in figure.nodes[:10]}
    lines.extend(f"    {_mermaid_node(node)}" for node in figure.nodes[:10])
    for edge in figure.edges:
        if edge.source not in node_ids or edge.target not in node_ids:
            continue
        connector = f"-->|{_clean_text(edge.label, 12)}|" if edge.label else "-->"
        lines.append(f"    {edge.source} {connector} {edge.target}")
    lines.append("    classDef patent fill:#fff,stroke:#000,color:#000,stroke-width:2px;")
    lines.append(f"    class {','.join(node_ids)} patent;")
    return "\n".join(lines) + "\n"


def _draw_hatched_bar(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    series_index: int,
) -> None:
    left, top, right, bottom = box
    fills = ("white", "#d9d9d9", "#a6a6a6")
    draw.rectangle(box, fill=fills[series_index % len(fills)], outline="black", width=3)
    if series_index == 0:
        return
    spacing = 18 if series_index == 1 else 12
    for offset in range(left - (bottom - top), right + (bottom - top), spacing):
        start_x = max(left, offset)
        start_y = bottom - max(0, left - offset)
        end_x = min(right, offset + (bottom - top))
        end_y = bottom - (end_x - offset)
        if start_y >= top and end_y <= bottom:
            draw.line((start_x, start_y, end_x, end_y), fill="#777777", width=1)


def render_experiment_chart(
    series: list[ExperimentSeries],
    output_dir: Path,
    figure_no: int,
) -> Path | None:
    """Redraw disclosed comparison data as a monochrome patent-style chart."""

    if not series or not series[0].labels:
        return None
    labels = series[0].labels
    comparable = [item for item in series if item.labels == labels]
    if not comparable:
        return None

    output_dir.mkdir(parents=True, exist_ok=True)
    image_path = output_dir / f"figure-{figure_no}.png"
    csv_path = output_dir / f"figure-{figure_no}.csv"
    all_values = [value for item in comparable for value in item.values]
    axis_min = max(0, math.floor(min(all_values) - 2))
    axis_max = min(100, math.ceil(max(all_values) + 2))
    if axis_max - axis_min < 6:
        axis_max = min(100, axis_min + 6)

    width, height = 1900, 1080
    plot_left, plot_top, plot_right, plot_bottom = 180, 180, 1810, 820
    image = Image.new("L", (width, height), color="white")
    draw = ImageDraw.Draw(image)
    axis_font = _font(28)
    label_font = _font(27)
    value_font = _font(24)
    legend_font = _font(28)

    draw.line((plot_left, plot_top, plot_left, plot_bottom), fill="black", width=4)
    draw.line((plot_left, plot_bottom, plot_right, plot_bottom), fill="black", width=4)
    tick_step = max(1, math.ceil((axis_max - axis_min) / 5))
    ticks = list(range(axis_min, axis_max + 1, tick_step))
    if ticks[-1] != axis_max:
        ticks.append(axis_max)
    for tick in ticks:
        ratio = (tick - axis_min) / max(1, axis_max - axis_min)
        y = round(plot_bottom - ratio * (plot_bottom - plot_top))
        draw.line((plot_left - 10, y, plot_right, y), fill="#bfbfbf", width=1)
        _draw_text(draw, (plot_left - 22, y), str(tick), axis_font, anchor="rm")

    group_width = (plot_right - plot_left) / len(labels)
    bar_gap = 12
    bar_width = min(92, int((group_width - 70) / max(1, len(comparable))))
    for label_index, label in enumerate(labels):
        group_center = plot_left + group_width * (label_index + 0.5)
        total_width = len(comparable) * bar_width + (len(comparable) - 1) * bar_gap
        first_left = int(group_center - total_width / 2)
        for series_index, item in enumerate(comparable):
            value = item.values[label_index]
            ratio = (value - axis_min) / max(1, axis_max - axis_min)
            top = round(plot_bottom - ratio * (plot_bottom - plot_top))
            left = first_left + series_index * (bar_width + bar_gap)
            right = left + bar_width
            _draw_hatched_bar(draw, (left, top, right, plot_bottom), series_index)
            _draw_text(draw, ((left + right) // 2, top - 12), f"{value:.1f}", value_font, anchor="mb")
        wrapped = label.replace("-", "-\n", 1) if len(label) > 10 else label
        _draw_lines(draw, (group_center, plot_bottom + 25), wrapped, label_font, anchor="ma", spacing=3)

    legend_x = plot_left
    for series_index, item in enumerate(comparable):
        box = (legend_x, 65, legend_x + 70, 110)
        _draw_hatched_bar(draw, box, series_index)
        _draw_text(draw, (legend_x + 88, 87), item.name, legend_font, anchor="lm")
        legend_x += 88 + int(legend_font.length(item.name)) + 80
    _draw_text(draw, (plot_left, 145), "平均准确率（%）", axis_font, anchor="ls")
    _draw_text(draw, (width // 2, 1010), "干预方式", axis_font, anchor="mm")
    image.save(image_path, format="PNG", dpi=(300, 300), optimize=True)

    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["干预方式", *[item.name for item in comparable]])
        for index, label in enumerate(labels):
            writer.writerow([label, *[f"{item.values[index]:.1f}" for item in comparable]])

    manifest_path = output_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else []
    manifest.append(
        {
            "figure_no": figure_no,
            "title": "不同向量来源与适配方式的平均准确率对比图",
            "kind": "experiment_chart",
            "png": image_path.name,
            "data": csv_path.name,
            "source_policy": "由论文披露的结构化实验数据重新绘制，未复制或嵌入论文原始图片",
        }
    )
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return image_path


def render_patent_figures(figures: list[PatentFigure], output_dir: Path) -> list[PatentFigure]:
    output_dir.mkdir(parents=True, exist_ok=True)
    for path in output_dir.glob("figure-*"):
        if path.is_file() and path.suffix.lower() in {".png", ".mmd", ".csv"}:
            path.unlink()
    manifest_path = output_dir / "manifest.json"
    if manifest_path.is_file():
        manifest_path.unlink()
    manifest: list[dict[str, object]] = []
    for index, figure in enumerate(figures, start=1):
        figure.figure_no = index
        stem = f"figure-{index}"
        image_path = output_dir / f"{stem}.png"
        mermaid_path = output_dir / f"{stem}.mmd"
        _render_png(figure, image_path)
        mermaid_path.write_text(_mermaid(figure), encoding="utf-8")
        figure.image_path = str(image_path.resolve())
        figure.mermaid_path = str(mermaid_path.resolve())
        manifest.append(
            {
                "figure_no": index,
                "title": figure.title,
                "kind": figure.kind,
                "png": image_path.name,
                "mermaid": mermaid_path.name,
                "source_policy": "由结构化技术方案重新生成，未复制或嵌入论文原始图片",
            }
        )
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return figures
