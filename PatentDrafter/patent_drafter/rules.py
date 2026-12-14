from __future__ import annotations

import re
from collections import defaultdict

from .normalize import ABSTRACT_LIMIT, parse_references
from .schemas import (
    CheckReport,
    ClaimSet,
    FigureSpec,
    Finding,
    PatentAbstract,
    Specification,
)

# 依据：专利法第26条第3、4款，专利法实施细则第17—23条，专利审查指南第二部分第二章。
# 这里只实现可以程序化判定的形式与一致性规则；创造性、保护范围是否恰当须由专利代理师判断。

SEVERITY_WEIGHT = {"critical": 20, "major": 10, "minor": 4, "note": 1}
TITLE_LIMIT = 25

PROMOTIONAL = (
    "世界领先", "国际领先", "国内领先", "国内首创", "首创", "革命性", "最佳", "最优", "完美", "彻底解决",
    "无与伦比", "填补空白", "绝对", "唯一",
)
VAGUE = ("大约", "约为", "左右", "可能", "例如", "优选", "最好", "等等", "之类", "诸如", "适当地", "较佳", "较优")
PAPER_VOICE = ("本文", "我们", "作者", "本研究", "论文", "本工作")
CLAIM_FORBIDDEN = re.compile(r"如(?:说明书|附图|图\s*\d)|参见图|见图|根据说明书|如上所述的说明书")
_FIGURE_REF = re.compile(r"图\s*(\d+)")
_STOP_CHARS = set("的、，；：和及与或在中为由将被并对从向到按用经且而则其该此时后前内间之上下。（）()")
_BOILERPLATE = ("根据权利要求", "其特征在于", "包括以下步骤", "如权利要求", "所述方法", "所述的方法")


def score(findings: list[Finding]) -> tuple[int, bool]:
    total = max(0, 100 - sum(SEVERITY_WEIGHT[f.severity] for f in findings))
    passed = not any(f.severity in ("critical", "major") for f in findings)
    return total, passed


def _bigrams(text: str) -> set[str]:
    chinese = re.sub(r"[^\u4e00-\u9fff]", "", text)
    ascii_tokens = set(re.findall(r"[a-z][a-z0-9_-]{2,}", text.lower()))
    return {chinese[i : i + 2] for i in range(max(0, len(chinese) - 1))} | ascii_tokens


def _contains_any(text: str, words: tuple[str, ...]) -> list[str]:
    return [word for word in words if word in text]


def _ancestors_text(claims: ClaimSet, number: int, seen: set[int] | None = None) -> str:
    seen = seen or set()
    by_number = {claim.number: claim for claim in claims.claims}
    claim = by_number.get(number)
    if claim is None or number in seen:
        return ""
    seen.add(number)
    return "".join(_ancestors_text(claims, ref, seen) + by_number[ref].text for ref in claim.refers_to if ref in by_number and ref < number)


