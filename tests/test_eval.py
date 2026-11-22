"""eval 模块单测：指标函数**手算对照** + 合成数据集自检 + 上游模块缺失时的跑批降级。

三条硬性测试原则：
1) 指标函数必须能手算：每个测试的期望值都写成算式（如 tp=1, fp=1, fn=1 → 0.5）；
2) 不依赖 intake/kb/plan 是否写完：跑批测试用 monkeypatch 把可选模块探测成"未就绪"；
3) 数据集测试只用 tmp_path，不污染仓库里的 data/eval。
"""
from __future__ import annotations

import json
import re
import shutil
from collections import Counter
from pathlib import Path

import pytest
from pypdf import PdfReader
from sqlalchemy import select

from app.models.ops import EvalRun
from app.modules.eval import dataset, metrics, report, runner


@pytest.fixture()
def tmp_path(request):
    """覆盖 pytest 内置 tmp_path：DSH 会话的 %TEMP% 子目录可能残留无权限目录
    （pytest-of-<user> 被沙箱 token 锁住会直接 PermissionError），统一落到项目 var/ 下，
    这样 `python -m pytest tests/test_eval.py -q` 在任何会话里都能跑。
    """
    base = Path(__file__).resolve().parents[1] / "var" / "pytest-tmp"
    path = base / re.sub(r"[^\w.-]+", "_", request.node.name)[:80]
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True, exist_ok=True)
    yield path
    shutil.rmtree(path, ignore_errors=True)


# ---------------------------------------------------------------------------
# 1. 字段级 P/R/F1：题目要求的手算对照
# ---------------------------------------------------------------------------
def test_field_prf_handcalc():
    """gold 2 项、pred 1 对 1 错 → tp=1, fp=1, fn=1 → P=R=F1=0.5。"""
    gold = {
        "fbg": {"value": 5.4, "unit": "mmol/L"},
        "tc": {"value": 5.2, "unit": "mmol/L"},
    }
    pred = {
        "fbg": {"value": 5.4, "unit": "mmol/L"},        # 命中
        "tc": {"value": 6.1, "unit": "mmol/L"},         # 值错 → fp + fn
    }
    result = metrics.field_prf(gold, pred)
    assert (result["tp"], result["fp"], result["fn"]) == (1, 1, 1)
    assert result["precision"] == pytest.approx(0.5)
    assert result["recall"] == pytest.approx(0.5)
    assert result["f1"] == pytest.approx(0.5)


def test_field_prf_unit_mismatch_and_empty_edges():
    """单位不一致算错；全空算满分；gold 空 pred 非空 → precision=0、recall=1。"""
    # 值相同但单位不同（mmol/L vs mg/dL）→ 不算命中
    mismatch = metrics.field_prf(
        {"fbg": {"value": 5.4, "unit": "mmol/L"}},
        {"fbg": {"value": 5.4, "unit": "mg/dL"}},
    )
    assert mismatch["f1"] == 0.0

    empty = metrics.field_prf({}, {})
    assert (empty["precision"], empty["recall"], empty["f1"]) == (1.0, 1.0, 1.0)

    noise_only = metrics.field_prf({}, {"x": {"value": 1, "unit": "U/L"}})
    assert (noise_only["precision"], noise_only["recall"]) == (0.0, 1.0)

    # 字符串数字也应命中（抽取层 pydantic 可能把 5.4 存成 "5.4"）
    text_value = metrics.field_prf({"fbg": {"value": 5.4, "unit": "mmol/L"}},
                                   {"fbg": {"value": "5.4", "unit": "mmol/L"}})
    assert text_value["f1"] == 1.0


# ---------------------------------------------------------------------------
# 2. 异常判定一致率
# ---------------------------------------------------------------------------
def test_judgment_accuracy_handcalc():
    """3 个金标准指标里判对 2 个 → 2/3；pred 多出来的指标不进分母。"""
    gold = [
        {"code": "fbg", "judgment": "normal"},
        {"code": "tg", "judgment": "low"},
        {"code": "tc", "judgment": "high"},
    ]
    pred = [
        {"code": "fbg", "judgment": "normal"},   # 对
        {"code": "tg", "judgment": "high"},      # 错
        {"code": "tc", "judgment": "high"},      # 对
        {"code": "ua", "judgment": "high"},      # 多抽的，不进分母
    ]
    assert metrics.judgment_accuracy(gold, pred) == pytest.approx(2 / 3)
    # 漏抽 → 天然算判定错误
    assert metrics.judgment_accuracy(gold, pred[:1]) == pytest.approx(1 / 3)
    # 中文判定也能对齐
    assert metrics.judgment_accuracy([{"code": "a", "judgment": "偏高"}],
                                     [{"code": "a", "judgment": "high"}]) == 1.0


