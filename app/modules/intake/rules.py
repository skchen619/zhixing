"""纯正则的体检报告规则抽取器（**完全不依赖模型**）。

为什么规则优先（这也是简历里「规则为主 + 模型兜底」的落点）：
1. 体检报告的字段形态高度固定（名称 · 数值 · 单位 · 参考区间 · 箭头），正则的稳定性远超小模型；
2. 规则抽出来的每一行本身就是 source_quote，可溯源成本为零——不用再和模型「对账」；
3. 模型只处理规则没认出来的长尾，且失败不影响主流程。

覆盖的典型行（真实报告里就是这三种形态）：
    08 空腹血糖(FBG) 6.32 mmol/L 3.9-6.1 偏高
    甘油三酯(TG) 2.15 mmol/L 0.00-1.70 ↑
    BMI 27.7 18.5-23.9
"""
from __future__ import annotations

import datetime as dt
import re
from typing import Any

from app.modules.intake.schemas import BasicField, MetricItemDraft

# ---------------------------------------------------------------------------
# 指标字典（内置默认值：24 项检验指标 + 身高/体重/腰围/静息心率 4 项体格指标）
# 字段：code / name_cn / unit / category / ref_low / ref_high / aliases
# aliases 只服务于「认名字」，管理后台在 metric_dict 表里改参考区间不影响这里。
# ---------------------------------------------------------------------------
DEFAULT_METRIC_DICT: list[dict[str, Any]] = [
    {"code": "fbg", "name_cn": "空腹血糖", "unit": "mmol/L", "category": "代谢",
     "ref_low": 3.9, "ref_high": 6.1, "aliases": ["FBG", "GLU"]},
    {"code": "tg", "name_cn": "甘油三酯", "unit": "mmol/L", "category": "血脂",
     "ref_low": 0.0, "ref_high": 1.7, "aliases": ["TG"]},
    {"code": "tc", "name_cn": "总胆固醇", "unit": "mmol/L", "category": "血脂",
     "ref_low": 0.0, "ref_high": 5.2, "aliases": ["TC", "CHO"]},
    {"code": "ldl_c", "name_cn": "低密度脂蛋白胆固醇", "unit": "mmol/L", "category": "血脂",
     "ref_low": 0.0, "ref_high": 3.4, "aliases": ["低密度脂蛋白", "LDL-C", "LDL"]},
    {"code": "hdl_c", "name_cn": "高密度脂蛋白胆固醇", "unit": "mmol/L", "category": "血脂",
     "ref_low": 1.0, "ref_high": 2.0, "aliases": ["高密度脂蛋白", "HDL-C", "HDL"]},
    {"code": "bmi", "name_cn": "体质指数", "unit": "kg/m2", "category": "体格",
     "ref_low": 18.5, "ref_high": 23.9, "aliases": ["BMI", "身体质量指数"]},
    {"code": "sbp", "name_cn": "收缩压", "unit": "mmHg", "category": "血压",
     "ref_low": 90.0, "ref_high": 139.0, "aliases": ["SBP", "高压"]},
    {"code": "dbp", "name_cn": "舒张压", "unit": "mmHg", "category": "血压",
     "ref_low": 60.0, "ref_high": 89.0, "aliases": ["DBP", "低压"]},
    {"code": "alt", "name_cn": "丙氨酸氨基转移酶", "unit": "U/L", "category": "肝功",
     "ref_low": 7.0, "ref_high": 40.0, "aliases": ["谷丙转氨酶", "ALT", "GPT"]},
    {"code": "ast", "name_cn": "天门冬氨酸氨基转移酶", "unit": "U/L", "category": "肝功",
     "ref_low": 13.0, "ref_high": 35.0, "aliases": ["谷草转氨酶", "AST", "GOT"]},
    {"code": "ggt", "name_cn": "γ-谷氨酰转移酶", "unit": "U/L", "category": "肝功",
     "ref_low": 7.0, "ref_high": 45.0, "aliases": ["谷氨酰转移酶", "谷氨酰转肽酶", "γ-GT", "GGT"]},
    {"code": "tbil", "name_cn": "总胆红素", "unit": "μmol/L", "category": "肝功",
     "ref_low": 5.1, "ref_high": 19.0, "aliases": ["TBIL", "T-BIL"]},
    {"code": "cr", "name_cn": "肌酐", "unit": "μmol/L", "category": "肾功",
     "ref_low": 44.0, "ref_high": 106.0, "aliases": ["血肌酐", "CREA", "SCr"]},
    {"code": "bun", "name_cn": "尿素氮", "unit": "mmol/L", "category": "肾功",
     "ref_low": 2.9, "ref_high": 8.2, "aliases": ["血尿素氮", "BUN"]},
    {"code": "ua", "name_cn": "尿酸", "unit": "μmol/L", "category": "肾功",
     "ref_low": 208.0, "ref_high": 428.0, "aliases": ["血尿酸", "UA", "URIC"]},
    {"code": "hba1c", "name_cn": "糖化血红蛋白", "unit": "%", "category": "代谢",
     "ref_low": 4.0, "ref_high": 6.0, "aliases": ["糖化血红蛋白A1c", "HbA1c", "A1C"]},
    {"code": "hgb", "name_cn": "血红蛋白", "unit": "g/L", "category": "血常规",
     "ref_low": 130.0, "ref_high": 175.0, "aliases": ["血色素", "HGB", "HB"]},
    {"code": "wbc", "name_cn": "白细胞计数", "unit": "10^9/L", "category": "血常规",
     "ref_low": 3.5, "ref_high": 9.5, "aliases": ["白细胞", "WBC"]},
    {"code": "rbc", "name_cn": "红细胞计数", "unit": "10^12/L", "category": "血常规",
     "ref_low": 4.3, "ref_high": 5.8, "aliases": ["红细胞", "RBC"]},
    {"code": "plt", "name_cn": "血小板计数", "unit": "10^9/L", "category": "血常规",
     "ref_low": 125.0, "ref_high": 350.0, "aliases": ["血小板", "PLT"]},
    {"code": "tsh", "name_cn": "促甲状腺激素", "unit": "mIU/L", "category": "内分泌",
     "ref_low": 0.27, "ref_high": 4.2, "aliases": ["TSH"]},
    {"code": "ft4", "name_cn": "游离甲状腺素", "unit": "pmol/L", "category": "内分泌",
     "ref_low": 12.0, "ref_high": 22.0, "aliases": ["游离T4", "FT4"]},
    {"code": "alp", "name_cn": "碱性磷酸酶", "unit": "U/L", "category": "肝功",
     "ref_low": 35.0, "ref_high": 100.0, "aliases": ["ALP", "AKP"]},
    {"code": "hs_crp", "name_cn": "超敏C反应蛋白", "unit": "mg/L", "category": "炎症",
     "ref_low": 0.0, "ref_high": 3.0, "aliases": ["高敏C反应蛋白", "超敏C-反应蛋白", "hs-CRP", "CRP"]},
    # —— 体格 / 生命体征：很多体检报告会列，但不属于检验指标字典的 24 项 ——
    {"code": "height", "name_cn": "身高", "unit": "cm", "category": "体格",
     "ref_low": 150.0, "ref_high": 190.0, "aliases": ["身长", "Height"]},
    {"code": "weight", "name_cn": "体重", "unit": "kg", "category": "体格",
     "ref_low": 45.0, "ref_high": 75.0, "aliases": ["Weight"]},
    {"code": "waist", "name_cn": "腰围", "unit": "cm", "category": "体格",
     "ref_low": None, "ref_high": 90.0, "aliases": ["腹围", "Waist"]},
    {"code": "hr", "name_cn": "静息心率", "unit": "次/分", "category": "心血管",
     "ref_low": 60.0, "ref_high": 100.0, "aliases": ["心率", "脉搏", "HR", "Pulse"]},
]

