"""抽取编排：**规则优先，模型只兜底**，产出永远是待人工确认的 draft。

三个刻意的设计：
1. 规则能认出的字段绝不送模型——省成本、更稳定，也让「规则覆盖率」成为可度量指标；
2. 模型兜底必须带引文，且引文要能在指定页原文里逐字找到（去空白后子串匹配），
   找不到就丢弃。模型最常见的错误不是数值错，而是「编一条看起来合理的指标」；
3. 模型异常只降级不失败：记录 trace_error 后返回规则结果，报告解析任务继续跑完，
   低置信度项自然进入人工核对队列——这正是产品要的行为。
"""
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import SessionLocal
from app.core.errors import ErrorCode
from app.core.trace import record_trace, trace_error
from app.llm.base import BaseLLM, LLMResult
from app.llm.registry import get_llm
from app.models.domain import MetricDict
from app.modules.intake import rules
from app.modules.intake.schemas import (
    BasicField,
    ExtractionDraft,
    MetricItemDraft,
)

# 兜底抽取的置信度上限：模型给的字段一律按「待人工核对」处理
LLM_CONFIDENCE = 0.6
# 单条引文上限：OCR 可能把整页当一行，模型也可能直接抄整页；过长引文既不可读也无法核对
MAX_QUOTE_CHARS = 300

_SYSTEM_PROMPT = (
    "你是体检报告结构化抽取助手。只做抽取：不诊断、不补全、不猜测、不改写医生结论。"
    "必须为每条指标提供 source_quote（逐字摘自原文）和 page_no（从 1 开始）。"
    "找不到原文依据的指标不要输出。"
)


# ---------------------------------------------------------------------------
# 模型输出 schema（chat_structured 强约束 + 校验失败自动重试）
# 这里刻意用 list[dict] 而不是嵌套 Pydantic 模型：离线 FakeLLM 的 schema 合成器
# 不支持 $ref 嵌套，用扁平结构保证「没 Key 也能跑通兜底链路」；字段的强校验
# 在 _validate_llm_metrics 里逐条做（代码合法 + 引文真实 + 数值可解析）。
# ---------------------------------------------------------------------------
class _LlmBatch(BaseModel):
    metrics: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 指标字典：数据库优先，空表回落内置 24 项
# ---------------------------------------------------------------------------
def load_metric_dict(db: Session | None = None) -> list[dict[str, Any]]:
    """读 metric_dict 表。种子还没跑/表不存在时回落内置字典，保证抽取链路永远可用。"""
    rows: list[dict[str, Any]] = []
    try:
        if db is not None:
            rows = _query_metric_dict(db)
        else:
            with SessionLocal() as session:
                rows = _query_metric_dict(session)
    except Exception:  # noqa: BLE001 - 字典是增强信息，读不到不该阻断解析
        rows = []
    if not rows:
        return [dict(spec) for spec in rules.DEFAULT_METRIC_DICT]
    return rows


def _query_metric_dict(db: Session) -> list[dict[str, Any]]:
    stmt = (
        select(MetricDict)
        .where(MetricDict.is_active.is_(True))
        .order_by(MetricDict.display_order, MetricDict.code)
    )
    return [
        {
            "code": row.code,
            "name_cn": row.name_cn,
            "unit": row.unit,
            "category": row.category,
            "ref_low": row.ref_low,
            "ref_high": row.ref_high,
        }
        for row in db.scalars(stmt).all()
    ]


