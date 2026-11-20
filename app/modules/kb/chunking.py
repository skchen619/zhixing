"""指南原文 → 条款级分片（纯函数，不落库，方便单测）。

为什么按「条款」切，而不是按固定 500 字滑窗切：
1. 产品承诺「每条建议都能指回具体条款」，固定窗口会把一条拆成两半，签发后谁也说不清引用的是第几条；
2. 条款号是健康管理师人工复核的最小单位，切分粒度对齐人工工作习惯，复核成本最低；
3. 每片保留 char_start/char_end，前端能直接回原文高亮，审计时能核对「引用的是不是原文」。
"""
from __future__ import annotations

import re

from app.modules.kb.schemas import ChunkDraft

# 「第3条」「第 3.1 条」「第三条」都识别；条款号统一转成阿拉伯数字（引用展示/评测比对都要求稳定）
_CLAUSE_RE = re.compile(r"^\s*第\s*([0-9]+(?:\.[0-9]+)?|[零〇一二两三四五六七八九十百]+)\s*条\s*")
# 只把 Markdown 标题当结构，不把正文里出现的 # 当标题
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$")

# 单片上限：超过 800 字模型引用时定位容易漂移，也容易把一条拆成多个检索命中，按句号二次切
MAX_CHUNK_CHARS = 800
_SENTENCE_BREAKS = set("。！？!?\n")

