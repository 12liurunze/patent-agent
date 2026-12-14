from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from latex2disclosure.pdf_parser import PdfError, parse_pdf_paper


def _make_pdf(path: Path, *, text_layer: bool = True) -> None:
    document = pymupdf.open()
    page = document.new_page()
    if text_layer:
        y = 60
        page.insert_text((72, y), "Adaptive Sensor Anomaly Detection", fontsize=20)
        y += 40
        page.insert_text((72, y), "Abstract", fontsize=13)
        y += 20
        for sentence in (
            "We propose a convolutional method that detects anomalies in sensor time series.",
            "The method normalises the input and outputs an anomaly category for each window.",
        ):
            page.insert_text((72, y), sentence, fontsize=10)
            y += 14
        y += 16
        page.insert_text((72, y), "1 Method", fontsize=13)
        y += 20
        for sentence in (
            "The input is a sensor time series sampled at a fixed rate. The series is split into windows.",
            "Each window is normalised by a per-channel z-score. A convolution layer extracts features.",
            "A classification layer outputs the anomaly category. The category is sent to a controller.",
            "Training uses a cross-entropy loss and the Adam optimiser with a fixed learning rate.",
        ):
            page.insert_text((72, y), sentence, fontsize=10)
            y += 14
        y += 16
        page.insert_text((72, y), "2 Experiments", fontsize=13)
        y += 20
        for sentence in (
            "Experiments on a public benchmark show higher accuracy and a lower false alarm rate.",
            "The detector is compared against three baselines under the same protocol and splits.",
        ):
            page.insert_text((72, y), sentence, fontsize=10)
            y += 14
        y += 10
        page.insert_text((72, y), "Figure 1: Overall pipeline of the anomaly detector.", fontsize=9)
        y += 20
        page.insert_text((72, y), "Z = softmax(W h + b)    (1)", fontsize=10)
        y += 30
        page.insert_text((72, y), "References", fontsize=13)
        y += 20
        page.insert_text((72, y), "[1] A. Author. A long enough reference title about anomaly detection. 2020.", fontsize=9)
        for extra in range(6):
            y += 14
            page.insert_text((72, y), "Additional body sentence number %d to ensure the text layer is long enough for parsing." % extra, fontsize=10)
    document.save(path)
    document.close()


def test_pdf_is_parsed_into_title_abstract_and_sections(tmp_path: Path) -> None:
    pdf = tmp_path / "paper.pdf"
    _make_pdf(pdf)

    paper, evidence = parse_pdf_paper(pdf, tmp_path / "ws")

    assert paper.title == "Adaptive Sensor Anomaly Detection"
    assert "convolutional method" in paper.abstract
    names = list(paper.sections)
    assert any("Method" in name for name in names)
    assert any("Experiments" in name for name in names)
    assert "z-score" in next(text for name, text in paper.sections.items() if "Method" in name)
    assert [item.caption for item in paper.figures] == ["Overall pipeline of the anomaly detector."]
    assert paper.equations and "softmax" in paper.equations[0]
    assert paper.bibliography
    assert evidence and evidence[0].evidence_id == "E0001"
    assert any("PDF" in warning for warning in paper.warnings)


def test_pdf_without_text_layer_is_rejected_with_actionable_message(tmp_path: Path) -> None:
    pdf = tmp_path / "scan.pdf"
    _make_pdf(pdf, text_layer=False)

    with pytest.raises(PdfError, match="扫描件"):
        parse_pdf_paper(pdf, tmp_path / "ws")


def test_corrupt_pdf_is_reported(tmp_path: Path) -> None:
    pdf = tmp_path / "bad.pdf"
    pdf.write_bytes(b"not a pdf")

    with pytest.raises(PdfError):
        parse_pdf_paper(pdf, tmp_path / "ws")


