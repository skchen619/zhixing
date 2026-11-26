# 交接摘要（HANDOVER）

> 一页纸版本：给未来的自己 / 接手的人。当前交付点见 `git tag`（最新 `v0.11.0-oidc`：本地登录、OIDC、Docker、E2E、质量门禁与前端收口）。
> 更细的文档：`README.md`（能力与用法）、`docs/CONTRACTS.md`（模块契约）、
> `docs/EVAL.md`（指标口径与天花板）、`docs/PRODUCT_MAP.md`（能力地图）。

## 一、现在是什么状态

**智行 · 检后健康干预平台**：体检报告（含扫描件）→ 指标结构化 → 四道人工门禁 → 可溯源干预方案 + 28 天计划。
核心约束：**AI 只出底稿，人点确认才生效；每条建议必须能指回指南条款，没有依据就拒答。**

- 后端 301 个 pytest + 前端 113 个 vitest 全绿（离线可跑，SQLite + fake 模型）
- 前端：Vue 3 SPA（`web/`），FastAPI 只托管构建产物 `/` 与 `/assets`；旧版 Jinja2 已删除
- 构建校验：compileall 0 错、全包导入、alembic 迁移 22 表与 ORM 一一对应
- 真实模型实测（qwen-plus + text-embedding-v3 + qwen-vl-ocr）：外部 15 份真实版式报告 **15/15** 可解析（含 2 份扫描件）

## 二、怎么跑起来（3 分钟）

```bash
python -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev,queue]"
python scripts/dev_bootstrap.py          # 建演示机构/指标字典/示例指南
cd web && npm install && npm run build   # 前端构建（首次/前端改动后）
uvicorn app.main:app --reload --port 8000
# 管理后台 http://127.0.0.1:8000/    API 文档 /docs
```

离线演示：`.env` 里 `LLM_PROVIDER=fake`（确定性、零成本）；接真实模型改成 `qwen` + 填 `DASHSCOPE_API_KEY`。

## 三、关键开关

| 配置 | 作用 |
| --- | --- |
| `LLM_PROVIDER=fake\|qwen` | 抽取/方案/向量化用离线假模型还是真实百炼 |
| `OCR_PROVIDER=auto\|qwen\|fake\|off` | 扫描件 OCR；`off` 回到「扫描件判失败转人工」 |
| `OCR_MAX_PAGES=20` / `OCR_DPI=150` / `OCR_MAX_PIXELS=4000000` | OCR 资源上限（按「待识别页数」算） |
| `MAX_UPLOAD_MB=20` / `MAX_REPARSE_ATTEMPTS=2` | 上传体积与失败重解析次数上限 |
| `TRUSTED_HOSTS=127.0.0.1,localhost` | Host 白名单（防 DNS rebinding） |
| `RATE_LIMIT_*_PER_MIN` / `RATE_LIMIT_ENABLED` / `RATE_LIMIT_WINDOW_SECONDS` | 原件/打卡/复评限流（默认 30/60/60，窗口 60s；单进程内存） |
| `ENABLE_API_DOCS` / `APP_ENV` | `/docs`、`/redoc`、`/openapi.json` 开关；`APP_ENV=prod` 强制关闭 |
| `HEALTH_TOKEN` | `/health/deps`、`/health/workers` 令牌；空 = 仅本机/测试客户端 |

## 四、数字与口径（别记错）

| 指标 | 值 | 口径提醒 |
| --- | --- | --- |
| 自建集（20 条）抽取 F1 / 判定 / Recall@5 | 1.00 / 1.00 / 1.00 | **同源语料上限**，不是真实场景性能 |
| 端到端引用可溯源率 | 0.85（17/20 claim） | 3 条转人工、0 条幻觉引用流出 |
| 外部版式巡检 | **15/15** | 13 份文本 + 2 份扫描件 OCR；改进前 3/15 |
| 扫描件 OCR | 150dpi ≈4.7s/页、≈2.8k tokens/页 | 05 样本 2 页 1895 字 → 19 项指标；15 样本 → 13 项 |
| 评测成本 | 20 条 ¥0.0036；外部 15 份 ¥0.0604 | 成本字段是估算，tokens 是实测 |

## 五、审查结论（已闭环）