_CN_DIGITS = {
    "零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_UNITS = {"十": 10, "百": 100}


def chunk_guideline(text: str, *, title: str = "") -> list[ChunkDraft]:
    """把一份指南原文切成条款级分片。

    title 只用于「没有任何标题/条款号」时的兜底命名，让引用至少能说清来自哪份文件。
    """
    if not (text or "").strip():
        return []

    segments = _collect_segments(text)
    chunks: list[ChunkDraft] = []
    for seq, (start, end, clause_no, heading_path) in enumerate(segments):
        # 兜底命名：条款外的引言/附录没有「第N条」，用「标题路径#序号」保证引用可定位
        final_clause = clause_no or f"{heading_path or title or 'root'}#{seq}"
        chunk_text = text[start:end]
        chunks.append(
            ChunkDraft(
                seq=seq,
                clause_no=final_clause,
                heading_path=heading_path,
                text=chunk_text,
                char_start=start,
                char_end=end,
                token_count=_estimate_tokens(chunk_text),
            )
        )
    return chunks


# --------------------------------------------------------------------------- #
# 结构扫描
# --------------------------------------------------------------------------- #
def _collect_segments(text: str) -> list[tuple[int, int, str | None, str]]:
    """扫一遍原文，返回 [(char_start, char_end, clause_no|None, heading_path)]。

    不依赖「每行都以换行结尾」：splitlines(keepends=True) + 累加偏移量保证 char 区间永远对得上原文。
    """
    segments: list[tuple[int, int, str | None, str]] = []
    heading_stack: dict[int, str] = {}
    heading_path = ""
    cur_start: int | None = None
    cur_clause: str | None = None

    def flush(end: int) -> None:
        nonlocal cur_start, cur_clause
        if cur_start is None:
            return
        for piece_start, piece_end in _split_span(text, cur_start, end):
            segments.append((piece_start, piece_end, cur_clause, heading_path))
        cur_start, cur_clause = None, None

    offset = 0
    for raw_line in text.splitlines(keepends=True):
        line_start = offset
        offset += len(raw_line)
        line = raw_line.rstrip("\r\n")

        heading_match = _HEADING_RE.match(line)
        if heading_match:
            # 标题行本身不进分片正文：它只描述结构，正文从标题下一条内容开始
            flush(line_start)
            heading_path = _update_heading(heading_stack, len(heading_match.group(1)), heading_match.group(2))
            continue

        clause_match = _CLAUSE_RE.match(line)
        if clause_match:
            flush(line_start)
            cur_start = line_start
            cur_clause = _clause_number(clause_match.group(1))
            continue

        if cur_start is None:
            # 条款之前的正文（总则/前言）也要成片，否则原文内容会静默丢失
            if line.strip():
                cur_start = line_start
                cur_clause = None
            continue
        # 其余行（含空行）先并入当前片，尾部空白在 _trim 里去掉

    flush(len(text))
    return segments


def _update_heading(stack: dict[int, str], level: int, title: str) -> str:
    """维护标题层级，返回 "上级 / 下级" 形式的 heading_path。

    一级标题（# 文档名）不参与路径：它只说明这是哪份文件，而文件信息已经由 Guideline.title 表达；
    否则每个分片的 heading_path 都会以文档名开头，检索时纯噪声。
    """
    clean = title.strip()
    if not clean:
        return " / ".join(stack[key] for key in sorted(stack)) if stack else ""
    if level == 1:
        return " / ".join(stack[key] for key in sorted(stack)) if stack else ""
    stack[level] = clean
    for deeper in [key for key in stack if key > level]:
        stack.pop(deeper)
    return " / ".join(stack[key] for key in sorted(stack))


# --------------------------------------------------------------------------- #
# 超长条款二次切分
# --------------------------------------------------------------------------- #
def _split_span(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """把 [start, end) 按句号切成 <= MAX_CHUNK_CHARS 的子区间（保持同一 clause_no 由调用方负责）。"""
    start, end = _trim(text, start, end)
    if end <= start:
        return []
    if end - start <= MAX_CHUNK_CHARS:
        return [(start, end)]

    pieces: list[tuple[int, int]] = []
    group_start: int | None = None
    group_end = 0
    for sent_start, sent_end in _split_by_sentence(text, start, end):
        piece_start, piece_end = _trim(text, sent_start, sent_end)
        if piece_end <= piece_start:
            continue
        if group_start is None:
            group_start, group_end = piece_start, piece_end
            continue
        if piece_end - group_start <= MAX_CHUNK_CHARS:
            # 贪婪向后合并整句，尽量把片填满但不超过上限：太碎会让检索命中率下降
            group_end = piece_end
        else:
            pieces.append((group_start, group_end))
            group_start, group_end = piece_start, piece_end
    if group_start is not None:
        pieces.append((group_start, group_end))

    out: list[tuple[int, int]] = []
    for piece_start, piece_end in pieces:
        if piece_end - piece_start <= MAX_CHUNK_CHARS:
            out.append((piece_start, piece_end))
        else:
            # 单句就超长（如无标点的表格串），只能硬切，保证落库文本不会无边无际
            out.extend(_hard_cut(piece_start, piece_end))
    return out


def _split_by_sentence(text: str, start: int, end: int) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    piece_start = start
    for idx in range(start, end):
        if text[idx] in _SENTENCE_BREAKS:
            piece = (piece_start, idx + 1)
            if piece[1] > piece[0]:
                out.append(piece)
            piece_start = idx + 1
    if piece_start < end:
        out.append((piece_start, end))
    return out


def _hard_cut(start: int, end: int) -> list[tuple[int, int]]:
    return [(idx, min(idx + MAX_CHUNK_CHARS, end)) for idx in range(start, end, MAX_CHUNK_CHARS)]


def _trim(text: str, start: int, end: int) -> tuple[int, int]:
    """去掉区间首尾空白，同时把偏移量跟着挪 —— char 区间必须和 text[char_start:char_end] 严格相等。"""
    raw = text[start:end]
    lead = len(raw) - len(raw.lstrip())
    trail = len(raw) - len(raw.rstrip())
    return start + lead, end - trail


# --------------------------------------------------------------------------- #
# 编号 / 长度换算
# --------------------------------------------------------------------------- #
def _clause_number(literal: str) -> str:
    if literal[0].isdigit():
        return literal
    return str(_cn_to_int(literal))


def _cn_to_int(literal: str) -> int:
    """「二十三」→ 23。只覆盖常见条款号量级（百以内），不引入中文数字库。"""
    if literal in _CN_DIGITS:
        return _CN_DIGITS[literal]
    total = 0
    current = 0
    for char in literal:
        if char in _CN_DIGITS:
            current = _CN_DIGITS[char]
        elif char in _CN_UNITS:
            total += (current or 1) * _CN_UNITS[char]
            current = 0
    return total + current


def _estimate_tokens(text: str) -> int:
    """中文 1 字 ≈ 1 token，其它字符 4 个 ≈ 1 token。

    只用于展示和切分长度控制，不参与计费——精确 token 数需要 tokenizer，骨架期不引依赖。
    """
    chinese = sum(1 for char in text if "\u4e00" <= char <= "\u9fff")
    others = sum(1 for char in text if not char.isspace() and not ("\u4e00" <= char <= "\u9fff"))
    return chinese + (others + 3) // 4