def load_spec_map(db: Session | None = None) -> dict[str, dict[str, Any]]:
    """code → 合并后的 spec（内置别名 + 数据库参考区间）。下游判定/快照都据此。"""
    return rules.metric_specs(load_metric_dict(db))


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def extract_from_text(
    pages: list[str],
    *,
    llm: BaseLLM | None = None,
    db: Session | None = None,
    org_id: str | None = None,
    related_id: str | None = None,
    metric_dict: list[dict[str, Any]] | None = None,
) -> ExtractionDraft:
    """从逐页文本抽基础信息 + 指标 + 医生结论。

    传入 db 时 ai_trace 与主事务共用会话；不传则自己开短会话落库（评测脚本/单测更省事）。
    """
    specs = metric_dict if metric_dict is not None else load_metric_dict(db)

    basic: BasicField = rules.parse_basic(pages)
    notes = rules.parse_doctor_notes(pages)
    rule_items = rules.parse_metrics(pages, metric_dict=specs)
    covered = {item.metric_code for item in rule_items}
    draft = ExtractionDraft(
        basic=basic,
        metrics=list(rule_items),
        doctor_notes=notes,
        rules_hit=len(rule_items),
    )

    uncovered = [spec for spec in specs if spec["code"] not in covered]
    # 只把「原文里真的出现过名字/别名」的指标送去模型兜底。
    # 为什么必须过滤：字典有 24 项，一份报告通常只有 8-19 项；把没出现的项也列进 prompt，
    # 模型要在长文里逐项确认「没有」，输出变长、耗时从 0.6s 涨到 12s，纯浪费钱。
    page_joined = "\n".join(pages).lower()
    missing = [spec for spec in uncovered if _mentioned_in_text(spec, page_joined)]
    if not missing:
        # 规则已覆盖 / 剩余项原文里根本没出现——不花模型的钱
        return draft

    try:
        model = llm or get_llm()
    except Exception as exc:  # noqa: BLE001 - 模型不可用（缺 Key 等）按降级处理
        draft.trace_error = f"模型不可用: {type(exc).__name__}"
        return draft

    prompt = _build_prompt(pages, missing)
    try:
        batch, result = model.chat_structured(prompt, _LlmBatch, system=_SYSTEM_PROMPT)
    except Exception as exc:  # noqa: BLE001 - 结构化失败不能拖垮整个解析任务
        draft.trace_error = f"LLM 兜底失败: {type(exc).__name__}: {str(exc)[:160]}"
        draft.trace_error = _safe_trace_error(draft.trace_error, db, org_id, related_id)
        return draft

    draft.llm_used = True
    trace_problem = _safe_record_trace(db, result, org_id, related_id, len(pages))
    if trace_problem:
        draft.trace_error = trace_problem

    extra = _validate_llm_metrics(batch, pages, specs, covered)
    draft.metrics = _dedupe(rule_items + extra)
    return draft


def _build_prompt(pages: list[str], uncovered: list[dict[str, Any]]) -> str:
    """提示词只带「规则没认出来的指标代码」，模型的任务因此窄到可以验收。"""
    lines = [
        "以下是一份体检报告的逐页原文（页码从 1 开始）。",
        "请只抽取下列规则未覆盖到的指标，不要重复已抽取的指标：",
    ]
    for spec in uncovered:
        lines.append(f"- {spec['code']} / {spec.get('name_cn', '')}")
    lines.append(
        "输出 JSON：{\"metrics\":[{metric_code, value_num, unit, ref_low, ref_high, "
        "source_quote, page_no, name_cn}]}。"
    )
    lines.append("source_quote 必须逐字复制原文所在的整行；page_no 必须是该行所在页码。")
    for page_no, text in enumerate(pages, start=1):
        lines.append(f"【第{page_no}页】")
        lines.append(text or "")
    return "\n".join(lines)


def _normalize(text: str) -> str:
    """去掉所有空白再比对：PDF 断行/多空格不应让正确的引文被误判为幻觉。"""
    return re.sub(r"\s+", "", text or "")


def _mentioned_in_text(spec: dict[str, Any], page_joined_lower: str) -> bool:
    """指标名/别名是否在原文里出现过（用于把 LLM 兜底的候选集缩到最小）。"""
    candidates = [spec.get("name_cn") or "", *(spec.get("aliases") or [])]
    return any(alias and alias.lower() in page_joined_lower for alias in candidates)


def _locate_quote(quote: str, normalized_pages: list[str], claimed_page: int) -> int | None:
    """在「模型声称的页码」优先找引文；找不到再全文找，找到就按真实页码纠正。

    为什么要跨页兜底：真实报告里表格会被分页切断，模型给的 page_no 经常差一页；
    如果坚持「页码必须完全正确」，会把真实存在的好引文全部丢掉（外部版式实测踩过）。
    但「全文都找不到」仍然是硬拒绝——那是编造，宁可少抽。
    """
    needle = _normalize(quote)
    if not needle:
        return None
    if 1 <= claimed_page <= len(normalized_pages) and needle in normalized_pages[claimed_page - 1]:
        return claimed_page
    for index, page_text in enumerate(normalized_pages, start=1):
        if needle in page_text:
            return index
    return None


