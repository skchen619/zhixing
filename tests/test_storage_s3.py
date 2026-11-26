"""S3Storage（T2）：假 client 单测（不需要真 MinIO/boto3），加一条业务链路透明性测试。"""
from __future__ import annotations

import hashlib
import io
import sys
import uuid

import pytest

from app.core import storage_s3
from app.core.config import settings
from app.core.storage import get_storage, reset_storage


class FakeNotFound(Exception):
    response = {"Error": {"Code": "404", "Message": "Not Found"}}


class FakeS3:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.puts: list[tuple[str, str]] = []
        self.bucket_ok = True

    def put_object(self, *, Bucket: str, Key: str, Body: bytes, ContentType: str) -> dict:
        self.objects[Key] = Body
        self.puts.append((Key, ContentType))
        return {}

    def get_object(self, *, Bucket: str, Key: str) -> dict:
        if Key not in self.objects:
            raise FakeNotFound(Key)
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, *, Bucket: str, Key: str) -> dict:
        if Key not in self.objects:
            raise FakeNotFound(Key)
        return {}

    def delete_object(self, *, Bucket: str, Key: str) -> dict:
        self.objects.pop(Key, None)
        return {}

    def head_bucket(self, *, Bucket: str) -> dict:
        if not self.bucket_ok:
            raise FakeNotFound("bucket missing")
        return {}


@pytest.fixture(autouse=True)
def _reset():
    reset_storage()
    yield
    reset_storage()


def test_s3_key_matches_local_and_content_type():
    client = FakeS3()
    backend = storage_s3.S3Storage(client=client, bucket="zhixing-test")
    data = b"%PDF-1.4 s3 demo"

    key = backend.save_bytes(data, prefix="reports", filename="report.PDF")

    digest = hashlib.sha256(data).hexdigest()
    assert key == f"reports/{digest[:2]}/{digest}.pdf", "S3 key 必须与本地一致，迁移才能 1:1"
    assert client.puts[-1] == (key, "application/pdf")
    assert backend.read_bytes(key) == data
    assert backend.exists(key)
    # 同 key 重复 put 是幂等覆盖
    assert backend.save_bytes(data, prefix="reports", filename="report.pdf") == key


def test_s3_exists_false_for_missing_and_delete_works():
    client = FakeS3()
    backend = storage_s3.S3Storage(client=client, bucket="zhixing-test")
    key = backend.save_bytes(b"x", prefix="rawtext", filename="a.json")

    assert not backend.exists("rawtext/nope.json")
    backend.delete(key)
    assert not backend.exists(key)


def test_s3_health_ok_and_error():
    client = FakeS3()
    backend = storage_s3.S3Storage(client=client, bucket="zhixing-test")
    assert backend.health() == "ok"

    client.bucket_ok = False
    assert backend.health().startswith("error:")


def test_s3_without_boto3_gives_actionable_error(monkeypatch):
    # 先配好 endpoint + 凭据，才会走到 boto3 导入分支（否则先报 endpoint/凭据缺失）
    monkeypatch.setattr(settings, "s3_endpoint_url", "http://127.0.0.1:9000")
    monkeypatch.setattr(settings, "s3_access_key", "ak")
    monkeypatch.setattr(settings, "s3_secret_key", "sk")
    monkeypatch.setitem(sys.modules, "boto3", None)

    with pytest.raises(RuntimeError) as excinfo:
        storage_s3.S3Storage()

    assert "boto3" in str(excinfo.value)


def test_s3_requires_endpoint_unless_aws_default_allowed(monkeypatch):
    monkeypatch.setattr(settings, "s3_endpoint_url", "")
    monkeypatch.setattr(settings, "s3_allow_aws_default", False)

    with pytest.raises(RuntimeError) as excinfo:
        storage_s3.S3Storage()
    assert "S3_ENDPOINT_URL" in str(excinfo.value)

    monkeypatch.setattr(settings, "s3_allow_aws_default", True)
    monkeypatch.setitem(sys.modules, "boto3", None)
    with pytest.raises(RuntimeError) as excinfo2:
        storage_s3.S3Storage()
    assert "boto3" in str(excinfo2.value)


