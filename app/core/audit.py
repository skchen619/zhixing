"""审计日志：任何「不可逆动作」都要留痕（谁、何时、改前、改后）。"""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.models.ops import AuditLog


def log_audit(
    db: Session,
    *,
    org_id: str,
    action: str,
    object_type: str,
    object_id: str,
    actor_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> AuditLog:
    row = AuditLog(
        org_id=org_id,
        actor_id=actor_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        before_json=before,
        after_json=after,
    )
    db.add(row)
    return row
