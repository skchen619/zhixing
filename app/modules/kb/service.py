"""指南入库（chunk → embed → index 三段流水线）与详情查询。

用 job/stage 而不是一个同步函数做完，是为了两个真实需求：
1. 幂等：同一 title+version 重复导入只返回同一份指南，不重复付 embedding 调用的钱；
2. 断点续跑：embed 阶段因限流失败时，重跑从 embed 开始，不用重新切分；
   已成功阶段直接跳过（core/jobs.run_stages 保证），checkpoint 里存了下一步要用的分片。
"""
from __future__ import annotations


from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.jobs import ensure_stages, get_or_create_job, run_stages
from app.core.trace import record_embed_trace
from app.llm.base import approx_tokens
from app.llm.registry import get_llm
from app.models.domain import Org
from app.models.kb import Guideline, GuidelineChunk
from app.modules.kb.chunking import chunk_guideline
from app.modules.kb.embedding import embed_chunks
from app.modules.kb.schemas import ChunkDraft

_STAGE_NAMES = ["chunk", "embed", "index"]


def _guideline_org_filter(org_id: str | None):
    """指南可见性/唯一性都要按机构：公共指南用 org_id IS NULL 匹配。"""
    return Guideline.org_id.is_(None) if org_id is None else Guideline.org_id == org_id


def ingest_guideline(
    db: Session,
    *,
    org_id: str | None,
    title: str,
    publisher: str,
    version: str,
    text: str,
    effective_date=None,
) -> Guideline:
    """导入一份指南文本；幂等键 = `guideline:{org}:{title}:{version}`。"""
    title = (title or "").strip()
    version = (version or "v1").strip()
    if not title:
        raise AppError(ErrorCode.VALIDATION_FAILED, "指南标题不能为空", 400)
    if not (text or "").strip():
        raise AppError(ErrorCode.VALIDATION_FAILED, "指南正文不能为空", 400)

    existing = db.scalar(
        select(Guideline).where(
            Guideline.title == title,
            Guideline.version == version,
            _guideline_org_filter(org_id),
        )
    )
    if existing is not None and (existing.chunk_count or 0) > 0:
        # 同一机构同一 title+version 视为同一份指南：重复导入是幂等操作，不产生新版本
        # 注意：chunk_count=0 说明上一轮在 index 阶段失败、留下了半成品指南 —— 必须重跑而不是直接返回，
        # 否则这指南会永久没有分片、检索永远漏掉它（审查发现的静默失败）。
        return existing

    job_org_id = org_id or _fallback_org_id(db)
    # 幂等键必须带 org：否则 A 机构导入过的同名同版本指南会让 B 复用 A 的 job/指南（跨机构串数据）。
    idempotency_key = f"guideline:{org_id or 'public'}:{title}:{version}"
    job, _created = get_or_create_job(
        db,
        org_id=job_org_id,
        kind="guideline_ingest",
        idempotency_key=idempotency_key,
        payload={"title": title, "version": version, "chars": len(text)},
        related_type="guideline",
    )
    ensure_stages(db, job, _STAGE_NAMES)
    db.commit()

    llm = get_llm()
    # 阶段间用内存 state 传大对象（向量），checkpoint 只存「能重建下一步的最小信息」：
    # 把 1024 维向量写进 SQLite 的 JSON checkpoint 会让库膨胀且没必要。
    state: dict[str, object] = {}

    def handle_chunk(_job, stage) -> dict:
        drafts = chunk_guideline(text, title=title)
        if not drafts:
            raise AppError(ErrorCode.VALIDATION_FAILED, "指南正文切分结果为空", 400)
        state["drafts"] = drafts
        return {"chunk_count": len(drafts), "chunks": [d.model_dump() for d in drafts]}

    def handle_embed(_job, stage) -> dict:
        raw_chunks = (stage.checkpoint_json or {}).get("chunks") or []
        drafts = [ChunkDraft.model_validate(item) for item in raw_chunks]
        if not drafts:  # 断点续跑且 chunk 阶段 checkpoint 缺失：重新切一次，保证可继续
            drafts = chunk_guideline(text, title=title)
        vectors = embed_chunks(llm, drafts)
        state["drafts"] = drafts
        state["vectors"] = vectors
        record_embed_trace(
            db,
            llm,
            task_type="guideline_embed",
            org_id=job_org_id,
            related_type="guideline",
            fallback_tokens=sum(approx_tokens(d.text) for d in drafts),
        )
        return {"vector_count": len(vectors)}

    def handle_index(current_job, stage) -> dict:
        guideline = db.scalar(
            select(Guideline).where(
                Guideline.title == title,
                Guideline.version == version,
                _guideline_org_filter(org_id),
            )
        )
        if guideline is None:
            guideline = Guideline(
                org_id=org_id,
                title=title,
                publisher=publisher or "",
                version=version,
                effective_date=effective_date,
                status="active",
            )
            db.add(guideline)
            db.flush()
        drafts: list[ChunkDraft] = state.get("drafts") or []  # type: ignore[assignment]
        vectors: list[list[float]] = state.get("vectors") or []  # type: ignore[assignment]
        if not drafts or len(vectors) != len(drafts):
            # 断点续跑但内存态丢失（进程重启 / 上一轮 embed 阶段 checkpoint 不完整）：
            # 重新切分 + 重新向量化，而不是直接报「缺少产物」把这份指南永久卡死。
            # 代价是一次额外 embedding 调用，trace 里记 guideline_embed_retry 可查。
            drafts = chunk_guideline(text, title=title)
            vectors = embed_chunks(llm, drafts)
            record_embed_trace(
                db,
                llm,
                task_type="guideline_embed_retry",
                org_id=job_org_id,
                related_type="guideline",
                fallback_tokens=sum(approx_tokens(d.text) for d in drafts),
            )
        _write_chunks(db, guideline, drafts, vectors)
        current_job.related_id = guideline.id
        return {"guideline_id": guideline.id, "chunk_count": guideline.chunk_count}

    run_stages(db, job, {"chunk": handle_chunk, "embed": handle_embed, "index": handle_index})
    guideline = db.scalar(
        select(Guideline).where(
            Guideline.title == title,
            Guideline.version == version,
            _guideline_org_filter(org_id),
        )
    )
    if guideline is None:  # pragma: no cover - index 成功则必然存在
        raise AppError(ErrorCode.JOB_FAILED, "指南入库后未找到记录", 500)
    db.commit()
    return guideline


