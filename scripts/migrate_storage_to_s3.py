"""把本地 var/storage 下的对象按原 key 迁移到 S3/MinIO（T3）。

安全/操作约定：
- **不删除本地文件**：切 provider 前后都能用旧文件回滚；
- 幂等：目标已存在的对象跳过（同内容 sha key 不会再产生新对象）；
- 默认只 dry-run 打印统计；加 --apply 才真正上传；--verify 会读回并比对大小/内容；
- 凭据只从环境变量/.env 读取（S3_*），不打日志。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

# 直接 `python scripts/migrate_storage_to_s3.py` 时保证能找到 app 包（脚本不在项目根目录）
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.core.storage_s3 import S3Storage


# 与 LocalStorage/S3Storage 完全一致的 key 规则：{prefix}/{sha[:2]}/{sha}{suffix}
# 与业务 key 生成规则一致：前缀/sha2/64位sha + 扩展名（扩展名可能是中文/混合，如「报告.扫描版」）
# 不允许 ".." 或路径分隔符：迁移脚本写进桶的东西必须先证明是合法对象
KEY_RE = __import__("re").compile(
    r"^(reports|rawtext)/[0-9a-f]{2}/[0-9a-f]{64}(\.[^/\\\.\.]+)?$"
)


def iter_local_objects(root: Path) -> list[tuple[str, Path]]:
    """本地目录里所有对象（key 用相对路径，与 LocalStorage 的 key 规则一致）。"""
    if not root.exists():
        return []
    objects: list[tuple[str, Path]] = []
    for path in sorted(root.rglob("*")):
        if path.is_file():
            objects.append((path.relative_to(root).as_posix(), path))
    return objects


def validate_objects(objects: list[tuple[str, Path]]) -> list[tuple[str, Path]]:
    """先全量校验 key，避免把 .env / dev.db 这类杂项传进桶后才失败（会污染桶且难清理）。"""
    return [(key, path) for key, path in objects if not KEY_RE.match(key)]


def migrate(
    local_root: Path,
    backend: Any,
    *,
    dry_run: bool = True,
    verify: bool = False,
) -> dict[str, int]:
    stats = {"total": 0, "uploaded": 0, "skipped": 0, "verified": 0, "failed": 0, "invalid": 0}
    objects = iter_local_objects(local_root)
    stats["total"] = len(objects)
    bad = validate_objects(objects)
    if bad:
        stats["invalid"] = len(bad)
        for key, _path in bad:
            print(f"[migrate] 不是合法的存储对象（key 规则不匹配）：{key!r}", file=sys.stderr)
        print("[migrate] 目录里混入了非存储文件，已中止（不会上传任何对象）", file=sys.stderr)
        return stats
    if dry_run:
        return stats
    if hasattr(backend, "ensure_bucket"):
        backend.ensure_bucket()
    for key, path in objects:
        try:
            data = path.read_bytes()
            if backend.exists(key):
                stats["skipped"] += 1
                if verify and backend.read_bytes(key) != data:
                    stats["failed"] += 1
                    print(f"[migrate] 校验失败（目标已存在但内容不一致）：{key}", file=sys.stderr)
                elif verify:
                    stats["verified"] += 1
                continue
            # save_bytes 会用同样的 sha256 规则生成 key；这里用原 key 里的文件名保留扩展名
            saved_key = backend.save_bytes(data, prefix=key.split("/")[0], filename=Path(key).name)
            if saved_key != key:  # pragma: no cover - key 规则不一致属于代码 bug，迁移时必须炸出来
                raise RuntimeError(f"迁移 key 不一致：本地 {key} → 目标 {saved_key}")
            stats["uploaded"] += 1
            if verify and backend.read_bytes(saved_key) != data:
                stats["failed"] += 1
                print(f"[migrate] 校验失败：{key}", file=sys.stderr)
            elif verify:
                stats["verified"] += 1
        except Exception as exc:  # noqa: BLE001 - 单个对象失败不中断整体迁移
            stats["failed"] += 1
            print(f"[migrate] 失败 {key}: {type(exc).__name__}", file=sys.stderr)
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="本地存储 → S3/MinIO 迁移（不删本地文件）")
    parser.add_argument("--local-dir", type=Path, default=settings.storage_path)
    parser.add_argument("--apply", action="store_true", help="真正上传（默认 dry-run）")
    parser.add_argument("--verify", action="store_true", help="上传后读回校验内容")
    args = parser.parse_args(argv)

    backend = S3Storage()
    stats = migrate(args.local_dir, backend, dry_run=not args.apply, verify=args.verify)
    mode = "dry-run" if not args.apply else "apply"
    print(f"[migrate] {mode} local={args.local_dir} bucket={settings.s3_bucket}")
    print(f"[migrate] {stats}")
    if stats["invalid"]:
        return 2
    if stats["failed"]:
        print("[migrate] 存在失败对象，先修复再切换 provider", file=sys.stderr)
        return 1
    if not args.apply:
        print("[migrate] dry-run 结束；确认无误后加 --apply 执行")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
