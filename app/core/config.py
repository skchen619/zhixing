"""全局配置。所有可调项都能用环境变量覆盖（见 .env.example）。"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
VAR_DIR = PROJECT_ROOT / "var"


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
    ocr_fallback_model: str = "qwen-vl-max"
    ocr_max_pages: int = 20
    ocr_dpi: int = 150  # 150 已够规则抽取；200 时单页延迟 14s、tokens 翻倍（T0 实测）
    ocr_price_per_page: float = 0.01  # 仅用于成本记账；供应商调价改这里

    # 存储
    storage_backend: str = "local"
    storage_dir: Path = Path("./var/storage")

    # 检索 / 引用校验
    retrieval_top_k: int = 5
    retrieval_min_score: float = 0.18
    citation_min_similarity: float = 0.12

    # 演示账号
    demo_org_name: str = "演示健康管理机构"
    demo_user_email: str = "manager@example.com"

    app_env: str = "dev"
    log_level: str = "INFO"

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

