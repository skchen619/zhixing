"""kb 模块测试：条款切分、混合召回、引用校验（幻觉/弱证据/指标越界/通过）。

测试数据全部自己造（直接插 Guideline/GuidelineChunk），不依赖 intake 与 alembic；
向量用 fake LLM 现算，保证 SQLite + 离线环境下可以真实跑通「检索 → 校验」链路。
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select

from app.core.errors import AppError, ErrorCode
from app.llm.registry import get_llm
from app.models.kb import Guideline, GuidelineChunk
from app.models.ops import Job
from app.modules.kb.chunking import chunk_guideline
from app.modules.kb.citation import (
    EVIDENCE_NOT_RETRIEVED,
    EVIDENCE_TOO_WEAK,
    METRIC_NOT_IN_REVISION,
    NO_EVIDENCE,
    validate_claims,
)
from app.modules.kb.embedding import embed_chunks
from app.modules.kb.retriever import retrieve
from app.modules.kb.schemas import ChunkDraft, ClaimDraft, Hit, RetrievalResult
from app.modules.kb.service import ingest_guideline

# 4 条条款的示例指南：标题层级 + 条款号都能覆盖到
SAMPLE_GUIDELINE = """# 中国成人血脂异常防治指南（示例）

## 第一章 总则

### 1.1 血脂筛查

第1条 本指南适用于 18 岁以上体检人群的血脂管理，具体干预方案需结合个体情况。

第2条 血脂筛查应包含总胆固醇、甘油三酯、低密度脂蛋白胆固醇等核心项目。

## 第二章 生活方式干预

### 2.1 饮食与运动

第3条 甘油三酯偏高者应限制精制糖与酒精摄入，主食粗细搭配，增加膳食纤维。

