"""OCR 供应商预检（T0）：用真实 Key 验证视觉 OCR 模型是否可用、单页质量/延迟/成本口径。

用法：
    python scripts/check_ocr.py                       # 默认拿外部巡检里那份扫描件
    python scripts/check_ocr.py --pdf path/to/x.pdf   # 指定 PDF（取第 1 页）
    python scripts/check_ocr.py --all                 # 主模型失败时再试 fallback 模型

结论用途：决定 settings.ocr_provider / ocr_model 的默认值，并写进计划附录。
不通过时给出可操作提示（Key 没开通 / 模型名不对 / 兼容模式不支持）。
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import httpx  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.modules.intake.ocr import OCR_PROMPT  # noqa: E402

DEFAULT_PDF = Path(r"F:\health-os-simple\offline-deploy\用户体检报告用例\05_陈星澈_体检报告_合成测试.pdf")
# 必须与生产代码同一个 prompt：换掉它会让 qwen-vl-ocr 只返回坐标（T0 实测），
# 预检就变成「假阳性」——明明没识别出文字却打印可用。
PROMPT = OCR_PROMPT


def render_page_png(pdf: bytes, page_index: int = 0, dpi: int = 200) -> bytes:
    """把 PDF 第 page_index 页渲染成 PNG（扫描件没有文本层，只能看图）。"""
    import pymupdf

    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        if page_index >= doc.page_count:
            raise SystemExit(f"PDF 只有 {doc.page_count} 页，取不到第 {page_index + 1} 页")
        pixmap = doc[page_index].get_pixmap(dpi=dpi)
        return pixmap.tobytes("png")


def call_vision_model(model: str, png: bytes, timeout: float = 90.0) -> dict:
    """OpenAI 兼容的多模态 chat/completions 调用；返回统一结构（不抛）。"""
    url = settings.dashscope_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(png).decode()}},
                    {"type": "text", "text": PROMPT},
                ],
            }
        ],
    }
    started = time.perf_counter()
    try:
        resp = httpx.post(url, headers={"Authorization": f"Bearer {settings.dashscope_api_key}"},
                          json=payload, timeout=timeout)
    except httpx.HTTPError as exc:
        return {"ok": False, "status": "NETWORK", "latency_ms": int((time.perf_counter() - started) * 1000),
                "error": f"{type(exc).__name__}: {exc}"}
    latency_ms = int((time.perf_counter() - started) * 1000)
    if resp.status_code != 200:
        return {"ok": False, "status": resp.status_code, "latency_ms": latency_ms,
                "error": resp.text[:300]}
    data = resp.json()
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        return {"ok": False, "status": 200, "latency_ms": latency_ms,
                "error": f"响应结构异常: {json.dumps(data, ensure_ascii=False)[:300]}"}
    usage = data.get("usage") or {}
    return {"ok": True, "status": 200, "latency_ms": latency_ms, "text": text or "",
            "usage": usage}


def main() -> int:
    parser = argparse.ArgumentParser(description="OCR 供应商预检")
    parser.add_argument("--pdf", type=Path, default=DEFAULT_PDF)
    parser.add_argument("--page", type=int, default=1, help="取第几页（1-based）")
    parser.add_argument("--dpi", type=int, default=settings.ocr_dpi)
    parser.add_argument("--all", action="store_true", help="保留参数兼容；当前不再尝试 qwen-vl-max（T0 实测该模型 404）")
    args = parser.parse_args()

    if not settings.dashscope_api_key:
        print("✗ 没有 DASHSCOPE_API_KEY，无法验证云端 OCR。")
        print("  处理：在 .env 里配 Key；或把 OCR_PROVIDER 设为 off，扫描件继续判失败转人工。")
        return 2
    if not args.pdf.exists():
        print(f"✗ PDF 不存在：{args.pdf}")
        print("  用 --pdf 指定一份扫描件；或先跑 scripts/make_eval_set.py 生成测试集。")
        return 2

    pdf_bytes = args.pdf.read_bytes()
    png = render_page_png(pdf_bytes, page_index=args.page - 1, dpi=args.dpi)
    print(f"PDF: {args.pdf.name} · 第 {args.page} 页 · 渲染 {len(png) / 1024:.0f} KB PNG @ {args.dpi}dpi")
    print(f"endpoint: {settings.dashscope_base_url}/chat/completions")

    models = [settings.ocr_model]

    results = []
    for model in models:
        print(f"\n--- 尝试模型 {model} ---")
        result = call_vision_model(model, png)
        results.append((model, result))
        if result["ok"]:
            text = result["text"]
            print(f"✓ HTTP 成功 · 延迟 {result['latency_ms']}ms · 识别 {len(text)} 字 · usage={result.get('usage')}")
            preview = "\n".join(text.splitlines()[:8])
            print("--- 前 8 行 ---")
            print(preview)
            han = len(re.findall(r"[\u4e00-\u9fff]", text))
            print(f"  汉字数: {han}")
            if han == 0:
                print("✗ 识别结果里没有汉字 —— 大概率 prompt 被改坏（qwen-vl-ocr 会只返回坐标），"
                      "或这张图不是中文报告；不算可用。")
                return 1
            for keyword in ("体检", "姓名", "血糖", "参考"):
                print(f"  含「{keyword}」: {'✓' if keyword in text else '✗'}")
            print("\n结论：可用。OCR_MODEL =", model, "（默认 OCR_PROVIDER=auto 会用它）")
            return 0
        print(f"✗ 失败 status={result['status']} 延迟 {result['latency_ms']}ms")
        print(f"  {result['error']}")

    print("\n结论：当前模型不可用。可选回退（按优先级）：")
    print("  1) 换百度 OCR（需要新 Key，在 app/modules/intake/ocr.py 里加一个 provider）")
    print("  2) 本地 RapidOCR（离线演示，装 onnxruntime + rapidocr，约 200MB）")
    print("  3) 设 OCR_PROVIDER=off：回到「扫描件判失败转人工」的现状")
    print("  注：qwen-vl-max / qwen-vl-plus 在本账号是 404（T0 实测），不要在这条路上浪费时间。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
