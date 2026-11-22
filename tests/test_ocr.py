"""OCR 接入测试（T1 起）：扫描件走 OCR 回退、文本 PDF 不触发 OCR。

为什么扫描件 fixture 用 Pillow 而不是 fpdf2：
fpdf2 生成的是**带文本层**的 PDF，pypdf 能读出字，测不出扫描件场景；
Pillow `Image.save(format="PDF")` 产出的是纯图片流（页面里没有文本对象），
和机构扫描件的结构一致。
"""
from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw, ImageFont

from app.modules.intake.pdf import extract_pages

FONT_PATH = "C:/Windows/Fonts/msyh.ttc"
REPORT_TEXT = """康衡合成测试体检中心 健康体检报告
姓名：林知远    性别：男    年龄：36 岁
体检日期：2026-09-01    报告编号：SYN-EXAM-20260901-001
08 空腹血糖(FBG) 7.32 mmol/L 3.9-6.1 偏高
甘油三酯(TG) 2.15 mmol/L 0.00-1.70 ↑
总胆固醇(TC) 5.60 mmol/L 0.00-5.20 偏高
BMI 27.7 18.5-23.9
丙氨酸氨基转移酶(ALT) 41 U/L 9-50
血尿酸(UA) 460 μmol/L 208-428 偏高
"""


def image_only_pdf(text: str) -> bytes:
    """把文字画成图片再存成 PDF：没有文本层，等价于扫描件。"""
    lines = [line for line in text.strip().splitlines() if line.strip()]
    height = 80 + 40 * len(lines)
    image = Image.new("RGB", (1240, height), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(FONT_PATH, 28)
    for index, line in enumerate(lines):
        draw.text((24, 20 + index * 40), line, font=font, fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PDF", resolution=150.0)
    return buffer.getvalue()


class _StubOCR:
    """测试桩：记录调用次数与收到的页数（不关心图内容，内容由 FakeOCR 后续任务覆盖）。"""

    provider = "stub"
    model = "stub-ocr"

    def __init__(self, texts: list[str] | None = None) -> None:
        self.texts = texts or [REPORT_TEXT]
        self.calls = 0
        self.received: list[int] = []

    def recognize(self, png_pages: list[bytes]) -> list[str]:
        self.calls += 1
        self.received.append(len(png_pages))
        if len(self.texts) == 1:
            return [self.texts[0] for _ in png_pages]
        return self.texts[: len(png_pages)]


def text_pdf(text: str = REPORT_TEXT) -> bytes:
    """可复制文本 PDF（fpdf2）：用来证明「有文本层时一次 OCR 都不调」。"""
    from fpdf import FPDF

    pdf = FPDF(unit="mm", format="A4")
    pdf.add_page()
    pdf.add_font("simhei", "", FONT_PATH)
    for index, line in enumerate(text.strip().splitlines()):
        pdf.set_font("simhei", size=14 if index == 0 else 10)
        pdf.cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


# --------------------------------------------------------------------------- #
# T1：扫描件回退到 OCR
# --------------------------------------------------------------------------- #
def test_scanned_pdf_falls_back_to_ocr():
    stub = _StubOCR()
    pages = extract_pages(image_only_pdf(REPORT_TEXT), ocr=stub)

    assert pages, "扫描件必须产出一页以上的文本"
    assert all(page.source == "ocr" for page in pages), "没有文本层的页，来源必须标成 ocr"
    assert "空腹血糖" in pages[0].text
    assert stub.calls == 1, "一次解析只应调用一次 OCR（按页批量送）"


def test_text_pdf_does_not_call_ocr():
    stub = _StubOCR()
    pages = extract_pages(text_pdf(), ocr=stub)

    assert stub.calls == 0, "有文本层时禁止调用 OCR（成本与稳定性红线）"
    assert all(page.source == "text" for page in pages)
    assert "空腹血糖" in pages[0].text