第4条 每周至少进行 150 分钟中等强度有氧运动，并保持健康体重。
"""

QUERY = "甘油三酯偏高 饮食建议 限制精制糖"

CLAUSES = [
    ("1", "第1条 甘油三酯偏高者的饮食建议：限制精制糖与酒精摄入，主食粗细搭配，增加膳食纤维。"),
    ("2", "第2条 高血压患者每日食盐摄入不应超过 5 克，少吃腌制食品。"),
    ("3", "第3条 每周至少进行 150 分钟中等强度有氧运动，保持健康体重。"),
]


# --------------------------------------------------------------------------- #
# 测试数据构造
# --------------------------------------------------------------------------- #
def _insert_guideline(db, org_id, *, title: str, clauses, heading: str = "第二章 血脂管理"):
    """直接插一份指南 + 分片（含向量），模拟「已经入库完成」的状态。"""
    guideline = Guideline(
        org_id=org_id,
        title=title,
        publisher="测试出版社",
        version="v1",
        status="active",
        chunk_count=len(clauses),
    )
    db.add(guideline)
    db.flush()
    vectors = get_llm().embed([text for _, text in clauses])
    rows: list[GuidelineChunk] = []
    for seq, (clause_no, text) in enumerate(clauses):
        row = GuidelineChunk(
            guideline_id=guideline.id,
            seq=seq,
            clause_no=clause_no,
            heading_path=heading,
            text=text,
            char_start=0,
            char_end=len(text),
            token_count=len(text),
            embedding=vectors[seq],
        )
        db.add(row)
        rows.append(row)
    db.commit()
    return guideline, rows


@pytest.fixture()
def retrieved(db, org_id):
    """造 3 条血脂管理分片并检索一次，返回 (retrieval, chunks, guideline)。"""
    guideline, chunks = _insert_guideline(
        db,
        org_id,
        title=f"血脂管理测试指南-{uuid.uuid4().hex[:8]}",
        clauses=CLAUSES,
    )
    result = retrieve(db, org_id=org_id, query=QUERY, top_k=3, guideline_ids=[guideline.id])
    return result, chunks, guideline


# --------------------------------------------------------------------------- #
# 切分
# --------------------------------------------------------------------------- #
def test_chunk_guideline_splits_by_clause_and_keeps_char_range():
    chunks = chunk_guideline(SAMPLE_GUIDELINE, title="示例指南")

    assert len(chunks) == 4, "4 条条款必须切成 4 片（标题行不进正文、引言为空）"
    assert [chunk.clause_no for chunk in chunks] == ["1", "2", "3", "4"]
    assert [chunk.seq for chunk in chunks] == [0, 1, 2, 3]
    assert chunks[0].heading_path == "第一章 总则 / 1.1 血脂筛查"
    assert chunks[2].heading_path == "第二章 生活方式干预 / 2.1 饮食与运动"

    for chunk in chunks:
        # char 区间必须能精确取回原文，这是「引用可回溯」的硬要求
        assert SAMPLE_GUIDELINE[chunk.char_start : chunk.char_end] == chunk.text
        assert chunk.text.startswith(f"第{chunk.clause_no}条")
        assert chunk.token_count > 0


def test_chunk_guideline_splits_long_clause_but_keeps_clause_no():
    body = "第1条 " + "该条款用于验证超长条款会被二次切分。" * 80

    chunks = chunk_guideline(body)

    assert len(chunks) > 1, "超过 800 字必须二次切分"
    assert {chunk.clause_no for chunk in chunks} == {"1"}, "同一条款的多个分片 clause_no 必须一致"
    assert [chunk.seq for chunk in chunks] == list(range(len(chunks)))
    for chunk in chunks:
        assert body[chunk.char_start : chunk.char_end] == chunk.text
        assert len(chunk.text) <= 800


def test_ingest_guideline_is_idempotent(db, org_id):
    title = f"幂等测试指南-{uuid.uuid4().hex[:8]}"

    first = ingest_guideline(db, org_id=org_id, title=title, publisher="测试", version="v1", text=SAMPLE_GUIDELINE)
    second = ingest_guideline(db, org_id=org_id, title=title, publisher="测试", version="v1", text=SAMPLE_GUIDELINE)

    assert first.id == second.id, "同 title+version 重复导入必须返回同一份指南"
    assert first.chunk_count == second.chunk_count == 4
    chunk_count = db.scalar(
        select(func.count())
        .select_from(GuidelineChunk)
        .where(GuidelineChunk.guideline_id == first.id)
    )
    assert chunk_count == 4
    job_count = db.scalar(
        select(func.count())
        .select_from(Job)
        .where(Job.idempotency_key == f"guideline:{org_id}:{title}:v1")
    )
    assert job_count == 1, "幂等键要兜住重复入库，不重复建任务/不重复计费"


# --------------------------------------------------------------------------- #
# 检索
# --------------------------------------------------------------------------- #
def test_retrieve_prefers_matching_clause(retrieved):
    result, chunks, _guideline = retrieved

    assert result.hits, "有候选时不应该返回空结果"
    assert result.hits[0].chunk_id == chunks[0].id, "query 与第 1 条词覆盖最高，必须排第一"
    assert result.top_score == result.hits[0].score_rerank
    assert result.hits[0].score_rerank == max(hit.score_rerank for hit in result.hits)
    assert result.used_rerank is True
    # 四路分数都要有值：调试台/评测要能单独看每一路
    assert all(hit.score_fused > 0 for hit in result.hits)
    assert result.hits[0].score_vector != 0.0


def test_retrieve_without_candidates_returns_empty_not_raise(db, org_id):
    # 用不存在的 guideline_ids 制造「没有候选」，且不受库里其它测试数据影响
    result = retrieve(db, org_id=org_id, query="完全无关的问题", guideline_ids=["gdl_not_exists"])

    assert result.hits == []
    assert result.top_score == 0.0
    assert result.used_rerank is True


def test_embed_chunks_retries_once_then_raises_model_unavailable():
    class _BrokenLLM:
        provider = "broken"
        model = "broken-v1"

        def __init__(self) -> None:
            self.calls = 0

        def embed(self, texts):  # noqa: ANN001
            self.calls += 1
            raise RuntimeError("provider down")

    llm = _BrokenLLM()
    with pytest.raises(AppError) as exc_info:
        embed_chunks(llm, [ChunkDraft(seq=0, text="空腹血糖偏高")])

    assert exc_info.value.code == ErrorCode.MODEL_UNAVAILABLE
    assert llm.calls == 2, "失败要重试 1 次再抛业务错误码"


# --------------------------------------------------------------------------- #
# 引用校验
# --------------------------------------------------------------------------- #
def test_validate_claims_rejects_hallucinated_chunk_id(db, org_id, retrieved):
    result, _chunks, _guideline = retrieved
    claims = [
        ClaimDraft(
            text="建议补测糖化血红蛋白",
            domain="monitor",
            metric_refs=["TG"],
            evidence_chunk_ids=["chk_hallucinated_0001"],
        )
    ]

    validated = validate_claims(
        db, org_id=org_id, claims=claims, retrieval=result, metric_codes={"TG"}
    )

    assert validated[0].status == "rejected"
    assert validated[0].reject_reason == EVIDENCE_NOT_RETRIEVED


def test_validate_claims_rejects_low_similarity_evidence(db, org_id):
    weak_hit = Hit(
        chunk_id="chk_weak",
        guideline_id="gdl_weak",
        clause_no="1",
        text="与问题无关的内容",
        score_vector=0.05,
        score_bm25=0.01,
        score_fused=0.01,
        score_rerank=0.05,
    )
    weak_retrieval = RetrievalResult(
        query="q", hits=[weak_hit], top_score=0.05, used_rerank=True
    )
    claims = [ClaimDraft(text="多喝水", metric_refs=[], evidence_chunk_ids=["chk_weak"])]

    validated = validate_claims(
        db, org_id=org_id, claims=claims, retrieval=weak_retrieval, metric_codes=set()
    )

    assert validated[0].status == "rejected"
    assert validated[0].reject_reason == EVIDENCE_TOO_WEAK
    assert validated[0].min_similarity == 0.05


def test_validate_claims_rejects_metric_not_in_revision(db, org_id, retrieved):
    result, _chunks, _guideline = retrieved
    hit = result.hits[0]
    claims = [
        ClaimDraft(
            text="限制精制糖",
            domain="diet",
            metric_refs=["NOT_IN_REVISION"],
            evidence_chunk_ids=[hit.chunk_id],
        )
    ]

    validated = validate_claims(
        db, org_id=org_id, claims=claims, retrieval=result, metric_codes={"TG"}
    )

    assert validated[0].status == "rejected"
    assert validated[0].reject_reason == METRIC_NOT_IN_REVISION


def test_validate_claims_verifies_real_evidence_and_marks_missing_evidence(db, org_id, retrieved):
    result, _chunks, _guideline = retrieved
    hit = result.hits[0]
    claims = [
        ClaimDraft(
            text="限制精制糖与酒精摄入",
            domain="diet",
            metric_refs=["TG"],
            evidence_chunk_ids=[hit.chunk_id],
        ),
        # 没有 evidence 不是「失败」，是转人工补依据
        ClaimDraft(text="保持规律作息", domain="sleep", metric_refs=[], evidence_chunk_ids=[]),
    ]

    validated = validate_claims(
        db, org_id=org_id, claims=claims, retrieval=result, metric_codes={"TG"}
    )

    assert validated[0].status == "verified"
    assert validated[0].min_similarity == pytest.approx(hit.score_rerank)
    assert validated[1].status == "needs_human"
    assert validated[1].reject_reason == NO_EVIDENCE
    assert validated[1].min_similarity is None


# ---------------------------------------------------------------------------
# index 阶段失败后的可恢复性（审查 blocker B2）
# ---------------------------------------------------------------------------
def test_ingest_recovers_after_index_stage_failure(db, org_id, monkeypatch):
    """index 阶段失败：不能留半成品指南、job 不能卡 running、重跑必须能补完分片。"""
    from app.modules.kb import service as kb_service

    title = f"失败重试指南-{uuid.uuid4().hex[:8]}"
    real_write = kb_service._write_chunks
    calls = {"count": 0}

    def flaky_write(*args, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("模拟 index 阶段写库失败")
        return real_write(*args, **kwargs)

    monkeypatch.setattr(kb_service, "_write_chunks", flaky_write)
    with pytest.raises(RuntimeError):
        kb_service.ingest_guideline(
            db, org_id=org_id, title=title, publisher="测试", version="v1", text=SAMPLE_GUIDELINE
        )

    # 1) 失败不留半成品：没有 guideline 行，否则后续幂等短路会返回 0 分片指南，检索永久漏掉
    assert db.scalar(select(Guideline).where(Guideline.title == title)) is None
    # 2) job 必须落 failed，不能卡在 running
    job = db.scalar(select(Job).where(Job.idempotency_key == f"guideline:{org_id}:{title}:v1"))
    assert job is not None and job.status == "failed"

    # 3) 第二次调用能恢复：重新切分/向量化并写入分片
    guideline = kb_service.ingest_guideline(
        db, org_id=org_id, title=title, publisher="测试", version="v1", text=SAMPLE_GUIDELINE
    )
    assert guideline.chunk_count > 0
    chunk_count = db.scalar(
        select(func.count()).select_from(GuidelineChunk).where(GuidelineChunk.guideline_id == guideline.id)
    )
    assert chunk_count == guideline.chunk_count

def test_embed_texts_accumulates_usage_across_batches():
    """25 段文本分 3 批：usage 必须累加三次，而不是只剩最后一批。"""
    from app.modules.kb.embedding import embed_texts

    class _UsageStub:
        provider = "stub"
        model = "stub-embed"
        embedding_model = "stub-embed"

        def __init__(self) -> None:
            self.last_embed_usage = {"tokens": 0, "cost_cny": 0.0, "latency_ms": 0}
            self.calls = 0

        def embed(self, texts):
            self.calls += 1
            self.last_embed_usage = {
                "tokens": len(texts) * 2,
                "cost_cny": len(texts) * 0.001,
                "latency_ms": 3,
            }
            return [[0.1, 0.2] for _ in texts]

    stub = _UsageStub()
    vectors = embed_texts(stub, [f"text-{index}" for index in range(25)])

    assert len(vectors) == 25
    assert stub.calls == 3, "25 条按 batch=10 应拆成 3 批"
    assert stub.last_embed_usage["tokens"] == 50, "三批用量要累加（10*2 + 10*2 + 5*2）"
    assert stub.last_embed_usage["latency_ms"] == 9