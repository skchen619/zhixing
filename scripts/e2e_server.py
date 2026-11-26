"""E2E 专用后端：独立 SQLite + fake 模型 + inline 任务，不碰 var/dev.db。

由 web/playwright.config.ts 的 webServer 调起；端口 8100，避免和本地开发 8000 冲突。
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT))

DB = ROOT / "var" / "e2e.db"
STORAGE = ROOT / "var" / "e2e-storage"
for suffix in ("", "-wal", "-shm"):
    stale = Path(str(DB) + suffix)
    if stale.exists():
        stale.unlink()
shutil.rmtree(STORAGE, ignore_errors=True)

os.environ["DATABASE_URL"] = "sqlite:///./var/e2e.db"
os.environ["STORAGE_DIR"] = "./var/e2e-storage"
os.environ["STORAGE_PROVIDER"] = "local"
os.environ["LLM_PROVIDER"] = "fake"
os.environ["OCR_PROVIDER"] = "fake"
os.environ["DASHSCOPE_API_KEY"] = ""
os.environ["TRUSTED_HOSTS"] = "127.0.0.1,localhost,testserver"
os.environ["TASK_MODE"] = "inline"
os.environ["APP_ENV"] = "dev"
os.environ["AUTH_MODE"] = "session"
os.environ["SESSION_SECRET"] = "e2e-only-session-secret-change-me"
os.environ["DEMO_PASSWORD"] = "zhixing-demo-2026"
os.environ["RATE_LIMIT_ENABLED"] = "false"

from scripts.dev_bootstrap import bootstrap  # noqa: E402

bootstrap(reset=True)

import uvicorn  # noqa: E402

PORT = int(os.environ.get("E2E_PORT", "8100"))
uvicorn.run("app.main:app", host="127.0.0.1", port=PORT, log_level="warning")
