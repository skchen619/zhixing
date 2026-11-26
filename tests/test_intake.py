"""intake 模块测试：抽取内核 + 流水线幂等 + 三级门禁 + HTTP 层。

测试策略：
- 抽取内核用「真实文本」直接测（不依赖 PDF 生成质量），只有端到端用例走 PDF；
- 门禁用例刻意制造「顺序错误 / 并发版本冲突 / 生效后重复确认」，因为这些才是真实业务里会出事的地方；
- 每份 PDF 的「报告编号」都不同：数据库是 session 级共享的，同 sha256 会命中幂等，
  测试之间就会互相污染（这条坑踩过一次，写在注释里免得后人重犯）；
- 一律用离线 fake 模型与 SQLite，保证 CI/本机零依赖可跑。
"""
from __future__ import annotations

import datetime as dt
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.core.errors import ErrorCode
from app.core.fonts import cjk_font_path
from app.models.base import utcnow
from app.models.domain import Customer, Org
from app.models.intake import REV_CONFIRMED, REV_EFFECTIVE, ExamReport, ExamRevision, MetricValue
from app.models.ops import Job
from app.modules.intake import service
from app.modules.intake.extractor import extract_from_text

# 典型体检报告文本：故意混入「08 空腹血糖」序号前缀、箭头符号、无单位的 BMI 等真实噪声
REPORT_TEXT = """康衡合成测试体检中心 健康体检报告
姓名：林知远    性别：男    年龄：36 岁
体检日期：2026-09-01    报告编号：SYN-EXAM-20260901-001
08 空腹血糖(FBG) 7.32 mmol/L 3.9-6.1 偏高
甘油三酯(TG) 2.15 mmol/L 0.00-1.70 ↑
总胆固醇(TC) 5.60 mmol/L 0.00-5.20 偏高
BMI 27.7 18.5-23.9
丙氨酸氨基转移酶(ALT) 41 U/L 9-50
血尿酸(UA) 460 μmol/L 208-428 偏高
医生判断：腹部超声提示肝脏回声密集增强，考虑轻度脂肪肝。
建议：控制饮食、增加运动，3 个月后复查。
"""


def _render_pdf(text: str) -> bytes:
    from fpdf import FPDF

    pdf = FPDF(unit="mm", format="A4")
    pdf.add_page()
    pdf.add_font("simhei", "", cjk_font_path())
    for index, line in enumerate(text.strip().splitlines()):
        pdf.set_font("simhei", size=14 if index == 0 else 10)
        pdf.cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


@pytest.fixture()
def make_report_pdf():
    """生成互不相同的报告 PDF（靠报告编号制造 sha256 差异）。"""
    counter = {"n": 0}

    def _make(tag: str = "") -> bytes:
        counter["n"] += 1
        marker = f"SYN-{tag or 'case'}-{counter['n']:03d}"
        return _render_pdf(REPORT_TEXT.replace("SYN-EXAM-20260901-001", marker))

    return _make


def _upload(db, org_id: str, data: bytes):
    report, job, created = service.create_report(
        db, org_id=org_id, customer_id=None, filename="report.pdf", data=data,
        report_date=dt.date(2026, 9, 1),
    )
    db.commit()
    return report, job, created


def _advance_to_confirmed(db, report_id: str, org_id: str, actor: str = "usr_test") -> dict:
    """把一份报告推进到「已确认基础信息 + 指标全部采纳」的状态，返回 detail。"""
    detail = service.get_report_detail(db, report_id, org_id=org_id)
    service.confirm_basic(db, report_id, org_id=org_id, actor_id=actor,
                          patch={"name": "林知远", "gender": "male"})
    db.commit()
    service.review_metrics(
        db, report_id, org_id=org_id, actor_id=actor,
        items=[{"metric_code": m["metric_code"], "action": "adopted"}
               for m in detail["current_revision"]["metrics"]],
    )
    db.commit()
    return service.get_report_detail(db, report_id, org_id=org_id)


