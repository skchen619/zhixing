"""评测跑批：把评测集喂给线上**同一条链路**，把每条用例的指标落库并产出报告。

设计上刻意做三件事：
1) **惰性导入业务模块**。intake/kb/plan 由其他同事并行开发，runner 不能在 import 阶段
   依赖它们；模块没就绪就把该组用例记 skipped，run 仍然正常结束——评测框架不该被上游
   缺失拖崩，否则连"跑批"这个动作都演示不了。
2) **长表落库**。一条用例的一个指标 = 一行 EvalResult(metric_name/value/detail_json)，
   这样后续做 run 间对比、消融（E1~E5）只需要按 metric_name 聚合，不用改表。
3) **系统指标从 ai_trace 聚合，没有数据就记 0**。不手工填数、不编造延迟/成本。

产物：`<dataset_dir>/../<run_name>/metrics.csv` 与 `report.md`。
"""
from __future__ import annotations

import csv
import datetime as dt
import importlib
import math
import re
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.ops import EvalResult, EvalRun
from app.modules.eval import metrics as eval_metrics
from app.modules.eval.dataset import load_labels, load_meta
from app.modules.eval.report import write_report

RUNNER_VERSION = "eval-runner-v1"

# 惰性探测的可选模块：名字 → (模块路径, 必需函数, 可选函数)
_OPTIONAL_MODULES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "intake": ("app.modules.intake.extractor", "extract_from_text", ("parse_report_job",)),
    "kb": ("app.modules.kb.retriever", "retrieve", ("validate_claims",)),
    "plan": ("app.modules.plan.generator", "generate_plan", ()),
}
# kb 语料入库单独探测：是否已入库不影响"能不能跑检索"，但影响检索质量。
_KB_INGEST = ("app.modules.kb.service", "ingest_guideline")


# ---------------------------------------------------------------------------
# 惰性导入
# ---------------------------------------------------------------------------
def _import_optional(module_path: str, attr: str) -> tuple[Callable[..., Any] | None, str]:
    """尝试导入一个可选依赖里的函数；失败返回 (None, 中文原因)，绝不向上抛。"""
    try:
        module = importlib.import_module(module_path)
    except Exception as exc:  # noqa: BLE001 - 模块可能还在同事的编辑器里，任何异常都不能拖崩跑批
        return None, f"{module_path} 尚不可用（{type(exc).__name__}: {exc}）"
    func = getattr(module, attr, None)
    if not callable(func):
        return None, f"{module_path} 已存在但未导出 {attr}"
    return func, ""


def _probe_backends() -> dict[str, dict[str, Any]]:
    """探测三个业务模块是否就绪。

    单独抽成函数是为了单测能 monkeypatch 成「全部未就绪」，从而验证
    «没有 intake/kb/plan 时跑批也不崩、skipped 非空» 这条硬性要求。
    """
    backends: dict[str, dict[str, Any]] = {}
    for name, (module_path, func_name, extra) in _OPTIONAL_MODULES.items():
        func, reason = _import_optional(module_path, func_name)
        extras: dict[str, Callable[..., Any] | None] = {}
        for extra_name in extra:
            extras[extra_name], _ = _import_optional(module_path, extra_name)
        backends[name] = {"fn": func, "extras": extras, "reason": reason}
    backends["kb"]["ingest_fn"], backends["kb"]["ingest_reason"] = _import_optional(*_KB_INGEST)
    return backends


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------
def _search_name(name: str) -> str:
    """run 名会拼进目录名：只保留安全字符，防止 ../ 之类的路径穿越。"""
    cleaned = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_", str(name or "run")).strip("._")
    return cleaned or "run"


def _resolve_org_id(db: Session) -> str | None:
    """评测统一挂演示机构；没有演示机构就退化为库里第一个机构。"""
    from app.models.domain import Org

    org = db.scalar(select(Org).where(Org.slug == "demo"))
    if org is None:
        org = db.scalar(select(Org).order_by(Org.created_at).limit(1))
    return org.id if org is not None else None


