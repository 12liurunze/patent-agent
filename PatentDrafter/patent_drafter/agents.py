from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from .gateway import Gateway
from .schemas import (
    ClaimSet,
    DraftInput,
    EvidenceItem,
    Finding,
    PatentAbstract,
    Specification,
)


class TitleFix(BaseModel):
    title: str


_COMMON = """硬性要求（适用于所有输出）：
1. 只使用输入中已有的技术事实。不得编造参数、步骤、部件、数据、实验结果或应用场景；输入没有的内容宁可不写。
2. 全文使用规范的中文专利文体：用“本发明”，不得出现“本文、我们、作者、论文”；不得使用“世界领先、最优、唯一、完全消除”等绝对化或宣传性用语。
3. 同一技术特征全程使用同一名称；先引入后用“所述”。
4. 数学符号和公式用清晰的文字或通用符号书写，不使用 LaTeX 命令。
"""

CLAIMS_PROMPT = f"""你是中国发明专利的权利要求书撰写 Agent。依据技术交底书撰写权利要求书。
{_COMMON}
权利要求书的要求（专利法第26条第4款，实施细则第19—23条）：
- 以说明书为依据，清楚、简要地限定保护范围；每个技术特征都必须能在输入的交底书和证据中找到对应描述。
- 结构：权利要求1是方法独立权利要求；其后是若干从属权利要求；再写一项装置/系统或电子设备独立权利要求，最后写一项计算机可读存储介质独立权利要求。装置和介质权利要求写成：“……，包括存储器和处理器，所述存储器存储有计算机程序，所述处理器执行所述计算机程序时实现根据权利要求1至N中任一项所述方法的步骤。”（N为方法权利要求的最后编号）。
- 独立权利要求写成“前序部分，其特征在于，包括以下步骤：步骤S101，……；步骤S102，……。”只写解决技术问题所必需的技术特征；优选和具体的实现放进从属权利要求。
- 从属权利要求共 4 至 10 项，格式“根据权利要求N所述的……，其特征在于，……。”，只引用在前的权利要求；多项引用的权利要求（如“权利要求1至3中任一项”）不得被另一项多项引用的权利要求再引用。
- 每项权利要求只在末尾使用一个句号，内部分句用逗号、分号、冒号；不加编号前缀（编号由 number 字段给出）。
- 不得写“如说明书所述”“如图所示”“参见图”；避免“约、大约、左右、可能、例如、优选、最好、等、之类”等不确定用语，需要范围时给出具体数值或枚举。
- category 取值：method、system、medium。independent 表示是否独立权利要求；refers_to 填其引用的在先权利要求编号。
- 若输入含 previous_output_error，请据此修正结构。"""

SPEC_PROMPT = f"""你是中国发明专利说明书撰写 Agent。依据技术交底书、已确定的权利要求书和证据，撰写说明书。
{_COMMON}
说明书的要求（专利法第26条第3款，实施细则第17条）：
- technical_field：一段话写明本发明所属的技术领域。
- background：客观写明背景技术及其存在的缺陷，使本领域技术人员不需另查文献即可理解。
- technical_problem：本发明要解决的技术问题，须由背景缺陷导出。
- technical_solution：技术方案，内容应与独立权利要求1一致并可更详细展开，每项权利要求的技术特征都要在这里或具体实施方式中有对应描述。
- beneficial_effects：有益效果，与技术特征一一对应，只写输入已披露的效果并保留其适用条件。
- drawing_descriptions：每幅附图一句，格式“图N为本发明实施例提供的……的流程图/结构示意图。”；附图列表见输入 figures，编号必须一致，不得多写也不得漏写。
- embodiments：具体实施方式，至少 6 段。开头一段“下面结合附图和具体实施例对本发明作进一步详细说明”；随后按步骤逐段详述输入、处理、参数、输出，并引用附图（“如图1所示”）；每幅附图至少被引用一次；使用附图标记（如步骤 S101、模块 110）与附图一致；末尾一段写“以上实施例仅用以说明本发明的技术方案而非对其限制……”。
- 权利要求书中的装置/电子设备和计算机可读存储介质权利要求，必须在 technical_solution 和 embodiments 中各有一段对应描述（存储器、处理器、计算机程序及其执行方法步骤的关系）。
- reference_numerals：列出附图中的附图标记及名称（如 110 → 数据获取模块），必须与 figures 中节点标号一致，并在 embodiments 中出现。
- 每个数组元素是一个自然段，不要写“[0001]”之类的段落编号。
- 若输入含 previous_output_error，请据此修正结构。"""

ABSTRACT_PROMPT = f"""你是中国发明专利说明书摘要撰写 Agent。依据权利要求书和说明书撰写摘要。
{_COMMON}
摘要的要求（实施细则第23条）：
- 全文不超过 300 个字（含标点），建议 200—280 字；一段话。
- 写明发明名称所属的技术领域、要解决的技术问题、技术方案的要点以及主要用途，以“本发明公开了一种……”开头。
- 不写“如图所示”，不写评价性或宣传性用语，不写论文口吻。
- figure_no 填最能说明本发明技术方案的一幅附图的编号（见输入 figures）；没有附图时为 null。
- 若输入含 previous_output_error，请据此修正结构。"""