# code → 内置 spec，供抽取时补单位/参考区间
DEFAULT_SPEC_BY_CODE: dict[str, dict[str, Any]] = {spec["code"]: spec for spec in DEFAULT_METRIC_DICT}


# ---------------------------------------------------------------------------
# 别名正则：一次扫描认出「这一行说的是哪个指标」
# 英文缩写必须加前后边界，否则 ALT 会被 GGT 里…… 这类子串误命中；
# 长别名优先，保证 HbA1c 不会被 Hb 抢先、低密度脂蛋白胆固醇不会被低密度脂蛋白抢先。
# ---------------------------------------------------------------------------
def _build_alias_index() -> tuple[re.Pattern[str], dict[str, str]]:
    entries: list[tuple[int, str, str, str]] = []
    alias_to_code: dict[str, str] = {}
    for spec in DEFAULT_METRIC_DICT:
        for alias in [spec["name_cn"], *spec["aliases"]]:
            key = alias.lower()
            # 同一个别名不允许映射到两个指标（否则解析结果会随机漂移）
            assert key not in alias_to_code or alias_to_code[key] == spec["code"], f"别名重复: {alias}"
            alias_to_code[key] = spec["code"]
            fragment = re.escape(alias)
            if alias.isascii():
                fragment = f"(?<![A-Za-z0-9]){fragment}(?![A-Za-z0-9])"
            entries.append((len(alias), alias, spec["code"], fragment))
    entries.sort(key=lambda item: item[0], reverse=True)
    pattern = re.compile("|".join(item[3] for item in entries), re.IGNORECASE)
    return pattern, alias_to_code


