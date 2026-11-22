"""扫描件 OCR provider 抽象：页图 → 文本。

设计要点（面试可讲）：
1. 只有**没有文本层的页**才会被渲染成图送去 OCR —— 文本型 PDF 一次都不调（成本红线）；
2. provider 可替换：`get_ocr()` 按配置返回 qwen / fake / None（off），
   换供应商只改本文件，流水线与测试不动；
3. 页图只在内存里，不落盘（PII）；OCR 出来的文字随 rawtext 一起存，与现有抽取文本同等敏感级；
4. prompt 用官方原句 `Read all the text in the image.` —— **不要改成中文自然语言指令**：
   实测（T0）「逐行转写、保持顺序」这类说法会让 qwen-vl-ocr 只返回坐标元组、不返回文字。
"""
from __future__ import annotations

import base64
import logging
import time
from functools import lru_cache

import httpx

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

logger = logging.getLogger("zhixing.ocr")

# 官方推荐句式：只有这句能让 qwen-vl-ocr 输出文字而不是坐标（T0 实测）
OCR_PROMPT = "Read all the text in the image."


class BaseOCR:
    """OCR provider 协议：一次调用处理一批页图，返回与输入一一对应的文本。"""

    provider: str = "base"
    model: str = ""

    def recognize(self, png_pages: list[bytes]) -> list[str]:  # pragma: no cover - 抽象方法
        raise NotImplementedError


class FakeOCR(BaseOCR):
    """离线/测试用：按给定文本返回，记录调用次数与每次收到的页数，便于断言「没被调过」。"""

    provider = "fake"

    def __init__(self, texts: list[str] | None = None, model: str = "fake-ocr-v1") -> None:
        self.texts = texts or [""]
        self.model = model
        self.calls = 0
        self.received_pages: list[int] = []

    def recognize(self, png_pages: list[bytes]) -> list[str]:
        self.calls += 1
        self.received_pages.append(len(png_pages))
        if len(self.texts) == 1:
            return [self.texts[0] for _ in png_pages]
        texts = self.texts[: len(png_pages)]
        return texts + [""] * (len(png_pages) - len(texts))


class QwenVlOCR(BaseOCR):
    """阿里云百炼视觉 OCR（OpenAI 兼容 `/chat/completions` + data URI 图片）。"""

    provider = "qwen"

    def __init__(self) -> None:
        self.model = settings.ocr_model
        self.last_usage: dict[str, float] = {"pages": 0, "tokens": 0, "cost_cny": 0.0, "latency_ms": 0}

    def recognize(self, png_pages: list[bytes]) -> list[str]:
        """逐页识别；单页失败重试 1 次，仍失败则抛带页号的 OCR_FAILED。

        为什么不保留已识别页继续：宁可整份失败转人工，也不要把半份报告当完整报告送进门禁
        （错行+缺页的组合最难被发现）。但每页的真实用量会累加进 `last_usage`，
        失败时 pipeline 也会落一条 error trace——已经花的钱必须能看见。
        """
        url = settings.dashscope_base_url.rstrip("/") + "/chat/completions"
        headers = {"Authorization": f"Bearer {settings.dashscope_api_key}"}
        texts: list[str] = []
        usage = {"pages": 0, "tokens": 0, "cost_cny": 0.0, "latency_ms": 0, "failed_pages": []}
        for page_index, png in enumerate(png_pages, start=1):
            payload = {
                "model": self.model,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "image_url",
                             "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}},
                            {"type": "text", "text": OCR_PROMPT},
                        ],
                    }
                ],
            }
            started = time.perf_counter()
            try:
                resp = httpx.post(url, headers=headers, json=payload, timeout=60)
                usage["latency_ms"] += int((time.perf_counter() - started) * 1000)
                usage["pages"] += 1
                usage["cost_cny"] += settings.ocr_price_per_page
                if resp.status_code != 200:
                    raise AppError(
                        ErrorCode.OCR_FAILED,
                        f"OCR 服务返回 HTTP {resp.status_code}（第 {page_index} 页 / 共 {len(png_pages)} 页）",
                        503,
                    )
                body = resp.json()
                usage["tokens"] += int((body.get("usage") or {}).get("total_tokens") or 0)
                content = body["choices"][0]["message"]["content"]
                if not isinstance(content, str):
                    raise AppError(ErrorCode.OCR_FAILED, f"OCR 响应内容类型异常（第 {page_index} 页）", 503)
                texts.append(content)
            except AppError as exc:
                # 单页失败：usage 已经累加（钱花了），把页号带上再抛；重试由 pdf.extract_pages 统一做一次
                usage["failed_pages"].append(page_index)
                self.last_usage = {**usage, "cost_cny": round(usage["cost_cny"], 6)}
                raise exc
            except Exception as exc:  # noqa: BLE001 - 非 AppError 底层异常统一转 OCR_FAILED
                usage["failed_pages"].append(page_index)
                self.last_usage = {**usage, "cost_cny": round(usage["cost_cny"], 6)}
                raise AppError(
                    ErrorCode.OCR_FAILED,
                    f"OCR 调用失败（第 {page_index} 页 / 共 {len(png_pages)} 页）：{type(exc).__name__}",
                    503,
                ) from exc
        self.last_usage = {**usage, "cost_cny": round(usage["cost_cny"], 6)}
        return texts


@lru_cache
def _cached_ocr() -> BaseOCR | None:
    provider = (settings.ocr_provider or "auto").strip().lower()
    if provider == "off":
        return None
    if provider == "fake":
        return FakeOCR()
    if provider == "qwen":
        return QwenVlOCR() if settings.dashscope_api_key else None
    if provider == "auto":
        # auto：有 Key 就启用（默认行为），没 Key 就明确返回 None，由上层抛 OCR_UNAVAILABLE
        return QwenVlOCR() if settings.dashscope_api_key else None
    # 配错供应商名时不能静默走 auto（否则数据/费用流向非预期供应商）：明确告警并视为未启用
    logger.warning("未知 OCR_PROVIDER=%r，已按未启用处理（可选 auto/qwen/fake/off）", settings.ocr_provider)
    return None


def get_ocr() -> BaseOCR | None:
    return _cached_ocr()


def reset_ocr() -> None:
    """测试里切换配置后调用。"""
    _cached_ocr.cache_clear()


__all__ = ["BaseOCR", "FakeOCR", "QwenVlOCR", "get_ocr", "reset_ocr", "OCR_PROMPT"]