def check_claims(claims: ClaimSet, spec: Specification) -> list[Finding]:
    findings: list[Finding] = []

    def add(code: str, severity: str, message: str, location: str, suggestion: str = "") -> None:
        findings.append(Finding(code=code, part="claims", severity=severity, message=message, location=location, suggestion=suggestion))

    items = claims.claims
    if not items:
        add("C01", "critical", "权利要求书为空", "权利要求书", "至少撰写一项独立权利要求")
        return findings
    if not items[0].independent:
        add("C01", "critical", "第1项权利要求必须是独立权利要求", "权利要求1")
    if not any(item.category == "method" and item.independent for item in items):
        add("C09", "major", "缺少方法类独立权利要求", "权利要求书", "增加一项方法独立权利要求")
    if not any(item.category in ("system", "medium", "other") and item.independent for item in items):
        add("C09", "minor", "只有方法类权利要求，建议补充装置/系统或计算机可读存储介质权利要求", "权利要求书")

    multi_dependent: set[int] = set()
    for item in items:
        _, multiple = parse_references(item.text)
        if multiple and item.refers_to:
            multi_dependent.add(item.number)

    corpus = " ".join([
        *spec.technical_solution, *spec.embodiments, *spec.technical_problem, *spec.beneficial_effects,
    ])
    spec_grams = _bigrams(corpus)

    for item in items:
        where = f"权利要求{item.number}"
        text = item.text
        if text.count("。") != 1 or not text.endswith("。"):
            add("C03", "major", "一项权利要求只能在末尾使用一个句号", where)
        if item.independent and not item.refers_to:
            if not any(word in text for word in ("其特征在于", "包括", "包含", "其中")):
                add("C04", "major", "独立权利要求应写明前序部分和特征部分（如“其特征在于，包括…”）", where)
            elif "其特征在于" not in text:
                add("C04", "note", "独立权利要求建议使用“其特征在于”划分前序与特征部分", where)
            if text.startswith(("根据权利要求", "如权利要求")):
                add("C05", "major", "独立权利要求不应以引用其他权利要求开头", where)
        if item.refers_to:
            if not re.match(r"^(?:根据|如|按照|依据)权利要求\s*\d+", text) and not item.independent:
                add("C05", "major", "从属权利要求应以“根据权利要求N所述的…”开头引用在先权利要求", where)
            if any(ref >= item.number for ref in parse_references(text)[0]):
                add("C05", "critical", "权利要求只能引用在前的权利要求", where)
            if item.number in multi_dependent and any(ref in multi_dependent for ref in item.refers_to):
                add("C05", "major", "多项引用的权利要求不能被另一项多项引用的权利要求引用（细则第22条第2款）", where)
        forbidden = CLAIM_FORBIDDEN.search(text)
        if forbidden:
            add("C07", "major", f"权利要求不得使用“{forbidden.group(0)}”这类引用说明书或附图的写法", where)
        promo = _contains_any(text, PROMOTIONAL)
        if promo:
            add("C07", "major", f"权利要求含商业性宣传用语：{'、'.join(promo)}", where)
        vague = _contains_any(text, VAGUE)
        if vague:
            add("C08", "minor", f"权利要求含不确定用语：{'、'.join(vague)}，应改为明确的限定或数值范围", where)
        if _contains_any(text, PAPER_VOICE):
            add("C07", "major", "权利要求含论文口吻用语", where)

        earlier = _ancestors_text(claims, item.number)
        for match in re.finditer(r"所述([^，；：。（）()]+)", text):
            body = match.group(1)
            nested = body.find("所述")  # “所述主干时所述主干标记”：第二个“所述”另算一次
            if nested >= 0:
                body = body[:nested]
            term = ""
            for char in body:
                if char in _STOP_CHARS:
                    break
                term += char
                if len(term) >= 6:
                    break
            if len(term) < 2:
                continue
            probe = term[:2]  # 名词的前两个字足以判断是否已引入；更长的前缀会把后面紧跟的词当成名词的一部分
            if probe not in earlier and probe not in text[: match.start()]:
                add("C06", "minor", f"“所述{term}”缺少先行引入（应先写“一个/一种{term}”）", where)
                break

        # 支持性：权利要求的每个技术特征应能在说明书中找到对应描述（专利法第26条第4款）
        unsupported = []
        for segment in re.split(r"[；：]", text):
            cleaned = segment
            for word in _BOILERPLATE:
                cleaned = cleaned.replace(word, "")
            grams = _bigrams(cleaned)
            if len(grams) < 5:
                continue
            if len(grams & spec_grams) / len(grams) < 0.4:
                unsupported.append(segment[:24])
        if unsupported:
            add("C13", "major", f"以下技术特征在说明书中缺少对应描述：{'；'.join(unsupported[:3])}", where,
                "在说明书“发明内容”和“具体实施方式”中补充这些特征的具体描述，或从权利要求中删除")
    return findings


def check_specification(spec: Specification, title: str, figures: list[FigureSpec]) -> list[Finding]:
    findings: list[Finding] = []

    def add(code: str, severity: str, message: str, location: str, suggestion: str = "") -> None:
        findings.append(Finding(code=code, part="specification", severity=severity, message=message, location=location, suggestion=suggestion))

    required = (
        ("技术领域", spec.technical_field, "critical"),
        ("背景技术", spec.background, "major"),
        ("发明内容·技术问题", spec.technical_problem, "major"),
        ("发明内容·技术方案", spec.technical_solution, "critical"),
        ("发明内容·有益效果", spec.beneficial_effects, "major"),
        ("具体实施方式", spec.embodiments, "critical"),
    )
    for label, value, severity in required:
        if not value:
            add("S01", severity, f"说明书缺少“{label}”", label)
    if figures and not spec.drawing_descriptions:
        add("S01", "major", "说明书缺少“附图说明”", "附图说明")

    detail_chars = sum(len(item) for item in spec.embodiments)
    if spec.embodiments and detail_chars < 300:
        add("S07", "major", f"具体实施方式过于简略（{detail_chars}字），不足以使本领域技术人员实施", "具体实施方式")

    whole = "\n".join([
        *spec.technical_field, *spec.background, *spec.technical_problem, *spec.technical_solution,
        *spec.beneficial_effects, *spec.drawing_descriptions, *spec.embodiments,
    ])
    voice = _contains_any(whole, PAPER_VOICE)
    if voice:
        add("S05", "major", f"说明书含论文口吻用语：{'、'.join(voice)}", "说明书")
    promo = _contains_any(whole, PROMOTIONAL)
    if promo:
        add("S06", "minor", f"说明书含绝对化或宣传性用语：{'、'.join(promo)}", "说明书")

    figure_numbers = {figure.figure_no for figure in figures}
    described = {int(n) for item in spec.drawing_descriptions for n in _FIGURE_REF.findall(item)}
    for number in sorted(figure_numbers - described):
        add("S03", "major", f"图{number}没有对应的附图说明", "附图说明")
    body_refs = {int(n) for item in [*spec.embodiments, *spec.technical_solution] for n in _FIGURE_REF.findall(item)}
    for number in sorted((body_refs | described) - figure_numbers) if figure_numbers else []:
        add("S03", "major", f"说明书提到图{number}，但没有这幅附图", "附图说明")
    for number in sorted(figure_numbers - body_refs):
        add("S03", "minor", f"具体实施方式没有引用图{number}", "具体实施方式")

    for numeral in spec.reference_numerals:
        if numeral.numeral and numeral.numeral not in whole:
            add("S04", "minor", f"附图标记{numeral.numeral}（{numeral.name}）没有在说明书正文中出现", "附图标记")
    if not title.strip():
        add("T01", "critical", "发明名称为空", "发明名称")
    return findings


