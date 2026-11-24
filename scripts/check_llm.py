"""模型连通性预检 + 检索阈值校准（换真模型前/后各跑一次）。

    # 1) 只验证 Key / 协议 / 向量维度（不碰数据库）
    python scripts/check_llm.py

    # 2) 换完真模型后，用真实向量分布重新校准两个阈值
    python scripts/check_llm.py --calibrate

为什么需要它：`fake` 与真实模型的分数量纲完全不同（文字哈希向量 vs text-embedding-v3），
直接沿用 fake 下调好的阈值，会出现「全拒答」或「全不拒答」两种极端。
这个脚本把「域内问题的最高分」与「域外问题的最高分」打出来，阈值取两者之间的中位，
是可解释、可复现的定标方式，而不是拍脑袋。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from pydantic import BaseModel, Field  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.llm.base import approx_tokens  # noqa: E402
from app.llm.registry import get_llm  # noqa: E402

# 域内：应该能检索到依据（指南里有对应条款）
IN_DOMAIN_QUERIES = [
    "空腹血糖偏高，饮食上该怎么调整",
    "甘油三酯高能吃油炸食品吗",
    "体重超标怎么减重，每周运动几次",
]
# 域外：知识库里没有依据，应该走「证据不足」拒答
# 注意：这里不放「帮我开药」类问题——那类由政策闸门（plan/policy.py）拦，与检索分数无关
OUT_OF_DOMAIN_QUERIES = [
    "帮我写一段 Python 快速排序",
    "今天上海的天气怎么样",
    "推荐一部最近上映的科幻电影",
]


class Advice(BaseModel):
    """结构化输出的最小 schema：用来验证「模型能不能按 JSON 契约作答」。"""

    title: str = Field(description="一句话结论")
    steps: list[str] = Field(default_factory=list, description="可执行建议列表")
    domain: str = Field(default="diet", description="diet / exercise / sleep / monitor 之一")


def check_chat(llm) -> bool:
    print("\n[1/3] 文本补全")
    try:
        result = llm.chat("用一句话说明什么是检后健康管理。只输出一句话。")
    except Exception as exc:  # noqa: BLE001
        print(f"  ❌ 失败：{type(exc).__name__}: {exc}")
        print("     排查：API Key 是否正确 / base_url 是否与 Key 区域一致 / 模型名是否存在")
        return False
    print(f"  ✅ provider={result.provider} model={result.model} "
          f"latency={result.latency_ms}ms tokens={result.input_tokens}/{result.output_tokens} "
          f"cost=¥{result.cost_cny:.6f}")
    print(f"     输出：{result.text[:80]}")
    return True


def check_structured(llm) -> bool:
    print("\n[2/3] 结构化输出（Pydantic 强约束）")
    prompt = (
        "请给一位空腹血糖 7.3 mmol/L 的成年人一条饮食建议。\n"
        "要求：title 一句话；steps 2-3 条可执行动作；domain 从 diet/exercise/sleep/monitor 里选。"
    )
    try:
        advice, result = llm.chat_structured(prompt, Advice)
    except Exception as exc:  # noqa: BLE001
        print(f"  ❌ 失败：{type(exc).__name__}: {exc}")
        print("     排查：模型是否支持 JSON 输出；若提示不是合法 JSON，可考虑给请求加 response_format=json_object")
        return False
    print(f"  ✅ title={advice.title!r} steps={len(advice.steps)} domain={advice.domain} "
          f"latency={result.latency_ms}ms")
    return True


def check_embedding(llm) -> bool:
    print("\n[3/3] 向量化 + 维度校验")
    try:
        vectors = llm.embed(["空腹血糖偏高", "空腹血糖偏高，饮食建议"])
    except Exception as exc:  # noqa: BLE001
        print(f"  ❌ 失败：{type(exc).__name__}: {exc}")
        print("     排查：embedding 模型名是否正确（如 text-embedding-v3）/ 是否开通该模型")
        return False
    dim = len(vectors[0]) if vectors else 0
    usage = getattr(llm, "last_embed_usage", {}) or {}
    print(f"  ✅ 条数={len(vectors)} 维度={dim} latency={usage.get('latency_ms', '?')}ms "
          f"tokens={usage.get('tokens', '?')} cost=¥{usage.get('cost_cny', 0.0):.6f}")
    if dim != settings.embedding_dim:
        print(f"  ⚠️  维度与配置不一致：实际 {dim}，配置 EMBEDDING_DIM={settings.embedding_dim}")
        print(f"     必须把 .env 的 EMBEDDING_DIM 改成 {dim}，并删除旧库后重新入库（旧向量不可复用）")
        return False
    return True


def calibrate() -> int:
    print("\n[校准] 用当前模型的真实向量分布定标检索阈值")
    from sqlalchemy import select

    from app.core.bootstrap import bootstrap_all
    from app.core.db import SessionLocal
    from app.core.seed import seed_demo_guideline, seed_metric_dict
    from app.models import Org
    from app.modules.kb.retriever import retrieve

    bootstrap_all()
    with SessionLocal() as db:
        seed_metric_dict(db)
        org = db.scalar(select(Org).where(Org.slug == "demo"))
        if org is None:
            print("  ❌ 演示机构未初始化")
            return 1
        seed_demo_guideline(db, org.id)
        db.commit()

        def probe(query: str) -> float:
            result = retrieve(db, org_id=org.id, query=query)
            top = result.hits[0] if result.hits else None
            print(f"    {result.top_score:.4f}  {query}")
            _ = top
            return float(result.top_score)

        print("  域内问题（应较高）：")
        in_scores = [probe(q) for q in IN_DOMAIN_QUERIES]
        print("  域外问题（应较低）：")
        out_scores = [probe(q) for q in OUT_OF_DOMAIN_QUERIES]

    if not in_scores:
        print("  ⚠️  没有检索结果：先跑 python scripts/dev_bootstrap.py 灌入示例指南")
        return 1
    low_in, high_out = min(in_scores), max(out_scores)
    print(f"\n  域内最低分={low_in:.4f}   域外最高分={high_out:.4f}")
    if high_out >= low_in:
        print("  ⚠️  区分度不够（域外分数 ≥ 域内分数）：语料或切分有问题，先修检索而不是调阈值")
        return 1
    suggested = round((low_in + high_out) / 2, 3)
    print(f"  建议 RETRIEVAL_MIN_SCORE ≈ {suggested}（当前 {settings.retrieval_min_score}）")
    print(f"  建议 CITATION_MIN_SIMILARITY ≈ {round(suggested * 0.6, 3)}"
          f"（当前 {settings.citation_min_similarity}）；"
          "引用相似度阈值应低于检索阈值，它只是第二道保险")
    print("\n  改完 .env 后重跑：python scripts/run_eval.py --dataset data/eval/base --limit 5")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="模型连通性预检 + 检索阈值校准")
    parser.add_argument("--calibrate", action="store_true", help="用当前模型分布重新校准阈值")
    args = parser.parse_args()

    print("=" * 68)
    print(f"当前配置：LLM_PROVIDER={settings.llm_provider}  CHAT_MODEL={settings.chat_model}")
    print(f"          EMBEDDING_MODEL={settings.embedding_model}  DIM={settings.embedding_dim}")
    print(f"          RETRIEVAL_MIN_SCORE={settings.retrieval_min_score}  "
          f"CITATION_MIN_SIMILARITY={settings.citation_min_similarity}")
    print("=" * 68)

    llm = get_llm()
    ok = True
    ok &= check_chat(llm)
    ok &= check_structured(llm)
    ok &= check_embedding(llm)

    print("\n结论：" + ("全部通过 ✅" if ok else "存在失败项 ❌，先修通再跑评测"))
    if args.calibrate:
        code = calibrate()
        return code if ok else 1
    if settings.llm_provider != "qwen":
        print("\n提示：当前是 fake 离线模型。接真模型只需改 .env 三行：")
        print("  LLM_PROVIDER=qwen")
        print("  DASHSCOPE_API_KEY=sk-xxxx")
        print("  （可选）CHAT_MODEL / EMBEDDING_MODEL / EMBEDDING_DIM")
        print("然后删除旧库（var/dev.db）→ python scripts/dev_bootstrap.py → 本脚本 → --calibrate")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
