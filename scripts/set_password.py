"""设置/重置本地账号密码（管理员运维用）。

用法：
    python scripts/set_password.py --email manager@example.com
    python scripts/set_password.py --email manager@example.com --password 'new-strong-pass'
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sqlalchemy import select  # noqa: E402

from app.core.auth import hash_password  # noqa: E402
from app.core.bootstrap import ensure_schema  # noqa: E402
from app.core.db import SessionLocal  # noqa: E402
from app.models.domain import User  # noqa: E402


def set_password(email: str, password: str) -> int:
    if len(password) < 8:
        raise SystemExit("密码至少 8 个字符")
    ensure_schema()
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None:
            raise SystemExit(f"账号不存在: {email}")
        user.password_hash = hash_password(password)
        user.session_epoch += 1  # 让旧会话立即失效
        db.commit()
        print(f"已更新 {user.email} 的密码，并注销该账号全部旧会话")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="设置/重置智行本地账号密码")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", default=None, help="不传则交互输入")
    args = parser.parse_args(argv)
    password = args.password or getpass.getpass("新密码: ")
    return set_password(args.email, password)


if __name__ == "__main__":
    raise SystemExit(main())