# ---------------------------------------------------------------------------
# 1. 抽取内核
# ---------------------------------------------------------------------------
def test_extract_from_text_keeps_source_quote_and_page():
    draft = extract_from_text([REPORT_TEXT], llm=None)

    codes = {item.metric_code for item in draft.metrics}
    assert {"fbg", "tg", "bmi"}.issubset(codes), f"关键指标没抽到: {codes}"
    for item in draft.metrics:
        # 可溯源是本项目的硬承诺：没有引文与页码的指标不允许出现
        assert item.source_quote and item.source_quote.strip()
        assert item.page_no >= 1
        assert item.confidence > 0

    fbg = next(item for item in draft.metrics if item.metric_code == "fbg")
    assert fbg.value_num == pytest.approx(7.32)
    assert fbg.unit == "mmol/L"
    assert fbg.judgment == "high"
    assert next(item for item in draft.metrics if item.metric_code == "tg").judgment == "high"
    assert next(item for item in draft.metrics if item.metric_code == "bmi").value_num == pytest.approx(27.7)

    assert draft.basic.name == "林知远"
    assert draft.basic.gender == "male"
    assert draft.basic.report_date == dt.date(2026, 9, 1)
    # 医生结论只做原文搬运，允许不改写；「医生判断」这类抬头必须能进结论区
    assert any("脂肪肝" in note for note in draft.doctor_notes), draft.doctor_notes


# ---------------------------------------------------------------------------
# 2. 流水线幂等
# ---------------------------------------------------------------------------
def test_upload_is_idempotent_by_file_sha(db, org_id, make_report_pdf):
    data = make_report_pdf("idem")
    report, job, created = _upload(db, org_id, data)
    assert created is True
    assert job is not None and job.status == "succeeded"
    assert report.status in {"extracted", "reviewing"}

    again, job2, created2 = _upload(db, org_id, data)
    assert created2 is False, "同一份文件重复上传必须命中幂等"
    assert again.id == report.id
    assert job2 is not None and job2.id == job.id
    assert db.scalar(select(func.count()).select_from(Job).where(Job.related_id == report.id)) == 1


# ---------------------------------------------------------------------------
# 3. 门禁：顺序 / 生效后状态 / 并发版本
# ---------------------------------------------------------------------------
def test_gate_order_is_enforced(db, org_id, make_report_pdf):
    report, _job, _created = _upload(db, org_id, make_report_pdf("order"))

    with pytest.raises(HTTPException) as excinfo:
        service.confirm_effective(db, report.id, org_id=org_id, actor_id="usr_test")
    db.rollback()
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail["code"] == ErrorCode.INVALID_STATE

    # 没确认基础信息就改指标同样被挡住（「保存 ≠ 生效」的另一半）
    with pytest.raises(HTTPException) as excinfo2:
        service.review_metrics(db, report.id, org_id=org_id, actor_id="usr_test",
                               items=[{"metric_code": "fbg", "action": "adopted"}])
    db.rollback()
    assert excinfo2.value.detail["code"] == ErrorCode.INVALID_STATE


def test_full_gates_switch_effective_pointer(db, org_id, make_report_pdf):
    report, _job, _created = _upload(db, org_id, make_report_pdf("full"))
    detail = _advance_to_confirmed(db, report.id, org_id)
    revision_id = detail["current_revision"]["id"]

    revision = service.confirm_effective(db, report.id, org_id=org_id, actor_id="usr_test")
    db.refresh(report)

    assert revision.id == revision_id
    assert revision.status == REV_EFFECTIVE
    assert revision.confirmed_by == "usr_test"
    assert revision.snapshot_json, "生效时必须冻结快照"
    assert report.effective_revision_id == revision.id
    assert report.status == "effective"

    pending = db.scalar(
        select(func.count()).select_from(MetricValue).where(
            MetricValue.revision_id == revision.id, MetricValue.review_status == "pending"
        )
    )
    assert pending == 0, "生效了但还有指标没人审过"

    # 生效后不允许再走基础信息确认（重复确认会制造第二套「事实」）
    with pytest.raises(HTTPException) as excinfo:
        service.confirm_basic(db, report.id, org_id=org_id, actor_id="usr_test", patch={"name": "别人"})
    db.rollback()
    assert excinfo.value.detail["code"] == ErrorCode.INVALID_STATE


