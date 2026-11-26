# 模块契约（并行开发的唯一约定）

> 本文件是「地基」与四个模块之间的接口约定。**改这里之前先在群里说一声**，否则并行开发会互相踩。
> 所有代码：Python 3.11+，同步 SQLAlchemy 2.0，中文注释，函数级 docstring 说清「为什么」而不是「做了什么」。

## 0. 运行环境（这台机器上已验证可跑）

```powershell
# 依赖已装在 .pylibs（不在系统里），必须带 PYTHONPATH
$env:PYTHONPATH='C:\Users\86159\Documents\deepseek-harness\default-workspace\.pylibs'
$py='C:\Users\86159\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe'
cd F:\DeepSeek Harness\workspace\zhixing

& $py -m pytest tests -q                 # 跑测试
& $py -m uvicorn app.main:app --port 8000 # 启服务（可选）
& $py -m alembic upgrade head            # 迁移（SQLite 开发库）
```

已安装的包：`fastapi uvicorn sqlalchemy alembic pydantic pydantic-settings httpx pypdf fpdf2 pytest python-multipart`。
**没有安装** celery / redis / pgvector / numpy / pandas / pg 驱动，不要 import 它们（celery 只能在 `task_mode=celery` 分支里延迟导入）。
不要执行 `pip install`（会失败）。

## 1. 目录与写文件边界

| 谁 | 只能写这些 |
| --- | --- |
| 地基（Lead） | `pyproject.toml` `.env.example` `alembic.ini` `alembic/env.py` `app/core/**` `app/models/**` `app/llm/**` `app/api/**` `app/main.py` `tests/conftest.py` `README.md` `docs/CONTRACTS.md` |
| 迁移/种子 | `alembic/versions/**` `app/core/seed.py` `scripts/dev_bootstrap.py` `data/guidelines/**` `tests/test_schema.py` `tests/test_seed.py` |
| intake | `app/modules/intake/**` `tests/test_intake.py` `tests/fixtures/intake/**` |
| kb + plan | `app/modules/kb/**` `app/modules/plan/**` `tests/test_kb.py` `tests/test_plan.py` |
| eval | `app/modules/eval/**` `scripts/make_eval_set.py` `scripts/run_eval.py` `tests/test_eval.py` `docs/EVAL.md` |

`app/core/seed.py` 由「迁移/种子」负责人创建，其他人只读调用。

## 2. 已完成的地基 API（直接用，别重复实现）

```python
from app.core.config import settings          # 所有配置项；settings.is_postgres / retrieval_top_k / citation_min_similarity
from app.core.db import SessionLocal, session_scope, engine
from app.core.ids import new_id               # new_id("rep") -> "rep_3f2a..."
from app.core.errors import AppError, ErrorCode
from app.core.storage import get_storage      # save_bytes(data, prefix, filename)->key / read_bytes(key) / local_path(key)
from app.core.audit import log_audit          # log_audit(db, org_id=, action=, object_type=, object_id=, before=, after=)
from app.core.trace import record_trace, trace_error
from app.core.jobs import get_or_create_job, ensure_stages, run_stages
from app.llm.registry import get_llm          # BaseLLM：chat(user)/chat_structured(user, schema)/embed(texts)
```

`app/models/*` 里已有全部表（21 张），字段别改；**需要新字段就找 Lead**。常用常量：
`app.models.intake`: `REPORT_*` `REV_*`；`app.models.plan`: `PLAN_*` `CLAIM_*`；`app.models.ops`: `JOB_*` `STAGE_*`。

## 3. job / stage 用法（报告解析、指南入库都要用）

```python
job, created = get_or_create_job(db, org_id=org_id, kind="report_parse",
                                 idempotency_key=f"report:{sha256}", payload={...},
                                 related_type="exam_report", related_id=report.id)
stages = ensure_stages(db, job, ["parse_pdf", "extract", "validate"])
db.commit()

def handle_parse(job, stage):
    ...
    return {"pages": 3}          # 返回值合并进 stage.checkpoint_json

def handle_extract(job, stage):
    pages = stage.checkpoint_json["pages"]   # 断点续跑的用法：拿上一步的产物
    ...

run_stages(db, job, {"parse_pdf": handle_parse, "extract": handle_extract, "validate": handle_validate})
```

`run_stages` 内部提交事务；handler 里不要自己 commit，也不要吞异常（异常会被落成 `stage.error_code` 并抛给调用方）。

## 4. intake 对外接口（intake 负责人实现，其他人调用）

```python
# app/modules/intake/pipeline.py
def parse_report_job(db: Session, job: Job) -> None
    """执行 job 的 3 个阶段：parse_pdf → extract → validate，把抽取结果写成 ExamRevision(draft) + MetricValue。"""

# app/modules/intake/service.py（facade；实现按用例拆分）
#   constants.py 门禁白名单/可重试错误码/job 完成状态
#   common.py   共享查询/展示/快照 helper（依赖 models/core/rules/extractor）
#   reads.py    详情/原件/列表
#   lifecycle.py 创建/删除/重解析/_resolve_customer
#   review.py   三门禁
#   dashboard.py 看板统计
def create_report(db, *, org_id, customer_id: str | None, filename: str, data: bytes,
                  report_date=None, source_system="upload") -> tuple[ExamReport, Job, bool]
    """幂等：同 org 下同 sha256 的报告已存在时直接返回旧的 (report, job, created=False)。"""

def get_report_detail(db, report_id: str) -> dict            # 含 revisions / metrics / job stages
def confirm_basic(db, report_id: str, *, actor_id: str, patch: dict) -> ExamRevision      # 门禁1
def review_metrics(db, report_id: str, *, actor_id: str, items: list[dict]) -> ExamRevision  # 门禁2
def confirm_effective(db, report_id: str, *, actor_id: str) -> ExamRevision                 # 门禁3
def metrics_summary(db, org_id: str) -> dict                 # 看板：异常项数、采纳率、低置信度待审数

# app/modules/intake/extractor.py
def extract_from_text(pages: list[str], *, llm=None) -> "ExtractionDraft"
    """规则优先 + LLM 兜底；返回 pydantic 模型（schemas.ExtractionDraft）。"""

# app/modules/intake/schemas.py（pydantic）
class BasicField(BaseModel): name/gender/birth_date/report_date/... 
class MetricItemDraft(BaseModel): metric_code: str; value_num: float|None; unit: str;
    source_quote: str; page_no: int; confidence: float; judgment: str
class ExtractionDraft(BaseModel): basic: BasicField; metrics: list[MetricItemDraft]; doctor_notes: list[str]
```

