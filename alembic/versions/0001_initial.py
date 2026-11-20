"""初始建表：一次性建齐全部 21 张业务表。

为什么用一份「大爆炸」迁移而不是按模块拆：骨架期所有表由同一份模型定义同步产出，
拆开只会让 downgrade base → upgrade head 的验证变复杂；真实演进留给 0002 之后的迁移。

两个方言差异在这里显式分支：
- SQLite 没有 pgvector，embedding 列退化为 JSON——本机零依赖才能跑通；
- PostgreSQL 上建 vector 扩展 + HNSW 索引，才有真实的向量召回能力。

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-20
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

from app.models.base import EmbeddingType

# 维度写死而不是读 settings：历史迁移必须能在「配置/模型已经改过」的未来继续可回放
EMBEDDING_DIM = 1024
HNSW_INDEX_NAME = "ix_chunk_embedding_hnsw"

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def _is_postgres() -> bool:
    """离线 --sql 模式也能判断：dialect 由 URL 决定，不需要真实连接。"""
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    # extension 必须先于建表，否则 vector 这个列类型不存在
    if _is_postgres():
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")

    op.create_table("ai_trace",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("org_id", sa.String(length=40), nullable=True),
    sa.Column("task_type", sa.String(length=40), nullable=False),
    sa.Column("provider", sa.String(length=30), nullable=False),
    sa.Column("model", sa.String(length=60), nullable=False),
    sa.Column("prompt_version", sa.String(length=20), nullable=False),
    sa.Column("input_tokens", sa.Integer(), nullable=False),
    sa.Column("output_tokens", sa.Integer(), nullable=False),
    sa.Column("cost_cny", sa.Float(), nullable=False),
    sa.Column("latency_ms", sa.Integer(), nullable=False),
    sa.Column("status", sa.String(length=20), nullable=False),
    sa.Column("error_code", sa.String(length=60), nullable=True),
    sa.Column("related_type", sa.String(length=40), nullable=True),
    sa.Column("related_id", sa.String(length=40), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_index(op.f("ix_ai_trace_org_id"), "ai_trace", ["org_id"], unique=False)
    op.create_table("audit_log",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("org_id", sa.String(length=40), nullable=False),
    sa.Column("actor_id", sa.String(length=40), nullable=True),
    sa.Column("action", sa.String(length=60), nullable=False),
    sa.Column("object_type", sa.String(length=40), nullable=False),
    sa.Column("object_id", sa.String(length=40), nullable=False),
    sa.Column("before_json", sa.JSON(), nullable=True),
    sa.Column("after_json", sa.JSON(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_index(op.f("ix_audit_log_object_id"), "audit_log", ["object_id"], unique=False)
    op.create_index(op.f("ix_audit_log_org_id"), "audit_log", ["org_id"], unique=False)
    op.create_table("eval_case",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("name", sa.String(length=120), nullable=False),
    sa.Column("kind", sa.String(length=20), nullable=False),
    sa.Column("payload_json", sa.JSON(), nullable=True),
    sa.Column("gold_json", sa.JSON(), nullable=True),
    sa.Column("tags", sa.JSON(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("name")
    )
    op.create_table("eval_run",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("name", sa.String(length=120), nullable=False),
    sa.Column("config_json", sa.JSON(), nullable=True),
    sa.Column("status", sa.String(length=20), nullable=False),
    sa.Column("case_total", sa.Integer(), nullable=False),
    sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_table("metric_dict",
    sa.Column("code", sa.String(length=40), nullable=False),
    sa.Column("name_cn", sa.String(length=60), nullable=False),
    sa.Column("unit", sa.String(length=30), nullable=False),
    sa.Column("category", sa.String(length=30), nullable=False),
    sa.Column("ref_low", sa.Float(), nullable=True),
    sa.Column("ref_high", sa.Float(), nullable=True),
    sa.Column("rule_version", sa.String(length=20), nullable=False),
    sa.Column("is_active", sa.Boolean(), nullable=False),
    sa.Column("display_order", sa.Integer(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint("code")
    )
    op.create_table("org",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("name", sa.String(length=120), nullable=False),
    sa.Column("slug", sa.String(length=60), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("slug")
    )
    op.create_table("app_user",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("org_id", sa.String(length=40), nullable=False),
    sa.Column("email", sa.String(length=160), nullable=False),
    sa.Column("name", sa.String(length=60), nullable=False),
    sa.Column("role", sa.String(length=30), nullable=False),
    sa.Column("is_active", sa.Boolean(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["org_id"], ["org.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("org_id", "email", name="uq_user_org_email")
    )
    op.create_index(op.f("ix_app_user_org_id"), "app_user", ["org_id"], unique=False)
    op.create_table("customer",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("org_id", sa.String(length=40), nullable=False),
    sa.Column("name", sa.String(length=60), nullable=False),
    sa.Column("gender", sa.String(length=10), nullable=False),
    sa.Column("birth_date", sa.Date(), nullable=True),
    sa.Column("phone_masked", sa.String(length=30), nullable=True),
    sa.Column("external_id", sa.String(length=80), nullable=True),
    sa.Column("source_system", sa.String(length=40), nullable=False),
    sa.Column("note", sa.Text(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["org_id"], ["org.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("org_id", "source_system", "external_id", name="uq_customer_external")
    )
    op.create_index(op.f("ix_customer_org_id"), "customer", ["org_id"], unique=False)
    op.create_index("ix_customer_org_name", "customer", ["org_id", "name"], unique=False)
    op.create_table("eval_result",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("run_id", sa.String(length=40), nullable=False),
    sa.Column("case_id", sa.String(length=40), nullable=True),
    sa.Column("metric_name", sa.String(length=60), nullable=False),
    sa.Column("value", sa.Float(), nullable=False),
    sa.Column("detail_json", sa.JSON(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["case_id"], ["eval_case.id"], ondelete="SET NULL"),
    sa.ForeignKeyConstraint(["run_id"], ["eval_run.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_index(op.f("ix_eval_result_run_id"), "eval_result", ["run_id"], unique=False)
    op.create_index("ix_eval_result_run_metric", "eval_result", ["run_id", "metric_name"], unique=False)
    op.create_table("field_mapping",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("org_id", sa.String(length=40), nullable=False),
    sa.Column("source_system", sa.String(length=40), nullable=False),
    sa.Column("external_field", sa.String(length=80), nullable=False),
    sa.Column("metric_code", sa.String(length=40), nullable=False),
    sa.Column("note", sa.String(length=200), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["metric_code"], ["metric_dict.code"], ondelete="CASCADE"),
    sa.ForeignKeyConstraint(["org_id"], ["org.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("org_id", "source_system", "external_field", name="uq_mapping_external")
    )
    op.create_index(op.f("ix_field_mapping_org_id"), "field_mapping", ["org_id"], unique=False)
    op.create_table("guideline",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("org_id", sa.String(length=40), nullable=True),
    sa.Column("title", sa.String(length=200), nullable=False),
    sa.Column("publisher", sa.String(length=160), nullable=False),
    sa.Column("version", sa.String(length=40), nullable=False),
    sa.Column("effective_date", sa.Date(), nullable=True),
    sa.Column("status", sa.String(length=20), nullable=False),
    sa.Column("source_uri", sa.String(length=300), nullable=True),
    sa.Column("chunk_count", sa.Integer(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["org_id"], ["org.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("title", "version", name="uq_guideline_title_version")
    )
    op.create_index(op.f("ix_guideline_org_id"), "guideline", ["org_id"], unique=False)
    op.create_table("job",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("org_id", sa.String(length=40), nullable=False),
    sa.Column("kind", sa.String(length=40), nullable=False),
    sa.Column("status", sa.String(length=20), nullable=False),
    sa.Column("idempotency_key", sa.String(length=120), nullable=True),
    sa.Column("payload_json", sa.JSON(), nullable=True),
    sa.Column("related_type", sa.String(length=40), nullable=True),
    sa.Column("related_id", sa.String(length=40), nullable=True),
    sa.Column("attempts", sa.Integer(), nullable=False),
    sa.Column("error_code", sa.String(length=60), nullable=True),
    sa.Column("message", sa.Text(), nullable=True),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["org_id"], ["org.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("idempotency_key")
    )
    op.create_index(op.f("ix_job_org_id"), "job", ["org_id"], unique=False)
    op.create_table("exam_report",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("org_id", sa.String(length=40), nullable=False),
    sa.Column("customer_id", sa.String(length=40), nullable=False),
    sa.Column("status", sa.String(length=30), nullable=False),
    sa.Column("file_key", sa.String(length=255), nullable=False),
    sa.Column("file_sha256", sa.String(length=64), nullable=False),
    sa.Column("report_date", sa.Date(), nullable=True),
    sa.Column("source_system", sa.String(length=40), nullable=False),
    sa.Column("external_id", sa.String(length=80), nullable=True),
    sa.Column("batch_id", sa.String(length=60), nullable=True),
    sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("page_count", sa.Integer(), nullable=True),
    sa.Column("raw_text_key", sa.String(length=255), nullable=True),
    sa.Column("effective_revision_id", sa.String(length=40), nullable=True),
    sa.Column("error_code", sa.String(length=60), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["customer_id"], ["customer.id"], ondelete="CASCADE"),
    sa.ForeignKeyConstraint(["org_id"], ["org.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("org_id", "file_sha256", name="uq_report_file_sha")
    )
    op.create_index(op.f("ix_exam_report_batch_id"), "exam_report", ["batch_id"], unique=False)
    op.create_index(op.f("ix_exam_report_customer_id"), "exam_report", ["customer_id"], unique=False)
    op.create_index(op.f("ix_exam_report_file_sha256"), "exam_report", ["file_sha256"], unique=False)
    op.create_index(op.f("ix_exam_report_org_id"), "exam_report", ["org_id"], unique=False)
    op.create_index("ix_report_customer_date", "exam_report", ["customer_id", "report_date"], unique=False)
    op.create_table("guideline_chunk",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("guideline_id", sa.String(length=40), nullable=False),
    sa.Column("seq", sa.Integer(), nullable=False),
    sa.Column("clause_no", sa.String(length=40), nullable=False),
    sa.Column("heading_path", sa.String(length=300), nullable=False),
    sa.Column("text", sa.Text(), nullable=False),
    sa.Column("char_start", sa.Integer(), nullable=False),
    sa.Column("char_end", sa.Integer(), nullable=False),
    sa.Column("token_count", sa.Integer(), nullable=False),
    sa.Column("embedding", EmbeddingType(EMBEDDING_DIM), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["guideline_id"], ["guideline.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("guideline_id", "seq", name="uq_chunk_seq")
    )
    op.create_index(op.f("ix_guideline_chunk_guideline_id"), "guideline_chunk", ["guideline_id"], unique=False)
    op.create_table("job_stage",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("job_id", sa.String(length=40), nullable=False),
    sa.Column("name", sa.String(length=60), nullable=False),
    sa.Column("seq", sa.Integer(), nullable=False),
    sa.Column("status", sa.String(length=20), nullable=False),
    sa.Column("checkpoint_json", sa.JSON(), nullable=True),
    sa.Column("attempts", sa.Integer(), nullable=False),
    sa.Column("error_code", sa.String(length=60), nullable=True),
    sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["job_id"], ["job.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("job_id", "name", name="uq_stage_name")
    )
    op.create_index(op.f("ix_job_stage_job_id"), "job_stage", ["job_id"], unique=False)
    op.create_table("exam_revision",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("report_id", sa.String(length=40), nullable=False),
    sa.Column("rev_no", sa.Integer(), nullable=False),
    sa.Column("status", sa.String(length=20), nullable=False),
    sa.Column("created_by", sa.String(length=40), nullable=True),
    sa.Column("confirmed_by", sa.String(length=40), nullable=True),
    sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("snapshot_json", sa.JSON(), nullable=True),
    sa.Column("extractor_version", sa.String(length=40), nullable=False),
    sa.Column("note", sa.Text(), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["report_id"], ["exam_report.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("report_id", "rev_no", name="uq_revision_no")
    )
    op.create_index(op.f("ix_exam_revision_report_id"), "exam_revision", ["report_id"], unique=False)
    op.create_table("doctor_note",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("revision_id", sa.String(length=40), nullable=False),
    sa.Column("text", sa.Text(), nullable=False),
    sa.Column("page_no", sa.Integer(), nullable=True),
    sa.Column("confirmed", sa.Boolean(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["revision_id"], ["exam_revision.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_index(op.f("ix_doctor_note_revision_id"), "doctor_note", ["revision_id"], unique=False)
    op.create_table("metric_value",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("revision_id", sa.String(length=40), nullable=False),
    sa.Column("metric_code", sa.String(length=40), nullable=False),
    sa.Column("name_cn", sa.String(length=60), nullable=False),
    sa.Column("value_num", sa.Float(), nullable=True),
    sa.Column("value_text", sa.String(length=60), nullable=True),
    sa.Column("unit", sa.String(length=30), nullable=False),
    sa.Column("ref_low", sa.Float(), nullable=True),
    sa.Column("ref_high", sa.Float(), nullable=True),
    sa.Column("judgment", sa.String(length=20), nullable=False),
    sa.Column("source_quote", sa.Text(), nullable=True),
    sa.Column("page_no", sa.Integer(), nullable=True),
    sa.Column("confidence", sa.Float(), nullable=False),
    sa.Column("review_status", sa.String(length=20), nullable=False),
    sa.Column("reviewed_by", sa.String(length=40), nullable=True),
    sa.Column("row_version", sa.Integer(), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["revision_id"], ["exam_revision.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("revision_id", "metric_code", name="uq_metric_per_revision")
    )
    op.create_index("ix_metric_revision_judgment", "metric_value", ["revision_id", "judgment"], unique=False)
    op.create_index(op.f("ix_metric_value_revision_id"), "metric_value", ["revision_id"], unique=False)
    op.create_table("plan",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("org_id", sa.String(length=40), nullable=False),
    sa.Column("customer_id", sa.String(length=40), nullable=False),
    sa.Column("revision_id", sa.String(length=40), nullable=False),
    sa.Column("guideline_ids", sa.JSON(), nullable=True),
    sa.Column("status", sa.String(length=20), nullable=False),
    sa.Column("start_date", sa.Date(), nullable=True),
    sa.Column("summary", sa.Text(), nullable=True),
    sa.Column("refusal_reason", sa.Text(), nullable=True),
    sa.Column("snapshot_json", sa.JSON(), nullable=True),
    sa.Column("approved_by", sa.String(length=40), nullable=True),
    sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
    sa.Column("prompt_version", sa.String(length=20), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["customer_id"], ["customer.id"], ondelete="CASCADE"),
    sa.ForeignKeyConstraint(["org_id"], ["org.id"], ondelete="CASCADE"),
    sa.ForeignKeyConstraint(["revision_id"], ["exam_revision.id"], ondelete="RESTRICT"),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_index(op.f("ix_plan_customer_id"), "plan", ["customer_id"], unique=False)
    op.create_index("ix_plan_customer_status", "plan", ["customer_id", "status"], unique=False)
    op.create_index(op.f("ix_plan_org_id"), "plan", ["org_id"], unique=False)
    op.create_table("claim",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("plan_id", sa.String(length=40), nullable=False),
    sa.Column("seq", sa.Integer(), nullable=False),
    sa.Column("domain", sa.String(length=30), nullable=False),
    sa.Column("text", sa.Text(), nullable=False),
    sa.Column("evidence_chunk_ids", sa.JSON(), nullable=True),
    sa.Column("metric_refs", sa.JSON(), nullable=True),
    sa.Column("status", sa.String(length=20), nullable=False),
    sa.Column("min_similarity", sa.Float(), nullable=True),
    sa.Column("reject_reason", sa.String(length=120), nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["plan_id"], ["plan.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id")
    )
    op.create_index(op.f("ix_claim_plan_id"), "claim", ["plan_id"], unique=False)
    op.create_table("plan_task",
    sa.Column("id", sa.String(length=40), nullable=False),
    sa.Column("plan_id", sa.String(length=40), nullable=False),
    sa.Column("week_no", sa.Integer(), nullable=False),
    sa.Column("day_no", sa.Integer(), nullable=False),
    sa.Column("scheduled_date", sa.Date(), nullable=True),
    sa.Column("domain", sa.String(length=30), nullable=False),
    sa.Column("title", sa.String(length=160), nullable=False),
    sa.Column("detail", sa.Text(), nullable=True),
    sa.Column("metric_codes", sa.JSON(), nullable=True),
    sa.Column("claim_id", sa.String(length=40), nullable=True),
    sa.Column("status", sa.String(length=20), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(["claim_id"], ["claim.id"], ondelete="SET NULL"),
    sa.ForeignKeyConstraint(["plan_id"], ["plan.id"], ondelete="CASCADE"),
    sa.PrimaryKeyConstraint("id"),
    sa.UniqueConstraint("plan_id", "week_no", "day_no", name="uq_task_slot")
    )
    op.create_index(op.f("ix_plan_task_plan_id"), "plan_task", ["plan_id"], unique=False)

    # HNSW（余弦距离）对增量写入更友好，适合「指南陆续入库 + 语料规模不大」的形态
    if _is_postgres():
        op.execute(
            f"CREATE INDEX {HNSW_INDEX_NAME} ON guideline_chunk "
            "USING hnsw (embedding vector_cosine_ops)"
        )


def downgrade() -> None:
    # 逆序显式 drop：历史迁移要能独立回放，不能依赖 drop_all 的隐式顺序
    # pgvector extension 故意不删——同一实例上可能有别的库在用
    op.drop_index(op.f("ix_plan_task_plan_id"), table_name="plan_task")
    op.drop_table("plan_task")
    op.drop_index(op.f("ix_claim_plan_id"), table_name="claim")
    op.drop_table("claim")
    op.drop_index(op.f("ix_plan_org_id"), table_name="plan")
    op.drop_index("ix_plan_customer_status", table_name="plan")
    op.drop_index(op.f("ix_plan_customer_id"), table_name="plan")
    op.drop_table("plan")
    op.drop_index(op.f("ix_metric_value_revision_id"), table_name="metric_value")
    op.drop_index("ix_metric_revision_judgment", table_name="metric_value")
    op.drop_table("metric_value")
    op.drop_index(op.f("ix_doctor_note_revision_id"), table_name="doctor_note")
    op.drop_table("doctor_note")
    op.drop_index(op.f("ix_exam_revision_report_id"), table_name="exam_revision")
    op.drop_table("exam_revision")
    op.drop_index(op.f("ix_job_stage_job_id"), table_name="job_stage")
    op.drop_table("job_stage")
    op.drop_index(op.f("ix_guideline_chunk_guideline_id"), table_name="guideline_chunk")
    op.drop_table("guideline_chunk")
    op.drop_index("ix_report_customer_date", table_name="exam_report")
    op.drop_index(op.f("ix_exam_report_org_id"), table_name="exam_report")
    op.drop_index(op.f("ix_exam_report_file_sha256"), table_name="exam_report")
    op.drop_index(op.f("ix_exam_report_customer_id"), table_name="exam_report")
    op.drop_index(op.f("ix_exam_report_batch_id"), table_name="exam_report")
    op.drop_table("exam_report")
    op.drop_index(op.f("ix_job_org_id"), table_name="job")
    op.drop_table("job")
    op.drop_index(op.f("ix_guideline_org_id"), table_name="guideline")
    op.drop_table("guideline")
    op.drop_index(op.f("ix_field_mapping_org_id"), table_name="field_mapping")
    op.drop_table("field_mapping")
    op.drop_index("ix_eval_result_run_metric", table_name="eval_result")
    op.drop_index(op.f("ix_eval_result_run_id"), table_name="eval_result")
    op.drop_table("eval_result")
    op.drop_index("ix_customer_org_name", table_name="customer")
    op.drop_index(op.f("ix_customer_org_id"), table_name="customer")
    op.drop_table("customer")
    op.drop_index(op.f("ix_app_user_org_id"), table_name="app_user")
    op.drop_table("app_user")
    op.drop_table("org")
    op.drop_table("metric_dict")
    op.drop_table("eval_run")
    op.drop_table("eval_case")
    op.drop_index(op.f("ix_audit_log_org_id"), table_name="audit_log")
    op.drop_index(op.f("ix_audit_log_object_id"), table_name="audit_log")
    op.drop_table("audit_log")
    op.drop_index(op.f("ix_ai_trace_org_id"), table_name="ai_trace")
    op.drop_table("ai_trace")
