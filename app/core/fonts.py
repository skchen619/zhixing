"""跨平台中文字体定位（PDF 合成 / 评测数据集 / 测试 fixture 共用）。

fpdf2 的内置字体只有 Latin-1；生成中文报告必须显式挂一个含 CJK 字形的字体。
Windows 用系统 SimHei，Linux CI 用 WenQuanYi / Noto CJK；也可以用环境变量
``CJK_FONT_PATH`` 或 ``TEST_CJK_FONT`` 指定。
"""
from __future__ import annotations

import os
from pathlib import Path

_CANDIDATES = (
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


def cjk_font_path() -> str:
    """返回一个存在的中文字体路径；找不到时给出可操作的错误。"""
    candidates: list[str] = []
    for key in ("CJK_FONT_PATH", "TEST_CJK_FONT"):
        configured = os.environ.get(key)
        if configured:
            candidates.append(configured)
    candidates.extend(_CANDIDATES)
    for candidate in candidates:
        path = Path(candidate)
        if path.is_file():
            return str(path)
    raise RuntimeError(
        "未找到中文字体；请安装 fonts-wqy-zenhei（Linux）或设置 "
        "CJK_FONT_PATH 指向一个带中文字形的 TTF/TTC 文件"
    )
