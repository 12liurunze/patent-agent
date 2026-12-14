from __future__ import annotations

from .schemas import ClaimSet, DraftInput, PatentAbstract

PENDING = "【待填写】"


def build_request_form(draft_input: DraftInput, title: str, claims: ClaimSet, abstract: PatentAbstract) -> dict[str, str]:
    """Fields of the 发明专利请求书 that can be derived; personal and legal ones stay blank.

    The tool never invents applicants, inventors or addresses. Paper authors are not
    automatically inventors: inventorship follows creative contribution to the claims.
    """

    figures = draft_input.figures
    drawing_note = f"说明书附图 {len(figures)} 幅" if figures else "无说明书附图"
    abstract_figure = f"摘要附图：图{abstract.figure_no}" if abstract.figure_no else "摘要附图：无"
    return {
        "发明名称": title,
        "申请类型": "发明专利",
        "申请人": f"{PENDING}（姓名或名称、证件号码、国籍、地址、邮政编码）",
        "发明人": f"{PENDING}（姓名、国籍；论文作者不等于发明人，应按对权利要求技术方案的创造性贡献确认）",
        "联系人": f"{PENDING}（姓名、地址、邮编、电话、电子邮箱）",
        "专利代理机构及代理人": f"{PENDING}（如自行申请可不填）",
        "申请文件清单": f"说明书；{drawing_note}；权利要求书（共 {len(claims.claims)} 项）；说明书摘要；{abstract_figure}",
        "不丧失新颖性宽限期声明": (
            "【待确认】论文、预印本、开源代码或演示等如已公开，请先由专利代理师核实是否属于专利法第24条规定的情形；"
            "公开后再申请通常会影响新颖性，本工具不对此作结论。"
        ),
        "优先权声明": "【待确认】是否已就同一发明在其他国家或本国提出在先申请",
        "序列表与生物材料保藏": "不涉及",
        "论文来源": draft_input.source_name or draft_input.source_title or "未记录",
    }