def check_title(title: str) -> list[Finding]:
    findings: list[Finding] = []
    stripped = title.strip()
    if not stripped:
        return [Finding(code="T01", part="title", severity="critical", message="发明名称为空", location="发明名称")]
    if len(stripped) > TITLE_LIMIT:
        findings.append(Finding(
            code="T02", part="title", severity="minor",
            message=f"发明名称{len(stripped)}字，超过一般{TITLE_LIMIT}字的要求", location="发明名称",
            suggestion="压缩为技术对象加核心手段",
        ))
    if not re.search(r"方法|系统|装置|设备|介质|终端|芯片|产品", stripped):
        findings.append(Finding(
            code="T03", part="title", severity="note", message="发明名称未体现主题类型（方法/系统/装置等）", location="发明名称",
        ))
    return findings


def check_abstract(abstract: PatentAbstract, figures: list[FigureSpec]) -> list[Finding]:
    findings: list[Finding] = []

    def add(code: str, severity: str, message: str, suggestion: str = "") -> None:
        findings.append(Finding(code=code, part="abstract", severity=severity, message=message, location="说明书摘要", suggestion=suggestion))

    text = abstract.text.strip()
    if not text:
        add("A01", "critical", "说明书摘要为空")
        return findings
    length = len(re.sub(r"\s+", "", text))
    if length > ABSTRACT_LIMIT:
        add("A02", "major", f"说明书摘要{length}字，超过{ABSTRACT_LIMIT}字的限制（细则第23条）", "压缩到300字以内，保留技术领域、技术问题、技术方案要点和主要用途")
    elif length < 80:
        add("A02", "minor", f"说明书摘要只有{length}字，信息偏少")
    voice = _contains_any(text, PAPER_VOICE)
    promo = _contains_any(text, PROMOTIONAL)
    if voice or promo:
        add("A03", "major", f"说明书摘要含不应出现的用语：{'、'.join(voice + promo)}")
    if figures and abstract.figure_no not in {figure.figure_no for figure in figures}:
        add("A04", "minor", "未指定有效的摘要附图")
    return findings


def check_drawings(figures: list[FigureSpec]) -> list[Finding]:
    from pathlib import Path

    findings: list[Finding] = []
    if not figures:
        findings.append(Finding(
            code="D01", part="drawings", severity="major", message="没有说明书附图", location="说明书附图",
            suggestion="发明为方法或系统时通常应提供流程图或系统结构图",
        ))
    for figure in figures:
        if not figure.image_path or not Path(figure.image_path).is_file():
            findings.append(Finding(
                code="D02", part="drawings", severity="major", message=f"图{figure.figure_no}缺少图像文件", location=f"图{figure.figure_no}",
            ))
    return findings


def run_checks(
    *, title: str, claims: ClaimSet, spec: Specification, abstract: PatentAbstract, figures: list[FigureSpec]
) -> CheckReport:
    findings = [
        *check_title(title),
        *check_claims(claims, spec),
        *check_specification(spec, title, figures),
        *check_abstract(abstract, figures),
        *check_drawings(figures),
    ]
    total, passed = score(findings)
    return CheckReport(findings=findings, score=total, passed=passed)


def group_by_part(findings: list[Finding]) -> dict[str, list[Finding]]:
    grouped: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        grouped[finding.part].append(finding)
    return dict(grouped)