def test_ensure_bucket_creates_missing_bucket():
    client = FakeS3()
    client.bucket_ok = False
    client.created = []  # type: ignore[attr-defined]

    def create_bucket(*, Bucket: str) -> dict:
        client.created.append(Bucket)  # type: ignore[attr-defined]
        client.bucket_ok = True
        return {}

    client.create_bucket = create_bucket  # type: ignore[attr-defined]
    backend = storage_s3.S3Storage(client=client, bucket="zhixing-new")

    backend.ensure_bucket()

    assert client.created == ["zhixing-new"]  # type: ignore[attr-defined]
    assert backend.health() == "ok"


def test_get_storage_selects_s3_provider(monkeypatch):
    fake_client = FakeS3()

    class FakeS3Storage:
        backend = "s3"

        def __init__(self) -> None:
            self.client = fake_client

    monkeypatch.setattr(settings, "storage_provider", "s3")
    monkeypatch.setattr(storage_s3, "S3Storage", FakeS3Storage)

    backend = get_storage()

    assert backend.backend == "s3"


def test_business_chain_uses_storage_abstraction(monkeypatch, db, org_id):
    """上传→解析→原件读取整条链路在 S3 假 client 下可跑，说明业务层对后端透明。"""
    from test_intake import REPORT_TEXT, _render_pdf

    from app.modules.intake import common, lifecycle, pipeline, reads
    from app.modules.intake import service as intake

    client = FakeS3()
    backend = storage_s3.S3Storage(client=client, bucket="zhixing-test")
    monkeypatch.setattr(lifecycle, "get_storage", lambda: backend)
    monkeypatch.setattr(reads, "get_storage", lambda: backend)
    monkeypatch.setattr(common, "get_storage", lambda: backend)
    monkeypatch.setattr(pipeline, "get_storage", lambda: backend)

    report, _job, created = intake.create_report(
        db, org_id=org_id, customer_id=None, filename="s3-chain.pdf",
        data=_render_pdf(REPORT_TEXT + f"\n备注 {uuid.uuid4().hex}"), report_date=None,
    )
    db.commit()
    assert created
    assert client.objects, "原件/原始文本应写进对象存储"

    data, filename = intake.open_original(db, report.id, org_id=org_id, actor_id="usr_test")
    assert data.startswith(b"%PDF")
    assert filename.endswith(".pdf")

def test_migrate_dry_run_counts_without_uploading(tmp_path):
    from app.core.storage import LocalStorage
    from scripts.migrate_storage_to_s3 import migrate

    local = LocalStorage(root=tmp_path / "storage")
    local.save_bytes(b"a", prefix="reports", filename="a.pdf")
    local.save_bytes(b"b", prefix="rawtext", filename="b.json")

    stats = migrate(tmp_path / "storage", backend=None, dry_run=True)

    assert stats["total"] == 2
    assert stats["uploaded"] == 0


def test_migrate_uploads_by_key_and_is_idempotent(tmp_path):
    from app.core.storage import LocalStorage
    from app.core.storage_s3 import S3Storage
    from scripts.migrate_storage_to_s3 import migrate

    local = LocalStorage(root=tmp_path / "storage")
    key_pdf = local.save_bytes(b"%PDF-1.4 migrate", prefix="reports", filename="m.pdf")
    key_json = local.save_bytes(b"{}", prefix="rawtext", filename="m.json")

    fake_client = FakeS3()
    backend = S3Storage(client=fake_client, bucket="zhixing-test")
    stats = migrate(tmp_path / "storage", backend, dry_run=False, verify=True)

    assert stats["uploaded"] == 2
    assert stats["verified"] == 2
    assert set(fake_client.objects) == {key_pdf, key_json}

    again = migrate(tmp_path / "storage", backend, dry_run=False, verify=True)
    assert again["uploaded"] == 0
    assert again["skipped"] == 2
    assert again["verified"] == 2
def test_migrate_refuses_unknown_files_before_uploading(tmp_path):
    """目录里混进 .env/dev.db 这类杂项时必须中止，不能先传进桶再失败。"""
    from app.core.storage import LocalStorage
    from app.core.storage_s3 import S3Storage
    from scripts.migrate_storage_to_s3 import migrate

    local = LocalStorage(root=tmp_path / "storage")
    local.save_bytes(b"%PDF-1.4 ok", prefix="reports", filename="ok.pdf")
    (tmp_path / "storage" / ".env").write_text("SECRET=1", encoding="utf-8")

    fake_client = FakeS3()
    backend = S3Storage(client=fake_client, bucket="zhixing-test")
    stats = migrate(tmp_path / "storage", backend, dry_run=False, verify=True)

    assert stats["invalid"] == 1
    assert stats["uploaded"] == 0
    assert fake_client.objects == {}, "校验不通过时不能上传任何对象"


