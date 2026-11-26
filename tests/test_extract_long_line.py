"""OCR 整页无换行 / 整页引文的回归测试。"""
from __future__ import annotations

from app.modules.intake import extractor, rules


def test_single_line_ocr_table_is_split_into_metric_rows():
    page = (
        "康衡合成测试体检中心 综合健康体检报告 SYN-EXAM-20260907-015 "
        "01 身高 160 cm 150-175 正常 "
        "02 体重 64 kg 45-65 正常 "
        "03 体质指数 (BMI) 25.0 kg/m^2 18.5-23.9 偏高 "
        "05 收缩压 118 mmHg 90-139 正常 "
        "06 舒张压 76 mmHg 60-89 正常 "
        "08 空腹血糖 (FBG) 5.10 mmol/L 3.9-6.1 正常"
    )

    items = rules.parse_metrics([page])
    by_code = {item.metric_code: item for item in items}

    assert {"bmi", "sbp", "dbp", "fbg"} <= set(by_code)
    assert by_code["bmi"].value_num == 25.0
    for item in items:
        assert len(item.source_quote) <= 300, "引文不能是整页"


def test_physical_vitals_are_extracted():
    """身高/体重/腰围/静息心率不在 24 项检验字典里，但报告里常见，必须能抽。"""
    page = (
        "01 身高 160 cm 150-175 正常 "
        "02 体重 64 kg 45-65 正常 "
        "04 腰围 88 cm <85 偏高 "
        "07 静息心率 72 bpm 60-100 正常"
    )

    items = rules.parse_metrics([page])
    by_code = {item.metric_code: item for item in items}

    assert by_code["height"].value_num == 160.0
    assert by_code["weight"].value_num == 64.0
    assert by_code["waist"].value_num == 88.0
    assert by_code["hr"].value_num == 72.0


def test_single_line_ocr_basic_info_survives_section_heading():
    """整页一行时，「二、检测指标」标题前的姓名/性别/日期不能被截掉。"""
    page = (
        "康衡合成测试体检中心 综合健康体检报告 "
        "一、客户基本信息 姓名 唐沐晴 性别 / 年龄 女 / 40岁 "
        "出生日期 1985-10-08 体检日期 2026-09-07 "
        "二、24项检测指标 01 身高 160 cm 150-175 正常"
    )

    basic = rules.parse_basic([page])

    assert basic.name == "唐沐晴"
    assert basic.gender == "female"
    assert str(basic.birth_date) == "1985-10-08"
    assert str(basic.report_date) == "2026-09-07"


def test_markdown_pipe_table_rows_keep_table_numbers():
    page = "| 14 | 谷丙转氨酶 (ALT) | 47 | U/L | 7-40 | 偏高 |"

    items = rules.parse_metrics([page])
    alt = next(item for item in items if item.metric_code == "alt")

    assert alt.value_num == 47.0
    assert alt.source_quote.startswith("14 "), "引文编号必须是表格第 14 行，不能是结论区的 04"
    assert alt.confidence >= 0.9


def test_llm_rejects_whole_page_quote():
    specs = extractor.load_metric_dict(None)
    batch = extractor._LlmBatch(
        metrics=[{
            "metric_code": "bmi",
            "value_num": 25,
            "page_no": 1,
            "source_quote": "整页文字" * 100,  # 400 字符，超过上限
        }]
    )

    accepted = extractor._validate_llm_metrics(batch, ["整页文字" * 100], specs, set())

    assert accepted == [], "整页引文不可核对，应丢弃"
