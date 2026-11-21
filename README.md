# 知衡 · 检后健康干预平台（骨架版）

> 面向健康管理机构的检后服务：**体检报告 → 指标结构化 → 人工核对 → 可溯源干预方案 → 28 天计划 → 评测闭环**。
> 设计思路是「**AI 只出底稿，人点确认才生效**」——每条建议必须挂指南条款引用，服务端校验引用真实性，无依据就拒答。

这个仓库是**可运行的骨架**，不是只画了框的脚手架：默认配置下（SQLite + 离线假模型）零依赖就能跑通主链路和评测。

---

## 30 秒跑起来

不需要 Docker、不需要 API Key、不需要联网。

```powershell
# PowerShell（Windows）
py -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"

python -m uvicorn app.main:app --reload --port 8000
# 打开 http://127.0.0.1:8000/docs
```

```bash
# bash / macOS / Linux
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000
```

启动时自动建表（SQLite 开发模式）并写入演示机构/账号。三个自检接口：

| 接口 | 作用 |
| --- | --- |
| `GET /health` | 存活 |
| `GET /health/deps` | 数据库 / 存储 / 模型 / 任务模式 |
| `GET /health/workers` | job 状态分布 + 模型调用成本与延迟 |

## 接真实模型（3 步，约 15 分钟）

默认 `LLM_PROVIDER=fake`：离线、确定性、零成本，用来跑测试和演示链路。**换成通义千问只改配置、不动代码**——`app/llm/registry.py` 按 `LLM_PROVIDER` 选实现，所有业务模块只依赖 `BaseLLM` 抽象。

```dotenv
# 1) .env：前两行必填，其余可选
LLM_PROVIDER=qwen
DASHSCOPE_API_KEY=sk-xxxxxxxx
# CHAT_MODEL=qwen-plus            # 生成/抽取用的聊天模型
# EMBEDDING_MODEL=text-embedding-v3
# EMBEDDING_DIM=1024              # 必须与模型实际维度一致，否则检索静默失效
```

```bash
# 2) 预检（会真的花几分钱）：验证 chat / 结构化输出 / 向量维度，失败会给排查方向
python scripts/check_llm.py

# 3) 重建库 + 重灌语料 + 重定标 + 重跑评测
#    （向量模型变了，旧向量不可复用，必须删库重来）
rm var/dev.db                      # Windows: del var\dev.db
python scripts/dev_bootstrap.py
python scripts/check_llm.py --calibrate
python scripts/run_eval.py --dataset data/eval/base --limit 5
```

为什么第 3 步必须重定标：`fake` 是字符哈希向量，真实模型是语义向量，**两者分数分布差一个量级**；沿用 fake 下调好的 `RETRIEVAL_MIN_SCORE` 会出现「全拒答」或「全不拒答」。`--calibrate` 用「域内最低分 vs 域外最高分」取中位定标，可复现、可解释。

其他可选调优（都在 `app/llm/qwen.py`）：

| 想做的事 | 改哪里 |
| --- | --- |
| 让模型输出严格 JSON（DashScope 支持 json_object） | `qwen.py:43` payload 加 `"response_format": {"type": "json_object"}` |
| qwen3 系列关掉思考过程（省钱省时） | `qwen.py:43` payload 加 `"enable_thinking": False` |
| 校准成本单价 | `qwen.py:13-15` 的 `_PRICE_IN / _PRICE_OUT / _EMBED_PRICE` |

## 常用命令

```bash
alembic upgrade head            # 建表迁移（PostgreSQL 走这条；SQLite 开发模式启动时也会 create_all）
python scripts/dev_bootstrap.py # 种子数据：24 项指标字典 + 示例指南
python scripts/check_llm.py     # 模型预检；--calibrate 重新定标检索/引用阈值
python scripts/make_eval_set.py --out data/eval/base            # 生成合成评测集
python scripts/run_eval.py --dataset data/eval/base --limit 5   # 离线评测（分层指标 + report.md）
python scripts/eval_citation.py --dataset data/eval/base --limit 5  # 端到端引用率（真的走门禁+方案）
python scripts/smoke_e2e.py     # 一条命令跑通「上传→门禁→检索→方案→签发→评测」
pytest -q                       # 全部测试（50 个，离线可跑）
```

## 已跑通的基线（离线 fake 模型 + SQLite，20 条评测用例）

| 层 | 指标 | 值 | 说明 |
| --- | --- | ---: | --- |
| 抽取 | `field_f1` | 0.76 | 含缺失字段 / 单位混用 / 乱序版式难例；纯正常样本接近 1.0 |
| 判定 | `judgment_accuracy` | 0.76 | 与抽取失分同源 |
| 检索 | `recall_at_5` / `mrr` | 1.00 / 1.00 | **同源语料内上限**，真实跨文档会掉 |
| 生成 | `refusal_correctness` | 1.00 | 政策闸门（处方/开药/剂量）+ 证据闸门 |
| 生成 | 引用准确率（端到端） | 1.00 | 离线模型直接从召回集选引用，属天花板，换真模型才是真实值 |
| 系统 | 成本 / P95 | 0 / 0ms | fake 模型不计费；换 qwen 后才有意义 |

> 口径与「为什么这些数字不能当模型效果」的说明见 [docs/EVAL.md](docs/EVAL.md)。
> **换成真实模型后必须重跑，并把简历里的数字换成实测值。**

## 目录结构

