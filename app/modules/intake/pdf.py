"""PDF 按页取文本：**双引擎**（pypdf 优先，PyMuPDF 兜底）+ 扫描件 OCR 回退。

为什么引擎顺序是这样：
- pypdf 会保留表格的「行」结构（`1 空腹血糖 5.0 mmol/L 3.9-6.1`），行式抽取正则吃的就是这个；
- PyMuPDF 读坏 xref / 对象流更宽容，但**会把表格拆成每个单元格一行**，
  必须靠 `rules._merge_cell_rows` 再拼回去（会丢空的「提示」列，所以拼回逻辑按变长块处理）。
所以：先 pypdf（结构优先），读不出文本再 PyMuPDF（容错优先）。

扫描件（图片型 PDF）：两引擎都读不出文字。以前直接判 `PARSE_FAILED` 转人工；
现在改为**只把没有文本层的页**渲染成图送 OCR（provider 见 `ocr.py`），
文本型 PDF 一次都不调（成本红线）。页图只在内存里，不落盘（PII）。

`PageText.source` 记录这页文本是 `text`（PDF 文本层）还是 `ocr`（机器识别），
下游页面可以据此标记「OCR 识别，请重点核对」。
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.modules.intake.ocr import BaseOCR


@dataclass(slots=True)
class PageText:
    """一页的文本。page_no 从 1 开始，是「引用可溯源」的最小定位单位。"""

    page_no: int
    text: str
    source: str = "text"  # text = PDF 文本层；ocr = 扫描件识别


def _extract_with_pymupdf(data: bytes) -> list[str] | None:
    """MuPDF 引擎。返回 None 表示「这个引擎读不了」，由上层换 pypdf 再试。"""
    try:
        import pymupdf  # 延迟导入：没装也不影响其它功能，只是少一层兜底
    except ImportError:  # pragma: no cover - 依赖缺失路径
        return None
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass and not doc.authenticate(""):
                raise AppError(ErrorCode.PARSE_FAILED, "PDF 已加密且无法用空密码打开，请上传解密版本")
            if doc.page_count == 0:
                raise AppError(ErrorCode.PARSE_FAILED, "PDF 没有任何页面")
            return [page.get_text("text") or "" for page in doc]
    except AppError:
        raise
    except Exception:  # noqa: BLE001 - 引擎解析失败统一降级到下一个引擎
        return None


def _extract_with_pypdf(data: bytes) -> list[str] | None:
    """pypdf 引擎（第一选择）。"""
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception:  # noqa: BLE001 - 坏文件异常类型不统一
        return None
    if getattr(reader, "is_encrypted", False):
        try:
            if reader.decrypt("") == 0:
                raise AppError(ErrorCode.PARSE_FAILED, "PDF 已加密且无法用空密码打开，请上传解密版本")
        except AppError:
            raise
        except Exception:  # pragma: no cover - 加密算法差异
            return None
    texts: list[str] = []
    for page in reader.pages:
        try:
            texts.append(page.extract_text() or "")
        except Exception:  # noqa: BLE001 - 单页异常不该毁掉整份报告
            texts.append("")
    return texts or None


def extract_text_pages(data: bytes) -> list[PageText]:
    """只走文本层引擎，不做 OCR。全部没有文本时也正常返回（text 为空串），不抛错。

    单独抽出来是给流水线的 `parse_pdf` 阶段用的：那一步只负责「解 PDF 结构」，
    是否需要 OCR 由 `ocr` 阶段决定（这样失败能定位到「PDF 坏了」还是「OCR 挂了」）。
    """
    if not data or not data.strip():
        raise AppError(ErrorCode.PARSE_FAILED, "上传文件为空，无法解析")

    # 顺序很重要：pypdf 保留表格行结构，行式正则依赖它；PyMuPDF 只作容错兜底
    texts = _extract_with_pypdf(data)
    if not texts or not any(text.strip() for text in texts):
        texts = _extract_with_pymupdf(data)
    if not texts:
        raise AppError(ErrorCode.PARSE_FAILED, "文件不是有效的 PDF，或页面结构已损坏")
    return [PageText(page_no=index, text=text) for index, text in enumerate(texts, start=1)]


def render_page_images(data: bytes, page_nos: list[int], dpi: int | None = None) -> list[bytes]:
    """把指定页（1-based）渲染成 PNG bytes，只给 OCR 用，不落盘。"""
    try:
        import pymupdf
    except ImportError as exc:  # pragma: no cover - 依赖缺失路径
        raise AppError(ErrorCode.OCR_UNAVAILABLE, "缺少 PyMuPDF，无法渲染扫描件页图；请重装依赖") from exc
    try:
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            images: list[bytes] = []
            base_dpi = dpi or settings.ocr_dpi
            for page_no in page_nos:
                if page_no < 1 or page_no > doc.page_count:
                    raise AppError(ErrorCode.OCR_FAILED, f"要识别的页码越界：{page_no}")
                page = doc[page_no - 1]
                # 像素上限：超大页（如 4000x4000pt）按 150dpi 渲染会产出约 2 亿像素、200MB+ 的位图，
                # 一张就能把进程内存打爆。超过上限时自适应降 DPI（保内容、限内存）。
                scale = base_dpi / 72.0
                estimated = (page.rect.width * scale) * (page.rect.height * scale)
                if estimated > settings.ocr_max_pixels:
                    scale *= (settings.ocr_max_pixels / estimated) ** 0.5
                pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale))
                images.append(pixmap.tobytes("png"))
            return images
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001 - 渲染失败统一转业务错误
        raise AppError(ErrorCode.OCR_FAILED, f"扫描件页图渲染失败：{type(exc).__name__}") from exc


def extract_pages(data: bytes, *, ocr: BaseOCR | None = None) -> list[PageText]:
    """把 PDF 拆成 [(页码, 文本, 来源)]。

    - 有文本层：原逻辑，返回 source="text"；
    - 存在没有文本层的页：
        * `ocr is None`（未配置/被关闭）→ 抛 OCR_UNAVAILABLE，明确告诉用户「是扫描件、需要 OCR」；
        * 页数超过 `ocr_max_pages` → 抛 OCR_PAGE_LIMIT（防止一次扫 80 页把成本/延迟打爆）；
        * 否则只渲染这些空白页送 OCR，合并回文本，source="ocr"；
    - OCR 后仍然一个字都没有 → OCR_EMPTY（绝不返回空档案）。
    """
    pages = extract_text_pages(data)
    blank_pages = [page for page in pages if not page.text.strip()]
    if not blank_pages:
        return pages

    if ocr is None:
        # OCR 关闭时只有「整份都没有文本层」才判失败；混合件保持改动前的行为——
        # 有文本页就照常抽取，空白页留空（否则一份带封面/签章图片页的文本报告会从成功变失败）。
        if any(page.text.strip() for page in pages):
            return pages
        raise AppError(
            ErrorCode.OCR_UNAVAILABLE,
            "这份 PDF 没有文本层（像是扫描件/拍照件），当前未启用 OCR；"
            "请配置 DASHSCOPE_API_KEY 启用扫描件识别，或上传可复制文本的版本 / 转人工录入",
            422,
        )
    # 上限按「待 OCR 的页数」算，而不是文件总页数：只识别 1 页附件的 25 页报告不该被整份拒收
    if len(blank_pages) > settings.ocr_max_pages:
        raise AppError(
            ErrorCode.OCR_PAGE_LIMIT,
            f"这份 PDF 有 {len(blank_pages)} 页需要 OCR，超过自动识别上限 "
            f"{settings.ocr_max_pages} 页；请拆分后再上传",
            422,
        )

    images = render_page_images(data, [page.page_no for page in blank_pages])
    # 一次重试放在这里（而不是 provider 内部）：
    # 1) 任何 provider 都自动获得「偶发网络抖动重试一次」的行为，换供应商不用重写；
    # 2) 只重试一次，避免 provider 自带重试时叠成 4 次调用。
    last_error: Exception | None = None
    texts: list[str] | None = None
    for _attempt in range(2):
        try:
            texts = ocr.recognize(images)
            break
        except AppError as exc:
            last_error = exc
        except Exception as exc:  # noqa: BLE001 - provider 底层异常统一转成 OCR_FAILED
            last_error = AppError(
                ErrorCode.OCR_FAILED,
                f"OCR 调用失败：{type(exc).__name__}（页图未落盘，可重试或转人工）",
                503,
            )
    if texts is None:
        raise last_error  # type: ignore[misc]
    if len(texts) != len(blank_pages):  # pragma: no cover - provider 约定不满足
        raise AppError(ErrorCode.OCR_FAILED, "OCR 返回的页数与送识别页数不一致")
    for page, text in zip(blank_pages, texts):
        page.text = text or ""
        page.source = "ocr"

    if not any(page.text.strip() for page in pages):
        raise AppError(
            ErrorCode.OCR_EMPTY,
            "OCR 没有识别出任何文字（图片可能过糊/倾斜/空白），请重拍或转人工录入",
            422,
        )
    return pages


def pages_to_texts(pages: list[PageText]) -> list[str]:
    """只保留文本，保持与页码一一对应的顺序（page_no == index + 1）。"""
    return [page.text for page in pages]


__all__ = ["PageText", "extract_pages", "extract_text_pages", "render_page_images", "pages_to_texts"]