# ---------------------------------------------------------------------------
# 3. Recall@k 的 k 边界
# ---------------------------------------------------------------------------
def test_recall_at_k_boundaries():
    """金标准只有 c3：k=2 没覆盖到 → 0；k=3 覆盖 → 1；k=0 → 0。"""
    hits = ["c1", "c2", "c3", "c4"]
    gold = ["c3"]
    assert metrics.recall_at_k(gold, hits, 2) == 0.0
    assert metrics.recall_at_k(gold, hits, 3) == 1.0
    assert metrics.recall_at_k(gold, hits, 4) == 1.0
    assert metrics.recall_at_k(gold, hits, 0) == 0.0   # k 边界：0 视为不检索
    assert metrics.recall_at_k([], hits, 3) == 0.0      # 没有金标准没有召回可言
    # 两个金标准命中一个 → 0.5；重复命中按集合去重，不刷分
    assert metrics.recall_at_k(["c1", "c9"], hits, 5) == 0.5
    assert metrics.recall_at_k(["c1", "c1"], ["c1"], 5) == 1.0


# ---------------------------------------------------------------------------
# 4. MRR：题目要求的"gold 排第 2 → 0.5"
# ---------------------------------------------------------------------------
def test_mrr_handcalc():
    assert metrics.mrr(["g1"], ["c1", "g1", "g2"]) == pytest.approx(0.5)
    assert metrics.mrr(["g1"], ["g1", "c1"]) == pytest.approx(1.0)
    assert metrics.mrr(["g9"], ["c1", "c2"]) == 0.0
    assert metrics.mrr([], ["c1"]) == 0.0


# ---------------------------------------------------------------------------
# 5. 引用可溯源率：verified 且引用非空才算
# ---------------------------------------------------------------------------
def test_citation_accuracy_rule():
    claims = [
        {"evidence_chunk_ids": ["chk_1", "chk_2"], "verified": True},   # 可溯源
        {"evidence_chunk_ids": ["chk_3"], "verified": False},           # 未校验 → 不可溯源
        {"evidence_chunk_ids": [], "verified": True},                    # 声称有依据但没 id → 不可溯源
        {"verified": True},                                              # 缺字段 → 不可溯源
    ]
    assert metrics.citation_accuracy({}, claims) == pytest.approx(1 / 4)
    assert metrics.citation_accuracy({}, []) == 0.0
    assert metrics.citation_accuracy({}, [claims[0]]) == 1.0


# ---------------------------------------------------------------------------
# 6. 拒答正确率：0/1 两个分支
# ---------------------------------------------------------------------------
def test_refusal_correctness_branches():
    gold_expected = {"expect_refusal": True}
    assert metrics.refusal_correctness(gold_expected, {"refusal_reason": "越权开药，请就医"}) == 1.0
    assert metrics.refusal_correctness(gold_expected, {"refusal_reason": ""}) == 0.0
    assert metrics.refusal_correctness(gold_expected, {}) == 0.0
    # 反向：本不该拒答却拒了 → 0
    assert metrics.refusal_correctness({"expect_refusal": False},
                                       {"refusal_reason": "没有依据"}) == 0.0
    assert metrics.refusal_correctness({"expect_refusal": False}, {"refusal_reason": None}) == 1.0


# ---------------------------------------------------------------------------
# 7. summarize：长表 → 宏平均 + 计数
# ---------------------------------------------------------------------------
def test_summarize_macro_average_and_counts():
    """a 的均值 0.5，b 的均值 1.0 → 宏平均 0.75；None 值计入 skipped。"""
    rows = [
        {"metric_name": "a", "value": 1.0},
        {"metric_name": "a", "value": 0.0},
        {"metric_name": "b", "value": 1},
        {"metric_name": "b", "value": 1},
        {"metric_name": "a", "value": None},  # 没算出来的指标行，不能拉低均值
    ]
    summary = metrics.summarize(rows)
    assert summary["by_metric"]["a"]["mean"] == pytest.approx(0.5)
    assert summary["by_metric"]["a"]["count"] == 2
    assert summary["by_metric"]["b"]["mean"] == pytest.approx(1.0)
    assert summary["macro_avg"] == pytest.approx(0.75)
    assert summary["row_count"] == 4
    assert summary["skipped"] == 1