def test_review_corrected_recomputes_judgment_and_blocks_stale_version(db, org_id, make_report_pdf):
    report, _job, _created = _upload(db, org_id, make_report_pdf("correct"))
    detail = service.get_report_detail(db, report.id, org_id=org_id)
    fbg = next(m for m in detail["current_revision"]["metrics"] if m["metric_code"] == "fbg")

    service.confirm_basic(db, report.id, org_id=org_id, actor_id="usr_test", patch={"name": "林知远"})
    db.commit()

    with pytest.raises(HTTPException) as stale:
        service.review_metrics(
            db, report.id, org_id=org_id, actor_id="usr_test",
            items=[{"metric_code": "fbg", "action": "corrected", "value_num": 5.1,
                    "row_version": fbg["row_version"] + 99}],
        )
    db.rollback()
    assert stale.value.status_code == 409

    service.review_metrics(
        db, report.id, org_id=org_id, actor_id="usr_test",
        items=[{"metric_code": "fbg", "action": "corrected", "value_num": 5.1,
                "row_version": fbg["row_version"]}],
    )
    db.commit()

    row = db.scalar(
        select(MetricValue).where(MetricValue.revision_id == detail["current_revision"]["id"],
                                  MetricValue.metric_code == "fbg")
    )
    assert row.value_num == pytest.approx(5.1)
    assert row.judgment == "normal"
    assert row.review_status == "corrected"
    assert row.reviewed_by == "usr_test"


# ---------------------------------------------------------------------------
# 4. 看板
# ---------------------------------------------------------------------------
def test_metrics_summary_reflects_reviews(db, org_id, make_report_pdf):
    report, _job, _created = _upload(db, org_id, make_report_pdf("summary"))
    _advance_to_confirmed(db, report.id, org_id)
    summary = service.metrics_summary(db, org_id)
    assert isinstance(summary, dict) and summary
    assert str(summary), "看板不能是空结构"