_ALIAS_RE, _ALIAS_TO_CODE = _build_alias_index()

# 一行指标的「尾巴」：数值 + 单位 + 参考区间 + 异常箭头
# 单位既可能是 mmol/L，也可能是 "10^9/L" 这种数字开头的形态。
_TAIL_RE = re.compile(
    r"\s*(?P<value>-?\d+(?:\.\d+)?)"
    r"\s*(?P<unit>[A-Za-zμµ%][A-Za-z0-9μµ%/\^\.·²]*|\d+\s*\^\s*\d+\s*/\s*[A-Za-z]+)?"
    r"\s*(?P<ref>-?\d+(?:\.\d+)?\s*[-~—–～至到]\s*-?\d+(?:\.\d+)?)?"
    r"\s*(?P<flag>↑|↓|偏高|偏低|正常|[HL])?"
)

_LEADING_NOISE_RE = re.compile(r"^[\s:：,，;；、)）\]】\-—–]*")
_LEADING_PAREN_RE = re.compile(r"^[（(][^（）()]{0,30}[）)]")
_NUMBER_HINT_RE = re.compile(r"(?<![\d.])-?\d")

# 基础信息：标签 + 值。中文报告里「标签：值」和「标签 值」两种写法都常见；
# 还有一种「标签独占一行、值在下一行」的竖排版式（外部报告很常见），靠 \s* 跨行匹配也能吃住。
_DATE_PATTERN = r"(?P<date>\d{4}\s*[-/.年]\s*\d{1,2}\s*[-/.月]\s*\d{1,2}\s*日?)"
_NAME_RE = re.compile(r"(?:姓名|受检人|客户姓名|体检人)\s*[:：]?\s*(?P<name>[\u4e00-\u9fff·]{2,8})")
# 「性别 / 年龄」这种合并标签，值在下一行（如「女 / 58岁」）——必须允许中间的「/ 年龄」部分
_GENDER_RE = re.compile(r"(?:性别)\s*(?:[/／]\s*年龄)?\s*[:：]?\s*(?P<gender>男|女)")
_BIRTH_RE = re.compile(r"(?:出生日期|出生年月|出生|生日)\s*[:：]?\s*" + _DATE_PATTERN)
_REPORT_DATE_RE = re.compile(r"(?:体检日期|检查日期|报告日期|采样日期|采集日期|检测日期)\s*[:：]?\s*" + _DATE_PATTERN)
_COMPACT_DATE_RE = re.compile(r"(?<!\d)(?P<date>\d{4})(?P<month>\d{2})(?P<day>\d{2})(?!\d)")
# 基础信息区的结束标记：进到指标表之后就不该再去匹配姓名/日期，避免正文误命中
_BASIC_STOP_RE = re.compile(r"(?:检测指标|检验结果|检验项目|检查项目|二、)")

