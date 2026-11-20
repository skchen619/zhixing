"""PDF 按页取文本。

为什么不做 OCR：骨架期没有 OCR 依赖，扫描件（图片型 PDF）抽出来是空文本。
我们的选择是**明确判失败并转人工**，而不是「假装读到了」——体检数据一旦编错，
下游干预方案和引用链全部失真，这类错误成本远高于一次人工录入。
"""
from __future__ import annotations

import io
from dataclasses import dataclass

from pypdf import PdfReader

from app.core.errors import AppError, ErrorCode


@dataclass(slots=True)
class PageText:
    """一页的文本。page_no 从 1 开始，是「引用可溯源」的最小定位单位。"""

    page_no: int
    text: str


def extract_pages(data: bytes) -> list[PageText]:
    """把 PDF 拆成 [(页码, 文本)]。任何解析不了的情况都抛 PARSE_FAILED。"""
    if not data or not data.strip():
        raise AppError(ErrorCode.PARSE_FAILED, "上传文件为空，无法解析")

    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:  # pypdf 对坏文件抛的异常类型不统一，统一转业务错误
        raise AppError(ErrorCode.PARSE_FAILED, f"文件不是有效的 PDF（{type(exc).__name__}）") from exc

    if getattr(reader, "is_encrypted", False):
        # 空密码能解开就继续（很多机构导出的 PDF 只是「权限加密」，不设打开密码）
        try:
            if reader.decrypt("") == 0:
                raise AppError(ErrorCode.PARSE_FAILED, "PDF 已加密且无法用空密码打开，请上传解密版本")
        except AppError:
            raise
        except Exception as exc:  # pragma: no cover - 加密算法差异导致的异常
            raise AppError(ErrorCode.PARSE_FAILED, f"PDF 解密失败（{type(exc).__name__}）") from exc

    page_count = len(reader.pages)
    if page_count == 0:
        raise AppError(ErrorCode.PARSE_FAILED, "PDF 没有任何页面")

    pages: list[PageText] = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - 单页解析异常不该毁掉整份报告，记空文本由后续阶段兜底
            text = ""
        pages.append(PageText(page_no=index, text=text))

    # 全部页面都没有文本 → 扫描件或空文档，规则和模型都无从下手，直接转人工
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
