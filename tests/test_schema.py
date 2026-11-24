"""schema 层自测：表是否齐全、约束是否真落库、向量列在两种方言下的形态、迁移能否回放。

为什么部分用例用独立的内存库：这里验证的是「create_all / 迁移」本身，
不该受 conftest 里 test.db 已有数据、其他模块测试的影响；内存库每次都从零开始。
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.schema import CreateTable

from app.models import Base

ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS_DIR = ROOT / "alembic" / "versions"
MIGRATION_FILES = sorted(MIGRATIONS_DIR.glob("0*.py"))

# 预期表集合写死而不是 len(metadata) —— 后者会让「漏建一张表」变成永远绿的测试
EXPECTED_TABLES = {
    "org", "app_user", "customer", "metric_dict", "field_mapping",
    "exam_report", "exam_revision", "metric_value", "doctor_note",
    "guideline", "guideline_chunk",
    "plan", "claim", "plan_task", "plan_checkin",
    "job", "job_stage",
    "ai_trace", "audit_log",
    "eval_case", "eval_run", "eval_result",
}

# 这些唯一约束是业务正确性的地基（幂等上传、修订号、指标去重……），必须真在库里
EXPECTED_UNIQUE_CONSTRAINTS = {
    "app_user": "uq_user_org_email",
    "customer": "uq_customer_external",
    "field_mapping": "uq_mapping_external",
    "exam_report": "uq_report_file_sha",
    "exam_revision": "uq_revision_no",
    "metric_value": "uq_metric_per_revision",
    "guideline": "uq_guideline_title_version",
    "guideline_chunk": "uq_chunk_seq",
    "job_stage": "uq_stage_name",
    "plan_task": "uq_task_slot",
    "plan_checkin": "uq_checkin_slot",
}


@pytest.fixture()
def memory_engine():
    engine = sa.create_engine("sqlite://")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def _load_migration(path: Path):
    """按文件路径加载迁移模块：绕开 alembic.ini，才能在测试里直接驱动 upgrade/downgrade。"""
    spec = importlib.util.spec_from_file_location(f"mig_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_all_tables_registered():
    assert set(Base.metadata.tables) == EXPECTED_TABLES
    assert len(Base.metadata.tables) == 22


def test_create_all_creates_unique_constraints(memory_engine):
    inspector = sa.inspect(memory_engine)
    assert set(inspector.get_table_names()) == EXPECTED_TABLES

    for table, constraint_name in EXPECTED_UNIQUE_CONSTRAINTS.items():
        actual = {c["name"] for c in inspector.get_unique_constraints(table)}
        assert constraint_name in actual, f"{table} 缺少唯一约束 {constraint_name}，实际={actual}"


def test_embedding_is_pgvector_on_postgres():
    ddl = str(CreateTable(Base.metadata.tables["guideline_chunk"]).compile(dialect=postgresql.dialect()))
    assert "vector(1024)" in ddl


def test_embedding_falls_back_to_json_on_sqlite():
    ddl = str(CreateTable(Base.metadata.tables["guideline_chunk"]).compile(dialect=sqlite.dialect()))
    embedding_lines = [line for line in ddl.splitlines() if "embedding" in line]
    assert embedding_lines, "DDL 里找不到 embedding 列"
    assert any("JSON" in line for line in embedding_lines)
    assert "vector" not in ddl.lower()


def test_initial_migration_declares_revision_and_covers_every_table():
    """迁移是「表清单」的第二份事实来源：模型漏改测试看不出来，迁移漏表必须拦住。

    迁移可能有多份（0001 建全部表、0002 之后增量）；这里按链式顺序把每份文件都读一遍，
    要求每张表都能在某一份升级脚本里找到建表、在某一份降级脚本里找到删表。
    """
    assert MIGRATION_FILES, "alembic/versions 下没有迁移文件"
    texts = {path.stem: path.read_text(encoding="utf-8") for path in MIGRATION_FILES}

    # 0001 的基础约束（后续增量迁移不复述，避免把清单拆散）
    base = texts["0001_initial"]
    assert 'revision: str = "0001_initial"' in base
    assert "down_revision: str | None = None" in base

    # 向量列必须走 EmbeddingType(1024)，否则 PG 方言下会退化成 JSON
    assert "from app.models.base import EmbeddingType" in base
    assert "EmbeddingType(EMBEDDING_DIM)" in base
    assert "EMBEDDING_DIM = 1024" in base

    # pgvector 相关 DDL 只在 PG 分支出现
    assert "CREATE EXTENSION IF NOT EXISTS vector" in base
    assert "USING hnsw (embedding vector_cosine_ops)" in base

    # 迁移链必须闭环：每份（除首份）的 down_revision 等于上一份的 revision
    files_in_order = sorted(MIGRATION_FILES)
    import re

    revisions = [
        re.search(r'revision: str = "([^"]+)"', texts[path.stem]).group(1)  # type: ignore[union-attr]
        for path in files_in_order
    ]
    for index, path in enumerate(files_in_order):
        match = re.search(r'down_revision: str \| None = "?([^"\n]*)', texts[path.stem])
        expected = "None" if index == 0 else revisions[index - 1]
        assert match is not None
        assert match.group(1) == expected, f"{path.name} 的 down_revision 应为 {expected}"

    compact = {name: __import__("re").sub(r"\s+", "", text) for name, text in texts.items()}
    for table in EXPECTED_TABLES:
        assert any(f'op.create_table("{table}",' in text for text in compact.values()), f"upgrade 漏建 {table}"
        assert any(f'op.drop_table("{table}")' in text for text in compact.values()), f"downgrade 漏删 {table}"


def test_migrations_upgrade_match_models_and_roll_back():
    """真的把迁移链跑一遍：全部 upgrade 后与模型零差异，全部 downgrade 后不留表。"""
    modules = [_load_migration(path) for path in sorted(MIGRATION_FILES)]
    engine = sa.create_engine("sqlite://")

    with engine.begin() as conn:
        for module in modules:
            module.op = Operations(MigrationContext.configure(conn))
            module.upgrade()

    assert set(sa.inspect(engine).get_table_names()) == EXPECTED_TABLES
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert diff == [], f"迁移与模型不一致：{diff[:5]}"

    with engine.begin() as conn:
        for module in reversed(modules):
            module.op = Operations(MigrationContext.configure(conn))
            module.downgrade()

    assert sa.inspect(engine).get_table_names() == []
    engine.dispose()


def test_ensure_stages_renumbers_when_stage_list_grows(db, org_id):
    """阶段列表从 3 段演进到 4 段时，旧 job 的阶段 seq 必须重排，不能出现重复 seq。"""
    from sqlalchemy import select

    from app.core.jobs import ensure_stages, get_or_create_job
    from app.models.ops import JobStage

    job, _ = get_or_create_job(
        db, org_id=org_id, kind="report_parse",
        idempotency_key="test:stage-renumber", related_type="exam_report",
    )
    ensure_stages(db, job, ["parse_pdf", "extract", "validate"])
    db.commit()
    ensure_stages(db, job, ["parse_pdf", "ocr", "extract", "validate"])
    db.commit()

    stages = db.scalars(
        select(JobStage).where(JobStage.job_id == job.id).order_by(JobStage.seq)
    ).all()
    seqs = [stage.seq for stage in stages]
    assert seqs == [0, 1, 2, 3], f"seq 必须唯一且连续，实际 {seqs}"
    assert [stage.name for stage in stages] == ["parse_pdf", "ocr", "extract", "validate"]