# ---------------------------------------------------------------------------
# 5. HTTP 层（接口与 service 行为必须一致，不能有两条分叉）
# ---------------------------------------------------------------------------
def test_http_upload_and_detail(client, make_report_pdf):
    data = make_report_pdf("http")
    response = client.post(
        "/api/v1/intake/reports",
        files={"file": ("report.pdf", data, "application/pdf")},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["created"] is True
    assert body["job"]["status"] == "succeeded"
    # 4 段：ocr 阶段是 OCR 接入后新增的，文本 PDF 会标记 skipped 但仍占位（前端统一渲染进度）
    assert [stage["name"] for stage in body["job"]["stages"]] == ["parse_pdf", "ocr", "extract", "validate"]

    detail = client.get(f"/api/v1/intake/reports/{body['report_id']}")
    assert detail.status_code == 200
    assert detail.json()["current_revision"]["metrics"]

    again = client.post(
        "/api/v1/intake/reports",
        files={"file": ("report.pdf", data, "application/pdf")},
    )
    assert again.status_code == 200
    assert again.json()["created"] is False
    assert again.json()["report_id"] == body["report_id"]


def test_http_metrics_summary(client):
    response = client.get("/api/v1/intake/metrics/summary")
    assert response.status_code == 200
    assert isinstance(response.json(), dict)


# ---------------------------------------------------------------------------
# 6. 坏输入的防守：解析失败/指标不足的报告不能被"硬推"到生效
# ---------------------------------------------------------------------------
def _make_failed_report(db, org_id: str, metric_count: int = 2) -> ExamReport:
    """造一份「解析失败但留下了 draft 修订」的报告（pipeline 在 validate 阶段失败时就是这个形态）。"""
    customer = Customer(org_id=org_id, name=f"失败客户-{uuid.uuid4().hex[:6]}", source_system="manual")
    db.add(customer)
    db.flush()
    report = ExamReport(
        org_id=org_id,
        customer_id=customer.id,
        status="failed",
        file_key="reports/failed.pdf",
        file_sha256=uuid.uuid4().hex,
        received_at=utcnow(),
        error_code="EXTRACTION_FAILED",
    )
    db.add(report)
    db.flush()
    revision = ExamRevision(report_id=report.id, rev_no=1, status="draft", extractor_version="rule-v1")
    db.add(revision)
    db.flush()
    for index in range(metric_count):
        db.add(MetricValue(
            revision_id=revision.id, metric_code=f"mx{index}", name_cn=f"残留指标{index}",
            value_num=1.0, unit="x", judgment="normal", review_status="pending", confidence=0.9,
        ))
    db.commit()
    return report


def test_failed_report_cannot_pass_any_gate(db, org_id):
    """解析失败（不足 MIN_METRICS）的报告：门禁 1 与门禁 3 都必须拦，不能靠"点按钮"变成有效档案。"""
    report = _make_failed_report(db, org_id, metric_count=2)

    with pytest.raises(HTTPException) as excinfo:
        service.confirm_basic(db, report.id, org_id=org_id, actor_id="usr_test", patch={"name": "失败客户"})
    db.rollback()
    assert excinfo.value.status_code == 400
    assert excinfo.value.detail["code"] == ErrorCode.INVALID_STATE

    # 即使有人直接在库里把修订改成 confirmed（模拟绕过前端），门禁 3 也不能放行
    revision = db.scalar(select(ExamRevision).where(ExamRevision.report_id == report.id))
    revision.status = REV_CONFIRMED
    for metric in revision.metrics:
        metric.review_status = "adopted"
    db.commit()

    with pytest.raises(HTTPException) as excinfo2:
        service.confirm_effective(db, report.id, org_id=org_id, actor_id="usr_test")
    db.rollback()
    assert excinfo2.value.detail["code"] == ErrorCode.INVALID_STATE
    db.refresh(report)
    assert report.status == "failed", "失败报告不许被推成 effective"


def test_same_file_two_orgs_get_independent_reports_and_jobs(db, org_id, make_report_pdf):
    """同一份文件被两个机构上传：报告与 job 必须各自独立（幂等键要带 org）。"""
    data = make_report_pdf("cross-org")
    other = Org(id="org_test_other", name="另一家机构", slug="other-org")
    db.add(other)
    db.commit()

    report_a, job_a, created_a = _upload(db, org_id, data)
    report_b, job_b, created_b = _upload(db, other.id, data)

    assert created_a and created_b, "不同机构上传同一文件都应当新建自己的报告"
    assert report_a.id != report_b.id and report_a.org_id != report_b.org_id
    assert job_a.id != job_b.id, "job 幂等键必须按机构隔离，不能跨机构复用"
    assert job_b.related_id == report_b.id
    assert report_b.status != "uploaded", "B 机构的报告也必须被自己的 job 解析，而不是停在 uploaded"

# ---------------------------------------------------------------------------
# 基础信息：「标签行 / 值行」竖排版式（外部报告常见，如 11_叶嘉禾）
# ---------------------------------------------------------------------------
VERTICAL_BASIC_TEXT = """康衡合成测试体检中心
软件输入验证资料 · 非真实患者
SYN-EXAM-20260907-011 | 叶嘉禾（虚构）
第 1 页 / 共 2 页
综合健康体检报告
合成测试样本 11 / 报告编号 SYN-EXAM-20260907-011
一、客户基本信息
姓名
叶嘉禾
性别 / 年龄
女 / 58岁
出生日期
1968-01-27
体检日期
2026-09-07
客户编号
SYN-CUSTOMER-011
报告日期
2026-09-08
二、24项检测指标
第1-12项
"""


def test_parse_basic_vertical_label_layout():
    """标签与值分行时，姓名/性别/出生日期/体检日期都要抽到（不能只抽到姓名）。"""
    from app.modules.intake import rules

    basic = rules.parse_basic([VERTICAL_BASIC_TEXT])

    assert basic.name == "叶嘉禾"
    assert basic.gender == "female", "「性别 / 年龄」换行后跟「女 / 58岁」这种版式要能识别"
    assert basic.birth_date is not None and str(basic.birth_date) == "1968-01-27"
    assert basic.report_date is not None and str(basic.report_date) == "2026-09-07"
    assert basic.confidence == 1.0


def test_extraction_failure_report_is_reparsed_on_reupload(db, org_id):
    """EXTRACTION_FAILED（指标不足）的旧报告：同一文件重传要能重跑，而不是永远拿旧失败记录。

    背景：库里 11-21 之前建的失败报告是旧版本流水线产出的；修好规则后用户会「重新上传」，
    如果 EXTRACTION_FAILED 不在可重试集合里，重传只会命中幂等、永远不变。
    """
    from app.core.errors import AppError

    thin_report = """健康体检报告
姓名：林知远    性别：男    体检日期：2026-09-01
空腹血糖(FBG) 7.32 mmol/L 3.9-6.1 偏高
甘油三酯(TG) 2.15 mmol/L 0.00-1.70 ↑
"""
    data = _render_pdf(thin_report)
    with pytest.raises(AppError):
        _upload(db, org_id, data)
    db.rollback()

    report = db.scalar(select(ExamReport).order_by(ExamReport.created_at.desc()).limit(1))
    assert report is not None and report.error_code == "EXTRACTION_FAILED"
    job = db.scalar(select(Job).where(Job.related_id == report.id))
    attempts_before = max(stage.attempts for stage in job.stages)

    with pytest.raises(AppError):
        _upload(db, org_id, data)  # 重传同一文件
    db.rollback()
    db.refresh(job)
    attempts_after = max(stage.attempts for stage in job.stages)
    assert attempts_after > attempts_before, "重传应触发重跑（受 MAX_REPARSE_ATTEMPTS 上限约束）"