"""S3Storage（T2）：S3 协议后端（MinIO/AWS/OSS 兼容）。

设计要点：
- key 规则与 LocalStorage 完全一致（迁移脚本按 key 1:1 上传）；
- boto3 延迟导入：默认 local 的离线环境不需要装；client 可注入（测试用假 client，不碰网络）；
- 私有桶：只做服务端 put/get/head/delete，不生成预签名 URL（原件访问仍走审计接口）；
- 错误信息脱敏：不打印 endpoint/凭据，只报异常类型。
"""
from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path
from typing import Any

from app.core.config import settings


class S3Storage:
    backend = "s3"

    def __init__(self, client: Any | None = None, *, bucket: str | None = None) -> None:
        self.bucket = bucket or settings.s3_bucket
        if client is not None:
            self.client = client
            return
        try:
            import boto3  # 延迟导入：不用 S3 的环境不必装
        except ImportError as exc:  # pragma: no cover - 依赖缺失分支在测试里用 monkeypatch 覆盖
            raise RuntimeError(
                "S3 存储需要安装 boto3：pip install 'zhixing[s3]'（或 pip install boto3）"
            ) from exc
        self.client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url or None,
            aws_access_key_id=settings.s3_access_key or None,
            aws_secret_access_key=settings.s3_secret_key or None,
            region_name=settings.s3_region or None,
            use_ssl=settings.s3_secure,
        )

    def save_bytes(self, data: bytes, *, prefix: str, filename: str) -> str:
        digest = hashlib.sha256(data).hexdigest()
        suffix = Path(filename).suffix.lower() or ".bin"
        key = f"{prefix}/{digest[:2]}/{digest}{suffix}"
        content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        # 同 key 幂等：内容相同重复 put 不会产生新对象（S3 语义就是覆盖，这里是同内容覆盖）
        self.client.put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type
        )
        return key

    def read_bytes(self, key: str) -> bytes:
        response = self.client.get_object(Bucket=self.bucket, Key=key)
        return response["Body"].read()

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception as exc:  # noqa: BLE001 - 404/NotFound 统一当不存在
            code = str((getattr(exc, "response", None) or {}).get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def health(self) -> str:
        try:
            self.client.head_bucket(Bucket=self.bucket)
            return "ok"
        except Exception as exc:  # noqa: BLE001 - 健康检查不抛错，只报告类型（不泄漏凭据/endpoint）
            return f"error: {type(exc).__name__}"

    def presigned_url(self, key: str, expires_in: int = 300) -> str:  # pragma: no cover
        """仅调试/运维用；业务接口不要用它（预签名 URL 会绕过审计与 org 校验）。"""
        return self.client.generate_presigned_url(
            "get_object", Params={"Bucket": self.bucket, "Key": key}, ExpiresIn=expires_in
        )