# 医生结论/建议：AI 只做原文抽取，不改写
# 结论/建议区起始行。真实报告里这几类抬头都常见：影像报告写「超声提示」「检查结论」，
# 总检写「医生判断」「总检意见」。少认一个抬头，整段临床判断就会丢——所以按「语义近义词」放宽。
_NOTE_HEAD_RE = re.compile(
    r"^(?:医生结论|总检结论|体检结论|总检建议|医生建议|医生判断|医师判断|检查判断|"
    r"检查结论|影像结论|超声提示|CT提示|放射学诊断|诊断意见|结论|建议)\s*[:：]?\s*(?P<rest>.*)$"
)
_NOTE_STOP_RE = re.compile(r"^(?:医师签名|签名|审核医师|审核|检查医生|主检|科室|体检机构|地址|电话|说明|注)\s*[:：]?")


def judge(value: float | None, ref_low: float | None, ref_high: float | None,
          flag: str | None = None) -> str:
    """异常判定：箭头优先，其次看参考区间。

    箭头优先是因为报告上「↑」是原机构的判定，比我们重新算更权威；
    但只有当我们能确认箭头语义时才采信（HL 仅作为兜底，中文缩写歧义太大不展开）。
    """
    if flag in ("↑", "偏高", "H"):
        return "high"
    if flag in ("↓", "偏低", "L"):
        return "low"
    if flag == "正常":
        return "normal"
    if value is None:
        return "unknown"
    if ref_low is None and ref_high is None:
        return "unknown"
    if ref_low is not None and value < ref_low:
        return "low"
    if ref_high is not None and value > ref_high:
        return "high"
    return "normal"


def parse_date(text: str) -> dt.date | None:
    """把 2025-03-18 / 2025/3/18 / 2025年03月18日 / 20250318 统一成 date。"""
    if not text:
        return None
    match = re.search(_DATE_PATTERN, text)
    if match:
        raw = match.group("date")
        numbers = [int(n) for n in re.findall(r"\d+", raw)]
        if len(numbers) >= 3:
            try:
                return dt.date(numbers[0], numbers[1], numbers[2])
            except ValueError:
                return None
    compact = _COMPACT_DATE_RE.search(text)
    if compact:
        try:
            return dt.date(int(compact.group("date")), int(compact.group("month")),
                           int(compact.group("day")))
        except ValueError:
            return None
    return None


def metric_specs(metric_dict: list[dict[str, Any]] | None = None) -> dict[str, dict[str, Any]]:
    """合并「内置别名表 + 数据库 metric_dict」。数据库只覆盖名称/单位/参考区间。

    数据库里若出现内置表没有的指标，正则认不出它的名字（没有别名知识），
    交给 extractor 的模型兜底分支处理——这也解释了为什么两套机制必须同时存在。
    """
    merged = {code: dict(spec) for code, spec in DEFAULT_SPEC_BY_CODE.items()}
    for row in metric_dict or []:
        code = row.get("code")
        if not code:
            continue
        target = merged.setdefault(code, {"code": code, "aliases": []})
        for field in ("name_cn", "unit", "category", "ref_low", "ref_high"):
            if row.get(field) is not None:
                target[field] = row[field]
    return merged


# ---------------------------------------------------------------------------
# 行级解析
# ---------------------------------------------------------------------------
def _strip_leading_noise(text: str) -> str:
    """去掉别名后面紧跟的「(缩写)」「:」「）」等噪声，让数值落到正则的起点。"""
    current = text
    while True:
        cleaned = _LEADING_NOISE_RE.sub("", current)
        cleaned = _LEADING_PAREN_RE.sub("", cleaned)
        if cleaned == current:
            return cleaned
        current = cleaned


def _parse_tail(tail: str) -> re.Match[str] | None:
    match = _TAIL_RE.match(tail)
    if match is not None:
        return match
    # 兼容「名称后面还带说明文字」的行：只在限定长度内找第一个数字，避免把正文说明当指标值
    hint = _NUMBER_HINT_RE.search(tail[:40])
    if hint is None:
        return None
    return _TAIL_RE.match(tail[hint.start():])


