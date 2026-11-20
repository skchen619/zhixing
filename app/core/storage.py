"""文件存储：默认本地目录（var/storage）；换 MinIO 只需要再写一个同接口实现。"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from app.core.config import settings


class LocalStorage:
    backend = "local"

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or settings.storage_path
        self.root.mkdir(parents=True, exist_ok=True)

    def save_bytes(self, data: bytes, *, prefix: str, filename: str) -> str:
        digest = hashlib.sha256(data).hexdigest()
        suffix = Path(filename).suffix.lower() or ".bin"
        key = f"{prefix}/{digest[:2]}/{digest}{suffix}"
        target = self.root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(data)
        return key

    def read_bytes(self, key: str) -> bytes:
        return (self.root / key).read_bytes()

    def exists(self, key: str) -> bool:
        return (self.root / key).exists()

    def local_path(self, key: str) -> Path:
        return self.root / key

    def delete(self, key: str) -> None:
        path = self.root / key
        if path.exists():
            path.unlink()
        parent = path.parent
        if parent.exists() and not any(parent.iterdir()):
            shutil.rmtree(parent, ignore_errors=True)


_storage: LocalStorage | None = None


def get_storage() -> LocalStorage:
    global _storage
    if _storage is None:
        _storage = LocalStorage()
    return _storage
