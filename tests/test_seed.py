"""种子数据自测：指标条数/分类/参考区间、幂等性、示例指南语料格式。

为什么幂等要用「两个独立会话 + 各 commit」验证，而不是同一 session 调两次：
开发期脚本每次都是新进程新会话，同 session 内不重复并不能证明重启脚本后也安全。
"""
from __future__ import annotations

import re

import pytest
import sqlalchemy as sa
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import SessionLocal
from app.core.seed import (
    DEMO_GUIDELINE_FILE,
    METRIC_CATEGORIES,
    METRIC_DEFS,
    seed_demo_guideline,
    seed_metric_dict,
)
from app.models import Base, Guideline, MetricDict


@pytest.fixture()
def seed_db():
    """独立内存库：不碰 conftest 的 test.db，条数断言才不会被别的模块的测试影响。"""
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def test_seed_demo_guideline_is_scoped_per_org(seed_db):
    """两个机构各有一份同名示例指南时，seed 不能把第二家直接跳到第一家的行。"""
    first = seed_demo_guideline(seed_db, "org_seed_a")
    seed_db.commit()
    second = seed_demo_guideline(seed_db, "org_seed_b")
    seed_db.commit()

    assert first is not None and second is not None
    assert first.id != second.id
    assert first.org_id == "org_seed_a"
    assert second.org_id == "org_seed_b"


def test_metric_defs_catalog_shape():
    assert len(METRIC_DEFS) == 24, "指标字典必须是 24 项"
    assert len({item["code"] for item in METRIC_DEFS}) == 24, "code 必须唯一（它是跨模块引用的主键）"

    assert {item["category"] for item in METRIC_DEFS} == set(METRIC_CATEGORIES)
    assert set(METRIC_CATEGORIES) == {
        "morphology", "cardiovascular", "metabolic", "liver_kidney", "ultrasound",
    }

    assert sorted(item["display_order"] for item in METRIC_DEFS) == list(range(1, 25))

    for item in METRIC_DEFS:
        assert item["name_cn"], f"{item['code']} 缺中文名"
        assert item["unit"] is not None, f"{item['code']} 缺单位"
        assert item["ref_low"] is not None and item["ref_high"] is not None, f"{item['code']} 参考区间不能为空"
        assert item["ref_low"] <= item["ref_high"], f"{item['code']} 参考区间上下限颠倒"


def test_seed_metric_dict_inserts_then_is_idempotent(seed_db):
    first = seed_metric_dict(seed_db)
    seed_db.commit()
    assert first == 24

    second = seed_metric_dict(seed_db)
    seed_db.commit()
    assert second == 0, "重复执行不应新增行"

    total = seed_db.scalar(select(func.count()).select_from(MetricDict))
    assert total == 24


def test_seeded_metric_rows_have_ranges_and_categories(seed_db):
    seed_metric_dict(seed_db)
    seed_db.commit()

    rows = {row.code: row for row in seed_db.scalars(select(MetricDict))}
    assert len(rows) == 24
    assert len({row.category for row in rows.values()}) == 5

    # 抽查几项：参考区间必须与约定一致，否则「异常判定」会整体跑偏
    assert (rows["fbg"].ref_low, rows["fbg"].ref_high) == (3.9, 6.1)
    assert (rows["tg"].ref_low, rows["tg"].ref_high) == (0.0, 1.7)
    assert (rows["bmi"].ref_low, rows["bmi"].ref_high) == (18.5, 23.9)
    assert (rows["sbp"].ref_low, rows["sbp"].ref_high) == (90.0, 139.0)
    assert (rows["dbp"].ref_low, rows["dbp"].ref_high) == (60.0, 89.0)
    assert all(row.ref_low is not None and row.ref_high is not None for row in rows.values())


def test_seed_is_idempotent_across_sessions():
    """模拟「脚本跑两遍」：每个会话独立 commit，第二遍必须零新增。"""
    with SessionLocal() as db:
        seed_metric_dict(db)
        db.commit()
    with SessionLocal() as db:
        assert seed_metric_dict(db) == 0
        db.commit()
    with SessionLocal() as db:
        total = db.scalar(select(func.count()).select_from(MetricDict))
    assert total == 24


def test_diet_guide_corpus_shape():
    """语料格式就是 kb 分片器的输入契约：标题层级、条款编号、指标名缺一不可。"""
    assert DEMO_GUIDELINE_FILE.exists(), f"缺示例指南：{DEMO_GUIDELINE_FILE}"
    text = DEMO_GUIDELINE_FILE.read_text(encoding="utf-8")
    body = text.rstrip()

    assert body.startswith("# 膳食与生活方式干预指导原则"), "一级标题必须与文档约定一致"
    assert len(re.findall(r"^## ", body, re.M)) >= 4, "至少 4 个二级标题"
    assert 300 <= len(body) <= 800, f"语料长度应在 300-800 字之间，实际 {len(body)}"

    clause_nos = [int(n) for n in re.findall(r"^第(\d+)条", body, re.M)]
    assert len(clause_nos) >= 12
    assert clause_nos == list(range(1, len(clause_nos) + 1)), "条款编号必须从 1 连续递增"

    # 便于后续检索评测：必须出现具体指标名
    for keyword in ("空腹血糖", "甘油三酯", "BMI", "收缩压"):
        assert keyword in body, f"语料缺少指标名：{keyword}"

    # 除了标题，每行都必须是「第N条 内容」——分片器按这个切
    for line in body.splitlines():
        assert line.startswith("#") or re.match(r"^第\d+条 ", line), f"不符合分片约定的行：{line}"


def test_seed_demo_guideline_is_graceful(db, org_id):
    """kb 模块可能还没写完（ImportError）或已写完：两种情况返回 None / Guideline，都不能抛。"""
    result = seed_demo_guideline(db, org_id)
    assert result is None or isinstance(result, Guideline)


def test_dev_bootstrap_script_is_idempotent():
    """直接跑脚本的核心函数（而不是 subprocess）：开发期最常见的动作就是「再跑一遍」。"""
    from scripts.dev_bootstrap import bootstrap

    first = bootstrap()
    second = bootstrap()

    assert first["tables"] == second["tables"] >= 21
    assert second["metrics_total"] == 24
    assert second["metrics_created"] == 0, "第二遍不应新增指标"