- 代码审查（`/.devflow/reviews/2026-11-22-code-review.md`）：5 条阻断全修，含「失败报告能走完门禁」「无依据 claim 可签发」「并发双签发」；
- OCR 代码审查（`/.devflow/reviews/2026-11-22-ocr-code-review.md`）：1 阻断 + 6 major + 9 minor 已修，7 条遗留写明触发时机；
- 安全复查（`/.devflow/reviews/2026-11-22-security.md`）：0 阻断，5 条加固已修（重解析上限、页图像素上限、Host 白名单、上传体积、机构归属）。

## 六、必须知道的遗留项

1. **演示模式可伪造**：`AUTH_MODE=demo` 仍用 `X-User-Email`，仅供离线测试/本地演示；默认 `session` 是邮箱+密码+HttpOnly Cookie，`oidc` 走企业 IdP；真实 IdP 联调仍是 P1；
2. rawtext 里是明文 PII，没有保留期/加密策略；
3. OCR 文本进 extractor prompt 的间接提示词注入面（现有 quote 校验 + 人工门禁限制危害）；
4. ~~`pyproject.toml` 有 `[tool.ruff]` 配置但 dev 依赖里没有 ruff~~（已由 §十七 质量门禁修掉）；
5. 旧产品图 docx（未入库）已废弃，能力与流程以 `docs/PRODUCT_MAP.md` 为准。

## 七、P1（按优先级）

打卡/复评闭环 → MinIO 存储 → 多租户与权限矩阵 → Celery 异步化 → CI 回归门禁 → 本地登录 / OIDC（均已完成）；当前剩余 P1：真实 IdP 联调、真实 MinIO 冒烟。

## 八、前端（Vue 3 SPA）速查

```powershell
cd web
npm install            # 首次
npm run build          # 产出 web/dist；FastAPI 自动托管 / 与 /assets（构建产物不入库）
npm test               # vitest（113 例）
npm run dev            # 开发：5173，/api 代理到 8000
```

- 构建失败提示 `esbuild ... Access is denied`：已通过 `vite.config.ts` 固定 `ESBUILD_TMPDIR=web/.tmp` 解决；
- 没构建时 `/` 返回 503（带提示）；`/legacy/*` 已删除，访问返回 404；

### 前端改版的已知遗留

> 已修复（2026-11-26）：上传重复文件提示会随跳转消失；窄屏核对页 PDF 区双滚动条与联动后不回原件区。

1. 列表接口一次拉 200 条、无分页（报告数 >500 前补）；
2. Playwright E2E 是 5 条冒烟（登录守卫 / 四路由 / 上传 PDF.js / 审核身份），不等于完整交互回归；
3. 安全复查遗留：demo 模式仍可伪造 `X-User-Email`（默认关闭）、devDependencies advisory、CSP `style-src 'unsafe-inline'`；
   `/docs`/`/health` 暴露、存量接口 org 过滤已分别在 v0.9/v0.7 收口。
## 九、核对页原件查看（PDF.js 双栏）

- 报告详情页左栏 = 原件查看器（翻页/页码/缩放），右栏 = 门禁与指标表；点指标行「第 N 页」联动跳页并尝试高亮引文；
- 后端 `GET /api/v1/intake/reports/{id}/original`：org 校验、inline 预览、`Cache-Control: no-store`、审计 `intake.view_original`；
- 下载默认关闭（`ALLOW_ORIGINAL_DOWNLOAD`）；不返回原文件名（防 PII 泄漏）；
- 扫描件无文本层坐标：只跳页 + 提示整页比对，不做假高亮；
- 验收：打开任意已解析报告 → 点「查看原件」→ 左栏出现 PDF → 点指标行「第 N 页」→ 左栏跳到该页；文本 PDF 有黄色高亮，扫描件有提示；
- 注意：`pdfjs-dist` worker 约 1.2MB，已随 dist 打包并动态 import，不影响首屏；`npm install` 偶发网络失败需重试。
## 十、打卡与复评（P1 第一批）

