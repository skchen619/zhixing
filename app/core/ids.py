"""统一 ID 生成。

ID 带业务前缀（rep_ / rev_ / plan_ …），排查问题时一眼能看出是什么对象——
这个习惯是从生产级系统里学来的，成本几乎为零。
"""
from __future__ import annotations

import secrets


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(10)}"
