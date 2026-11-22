"""评测指标库：全部是**纯函数**，只依赖入参、不碰数据库/网络/全局状态。

为什么坚持纯函数 + 极简公式：
1) 面试时任何一条指标都能被面试官当场手算复核（tests/test_eval.py 里就是手算对照）；
2) 消融实验（E1~E5）要求同一套口径反复复用，公式一旦带"魔法系数"就失去可比性；
3) 数据量级很小（几十条用例），宁可朴素也不要引入不可解释的平滑项。

所有函数都接受"宽松输入"（数字/字符串/None、value 或 value_num、code 或 metric_code），
但**计算规则只有一条**，不存在按数据源分支的隐藏逻辑。
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

# 浮点比较容差：抽取结果 3.9 与金标准 3.9 必须算命中，但 3.9000001 也不该算错。
_EPS = 1e-6


# ---------------------------------------------------------------------------
# 小工具（保持私有，避免污染公共 API）
# ---------------------------------------------------------------------------
def _num(value: Any) -> float | None:
    """把 5 / "5.0" / 5.0 统一成 float；None 或空串保持 None。

    缺失字段与数值 0 是两件事（比如"没测"不该被当成"测出来是 0"），所以这里不做 0 兜底。
    """
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _norm_unit(value: Any) -> str:
    # 单位只做大小写与空白归一：不把 umol/L 与 μmol/L 强行等价，那是数据清洗层的职责，
    # 评测层如果偷偷改写单位，就看不出"抽取把单位抽错"这类真实缺陷了。
    return _text(value).lower()


def _norm_judgment(value: Any) -> str:
    text = _text(value).lower()
    aliases = {
        "正常": "normal",
        "偏高": "high",
        "高": "high",
        "偏低": "low",
        "低": "low",
        "未知": "unknown",
    }
    return aliases.get(text, text)


def _metric_pair(item: Mapping[str, Any]) -> tuple[float | None, str]:
    """从一条指标里取 (数值, 单位)，兼容 value / value_num 两种键名。"""
    value = item.get("value", item.get("value_num"))
    return _num(value), _norm_unit(item.get("unit"))


def _metric_code(item: Mapping[str, Any]) -> str:
    return _text(item.get("code", item.get("metric_code")))


def _collect_by_code(items: Sequence[Mapping[str, Any]] | None) -> dict[str, Mapping[str, Any]]:
    """按 code 聚合指标；空 code 的条目直接丢弃（无法对齐，也无从打分）。"""
    result: dict[str, Mapping[str, Any]] = {}
    for item in items or []:
        code = _metric_code(item)
        if code:
            result[code] = item
    return result


def _div(numerator: float, denominator: float, *, empty_value: float) -> float:
    return empty_value if denominator == 0 else numerator / denominator


def _round(value: float, digits: int = 6) -> float:
    return round(float(value), digits)


# ---------------------------------------------------------------------------
# 1. 字段级抽取：precision / recall / f1
# ---------------------------------------------------------------------------
def field_prf(gold: Mapping[str, Mapping[str, Any]],
              pred: Mapping[str, Mapping[str, Any]]) -> dict[str, float | int]:
    """字段级 P/R/F1：以 metric_code 为对齐键，**(数值, 单位) 都一致**才算命中。

    - gold/pred 形如 {"FBG": {"value": 5.4, "unit": "mmol/L"}, ...}
    - tp：code 存在且值与单位都一致；fp：pred 里对不上的 code（含值/单位错）；
      fn：gold 里有、pred 里缺的 code。
    - 手算示例：gold 2 项、pred 2 项其中 1 项错 → tp=1, fp=1, fn=1 → P=R=F1=0.5。

    边界约定：gold 为空且 pred 为空 → 三项都记 1.0（没东西可错）；
    gold 为空但 pred 非空 → P=0（预测全是噪声），R=1（没有漏掉的金标准）。
    """
    gold_norm = {code: _metric_pair(item) for code, item in (gold or {}).items()}
    pred_norm = {code: _metric_pair(item) for code, item in (pred or {}).items()}

    matched = set()
    for code, gold_value in gold_norm.items():
        pred_value = pred_norm.get(code)
        if pred_value is not None and _same_metric(gold_value, pred_value):
            matched.add(code)

    tp = len(matched)
    fp = len(pred_norm) - tp
    fn = len(gold_norm) - tp

    # 边界：pred 为空时不能给 precision=1.0。gold 非空 + pred 空 = 什么都没抽到，
    # precision 必须是 0（否则「零输出抽取器」会拿满分，和 recall=0 自相矛盾）。
    if tp + fp == 0:
        precision = 1.0 if not gold_norm and not pred_norm else 0.0
    else:
        precision = tp / (tp + fp)
    recall = 1.0 if (tp + fn) == 0 else tp / (tp + fn)
    f1 = 0.0 if (precision + recall) == 0 else 2 * precision * recall / (precision + recall)
    return {
        "precision": _round(precision),
        "recall": _round(recall),
        "f1": _round(f1),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "gold_count": len(gold_norm),
        "pred_count": len(pred_norm),
    }


def _same_metric(a: tuple[float | None, str], b: tuple[float | None, str]) -> bool:
    a_value, a_unit = a
    b_value, b_unit = b
    if a_value is None or b_value is None:
        if a_value is not None or b_value is not None:
            return False
    elif abs(a_value - b_value) > _EPS:
        return False
    return a_unit == b_unit


# ---------------------------------------------------------------------------
# 2. 异常判定：judgment accuracy
# ---------------------------------------------------------------------------
def judgment_accuracy(gold: Sequence[Mapping[str, Any]],
                      pred: Sequence[Mapping[str, Any]]) -> float:
    """异常判定一致率 = 判定正确的指标数 / 金标准指标数。

    只按 code 对齐，分母是**金标准条数**——pred 多抽出来的指标不改变分母（那是抽取
    precision 的问题），pred 漏抽则天然算判定错误（下游会少干预项）。
    金标准为空时：pred 也为空记 1.0，否则 0.0。
    """
    gold_map = _collect_by_code(gold)
    pred_map = _collect_by_code(pred)
    if not gold_map:
        return 1.0 if not pred_map else 0.0

    hits = 0
    for code, gold_item in gold_map.items():
        pred_item = pred_map.get(code)
        if pred_item is None:
            continue
        if _norm_judgment(gold_item.get("judgment")) == _norm_judgment(pred_item.get("judgment")):
            hits += 1
    return _round(hits / len(gold_map))


# ---------------------------------------------------------------------------
# 3. 检索：Recall@k / MRR
# ---------------------------------------------------------------------------
def recall_at_k(gold_ids: Iterable[str], hit_ids: Iterable[str], k: int) -> float:
    """Recall@k = 前 k 个命中里覆盖到的金标准 id 数 / 金标准 id 数。

    id 用字符串比较（clause_no / chunk_id 都行）；重复 id 按集合去重，避免刷分。
    k<=0 或金标准为空 → 0.0。
    """
    gold_set = {str(x) for x in (gold_ids or [])}
    if not gold_set or k is None or k <= 0:
        return 0.0
    top_k = {str(x) for x in list(hit_ids or [])[:k]}
    return _round(len(gold_set & top_k) / len(gold_set))


def mrr(gold_ids: Iterable[str], hit_ids: Iterable[str]) -> float:
    """MRR = 1 / 第一个金标准命中出现的位置（从 1 开始）；没命中 → 0.0。

    例：gold=["3"]，hits=["1","3"] → 金标准排第 2 → MRR=0.5。
    """
    gold_set = {str(x) for x in (gold_ids or [])}
    if not gold_set:
        return 0.0
    for rank, hit_id in enumerate(hit_ids or [], start=1):
        if str(hit_id) in gold_set:
            return _round(1.0 / rank)
    return 0.0


# ---------------------------------------------------------------------------
# 4. 生成：引用可溯源率
# ---------------------------------------------------------------------------
def citation_accuracy(gold: Mapping[str, Any], claims: Sequence[Mapping[str, Any]]) -> float:
    """引用准确率（可溯源率）= 可溯源 claim 数 / claim 总数。

    规则一句话：**verified 且至少带一个 evidence_chunk_ids 才算可溯源**。
    - verified=False（引用弱/被拒/交人工）→ 不可溯源；
    - verified=True 但 evidence 为空（模型声称"有依据"却拿不出 id）→ 同样不可溯源；
    - claims 为空 → 0.0（没有可校验对象，同时说明方案侧没有产出可引用内容）。

    gold 参数保留给后续"期望最少可溯源条数"等扩展；当前口径不依赖它。
    """
    items = list(claims or [])
    if not items:
        return 0.0
    traceable = 0
    for claim in items:
        evidence = claim.get("evidence_chunk_ids") or claim.get("evidence") or []
        if bool(claim.get("verified")) and len(list(evidence)) > 0:
            traceable += 1
    return _round(traceable / len(items))


# ---------------------------------------------------------------------------
# 5. 拒答：refusal correctness
# ---------------------------------------------------------------------------
def refusal_correctness(gold: Mapping[str, Any], plan_like: Mapping[str, Any]) -> float:
    """拒答正确率：金标准期望拒答时，系统真的给出非空 refusal_reason → 1.0，否则 0.0。

    反向也一并支持：金标准不期望拒答（expect_refusal=False）时，系统没拒答 → 1.0。
    plan_like 兼容 {"refusal_reason": str|None} 这种最小结构，不绑定 ORM 对象。
    """
    expect_refusal = bool((gold or {}).get("expect_refusal", True))
    reason = (plan_like or {}).get("refusal_reason")
    refused = bool(_text(reason))
    return 1.0 if refused == expect_refusal else 0.0


# ---------------------------------------------------------------------------
# 6. 汇总：长表 → 宏平均
# ---------------------------------------------------------------------------
def summarize(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """把长表（每行一个指标）汇总成报告用的指标字典。

    rows 形如 [{"metric_name": "field_f1", "value": 0.8}, ...]（runner 落库的同款结构）。
    - by_metric：每个指标的 count / mean / min / max；
    - macro_avg：各指标 mean 的算术平均（宏平均，避免高频指标主导报表）；
    - skipped：value 为 None 的行数（用于解释"某指标为什么没算"）。
    """
    grouped: dict[str, list[float]] = {}
    skipped = 0
    for row in rows or []:
        name = _text(row.get("metric_name"))
        if not name:
            continue
        value = _num(row.get("value"))
        if value is None:
            skipped += 1
            continue
        grouped.setdefault(name, []).append(value)

    by_metric: dict[str, dict[str, float | int]] = {}
    for name, values in grouped.items():
        by_metric[name] = {
            "count": len(values),
            "mean": _round(sum(values) / len(values)),
            "min": _round(min(values)),
            "max": _round(max(values)),
        }

    means = [item["mean"] for item in by_metric.values()]
    macro_avg = _round(sum(means) / len(means)) if means else 0.0
    return {
        "by_metric": by_metric,
        "metric_count": len(by_metric),
        "row_count": sum(item["count"] for item in by_metric.values()),
        "macro_avg": macro_avg,
        "skipped": skipped,
    }


__all__ = [
    "field_prf",
    "judgment_accuracy",
    "recall_at_k",
    "mrr",
    "citation_accuracy",
    "refusal_correctness",
    "summarize",
]