### 打卡
- 只有**已签发（approved）**方案可打卡；未签发/退回/拒答 → 409；
- 任务行「完成/跳过」+ 备注；同 (plan, task, date) 幂等 upsert，不产生重复行；
- 依从性 = **不同打卡日期**的完成天数 / 28（按日期去重，不是打卡行数），方案详情顶部进度条 + 每任务完成次数；
- 记录写审计 `plan.checkin`（before/after），能回答「谁把哪个任务改成了什么」；打卡窗口 = 计划 start_date 起 28 天，超出 422；
- 日期由前端传客户当地 `YYYY-MM-DD`，服务端校验不晚于今天（跨时区生产化时再改）。

### 复评
- 入口：已签发方案详情右上角「复评对比」→ `/customers/{id}/review`；
- 对比对象：该客户**最近两次已生效修订**（draft/confirmed 不参与）；同一客户多次上传会自动按姓名合并（否则复评永远没有两次修订）；
- 趋势规则：`metric_dict` 没有 direction 字段，所以用「到参考区间距离」：距离变小=改善、变大=恶化、相等=持平；
  无参考区间 → `unknown`（UI 标「无法判断」，不伪造结论）；
- 「用最新报告生成新方案」复用现有生成链路（按最新生效修订重跑检索+引用校验）；
- 不足两份生效报告 → 空态提示先补一份生效报告；\n- 同一客户多次上传按「同名 + 生日一致」自动合并（合并写审计 `intake.customer_merge`，生日冲突不合并）；

### 迁移
- 新增 `alembic/versions/0002_plan_checkin.py`（`plan_checkin` 表 + 唯一约束 `uq_checkin_slot` + 索引）；downgrade 会删打卡表数据，回滚前先备份；
- `test_schema.py` 已改为支持链式多迁移（22 张表），升级/降级都有测试。

## 十一、对象存储（MinIO/S3，可选）

- `STORAGE_PROVIDER=local`（默认）| `s3`；`get_storage()` 工厂按配置返回，业务层零改动；
- 协议：`save_bytes / read_bytes / exists / delete / health`；key 规则两种后端一致；
- S3 后端延迟导入 boto3（`pip install ".[s3]"`），离线环境不需要；
- 迁移脚本 `scripts/migrate_storage_to_s3.py`：默认 dry-run，`--apply` 才上传，`--verify` 读回校验；先全量校验 key（混入 `.env` 等杂项直接中止，不上传任何对象）；自动建私有桶；
  **不删本地文件**，可重复跑（已存在跳过）；
- 安全：私有桶、服务端读取、不生成预签名 URL；`S3_*` 只从环境读取，不进日志；
- 回滚：切回 `STORAGE_PROVIDER=local` 即可（迁移期间本地文件保留）；
- 注意：RawText JSON 含 OCR 文本（PII），桶必须私有；后续可加 SSE/生命周期。

## 十二、多租户与权限矩阵（v0.7）

- 角色：`consultant`（咨询师）/ `reviewer`（审核）/ `admin`（管理员），定义在 `app/core/roles.py`；
  - 咨询师：上传/重解析、三门禁、生成方案、打卡；
  - 审核：只读 + 签发/退回（门禁 4）；
  - 管理员：全部 + 指南导入 + 评测。
- 服务端强制：写接口 `require_role(...)` → `403 PERMISSION_DENIED`；前端 `web/src/utils/permissions.ts` 只做显隐。
- 机构隔离：`get_report_detail / confirm_basic / review_metrics / confirm_effective / open_original / reparse_report /
  get_plan / approve_plan / reject_plan / get_guideline_detail` 全部要求 `org_id`；跨机构与不存在统一 404；
  公共指南（`org_id IS NULL`）可读不可写。
- `GET /api/v1/me`：`{email, name, role, role_label, org_id, org_name, auth_mode}`；SPA 顶栏显示岗位，session 模式显示退出登录，demo 模式保留身份切换
  （`manager@example.com` / `consultant@example.com` / `reviewer@example.com`，与后端 `DEMO_ROLE_USERS` 必须同步）。
- 第二机构 `demo-b` + `tenantb-admin@example.com` 也由 bootstrap seed，用于现场演示跨机构 404；SPA 切换器仍只列 demo 三角色。
- `is_active=false` → 403；未知邮箱 → 404。
- 指南唯一约束改为 `(org_id, title, version)`（`0004_guideline_org_unique`），两家机构可导入同名同版指南；
  幂等 job key 也带 org（`guideline:{org}:{title}:{version}`）。
