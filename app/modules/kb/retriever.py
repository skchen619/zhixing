"""混合召回：向量（Python 余弦）+ BM25 → RRF 融合 → 确定性 rerank。

为什么不在 SQL 里算向量：骨架运行环境是纯 SQLite，没有 pgvector；把候选（上限 2000 条）取到
Python 里算余弦，几十毫秒级，换来「同一份代码 SQLite/PG 都能跑」。真上 PG 时把 `_load_candidates`
换成交给 pgvector 的 ANN 查询即可，融合/rerank 逻辑不用动。

为什么还要 BM25：条款号、指标名这类「精确词」在向量里容易被稀释，BM25 对它们是强项；
两路各取前 20 用 RRF 融合（k=60），避免某一路的分数量纲压倒另一路。

rerank 是**确定性启发式**，不是模型：query 词覆盖率 0.6 + 标题路径命中 0.2 + 条款号数字命中 0.2。
权重写死是为了可回归、可解释——演示时能逐项说出「为什么这条排第一」。
"""
from __future__ import annotations

import math
import re
import time
from collections import Counter

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.trace import record_trace
from app.llm.base import LLMResult, approx_tokens
from app.llm.registry import get_llm
from app.models.kb import Guideline, GuidelineChunk
from app.modules.kb.embedding import embed_texts
from app.modules.kb.schemas import Hit, RetrievalResult

# 候选上限：SQLite 全表扫 + Python 余弦在这个量级内仍是毫秒级；再大就该上 ANN 了
_CANDIDATE_LIMIT = 2000
# RRF 常数：原论文经验值 60，分数平滑、不会让第一名过度垄断
_RRF_K = 60
# 两路各取前 N 参与融合：只融合高分候选，避免长尾噪声把排序搅乱
_ROUTE_TOP_N = 20
# BM25 标准参数（k1 控制词频饱和，b 控制文档长度归一化），取业界默认值，不在这里调参
_BM25_K1 = 1.5
_BM25_B = 0.75

_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z]+|\d+")
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


def tokenize(text: str) -> list[str]:
    """统一分词口径：中文单字 unigram + 相邻 bigram + 英文/数字词。

    刻意与 `app.llm.fake._hash_vector` 的 grams 构造保持一致：向量路和 BM25 路用同一套词，
    两路分数才可比、RRF 融合才可解释（否则两路各说各话，融合只是凑数）。
    """
    tokens = _TOKEN_RE.findall((text or "").lower())
    return tokens + [tokens[i] + tokens[i + 1] for i in range(len(tokens) - 1)]


def retrieve(
    db: Session,
    *,
    org_id: str | None,
    query: str,
    top_k: int | None = None,
    guideline_ids: list[str] | None = None,
) -> RetrievalResult:
    """混合检索。任何情况下都不因「没有候选」抛异常——上层要拿 top_score 做拒答判断。"""
    limit = top_k or settings.retrieval_top_k
    chunks = _load_candidates(db, org_id=org_id, guideline_ids=guideline_ids)
    if not chunks:
        # 新机构还没导指南时是正常业务态：空结果让方案生成走「无依据拒答」
        return RetrievalResult(query=query, hits=[], top_score=0.0, used_rerank=True)

    llm = get_llm()
    started = time.perf_counter()
    query_vector = embed_texts(llm, [query])[0]
    record_trace(
        db,
        LLMResult(
            provider=llm.provider,
            model=llm.model,
            input_tokens=approx_tokens(query),
            latency_ms=int((time.perf_counter() - started) * 1000),
        ),
        task_type="kb_query_embed",
        org_id=org_id,
    )

    vector_scores = [_cosine(query_vector, chunk.embedding) for chunk in chunks]
    docs_tokens = [tokenize(chunk.text) for chunk in chunks]
    bm25_scores = _bm25_scores(tokenize(query), docs_tokens)
    max_bm25 = max(bm25_scores, default=0.0)

    scored = []
    for idx, chunk in enumerate(chunks):
        scored.append(
            {
                "chunk": chunk,
                "vector": round(vector_scores[idx], 6),
                # BM25 归一化到 0~1：只用于展示与同分比较，RRF 只用排名，不用原始分
                "bm25": round(bm25_scores[idx] / max_bm25, 6) if max_bm25 > 0 else 0.0,
                "fused": 0.0,
                "rerank": 0.0,
            }
        )

    _apply_rrf(scored)
    candidates = [item for item in scored if item["fused"] > 0]
    if not candidates:  # pragma: no cover - 只要 query 非空、候选非空，两路排名必然产生融合分
        return RetrievalResult(query=query, hits=[], top_score=0.0, used_rerank=True)

    for item in candidates:
        item["rerank"] = _rerank_score(query, item["chunk"], query_token_cache=list(_content_terms(query)))

    candidates.sort(
        key=lambda item: (-item["rerank"], -item["fused"], item["chunk"].id)
    )
    hits = [
        Hit(
            chunk_id=item["chunk"].id,
            guideline_id=item["chunk"].guideline_id,
            clause_no=item["chunk"].clause_no,
            heading_path=item["chunk"].heading_path,
            text=item["chunk"].text,
            score_vector=item["vector"],
            score_bm25=item["bm25"],
            score_fused=item["fused"],
            score_rerank=item["rerank"],
        )
        for item in candidates[:limit]
    ]
    return RetrievalResult(query=query, hits=hits, top_score=hits[0].score_rerank, used_rerank=True)


