# 智行 · 产品能力 / 业务流程 / 技术栈

> 这份文档回答三个问题：**现在产品有什么能力**、**业务怎么跑**、**用什么技术栈**。
> 所有「已实现」项都在仓库里能跑到；标 **P1** 的是明确没做的，写在文档里比藏起来更安全。

![图 1 产品能力地图](diagrams/fig1-capability.png)

## 一、能力地图速览

| 模块 | 已实现 | 待完善 / P1 |
| --- | --- | --- |
| 报告接入与核对（5 块） | PDF 双引擎解析、竖排表格还原、**扫描件 OCR（qwen-vl-ocr，页图不落盘）**、规则+LLM 抽取、引文/页码/置信度、三级门禁、修订 rN+生效指针+快照、job/stage 断点续跑、sha256 幂等、指标乐观锁 | 扫描件页数上限 20，超限转人工拆分 |
| 知识库与检索（5 块） | 条款级切分、text-embedding-v3 向量、BM25+向量 RRF、启发式重排、检索调试台、指南版本幂等入库、服务端引用校验、回答准入双闸门 | pgvector 真库/HNSW 只在迁移里备好，未实跑 |
| 干预方案与计划（5 块） | 按生效修订生成、结构化 claims、强制引用、无依据拒答、28 天任务、门禁 4 签发冻结/退回 | 长期记忆 / 自动随访 |
| 打卡与复评 | 每日打卡、依从率、指标趋势、两次生效修订对比、复评读取审计 | 客户端分享 / 随访提醒 |
| 评测与可观测（5 块） | 合成评测集（7 类难例）、四层指标、端到端引用率、外部版式巡检、成本延迟报表、ai_trace、审计日志、CI 回归门禁 | 消融实验落成表 |
| 管理后台（Vue 3 SPA，7 页） | 工作台、报告列表/上传/删除、报告核对（三闸门）、检索调试台、方案详情（签发/退回）、指南库、登录页；**本地登录 + 可选 OIDC SSO + 三角色显隐** | 列表分页与搜索、SAML |
| 工程与交付 | Alembic 22 表迁移（PG 分支含 HNSW）、SQLite 零依赖、Compose、多阶段 Dockerfile、301 pytest + 113 vitest + E2E + 84.93% coverage、真模型预检 + OCR 预检（check_ocr.py）、阈值定标、原件/打卡/复评限流、复评读取审计、docs 开关与 health token、Celery 异步解析 | 等保/HIS、真实 IdP 联调 |

## 二、业务流程图

![图 2 端到端业务流程](diagrams/fig2-flow.png)

四个门禁的位置与状态词（页面原文）：

| 门禁 | 谁点 | 做什么 | 状态变化 |
| --- | --- | --- | --- |
| 1 | 咨询师 | 核对姓名/性别/生日/体检日 | `draft → confirmed` |
| 2 | 咨询师 | 指标逐项采纳/纠偏（乐观锁） | 指标 `pending → adopted/corrected` |
| 3 | 咨询师 | 确认生效，切 `effective_revision_id`、冻结快照 | `confirmed → effective`，旧版 `superseded` |
| 4 | 审核 | 方案签发（冻结 `snapshot_json`）/ 退回 | `draft → approved / superseded` |

## 三、引用校验链路（产品的核心差异化）

![图 4 引用校验链路](diagrams/fig4-citation.png)

实测（真实 qwen 模型，5 份报告端到端）：**20 条 claim → 17 条可溯源（85%）· 3 条转人工 · 0 条幻觉引用流出方案**。

## 四、技术栈

![图 3 技术栈分层](diagrams/fig3-stack.png)