def parse_metric_line(line: str, page_no: int, *,
                      specs: dict[str, dict[str, Any]] | None = None) -> MetricItemDraft | None:
    """解析单行指标；认不出（或不像指标行）返回 None。"""
    specs = specs or DEFAULT_SPEC_BY_CODE
    for match in _ALIAS_RE.finditer(line):
        code = _ALIAS_TO_CODE.get(match.group(0).lower())
        if code is None:
            continue
        tail_match = _parse_tail(_strip_leading_noise(line[match.end():]))
        if tail_match is None or tail_match.group("value") is None:
            continue

        spec = specs.get(code, {"code": code, "name_cn": match.group(0), "unit": ""})
        value = float(tail_match.group("value"))
        line_unit = (tail_match.group("unit") or "").strip()
        ref_low = ref_high = None
        ref_raw = tail_match.group("ref")
        if ref_raw:
            # 只取无符号数字：区间里的连接符 "-" 会被误读成负号（3.9-6.1 → [3.9, -6.1]）
            numbers = re.findall(r"\d+(?:\.\d+)?", ref_raw)
            if len(numbers) >= 2:
                ref_low, ref_high = float(numbers[0]), float(numbers[1])
                if ref_low > ref_high:  # 极少数报告写成「高-低」，纠正成区间
                    ref_low, ref_high = ref_high, ref_low
        # 行内没写参考区间/单位时用字典补全，保证下游 judgment 有依据；
        # 但置信度只按「报告上确实写了什么」计分，不因为补全而虚高。
        ref_low = ref_low if ref_low is not None else spec.get("ref_low")
        ref_high = ref_high if ref_high is not None else spec.get("ref_high")
        unit = line_unit or str(spec.get("unit") or "")

        has_ref = ref_raw is not None
        if has_ref and line_unit:
            confidence = 0.95
        elif has_ref:
            confidence = 0.9
        elif line_unit:
            confidence = 0.8
        else:
            confidence = 0.6

        return MetricItemDraft(
            metric_code=code,
            name_cn=str(spec.get("name_cn") or match.group(0)),
            value_num=value,
            unit=unit,
            ref_low=ref_low,
            ref_high=ref_high,
            source_quote=line.strip(),
            page_no=page_no,
            confidence=confidence,
            judgment=judge(value, ref_low, ref_high, tail_match.group("flag")),
        )
    return None


# ---------------------------------------------------------------------------
# 文档级解析
# ---------------------------------------------------------------------------
def _flatten_lines(pages: list[str]) -> list[tuple[int, str]]:
    """把多页文本拍平成 (页码, 行) —— 页码在这里绑定，后面所有抽取值都带着它。

    OCR 有时把整张表识别成一行（没有换行），例如：
    「... 01 身高 160 cm ... 02 体重 64 kg ... 03 体质指数 (BMI) 25.0 ...」
    如果直接按行匹配，整页会变成一条 source_quote，表格也会被撑爆。
    对超长行按「序号 + 中文项目名」再切一次；切不出来时保持原样，不影响正常版式。
    """
    flattened: list[tuple[int, str]] = []
    for page_index, text in enumerate(pages, start=1):
        for raw_line in (text or "").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            # 有些 OCR 输出是 Markdown 表格：| 15 | 谷草转氨酶 (AST) | 24 | U/L | 13-35 | 正常 |
            # 竖线会挡住行级正则，先还原成以空格分隔的一行。
            if "|" in line:
                line = " ".join(part.strip() for part in line.strip("|").split("|") if part.strip())
            chunks = [line]
            # 不按行长度设门槛：短页面同样可能是「多行被 OCR 拼成一行」，切不出来时 split 只有 1 段
            split = re.split(r"(?<!\S)(?=\d{1,2}\s+[\u4e00-\u9fff])", line)
            if len(split) > 1:
                chunks = [chunk.strip() for chunk in split if chunk.strip()]
            for chunk in chunks:
                flattened.append((page_index, chunk))
    return flattened


