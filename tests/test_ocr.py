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
from sqlalchemy import select

from app.core.config import settings
from app.core.errors import ErrorCode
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


def report_png(text: str) -> bytes:
    """把报告文字画成一张图（供「纯图片 PDF」与「混合 PDF 的图片页」复用）。"""
    lines = [line for line in text.strip().splitlines() if line.strip()]
    height = 80 + 40 * len(lines)
    image = Image.new("RGB", (1240, height), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(FONT_PATH, 28)
    for index, line in enumerate(lines):
        draw.text((24, 20 + index * 40), line, font=font, fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def image_only_pdf(text: str) -> bytes:
    """把文字画成图片再存成 PDF：没有文本层，等价于扫描件。"""
    image = Image.open(io.BytesIO(report_png(text))).convert("RGB")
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


def mixed_pdf(text: str = REPORT_TEXT) -> bytes:
    """两页 PDF：第 1 页文本层、第 2 页纯图片（模拟「正文可复制 + 附表扫描件」的混合件）。"""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()  # 第 1 页：文本层
    # pymupdf 默认字体不含中文，这里用 ASCII 标记，断言时只认这个标记
    page.insert_text((50, 80), "EXAM REPORT PAGE 1 TEXT LAYER", fontsize=14)
    page = doc.new_page()  # 第 2 页：整页图片
    page.insert_image(page.rect, stream=report_png(text))
    data = doc.tobytes()
    doc.close()
    return data


class _FailingOCR:
    provider = "failing"
    model = "failing-ocr"

    def recognize(self, png_pages):
        from app.core.errors import AppError

        raise AppError(ErrorCode.OCR_FAILED, "模拟 OCR 服务不可用", 503)


# --------------------------------------------------------------------------- #
# T3：混合 PDF 只对空白页 OCR
# --------------------------------------------------------------------------- #
def test_mixed_pdf_only_ocrs_blank_pages():
    stub = _StubOCR()
    pages = extract_pages(mixed_pdf(), ocr=stub)

    assert len(pages) == 2
    assert pages[0].source == "text" and "PAGE 1 TEXT LAYER" in pages[0].text
    assert pages[1].source == "ocr"
    assert stub.received == [1], "只应把没有文本层的那 1 页送去 OCR"


# --------------------------------------------------------------------------- #
# T4：四个错误码分支
# --------------------------------------------------------------------------- #
def test_scanned_pdf_without_ocr_provider_reports_unavailable():
    with pytest.raises(Exception) as excinfo:
        extract_pages(image_only_pdf(REPORT_TEXT), ocr=None)
    assert getattr(excinfo.value, "code", None) == ErrorCode.OCR_UNAVAILABLE


def test_ocr_provider_failure_reports_ocr_failed():
    with pytest.raises(Exception) as excinfo:
        extract_pages(image_only_pdf(REPORT_TEXT), ocr=_FailingOCR())
    assert getattr(excinfo.value, "code", None) == ErrorCode.OCR_FAILED


def test_ocr_returns_nothing_reports_ocr_empty():
    stub = _StubOCR(texts=[""])
    with pytest.raises(Exception) as excinfo:
        extract_pages(image_only_pdf(REPORT_TEXT), ocr=stub)
    assert getattr(excinfo.value, "code", None) == ErrorCode.OCR_EMPTY


def test_scanned_pdf_over_page_limit_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "ocr_max_pages", 1)
    two_pages = image_only_pdf(REPORT_TEXT)
    import pymupdf

    doc = pymupdf.open(stream=two_pages, filetype="pdf")
    doc.new_page()
    two = doc.tobytes()
    doc.close()
    with pytest.raises(Exception) as excinfo:
        extract_pages(two, ocr=_StubOCR())
    assert getattr(excinfo.value, "code", None) == ErrorCode.OCR_PAGE_LIMIT

# --------------------------------------------------------------------------- #
# T5：流水线新增 ocr 阶段 + 每页 ai_trace
# --------------------------------------------------------------------------- #
def _upload(db, org_id: str, data: bytes):
    from app.modules.intake import service

    report, job, created = service.create_report(
        db, org_id=org_id, customer_id=None, filename="scan.pdf", data=data,
        report_date=__import__("datetime").date(2026, 9, 1),
    )
    db.commit()
    return report, job, created


def test_scanned_upload_runs_ocr_stage_and_traces(db, org_id, monkeypatch):
    from app.models.ops import AiTrace
    from app.modules.intake import pipeline
    from app.modules.intake.ocr import FakeOCR

    fake = FakeOCR([REPORT_TEXT])
    monkeypatch.setattr(pipeline, "get_ocr", lambda: fake)

    report, job, created = _upload(db, org_id, image_only_pdf(REPORT_TEXT))

    assert created is True
    stage_names = [stage.name for stage in sorted(job.stages, key=lambda s: s.seq)]
    assert "ocr" in stage_names, "扫描件必须有一个独立的 ocr 阶段（前端要能显示进度）"
    ocr_stage = next(stage for stage in job.stages if stage.name == "ocr")
    assert ocr_stage.checkpoint_json.get("ocr_pages") == 1
    assert report.status == "extracted"
    from app.modules.intake import service as intake_service

    detail = intake_service.get_report_detail(db, report.id)
    assert len(detail["current_revision"]["metrics"]) >= 5
    traces = db.scalars(select(AiTrace).where(AiTrace.task_type == "ocr_page", AiTrace.related_id == report.id)).all()
    assert len(traces) == 1, "每页 OCR 都要落一条 ai_trace"
    assert traces[0].cost_cny > 0
    assert fake.calls == 1


def test_text_upload_skips_ocr_stage_without_trace(db, org_id, monkeypatch):
    from app.models.ops import AiTrace
    from app.modules.intake import pipeline
    from app.modules.intake.ocr import FakeOCR

    fake = FakeOCR([REPORT_TEXT])
    monkeypatch.setattr(pipeline, "get_ocr", lambda: fake)

    report, job, _created = _upload(db, org_id, text_pdf())

    ocr_stage = next(stage for stage in job.stages if stage.name == "ocr")
    assert ocr_stage.checkpoint_json.get("skipped") is True
    assert fake.calls == 0, "文本型 PDF 不允许调用 OCR"
    assert db.scalars(select(AiTrace).where(AiTrace.task_type == "ocr_page", AiTrace.related_id == report.id)).all() == []
    from app.modules.intake import service as intake_service

    detail = intake_service.get_report_detail(db, report.id)
    assert len(detail["current_revision"]["metrics"]) >= 5