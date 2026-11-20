"""分片向量化：小批量 + 失败重试一次。

为什么批量 20：embedding 接口单次条数有上限、一次塞太多容易超时/限流；
骨架期取保守值，后面换 qwen 时按模型上限调即可，所以把它做成参数而不是常量硬编码到循环里。
"""
from __future__ import annotations

from app.core.errors import AppError, ErrorCode
from app.llm.base import BaseLLM
from app.modules.kb.schemas import ChunkDraft

_BATCH_SIZE = 20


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
        f"向量化失败（已重试 1 次）: {type(last_error).__name__}",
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