- PDF.js 原件请求带 HttpOnly 会话 Cookie；审计 actor 与跨机构校验按当前登录身份。
- 迁移：`0003_user_roles`（`health_manager` → `consultant`，downgrade 有损）、`0004_guideline_org_unique`；
  SQLite `create_all` 路径由 `bootstrap.normalize_legacy_roles()` 兜底旧角色。
- `0004` 降级遇到「跨机构同名同版本指南」会**显式拒绝**（不静默删数据），回滚优先恢复备份；
  公共指南（`org_id=NULL`）的唯一性由 `ingest_guideline` 的应用查询保证，DB 唯一约束对 NULL 不生效。
- 已知遗留：真实 IdP 未联调（OIDC 代码已实现）；demo 模式仍可伪造头（默认关闭）；评测是全局数据，所以只给管理员；
  平台公共指南仍只能由 seed/脚本维护（接口不允许写公共指南）。

## 十三、接口限流（v0.8）

- 实现：`app/core/rate_limit.py` 单进程内存滑动窗口（`deque` + `threading.Lock`，时钟可注入）；不引第三方依赖。
- 四个端点：原件 30/min、打卡 60/min、复评 `metric-trend`/`review-diff` 共享 60/min，窗口 60s。
- 429：`RATE_LIMITED` + `detail.retry_after_s` + `Retry-After`；检查在认证/角色之后、业务之前，所以
  404/403 优先、429 不写审计/不写打卡/不返回复评数据；429 只记一条 warning 日志（user id/category/retry_after，无 PII）。
- 配置：`RATE_LIMIT_ENABLED` 与四个 `RATE_LIMIT_*`；0/负数启动报错；每测试前重置限流器。
- 前端：PDF 原件遇到 429 显示「请求太频繁」；打卡/复评直接展示后端中文 message。
- 局限：多 worker 各自计数（限额 × 进程数）；限流按进程内存，分布式限流另立 feature。

## 十四、复评审计与运维面（v0.9）

- 复评两个 GET 成功后写 `review.view` 审计：`object_type="customer"`、`after.endpoint` 区分
  `metric-trend`/`review-diff`；趋势还记**实际命中**的 `codes`/`limit`（不原样落用户输入）。404/429 不写；actor 来自当前身份。
- `ENABLE_API_DOCS` + `APP_ENV` 控制 `/docs`/`/redoc`/`/openapi.json`；`APP_ENV=prod|production`（首尾空白忽略）强制关闭；
  `redoc` 已加入 SPA 保留前缀，关闭时 404 不会被 index.html 兜底。
- `/health` 公开；`/health/deps`、`/health/workers` 在 `HEALTH_TOKEN` 非空时必须带 `X-Health-Token`
  （至少 16 字符，1–15 字符启动失败；去空白、按 bytes 做 `secrets.compare_digest`），为空时只允许 loopback/testclient/testserver。
- 反向代理下 `request.client.host` 是代理 IP，必须配 `HEALTH_TOKEN`；不信任 `X-Forwarded-For`。
- 未做：审计查询页/去重/保留期、docs 登录、真实 IdP 联调。

## 十五、Celery 异步解析（v0.10）

- `app/core/celery_app.py`：Redis broker、无 result backend、`task_acks_late`、`worker_prefetch_multiplier=1`；
  job 表是唯一状态源；`CELERY_STALE_AFTER_SECONDS`（默认 3600，与 Redis visibility timeout 同量级）用于回收失联 worker 的 running job。
- `app/modules/intake/tasks.py#parse_report_task`：按 job id 条件认领 queued（或超时 running）；重复投递 rowcount=0
  直接返回；pipeline 之前的异常兜底标 failed 并落 running stage。
- 上传/重解析在 `TASK_MODE=celery` 时只落库+投递；投递失败 `503 JOB_QUEUE_UNAVAILABLE`，job 保留 queued，
  重传同一文件可补投；重解析不再 422；queued/running 时重解析返回 409。broker 故障时投递约数秒后 503（连接超时）。
