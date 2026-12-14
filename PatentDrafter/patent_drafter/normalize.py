from __future__ import annotations

import re

from .schemas import Claim, ClaimSet, PatentAbstract, Specification

ABSTRACT_LIMIT = 300

_REF_RE = re.compile(
    r"权利要求\s*(\d+)\s*(?:(?:至|到|-|~|－|—)\s*(\d+))?\s*(?:中)?(任一项|任意一项|之一|中任一项)?"
)
_LEADING_NUMBER_RE = re.compile(r"^\s*(?:权利要求)?\s*\d{1,3}\s*[.、．:：)）]\s*")
# 顺序有意义：长的短语先替换
_PAPER_VOICE = {
    "论文披露的": "本发明实施例披露的", "论文中": "本发明中", "论文": "本发明",
    "本文": "本发明", "我们": "本发明", "本研究": "本发明", "本工作": "本发明",
}


def parse_references(text: str) -> tuple[list[int], bool]:
    """Claims referred to by a claim text, and whether it is a multiple reference."""

    refs: list[int] = []
    multiple = False
    for match in _REF_RE.finditer(text):
        start = int(match.group(1))
        end = int(match.group(2)) if match.group(2) else start
        if match.group(3) or end != start:
            multiple = True
        refs.extend(range(start, max(start, end) + 1))
    unique = sorted(dict.fromkeys(refs))
    return unique, multiple or len(unique) > 1


def _fix_claim_text(text: str) -> str:
    text = _LEADING_NUMBER_RE.sub("", text.strip())
    text = re.sub(r"(?<=[\u4e00-\u9fff，。；：、（）])\s+|\s+(?=[\u4e00-\u9fff，。；：、（）])", "", text)
    text = re.sub(r"\s+", " ", text)
    body = text.rstrip("。.；;，, ")
    # 一项权利要求只允许在末尾使用句号：内部句号改为分号
    body = body.replace("。", "；")
    return body + "。"


def clean_title(title: str) -> str:
    """Drop paper-style words from a title (e.g. a placeholder derived from an English paper title)."""

    value = title.strip()
    for old in ("基于论文技术方案的", "基于论文的", "论文技术方案", "论文"):
        value = value.replace(old, "")
    if value in ("一种方法", "一种系统", "一种装置", "一种设备"):
        value = "一种计算机处理" + value[2:]
    return value.strip() or title.strip()


def normalize_claims(claims: ClaimSet) -> ClaimSet:
    """Mechanical fixes that never change meaning: numbering, full stops, references."""

    ordered = sorted(claims.claims, key=lambda item: item.number)
    mapping = {claim.number: index for index, claim in enumerate(ordered, start=1)}
    fixed: list[Claim] = []
    for index, claim in enumerate(ordered, start=1):
        text = _paper_voice(_fix_claim_text(claim.text))
        # 编号重排后，正文中的“权利要求N”同步改号（按出现顺序一次性替换）
        text = re.sub(r"权利要求(\d+)", lambda m: f"权利要求{mapping.get(int(m.group(1)), int(m.group(1)))}", text)
        refs, _ = parse_references(text)
        refs = [ref for ref in refs if ref < index]
        independent = claim.independent
        if refs:
            by_number = {item.number: item for item in fixed}
            ref_categories = {by_number[ref].category for ref in refs if ref in by_number}
            independent = claim.category not in ref_categories and bool(ref_categories)
        else:
            independent = True
        fixed.append(Claim(number=index, category=claim.category, independent=independent, refers_to=refs, text=text))
    return ClaimSet(claims=fixed)


def _paper_voice(text: str) -> str:
    for old, new in _PAPER_VOICE.items():
        text = text.replace(old, new)
    return text.replace("本发明本发明", "本发明")


def normalize_specification(spec: Specification) -> Specification:
    def clean(items: list[str]) -> list[str]:
        out = []
        for item in items:
            value = _paper_voice(item.strip())
            value = re.sub(r"^\s*\[\d{4}\]\s*", "", value)
            if value:
                out.append(value)
        return out

    return spec.model_copy(update={
        "technical_field": clean(spec.technical_field),
        "background": clean(spec.background),
        "technical_problem": clean(spec.technical_problem),
        "technical_solution": clean(spec.technical_solution),
        "beneficial_effects": clean(spec.beneficial_effects),
        "drawing_descriptions": clean(spec.drawing_descriptions),
        "embodiments": clean(spec.embodiments),
    })


def truncate_abstract(text: str, limit: int = ABSTRACT_LIMIT) -> str:
    """Last-resort shortening at a sentence boundary; used only after repair attempts."""

    compact = re.sub(r"\s+", "", text)
    if len(compact) <= limit:
        return compact
    cut = compact[:limit]
    boundary = max(cut.rfind("。"), cut.rfind("；"))
    if boundary >= limit // 2:
        return cut[: boundary + 1].rstrip("；") + ("" if cut[boundary] == "。" else "。")
    return cut.rstrip("，、；：") + "。"


def normalize_abstract(abstract: PatentAbstract) -> PatentAbstract:
    text = _paper_voice(re.sub(r"\s+", "", abstract.text))
    return abstract.model_copy(update={"text": text})
