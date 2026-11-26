"""开发环境一键初始化：建表 → 演示机构/用户 → 指标字典 → 示例指南。

为什么不把它挂到 app 启动钩子上：初始化有副作用（建表、灌种子），
FastAPI 的 startup 在多 worker 下会重复执行；写成显式脚本，本地、CI、演示机器都只跑一次。

用法（必须在项目根目录执行）：
    python scripts/dev_bootstrap.py            # 幂等补齐，已有数据不动
    python scripts/dev_bootstrap.py --reset    # 先清空再重建（仅 SQLite 开发库）

注意：PostgreSQL 的 schema 由 Alembic 管理，本脚本只负责补数据，
会提示先执行 `alembic upgrade head`——避免出现「create_all 建的表」和「迁移建的表」两份真相。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 以脚本方式运行时 sys.path[0] 是 scripts/，项目根不在路径里，这里补上
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import func, inspect, select  # noqa: E402

from app.core.bootstrap import (  # noqa: E402
    ensure_demo_identity,
    ensure_demo_roles,
    ensure_demo_tenant_b,
    normalize_legacy_roles,
)
from app.core.bootstrap import (  # noqa: E402
    ensure_schema as ensure_columns,
)
from app.core.config import settings  # noqa: E402
from app.core.db import SessionLocal, engine  # noqa: E402
from app.core.seed import seed_demo_guideline, seed_metric_dict  # noqa: E402
from app.models import Base, Guideline, MetricDict  # noqa: E402


def ensure_schema(reset: bool) -> None:
    """SQLite 走 create_all（零依赖起库）；PG 只提示走 alembic，不在脚本里建表。"""
    if settings.is_postgres:
        print("[i] 检测到 PostgreSQL：schema 由 alembic 管理，请先执行 `alembic upgrade head`")
        return
    if reset:
        Base.metadata.drop_all(engine)
        print("[+] 已清空 SQLite 开发库（含所有表）")
    Base.metadata.create_all(engine)
    ensure_columns()


def bootstrap(reset: bool = False) -> dict[str, int]:
    """执行初始化并返回统计信息，方便脚本输出与测试断言同一份口径。"""
    if reset and settings.is_postgres:
        raise SystemExit("[!] --reset 只支持 SQLite；PostgreSQL 请用 alembic downgrade base 后再 upgrade head")

    ensure_schema(reset)
    normalize_legacy_roles()
    org, _user = ensure_demo_identity()
    ensure_demo_roles()
    ensure_demo_tenant_b()

    with SessionLocal() as db:
        created_metrics = seed_metric_dict(db)
        guideline = seed_demo_guideline(db, org.id)
        db.commit()
        metric_total = db.scalar(select(func.count()).select_from(MetricDict)) or 0
        guideline_total = db.scalar(select(func.count()).select_from(Guideline)) or 0

    return {
        "tables": len(inspect(engine).get_table_names()),
        "metrics_created": created_metrics,
        "metrics_total": metric_total,
        "guidelines_total": guideline_total,
        "guideline_ready": 1 if guideline is not None else 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="智行 · 检后健康干预平台开发环境初始化")
    parser.add_argument("--reset", action="store_true", help="先清空再重建（仅 SQLite 开发库）")
    args = parser.parse_args(argv)

    stats = bootstrap(reset=args.reset)

    print("=" * 52)
    print(f"库中表数        : {stats['tables']}")
    print(f"指标字典        : {stats['metrics_total']} 项（本次新增 {stats['metrics_created']} 项）")
    print(f"指南            : {stats['guidelines_total']} 份")
    if not stats["guideline_ready"]:
        print("[i] kb 模块尚未就绪或指南已在库中，示例指南未重复入库；后续可重跑本脚本补齐")
    print("=" * 52)
    print("完成。下一步：uvicorn app.main:app --reload")
    if not settings.is_postgres:
        print("[i] SQLite 开发库由 create_all 建表；要验证迁移请先删除 var/dev.db 再执行 alembic upgrade head")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