- 解析排队/执行中，人工门禁（确认基础信息/核对指标/确认生效）返回 409，避免 worker 把状态写回 extracted。
- 前端报告详情 queued/running 每 2s 轮询，终态/卸载停止。
- 启动：先 `pip install -e ".[queue]"`；`python -m celery -A app.core.celery_app worker --loglevel=INFO --pool=solo`
  （Windows 必须 solo）；Redis 可用 WSL（`systemctl start redis-server`）或 compose `redis`。
- 回滚：`TASK_MODE=inline` + 重启；无迁移。
- 已知限制：Redis 丢消息/job 表可重投但不承诺绝不丢；SQLite 多写需单 worker；长任务 visibility timeout 未调优。

## 十六、intake service 拆分（2026-11-25）

- `app/modules/intake/service.py` 从工作区 pre-split 的约 1137 行降为 **31 行 facade**，只做 re-export
  （HEAD 里是 987 行；1137 行包含此前未提交的删除/指标排序改动）；
- 实现按用例拆分：
  - `constants.py`：门禁白名单 / 可重试错误码 / job 完成状态（唯一来源）
  - `common.py`：共享查询 / 展示 / 快照 helper（依赖 models/core/rules/extractor，不依赖 pipeline）
  - `reads.py`：`get_report_detail`、`open_original`、`list_reports`
  - `lifecycle.py`：`create_report`、`delete_report`、`reparse_report`、`_resolve_customer`
  - `review.py`：`confirm_basic` / `review_metrics` / `confirm_effective`
  - `dashboard.py`：`metrics_summary`
- 依赖方向：`common ← reads/lifecycle/review/dashboard ← service`，另有 `lifecycle → reads`，无循环 import；
- router / scripts / tests 的公开调用仍走 `service`；少数测试为了 patch 存储 seam 直接 import `reads/lifecycle/common`，不是 API 变化；
- 验证：pytest 276 / vitest 109 / build / compileall 全绿。

## 十七、质量门禁（2026-11-25）

- **Ruff**：只开 `E4/E7/E9/F/I`（import/未定义/未使用/排序），`ruff check app tests scripts` 0 错误；
  B/UP/RUF 等风格规则另立 feature，不做全仓 `ruff format`。
- **覆盖率**：pytest-cov 只统计 `app/`，当前 **84.92%**，`pyproject.toml` 门槛 **80%**（约 4.9 点缓冲）。
- **CI**：`.github/workflows/ci.yml` 增加 `ruff check` 与
  `pytest --cov=app --cov-report=term-missing`（阈值由 pyproject 的 `fail_under=80` 统一控制）；本地命令与 CI 一致。
- 清理了 182 条 lint：176 条自动修（F401/I001），5 条 F841、1 条 E402 手工修。
- 未做：前端 ESLint、Codecov、B/UP/RUF 全量规则。

## 十八、Playwright E2E（2026-11-25）

- `web/e2e/smoke.spec.ts` 5 个浏览器冒烟：未登录跳登录、登录后侧边栏/四路由、上传 PDF→详情→PDF.js canvas、reviewer 登录角色徽章；
- `web/playwright.config.ts` 的 `webServer` 调 `scripts/e2e_server.py`：独立 `var/e2e.db` + fake/inline + `bootstrap(reset=True)`，不碰 `var/dev.db`；端口 8100；
- CI 只装 chromium 并跑 `npm run test:e2e`；失败时 `upload-artifact` 保留 `web/test-results` / `web/playwright-report`，本地 trace/screenshot 已 gitignore；
- 本机若已有 Chrome，可用 `PLAYWRIGHT_CHANNEL=chrome` 跳过浏览器下载；CI 仍用 Playwright chromium。
- 未做：真实 MinIO 冒烟、生产级部署（K8s/反向代理）。

## 十九、Docker（2026-11-26）

- 多阶段 `Dockerfile`：`node:22-slim` 构建 `web/dist` → `python:3.12-slim` 运行；运行时只带 dist，不带 Node/前端源码；
- 非 root `appuser`（uid 10001）；`/app/var` 预创建并 chown，compose `appdata` 卷持久化 SQLite/storage；
- `compose` 默认环境：`APP_ENV=prod`、`AUTH_MODE=session`、`DATABASE_URL=sqlite:////app/var/dev.db`、fake LLM/OCR、inline；
  `SESSION_SECRET`/`DEMO_PASSWORD` 必须由部署者注入（compose `${VAR:?}`，缺省启动失败）；
  镜像本身默认仍是 dev + docs 开 + OCR auto，安全默认值由 compose/CI 显式传入；
