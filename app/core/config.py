"""全局配置。所有可调项都能用环境变量覆盖（见 .env.example）。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VAR_DIR = PROJECT_ROOT / "var"
_DEFAULT_DEMO_PASSWORD = "zhixing-demo-2026"
_DEFAULT_SESSION_SECRET = "dev-insecure-session-secret-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # 数据层
    database_url: str = "sqlite:///./var/dev.db"

    # 任务执行：inline（同步，零依赖）| celery（需要 Redis）
    task_mode: str = "inline"
    redis_url: str = "redis://localhost:6379/0"
    # worker 崩溃/机器重启后，running 超过该秒数的 job 允许被重新认领（默认 1h，与 Redis visibility 同量级）
    celery_stale_after_seconds: int = Field(default=3600, gt=0)

    # 模型
    llm_provider: str = "fake"  # fake | qwen
    dashscope_api_key: str = ""
    dashscope_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    chat_model: str = "qwen-plus"
    embedding_model: str = "text-embedding-v3"
    embedding_dim: int = 1024
    prompt_version: str = "v1"

    # OCR（扫描件接入）。provider: auto（有 Key 即用 qwen）| qwen | fake | off
    ocr_provider: str = "auto"
    ocr_model: str = "qwen-vl-ocr"
    ocr_max_pages: int = 20
    ocr_dpi: int = 150  # 150 已够规则抽取；200 时单页延迟 14s、tokens 翻倍（T0 实测）
    ocr_price_per_page: float = 0.01  # 仅用于成本记账；供应商调价改这里
    ocr_max_pixels: int = 4_000_000  # 单页渲染像素上限：超大页会自适应降 DPI，防内存打爆

    # 安全 / 资源上限
    max_upload_mb: int = 20          # 上传体积上限；超过直接 413
    max_reparse_attempts: int = 2    # 失败报告自动重解析上限（重传同一文件不会无限触发付费 OCR）
    trusted_hosts: str = "127.0.0.1,localhost,testserver"  # Host 白名单，防 DNS rebinding
    allow_original_download: bool = False  # 原件默认只允许 inline 预览；生产打开下载需审批

    # 接口限流（单进程内存滑动窗口；多 worker 各自计数，分布式限流另立 feature）
    rate_limit_enabled: bool = True
    rate_limit_original_per_min: int = Field(30, gt=0)
    rate_limit_checkin_per_min: int = Field(60, gt=0)
    rate_limit_review_per_min: int = Field(60, gt=0)
    rate_limit_login_per_min: int = Field(10, gt=0)
    rate_limit_window_seconds: int = Field(60, gt=0)

    # 存储
    # 存储：local（默认，存 var/storage）| s3（MinIO/AWS/OSS 的 S3 协议端点）
    storage_provider: str = "local"
    storage_dir: Path = Path("./var/storage")
    s3_endpoint_url: str = ""
    # 凭据不进 repr/日志（文档/错误里只出现"未配置"，不出现值）
    s3_access_key: str = Field(default="", repr=False)
    s3_secret_key: str = Field(default="", repr=False)
    s3_bucket: str = "zhixing"
    s3_region: str = "us-east-1"
    s3_secure: bool = True  # 仅 AWS 默认端点模式生效；MinIO 由 endpoint scheme 决定 TLS
    # 显式允许"不配 endpoint 就当 AWS S3 默认端点"（否则 provider=s3 却没 endpoint 直接报错，避免静默连 AWS）
    s3_allow_aws_default: bool = False

    # 检索 / 引用校验
    retrieval_top_k: int = 5
    retrieval_min_score: float = 0.18
    citation_min_similarity: float = 0.12

    # 演示账号
    demo_org_name: str = "演示健康管理机构"
    demo_user_email: str = "manager@example.com"

    # 认证：session = 本地账号 + HttpOnly Cookie；demo = X-User-Email 演示；oidc = 企业 SSO
    auth_mode: str = "session"
    session_secret: str = Field(default=_DEFAULT_SESSION_SECRET, repr=False)
    session_max_age: int = Field(default=7 * 24 * 3600, gt=0)
    demo_password: str = Field(default=_DEFAULT_DEMO_PASSWORD, repr=False)
    # 生产可显式关闭演示账号 seed；本地 dev 默认开启
    seed_demo: bool = True

    # OIDC（AUTH_MODE=oidc 时必填 issuer/client_id/redirect_uri）
    oidc_issuer: str = ""
    oidc_client_id: str = ""
    oidc_client_secret: str = Field(default="", repr=False)
    oidc_redirect_uri: str = ""
    oidc_scopes: str = "openid email profile"
    oidc_provider_name: str = "企业 SSO"

    app_env: str = "dev"
    enable_api_docs: bool = True
    # 健康检查运维面令牌：空 = 仅本机/testclient；非空 = 必须带 X-Health-Token，且不进 repr/日志
    health_token: str = Field(default="", repr=False)
    log_level: str = "INFO"

    @field_validator("task_mode")
    @classmethod
    def _validate_task_mode(cls, value: str) -> str:
        value = (value or "").strip().lower()
        if value not in {"inline", "celery"}:
            raise ValueError("TASK_MODE 只支持 inline 或 celery")
        return value

    @field_validator("auth_mode")
    @classmethod
    def _validate_auth_mode(cls, value: str) -> str:
        value = (value or "").strip().lower()
        if value not in {"session", "demo", "oidc"}:
            raise ValueError("AUTH_MODE 只支持 session、demo 或 oidc")
        return value

    @field_validator("health_token")
    @classmethod
    def _validate_health_token(cls, value: str) -> str:
        value = (value or "").strip()
        if value and len(value) < 16:
            raise ValueError("HEALTH_TOKEN 至少 16 个字符（留空=仅本机可访问）")
        return value

    @model_validator(mode="after")
    def _validate_production_auth(self):
        if self.app_env.strip().lower() not in {"prod", "production"}:
            return self
        if self.auth_mode not in {"session", "oidc"}:
            raise ValueError("生产环境必须 AUTH_MODE=session 或 oidc，不能使用 demo 身份")
        if (
            self.session_secret == _DEFAULT_SESSION_SECRET
            or len(self.session_secret) < 32
            or self.session_secret.startswith(("change-me", "local-demo"))
        ):
            raise ValueError("生产环境必须设置随机 SESSION_SECRET（至少 32 字符，不能用示例占位值）")
        if self.seed_demo and self.demo_password == _DEFAULT_DEMO_PASSWORD:
            raise ValueError("生产环境 seed 演示账号时必须设置非默认 DEMO_PASSWORD")
        if self.auth_mode == "oidc":
            missing = [
                name for name in ("oidc_issuer", "oidc_client_id", "oidc_redirect_uri")
                if not getattr(self, name).strip()
            ]
            if missing:
                raise ValueError(f"OIDC 模式缺少配置: {', '.join(missing)}")
            issuer = urlparse(self.oidc_issuer)
            redirect = urlparse(self.oidc_redirect_uri)
            local = {"127.0.0.1", "localhost", "testserver"}
            if issuer.scheme != "https" and issuer.hostname not in local:
                raise ValueError("生产 OIDC_ISSUER 必须是 https://")
            if redirect.scheme != "https" and redirect.hostname not in local:
                raise ValueError("生产 OIDC_REDIRECT_URI 必须是 https://")
            if redirect.path != "/api/v1/auth/oidc/callback":
                raise ValueError("OIDC_REDIRECT_URI 路径必须是 /api/v1/auth/oidc/callback")
            if "openid" not in {scope.strip() for scope in self.oidc_scopes.split()}:
                raise ValueError("OIDC_SCOPES 必须包含 openid")
        return self

    @property
    def is_postgres(self) -> bool:
        return self.database_url.startswith("postgresql")

    @property
    def sqlalchemy_url(self) -> str:
        """把相对 sqlite 路径解析到项目根，避免启动目录不同导致建库到别处。"""
        url = self.database_url
        if url.startswith("sqlite:///./"):
            rel = url[len("sqlite:///./"):]
            target = (PROJECT_ROOT / rel).resolve()
            target.parent.mkdir(parents=True, exist_ok=True)
            return "sqlite:///" + str(target).replace("\\", "/")
        return url

    @property
    def storage_path(self) -> Path:
        path = self.storage_dir
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        path.mkdir(parents=True, exist_ok=True)
        return path


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