```
app/
  core/        配置 / 数据库 / 统一错误码 / job-stage 骨架 / 存储 / 审计 / 模型埋点
  models/      21 张表（机构、客户、报告与修订、指标值、指南与分片、方案与 claim、job、trace、评测）
  llm/         模型抽象：fake（离线确定性）/ qwen（百炼 OpenAI 兼容协议）
  api/         依赖（演示身份）与路由汇总
  modules/
    intake/    报告接入：PDF 解析 → 规则+LLM 抽取 → 三级门禁 → 生效
    kb/        知识层：条款切分 → 向量 → BM25+向量混合召回 → RRF → 重排
    plan/      方案：结构化生成 claims → 引用校验 → 28 天任务 → 人工签发冻结快照
    eval/      评测：合成数据集 → 跑批 → 分层指标 → CSV/Markdown 报告
alembic/       迁移脚本
scripts/       引导、造数据、跑评测
tests/         pytest（全部离线可跑）
docs/          CONTRACTS.md（模块契约）/ EVAL.md（指标口径）
```

## 核心设计（面试可以直接讲这几条）

1. **AI 产出永不直接生效**：抽取结果、方案草稿的状态初值都是 `draft` / `pending`；只有带 `confirmed_by` / `approved_by` 的记录才能被下游引用。
2. **版本化而不是覆盖**：报告有修订 `rN`，`exam_report.effective_revision_id` 指向最近一次人工确认的版本；签发方案时把正文、引用、任务冻结进 `snapshot_json`，报告改版不会悄悄改变已签发内容。
3. **引用校验在服务端**：模型输出的每条 claim 都必须给 `evidence_chunk_ids`；服务端逐条校验「该 chunk 是否真的在本次召回集里」「相似度是否过阈值」「引用的指标是否真的在这个客户的生效修订里」，任一不满足就降级或丢弃；召回最高分低于阈值直接拒答。
4. **回答准入两道闸门**（`app/modules/plan/policy.py`）：政策闸门用确定性规则拦「开药/处方/剂量/确诊/手术」这类越权请求，与知识库无关（指南里本来就可能写药名，靠检索分数拦不住）；证据闸门按检索分数决定「知识库有没有依据」。两个闸门分开，才解释得清「为什么这次拒了、那次没拒」。
5. **幂等与断点续跑**：报告解析、指南入库都是 `job + job_stage`；幂等键（文件 sha256 / `title:version`）重复提交只返回同一个 job；阶段成功即落 checkpoint，失败重跑会跳过已完成阶段。
6. **成本可见**：每次模型调用落一行 `ai_trace`（provider/model/tokens/成本/延迟），`/health/workers` 与评测报告都基于它。
7. **可评测**：合成数据集带金标准（含边界值、缺失字段、单位不一致、无答案对抗题），指标分四层（抽取/检索/生成/系统），消融一次只改一个变量。

## 接口一览（打开 `/docs` 可交互）

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/api/v1/intake/reports` | 上传报告（幂等，返回 job 进度） |
| GET | `/api/v1/intake/reports/{id}` | 报告详情：修订 / 指标 / 阶段进度 |
| POST | `/api/v1/intake/reports/{id}/confirm-basic` | 门禁1：确认基础信息 |
| PUT | `/api/v1/intake/reports/{id}/metrics` | 门禁2：批量采纳/纠偏（带乐观锁） |
| POST | `/api/v1/intake/reports/{id}/confirm-effective` | 门禁3：确认生效 + 冻结快照 |
| GET | `/api/v1/intake/metrics/summary` | 看板：异常分布 / 采纳率 / 待审数 |
| POST | `/api/v1/kb/guidelines` | 指南入库（三段流水线） |
| GET | `/api/v1/kb/guidelines` · `/api/v1/kb/guidelines/{id}` | 指南列表 / 详情与分片 |
| POST | `/api/v1/kb/search` | 检索调试台（向量/BM25/RRF/重排分数） |
| GET | `/api/v1/plans/answerability` | 回答准入：政策 + 证据两道闸门 |
| POST | `/api/v1/plans/generate` | 生成方案草稿（无依据拒答） |
| GET | `/api/v1/plans/{id}` | 方案详情：claims 引用状态 + 28 天任务 |
| POST | `/api/v1/plans/{id}/approve` · `/reject` | 门禁4：签发冻结 / 退回 |
| POST | `/api/v1/eval/runs` | 触发一次离线评测 |
| GET | `/api/v1/eval/runs` · `/api/v1/eval/runs/{id}/report` | 历史 run / 指标明细 |

## 与设计文档的对应

| 设计文档 | 本仓库 |
| --- | --- |
| M1 客户档案与体检版本 | `app/models/intake.py` + `app/modules/intake` |
| M2 报告解析与人工核对 | `app/modules/intake/{pipeline,extractor,router}.py` |
| M3 指南知识库 | `app/modules/kb/**` |
| M4 干预方案生成与签发 | `app/modules/plan/**` |
| M5 评测与可观测 | `app/modules/eval/**` + `ai_trace` + `/health/workers` |

## 已知限制（写进 README 比藏起来更能加分）

- 登录是**演示身份**（`.env` 里的账号 + `X-User-Email` 头），真实 SSO/OAuth 未接；
- 向量检索在 SQLite 下是 Python 余弦（够评测用），PostgreSQL + pgvector 的 HNSW 索引在迁移里已建，但需要真 PG 才生效；
- 抽取只面向**固定版式**的体检报告，版式差异靠「低置信度进人工队列」兜底，通用版式（扫描件/手写）未做；
- `task_mode=celery` 的异步执行路径只留了开关，未实现 worker（骨架期默认 inline 同步执行，方便本地调试）；
- 未做等保、未接 HIS/体检系统真实接口（`external_id` / `field_mapping` 的数据结构已预留）。

## P1 路线

打卡与复评对比 → MinIO 存储后端 → Celery 异步化 → 多供应商降级 → 指标趋势与质量看板 → 权限与审计页。


