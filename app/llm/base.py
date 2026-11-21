"""模型抽象层：一个统一入口，两种实现（fake 离线 / qwen 线上）。

刻意不做通用「多供应商框架」——骨架期只有两个实现，接口窄一点更好讲：
- chat(...)            纯文本
- chat_structured(...) 结构化输出（Pydantic 强约束 + 1 次重试 + 校验失败降级）
- embed(...)           向量化
每次调用都返回 token 与耗时，方便落 ai_trace 算成本。
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import TypeVar

from pydantic import BaseModel, ValidationError

TModel = TypeVar("TModel", bound=BaseModel)


@dataclass(slots=True)
class LLMResult:
    text: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cost_cny: float = 0.0
    latency_ms: int = 0
    provider: str = "fake"
    model: str = ""


class StructuredOutputError(RuntimeError):
    def __init__(self, message: str, raw: str = "") -> None:
        super().__init__(message)
        self.raw = raw


class BaseLLM:
    provider = "base"
    model = ""
    # 上一次向量化的用量（provider 负责填；没有就按字数估算，见 core/trace.record_embed_trace）
    last_embed_usage: dict[str, float] = {}

    # ---- 必须由子类实现
    def _chat(self, system: str, user: str) -> LLMResult:
        raise NotImplementedError

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError

    # ---- 公共能力
    def chat(self, user: str, system: str = "") -> LLMResult:
        started = time.perf_counter()
        result = self._chat(system, user)
        result.latency_ms = int((time.perf_counter() - started) * 1000)
        result.provider = self.provider
        result.model = self.model
        return result

    def chat_structured(
        self,
        user: str,
        schema: type[TModel],
        system: str = "",
        max_retries: int = 1,
    ) -> tuple[TModel, LLMResult]:
        """要求模型输出可被 schema 解析的 JSON；失败重试一次，再失败抛 StructuredOutputError。"""
        hint = (
            "\n\n只输出一个 JSON 对象，不要解释、不要 markdown 代码块。"
            f"JSON Schema:\n{json.dumps(schema.model_json_schema(), ensure_ascii=False)}"
        )
        last_error: Exception | None = None
        for attempt in range(max_retries + 1):
            result = self.chat(user + hint, system)
            try:
                return schema.model_validate_json(_strip_code_fence(result.text)), result
            except (ValidationError, ValueError) as exc:
                last_error = exc
                if attempt >= max_retries:
                    raise StructuredOutputError(f"结构化输出解析失败: {exc}", result.text) from exc
        raise StructuredOutputError("结构化输出解析失败", "")  # pragma: no cover


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1] if "\n" in cleaned else cleaned
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3]
    return cleaned.strip()


def approx_tokens(text: str) -> int:
    """粗略估算：中文按 1 字 ≈ 0.6 token，英文按 4 字符 1 token。只用于成本看板，不做计费。"""
    chinese = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    others = len(text) - chinese
    return max(1, int(chinese * 0.6 + others / 4))