def _to_float(value: Any) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _validate_llm_metrics(
    batch: _LlmBatch,
    pages: list[str],
    specs: list[dict[str, Any]],
    covered: set[str],
) -> list[MetricItemDraft]:
    """把模型输出过滤成可用草稿：代码合法 + 未覆盖 + 页码合法 + 引文真实存在，缺一即丢。

    「按名称去重」是必须的：指标字典有三份来源（DB 种子、规则内置表、评测集），
    同一个指标可能有两套 code（曾经 `肌酐` 在规则表里叫 creatinine、在 DB 里叫 cr），
    规则抽了前者、模型又补了后者，同一条指标就被算成 2 条 → 评测 precision 掉到 0.8。
    """
    spec_by_code = {spec["code"]: spec for spec in specs}
    covered_names = {
        spec_by_code[code].get("name_cn")
        for code in covered
        if code in spec_by_code and spec_by_code[code].get("name_cn")
    }
    normalized_pages = [_normalize(text) for text in pages]
    accepted: list[MetricItemDraft] = []
    for raw in batch.metrics:
        if not isinstance(raw, dict):
            continue
        code = str(raw.get("metric_code") or "").strip().lower()
        if code not in spec_by_code or code in covered:
            continue
        spec = spec_by_code[code]
        if spec.get("name_cn") and spec["name_cn"] in covered_names:
            # 名称已被规则覆盖：模型换了个 code 重说一遍，丢弃
            continue
        try:
            page_no = int(raw.get("page_no") or 0)
        except (TypeError, ValueError):
            page_no = 0
        quote = str(raw.get("source_quote") or "").strip()
        if not quote or len(quote) > MAX_QUOTE_CHARS:
            # 空引文/整页引文都不接受：无法定位到原文行，人工核对会被一屏文字淹没
            continue
        located = _locate_quote(quote, normalized_pages, page_no)
        if located is None:
            # 引文在全文里都找不到 = 模型在编，直接丢弃（宁可少抽，不能编）
            continue
        page_no = located
        value = _to_float(raw.get("value_num"))
        spec = spec_by_code[code]
        ref_low = _to_float(raw.get("ref_low"))
        ref_high = _to_float(raw.get("ref_high"))
        if ref_low is None:
            ref_low = spec.get("ref_low")
        if ref_high is None:
            ref_high = spec.get("ref_high")
        accepted.append(
            MetricItemDraft(
                metric_code=code,
                name_cn=str(spec.get("name_cn") or raw.get("name_cn") or code),
                value_num=value,
                unit=str(raw.get("unit") or spec.get("unit") or "").strip(),
                ref_low=ref_low,
                ref_high=ref_high,
                source_quote=quote,
                page_no=page_no,
                confidence=LLM_CONFIDENCE,
                judgment=rules.judge(value, ref_low, ref_high),
            )
        )
    return accepted


def _dedupe(items: list[MetricItemDraft]) -> list[MetricItemDraft]:
    """同一指标只保留置信度最高的一条（MetricValue 有 (revision, code) 唯一约束）。"""
    best: dict[str, MetricItemDraft] = {}
    for item in items:
        existing = best.get(item.metric_code)
        if existing is None or item.confidence > existing.confidence:
            best[item.metric_code] = item
    return list(best.values())


# ---------------------------------------------------------------------------
# trace：契约要求「模型调用后必须落 ai_trace」，但 trace 失败不能影响业务结果
# ---------------------------------------------------------------------------
def _safe_record_trace(
    db: Session | None,
    result: LLMResult,
    org_id: str | None,
    related_id: str | None,
    page_count: int,
) -> str | None:
    try:
        if db is not None:
            record_trace(db, result, task_type="report_extract", org_id=org_id,
                         related_type="exam_report", related_id=related_id)
        else:
            with SessionLocal() as session:
                record_trace(session, result, task_type="report_extract", org_id=org_id,
                             related_type="exam_report", related_id=related_id)
                session.commit()
    except Exception as exc:  # noqa: BLE001
        return f"trace 落库失败: {type(exc).__name__}（pages={page_count}）"
    return None


def _safe_trace_error(reason: str, db: Session | None, org_id: str | None,
                      related_id: str | None) -> str:
    """模型失败也要在成本看板留一行 error trace，否则「失败不计费」会掩盖问题。"""
    try:
        if db is not None:
            trace_error(db, task_type="report_extract", error_code=ErrorCode.EXTRACTION_FAILED,
                        org_id=org_id, related_type="exam_report", related_id=related_id)
        else:
            with SessionLocal() as session:
                trace_error(session, task_type="report_extract",
                            error_code=ErrorCode.EXTRACTION_FAILED, org_id=org_id,
                            related_type="exam_report", related_id=related_id)
                session.commit()
    except Exception as exc:  # noqa: BLE001
        return f"{reason} / trace 落库失败: {type(exc).__name__}"
    return reason


__all__ = [
    "LLM_CONFIDENCE",
    "extract_from_text",
    "load_metric_dict",
    "load_spec_map",
]
