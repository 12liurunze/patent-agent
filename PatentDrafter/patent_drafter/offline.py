from __future__ import annotations

import re

from .normalize import ABSTRACT_LIMIT, truncate_abstract
from .schemas import (
    Claim,
    ClaimSet,
    DraftInput,
    FigureSpec,
    PatentAbstract,
    ReferenceNumeral,
    Specification,
)

# 离线草稿：不调用模型，只把交底书字段按专利文件格式重新排列。
# 它保证结构完整、能通过格式检查，但文字质量只是结构验证级别，不能作为正式申请文件。

_STEP_PREFIX = re.compile(r"^\s*(?:步骤\s*)?S\d{3}\s*[：:，,、.]?\s*")
_LABEL_PREFIX = re.compile(r"^[^：:，。；]{1,16}[：:]")


def clean_step(text: str) -> str:
    return _STEP_PREFIX.sub("", text).strip().rstrip("。；;")


def clean_feature(text: str) -> str:
    value = _LABEL_PREFIX.sub("", text.strip(), count=1) if _LABEL_PREFIX.match(text.strip()) else text.strip()
    return value.strip().rstrip("。；;").replace("。", "；")


def _base(title: str) -> str:
    value = title.strip().removeprefix("一种")
    return re.sub(r"(?:方法|系统|装置|设备)$", "", value) or "数据处理"


def method_subject(title: str) -> str:
    return f"一种{_base(title)}方法"


def steps_of(draft_input: DraftInput) -> list[str]:
    raw = draft_input.method_steps or draft_input.disclosure.detailed_steps
    steps = [clean_step(item) for item in raw]
    steps = [item for item in steps if item]
    if not steps and draft_input.disclosure.overall_solution:
        steps = [clean_feature(draft_input.disclosure.overall_solution)]
    return steps


def offline_claims(draft_input: DraftInput, title: str) -> ClaimSet:
    subject = method_subject(title)
    steps = steps_of(draft_input)
    body = "；".join(f"步骤S{100 + index}，{step}" for index, step in enumerate(steps, start=1)) or "获取输入数据并输出处理结果"
    claims = [Claim(number=1, category="method", independent=True, text=f"{subject}，其特征在于，包括以下步骤：{body}。")]
    features = [clean_feature(item) for item in draft_input.disclosure.key_innovations]
    features = [item for item in features if len(item) >= 8][:4]
    for feature in features:
        claims.append(Claim(
            number=len(claims) + 1, category="method", independent=False, refers_to=[1],
            text=f"根据权利要求1所述的{subject.removeprefix('一种')}，其特征在于，{feature}。",
        ))
    last = len(claims)
    reference = "权利要求1" if last == 1 else f"权利要求1至{last}中任一项"
    claims.append(Claim(
        number=last + 1, category="system", independent=True, refers_to=[1],
        text=f"一种电子设备，其特征在于，包括存储器和处理器，所述存储器存储有计算机程序，所述处理器执行所述计算机程序时实现根据{reference}所述方法的步骤。",
    ))
    claims.append(Claim(
        number=last + 2, category="medium", independent=True, refers_to=[1],
        text=f"一种计算机可读存储介质，其特征在于，其上存储有计算机程序，所述计算机程序被处理器执行时实现根据{reference}所述方法的步骤。",
    ))
    return ClaimSet(claims=claims)


def drawing_sentence(figure: FigureSpec) -> str:
    title = figure.title.strip().rstrip("。") or ("方法流程图" if figure.kind == "flowchart" else "系统结构示意图")
    if title.startswith("本发明"):
        return f"图{figure.figure_no}为{title}。"
    return f"图{figure.figure_no}为本发明实施例提供的{title}。"


def reference_numerals(figures: list[FigureSpec]) -> list[ReferenceNumeral]:
    numerals: dict[str, str] = {}
    for figure in figures:
        for node in figure.nodes:
            label = str(node.get("label", ""))
            match = re.match(r"^(\d{2,4})\s+(\S.*)$", label)
            if match:
                numerals.setdefault(match.group(1), match.group(2).strip())
    return [ReferenceNumeral(numeral=key, name=value) for key, value in numerals.items()]


def offline_specification(draft_input: DraftInput, title: str, claims: ClaimSet) -> Specification:
    d = draft_input.disclosure
    figures = draft_input.figures
    steps = steps_of(draft_input)
    claim_one = claims.claims[0].text if claims.claims else ""
    solution = [f"为解决上述技术问题，本发明提供{claim_one.rstrip('。')}。"] if claim_one else []
    if d.overall_solution:
        solution.append(d.overall_solution.replace("。", "；").rstrip("；") + "。")

    embodiments = ["下面结合附图和具体实施例对本发明作进一步详细说明。"]
    embodiments.extend(item if item.startswith("实施例") else f"实施例{index}：{item}" for index, item in enumerate(d.embodiments, start=1))
    for figure in figures:
        embodiments.append(f"如图{figure.figure_no}所示，{figure.title.rstrip('。') or '该附图'}示出了本发明的相应技术方案。")
    for index, step in enumerate(steps, start=1):
        embodiments.append(f"步骤S{100 + index}：{step}。")
    for item in [*d.system_implementation, *d.data_and_interfaces, *d.alternatives]:
        embodiments.append(item.rstrip("。") + "。")
    # 装置和存储介质权利要求同样需要说明书支持
    carrier = (
        "本发明实施例还提供一种电子设备，包括存储器和处理器，所述存储器存储有计算机程序，"
        "所述处理器执行所述计算机程序时实现上述方法的步骤；"
        "本发明实施例还提供一种计算机可读存储介质，其上存储有计算机程序，所述计算机程序被处理器执行时实现上述方法的步骤。"
    )
    embodiments.append(carrier)
    solution.append(carrier)
    embodiments.append(
        "以上实施例仅用以说明本发明的技术方案而非对其限制，本领域的普通技术人员应当理解，"
        "可以对本发明的技术方案进行修改或者等同替换，而不脱离本发明技术方案的精神和范围。"
    )
    return Specification(
        technical_field=[d.technical_field] if d.technical_field else [],
        background=[*d.background, *d.prior_art_defects],
        technical_problem=list(d.technical_problem),
        technical_solution=solution,
        beneficial_effects=list(d.beneficial_effects),
        drawing_descriptions=[drawing_sentence(figure) for figure in figures],
        embodiments=embodiments,
        reference_numerals=reference_numerals(figures),
    )


def offline_abstract(draft_input: DraftInput, title: str, figures: list[FigureSpec]) -> PatentAbstract:
    steps = steps_of(draft_input)
    problem = (draft_input.disclosure.technical_problem or [""])[0].rstrip("。")
    parts = [f"本发明公开了{title.strip() or method_subject('')}"]
    if problem:
        parts.append(f"，旨在解决{problem}")
    parts.append("。该方法包括：" + "；".join(steps[:6]) + "。")
    effect = (draft_input.disclosure.beneficial_effects or [""])[0].rstrip("。")
    if effect:
        parts.append(f"本发明{effect}。")
    text = truncate_abstract("".join(parts), ABSTRACT_LIMIT)
    return PatentAbstract(text=text, figure_no=figures[0].figure_no if figures else None)
