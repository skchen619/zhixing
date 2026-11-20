"""模型调用埋点：每次调用落一行 ai_trace，成本/延迟看板与评测归因都基于它。"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.core.config import settings
from app.llm.base import LLMResult
from app.models.ops import AiTrace


def record_trace(
    db: Session,
    result: LLMResult,
    *,
    task_type: str,
    org_id: str | None = None,
    related_type: str | None = None,
    related_id: str | None = None,
    prompt_version: str | None = None,
    status: str = "ok",
    error_code: str | None = None,
) -> AiTrace:
    trace = AiTrace(
        org_id=org_id,
        task_type=task_type,
        provider=result.provider,
        model=result.model,
        prompt_version=prompt_version or settings.prompt_version,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        cost_cny=round(result.cost_cny, 6),
        latency_ms=result.latency_ms,
        status=status,
        error_code=error_code,
        related_type=related_type,
        related_id=related_id,
    )
    db.add(trace)
    return trace


def trace_error(db: Session, *, task_type: str, error_code: str, org_id: str | None = None,
                related_type: str | None = None, related_id: str | None = None) -> AiTrace:
    trace = AiTrace(
        org_id=org_id, task_type=task_type, provider=settings.llm_provider, model="",
        prompt_version=settings.prompt_version, status="error", error_code=error_code,
        related_type=related_type, related_id=related_id,
    )
    db.add(trace)
    return trace