def test_migrate_verify_mismatch_counts_failed(tmp_path):
    """--verify 发现目标内容不一致时必须算失败（不能静默 exit 0）。"""
    from app.core.storage import LocalStorage
    from scripts.migrate_storage_to_s3 import migrate

    local = LocalStorage(root=tmp_path / "storage")
    local.save_bytes(b"%PDF-1.4 verify", prefix="reports", filename="v.pdf")

    class AlwaysExistsBackend:
        def exists(self, key: str) -> bool:
            return True

        def read_bytes(self, key: str) -> bytes:
            return b"tampered"

    stats = migrate(tmp_path / "storage", AlwaysExistsBackend(), dry_run=False, verify=True)

    assert stats["skipped"] == 1
    assert stats["failed"] == 1
    assert stats["verified"] == 0
def test_s3_endpoint_requires_explicit_credentials(monkeypatch):
    """配了 MinIO endpoint 却空 AK/SK：不能静默回落 AWS 默认凭据链。"""
    monkeypatch.setattr(settings, "s3_endpoint_url", "http://127.0.0.1:9000")
    monkeypatch.setattr(settings, "s3_access_key", "")
    monkeypatch.setattr(settings, "s3_secret_key", "")

    with pytest.raises(RuntimeError) as excinfo:
        storage_s3.S3Storage()
    assert "S3_ACCESS_KEY" in str(excinfo.value)


def test_s3_tls_follows_endpoint_scheme(monkeypatch):
    """TLS 由 endpoint 协议决定：http 本地 MinIO 不明文假装加密，https 线上必须加密。"""
    captured: dict[str, object] = {}

    class FakeBoto3:
        @staticmethod
        def client(*args, **kwargs):  # noqa: ANN002, ANN003
            captured.update(kwargs)
            return FakeS3()

    class FakeConfig:
        def __init__(self, **kwargs):  # noqa: ANN003
            captured.update(kwargs)

    fake_botocore = type(sys)("botocore")
    fake_botocore_config = type(sys)("botocore.config")
    fake_botocore_config.Config = FakeConfig

    monkeypatch.setitem(sys.modules, "boto3", FakeBoto3)
    monkeypatch.setitem(sys.modules, "botocore", fake_botocore)
    monkeypatch.setitem(sys.modules, "botocore.config", fake_botocore_config)
    monkeypatch.setattr(settings, "s3_access_key", "ak")
    monkeypatch.setattr(settings, "s3_secret_key", "sk")

    monkeypatch.setattr(settings, "s3_endpoint_url", "http://127.0.0.1:9000")
    storage_s3.S3Storage()
    assert captured["use_ssl"] is False

    monkeypatch.setattr(settings, "s3_endpoint_url", "https://minio.example.com")
    storage_s3.S3Storage()
    assert captured["use_ssl"] is True


def test_settings_repr_hides_s3_secret(monkeypatch):
    """Settings 的 repr 不能出现密钥明文（异常/调试打印时最容易泄漏）。"""
    monkeypatch.setattr(settings, "s3_secret_key", "super-secret-value")

    assert "super-secret-value" not in repr(settings)
def test_migrate_accepts_unicode_suffix(tmp_path):
    """业务 key 的扩展名可能是中文（如「扫描版」），迁移不能因此整体中止。"""
    from app.core.storage import LocalStorage
    from app.core.storage_s3 import S3Storage
    from scripts.migrate_storage_to_s3 import migrate

    local = LocalStorage(root=tmp_path / "storage")
    key = local.save_bytes(b"data", prefix="reports", filename="报告.扫描版")
    assert key.endswith(".扫描版")

    fake_client = FakeS3()
    backend = S3Storage(client=fake_client, bucket="zhixing-test")
    stats = migrate(tmp_path / "storage", backend, dry_run=False, verify=True)

    assert stats["invalid"] == 0
    assert stats["uploaded"] == 1
    assert key in fake_client.objects