def _write_chunks(
    db: Session,
    guideline: Guideline,
    drafts: list[ChunkDraft],
    vectors: list[list[float]],
) -> None:
    """替换写入这份指南的全部分片（含向量）。

    抽成独立函数而不是写在 handler 里，是为了能测「index 阶段失败时不留半成品」：
    测试把这个函数注入成抛异常，然后断言库里的 guideline 不可见 / 可被重跑修复。
    重跑幂等：先删旧分片，避免 (guideline_id, seq) 唯一约束冲突。
    """
    for stale in db.scalars(
        select(GuidelineChunk).where(GuidelineChunk.guideline_id == guideline.id)
    ).all():
        db.delete(stale)
    db.flush()
    for draft, vector in zip(drafts, vectors):
        db.add(
            GuidelineChunk(
                guideline_id=guideline.id,
                seq=draft.seq,
                clause_no=draft.clause_no,
                heading_path=draft.heading_path,
                text=draft.text,
                char_start=draft.char_start,
                char_end=draft.char_end,
                token_count=draft.token_count,
                embedding=vector,
            )
        )
    guideline.chunk_count = len(drafts)


def get_guideline_detail(db: Session, guideline_id: str, *, org_id: str) -> dict:
    """指南详情：元信息 + 分片（含原文区间，前端能回原文高亮）。

    不返回原始向量：1024 维数组对前端没价值，体积还大；只给 embedding_dim 让运维确认「已向量化」。
    可见范围 = 本机构私有 + 平台公共（org_id 为空）；别家私有指南与不存在同一形状 404。
    """
    guideline = db.get(Guideline, guideline_id)
    if guideline is None or guideline.org_id not in (None, org_id):
        raise AppError(ErrorCode.NOT_FOUND, "指南不存在", 404)
    chunks = db.scalars(
        select(GuidelineChunk)
        .where(GuidelineChunk.guideline_id == guideline_id)
        .order_by(GuidelineChunk.seq)
    ).all()
    return {
        "id": guideline.id,
        "org_id": guideline.org_id,
        "title": guideline.title,
        "publisher": guideline.publisher,
        "version": guideline.version,
        "status": guideline.status,
        "effective_date": guideline.effective_date,
        "chunk_count": guideline.chunk_count,
        "chunks": [
            {
                "id": chunk.id,
                "seq": chunk.seq,
                "clause_no": chunk.clause_no,
                "heading_path": chunk.heading_path,
                "text": chunk.text,
                "char_start": chunk.char_start,
                "char_end": chunk.char_end,
                "token_count": chunk.token_count,
                "embedding_dim": len(chunk.embedding) if chunk.embedding else 0,
            }
            for chunk in chunks
        ],
    }


def list_guidelines(db: Session, *, org_id: str | None) -> list[dict]:
    """指南列表：本机构私有 + 平台公共（org_id 为空）都算可见。"""
    stmt = (
        select(Guideline)
        .where(or_(Guideline.org_id == org_id, Guideline.org_id.is_(None)))
        .order_by(Guideline.created_at.desc())
    )
    return [
        {
            "id": guideline.id,
            "title": guideline.title,
            "publisher": guideline.publisher,
            "version": guideline.version,
            "status": guideline.status,
            "effective_date": guideline.effective_date,
            "chunk_count": guideline.chunk_count,
            "org_id": guideline.org_id,
        }
        for guideline in db.scalars(stmt).all()
    ]


def _fallback_org_id(db: Session) -> str:
    """公共指南（org_id 为空）也要落 job 行（Job.org_id 非空），挂到最早创建的机构上。

    这只影响「谁的任务列表里能看到这次导入」，不影响指南本身的可见性（仍写 org_id=None 表示公共）。
    """
    org = db.scalar(select(Org).order_by(Org.created_at).limit(1))
    if org is None:  # pragma: no cover - 正常启动 bootstrap 会建演示机构
        raise AppError(ErrorCode.VALIDATION_FAILED, "系统内还没有机构，无法记录指南入库任务", 400)
    return org.id