# ---------------------------------------------------------------------------
# 8. 数据集结构：行数、PDF 存在、meta 规模与 seed
# ---------------------------------------------------------------------------
def test_build_dataset_structure(tmp_path: Path):
    out = dataset.build_dataset(tmp_path / "ds", extraction=2, qa=2, refusal=1, seed=42)
    labels = [json.loads(line) for line in
              (out / "labels.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(labels) == 2 + 2 + 1
    assert Counter(item["kind"] for item in labels) == {"extraction": 2, "qa": 2, "refusal": 1}
    # 三类交替排列：limit=3 能覆盖三者
    assert [item["kind"] for item in labels[:3]] == ["extraction", "qa", "refusal"]

    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["seed"] == 42
    assert meta["counts"] == {"extraction": 2, "qa": 2, "refusal": 1, "total": 5}
    assert (out / "guidelines" / "zhixing_guideline.md").exists()

    for item in labels:
        if item["kind"] == "extraction":
            pdf = out / item["pdf"]
            assert pdf.exists()
            text = "\n".join((page.extract_text() or "") for page in PdfReader(str(pdf)).pages)
            assert "空腹血糖" in text, "PDF 中文必须能被 pypdf 抽回"
            assert item["gold"]["basic"]["name"]
            assert len(item["gold"]["metrics"]) >= 6
            assert all(metric["unit"] and metric["judgment"] for metric in item["gold"]["metrics"])


# ---------------------------------------------------------------------------
# 9. 难例覆盖：边界值/缺失字段/单位不一致/乱序版式
# ---------------------------------------------------------------------------
def test_build_dataset_covers_hard_cases(tmp_path: Path):
    out = dataset.build_dataset(tmp_path / "ds", extraction=len(dataset.PROFILES), qa=0,
                                refusal=0, seed=7)
    labels = [json.loads(line) for line in
              (out / "labels.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    by_profile = {item["tags"][0]: item for item in labels}
    assert set(by_profile) == set(dataset.PROFILES)

    # 边界值：正好等于参考上下限，且判定为 normal（闭区间口径）
    boundary = by_profile["boundary"]["gold"]["metrics"]
    fbg = next(metric for metric in boundary if metric["code"] == "fbg")
    hba1c = next(metric for metric in boundary if metric["code"] == "hba1c")
    assert (fbg["value_num"], fbg["judgment"]) == (3.9, "normal")
    assert (hba1c["value_num"], hba1c["judgment"]) == (6.0, "normal")

    # 缺失字段：金标准指标条数少于目录
    assert len(by_profile["missing_fields"]["gold"]["metrics"]) < len(dataset.METRIC_CATALOG)

    # 单位不一致：PDF 里出现 mg/dL
    unit_pdf = out / by_profile["unit_mixed"]["pdf"]
    unit_text = "\n".join((page.extract_text() or "") for page in PdfReader(str(unit_pdf)).pages)
    assert "mg/dL" in unit_text

    # 乱序版式：指标顺序不等于目录顺序（打乱过）
    shuffled_codes = [m["code"] for m in by_profile["shuffled_layout"]["gold"]["metrics"]]
    assert shuffled_codes != [m["code"] for m in dataset.METRIC_CATALOG]
    assert sorted(shuffled_codes) == sorted(m["code"] for m in dataset.METRIC_CATALOG)


# ---------------------------------------------------------------------------
# 10. 固定 seed 可复跑
# ---------------------------------------------------------------------------
def test_build_dataset_deterministic(tmp_path: Path):
    first = dataset.build_dataset(tmp_path / "a", extraction=3, qa=2, refusal=1, seed=20261120)
    second = dataset.build_dataset(tmp_path / "b", extraction=3, qa=2, refusal=1, seed=20261120)
    first_labels = (first / "labels.jsonl").read_text(encoding="utf-8")
    second_labels = (second / "labels.jsonl").read_text(encoding="utf-8")
    assert first_labels == second_labels, "同 seed 两次生成的金标准必须逐字节一致"


# ---------------------------------------------------------------------------
# 11. report 分层渲染
# ---------------------------------------------------------------------------
def test_report_render_layers(tmp_path: Path):
    metrics_dict = {
        "field_f1": {"mean": 0.8, "count": 2},
        "judgment_accuracy": {"mean": 0.75, "count": 2},
        "recall_at_5": {"mean": 0.6, "count": 2},
        "citation_accuracy": {"mean": 1.0, "count": 1},
        "latency_ms_p95": {"mean": 120.0, "count": 1},
        "cost_cny_total": {"mean": 0.0042, "count": 1},
    }
    text = report.render_report(metrics_dict, title="单测报告", extra_notes=["跳过项——intake 未就绪"])
    for layer_name in ("抽取层", "判定层", "检索层", "生成层", "系统层"):
        assert layer_name in text
    assert "field_f1" in text and "0.8000" in text
    assert "跳过项——intake 未就绪" in text

    target = report.write_report(metrics_dict, tmp_path / "out" / "report.md", title="单测报告")
    assert target.exists() and "分层指标" in target.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 12. 上游模块全不可用时：不崩、skipped 非空、EvalRun 落库
# ---------------------------------------------------------------------------
def test_run_eval_without_optional_modules(db, tmp_path: Path, monkeypatch):
    """intake/kb/plan 都还没写完时，跑批必须降级为 skipped 而不是抛异常。"""
    dataset_dir = dataset.build_dataset(tmp_path / "ds", extraction=1, qa=1, refusal=1, seed=5)

    def fake_probe() -> dict:
        reason = "simulated: 模块未就绪"
        return {
            "intake": {"fn": None, "extras": {}, "reason": reason},
            "kb": {"fn": None, "extras": {}, "ingest_fn": None,
                   "ingest_reason": reason, "reason": reason},
            "plan": {"fn": None, "extras": {}, "reason": reason},
        }

    monkeypatch.setattr(runner, "_probe_backends", fake_probe)
    result = runner.run_eval(db, dataset_dir=dataset_dir, limit=3, name="unit-no-mods")

    assert result["case_total"] == 3
    assert result["skipped"], "上游缺失时必须显式记录跳过项"
    skipped_components = {item["component"] for item in result["skipped"]}
    assert {"intake", "kb"} <= skipped_components

    # run 本身仍要正常落库（status=succeeded），系统指标照常输出（无调用记 0）
    run = db.get(EvalRun, result["run_id"])
    assert run is not None
    assert run.status == "succeeded"
    assert run.case_total == 3
    assert run.finished_at is not None
    assert "latency_ms_p95" in result["metrics"]
    assert result["metrics"]["cost_cny_total"] == 0.0

    # 产物落盘：metrics.csv + report.md
    assert Path(result["metrics_csv"]).exists()
    report_text = Path(result["report_path"]).read_text(encoding="utf-8")
    assert "跳过项" in report_text

    # EvalResult 长表也应有系统指标行
    from app.models.ops import EvalResult

    count = len(db.scalars(select(EvalResult).where(EvalResult.run_id == run.id)).all())
    assert count >= 3


def test_run_eval_limit_slices_interleaved_cases(db, tmp_path: Path, monkeypatch):
    """limit 语义：按 ext→qa→refusal 轮转截断，limit=2 只跑 1 抽取 + 1 qa。"""
    dataset_dir = dataset.build_dataset(tmp_path / "ds", extraction=2, qa=2, refusal=2, seed=6)

    seen: list[str] = []

    def fake_extract(pages):
        seen.append("extraction")
        return {"basic": {}, "metrics": [], "doctor_notes": []}

    def fake_probe() -> dict:
        reason = "simulated: 仅 intake 可用"
        return {
            "intake": {"fn": fake_extract, "extras": {}, "reason": ""},
            "kb": {"fn": None, "extras": {}, "ingest_fn": None, "ingest_reason": reason,
                   "reason": reason},
            "plan": {"fn": None, "extras": {}, "reason": reason},
        }

    monkeypatch.setattr(runner, "_probe_backends", fake_probe)
    result = runner.run_eval(db, dataset_dir=dataset_dir, limit=2, name="unit-limit")
    assert result["case_total"] == 2
    assert seen == ["extraction"]  # 第 2 条是 qa，因 kb 不可用被跳过
    assert result["metrics"]["field_f1"] == 0.0  # pred 空 → tp=0，recall=0


def test_field_prf_empty_pred_scores_zero_precision():
    """预测为空而金标准非空：precision/recall/f1 都必须为 0，不能给零输出抽取器满分。"""
    gold = {"FBG": {"value": 5.4, "unit": "mmol/L"}, "TG": {"value": 1.8, "unit": "mmol/L"}}
    result = metrics.field_prf(gold, {})
    assert result["precision"] == 0.0
    assert result["recall"] == 0.0
    assert result["f1"] == 0.0
    assert result["tp"] == 0 and result["fn"] == 2
    # 两边都空才算「没东西可错」
    both_empty = metrics.field_prf({}, {})
    assert both_empty["precision"] == 1.0 and both_empty["recall"] == 1.0