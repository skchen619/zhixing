"""离线假模型：不联网、确定性输出，让骨架在没有 API Key 时也能跑测试和演示。

两个能力刻意做得「像真的」：
- embed：字符 bigram 哈希向量（中文按字，英文按词），相似文本余弦相似度确实更高，
  所以检索相关的测试不是自欺欺人。
- chat_structured：按 Pydantic schema 递归合成合法 JSON（枚举取第一个、数组给 1~3 项），
  所以「结构化输出 + 校验 + 降级」这条链路能被真实测到。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from app.core.config import settings
from app.llm.base import BaseLLM, LLMResult, approx_tokens

_ENUMS = {
    "diet": ["diet", "exercise", "sleep", "monitor"],
    "gender": ["male", "female", "unknown"],
    "judgment": ["normal", "high", "low", "unknown"],
}


def _hash_vector(text: str, dim: int) -> list[float]:
    vec = [0.0] * dim
    tokens = re.findall(r"[\u4e00-\u9fff]|[a-zA-Z]+|\d+", text.lower())
    grams = tokens + [tokens[i] + tokens[i + 1] for i in range(len(tokens) - 1)]
    for gram in grams:
        digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class FakeLLM(BaseLLM):
    provider = "fake"
    model = "fake-deterministic-v1"

    def __init__(self, dim: int | None = None) -> None:
        self.dim = dim or settings.embedding_dim

    # ---------- 文本 / 结构化
    def _chat(self, system: str, user: str) -> LLMResult:
        text = "【离线假模型】" + user.strip().splitlines()[0][:80]
        return LLMResult(text=text, input_tokens=approx_tokens(system + user),
                         output_tokens=approx_tokens(text))

    def chat_structured(self, user, schema, system="", max_retries=1):  # type: ignore[override]
        json_schema = schema.model_json_schema()
        payload = _synth(json_schema, schema.__name__, json_schema.get("$defs", {}))
        # 关键一步：把合成出来的「假引用 id」换成 prompt 里真实存在的依据，
        # 否则离线模型产出的 claim 永远通不过引用校验，演示就只剩「拒答」一条路径。
        payload = _ground_payload(payload, user)
        text = json.dumps(payload, ensure_ascii=False)
        result = self.chat(text, system)
        result.text = text
        result.output_tokens = approx_tokens(text)
        return schema.model_validate(payload), result

    # ---------- 向量
    def embed(self, texts: list[str]) -> list[list[float]]:
        return [_hash_vector(t, self.dim) for t in texts]


_EVIDENCE_ID_RE = re.compile(r"chunk_id=(chk_[0-9a-z]+)")
_EVIDENCE_LINE_RE = re.compile(r"chunk_id=chk_[0-9a-z]+[^|]*\|[^|]*\|[^|]*\|\s*(.+)")
_METRIC_CODE_RE = re.compile(r"[（(]([a-z][a-z0-9_]{1,20})[）)]")


def _ground_payload(payload: Any, prompt: str) -> Any:
    """把结构化输出里的占位引用替换成 prompt 上下文里真实存在的 chunk_id / metric_code。

    这是「离线假模型」为了能演示通而做的接地（grounding），真实模型由 prompt 约束自行给出；
    无论哪种，服务端的引用校验都照常执行——所以这里接地不接地，都不影响校验链路的可信度。
    """
    evidence_ids = list(dict.fromkeys(_EVIDENCE_ID_RE.findall(prompt or "")))
    metric_codes = list(dict.fromkeys(_METRIC_CODE_RE.findall(prompt or "")))
    snippets = [s.strip() for s in _EVIDENCE_LINE_RE.findall(prompt or "")]

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            for key, value in node.items():
                if key == "evidence_chunk_ids":
                    out[key] = evidence_ids[:2]
                elif key == "metric_refs":
                    out[key] = metric_codes[:3]
                elif key == "text" and isinstance(value, str):
                    snippet = snippets[0][:40] if snippets else ""
                    out[key] = f"参考指南建议：{snippet}" if snippet else value
                else:
                    out[key] = walk(value)
            return out
        if isinstance(node, list):
            return [walk(item) for item in node]
        return node

    return walk(payload)


def _synth(schema: dict[str, Any], title: str, defs: dict[str, Any] | None = None) -> Any:
    """按 JSON Schema 递归合成一份合法数据。

    `defs` 必须一路透传：`$defs` 只出现在根 schema 上，嵌套结构里的 `$ref` 只能靠它解析，
    否则数组元素会被当成字符串（曾经在这里踩过：claims 变成 ["ClaimOut", "ClaimOut"]）。
    """
    defs = defs or schema.get("$defs", {})
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        return _synth(defs.get(name, {}), name, defs)

    if "anyOf" in schema:
        for option in schema["anyOf"]:
            if option.get("type") != "null":
                return _synth(option, title, defs)
        return None

    stype = schema.get("type")
    if stype == "object":
        props: dict = schema.get("properties", {})
        return {key: _synth(value, key, defs) for key, value in props.items()}
    if stype == "array":
        items = schema.get("items", {})
        return [_synth(items, title, defs) for _ in range(2)]
    if "enum" in schema:
        options = schema["enum"]
        return options[0]
    if stype == "integer":
        return 1
    if stype == "number":
        return 0.9
    if stype == "boolean":
        return True
    # string
    lowered = title.lower()
    if "id" in lowered:
        return "fake_0001"
    if "text" in lowered or "detail" in lowered or "summary" in lowered:
        return "离线假模型生成的内容，用于占位。"
    return title


_FAKE_SINGLETON: FakeLLM | None = None


def get_fake_llm() -> FakeLLM:
    global _FAKE_SINGLETON
    if _FAKE_SINGLETON is None:
        _FAKE_SINGLETON = FakeLLM()
    return _FAKE_SINGLETON

