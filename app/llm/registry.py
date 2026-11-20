"""模型入口：按配置选实现，全局复用同一个实例（连接池/限流都靠它）。"""
from __future__ import annotations

from functools import lru_cache

from app.core.config import settings
from app.llm.base import BaseLLM
from app.llm.fake import get_fake_llm


@lru_cache
def get_llm() -> BaseLLM:
    if settings.llm_provider.lower() == "qwen":
        from app.llm.qwen import QwenLLM

        return QwenLLM()
    return get_fake_llm()


def reset_llm() -> None:
    """测试里切换配置后调用。"""
    get_llm.cache_clear()