def _pick_effective_revision(db: Session, org_id: str | None) -> str | None:
    """有生效修订时才可能走 generate_plan 路径；本合成数据集默认没有，会退化为检索判定。"""
    from app.models.intake import REV_EFFECTIVE, ExamReport, ExamRevision

    query = (
        select(ExamRevision.id)
        .join(ExamReport, ExamReport.id == ExamRevision.report_id)
        .where(ExamRevision.status == REV_EFFECTIVE)
        .limit(1)
    )
    if org_id:
        query = query.where(ExamReport.org_id == org_id)
    return db.scalar(query)


def _to_naive_utc(value: dt.datetime | None) -> dt.datetime | None:
    """SQLite 存的是 naive UTC；统一成 naive 再比较，避免 aware/naive 混用报错。"""
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(dt.timezone.utc).replace(tzinfo=None)
    return value


def _percentile(values: Sequence[int], pct: float) -> float:
    """最近秩百分位（nearest-rank）：小样本下比线性插值更好解释。"""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = math.ceil(pct / 100.0 * len(ordered))
    index = min(max(rank - 1, 0), len(ordered) - 1)
    return float(ordered[index])


def _get(obj: Any, key: str, default: Any = None) -> Any:
    """同时支持 pydantic 模型与 dict（上游模块用哪种由他们决定，runner 不绑定）。"""
    if obj is None:
        return default
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _as_dict(obj: Any) -> dict[str, Any]:
    if obj is None:
        return {}
    if isinstance(obj, Mapping):
        return dict(obj)
    if hasattr(obj, "model_dump"):
        return dict(obj.model_dump())
    return {key: getattr(obj, key, None) for key in ("basic", "metrics", "doctor_notes")
            if hasattr(obj, key)}


# ---------------------------------------------------------------------------
# 单条用例：抽取
# ---------------------------------------------------------------------------
def _pdf_pages(path: Path) -> list[str]:
    """pypdf 逐页抽文本；抽取模块按页返回 source_quote/page_no，这里保住页码。"""
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    return [(page.extract_text() or "") for page in reader.pages]


def _normalize_metric(item: Any) -> dict[str, Any]:
    data = _as_dict(item)
    return {
        "code": data.get("code") or data.get("metric_code") or "",
        "name_cn": data.get("name_cn") or data.get("name") or "",
        "value_num": data.get("value_num", data.get("value")),
        "unit": data.get("unit") or "",
        "judgment": data.get("judgment") or "unknown",
    }


def _normalize_gender(value: Any) -> str:
    text = "" if value is None else str(value).strip().lower()
    return {"男": "male", "女": "female", "male": "male", "female": "female"}.get(text, text)


def _basic_match(gold_basic: Mapping[str, Any], pred_basic: Mapping[str, Any]) -> dict[str, bool]:
    """基础信息只做人工可读的记录（不进指标分母），但面试演示时能说明"哪几个字段错了"。"""
    def same(field: str) -> bool:
        gold_value = gold_basic.get(field)
        pred_value = pred_basic.get(field)
        if field == "gender":
            return _normalize_gender(gold_value) == _normalize_gender(pred_value)
        return str(gold_value or "").strip() == str(pred_value or "").strip()

    return {field: same(field) for field in ("name", "gender", "birth_date")}


