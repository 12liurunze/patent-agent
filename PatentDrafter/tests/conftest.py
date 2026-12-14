from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from patent_drafter.schemas import Disclosure, DraftInput, EvidenceItem, FigureSpec


@pytest.fixture
def draft_input(tmp_path: Path) -> DraftInput:
    images = []
    for number in (1, 2):
        path = tmp_path / f"fig{number}.png"
        Image.new("L", (800, 600), "white").save(path)
        images.append(str(path))
    disclosure = Disclosure(
        invention_title="一种设备异常检测方法",
        technical_field="本发明涉及设备状态监测和机器学习技术领域。",
        background=["现有设备异常检测对复杂时序模式的识别能力有限，复杂工况下误报率较高。"],
        prior_art_defects=["现有方法没有对不同传感器通道的量纲进行统一处理。"],
        technical_problem=["提高设备异常识别准确率并降低误报率。"],
        overall_solution="对传感器时序数据划分窗口并归一化，通过卷积层提取特征，由分类层输出异常类别。",
        detailed_steps=[
            "S101：获取传感器时序数据并按固定窗口划分。",
            "S102：对每个窗口按通道进行 z-score 归一化。",
            "S103：通过卷积层提取窗口特征。",
            "S104：通过分类层输出异常类别并发送至设备控制系统。",
        ],
        key_innovations=[
            "归一化：按通道的 z-score 归一化去除传感器量纲差异",
            "输出：将异常类别发送至设备控制系统以生成异常状态提示",
        ],
        beneficial_effects=["在论文披露的数据集上提高了异常识别准确率并降低了误报率。"],
        embodiments=["获取设备传感器时序数据，归一化后输入卷积层提取特征，由分类层输出异常类别，训练采用交叉熵损失。"],
    )
    return DraftInput(
        disclosure=disclosure,
        method_steps=disclosure.detailed_steps,
        figures=[
            FigureSpec(figure_no=1, title="本发明方法的总体流程图", kind="flowchart", image_path=images[0],
                       nodes=[{"node_id": "a", "label": "S101 获取数据"}]),
            FigureSpec(figure_no=2, title="本发明系统的结构示意图", kind="system", image_path=images[1],
                       nodes=[{"node_id": "b", "label": "110 数据获取模块"}, {"node_id": "c", "label": "120 特征提取模块"}]),
        ],
        evidence=[EvidenceItem(evidence_id="E0001", section="Method", text="输入传感器时序数据并归一化，卷积层提取特征，分类层输出异常类别。")],
        evidence_mapping={"归一化": ["E0001"]},
        source_name="paper.tex",
    )
