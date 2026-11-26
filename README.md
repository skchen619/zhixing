# 智行 · 检后健康干预平台

> 体检报告 → 指标结构化 → 人工核对 → 可溯源干预方案 → 28 天计划 → 打卡 / 复评 / 评测。
>
> **AI 只出底稿，人点确认才生效；每条建议必须能指回指南条款，没有依据就拒答。**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Vue](https://img.shields.io/badge/Vue-3-42B883?logo=vuedotjs&logoColor=white)](web/package.json)
[![Tests](https://img.shields.io/badge/tests-301%20pytest%20%7C%20113%20vitest-brightgreen)](tests)
[![Coverage](https://img.shields.io/badge/coverage-84.92%25-green)](pyproject.toml)
[![CI](https://img.shields.io/badge/CI-GitHub%20Actions%20included-2088FF?logo=githubactions&logoColor=white)](.github/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

<p align="center">
  <img src="docs/diagrams/fig2-flow.png" alt="智行业务流程" width="820">
</p>

这是一个**可离线运行**的个人全栈项目：SQLite + fake 模型即可跑通主链路，不需要 Docker、API Key 或联网。
它不是一个“PDF 聊天机器人”，而是一条带人工门禁、版本、引用和评测的医疗数据处理流水线。

## 目录

- [为什么值得看](#为什么值得看)
- [功能](#功能)
- [30 秒跑起来](#30-秒跑起来)
- [账号与权限](#账号与权限)
- [架构](#架构)
- [核心设计](#核心设计)
- [实测数据](#实测数据)
- [测试与 CI](#测试与-ci)
- [项目结构](#项目结构)
- [文档](#文档)
- [已知限制](#已知限制)
- [路线图](#路线图)
- [License](#license)

## 为什么值得看

- **医疗场景的 AI 边界**：抽取、方案都只是 `draft`，必须经过人工门禁才能生效；签发时冻结快照，报告改版不会悄悄改掉已签发内容。
- **引用不是装饰**：方案每条 claim 必须带 `evidence_chunk_ids`，服务端逐条校验引用是否真的在召回集、分数是否过阈值、指标是否属于该客户；无依据就拒答。
- **工程问题真的落库**：22 张表、`job + job_stage` 断点续跑、sha256 幂等、修订 `rN` + `effective_revision_id`、审计、限流、Celery 异步解析。
- **可评测**：合成评测集 + 外部版式巡检，指标分抽取 / 检索 / 生成 / 系统四层；坏结果不是“看起来还行”，而是有数字。

## 功能

| 模块 | 已实现 |
| --- | --- |
| 报告接入与核对 | PDF 文本层 / 竖排表格 / 扫描件 OCR；规则 + LLM 抽取；指标原文引文、页码、置信度；三级人工门禁；修订版本与快照；报告删除 |
| 知识库与检索 | 条款级切分、向量 + BM25 混合召回、RRF、启发式重排、检索调试台、指南版本幂等入库、引用校验 |
| 干预方案与计划 | 基于生效修订生成、结构化 claims、强制引用、无依据拒答、28 天任务、人工签发 / 退回 |
| 打卡与复评 | 每日打卡、依从率、指标趋势、两次生效修订对比、复评读取审计 |
| 评测与可观测 | 合成评测集、四层指标、引用率、外部版式巡检、`ai_trace` 成本/延迟、审计日志 |
| 管理后台 | Vue 3 SPA：工作台、报告列表/上传/删除、报告核对、检索调试台、方案详情、指南库；三角色显隐 |
| 异步任务 | 可选 Celery + Redis：报告解析/重解析走队列，失败 503 保留 queued，前端轮询 |

## 30 秒跑起来

前置：Python **3.11+**、Node **20.19+ / 22+**（Vite 7 要求）。

> 已有 Docker？可直接跳到 [Docker 运行](#docker-运行)，不用装 Python/Node。

```bash
git clone <your-repo-url> zhixing
cd zhixing

# 后端（默认 fake 模型，离线、确定性、零成本）
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev,queue]"      # dev 已含 OIDC 测试依赖；queue 可选

# 前端构建（FastAPI 会托管 dist）
cd web
npm ci
npm run build
cd ..

# 启动
python -m uvicorn app.main:app --reload --port 8000
```

打开：

- 管理后台：<http://127.0.0.1:8000/>
- API 文档：<http://127.0.0.1:8000/docs>（`APP_ENV=prod` 时自动关闭）

> Windows PowerShell 把 `source` 换成 `.venv\Scripts\Activate.ps1`。默认 SQLite，首次启动自动建表并 seed 演示数据。

### 登录

默认 `AUTH_MODE=session`：打开 <http://127.0.0.1:8000/> 会先到 `/login`。

| 账号 | 角色 | 默认密码 |
| --- | --- | --- |
| `manager@example.com` | 管理员 | `DEMO_PASSWORD`（默认 `zhixing-demo-2026`） |
| `consultant@example.com` | 咨询师 | 同上 |
| `reviewer@example.com` | 审核 | 同上 |

> 默认密码仅 `APP_ENV=dev` 本地开发使用；`APP_ENV=prod` 会拒绝默认 `SESSION_SECRET`/`DEMO_PASSWORD`，必须显式设置。

登录成功写 HttpOnly `zhixing_session` Cookie（7 天）；右上角“退出登录”清 Cookie。
`AUTH_MODE=demo` 才会恢复 `X-User-Email` 演示身份切换，**仅用于离线测试/本地演示**，不是安全边界。
生产必须设置随机 `SESSION_SECRET`；本地登录不包含 MFA/找回密码；OIDC 为可选模式（见下）。
修改已有账号密码：`python scripts/set_password.py --email manager@example.com`（会注销该账号所有旧会话）。
注意：改 `DEMO_PASSWORD` 只影响**新建**账号；已有库请用上面的命令重置。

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

IdP 用户必须已存在于 `app_user`（按 email 匹配，不自动创建）；登录页在 oidc 模式只显示“使用企业 SSO 登录”。
支持 Discovery + Authorization Code + PKCE + state/nonce + JWKS 验签；不支持 SAML/自动角色映射/refresh token。
真实 IdP 由部署者联调，CI 使用 fake issuer 单测。

Docker 启用 OIDC：在 `.env` 设置 `AUTH_MODE=oidc`、`OIDC_*`，然后
`docker compose up -d --build app`（`SESSION_SECRET`/`DEMO_PASSWORD` 仍是必填；不需要演示账号可设 `SEED_DEMO=0`）。

### Docker 运行

```bash
# 单镜像：Node 构建 SPA → Python 运行；SQLite 数据在 /app/var
docker build -t zhixing .
docker run -d --name zhixing -p 127.0.0.1:8000:8000 \
  -v zhixing-data:/app/var \
  -e APP_ENV=prod -e AUTH_MODE=session \
  -e SESSION_SECRET="$(openssl rand -hex 32)" \
  -e DEMO_PASSWORD='replace-with-a-strong-password' zhixing
# 打开 http://127.0.0.1:8000/
# 注意：不带 -v 时 SQLite/原件在容器可写层，docker rm 后全丢

# 或 compose（先设置必填认证变量；db/redis/minio 不在 app 默认启动范围）
SESSION_SECRET="$(openssl rand -hex 32)" DEMO_PASSWORD='replace-with-a-strong-password' \
  docker compose up -d --build app
```

镜像以非 root `appuser` 运行，内置 `/health` healthcheck；默认 fake 模型，不联网、不调用 OCR。
镜像不带前端源码/Node，只带 `web/dist`。

> 容器 app 只带 SQLite/fake/inline 运行依赖；`db`/`redis`/`minio` 是本地开发的可选 profile
> （`docker compose --profile pg up db` / `--profile queue` / `--profile storage`），
> 容器内切 PG/Celery/S3 需要另外安装 `[pg,queue,s3]` extras，不在本镜像默认范围。
> 宿主机只能直接访问公开的 `/health`；`/health/deps`、`/health/workers` 需要 `HEALTH_TOKEN` +
> `X-Health-Token` 头（容器内 healthcheck 只探 `/health` 存活）。

### 可选：真实模型

默认 `LLM_PROVIDER=fake`。接通义千问只改配置、不改代码：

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

### 可选：Celery

```bash
# Redis：WSL 或 docker compose 二选一
wsl -d Ubuntu -u root -e systemctl start redis-server
# 或 docker compose up -d redis

# .env 改 TASK_MODE=celery，重启 API 后启动 worker（Windows 必须 solo）
python -m celery -A app.core.celery_app worker --loglevel=INFO --pool=solo
```

## 账号与权限

默认 `AUTH_MODE=session`：邮箱 + 密码 + HttpOnly Cookie；`X-User-Email` 只在显式 `AUTH_MODE=demo` 时生效，供离线测试/本地演示，不是安全边界。

| 身份 | 能做什么 | 不能做什么 |
| --- | --- | --- |
| **管理员** `manager@example.com` | 全部业务 + 指南导入 + 评测 + 方案签发/退回 | — |
| **咨询师** `consultant@example.com` | 上传/删除/重解析、门禁 1–3、生成方案、打卡 | 不能签发/退回方案 |
| **审核** `reviewer@example.com` | 只读报告/原件/方案/指南/复评/打卡；方案签发/退回（门禁 4） | 不能上传、不能确认报告门禁、不能打卡 |

设计意图是**职责分离**：录入/核对与最终签发分开，避免“自己写自己批”。机构隔离对三个角色都生效，跨机构按 id 访问一律 404。

演示账号由 `scripts/dev_bootstrap.py` 写入，默认密码 `DEMO_PASSWORD=zhixing-demo-2026`；第二机构 `demo-b` + `tenantb-admin@example.com` 用于演示跨机构 404。

## 架构

```mermaid
flowchart LR
  B[Vue 3 SPA] -->|/api/v1| F[FastAPI]
  F --> S[(SQLite / PostgreSQL)]
  F --> O[(本地 / MinIO S3)]
  F --> L[Fake / Qwen LLM]
  F -. TASK_MODE=celery .-> C[Celery worker]
  C --> R[(Redis)]
  F --> A[audit_log / ai_trace]
```

- **模块化单体**：`intake`（接入/核对）、`kb`（指南/检索）、`plan`（方案/计划）、`review`（打卡/复评）、`eval`（评测）。
- **强事务边界**：报告修订、生效指针、方案快照、审计在同一个数据库边界内；不为了微服务而拆分布式事务。
- **可替换**：LLM（fake/qwen）、存储（local/S3）、任务（inline/celery）都是接口 + 配置。

## 核心设计

1. **AI 产出永不直接生效**
   抽取结果、方案草稿状态初值都是 `draft` / `pending`；只有带 `confirmed_by` / `approved_by` 的记录才能被下游引用。

2. **版本化而不是覆盖**
   报告有修订 `rN`，`exam_report.effective_revision_id` 指向最近一次人工确认的版本；方案签发时把正文、引用、任务冻结进 `snapshot_json`。

3. **引用校验在服务端**
   每条 claim 必须给 `evidence_chunk_ids`；服务端逐条校验“chunk 是否在本次召回集”“相似度是否过阈值”“指标是否在该客户生效修订里”；不满足就降级/丢弃。召回最高分低于阈值直接拒答。

4. **回答准入两道闸门**
   政策闸门拦截开药/处方/剂量/确诊/手术；证据闸门按检索分数判断知识库有没有依据。两个闸门分开，才解释得清“为什么这次拒了、那次没拒”。

5. **幂等与断点续跑**
   报告解析、指南入库都是 `job + job_stage`；幂等键重复提交只返回同一个 job；阶段成功即落 checkpoint，失败重跑跳过已完成阶段。

6. **可观测**
   每次模型调用落一行 `ai_trace`（provider/model/tokens/成本/延迟）；审计日志记录不可逆动作；复评读取也写 `review.view`。

7. **可评测**
   合成数据集带金标准（边界值、缺失字段、单位不一致、无答案对抗题），指标分四层；消融一次只改一个变量。

## 实测数据

`LLM_PROVIDER=qwen`（qwen-plus + text-embedding-v3，20 条评测用例）：

| 层 | 指标 | 值 | 怎么读 |
| --- | --- | ---: | --- |
| 抽取 | `field_f1` / `precision` / `recall` | **1.00 / 1.00 / 1.00** | 规则优先抽完 8 项，LLM 只兜底“原文出现但规则没认”的项；**同源评测集上限** |
| 判定 | `judgment_accuracy` | **1.00** | 正常/偏高/偏低与金标一致 |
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
ruff check app tests scripts alembic     # Python 静态检查（E4/E7/E9/F/I）
pytest                        # 301 个后端测试，全部离线
pytest --cov=app --cov-report=term-missing   # 覆盖率门槛 80%（pyproject 配置）
cd web && npm test               # 113 个前端组件测试（vitest）
cd web && npm run build          # 必须先构建：E2E 服务托管 web/dist
cd web && npx playwright install chromium   # 首次；本机已有 Chrome 可跳过
cd web && npm run test:e2e       # 5 个浏览器冒烟（登录守卫/路由/上传 PDF.js/审核登录）
python scripts/smoke_e2e.py      # 上传→门禁→检索→方案→签发→评测 一条命令
```

> E2E 默认用 8100 端口和独立 `var/e2e.db`，不会碰开发库。本机没有 Playwright 浏览器时：
> `PLAYWRIGHT_CHANNEL=chrome npm run test:e2e`；Python 不在 PATH 时用 `E2E_PYTHON=/path/to/python`。

- 默认 `fake` 模型、本地存储、SQLite 临时库；CI 不连真实模型/Redis/MinIO。
- `.github/workflows/ci.yml`：`.[dev,queue]` → `ruff` → `npm ci` → `vitest` → `vue-tsc + vite build` → Playwright E2E → `pytest --cov` → `compileall`；独立 `docker` job 做镜像 build/run/health。
- 关键修复都留了能真的失败的测试（429 日志、并发认领、跨机构过滤、引文校验等）。

> 验证状态（2026-11-26）：本机 `ruff` 0 错误、`pytest 301`、覆盖率 **84.92%**（门槛 80%）、`vitest 113`、Playwright E2E **5 passed**、`npm run build`、`compileall`、Docker build/run（容器内 E2E 登录流程）均通过。
> CI workflow 已配置；仓库尚未 push 到 GitHub，因此还没有远端 Actions 运行记录。
> 在只读沙箱里跑测试可能因 `var/test.db` 或 `web/node_modules/.vite-temp` 不可写而失败，属于环境权限，不是用例失败。

## 项目结构

```text
app/
  core/        配置 / 数据库 / 错误码 / job-stage / 存储 / 审计 / 限流 / Celery
  models/      22 张表
  llm/         fake / qwen 模型抽象
  api/         依赖、认证（登录/会话）、路由汇总
  modules/
    intake/    解析 → OCR → 抽取 → 三级门禁 → 生效
    kb/        切分 → 向量 + BM25 → RRF → 重排 → 引用校验
    plan/      claims → 引用校验 → 28 天任务 → 签发
    review/    打卡 / 复评趋势 / 对比
    eval/      数据集 → 跑批 → 分层指标
web/           Vue 3 SPA + vitest + dist（不入库）
alembic/       迁移
scripts/       引导、造数据、评测、预检、e2e 冒烟
tests/         pytest
docs/          契约 / 评测口径 / 产品图 / 交接 / 面试 / PPT 借鉴
.github/       CI
```

## 文档

- [产品功能图](docs/PRODUCT_MAP.md)
- [模块契约](docs/CONTRACTS.md)
- [评测口径](docs/EVAL.md)
- [交接摘要](docs/HANDOVER.md)
- [三分钟演示脚本](docs/DEMO.md)
- [面试口径与高频问答](docs/INTERVIEW.md)
- [课程 PPT 借鉴清单](docs/PPT_BORROW.md)
- [待办 / 已知风险](docs/TODO.md)

## 已知限制

- **本地登录不是 OIDC/SSO 的替代**：OIDC 模式走企业 IdP；本地模式仍有 MFA/找回密码/服务端 session 吊销/完整 CSRF token 缺口，Cookie 认证依赖 SameSite=Lax。
- **默认 SQLite**：并发写只适合单 worker 演示；生产切 PostgreSQL。
- **向量检索**：SQLite 下是 Python 余弦；pgvector + HNSW 迁移已备好，但需要真 PG 才生效。
- **Celery**：默认 inline；celery 模式为单 worker/Windows solo，未做分布式限流与消息绝不丢承诺。
- **OIDC 已实现但未接真实 IdP**：本地/CI 用 fake issuer 单测；OIDC 模式仍需部署者用真实 IdP 联调，未做 SAML/自动账号开通。
- **未做**：SAML、OIDC 自动角色映射/refresh token、MFA、原件水印、真实 MinIO 冒烟、等保/HIS 接口。
- 业务数据是**合成/演示数据**，不是生产系统。

## 路线图

- [x] OCR 接入 / 三路抽取 / 三级门禁 / 版本快照
- [x] 混合检索 / 引用校验 / 拒答 / 方案签发
- [x] 打卡 / 复评 / 多租户 RBAC / 限流 / 复评审计
- [x] Celery 异步解析 / CI / 报告删除
- [x] 本地账号登录（scrypt + HttpOnly Cookie + 登录页/守卫/退出）
- [x] 通用 OIDC SSO（Discovery + PKCE + JWKS 验签）
- [ ] 真实 IdP 联调 / SAML / 自动角色映射
- [ ] 六段式健康报告 + 工作流编排（参考课程 PPT）
- [ ] 固定 24 项 Schema（缺项 null、不删行）
- [x] Playwright E2E（入口/路由/上传 PDF.js/身份切换）
- [x] Dockerfile + compose app + CI docker smoke
- [ ] 真实 MinIO 冒烟 / 生产部署

## License

MIT，见 [LICENSE](LICENSE)。

> 如果这个项目对你有帮助，欢迎点一个 Star ⭐
