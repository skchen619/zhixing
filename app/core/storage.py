"""文件存储抽象：默认本地目录（var/storage）；配置 STORAGE_PROVIDER=s3 时走 S3/MinIO。

为什么先抽象再换后端：
- 业务代码只依赖 save_bytes/read_bytes/exists/delete，换存储不该改上传/解析/原件接口；
- key 规则统一为 {prefix}/{sha256[:2]}/{sha256}{suffix}，两种后端 key 相同，迁移脚本才能 1:1 搬过去；
- S3 后端延迟导入 boto3：不上对象存储的环境（离线测试/演示）不需要装额外依赖。
"""
from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Protocol, runtime_checkable

from app.core.config import settings


@runtime_checkable
class Storage(Protocol):
    backend: str

    def save_bytes(self, data: bytes, *, prefix: str, filename: str) -> str: ...

    def read_bytes(self, key: str) -> bytes: ...

    def exists(self, key: str) -> bool: ...

    def delete(self, key: str) -> None: ...

    def health(self) -> str: ...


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

    def health(self) -> str:
        """本地后端：目录在就是 ok；目录被人删了要能看出来。"""
        return "ok" if self.root.exists() else "missing"


_storage: Storage | None = None


def get_storage() -> Storage:
    """按配置返回存储实例（单例）。未知 provider 直接报错，不要静默退化成本地。"""
    global _storage
    if _storage is None:
        provider = (settings.storage_provider or "local").strip().lower()
        if provider == "local":
            _storage = LocalStorage()
        elif provider == "s3":
            # 延迟导入：boto3 只在真的用 S3 时才需要装
            from app.core.storage_s3 import S3Storage

            _storage = S3Storage()
        else:
            raise RuntimeError(
                f"未知的 STORAGE_PROVIDER={settings.storage_provider!r}（只支持 local / s3）"
            )
    return _storage


def reset_storage() -> None:
    """清空单例：测试切换配置 / 进程内重建连接时使用。"""
    global _storage
    _storage = None
