"""分片向量化：小批量 + 失败重试一次。

批大小为什么是 10：阿里云百炼 `text-embedding-v3` 单次最多 10 条
（实测 >10 直接 400 `batch size is invalid, it should not be larger than 10`）。
批次大小做成参数而不是写进循环，换别的 embedding 模型时只改这里一处。
"""
from __future__ import annotations

from app.core.errors import AppError, ErrorCode
from app.llm.base import BaseLLM
from app.modules.kb.schemas import ChunkDraft

# 供应商硬限制：text-embedding-v3 单请求 ≤10 条
_BATCH_SIZE = 10


def embed_texts(llm: BaseLLM, texts: list[str], *, batch_size: int = _BATCH_SIZE) -> list[list[float]]:
    """按顺序返回文本向量；空列表直接返回空，避免无谓的模型调用。"""
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        vectors.extend(_embed_batch(llm, texts[start : start + batch_size]))
    return vectors


def embed_chunks(
    llm: BaseLLM, drafts: list[ChunkDraft], *, batch_size: int = _BATCH_SIZE
) -> list[list[float]]:
    """分片向量化。返回顺序必须与 drafts 一一对应，调用方靠下标把向量写回对应 chunk。"""
    return embed_texts(llm, [draft.text for draft in drafts], batch_size=batch_size)


def _embed_batch(llm: BaseLLM, texts: list[str]) -> list[list[float]]:
    last_error: Exception | None = None
    for _attempt in range(2):  # 首次 + 重试 1 次：偶发 429/超时不该让整份指南入库失败
        try:
            vectors = llm.embed(texts)
            _validate(vectors, len(texts))
            return vectors
        except Exception as exc:  # noqa: BLE001 - 供应商异常类型不可控，统一转成业务错误码
            last_error = exc
    raise AppError(
        ErrorCode.MODEL_UNAVAILABLE,
        # 必须带上供应商原始信息：骨架期曾因为只报异常类名，把「批次超限 400」误当成网络抖动
        f"向量化失败（已重试 1 次）: {type(last_error).__name__}: {str(last_error)[:180]}",
        503,
    )


def _validate(vectors: list[list[float]], expected: int) -> None:
    """条数/空向量当场失败：写进库后再发现，检索会静默漏召回，很难查。"""
    if not isinstance(vectors, list) or len(vectors) != expected:
        actual = len(vectors) if isinstance(vectors, list) else "非列表"
        raise ValueError(f"向量条数不符：期望 {expected}，实际 {actual}")
    for vector in vectors:
        if not vector:
            raise ValueError("向量为空")
