"""测试用中文字体定位。

PDF / 图片 fixture 必须能写出中文，否则 Linux CI 上 fpdf2 会直接抛
``TTF Font file not found``。本机优先用 Windows 自带字体，CI 用 apt 安装的
Noto CJK；也可以用 ``TEST_CJK_FONT`` 指向任意 TTF/TTC。
"""
from __future__ import annotations

import os
from pathlib import Path

_CANDIDATES = (
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/msyh.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


def cjk_font_path() -> str:
    """返回一个存在的中文字体路径；找不到时给出可操作的错误。"""
    candidates = []
    configured = os.environ.get("TEST_CJK_FONT")
    if configured:
        candidates.append(configured)
    candidates.extend(_CANDIDATES)
    for candidate in candidates:
        path = Path(candidate)
        if path.is_file():
            return str(path)
    raise RuntimeError(
        "未找到测试用中文字体；请安装 fonts-noto-cjk，"
        "或设置 TEST_CJK_FONT 指向一个 TTF/TTC 文件"
    )
