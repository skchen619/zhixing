"""PDF 按页取文本：**双引擎**（pypdf 优先，PyMuPDF 兜底）。

为什么这个顺序：
- pypdf 会保留表格的「行」结构（`1 空腹血糖 5.0 mmol/L 3.9-6.1`），我们的行式抽取正则吃的就是这个；
- PyMuPDF 读坏 xref / 对象流更宽容，但**会把表格拆成每个单元格一行**，
  必须靠 `rules._merge_cell_rows` 再拼回去（会丢空的「提示」列，所以拼回逻辑按变长块处理）。
所以：先 pypdf（结构优先），读不出文本再 PyMuPDF（容错优先）。两个都读不出 → 判失败转人工。

为什么不做 OCR：扫描件（图片型 PDF）抽出来是空文本。我们的选择是**明确判失败并转人工**，
而不是「假装读到了」——体检数据一旦编错，下游方案和引用链全部失真。
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from app.core.errors import AppError, ErrorCode


@dataclass(slots=True)
class PageText:
    """一页的文本。page_no 从 1 开始，是「引用可溯源」的最小定位单位。"""

    page_no: int
    text: str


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
    """pypdf 引擎（第二选择）。"""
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


def extract_pages(data: bytes) -> list[PageText]:
    """把 PDF 拆成 [(页码, 文本)]。任何解析不了的情况都抛 PARSE_FAILED。"""
    if not data or not data.strip():
        raise AppError(ErrorCode.PARSE_FAILED, "上传文件为空，无法解析")

    # 顺序很重要：pypdf 保留表格行结构，行式正则依赖它；PyMuPDF 只作容错兜底
    texts = _extract_with_pypdf(data)
    if not texts or not any(text.strip() for text in texts):
        texts = _extract_with_pymupdf(data)
    if not texts:
        raise AppError(ErrorCode.PARSE_FAILED, "文件不是有效的 PDF，或页面结构已损坏")

    pages = [PageText(page_no=index, text=text) for index, text in enumerate(texts, start=1)]
    if not any(page.text.strip() for page in pages):
        raise AppError(
            ErrorCode.PARSE_FAILED,
            "PDF 中未抽取到任何文本（可能是扫描件），请上传可复制文本的版本或转人工录入",
        )
    return pages


def pages_to_texts(pages: list[PageText]) -> list[str]:
    """只保留文本，保持与页码一一对应的顺序（page_no == index + 1）。"""
    return [page.text for page in pages]


__all__ = ["PageText", "extract_pages", "pages_to_texts"]