| 层 | 组件 | 版本 | 为什么是它 |
| --- | --- | --- | --- |
| 前端 | Vue 3 + TypeScript + Vite + Pinia + Element Plus | 3.5 / — | 管理后台交互重，组件化 + vitest；PDF.js 自托管 |
| HTTP | FastAPI / Uvicorn | ≥0.110 / — | 自动 OpenAPI、Pydantic 校验、SSE 易扩展 |
| 应用 | SQLAlchemy 2.0（同步）/ Alembic | ≥2.0.30 / ≥1.13 | 同步栈让 Celery/脚本/接口同一套 Session，少一层心智 |
| 校验 | Pydantic v2 | ≥2.6 | 结构化输出强约束（claim 必须带 evidence） |
| 模型 | qwen-plus + text-embedding-v3 | — | 国内可稳定调用；fake 实现让测试与演示零成本 |
| 任务 | job / job_stage 表 | — | 业务长流程自己管状态（Celery 只留开关） |
| 数据 | SQLite（默认）/ PostgreSQL 16 + pgvector | — | 本地零依赖；生产向量库与业务库同事务 |
| 存储 | 本地文件（MinIO 接口已抽象） | — | 原件与快照分离，重建索引不丢文件 |
| PDF | pypdf（优先）+ PyMuPDF（兜底） | ≥4.2 / ≥1.24 | 前者保表格行结构，后者容错坏文件 |
| 质量 | pytest / 合成评测集 / cost_report | 301 pytest + 113 vitest | 离线可跑；指标可手算复核 |

## 五、主要 API 与页面

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| POST | `/api/v1/intake/reports` | 上传报告（幂等，返回 job 进度） |
| GET | `/api/v1/intake/reports/{id}` | 报告详情（修订/指标/阶段进度） |
| POST | `/api/v1/intake/reports/{id}/confirm-basic` | 门禁 1 |
| PUT | `/api/v1/intake/reports/{id}/metrics` | 门禁 2（批量采纳/纠偏） |
| POST | `/api/v1/intake/reports/{id}/confirm-effective` | 门禁 3 |
| GET | `/api/v1/intake/metrics/summary` | 指标看板 |
| POST/GET | `/api/v1/kb/guidelines` | 指南入库 / 列表 |
| GET | `/api/v1/kb/guidelines/{id}` | 指南详情与分片 |
| POST | `/api/v1/kb/search` | 检索调试（四路分数） |
| GET | `/api/v1/plans/answerability` | 回答准入（政策 + 证据双闸门） |
| POST | `/api/v1/plans/generate` | 生成方案草稿（无依据拒答） |
| GET | `/api/v1/plans/{id}` | 方案详情 |
| POST | `/api/v1/plans/{id}/approve` · `/reject` | 门禁 4 签发 / 退回 |
| POST/GET | `/api/v1/eval/runs` | 评测跑批 / 历史 |
| GET | `/api/v1/eval/runs/{id}/report` | 指标明细 |
| 页面 | `/` `/reports` `/reports/{id}` `/search` `/plans` `/plans/{id}` `/guidelines` `/login` | 管理后台 7 页 + 登录 |

## 六、已知限制（主动说明，比被问出来强）

| 限制 | 现状 | 影响 / 下一步 |
| --- | --- | --- |
| 扫描件页数上限 | 超过 20 页拒绝自动 OCR，提示拆分 | 大文件成本/延迟线性增长；需要时改 `OCR_MAX_PAGES` |
| 检索指标是同源上限 | Recall@5 = 1.0 是「同源语料内」 | 真实跨文档会掉；外部版式 15/15（含 2 份扫描件 OCR）才是鲁棒性证据 |
| 登录是本地账号 + 可选 OIDC | scrypt 密码 + HttpOnly Cookie + OIDC Discovery/PKCE/JWKS；demo 模式仅供测试 | 未接真实 IdP；SAML/自动角色映射未做；CSRF 依赖 SameSite=Lax |
| 异步已接、非默认 | `TASK_MODE=celery` + Redis + `--pool=solo` worker 已实现 | 默认仍 inline；完整真实上传→worker→extracted 仅 eager 覆盖，多 worker/丢消息未压测 |
| 向量库未实跑 | SQLite 下 Python 余弦 | 迁移里有 vector + HNSW，需要真 PG 才生效 |
| 多租户基础已具备 | org 隔离 + 三角色；本地登录已实现，OIDC 可选但未接真实 IdP | 机构/用户 CRUD、等保/HIS 仍需前置合规建设 |