# 「单元格逐行」版式：机构导出的 PDF 常把表格的一行拆成 6 行
#   01 / 空腹血糖 / 6.32 / mmol/L / 3.9-6.1 / 偏高
# 行式正则完全认不出，于是识别这种块并还原成「项目 值 单位 范围 标记」。
_CELL_SEQ_RE = re.compile(r"^\d{1,2}$")
_CELL_VALUE_RE = re.compile(r"^-?\d+(?:\.\d+)?$")
_CELL_RANGE_RE = re.compile(r"^-?\d+(?:\.\d+)?\s*[-~—–～至到]\s*-?\d+(?:\.\d+)?$")
_CELL_FLAG_RE = re.compile(r"^(?:正常|偏高|偏低|异常|未见异常|↑|↓|[HL]|—|-)?$")


def _is_known_metric_name(text: str) -> bool:
    """只有「项目名能被指标别名表认出」才合并，避免把随机 6 行文本拼在一起。"""
    match = _ALIAS_RE.search(text or "")
    return bool(match) and match.group(0).strip() != ""


def _match_cell_block(flattened: list[tuple[int, str]], index: int) -> tuple[str, int] | None:
    """尝试把 index 处的「竖排单元格」还原成一行；匹配不上返回 None。

    为什么长度不固定：不同 PDF 引擎/报告模板的单元格数量不一样——
    pymupdf 读表格会丢掉空的「提示」列，于是变成 5 行（序号/项目/结果/单位/参考范围）。
    所以参考区间和标记都要按「存在才吃」的方式处理，不能写死 6 行。
    """
    total = len(flattened)
    if index + 3 >= total or not _CELL_SEQ_RE.match(flattened[index][1]):
        return None
    name = flattened[index + 1][1]
    value = flattened[index + 2][1]
    if not (_CELL_VALUE_RE.match(value) and _is_known_metric_name(name)):
        return None
    parts = [name, value, flattened[index + 3][1]]
    consumed = 4
    cursor = index + 4
    if cursor < total and _CELL_RANGE_RE.match(flattened[cursor][1]):
        parts.append(flattened[cursor][1])
        consumed += 1
        cursor += 1
        if cursor < total and _CELL_FLAG_RE.match(flattened[cursor][1]):
            parts.append(flattened[cursor][1])
            consumed += 1
    return " ".join(part for part in parts if part), consumed