REPAIR_PROMPT = f"""你是中国发明专利申请文件的修订 Agent。下面给出一部分申请文件（current）和程序化检查发现的问题（findings）。
{_COMMON}
修订规则：
- 只修复 findings 指出的问题，其余内容尽量保持原样，不要借机重写。
- 修复支持性问题（缺少对应描述）时：只能依据 disclosure 和 evidence 中已有的事实补写；找不到依据的权利要求特征应删除，而不是编造说明书内容。
- 保持与 context 中其他部分（权利要求书、说明书、附图列表）一致；不要改变附图编号。
- 输出与 current 相同结构的完整内容。"""

TITLE_PROMPT = f"""你是中国发明专利名称撰写 Agent。把发明名称改写为不超过 25 个汉字、体现主题类型（方法/系统/装置等）和核心技术手段的名称。
{_COMMON}只输出 title。"""


def select_evidence(draft_input: DraftInput, budget: int) -> list[dict[str, str]]:
    """Mapped evidence first, then one item per section, then the rest, within a character budget."""

    by_id = {item.evidence_id: item for item in draft_input.evidence}
    ordered: list[EvidenceItem] = []
    seen: set[str] = set()

    def add(item: EvidenceItem | None) -> None:
        if item is not None and item.evidence_id not in seen:
            ordered.append(item)
            seen.add(item.evidence_id)

    for ids in draft_input.evidence_mapping.values():
        for evidence_id in ids:
            add(by_id.get(evidence_id))
    sections: set[str] = set()
    for item in draft_input.evidence:
        if item.section not in sections:
            sections.add(item.section)
            add(item)
    for item in draft_input.evidence:
        add(item)
    packet: list[dict[str, str]] = []
    used = 0
    for item in ordered:
        text = item.text[:600]
        if used + len(text) > budget:
            continue
        packet.append({"evidence_id": item.evidence_id, "section": item.section, "text": text})
        used += len(text)
    return packet


def _core(draft_input: DraftInput, budget: int, title: str) -> dict[str, Any]:
    return {
        "title": title,
        "disclosure": draft_input.disclosure.model_dump(mode="json", exclude={"inventor_confirmation_items", "experimental_evidence"}),
        "experimental_evidence": draft_input.disclosure.experimental_evidence,
        "method_steps": draft_input.method_steps,
        "components": draft_input.components,
        "features": draft_input.features,
        "figures": [
            {"figure_no": f.figure_no, "title": f.title, "kind": f.kind, "nodes": [n.get("label", "") for n in f.nodes]}
            for f in draft_input.figures
        ],
        "evidence": select_evidence(draft_input, budget),
    }


class DraftAgents:
    def __init__(self, gateway: Gateway, evidence_budget: int = 60_000):
        self.gateway = gateway
        self.budget = evidence_budget

    async def claims(self, draft_input: DraftInput, title: str) -> ClaimSet:
        return await self.gateway.structured(
            output_type=ClaimSet, system_prompt=CLAIMS_PROMPT, payload=_core(draft_input, self.budget // 2, title)
        )

    async def specification(self, draft_input: DraftInput, title: str, claims: ClaimSet) -> Specification:
        payload = _core(draft_input, self.budget, title)
        payload["claims"] = [c.model_dump(mode="json") for c in claims.claims]
        return await self.gateway.structured(output_type=Specification, system_prompt=SPEC_PROMPT, payload=payload)

    async def abstract(self, draft_input: DraftInput, title: str, claims: ClaimSet, spec: Specification) -> PatentAbstract:
        payload: dict[str, Any] = {
            "title": title,
            "claims": [c.model_dump(mode="json") for c in claims.claims],
            "specification": spec.model_dump(mode="json"),
            "figures": [{"figure_no": f.figure_no, "title": f.title} for f in draft_input.figures],
        }
        return await self.gateway.structured(output_type=PatentAbstract, system_prompt=ABSTRACT_PROMPT, payload=payload)

    async def repair(
        self,
        part: str,
        current: BaseModel,
        findings: list[Finding],
        draft_input: DraftInput,
        title: str,
        context: dict[str, Any],
    ) -> BaseModel:
        payload = _core(draft_input, self.budget // 2, title)
        payload.update({
            "part": part,
            "current": current.model_dump(mode="json"),
            "findings": [f.model_dump(mode="json") for f in findings],
            "context": context,
        })
        return await self.gateway.structured(output_type=type(current), system_prompt=REPAIR_PROMPT, payload=payload)

    async def title(self, draft_input: DraftInput, current: str) -> str:
        result = await self.gateway.structured(
            output_type=TitleFix, system_prompt=TITLE_PROMPT,
            payload={"current_title": current, "overall_solution": draft_input.disclosure.overall_solution,
                     "technical_field": draft_input.disclosure.technical_field},
        )
        return result.title.strip()