# --------------------------------------------------------------------------- #
# 取候选 / 打分 / 融合
# --------------------------------------------------------------------------- #
def _load_candidates(
    db: Session, *, org_id: str | None, guideline_ids: list[str] | None
) -> list[GuidelineChunk]:
    """取候选分片。机构可见范围 = 本机构私有指南 + 平台公共指南（org_id 为空）。"""
    stmt = (
        select(GuidelineChunk)
        .join(Guideline, GuidelineChunk.guideline_id == Guideline.id)
        .where(Guideline.status == "active")
        .order_by(GuidelineChunk.id)  # 固定顺序：避免同分时结果随数据库实现漂移
        .limit(_CANDIDATE_LIMIT)
    )
    if org_id is not None:
        stmt = stmt.where(or_(Guideline.org_id == org_id, Guideline.org_id.is_(None)))
    if guideline_ids:
        stmt = stmt.where(GuidelineChunk.guideline_id.in_(guideline_ids))
    return list(db.scalars(stmt).all())


def _cosine(left: list[float] | None, right: list[float] | None) -> float:
    if not left or not right:
        return 0.0
    dim = min(len(left), len(right))
    dot = sum(left[i] * right[i] for i in range(dim))
    norm_left = math.sqrt(sum(left[i] * left[i] for i in range(dim)))
    norm_right = math.sqrt(sum(right[i] * right[i] for i in range(dim)))
    if norm_left == 0 or norm_right == 0:
        return 0.0
    return max(-1.0, min(1.0, dot / (norm_left * norm_right)))


def _bm25_scores(query_tokens: list[str], docs_tokens: list[list[str]]) -> list[float]:
    """纯 Python BM25（k1=1.5, b=0.75）。不引 rank_bm25，也没有 numpy 可用。"""
    doc_count = len(docs_tokens)
    if doc_count == 0:
        return []
    avg_len = sum(len(tokens) for tokens in docs_tokens) / doc_count or 1.0
    # query 去重保序：同一个词在 query 里出现两次不该重复加分（BM25 的 qtf 项骨架期不需要）
    query_terms = list(dict.fromkeys(query_tokens))
    doc_freq: Counter[str] = Counter()
    for tokens in docs_tokens:
        doc_freq.update(set(tokens))

    scores: list[float] = []
    for tokens in docs_tokens:
        term_freq = Counter(tokens)
        doc_len = len(tokens) or 1
        total = 0.0
        for term in query_terms:
            freq = term_freq.get(term, 0)
            if not freq:
                continue
            idf = math.log(1 + (doc_count - doc_freq[term] + 0.5) / (doc_freq[term] + 0.5))
            total += idf * freq * (_BM25_K1 + 1) / (
                freq + _BM25_K1 * (1 - _BM25_B + _BM25_B * doc_len / avg_len)
            )
        scores.append(total)
    return scores


def _apply_rrf(scored: list[dict]) -> None:
    """RRF：两路各取前 20，按 1/(k+rank) 累加。只用排名不用原始分，天然免疫量纲差异。"""
    by_vector = sorted(range(len(scored)), key=lambda idx: (-scored[idx]["vector"], scored[idx]["chunk"].id))
    by_bm25 = sorted(range(len(scored)), key=lambda idx: (-scored[idx]["bm25"], scored[idx]["chunk"].id))
    for order in (by_vector, by_bm25):
        for rank, idx in enumerate(order[:_ROUTE_TOP_N], start=1):
            scored[idx]["fused"] += 1.0 / (_RRF_K + rank)
    for item in scored:
        item["fused"] = round(item["fused"], 6)


def _content_terms(text: str) -> set[str]:
    """只取单字/单词（不含 bigram）。

    为什么覆盖率不直接用 `tokenize`：tokenize 为了 BM25 与向量口径一致会产出 unigram+bigram
    混合词表，长 query（如「空腹血糖偏高 甘油三酯偏高 … 生活方式干预建议」）token 数会被
    bigram 放大近一倍，覆盖率被分母压扁——检索其实命中了，分数却低到触发误拒答。
    打分只看单字/单词的重合度，更贴近「主题是否重合」这个原始意图。
    """
    return set(_TOKEN_RE.findall((text or "").lower()))


def _rerank_score(query: str, chunk: GuidelineChunk, *, query_token_cache: list[str]) -> float:
    """确定性启发式 rerank（不是模型，别包装成 learning-to-rank）。

    权重与理由：
    - 0.6 给「query 词覆盖率」：最直接的语义相关信号，且不依赖向量质量；
    - 0.2 给「标题路径命中」：命中的章节说明这条在正确主题下，降低同词不同义的误召回；
    - 0.2 给「条款号命中」：用户问「第 3 条说了什么」时是强信号，按比例给分而不是 0/1。
    """
    query_tokens = set(query_token_cache)
    if not query_tokens:
        return 0.0
    chunk_tokens = _content_terms(chunk.text)
    coverage = len(query_tokens & chunk_tokens) / len(query_tokens)
    heading_tokens = _content_terms(chunk.heading_path)
    heading_hit = len(query_tokens & heading_tokens) / len(query_tokens)
    clause_hit = 1.0 if _clause_number_hit(query, chunk.clause_no) else 0.0
    return round(0.6 * coverage + 0.2 * heading_hit + 0.2 * clause_hit, 6)


def _clause_number_hit(query: str, clause_no: str) -> bool:
    clause = (clause_no or "").strip()
    if not clause:
        return False
    for number in _NUMBER_RE.findall(query or ""):
        # 「第3条」命中 3；「第3条」也命中 3.1（父条款），但 3.1 不应命中 3
        if number == clause or clause.startswith(number + "."):
            return True
    return False