- 容器范围：只带 SQLite/fake/inline 运行依赖；PG/Celery/S3 需要额外 extras，不在默认镜像；
- 本机验证：`docker build -t zhixing:dev .` 成功；容器 `/health` 200、`/` 返回智行 SPA、`/assets/*` 200；
  以容器地址跑 Playwright 4 条，全部通过；`/app/var` 命名卷 owner 为 appuser；
- CI 独立 `docker` job：build → run → health/首页 → 失败打日志；不推送镜像；
- 未做：镜像瘦身（当前 ~727MB）、registry/K8s、PG 自动切换；Python 依赖未锁版本（`pymupdf>=1.24`
  当前解析到 2.x，会拉 onnxruntime 等大依赖），clean build 版本不完全可复现。

## 二十、本地账号登录（2026-11-26）

- `AUTH_MODE=session`（默认）：`POST /api/v1/auth/login` 校验邮箱+scrypt 密码，写 HttpOnly `zhixing_session`
  Cookie（HMAC-SHA256，7 天，token 含 `uid/iat/epoch`）；`/auth/logout` 递增 `user.session_epoch` 清 Cookie，
  服务端旧 token 立即失效；未登录业务接口 401。
- `AUTH_MODE=demo`：保留 `X-User-Email`，仅供 pytest/本地演示；三种模式（session/demo/oidc）由 `app/api/deps.py` 分支。
- `app_user.password_hash`（Alembic 0005）+ `session_epoch`（0006）；bootstrap 给演示账号补默认 `DEMO_PASSWORD`
  hash，已有 hash 不重置；改已有库密码用 `scripts/set_password.py`（会注销旧会话）。
- 生产 `APP_ENV=prod` 配置校验：必须 `AUTH_MODE=session|oidc`、随机 `SESSION_SECRET`≥32、非默认 `DEMO_PASSWORD`；
  compose 用 `${SESSION_SECRET:?}` / `${DEMO_PASSWORD:?}`，不提供公开默认。
- 登录按 `IP+email` 限流（10/min），未知邮箱也执行 dummy scrypt 并同样计数；登录页不展示默认密码。
- 前端 `/login` + 路由守卫 + session store + 退出；session 模式隐藏演示身份切换。
- Docker/compose 默认 session，`SESSION_SECRET`/`DEMO_PASSWORD` 显式注入；容器内登录+E2E 验证。
- 未做：真实 IdP 联调、SAML、MFA、找回密码、服务端 session 表、完整 CSRF token；Cookie 依赖 SameSite=Lax。

## 二十一、通用 OIDC SSO（2026-11-26）

- `AUTH_MODE=oidc`：`app/core/oidc.py` 做 Discovery + Authorization Code + PKCE S256 + state/nonce +
  JWKS 验签（PyJWT，算法白名单 RS256/ES256）；成功后复用 `zhixing_session` Cookie。
- 只允许已存在本地用户按 email 登录（不自动 provisioning）；未知/停用/重复 email → `/login?error=oidc_user_not_found`。
- `/auth/config` 公开返回 `{auth_mode, provider_name, login_url}`；oidc 模式 `LoginPage` 只显示 SSO 按钮。
- `AUTH_MODE=oidc` 时本地 `POST /auth/login` 返回 400；session/demo 模式不回归。
- `oidc` extra：`PyJWT[crypto]`；Dockerfile 安装 `.[oidc]`，CI 安装 `.[dev,queue,oidc]`。
- 未接真实 IdP：测试用 fake discovery/JWKS/签名；部署者需配置 `OIDC_ISSUER`/`CLIENT_ID`/`REDIRECT_URI` 并联调。
- 未做：SAML、自动角色映射、refresh token、RP-initiated logout。
- 已知迁移边界：老 PG 库中非演示用户的 `password_hash=NULL` 无法登录，需用 `scripts/set_password.py` 设置。
