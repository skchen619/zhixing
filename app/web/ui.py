"""前端渲染用的小工具：状态标签映射 + Jinja 过滤器。

为什么把「状态 → 中文 + 颜色」集中放在这里：后端状态词散落在四个模块里，
页面如果各写一套判断，迟早出现「同一个 effective 两个页面两种颜色」。"""

from __future__ import annotations

import datetime as dt

MAPS: dict[str, dict[str, tuple[str, str]]] = {
    "report": {
        "uploaded": ("已上传", "muted"),
        "parsing": ("解析中", "info"),
        "extracted": ("待基础确认", "warn"),
        "reviewing": ("待指标审核", "warn"),
        "effective": ("已生效", "ok"),
        "failed": ("解析失败", "danger"),
    },
    "revision": {
        "draft": ("草稿", "muted"),
        "confirmed": ("已确认基础信息", "info"),
        "effective": ("已生效", "ok"),
        "superseded": ("已作废", "ghost"),
    },
    "judgment": {
        "normal": ("正常", "ok"),
        "high": ("偏高", "danger"),
        "low": ("偏低", "warn"),
        "unknown": ("待判定", "muted"),
    },
    "review": {
        "pending": ("待审核", "warn"),
        "adopted": ("已采纳", "ok"),
        "corrected": ("已纠偏", "info"),
    },
    "job": {
        "queued": ("排队中", "muted"),
        "running": ("执行中", "info"),
        "succeeded": ("已完成", "ok"),
        "failed": ("失败", "danger"),
    },
    "stage": {
        "pending": ("待执行", "muted"),
        "running": ("执行中", "info"),
        "succeeded": ("成功", "ok"),
        "failed": ("失败", "danger"),
        "skipped": ("跳过", "ghost"),
    },
    "plan": {
        "draft": ("待签发", "warn"),
        "approved": ("已签发", "ok"),
        "superseded": ("已退回", "danger"),
        "published": ("已生效", "ok"),
    },
    "claim": {
        "verified": ("引用已核验", "ok"),
        "needs_human": ("待人工补依据", "warn"),
        "rejected": ("引用被拒", "danger"),
        "unverified": ("证据偏弱", "warn"),
    },
}

DOMAINS = {
    "diet": "饮食",
    "exercise": "运动",
    "sleep": "作息",
    "monitor": "指标监测",
    "general": "综合",
}


def st(kind: str, key: str | None) -> dict[str, str]:
    """模板里用法：<span class="badge {{ st('report', r.status).cls }}">{{ st('report', r.status).text }}</span>"""
    text, cls = MAPS.get(kind, {}).get(str(key or ""), (str(key or "-"), "muted"))
    return {"text": text, "cls": cls}


def domain_label(key: str | None) -> str:
    return DOMAINS.get(str(key or ""), str(key or "-"))


# ---------------- Jinja 过滤器 ----------------
def fmt_dt(value) -> str:
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%d")
    return "-"


def fmt_money(value) -> str:
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return "¥0"
    if number == 0:
        return "¥0"
    if number < 0.01:
        return f"¥{number:.4f}"
    return f"¥{number:.2f}"


def fmt_number(value, digits: int = 2) -> str:
    if value is None or value == "":
        return "-"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    text = f"{number:,.{digits}f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def short_id(value, keep: int = 6) -> str:
    text = str(value or "")
    return text[-keep:] if len(text) > keep else text


def fmt_pct(value, digits: int = 1) -> str:
    try:
        return f"{float(value) * 100:.{digits}f}%"
    except (TypeError, ValueError):
        return "-"