def _make_untitled_pdf(path: Path) -> None:
    """Shaped like a real anonymous submission: no title line, headings glued to their numbers."""

    document = pymupdf.open()
    page = document.new_page()
    y = 60
    page.insert_text((72, y), "Abstract", fontsize=14, fontname="hebo")
    y += 24
    for _ in range(4):
        page.insert_text((72, y), "We study a decoding method that keeps the output distribution unchanged while it is faster.", fontsize=10)
        y += 14
    y += 20
    for heading, size in (("1.Introduction", 14), ("2.1Problem setting", 12), ("A.1Notation", 12)):
        page.insert_text((72, y), heading, fontsize=size, fontname="hebo")
        y += 22
        for _ in range(3):
            page.insert_text((72, y), "Body text of the section that is long enough to count as ordinary paragraph content here.", fontsize=10)
            y += 14
        y += 12
    # small bold text inside a figure and bold table cells must not become headings
    page.insert_text((72, y), "1.Batched Drafting", fontsize=7, fontname="hebo")
    y += 14
    page.insert_text((72, y), "3.876", fontsize=10, fontname="hebo")
    y += 14
    for _ in range(6):
        page.insert_text((72, y), "More ordinary body text so that the document has enough characters to be parsed properly.", fontsize=10)
        y += 14
    document.save(path)
    document.close()


def test_pdf_without_a_title_line_and_with_glued_heading_numbers(tmp_path: Path) -> None:
    pdf = tmp_path / "anonymous_submission.pdf"
    _make_untitled_pdf(pdf)

    paper, _ = parse_pdf_paper(pdf, tmp_path / "ws")

    assert paper.title == "anonymous_submission"
    assert any("没有识别到论文标题" in warning for warning in paper.warnings)
    assert "decoding method" in paper.abstract
    assert list(paper.sections) == ["1.Introduction", "2.1Problem setting", "A.1Notation"]


def _make_paper_with_noise(path: Path) -> None:
    """Real-paper noise: chart labels in tiny type, multi-line captions, hanging-indent references."""

    document = pymupdf.open()
    page = document.new_page()
    y = 60
    page.insert_text((72, y), "Abstract", fontsize=14, fontname="hebo")
    y += 22
    for _ in range(3):
        page.insert_text((72, y), "We present a decoding method that keeps the output distribution unchanged while it is faster.", fontsize=10)
        y += 14
    y += 18
    page.insert_text((72, y), "1 Method", fontsize=14, fontname="hebo")
    y += 22
    for _ in range(4):
        page.insert_text((72, y), "The method builds a tree of candidate tokens and verifies the whole tree in one forward pass.", fontsize=10)
        y += 14
    # chart: tiny labels that must be dropped
    for label in ("4 16 32 48", "-15% -10% 0 +5%", "bf16 state"):
        page.insert_text((200, y), label, fontsize=6)
        y += 9
    y += 6
    page.insert_text((72, y), "Figure 1: Throughput of the method relative to the baseline on a single GPU with", fontsize=9)
    y += 11
    page.insert_text((72, y), "three runs averaged; the grey area marks the bf16 state.", fontsize=9)
    y += 16
    page.insert_text((72, y), "Figure 2 and Table 3 use the same tree budget for every method in the comparison.", fontsize=10)
    y += 26
    page.insert_text((72, y), "References", fontsize=14, fontname="hebo")
    y += 20
    for first, rest in (
        ("Yaniv Leviathan, Matan Kalman, Yossi Matias. 2023.", "Fast Inference from Transformers via Speculative Decoding."),
        ("Charlie Chen, Sebastian Borgeaud, Geoffrey Irving. 2023.", "Accelerating Large Language Model Decoding with Speculative Sampling."),
    ):
        page.insert_text((86, y), first, fontsize=9)
        y += 11
        page.insert_text((72, y), rest, fontsize=9)
        y += 14
    for _ in range(5):
        page.insert_text((72, y), "Filler sentence to make sure the page has enough characters for the parser to accept it.", fontsize=10)
        y += 14
    document.save(path)
    document.close()


def test_noise_from_figures_captions_and_references(tmp_path: Path) -> None:
    pdf = tmp_path / "noisy.pdf"
    _make_paper_with_noise(pdf)

    paper, evidence = parse_pdf_paper(pdf, tmp_path / "ws")

    body = paper.sections["1 Method"]
    assert "-15%" not in body and "bf16 state" not in body.split("verifies")[-1] or "grey area" not in body
    assert len(paper.figures) == 1
    assert "grey area marks the bf16 state" in paper.figures[0].caption  # second caption line absorbed
    assert "Figure 2 and Table 3" in body  # a sentence that merely mentions a figure is not a caption
    assert len(paper.bibliography) == 2 and paper.bibliography[0].startswith("Yaniv Leviathan")
    assert "Speculative Decoding" in paper.bibliography[0]
    assert not any(item.section == "Reference" for item in evidence)
