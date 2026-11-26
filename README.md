# 智行 · 检后健康干预平台

> 体检报告 → 指标结构化 → 人工核对 → 可溯源干预方案 → 28 天计划 → 打卡 / 复评 / 评测。
>
> **AI 只出底稿，人点确认才生效；每条建议必须能指回指南条款，没有依据就拒答。**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Vue](https://img.shields.io/badge/Vue-3-42B883?logo=vuedotjs&logoColor=white)](web/package.json)
![Version](https://img.shields.io/badge/version-v0.11.0--oidc-6f42c1)
[![Tests](https://img.shields.io/badge/tests-301%20pytest%20%7C%20113%20vitest-brightgreen)](tests)
[![Coverage](https://img.shields.io/badge/coverage-84.93%25-green)](pyproject.toml)
[![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)](.github/workflows/ci.yml)
[![Docker](https://img.shields.io/badge/Docker-ready-2496ED?logo=docker&logoColor=white)](Dockerfile)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

<p align="center">
  <img src="docs/screenshots/plan-detail-top.png" alt="干预方案详情：引用状态、证据条数与 28 天任务" width="920">
</p>

<p align="center">
  <sub>方案详情：每条建议标注引用状态、证据条数与最低相似度；每条任务都挂指南依据。</sub>
</p>

## 项目简介

这是一个可离线运行的个人全栈项目，用来完整走通“报告接入 → 人工核对 → 有依据的方案 → 人工签发 → 打卡/复评”的医疗数据流水线。

这个项目解决的不是“把 PDF 变成聊天”，而是把一份体检报告变成**可核对、可追溯、可签发、可复评**的干预方案：

- 抽取结果逐项保留原文引文、页码和置信度，让人能判断“模型错”还是“原件错”；
- 方案建议必须绑定指南条款，服务端逐条校验引用，没有依据就转人工或整份拒答；
- 报告生效、方案签发都有明确的人工门禁和版本快照，AI 不能直接改结果；
- 评测、成本、审计、限流、异步任务都落到了具体实现，而不是只写在架构图里。

> 它不是生产医疗系统，也不把模型能力当作卖点；重点在 **AI 出错时系统如何兜底、解释和回滚**。

## 目录

- [项目简介](#项目简介)
- [功能](#功能)
- [技术栈](#技术栈)
- [快速开始](#快速开始)
- [角色与权限](#角色与权限)
- [配置](#配置)
- [架构](#架构)
- [核心设计](#核心设计)
- [评测结果](#评测结果)
- [测试与 CI](#测试与-ci)
- [项目结构](#项目结构)
- [已知限制](#已知限制)
- [后续计划](#后续计划)
- [文档](#文档)
- [License](#license)

## 功能

| 模块 | 已实现 |
| --- | --- |
| 报告接入与核对 | PDF 文本层 / 竖排表格 / 扫描件 OCR；规则优先 + LLM 兜底抽取；每项指标保留原文引文、页码、置信度；三级人工门禁；修订版本与生效快照；报告删除 |
| 知识库与检索 | 条款级切分、向量 + BM25 混合召回、RRF、启发式重排；检索调试台；指南版本幂等入库；服务端引用校验 |
| 干预方案与计划 | 基于生效修订生成；结构化 claims；强制 evidence 引用；无依据拒答；28 天任务；人工签发 / 退回；签发后冻结 `snapshot_json` |
| 打卡与复评 | 每日打卡、依从率、指标趋势、两次生效修订对比、复评读取审计 |
| 评测与可观测 | 合成评测集、抽取 / 检索 / 生成 / 系统四层指标、引用可溯源率、外部版式巡检、`ai_trace` 成本与延迟、审计日志 |
| 管理后台 | Vue 3 SPA：工作台、报告列表 / 上传 / 删除、报告核对、检索调试台、方案详情、指南库；三角色显隐 |
| 异步任务 | 可选 Celery + Redis：报告解析 / 重解析走队列；worker 不可用时保留 `queued` 并返回 503，前端轮询状态 |

## 技术栈

| 层 | 选型 |
| --- | --- |
| 后端 | Python 3.11+ · FastAPI · Pydantic v2 · SQLAlchemy 2.0 · Alembic |
| 数据 | SQLite（默认，零依赖）· PostgreSQL + pgvector（可选） |
| 前端 | Vue 3 · TypeScript · Vite · Pinia · Element Plus · PDF.js |
| 模型 | `fake`（默认，离线确定性）· `qwen-plus` + `text-embedding-v3` · `qwen-vl-ocr` |
| 异步 / 存储 | Celery + Redis（可选）· 本地存储 / S3 兼容对象存储 |
| 认证 | scrypt + HttpOnly Cookie（默认）· OIDC Authorization Code + PKCE（可选） |
| 交付 | pytest · vitest · Playwright · Ruff · Docker · GitHub Actions |

## 快速开始

### 前置要求

- Python **3.11+**
- Node **20.19+ / 22+**（Vite 7 要求）
- 可选：Docker（不想装 Python / Node 时直接跑镜像）

### 本地运行

```bash
git clone https://github.com/skchen619/zhixing.git zhixing
cd zhixing

# 后端：默认 fake 模型，离线、确定性、零成本
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev,queue]"      # dev 已含 OIDC 测试依赖；queue 可选

# 前端：构建后由 FastAPI 托管 web/dist
npm --prefix web ci
npm --prefix web run build

# 启动
python -m uvicorn app.main:app --reload --port 8000
```

> 首次启动会自动建表并写入演示账号、示例指南。默认使用 SQLite，数据在 `var/dev.db`。

打开：

- Web 界面：<http://127.0.0.1:8000/>
- OpenAPI 文档：<http://127.0.0.1:8000/docs>（`APP_ENV=prod` 时自动关闭）

### Docker 运行

```bash
# 单镜像：Node 构建 SPA → Python 运行；SQLite 数据在 /app/var
docker build -t zhixing .

docker run -d --name zhixing -p 127.0.0.1:8000:8000 \
  -v zhixing-data:/app/var \
  -e APP_ENV=prod \
  -e AUTH_MODE=session \
  -e SESSION_SECRET="$(openssl rand -hex 32)" \
  -e DEMO_PASSWORD='replace-with-a-strong-password' \
  zhixing
```

打开 <http://127.0.0.1:8000/>。不带 `-v` 时 SQLite 和原件在容器可写层，`docker rm` 后数据会丢失。

也可以使用 Compose：

```bash
SESSION_SECRET="$(openssl rand -hex 32)" \
DEMO_PASSWORD='replace-with-a-strong-password' \
docker compose up -d --build app
```

镜像以非 root 用户 `appuser` 运行，内置 `/health` healthcheck；默认 fake 模型，不联网、不调用 OCR。`db` / `redis` / `minio` 是本地开发的可选 profile，不在 app 默认启动范围：

```bash
docker compose --profile pg up db
docker compose --profile queue up redis
docker compose --profile storage up minio
```

容器内切换 PostgreSQL / Celery / S3 需要额外安装 `[pg,queue,s3]` extras，不在默认镜像范围内。

### 登录

默认 `AUTH_MODE=session`，打开首页会先到 `/login`：

| 账号 | 角色 | 默认密码 |
| --- | --- | --- |
| `manager@example.com` | 管理员 | `DEMO_PASSWORD`（默认 `zhixing-demo-2026`） |
| `consultant@example.com` | 咨询师 | 同上 |
| `reviewer@example.com` | 审核 | 同上 |

- 登录成功写入 HttpOnly `zhixing_session` Cookie（默认 7 天）；右上角“退出登录”会清 Cookie。
- 默认密码仅用于 `APP_ENV=dev` 本地开发；`APP_ENV=prod` 会拒绝默认 `SESSION_SECRET` / `DEMO_PASSWORD`，必须显式设置。
- 修改已有账号密码：`python scripts/set_password.py --email manager@example.com`（会注销该账号所有旧会话）。
- 改 `DEMO_PASSWORD` 只影响**新建**账号；已有库请用上面的命令重置。

`AUTH_MODE=demo` 才会启用 `X-User-Email` 演示身份切换，仅用于离线测试和本地演示，**不是安全边界**。

## 角色与权限

| 身份 | 能做什么 | 不能做什么 |
| --- | --- | --- |
| **管理员** `manager@example.com` | 全部业务 + 指南导入 + 评测 + 方案签发 / 退回 | — |
| **咨询师** `consultant@example.com` | 上传 / 删除 / 重解析、门禁 1–3、生成方案、打卡 | 不能签发 / 退回方案 |
| **审核** `reviewer@example.com` | 只读报告 / 原件 / 方案 / 指南 / 复评 / 打卡；方案签发 / 退回（门禁 4） | 不能上传、不能确认报告门禁、不能打卡 |

设计意图是**职责分离**：录入、核对与最终签发分开，避免“自己写自己批”。机构隔离对三个角色都生效，跨机构按 id 访问一律 404。

演示账号由 `scripts/dev_bootstrap.py` 写入；第二机构 `demo-b` / `tenantb-admin@example.com` 用于演示跨机构 404。

## 配置

完整配置见 [`.env.example`](.env.example)。常用项：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `APP_ENV` | `dev` | `prod` 会关闭 API 文档并收紧认证校验 |
| `DATABASE_URL` | `sqlite:///./var/dev.db` | 可切 PostgreSQL（需 `.[pg]`） |
| `AUTH_MODE` | `session` | `session` / `demo` / `oidc` |
| `SESSION_SECRET` | 占位值 | 生产必须设为 32+ 字符随机串 |
| `DEMO_PASSWORD` | `zhixing-demo-2026` | 演示账号密码；生产必须替换 |
| `LLM_PROVIDER` | `fake` | `fake` / `qwen` |
| `TASK_MODE` | `inline` | `inline` / `celery` |
| `STORAGE_PROVIDER` | `local` | `local` / `s3` |

### 可选：真实模型

默认 `LLM_PROVIDER=fake`。接入通义千问只改配置，不改代码：

```dotenv
LLM_PROVIDER=qwen
DASHSCOPE_API_KEY=sk-xxxxxxxx
# CHAT_MODEL=qwen-plus
# EMBEDDING_MODEL=text-embedding-v3
# EMBEDDING_DIM=1024
```

```bash
python scripts/check_llm.py                 # 预检（会花几分钱）
python scripts/check_llm.py --calibrate     # 重建向量后重新定标阈值
```

### 可选：OIDC 单点登录

```bash
pip install -e ".[oidc]"        # PyJWT + cryptography；Docker 镜像已内置
```

```dotenv
AUTH_MODE=oidc
OIDC_ISSUER=https://idp.example.com/realms/zhixing
OIDC_CLIENT_ID=zhixing-web
OIDC_CLIENT_SECRET=...
OIDC_REDIRECT_URI=http://127.0.0.1:8000/api/v1/auth/oidc/callback
OIDC_SCOPES=openid email profile
OIDC_PROVIDER_NAME=企业 SSO
```

- IdP 用户必须已存在于 `app_user`（按 email 匹配，不自动创建）；OIDC 模式登录页只显示“使用企业 SSO 登录”。
- 支持 Discovery + Authorization Code + PKCE + state / nonce + JWKS 验签；要求 `email_verified=true`。
- 不支持 SAML、自动角色映射、refresh token；真实 IdP 由部署者联调，CI 使用 fake issuer 单测。

### 可选：Celery

```bash
# Redis：WSL 或 docker compose 二选一
wsl -d Ubuntu -u root -e systemctl start redis-server
# 或 docker compose --profile queue up -d redis

# .env 改 TASK_MODE=celery，重启 API 后启动 worker（Windows 必须 solo）
python -m celery -A app.core.celery_app worker --loglevel=INFO --pool=solo
```

## 架构

```mermaid
flowchart LR
  B[Vue 3 SPA] -->|/api/v1| F[FastAPI]
  F --> S[(SQLite / PostgreSQL)]
  F --> O[(本地 / S3 对象存储)]
  F --> L[Fake / Qwen LLM]
  F -. TASK_MODE=celery .-> C[Celery worker]
  C --> R[(Redis)]
  F --> A[audit_log / ai_trace]
```

- **模块化单体**：`intake`（接入 / 核对）、`kb`（指南 / 检索）、`plan`（方案 / 计划）、`review`（打卡 / 复评）、`eval`（评测）。共 22 张表。
- **强事务边界**：报告修订、生效指针、方案快照、审计在同一个数据库边界内；不为微服务而拆分布式事务。
- **可替换**：LLM（fake / qwen）、存储（local / S3）、任务（inline / celery）都是接口 + 配置。
- **单一入口**：Vue SPA 构建产物由 FastAPI 托管；`/api/v1`、`/health`、`/docs`、`/assets` 等前缀保留，不会被 SPA fallback 吞掉。

## 核心设计

1. **AI 产出永不直接生效**
   抽取结果、方案草稿状态初值都是 `draft` / `pending`；只有带 `confirmed_by` / `approved_by` 的记录才能被下游引用。

2. **版本化而不是覆盖**
   报告有修订 `rN`，`exam_report.effective_revision_id` 指向最近一次人工确认的版本；方案签发时把正文、引用、任务冻结进 `snapshot_json`。

3. **引用校验在服务端**
   每条 claim 必须给 `evidence_chunk_ids`；服务端逐条校验“chunk 是否在本次召回集”“相似度是否过阈值”“指标是否在该客户生效修订里”；不满足就降级 / 丢弃。召回最高分低于阈值直接拒答。

<p align="center">
  <img src="docs/diagrams/fig4-citation.png" alt="引用校验链路" width="760">
</p>

4. **回答准入两道闸门**
   政策闸门拦截开药 / 处方 / 剂量 / 确诊 / 手术；证据闸门按检索分数判断知识库有没有依据。两个闸门分开，才解释得清“为什么这次拒了、那次没拒”。

5. **幂等与断点续跑**
   报告解析、指南入库都是 `job + job_stage`；幂等键重复提交只返回同一个 job；阶段成功即落 checkpoint，失败重跑跳过已完成阶段。

6. **可观测**
   每次模型调用落一行 `ai_trace`（provider / model / tokens / 成本 / 延迟）；审计日志记录不可逆动作；复评读取也写 `review.view`。

7. **可评测**
   合成数据集带金标准（边界值、缺失字段、单位不一致、无答案对抗题），指标分四层；消融一次只改一个变量。

## 评测结果

`LLM_PROVIDER=qwen`（qwen-plus + text-embedding-v3，20 条评测用例）：

| 层 | 指标 | 值 | 怎么读 |
| --- | --- | ---: | --- |
| 抽取 | `field_f1` / `precision` / `recall` | **1.00 / 1.00 / 1.00** | 规则优先抽完 8 项，LLM 只兜底“原文出现但规则没认”的项；**同源评测集上限** |
| 判定 | `judgment_accuracy` | **1.00** | 正常 / 偏高 / 偏低与金标一致 |
| 检索 | `recall_at_5` / `mrr` | **1.00 / 1.00** | 同源语料内上限；真实跨文档会掉 |
| 生成 | `refusal_correctness` | **1.00** | 政策闸门 + 证据闸门 |
| 生成 | 引用可溯源率（端到端 5 份） | **0.85**（17/20） | 3 条无依据 claim 转人工 |
| 系统 | 端到端抽取 P50 | **0.56s** | 规则命中时不调模型 |
| 系统 | 20 条评测总成本 | **¥0.0036** | 单次方案生成 ¥0.0016 量级 |

外部版式巡检（15 份**非本项目生成**的报告）：

| 结论 | 数量 | 说明 |
| --- | ---: | --- |
| 自动解析成功 | **15/15** | 平均 18.4 项指标/份；13 份文本 + 2 份扫描件 |
| 扫描件 OCR | 2 份 / 4 页 | qwen-vl-ocr，页图只在内存、不落盘 |

> 自建集 1.0 是“同源格式的天花板”，外部集 15/15 才是版式鲁棒性；两组数字不要混着吹。详细口径见 [docs/EVAL.md](docs/EVAL.md)。

## 测试与 CI

```bash
# 后端
ruff check app tests scripts alembic
python -m pytest
python -m pytest --cov=app --cov-report=term-missing

# 前端
npm --prefix web ci
npm --prefix web test
npm --prefix web run build

# E2E（首次需要安装 Chromium）
cd web
npx playwright install chromium
cd ..
npm --prefix web run test:e2e

# 一条命令跑通上传 → 门禁 → 检索 → 方案 → 签发 → 评测
python scripts/smoke_e2e.py
```

当前基线（2026-11-26，`main`）：

| 检查 | 结果 |
| --- | --- |
| `pytest` | **301 passed**，覆盖率 **84.93%**（门槛 80%） |
| `vitest` | **113 passed** |
| Playwright E2E | **5 passed**（登录守卫 / 路由 / 上传 PDF.js / 审核登录） |
| `npm run build` + `compileall` | 通过 |
| Docker | build / run / health / 容器内 E2E 登录流程通过 |

- 默认 `fake` 模型、本地存储、SQLite 临时库；CI 不连真实模型 / Redis / MinIO。
- `.github/workflows/ci.yml`：`.[dev,queue,oidc]` → `ruff` → `npm ci` → `vitest` → `vue-tsc + vite build` → 安装 CJK 字体 → Playwright E2E → `pytest --cov` → `compileall`；独立 `docker` job 做镜像 build / run / health。
- E2E 默认使用 8100 端口和独立 `var/e2e.db`，不会碰开发库。本机没有 Playwright 浏览器时可用 `PLAYWRIGHT_CHANNEL=chrome npm --prefix web run test:e2e`；Python 不在 PATH 时用 `E2E_PYTHON=/path/to/python`。
- GitHub Actions 已配置并在 `main` 上运行；CI 与 Docker 两个 job 均通过。

## 项目结构

```text
app/
  core/        配置 / 数据库 / 错误码 / job-stage / 存储 / 审计 / 限流 / Celery / auth / OIDC
  models/      22 张表
  llm/         fake / qwen 模型抽象
  api/         依赖、认证（登录 / 会话 / OIDC）、路由汇总
  modules/
    intake/    解析 → OCR → 抽取 → 三级门禁 → 生效
    kb/        切分 → 向量 + BM25 → RRF → 重排 → 引用校验
    plan/      claims → 引用校验 → 28 天任务 → 签发
    review/    打卡 / 复评趋势 / 对比
    eval/      数据集 → 跑批 → 分层指标
web/           Vue 3 SPA + vitest + Playwright + dist（不入库）
alembic/       迁移
scripts/       引导 / 造数据 / 评测 / 预检 / E2E 冒烟
tests/         pytest
docs/          契约 / 评测口径 / 产品图 / 交接 / 演示脚本
.github/       CI
```

## 已知限制

- **不是生产医疗系统**：业务数据是合成 / 演示数据，没有真实用户、流量和临床验证。
- **本地登录不是生产级 IAM**：OIDC 模式走企业 IdP；本地模式仍有 MFA / 找回密码 / 集中式 session 表 / 管理员强制下线 / 完整 CSRF token 缺口，Cookie 认证依赖 `SameSite=Lax`。
- **OIDC 未接真实 IdP**：本地 / CI 使用 fake issuer 单测；上线前需要部署者用真实 IdP 联调，且未做 SAML / 自动账号开通 / 自动角色映射；当前按 email 映射已有账号，未按 `(iss, sub)` 绑定。
- **默认 SQLite**：并发写只适合单 worker 演示；生产切 PostgreSQL。
- **向量检索**：SQLite 下是 Python 余弦；pgvector + HNSW 迁移已备好，但需要真实 PG 才生效。
- **Celery**：默认 inline；celery 模式为单 worker / Windows solo，未做分布式限流与“消息绝不丢”承诺。
- **未做**：SAML、OIDC 自动角色映射 / refresh token、MFA、原件水印、真实 MinIO 冒烟、等保 / HIS 接口。

## 后续计划

- 真实 IdP 联调 / SAML / 自动角色映射
- 六段式健康报告 + 工作流编排
- 固定 24 项 Schema（缺项 null、不删行）
- 真实 MinIO 冒烟 / 生产部署

## 文档

详细设计和过程记录都在仓库 `docs/` 目录：

- [产品功能图](./docs/PRODUCT_MAP.md)
- [模块契约](./docs/CONTRACTS.md)
- [评测口径](./docs/EVAL.md)
- [交接摘要](./docs/HANDOVER.md)
- [三分钟演示脚本](./docs/DEMO.md)
- [待办 / 已知风险](./docs/TODO.md)

## License

MIT，见 [LICENSE](LICENSE)。
