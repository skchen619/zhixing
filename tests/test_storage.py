"""存储抽象（T1）：本地后端行为、provider 工厂、健康检查 provider-aware。"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from app.core import storage as storage_module
from app.core.config import settings
from app.core.storage import LocalStorage, get_storage, reset_storage


@pytest.fixture(autouse=True)
def _reset_storage_singleton():
    reset_storage()
    yield
    reset_storage()


def test_local_storage_save_read_and_sha_key(tmp_path: Path):
    backend = LocalStorage(root=tmp_path / "storage")
    data = b"%PDF-1.4 demo"

    key = backend.save_bytes(data, prefix="reports", filename="report.PDF")

    import hashlib

    digest = hashlib.sha256(data).hexdigest()
    assert key == f"reports/{digest[:2]}/{digest}.pdf"
    assert backend.exists(key)
    assert backend.read_bytes(key) == data
    # 同内容重复保存是幂等的：key 相同、不重复写
    assert backend.save_bytes(data, prefix="reports", filename="report.pdf") == key


def test_local_storage_delete_and_health(tmp_path: Path):
    root = tmp_path / "storage"
    backend = LocalStorage(root=root)
    key = backend.save_bytes(b"x", prefix="rawtext", filename="a.json")

    assert backend.health() == "ok"
    backend.delete(key)
    assert not backend.exists(key)

    shutil.rmtree(root)
    assert backend.health() == "missing"


def test_get_storage_defaults_to_local(monkeypatch):
    monkeypatch.setattr(settings, "storage_provider", "local")

    backend = get_storage()

    assert backend.backend == "local"


def test_get_storage_rejects_unknown_provider(monkeypatch):
    monkeypatch.setattr(settings, "storage_provider", "ftp")

    with pytest.raises(RuntimeError) as excinfo:
        get_storage()
    assert "ftp" in str(excinfo.value)


def test_health_endpoint_reports_storage_health(monkeypatch, client):
    class BrokenStorage:
        backend = "local"

        def health(self) -> str:
            return "error: boom"

    import app.main as app_main

    monkeypatch.setattr(app_main, "get_storage", lambda: BrokenStorage())

    response = client.get("/health/deps")

    assert response.status_code == 200
    assert response.json()["checks"]["storage"] == "error: boom"

def test_tests_force_local_storage_provider():
    """.env 切成 s3 后测试也不能打真对象存储：conftest 固定 STORAGE_PROVIDER=local。"""
    assert settings.storage_provider == "local"