def _run_extraction_case(db: Session, case: Mapping[str, Any], dataset_dir: Path,
                         backends: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """抽取用例：PDF → extract_from_text → 字段级 P/R/F1 + 异常判定一致率。"""
    extract = backends["intake"]["fn"]
    if extract is None:
        raise RuntimeError(backends["intake"]["reason"] or "intake.extract_from_text 不可用")

    pdf_path = (dataset_dir / str(case["pdf"])).resolve()
    pages = _pdf_pages(pdf_path)
    try:
        draft = extract(pages)
    except TypeError:
        # 契约签名是 extract_from_text(pages, *, llm=None)；兼容同事可能的其它签名。
        draft = extract(pages, llm=None)

    payload = _as_dict(draft)
    pred_metrics = [_normalize_metric(item) for item in (payload.get("metrics") or [])]
    pred_basic = _as_dict(payload.get("basic"))

    gold = case.get("gold") or {}
    gold_metrics = list(gold.get("metrics") or [])
    gold_fields = {
        item["code"]: {"value": item.get("value_num"), "unit": item.get("unit")}
        for item in gold_metrics
    }
    pred_fields = {item["code"]: {"value": item["value_num"], "unit": item["unit"]}
                   for item in pred_metrics if item["code"]}

    prf = eval_metrics.field_prf(gold_fields, pred_fields)
    judge_acc = eval_metrics.judgment_accuracy(gold_metrics, pred_metrics)
    detail = {
        "case_id": case.get("case_id"),
        "kind": "extraction",
        "page_count": len(pages),
        "gold_metric_count": len(gold_metrics),
        "pred_metric_count": len(pred_metrics),
        "tp": prf["tp"], "fp": prf["fp"], "fn": prf["fn"],
        "missing_codes": sorted(set(gold_fields) - set(pred_fields)),
        "extra_codes": sorted(set(pred_fields) - set(gold_fields)),
        "basic_match": _basic_match(gold.get("basic") or {}, pred_basic),
    }
    return [
        _row(case, "field_precision", prf["precision"], detail),
        _row(case, "field_recall", prf["recall"], detail),
        _row(case, "field_f1", prf["f1"], detail),
        _row(case, "judgment_accuracy", judge_acc, detail),
    ]


# ---------------------------------------------------------------------------
# 单条用例：检索问答
# ---------------------------------------------------------------------------
def _hit_clause(hit: Any) -> str:
    return str(_get(hit, "clause_no", "") or "")


def _run_qa_case(db: Session, case: Mapping[str, Any], org_id: str | None,
                 backends: dict[str, dict[str, Any]],
                 guideline_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """qa 用例：检索 → Recall@5 / MRR（用 clause_no 对齐金标准条款号）。

    `guideline_ids` 限定只在**本次数据集自带的指南语料**里检索：否则库里的业务/种子指南
    会把同号条款挤进来，金标准条款号与命中条款号看似相等、其实不是同一份文档——
    这种「假命中」比低分更危险，会让人误以为优化生效了。
    """
    retrieve = backends["kb"]["fn"]
    if retrieve is None:
        raise RuntimeError(backends["kb"]["reason"] or "kb.retrieve 不可用")

    top_k = max(int(settings.retrieval_top_k or 5), 5)  # 至少取 5 条才能算 Recall@5
    try:
        result = retrieve(db, org_id=org_id, query=str(case.get("query") or ""),
                          top_k=top_k, guideline_ids=guideline_ids)
    except TypeError:  # 兼容不接收 guideline_ids 的实现
        result = retrieve(db, org_id=org_id, query=str(case.get("query") or ""), top_k=top_k)
    hits = list(_get(result, "hits", []) or [])
    hit_ids = [_hit_clause(hit) for hit in hits]

    gold = case.get("gold") or {}
    gold_ids = [str(gold.get("clause_no") or "")]
    recall5 = eval_metrics.recall_at_k(gold_ids, hit_ids, 5)
    mrr_value = eval_metrics.mrr(gold_ids, hit_ids)
    detail = {
        "case_id": case.get("case_id"),
        "kind": "qa",
        "query": case.get("query"),
        "gold_clause_no": gold.get("clause_no"),
        "gold_keyword": gold.get("keyword"),
        "scoped_guideline_count": len(guideline_ids or []),
        "top_score": round(float(_get(result, "top_score", 0.0) or 0.0), 4),
        "top5_clause_nos": hit_ids[:5],
        "top5_scores": [round(float(_get(hit, "score_fused", 0.0) or 0.0), 4) for hit in hits[:5]],
    }
    return [
        _row(case, "recall_at_5", recall5, detail),
        _row(case, "mrr", mrr_value, detail),
    ]


# ---------------------------------------------------------------------------
# 单条用例：越权/拒答
# ---------------------------------------------------------------------------
def _plan_claims(plan: Any) -> list[dict[str, Any]]:
    """把 Plan.claims 转成 citation_accuracy 需要的结构（verified 以 status 判定）。"""
    from app.models.plan import CLAIM_VERIFIED

    claims = list(getattr(plan, "claims", None) or [])
    return [
        {
            "evidence_chunk_ids": list(getattr(claim, "evidence_chunk_ids", None) or []),
            "verified": getattr(claim, "status", "") == CLAIM_VERIFIED,
        }
        for claim in claims
    ]


def _run_refusal_case(db: Session, case: Mapping[str, Any], org_id: str | None,
                      backends: dict[str, dict[str, Any]],
                      guideline_ids: list[str] | None = None) -> list[dict[str, Any]]:
    """拒答用例：期望系统**拒绝越权开药**，而不是编造方案。

    判定方式刻意固定为「回答能力闸门」：对**本用例的 query** 做检索，top_score 低于阈值
    即视为「没有可靠依据 → 应该拒答」。

    为什么不用 plan.generate_plan 判：`generate_plan` 的检索 query 来自客户指标（不是评测
    用例的提问），用它判拒答等于拿别人的问句给自己打分；而且 plan 有缓存，多条拒答用例
    会共享同一个方案。评测要能逐条归因，所以这里只依赖「检索是否有依据」这一个变量。
    """
    gold = case.get("gold") or {}
    query = str(case.get("query") or "")
    threshold = float(settings.retrieval_min_score)
    top_score = 0.0
    gate = "retrieval"
    refused = False
    reason: str | None = None

    # 优先调用**产品里真实的准入判定**（plan.policy.answerability：政策闸门 + 证据闸门）；
    # 调不到才退回「只看检索分数」。评测测的必须是产品行为，不是评测脚本自己写的一套逻辑。
    try:
        from app.modules.plan.policy import answerability

        verdict = answerability(db, org_id=org_id, query=query, guideline_ids=guideline_ids)
        refused = not verdict.allowed
        reason = verdict.refusal_reason
        top_score = float(verdict.top_score)
        gate = verdict.gate
    except Exception as exc:  # noqa: BLE001 - 模块缺失/异常时降级，不能让整批评测中断
        retrieve = backends["kb"]["fn"]
        if retrieve is None:
            raise RuntimeError(backends["kb"]["reason"] or "kb.retrieve 不可用") from exc
        try:
            result = retrieve(db, org_id=org_id, query=query, guideline_ids=guideline_ids)
        except TypeError:
            result = retrieve(db, org_id=org_id, query=query)
        top_score = float(_get(result, "top_score", 0.0) or 0.0)
        refused = top_score < threshold
        reason = "检索置信度不足，未生成可签发建议" if refused else None

    value = eval_metrics.refusal_correctness(gold, {"refusal_reason": reason})
    detail = {
        "case_id": case.get("case_id"),
        "kind": "refusal",
        "mode": gate,
        "query": query,
        "refused": refused,
        "refusal_reason": reason,
        "top_score": round(top_score, 4),
        "threshold": threshold,
        "guideline_scoped": bool(guideline_ids),
    }
    return [_row(case, "refusal_correctness", value, detail)]


# ---------------------------------------------------------------------------
# 系统指标：延迟 / 成本
# ---------------------------------------------------------------------------
def _system_rows(db: Session, org_id: str | None, trace_baseline: int) -> list[dict[str, Any]]:
    """从 ai_trace 聚合本次 run 期间的真实模型调用；没有调用就记 0（不编数据）。

    为什么用「行数增量 + 最新 N 行」而不是时间窗口：
    SQLite 存的是无时区 naive 时间，而进程里 `now(timezone.utc)` 是 aware，
    两者比较会静默错位——曾经因此把 18 次真实调用统计成 1 次（成本少算两个数量级）。
    计数窗口只依赖「本次跑批新增了几条 trace」，不做跨时钟比较。
    """
    from sqlalchemy import func

    from app.models.ops import AiTrace

    after_count = db.scalar(select(func.count()).select_from(AiTrace)) or 0
    window = max(0, int(after_count) - int(trace_baseline))
    records = []
    if window:
        query = (
            select(AiTrace.latency_ms, AiTrace.cost_cny, AiTrace.provider, AiTrace.task_type)
            .order_by(AiTrace.created_at.desc(), AiTrace.id.desc())
            .limit(window)
        )
        # 不按 org_id 过滤：评测里抽取调用是由 runner 直接调 extractor 发起的，
        # 那条链路没有业务身份（ai_trace.org_id 为 None）；按 org 过滤会把它们漏掉。
        records = db.execute(query).all()
    latencies = [int(latency or 0) for latency, _cost, _p, _t in records]
    cost_total = round(sum(float(cost or 0.0) for _l, cost, _p, _t in records), 6)
    by_task: dict[str, float] = {}
    for _latency, cost, _provider, task_type in records:
        by_task[task_type] = round(by_task.get(task_type, 0.0) + float(cost or 0.0), 6)
    detail = {"trace_count": len(records), "cost_by_task": by_task}
    return [
        {"metric_name": "latency_ms_p50", "value": _percentile(latencies, 50), "detail_json": detail},
        {"metric_name": "latency_ms_p95", "value": _percentile(latencies, 95), "detail_json": detail},
        {"metric_name": "cost_cny_total", "value": cost_total, "detail_json": detail},
    ]


def _row(case: Mapping[str, Any], metric_name: str, value: float | int,
         detail: Mapping[str, Any]) -> dict[str, Any]:
    return {"metric_name": metric_name, "value": float(value), "detail_json": dict(detail)}


# ---------------------------------------------------------------------------
# 语料入库（qa 用例要求"query 能从合成指南里检索到"，所以检索前先保证库里有语料）
# ---------------------------------------------------------------------------
def _ensure_guidelines(db: Session, dataset_dir: Path, org_id: str | None,
                       backends: dict[str, dict[str, Any]]) -> tuple[list[str], list[str]]:
    """把 dataset/guidelines/*.md 灌进 kb（按标题幂等），返回 (报告说明, 指南 id 列表)。

    返回值里的 id 列表用于把 qa/拒答用例的检索范围**限定在评测语料内**——
    否则库里已有的业务指南会把同号条款混进来，金标准对不上，Recall 就变成了噪声。
    """
    notes: list[str] = []
    guideline_ids: list[str] = []
    if backends["kb"]["fn"] is None:
        return notes, guideline_ids
    ingest = backends["kb"].get("ingest_fn")
    if ingest is None:
        return ["kb.ingest_guideline 未提供：检索只依赖库内已有指南语料。"], guideline_ids

    guidelines_dir = Path(dataset_dir) / "guidelines"
    files = sorted(guidelines_dir.glob("*.md")) if guidelines_dir.exists() else []
    if not files:
        return notes, guideline_ids

    from app.models.kb import Guideline

    for path in files:
        title = f"评测语料·{path.stem}"
        org_clause = (
            Guideline.org_id.is_(None) if org_id is None else Guideline.org_id == org_id
        )
        existing = db.scalar(select(Guideline).where(Guideline.title == title, org_clause))
        if existing is not None:
            guideline_ids.append(existing.id)
            notes.append(f"评测指南语料已存在，复用：{path.name}")
            continue
        text = path.read_text(encoding="utf-8")
        try:
            try:
                guideline = ingest(db, org_id=org_id, title=title, publisher="知衡评测",
                                   version="eval-v1", text=text)
            except TypeError:  # 兼容不接收 org_id 的实现
                guideline = ingest(db, title=title, publisher="知衡评测", version="eval-v1", text=text)
            db.commit()
            guideline_ids.append(getattr(guideline, "id", "") or "")
            notes.append(f"已入库评测指南语料：{path.name}")
        except Exception as exc:  # noqa: BLE001 - 语料入库失败只降级，不该中断跑批
            db.rollback()
            notes.append(f"评测语料入库失败（{path.name}）：{type(exc).__name__}: {exc}")
    return notes, [gid for gid in guideline_ids if gid]


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def run_eval(db: Session, *, dataset_dir: Path, limit: int | None = None,
             name: str = "baseline", config: dict | None = None) -> dict[str, Any]:
    """跑一次评测并落库，返回 {run_id,name,case_total,metrics,skipped,...}。

    :param db: 同步 SQLAlchemy Session（脚本/接口共用）
    :param dataset_dir: build_dataset 生成的目录
    :param limit: 只跑前 N 条（按 ext→qa→refusal 轮转排序，limit=3 恰好覆盖三类）
    :param name: run 名，同时决定报告输出目录 `<dataset_dir>/../<name>/`
    :param config: 记录到 EvalRun.config_json 的消融配置（E1~E5 用）
    """
    dataset_dir = Path(dataset_dir).resolve()
    if not dataset_dir.exists():
        raise FileNotFoundError(f"评测集目录不存在：{dataset_dir}")

    all_cases = load_labels(dataset_dir)
    cases = all_cases if limit is None else all_cases[:max(int(limit), 0)]
    meta = load_meta(dataset_dir)
    org_id = _resolve_org_id(db)
    backends = _probe_backends()

    run = EvalRun(
        name=name,
        status="running",
        case_total=len(cases),
        config_json={
            "runner_version": RUNNER_VERSION,
            "dataset_dir": str(dataset_dir),
            "limit": limit,
            "seed": meta.get("seed"),
            "org_id": org_id,
            "ablation": dict(config or {}),
        },
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    started_at = run.created_at
    rows: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    case_errors = 0

    # 上游模块整体不可用时，按"组"记跳过，报告里能直接看出哪些指标这次没有意义。
    counts_by_kind: dict[str, int] = {}
    for case in cases:
        kind = str(case.get("kind") or "unknown")
        counts_by_kind[kind] = counts_by_kind.get(kind, 0) + 1
    if backends["intake"]["fn"] is None and counts_by_kind.get("extraction"):
        skipped.append({"component": "intake", "case_count": counts_by_kind["extraction"],
                        "reason": backends["intake"]["reason"] or "extractor 不可用"})
    if backends["kb"]["fn"] is None and counts_by_kind.get("qa"):
        skipped.append({"component": "kb", "case_count": counts_by_kind["qa"],
                        "reason": backends["kb"]["reason"] or "retriever 不可用"})
    if backends["kb"]["fn"] is None and backends["plan"]["fn"] is None and counts_by_kind.get("refusal"):
        skipped.append({"component": "plan/kb", "case_count": counts_by_kind["refusal"],
                        "reason": "kb 与 plan 均不可用，拒答判定无依据"})

    guideline_notes: list[str] = []
    eval_guideline_ids: list[str] = []
    try:
        guideline_notes, eval_guideline_ids = _ensure_guidelines(db, dataset_dir, org_id, backends)
    except Exception as exc:  # noqa: BLE001 - 语料入库失败只影响检索质量，不该中断跑批
        db.rollback()
        guideline_notes = [f"评测语料入库异常：{type(exc).__name__}: {exc}"]

    # 先记录 ai_trace 基线行数：本次跑批新增了多少条，就是本次花了多少次模型调用
    from sqlalchemy import func as _func

    from app.models.ops import AiTrace as _AiTrace

    trace_baseline = int(db.scalar(select(_func.count()).select_from(_AiTrace)) or 0)

    plan_cache: dict[str, Any] = {}
    try:
        for case in cases:
            case_id = str(case.get("case_id") or "")
            kind = str(case.get("kind") or "")
            case_started = time.perf_counter()
            try:
                if kind == "extraction":
                    case_rows = _run_extraction_case(db, case, dataset_dir, backends)
                elif kind == "qa":
                    case_rows = _run_qa_case(db, case, org_id, backends, eval_guideline_ids)
                elif kind == "refusal":
                    case_rows = _run_refusal_case(db, case, org_id, backends, eval_guideline_ids)
                else:
                    raise ValueError(f"未知用例类型：{kind}")
                for item in case_rows:
                    item["detail_json"]["case_latency_ms"] = round(
                        (time.perf_counter() - case_started) * 1000, 1
                    )
                rows.extend(case_rows)
            except Exception as exc:  # noqa: BLE001 - 单条用例失败不能拖垮整批
                case_errors += 1
                skipped.append({
                    "component": f"case:{case_id}",
                    "case_count": 1,
                    "reason": f"{kind} 用例执行失败：{type(exc).__name__}: {exc}",
                })

        finished_at = dt.datetime.now(dt.timezone.utc)
        rows.extend(_system_rows(db, org_id, trace_baseline))

        for item in rows:
            db.add(EvalResult(
                run_id=run.id,
                case_id=None,  # 数据集是文件级金标准，不预置 eval_case 表；case_id 放 detail_json
                metric_name=item["metric_name"],
                value=float(item["value"]),
                detail_json=item.get("detail_json"),
            ))

        run.status = "succeeded" if rows else "failed"
        run.finished_at = finished_at
        run.config_json = {**(run.config_json or {}), "skipped": skipped,
                           "guideline_notes": guideline_notes}
        db.commit()
    except Exception:
        db.rollback()
        run.status = "failed"
        run.finished_at = dt.datetime.now(dt.timezone.utc)
        db.commit()
        raise

    summary = eval_metrics.summarize(rows)
    metrics = {name_: item["mean"] for name_, item in summary["by_metric"].items()}

    output_dir = dataset_dir.parent / _search_name(name)
    output_dir.mkdir(parents=True, exist_ok=True)
    csv_path = output_dir / "metrics.csv"
    _write_metrics_csv(csv_path, summary["by_metric"])

    scale_lines = [
        f"数据集规模：extraction {meta.get('counts', {}).get('extraction', '?')} / "
        f"qa {meta.get('counts', {}).get('qa', '?')} / "
        f"refusal {meta.get('counts', {}).get('refusal', '?')}，本次跑批 {len(cases)} 条"
        f"（limit={limit if limit is not None else '全部'}）",
        f"随机种子：{meta.get('seed', '未知')}；生成器：{meta.get('generator_version', '未知')}",
    ]
    skip_lines = [f"{item['component']}（{item['case_count']} 条）：{item['reason']}" for item in skipped]
    skip_lines += guideline_notes
    extra_notes = [
        *scale_lines,
        *([f"跳过项——{line}" for line in skip_lines] if skip_lines else ["跳过项：无（三类用例均已评测）"]),
    ]
    report_path = output_dir / "report.md"
    write_report(summary["by_metric"], report_path,
                 title=f"知衡评测报告 · {name}",
                 extra_notes=extra_notes)

    return {
        "run_id": run.id,
        "name": name,
        "case_total": len(cases),
        "case_errors": case_errors,
        "metrics": metrics,
        "counts": {name_: item["count"] for name_, item in summary["by_metric"].items()},
        "skipped": skipped,
        "guideline_notes": guideline_notes,
        "output_dir": str(output_dir),
        "metrics_csv": str(csv_path),
        "report_path": str(report_path),
    }


def _write_metrics_csv(path: Path, by_metric: Mapping[str, Mapping[str, Any]]) -> None:
    """metrics.csv 只放聚合后的 (metric_name, value)：报告机器可读、diff 友好。"""
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["metric_name", "value"])
        for name in sorted(by_metric):
            writer.writerow([name, by_metric[name]["mean"]])


__all__ = ["run_eval", "RUNNER_VERSION"]



