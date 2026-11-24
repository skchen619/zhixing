"""开发种子数据：指标字典（24 项）与示例指南入库。

为什么这两件事放在一起：它们是一切下游能力的共同前置数据——
指标字典决定「什么算异常」，也决定抽取器能把多少原文映射成结构化字段；
示例指南是检索与引用校验唯一的语料来源，没有它整条 RAG 链路跑不起来。

所有函数都幂等：开发期脚本会被反复执行（换分支、清库重来、CI 里跑两遍），
重复执行不能产生重复行，也不能因为「已经存在」而报错。
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import PROJECT_ROOT
from app.models import Guideline, MetricDict

# 指南语料目录。放在项目内而不是可配置路径：示例语料是代码资产，要跟着版本走。
GUIDELINE_DIR = PROJECT_ROOT / "data" / "guidelines"
DEMO_GUIDELINE_FILE = GUIDELINE_DIR / "diet_guide.md"
DEMO_GUIDELINE_VERSION = "v1"
DEMO_GUIDELINE_PUBLISHER = "知衡示例编委会"

# 分类只用这五类：与体检报告的科室/大类分组一致，前端看板按它分组展示。
# 允许新增，但必须先同步 intake 的抽取规则与前端分组，所以这里显式列成常量。
METRIC_CATEGORIES = (
    "morphology",
    "cardiovascular",
    "metabolic",
    "liver_kidney",
    "ultrasound",
)

# 24 项成人常用指标。参考区间取「通用成人参考范围」的保守值，仅用于演示：
# 真实机构会按性别/年龄/检验方法下发自己的区间，这正是 metric_dict 要可配的原因。
METRIC_DEFS: list[dict] = [
    # —— 形态学（血常规）——
    {"code": "wbc", "name_cn": "白细胞计数", "unit": "10^9/L", "category": "morphology",
     "ref_low": 3.5, "ref_high": 9.5, "display_order": 1},
    {"code": "rbc", "name_cn": "红细胞计数", "unit": "10^12/L", "category": "morphology",
     "ref_low": 3.8, "ref_high": 5.8, "display_order": 2},
    {"code": "hgb", "name_cn": "血红蛋白", "unit": "g/L", "category": "morphology",
     "ref_low": 115.0, "ref_high": 175.0, "display_order": 3},
    {"code": "hct", "name_cn": "红细胞压积", "unit": "%", "category": "morphology",
     "ref_low": 35.0, "ref_high": 50.0, "display_order": 4},
    {"code": "plt", "name_cn": "血小板计数", "unit": "10^9/L", "category": "morphology",
     "ref_low": 125.0, "ref_high": 350.0, "display_order": 5},
    # —— 心血管 ——
    {"code": "sbp", "name_cn": "收缩压", "unit": "mmHg", "category": "cardiovascular",
     "ref_low": 90.0, "ref_high": 139.0, "display_order": 6},
    {"code": "dbp", "name_cn": "舒张压", "unit": "mmHg", "category": "cardiovascular",
     "ref_low": 60.0, "ref_high": 89.0, "display_order": 7},
    {"code": "hr", "name_cn": "静息心率", "unit": "次/分", "category": "cardiovascular",
     "ref_low": 60.0, "ref_high": 100.0, "display_order": 8},
    {"code": "map", "name_cn": "平均动脉压", "unit": "mmHg", "category": "cardiovascular",
     "ref_low": 70.0, "ref_high": 105.0, "display_order": 9},
    # —— 代谢（血糖/血脂/体型）——
    {"code": "fbg", "name_cn": "空腹血糖", "unit": "mmol/L", "category": "metabolic",
     "ref_low": 3.9, "ref_high": 6.1, "display_order": 10},
    {"code": "hba1c", "name_cn": "糖化血红蛋白", "unit": "%", "category": "metabolic",
     "ref_low": 4.0, "ref_high": 6.0, "display_order": 11},
    {"code": "bmi", "name_cn": "体重指数", "unit": "kg/m²", "category": "metabolic",
     "ref_low": 18.5, "ref_high": 23.9, "display_order": 12},
    {"code": "tc", "name_cn": "总胆固醇", "unit": "mmol/L", "category": "metabolic",
     "ref_low": 0.0, "ref_high": 5.2, "display_order": 13},
    {"code": "tg", "name_cn": "甘油三酯", "unit": "mmol/L", "category": "metabolic",
     "ref_low": 0.0, "ref_high": 1.7, "display_order": 14},
    {"code": "ldl_c", "name_cn": "低密度脂蛋白胆固醇", "unit": "mmol/L", "category": "metabolic",
     "ref_low": 0.0, "ref_high": 3.4, "display_order": 15},
    {"code": "hdl_c", "name_cn": "高密度脂蛋白胆固醇", "unit": "mmol/L", "category": "metabolic",
     "ref_low": 1.0, "ref_high": 1.6, "display_order": 16},
    # —— 肝功能 / 肾功能 ——
    {"code": "alt", "name_cn": "丙氨酸氨基转移酶", "unit": "U/L", "category": "liver_kidney",
     "ref_low": 9.0, "ref_high": 50.0, "display_order": 17},
    {"code": "ast", "name_cn": "天门冬氨酸氨基转移酶", "unit": "U/L", "category": "liver_kidney",
     "ref_low": 15.0, "ref_high": 40.0, "display_order": 18},
    {"code": "ggt", "name_cn": "γ-谷氨酰转移酶", "unit": "U/L", "category": "liver_kidney",
     "ref_low": 10.0, "ref_high": 60.0, "display_order": 19},
    {"code": "cr", "name_cn": "肌酐", "unit": "μmol/L", "category": "liver_kidney",
     "ref_low": 57.0, "ref_high": 111.0, "display_order": 20},
    {"code": "ua", "name_cn": "血尿酸", "unit": "μmol/L", "category": "liver_kidney",
     "ref_low": 208.0, "ref_high": 428.0, "display_order": 21},
    # —— 超声（半定量：0/0 表示「不应出现」，出现即异常）——
    {"code": "carotid_imt", "name_cn": "颈动脉内中膜厚度", "unit": "mm", "category": "ultrasound",
     "ref_low": 0.0, "ref_high": 1.0, "display_order": 22},
    {"code": "fatty_liver_grade", "name_cn": "脂肪肝分级", "unit": "级", "category": "ultrasound",
     "ref_low": 0.0, "ref_high": 0.0, "display_order": 23},
    {"code": "kidney_stone_mm", "name_cn": "肾结石最大径", "unit": "mm", "category": "ultrasound",
     "ref_low": 0.0, "ref_high": 4.0, "display_order": 24},
]


def seed_metric_dict(db: Session) -> int:
    """按 code upsert 指标字典，返回新插入条数（已存在的只同步，不计数）。

    为什么以 code 为幂等键：code 是报告抽取、方案 claim、评测金标准里共同引用的稳定主键，
    它一旦变化历史数据就指向空气；而 name_cn / 参考区间属于展示与判定口径，
    会随指南修订变化，重跑种子即可同步，不必手写 UPDATE。

    事务由调用方控制（脚本里 session_scope，测试里自己 commit）。
    """
    existing = {row.code: row for row in db.scalars(select(MetricDict))}

    created = 0
    for item in METRIC_DEFS:
        row = existing.get(item["code"])
        if row is None:
            db.add(MetricDict(**item))
            created += 1
            continue
        for field, value in item.items():
            if getattr(row, field) != value:
                setattr(row, field, value)

    db.flush()
    return created


def _read_heading(text: str) -> str:
    """取首个一级标题当指南标题：题名和文件名解耦，改文件名不影响幂等键。"""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("# "):
            return stripped[2:].strip()
    return ""


def seed_demo_guideline(db: Session, org_id: str) -> Guideline | None:
    """把示例指南灌进知识库；kb 模块尚未就绪时安静返回 None。

    为什么先查库再调 ingest：ingest_guideline 自身按 title:version 幂等，
    但它会跑完整的三段 job（切分→向量化→建索引），开发期重跑 bootstrap
    不该再烧一次模型调用。查到了就直接复用。

    kb 模块是并行开发的，可能连 service.py 都还不存在——种子阶段不能因为这个失败，
    否则迁移/种子这条链会把别人的未完成状态当成自己的 bug。
    """
    if not DEMO_GUIDELINE_FILE.exists():
        return None

    text = DEMO_GUIDELINE_FILE.read_text(encoding="utf-8")
    title = _read_heading(text) or DEMO_GUIDELINE_FILE.stem

    existing = db.scalar(
        select(Guideline).where(
            Guideline.org_id == org_id,
            Guideline.title == title,
            Guideline.version == DEMO_GUIDELINE_VERSION,
        )
    )
    if existing is not None:
        return existing

    try:
        from app.modules.kb.service import ingest_guideline
    except ImportError:
        # kb 还在并行开发中：示例指南留到后续重跑 bootstrap 时再入库
        return None

    return ingest_guideline(
        db,
        org_id=org_id,
        title=title,
        publisher=DEMO_GUIDELINE_PUBLISHER,
        version=DEMO_GUIDELINE_VERSION,
        text=text,
    )