抽取要求：**每个指标必须带 `source_quote`（原文引文）与 `page_no`**；置信度 < 0.6 的字段进人工队列（`review_status="pending"`）。

## 5. kb / plan 对外接口（kb+plan 负责人实现，eval 会调用）

```python
# app/modules/kb/service.py
def ingest_guideline(db, *, org_id: str | None, title: str, publisher: str, version: str,
                     text: str, effective_date=None) -> Guideline
    """job/stage 三段：chunk（条款切分）→ embed（向量化）→ index（写库并建索引）。幂等键=title:version。"""
def get_guideline_detail(db, guideline_id: str) -> dict

# app/modules/kb/chunking.py
def chunk_guideline(text: str, *, title: str = "") -> list["ChunkDraft"]
    # ChunkDraft: seq, clause_no, heading_path, text, char_start, char_end, token_count

# app/modules/kb/retriever.py
class Hit(BaseModel): chunk_id/guideline_id/clause_no/heading_path/text
    score_vector/score_bm25/score_fused/score_rerank
class RetrievalResult(BaseModel): query: str; hits: list[Hit]; top_score: float; used_rerank: bool

def retrieve(db, *, org_id: str | None, query: str, top_k: int | None = None,
             guideline_ids: list[str] | None = None) -> RetrievalResult
    """混合召回（向量 + BM25）→ RRF 融合 → rerank 取 top_k。实现须在纯 SQLite 下可跑
    （没有 pgvector 时用 Python 算余弦，见 config.settings.is_postgres 分支）。"""

# app/modules/kb/citation.py
class ValidatedClaim(BaseModel): text/domain/metric_refs/evidence_chunk_ids/status
    min_similarity/reject_reason
def validate_claims(db, *, org_id, claims: list["ClaimDraft"], retrieval: RetrievalResult,
                    metric_codes: set[str]) -> list[ValidatedClaim]
    """逐条校验：evidence id 必须在本次召回集里；相似度 < settings.citation_min_similarity
    或 metric_code 不在该客户生效修订里 → 该条 rejected/needs_human。"""

# app/modules/plan/generator.py
def generate_plan(db, *, org_id: str, revision_id: str, start_date=None) -> Plan
    """1) 取生效修订的指标与异常项 2) 检索指南 3) 结构化生成 claims（必须带 evidence_ids）
    4) validate_claims 5) 全部被拒 → Plan(refusal_reason=...) 不产出可签发方案；
    6) 生成 28 天任务（W1D1~W4D7）。"""
# app/modules/plan/service.py
def get_plan(db, plan_id) -> dict
def approve_plan(db, plan_id, *, actor_id: str, note: str = "") -> Plan   # 门禁4：冻结 snapshot_json
def reject_plan(db, plan_id, *, actor_id: str, reason: str) -> Plan
```

## 6. eval 对外接口（eval 负责人实现）

```python
# app/modules/eval/dataset.py
def build_dataset(out_dir: Path, *, extraction: int = 20, qa: int = 20, refusal: int = 20) -> Path
    """生成合成体检报告 PDF + labels.jsonl（金标准）。写到 data/eval/<timestamp>/。"""

# app/modules/eval/metrics.py —— 纯函数，便于单测
def field_prf(gold: dict, pred: dict) -> dict          # 字段级 precision/recall/f1
def judgment_accuracy(gold: list[dict], pred: list[dict]) -> float
def recall_at_k(gold_chunk_ids: list[str], hit_ids: list[str], k: int) -> float
def mrr(gold_chunk_ids: list[str], hit_ids: list[str]) -> float
def citation_accuracy(gold: dict, claims: list[dict]) -> float
def refusal_correctness(gold: dict, plan: dict) -> float

# app/modules/eval/runner.py
def run_eval(db, *, dataset_dir: Path, limit: int | None = None, name: str = "baseline") -> dict
    """跑批 → 写 EvalRun/EvalResult → 输出 data/eval/<ts>/metrics.csv + report.md，返回指标字典。"""
```

## 7. 硬性约定

1. **AI 产出永不直接生效**：写库时 `status` 必须是 draft/pending，人工确认接口才升级状态。
2. **错误码**：业务异常统一抛 `AppError(ErrorCode.XXX, "中文说明", http_status)`；不要抛裸 ValueError 给接口层。
3. **不要新增第三方依赖**；不要改 `.env.example`（需要新配置项找 Lead）。
4. **测试**：每个模块至少 3 个测试（正常流 + 幂等/门禁 + 失败分支），必须能在 SQLite + fake LLM 下跑过。
5. **金额/延迟**：模型调用后必须调 `record_trace`（成本看板依赖它）。
6. 中文注释，不要写「这是一个函数」式的废话注释。

