"""ORM 基类、公共 Mixin、可移植的向量列类型。

向量列在 SQLite 下退化成 JSON，在 PostgreSQL 下生成 `vector(dim)`——
这样同一份模型/迁移既能在本机零依赖跑通，也能在 PG + pgvector 上做真实的 ANN 检索。
"""
from __future__ import annotations

import datetime as dt
import json

import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


class TimestampMixin:
    created_at: Mapped[dt.datetime] = mapped_column(sa.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[dt.datetime] = mapped_column(
        sa.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class _PgVector(sa.types.UserDefinedType):
    """不依赖 pgvector 包的最小实现：DDL 是 vector(n)，绑定值是 '[1,2,3]' 字符串。"""

    cache_ok = True

    def __init__(self, dim: int) -> None:
        self.dim = dim

    def get_col_spec(self, **kw) -> str:  # noqa: D401
        return f"vector({self.dim})"

    def bind_processor(self, dialect):
        def process(value):
            if value is None:
                return None
            if isinstance(value, str):
                return value
            return "[" + ",".join(str(float(x)) for x in value) + "]"

        return process

    def result_processor(self, dialect, coltype):
        def process(value):
            if value is None:
                return None
            if isinstance(value, str):
                return [float(x) for x in value.strip()[1:-1].split(",") if x]
            return list(value)

        return process


class EmbeddingType(sa.types.TypeDecorator):
    """向量列：PG → pgvector vector(dim)；其他方言 → JSON 数组。"""

    impl = sa.JSON
    cache_ok = True

    def __init__(self, dim: int = 1024) -> None:
        super().__init__()
        self.dim = dim

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(_PgVector(self.dim))
        return dialect.type_descriptor(sa.JSON)

    def process_bind_param(self, value, dialect):
        if value is None or dialect.name == "postgresql":
            return value
        return json.loads(json.dumps([float(x) for x in value]))

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return [float(x) for x in value]
