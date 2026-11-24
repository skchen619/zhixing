"""eval 模块路由：触发跑批 / 查历史 / 看报告。

接口说明（挂载在 /api/v1/eval 下）：
    POST /runs              同步跑一次评测，返回 run_id 与指标摘要
    GET  /runs              历史 run 列表（默认最近 20 次）
    GET  /runs/{id}/report  按 run 聚合的指标明细（从 EvalResult 长表还原）

骨架期刻意用同步跑批：评测是低频运维动作，跑几百条用例也就几秒，
不值得为它引入 Celery/Redis 那套异步设施（生产化时再把 run_eval 包成 job 即可）。
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_role
from app.core.config import PROJECT_ROOT
from app.core.errors import AppError, ErrorCode
from app.core.roles import ROLE_ADMIN
from app.models.domain import User
from app.models.ops import EvalResult, EvalRun
from app.modules.eval import metrics as eval_metrics
from app.modules.eval.runner import run_eval

router = APIRouter()


class RunCreate(BaseModel):
    """触发跑批的请求体。dataset_dir 支持相对项目根（如 data/eval/base）。"""

    dataset_dir: str = Field(..., description="build_dataset 生成的目录，如 data/eval/base")
    limit: int | None = Field(default=None, ge=0, description="只跑前 N 条，用于快速冒烟")
    name: str = Field(default="baseline", description="run 名，决定报告输出目录")
    config: dict | None = Field(default=None, description="消融配置（E1~E5），原样记录到 EvalRun")


def _resolve_dataset_dir(raw: str) -> Path:
    path = Path(raw)
    return path if path.is_absolute() else (PROJECT_ROOT / path)


def _run_summary(run: EvalRun) -> dict:
    return {
        "run_id": run.id,
        "name": run.name,
        "status": run.status,
        "case_total": run.case_total,
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
        "config": (run.config_json or {}).get("ablation"),
    }


@router.post("/runs", summary="触发一次离线评测跑批（同步）")
def create_run(payload: RunCreate, db: Session = Depends(get_db),
               _user: User = Depends(require_role(ROLE_ADMIN))) -> dict:
    dataset_dir = _resolve_dataset_dir(payload.dataset_dir)
    if not (dataset_dir / "labels.jsonl").exists():
        raise AppError(
            ErrorCode.NOT_FOUND,
            f"评测集不存在或缺少 labels.jsonl：{dataset_dir}（先跑 scripts/make_eval_set.py）",
            404,
        )
    try:
        return run_eval(db, dataset_dir=dataset_dir, limit=payload.limit,
                        name=payload.name, config=payload.config)
    except FileNotFoundError as exc:
        raise AppError(ErrorCode.NOT_FOUND, str(exc), 404) from exc
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001 - 跑批异常转成业务错误码，避免 500 裸栈
        raise AppError(ErrorCode.VALIDATION_FAILED, f"评测跑批失败：{type(exc).__name__}: {exc}", 400) from exc


@router.get("/runs", summary="评测 run 列表")
def list_runs(db: Session = Depends(get_db), limit: int = 20,
              _user: User = Depends(require_role(ROLE_ADMIN))) -> dict:
    limit = max(1, min(int(limit), 100))
    runs = db.scalars(select(EvalRun).order_by(EvalRun.created_at.desc()).limit(limit)).all()
    return {"items": [_run_summary(run) for run in runs], "total": len(runs)}


@router.get("/runs/{run_id}/report", summary="评测报告（从 EvalResult 聚合）")
def get_run_report(run_id: str, db: Session = Depends(get_db),
                   _user: User = Depends(require_role(ROLE_ADMIN))) -> dict:
    run = db.get(EvalRun, run_id)
    if run is None:
        raise AppError(ErrorCode.NOT_FOUND, f"评测 run 不存在：{run_id}", 404)

    rows = db.execute(
        select(EvalResult.metric_name, EvalResult.value).where(EvalResult.run_id == run_id)
    ).all()
    summary = eval_metrics.summarize(
        [{"metric_name": name, "value": value} for name, value in rows]
    )
    config = run.config_json or {}
    return {
        "run": _run_summary(run),
        "metrics": summary["by_metric"],
        "macro_avg": summary["macro_avg"],
        "row_count": summary["row_count"],
        "skipped": config.get("skipped", []),
        "guideline_notes": config.get("guideline_notes", []),
    }


__all__ = ["router"]
