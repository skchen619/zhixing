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
# 管理后台：http://127.0.0.1:8000/
# API 文档：http://127.0.0.1:8000/docs（APP_ENV=prod 时自动关闭）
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
| `GET /health` | 存活（公开） |
| `GET /health/deps` | 数据库 / 存储 / 模型 / 任务模式（需本机或 `X-Health-Token`） |
| `GET /health/workers` | job 状态分布 + 模型调用成本与延迟（需本机或 `X-Health-Token`） |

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
python scripts/eval_external.py  # 外部版式巡检（默认跑课程包 15 份别的报告，验证不是只认自家格式）
python scripts/cost_report.py    # 成本/延迟报表（按任务类型聚合 ai_trace）
python scripts/smoke_e2e.py      # 一条命令跑通「上传→门禁→检索→方案→签发→评测」
pytest -q                        # 后端测试（281 个，离线可跑）
cd web && npm test               # 前端测试（105 个，vitest）
```

## 实测基线（`LLM_PROVIDER=qwen`，qwen-plus + text-embedding-v3，20 条评测用例）

| 层 | 指标 | 值 | 怎么读 |
| --- | --- | ---: | --- |
| 抽取 | `field_f1` / `precision` / `recall` | **1.00 / 1.00 / 1.00** | 规则优先抽完 8 项，LLM 只兜底「原文出现但规则没认」的项 |
| 判定 | `judgment_accuracy` | **1.00** | 正常/偏高/偏低与金标完全一致 |
| 检索 | `recall_at_5` / `mrr` | **1.00 / 1.00** | **同源语料内上限**；真实跨文档会掉，别当能力上限写 |
| 生成 | `refusal_correctness` | **1.00** | 政策闸门（处方/开药/剂量）+ 证据闸门 |
| 生成 | 引用可溯源率（端到端 5 份） | **0.85**（17/20） | 3 条 claim 因无依据转人工；幻觉引用被拦 0 条 |
| 系统 | 端到端抽取 P50 | **0.56s** | 规则命中时完全不调模型；需要 LLM 兜底的历史值是 12.2s |
| 系统 | 20 条评测总成本 | **¥0.0036** | 单次方案生成 ¥0.0016、单次抽取兜底 ¥0.0001 量级 |

外部版式巡检（`eval_external.py`，15 份**非本项目生成**的报告）：

| 结论 | 数量 | 说明 |
| --- | ---: | --- |
| 自动解析成功 | **15/15** | 平均 18.4 项指标/份；13 份可复制文本 + 2 份扫描件（走 OCR） |
| 扫描件 OCR | 2 份 / 4 页 | qwen-vl-ocr 逐页识别（150dpi，≈4.7s/页，≈2.8k tokens/页）；页图只在内存、不落盘 |

> 这两组数字的差异就是最有说服力的地方：**自建集 1.0 是同源格式的天花板**（评测集和抽取器出自同一套约定），
> **外部集 15/15 才是真实版式鲁棒性**；扫描件走 OCR 而不是硬猜——识别失败会明确报 `OCR_*` 错误码转人工，不编造指标。
> 详细口径与「这些数字怎么被推翻/复现」见 [docs/EVAL.md](docs/EVAL.md)。


## 前端（Vue 3 SPA）

> 已从 Jinja2 SSR 迁移到 Vue 3 SPA（`web/`，Vue3 + TS + Vite + Pinia + Element Plus）。旧页面保留在 `/legacy/*` 作回滚兜底。

```bash
# 首次 / 每次前端代码变更后：构建产物（不入库）
cd web
npm install          # 只首次
npm run build        # 产出 web/dist，FastAPI 自动托管 / 与 /assets

# 开发模式（两个终端）：后端 8000 + 前端 5173（/api 走代理，免 CORS）
npm run dev
```

构建产物存在时，`/` 返回 SPA；不存在时 `/` 返回 503 并提示构建命令，`/legacy/` 仍可用。

## 旧版前端（Jinja2 SSR，保留作回滚兜底）

启动服务后直接打开 **http://127.0.0.1:8000/** 就是管理后台，不需要 `npm install`、不需要构建：

| 页面 | 路径 | 能干什么 |
| --- | --- | --- |
| 工作台 | `/` | 待处理报告 / 待签发方案 / 引用核验率 / 模型成本，最近报告列表 |
| 体检报告 | `/reports` | 拖 PDF 上传（幂等），看全部报告与状态 |
| 报告核对 | `/reports/{id}` | **三道门禁的实际操作界面**：确认基础信息 → 逐项采纳/纠偏（原值/参考区间/置信度/原文引文同屏）→ 确认生效 → 生成方案 |
| 检索调试台 | `/search` | 一次请求摊开向量 / BM25 / RRF / 重排四路分数；「回答准入检查」直观看政策闸门与证据闸门 |
| 干预方案 | `/plans` · `/plans/{id}` | 逐条建议 + 引用状态 + 28 天任务日历；门禁 4：签发（冻结快照）/ 退回 |
| 指南库 | `/guidelines` | 指南版本、分片数、可见范围（机构私有 / 平台公共） |

**为什么不是 Vue**：这个项目的重点是「AI 产出 → 人工确认」的流程能不能讲清楚，不是前端工程化示范。
`Jinja2 模板 + 原生 JS`（约 1.1k 行）换来三个好处：clone 下来就能看、页面没有 JS 也能读出数据、
排查问题时不用穿过打包产物。接口全部走 `/api/v1/*`，**以后换 Vue 只替换 `templates/` 与 `static/`，后端一行不用动**。

前端相关的两个细节值得在面试里提：

1. **每个不可逆动作都有确认弹窗**，并且按钮在状态不满足时是禁用的——但**真正的校验在服务端**
   （前端禁用只是体验，绕过接口也改不了状态机）；
2. **坏状态也要能渲染**：解析失败、无抽取结果、方案拒答这几种页面都做了空态/告警态，
   否则演示时最丢人的就是「点进一个失败的报告，页面 500 白屏」。

## 目录结构

```
app/
  core/        配置 / 数据库 / 统一错误码 / job-stage 骨架 / 存储 / 审计 / 模型埋点
  models/      22 张表（机构、客户、报告与修订、指标值、指南与分片、方案与 claim、job、trace、评测）
  llm/         模型抽象：fake（离线确定性）/ qwen（百炼 OpenAI 兼容协议）
  api/         依赖（演示身份）与路由汇总
  web/         服务端渲染页面：views.py（6 个页面）+ ui.py（状态标签与过滤器）
  modules/
    intake/    报告接入：PDF 解析 → 规则+LLM 抽取 → 三级门禁 → 生效
    kb/        知识层：条款切分 → 向量 → BM25+向量混合召回 → RRF → 重排
    plan/      方案：结构化生成 claims → 引用校验 → 28 天任务 → 人工签发冻结快照
    eval/      评测：合成数据集 → 跑批 → 分层指标 → CSV/Markdown 报告
templates/     Jinja2 模板（base + 6 个页面）
static/       样式与原生 JS（app.css 一套变量主题 + 5 个页面脚本）
alembic/       迁移脚本
scripts/       引导、造数据、跑评测、预检、成本报表
tests/         pytest（281 个，全部离线可跑）
docs/          CONTRACTS.md（模块契约）/ EVAL.md（指标口径）/ PRODUCT_MAP.md（功能图）/ HANDOVER.md（交接摘要）
```

## 核心设计（面试可以直接讲这几条）

1. **AI 产出永不直接生效**：抽取结果、方案草稿的状态初值都是 `draft` / `pending`；只有带 `confirmed_by` / `approved_by` 的记录才能被下游引用。
2. **版本化而不是覆盖**：报告有修订 `rN`，`exam_report.effective_revision_id` 指向最近一次人工确认的版本；签发方案时把正文、引用、任务冻结进 `snapshot_json`，报告改版不会悄悄改变已签发内容。
3. **引用校验在服务端**：模型输出的每条 claim 都必须给 `evidence_chunk_ids`；服务端逐条校验「该 chunk 是否真的在本次召回集里」「相似度是否过阈值」「引用的指标是否真的在这个客户的生效修订里」，任一不满足就降级或丢弃；召回最高分低于阈值直接拒答。**签发只冻结 `verified` 且带证据的建议**，`needs_human` 的进快照 excluded 列表、不随方案流出；一条 verified 都没有就拒绝签发。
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
| GET | `/api/v1/me` | 当前身份与岗位（演示身份，前端按钮显隐的依据） |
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

- 登录仍是**演示身份**（`.env` 里的账号 + `X-User-Email` 头）：已接机构内角色矩阵（咨询师/审核/管理员）与 org 隔离，
  但**没有真实 SSO/OAuth，头可伪造**——权限矩阵只防「合法身份做错事」，不是抗攻击边界；生产前必须换 SSO；
- 前端是服务端渲染 + 原生 JS（零构建），列表没有分页/搜索框，只做了 6 个核心页面；换 Vue 时只替换 `templates/` 与 `static/`；
- 向量检索在 SQLite 下是 Python 余弦（够评测用），PostgreSQL + pgvector 的 HNSW 索引在迁移里已建，但需要真 PG 才生效；
- 抽取支持「行式排版」「竖排表格」「扫描件 OCR」三类版式（外部 15 份实测 **15/15** 可自动解析：13 份文本 + 2 份扫描件）；
  扫描件走 `qwen-vl-ocr`（150dpi、单次待识别 ≤20 页），**页图只在内存不落盘**；识别失败明确报
  `OCR_UNAVAILABLE / OCR_FAILED / OCR_EMPTY / OCR_PAGE_LIMIT` 转人工，不做假 OCR；
- `task_mode=celery` 时报告解析走 Celery worker（v0.10，Redis broker）；默认 inline 同步执行，方便本地调试；
- 未做等保、未接 HIS/体检系统真实接口（`external_id` / `field_mapping` 的数据结构已预留）。

## P1 路线

打卡与复评对比 → MinIO 存储后端 → **多租户权限矩阵（已完成）** → **Celery 异步化（已完成）** → SSO/OAuth → 多供应商降级 → 指标趋势与质量看板 → 权限与审计页。



## 核对页原件查看（PDF.js）

报告核对页左侧内嵌原件：点「查看原件」在页内加载 PDF，点指标行「第 N 页」跳到对应页；
文本层 PDF 会尝试高亮原文引文，扫描件提示「无法精确定位，请整页比对」。

- 接口：`GET /api/v1/intake/reports/{id}/original`（本机构可看、跨机构 404、inline + no-store、每次查看写审计 `intake.view_original`）
- 下载：默认禁止，配置 `ALLOW_ORIGINAL_DOWNLOAD=true` 才返回 `attachment`；不返回原文件名（用 report_id.pdf）
- PDF.js（`pdfjs-dist`）随 `web/dist` 自托管，worker 动态加载；CSP 只额外放宽 `worker-src 'self' blob:`
- 审计与 PII：原件只在浏览器内存中渲染，不额外落盘、不送第三方预览服务
## 打卡与复评（P1 第一批）

- **打卡**：已签发方案在详情页按任务打卡（完成/跳过 + 备注），同任务同天幂等；依从性 = **不同打卡日期**的完成天数 / 28（同一天点完 28 个任务只算 1 天）；
  接口 `POST /api/v1/plans/{id}/tasks/{task_id}/checkins`、`GET /api/v1/plans/{id}/checkins`；每次打卡写审计 `plan.checkin`。
- **复评**：`GET /api/v1/customers/{id}/review-diff` 对比该客户「上一次 vs 最新一次」已生效修订，逐指标输出 before/after/delta/trend；
  趋势按「数值到参考区间的距离」判定（改善/恶化/持平），无参考区间标「无法判断」；前端 `/customers/:id/review`。
- **数据库迁移**：`alembic upgrade head` 会建 `plan_checkin`（0002_plan_checkin）；SQLite 开发模式启动时也会自动建表。

## 对象存储（MinIO/S3，可选）

默认 `STORAGE_PROVIDER=local`（`var/storage`），离线测试/演示不需要任何对象存储。
需要多实例或集中存储时：

```powershell
# 1) 启动 MinIO（compose profile，不会默认启动）
docker compose --profile storage up -d minio
# 2) 装可选依赖
pip install ".[s3]"
# 3) 先迁移（不删本地文件，可重复跑）
python scripts/migrate_storage_to_s3.py            # dry-run 看数量
python scripts/migrate_storage_to_s3.py --apply --verify
# 4) 切配置并重启
#    .env: STORAGE_PROVIDER=s3 + S3_ENDPOINT_URL/S3_ACCESS_KEY/S3_SECRET_KEY/S3_BUCKET
```

- 两种后端 key 规则一致（`{prefix}/{sha[:2]}/{sha}{ext}`），迁移是 1:1 上传；迁移脚本会自动建桶（私有，不设公开策略）；\n- `S3_ENDPOINT_URL` 必填：漏配会直接报错而不是静默回落 AWS；确实要连 AWS 默认端点需 `S3_ALLOW_AWS_DEFAULT=true`；
- 桶必须**私有**：业务不生成预签名 URL，原件仍走 `GET /reports/{id}/original`（org 校验 + 审计）；
- `downgrade` 不影响对象存储；切回 `local` 时旧本地文件仍在（迁移脚本不删本地）。

## 多租户与权限矩阵（v0.7）

**岗位**（`app/core/roles.py`）：

| 角色 | 能做什么 |
| --- | --- |
| 咨询师 `consultant` | 上传/重解析、三门禁、生成方案、打卡；查看全部业务数据 |
| 审核 `reviewer` | 只读查看报告/原件/方案/指南/复评/打卡；**签发/退回**（门禁 4） |
| 管理员 `admin` | 全部业务操作 + 指南导入 + 评测；小机构可代班 |

- 服务端强制：写接口用 `require_role(...)`，角色不足返回 `403 PERMISSION_DENIED`；前端只做显隐，不是权限边界。
- 机构隔离：所有按 id 取对象的 service（报告/方案/指南/客户）都要求 `org_id`，跨机构与不存在统一 `404 NOT_FOUND`；
  平台公共指南（`org_id` 为空）对所有机构只读。
- `GET /api/v1/me` 返回 `{email, name, role, role_label, org_id, org_name}`，SPA 顶栏据此显示岗位并提供**演示身份切换**
  （`manager@example.com` / `consultant@example.com` / `reviewer@example.com`，与后端 `DEMO_ROLE_USERS` 同步）。
- 额外 seed 一个第二机构 `demo-b` + `tenantb-admin@example.com`（管理员），现场可用 `X-User-Email` 演示「跨机构 id 一律 404」；
  SPA 切换器仍只列 demo 机构三角色。
- `is_active=false` 的账号调用任意接口（含旧版 `/legacy/*` 页面）返回 403；未知邮箱 404。
- 指南唯一约束是 `(org_id, title, version)`（`0004_guideline_org_unique`）：两个机构可各自导入同名同版本指南，不会互相复用/串写分片。
- PDF.js 原件请求带 `X-User-Email`（`httpHeaders`），审计 actor 与跨机构校验都按当前演示身份。
- 迁移：`0003_user_roles` 把历史 `health_manager` 迁为 `consultant`（downgrade 有损，回滚优先恢复备份）；
  `0004_guideline_org_unique` 调整指南唯一约束（有跨机构同名数据时降级会显式拒绝）。
  公共指南（`org_id=NULL`）唯一性由应用查询保证（DB 唯一约束对 NULL 不生效）。
- 遗留：`X-User-Email` 可伪造（H5），真实 SSO/OAuth 仍是 P1；评测数据是全局的，所以评测入口只给管理员。

## 接口限流（v0.8）

单进程内存滑动窗口（`app/core/rate_limit.py`），只包四个敏感端点：

| 端点 | 默认限额（60s 窗口） |
| --- | --- |
| `GET /api/v1/intake/reports/{id}/original` | 30 次/用户 |
| `POST /api/v1/plans/{id}/tasks/{task_id}/checkins` | 60 次/用户 |
| `GET /api/v1/customers/{id}/metric-trend` + `/review-diff` | 共享 60 次/用户 |

- 超限：`429` + `{code: "RATE_LIMITED", detail: {retry_after_s}}` + `Retry-After` 秒数；**429 不写审计**（避免越限越写）。
- 顺序固定：认证 404 → 角色 403 → 限流 429 → 业务；限流检查在端点函数第一行，不依赖 FastAPI 子依赖顺序。
- 配置：`RATE_LIMIT_ENABLED`、`RATE_LIMIT_ORIGINAL_PER_MIN`、`RATE_LIMIT_CHECKIN_PER_MIN`、`RATE_LIMIT_REVIEW_PER_MIN`、
  `RATE_LIMIT_WINDOW_SECONDS`；0/负数启动报错。前端 PDF 原件 429 显示中文提示。
- 局限：计数在进程内，多 worker/多实例各自计数，总限额 = 单进程限额 × 进程数；需要全局一致时另做 Redis 限流。
  `X-User-Email` 可伪造，限流只防同一合法身份被脚本放大，不是抗攻击边界。

## 复评审计与运维面（v0.9）

- **复评读取审计**：`GET /api/v1/customers/{id}/metric-trend` 与 `/review-diff` 成功后各写一条
  `audit_log(action="review.view", object_type="customer", object_id=customer_id)`，`after.endpoint` 区分端点；
  `metric-trend` 还记**实际命中**的 `codes`/`limit`（不原样落用户输入）。404、429 不写；actor 来自当前身份，不是默认管理员。
- **API 文档开关**：`ENABLE_API_DOCS`（默认 true）+ `APP_ENV`；`APP_ENV=prod`/`production` 强制关闭
  `/docs`、`/redoc`、`/openapi.json` 均 404（`redoc` 已加入 SPA 保留前缀，不会被兜底成 index.html）。
- **health 运维面**：`/health` 公开；`/health/deps`、`/health/workers` 在 `HEALTH_TOKEN` 非空时必须带
  `X-Health-Token`（至少 16 字符，1–15 字符会启动失败；首尾空白去除；恒定时间比较），为空时仅允许本机与测试客户端。
  反向代理部署请配 token（不信任 `X-Forwarded-For`）。

## Celery 异步解析（v0.10）

默认 `TASK_MODE=inline`（同步、零依赖）。需要上传不阻塞时切队列：

```powershell
# 0) 装队列依赖（已装可跳过）
pip install -e ".[queue]"
# 1) Redis（WSL 或 docker compose 二选一）
wsl -d Ubuntu -u root -e systemctl start redis-server     # 或 docker compose up -d redis
# 2) 启动 worker（Windows 必须 --pool=solo；celery 不在 PATH 时用 python -m celery）
python -m celery -A app.core.celery_app worker --loglevel=INFO --pool=solo
# 3) .env 改 TASK_MODE=celery 并重启 API
```

> 依赖装在共享 `.pylibs` 时，先设 `$env:PYTHONPATH` 指向它，并用同一个 Python 解释器跑 `python -m celery`。

- 只把报告解析（上传/重解析）放队列；指南入库、评测仍同步。
- 上传/重解析返回 job `queued`；worker 按 job 条件认领（queued→running），重复投递只执行一次；
  失联 worker 的 running job 超过 `CELERY_STALE_AFTER_SECONDS`（默认 3600）可被重新认领。
- 投递失败（Redis 不可用）返回 `503 JOB_QUEUE_UNAVAILABLE`，报告/job 保留 queued，重传同一文件可补投；
  broker 挂时投递会先耗数秒连接超时再转 503，不是无限等待。
- 前端报告详情在 queued/running 时每 2s 轮询，终态停止。
- 回滚：`.env` 改回 `TASK_MODE=inline` 并重启，停 worker；无数据库迁移。