def _merge_cell_rows(flattened: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """把竖排单元格表格还原成一行式文本；识别不出时原样返回，不影响其它版式。"""
    merged: list[tuple[int, str]] = []
    index = 0
    total = len(flattened)
    while index < total:
        page_no, line = flattened[index]
        block = _match_cell_block(flattened, index)
        if block is not None:
            text, consumed = block
            merged.append((page_no, text))
            index += consumed
            continue
        merged.append((page_no, line))
        index += 1
    return merged


def _note_block_indexes(flattened: list[tuple[int, str]], specs: dict[str, dict[str, Any]]) -> set[int]:
    """标出「医生结论区」的行号，指标解析要跳过它们，否则结论里的数字会被当成指标。

    结论区的结束条件有两个：遇到落款/说明行，或者遇到下一行明显的指标行
    （有些报告先写结论再列指标，只看标题会把整页正文吞掉）。
    """
    indexes: set[int] = set()
    in_block = False
    for index, (_page_no, line) in enumerate(flattened):
        if _NOTE_HEAD_RE.match(line):
            in_block = True
            indexes.add(index)
            continue
        if not in_block:
            continue
        if _NOTE_STOP_RE.match(line) or parse_metric_line(line, 1, specs=specs) is not None:
            in_block = False
            continue
        indexes.add(index)
    return indexes


def parse_metrics(pages: list[str], *, metric_dict: list[dict[str, Any]] | None = None
                 ) -> list[MetricItemDraft]:
    """规则抽指标，按 metric_code 去重（报告摘要有重复行，以置信度更高的一条为准）。"""
    specs = metric_specs(metric_dict)
    # 先还原「单元格逐行」的表格版式，再走行式正则；识别不出则原样返回
    flattened = _merge_cell_rows(_flatten_lines(pages))
    skip = _note_block_indexes(flattened, specs)
    best: dict[str, MetricItemDraft] = {}
    for index, (page_no, line) in enumerate(flattened):
        if index in skip:
            continue
        item = parse_metric_line(line, page_no, specs=specs)
        if item is None:
            continue
        existing = best.get(item.metric_code)
        # 置信度相同保留先出现的（通常正文区比摘要区可信）
        if existing is None or item.confidence > existing.confidence:
            best[item.metric_code] = item
    return list(best.values())


def _basic_head(pages: list[str]) -> str:
    """取「基础信息区」文本：从页首到第一个指标表/章节标记为止，最多 40 行。

    为什么不用固定前 12 行：竖排基础信息（标签行 + 值行）会把日期挤到第 15 行之后。
    """
    lines: list[str] = []
    for text in pages[:2]:
        for line in (text or "").splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            stop = _BASIC_STOP_RE.search(stripped)
            if stop is not None:
                # OCR 可能把整页识别成一行，基础信息在「检测指标」之前；
                # 不能因为整行包含章节标题就把这一页全部丢掉。
                prefix = stripped[: stop.start()].strip()
                if prefix:
                    lines.append(prefix)
                return "\n".join(lines)
            lines.append(stripped)
            if len(lines) >= 40:
                return "\n".join(lines)
    return "\n".join(lines)


def parse_basic(pages: list[str]) -> BasicField:
    """抽姓名/性别/出生日期/体检日期。只在每页「基础信息区」里找，避免正文误命中。

    注意窗口不能只取前 12 行：外部报告的基础信息常是「标签一行、值一行」的竖排，
    姓名在第 9-10 行、出生日期/体检日期要到第 13-16 行，窗口太窄会把日期整段漏掉（11_叶嘉禾 案例）。
    """
    head = _basic_head(pages)

    name = None
    name_match = _NAME_RE.search(head)
    if name_match:
        name = name_match.group("name")
        # 「姓名：张三性别：男」这类没有分隔符的排版，截掉标签词
        for stop_word in ("性别", "年龄", "出生", "体检", "报告", "编号"):
            if stop_word in name:
                name = name.split(stop_word, 1)[0]
        name = name or None

    gender = "unknown"
    gender_match = _GENDER_RE.search(head)
    if gender_match:
        gender = "male" if gender_match.group("gender") == "男" else "female"

    birth_date = None
    birth_match = _BIRTH_RE.search(head)
    if birth_match:
        birth_date = parse_date(birth_match.group("date"))

    report_date = None
    report_match = _REPORT_DATE_RE.search(head)
    if report_match:
        report_date = parse_date(report_match.group("date"))

    found = sum(1 for value in (name, birth_date, report_date) if value is not None)
    if gender != "unknown":
        found += 1
    return BasicField(name=name, gender=gender, birth_date=birth_date, report_date=report_date,
                      confidence=round(found / 4, 2))


def parse_doctor_notes(pages: list[str]) -> list[str]:
    """抽医生结论/建议原文。AI 不得改写，所以只做「整段搬运」。"""
    flattened = _flatten_lines(pages)
    notes: list[str] = []
    buffer: list[str] = []
    in_block = False

    def flush() -> None:
        text = "".join(part.strip() for part in buffer).strip()
        if text:
            notes.append(text[:500])
        buffer.clear()

    for _page_no, line in flattened:
        head = _NOTE_HEAD_RE.match(line)
        if head:
            flush()
            in_block = True
            rest = head.group("rest").strip()
            if rest:
                buffer.append(rest)
            continue
        if in_block:
            if _NOTE_STOP_RE.match(line) or parse_metric_line(line, 1) is not None:
                flush()
                in_block = False
                continue
            buffer.append(line)
    flush()
    return notes


__all__ = [
    "DEFAULT_METRIC_DICT",
    "DEFAULT_SPEC_BY_CODE",
    "judge",
    "parse_date",
    "metric_specs",
    "parse_metric_line",
    "parse_metrics",
    "parse_basic",
    "parse_doctor_notes",
]


