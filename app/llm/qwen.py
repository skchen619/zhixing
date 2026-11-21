"""阿里云百炼（OpenAI 兼容协议）实现。

只依赖 httpx，不引 openai SDK——少一个依赖，也更容易讲清「就是两个 HTTP 接口」。
"""
from __future__ import annotations

import time

import httpx

from app.core.config import settings
from app.llm.base import BaseLLM, LLMResult, approx_tokens

# 粗略单价（元/千 token），只用于成本看板；真实价格以官方账单为准
_PRICE_IN = 0.0008
_PRICE_OUT = 0.0020
_EMBED_PRICE = 0.0005


class ModelUnavailable(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class QwenLLM(BaseLLM):
    provider = "qwen"

    def __init__(self) -> None:
        self.model = settings.chat_model
        self.embedding_model = settings.embedding_model
        self.base_url = settings.dashscope_base_url.rstrip("/")
        self.api_key = settings.dashscope_api_key
        # embedding 接口不返回 LLMResult，用这个字段把「上一次向量化的用量」带给埋点层，
        # 否则成本看板里向量化永远是 0 元（真实账单里它占比不小）。
        self.last_embed_usage: dict[str, float] = {"tokens": 0, "cost_cny": 0.0, "latency_ms": 0}
        if not self.api_key:
            raise ModelUnavailable("MODEL_UNAVAILABLE", "未配置 DASHSCOPE_API_KEY")

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"}

    def _chat(self, system: str, user: str) -> LLMResult:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": user})
        payload = {"model": self.model, "messages": messages, "temperature": 0.2, "max_tokens": 1500}
        try:
            resp = httpx.post(
                f"{self.base_url}/chat/completions", headers=self._headers(), json=payload, timeout=90
            )
        except httpx.HTTPError as exc:
            raise ModelUnavailable("MODEL_UNAVAILABLE", f"模型请求失败: {exc}") from exc
        if resp.status_code != 200:
            raise ModelUnavailable("PROVIDER_REJECTED", f"HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        usage = data.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or approx_tokens(system + user))
        output_tokens = int(usage.get("completion_tokens") or approx_tokens(text))
        return LLMResult(text=text, input_tokens=input_tokens, output_tokens=output_tokens,
                         cost_cny=input_tokens / 1000 * _PRICE_IN + output_tokens / 1000 * _PRICE_OUT)

    def embed(self, texts: list[str]) -> list[list[float]]:
        payload = {"model": self.embedding_model, "input": texts}
        started = time.perf_counter()
        try:
            resp = httpx.post(f"{self.base_url}/embeddings", headers=self._headers(), json=payload, timeout=60)
        except httpx.HTTPError as exc:
            raise ModelUnavailable("MODEL_UNAVAILABLE", f"向量化请求失败: {exc}") from exc
        if resp.status_code != 200:
            raise ModelUnavailable("PROVIDER_REJECTED", f"HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        usage = data.get("usage") or {}
        tokens = int(usage.get("total_tokens") or sum(approx_tokens(text) for text in texts))
        self.last_embed_usage = {
            "tokens": tokens,
            "cost_cny": round(tokens / 1000 * _EMBED_PRICE, 6),
            "latency_ms": int((time.perf_counter() - started) * 1000),
        }
        return [item["embedding"] for item in data["data"]]


__all__ = ["QwenLLM", "ModelUnavailable", "_EMBED_PRICE", "_PRICE_IN", "_PRICE_OUT"]

