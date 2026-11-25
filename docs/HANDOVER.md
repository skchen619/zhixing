# 交接摘要（HANDOVER）

> 一页纸版本：给未来的自己 / 面试官 / 接手的人。当前交付点见 `git tag`（最新 `v0.6.0-storage`；权限矩阵完成后计划 `v0.7.0-rbac`）。
> 更细的文档：`README.md`（能力与用法）、`docs/CONTRACTS.md`（模块契约）、
> `docs/EVAL.md`（指标口径与天花板）、`docs/PRODUCT_MAP.md`（能力地图）。

## 一、现在是什么状态

**知衡 · 检后健康干预平台**：体检报告（含扫描件）→ 指标结构化 → 四道人工门禁 → 可溯源干预方案 + 28 天计划。
核心约束：**AI 只出底稿，人点确认才生效；每条建议必须能指回指南条款，没有依据就拒答。**

- 后端 281 个 pytest + 前端 105 个 vitest 全绿（离线可跑，SQLite + fake 模型）
- 前端已迁移到 Vue 3 SPA（`web/`）；旧 Jinja2 页面保留在 `/legacy/*` 作回滚兜底
- 构建校验：compileall 0 错、全包导入、alembic 迁移 22 表与 ORM 一一对应
- 真实模型实测（qwen-plus + text-embedding-v3 + qwen-vl-ocr）：外部 15 份真实版式报告 **15/15** 可解析（含 2 份扫描件）

## 二、怎么跑起来（3 分钟）

```bash
python -m venv .venv && .venv\Scripts\activate
pip install -e ".[dev]"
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

1. **演示身份 `X-User-Email` 可伪造**——角色矩阵已接，但只保证「合法身份不越权」，不抗伪造；真实 SSO/OAuth 仍是 P1（原「按 id 取对象无 org 过滤」已在 v0.7 修掉）；
2. rawtext 里是明文 PII，没有保留期/加密策略；
3. OCR 文本进 extractor prompt 的间接提示词注入面（现有 quote 校验 + 人工门禁限制危害）；
4. `pyproject.toml` 有 `[tool.ruff]` 配置但 dev 依赖里没有 ruff（工具链缺口）；
5. 产品图 docx（`output/知衡-产品功能图与流程图.docx`）停留在 OCR 接入之前（写着「扫描件 P1」「59 tests」），仓库里的 `docs/PRODUCT_MAP.md` 才是最新的。

## 七、P1（按优先级）

打卡/复评闭环 → MinIO 存储 → 多租户与权限矩阵（已完成） → Celery 异步化 → SSO/OAuth → CI 回归门禁。

## 八、前端（Vue 3 SPA）速查

```powershell
cd web
npm install            # 首次
npm run build          # 产出 web/dist；FastAPI 自动托管 / 与 /assets（构建产物不入库）
npm test               # vitest（79 例）
npm run dev            # 开发：5173，/api 代理到 8000
```

- 构建失败提示 `esbuild ... Access is denied`：已通过 `vite.config.ts` 固定 `ESBUILD_TMPDIR=web/.tmp` 解决；
- 没构建时 `/` 返回 503（带提示），`/reports` 等旧链接会 307 回 `/legacy/*`；
- 旧版页面在 `/legacy/*`：只作回滚兜底，链接仍指根路径（有构建时回 SPA，无构建时靠 307）。

### 前端改版的已知遗留

1. 上传「重复文件」提示会随跳转消失（应改成 `?duplicate=1` 在详情页展示横幅）；
2. 列表接口一次拉 200 条、无分页（报告数 >500 前补）；
3. 没有 Playwright E2E，交互靠 vitest + 人工验收；
4. 安全复查遗留 5 条（`/docs` 与 `/health` 暴露、devDependencies advisory、演示身份、存量接口 org 过滤、CSP 的 `style-src 'unsafe-inline'`）见安全报告。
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
  公共指南（`org_id IS NULL`）可读不可写；旧版 `/legacy/*` 页面也按演示机构过滤。
- `GET /api/v1/me`：`{email, name, role, role_label, org_id, org_name}`；SPA 顶栏显示岗位 + 演示身份切换
  （`manager@example.com` / `consultant@example.com` / `reviewer@example.com`，与后端 `DEMO_ROLE_USERS` 必须同步）。
- 第二机构 `demo-b` + `tenantb-admin@example.com` 也由 bootstrap seed，用于现场演示跨机构 404；SPA 切换器仍只列 demo 三角色。
- `is_active=false` → 403（含旧版 `/legacy/*` 页面；旧版 `_demo_user` 也校验）；未知邮箱 → 404。
- 指南唯一约束改为 `(org_id, title, version)`（`0004_guideline_org_unique`），两家机构可导入同名同版指南；
  幂等 job key 也带 org（`guideline:{org}:{title}:{version}`）。
- PDF.js 原件请求带 `X-User-Email`，审计 actor 与跨机构校验按当前身份。
- 迁移：`0003_user_roles`（`health_manager` → `consultant`，downgrade 有损）、`0004_guideline_org_unique`；
  SQLite `create_all` 路径由 `bootstrap.normalize_legacy_roles()` 兜底旧角色。
- `0004` 降级遇到「跨机构同名同版本指南」会**显式拒绝**（不静默删数据），回滚优先恢复备份；
  公共指南（`org_id=NULL`）的唯一性由 `ingest_guideline` 的应用查询保证，DB 唯一约束对 NULL 不生效。
- 已知遗留：`X-User-Email` 可伪造（H5，SSO 是 P1）；评测是全局数据，所以只给管理员；
  平台公共指南仍只能由 seed/脚本维护（接口不允许写公共指南）。

## 十三、接口限流（v0.8）

- 实现：`app/core/rate_limit.py` 单进程内存滑动窗口（`deque` + `threading.Lock`，时钟可注入）；不引第三方依赖。
- 四个端点：原件 30/min、打卡 60/min、复评 `metric-trend`/`review-diff` 共享 60/min，窗口 60s。
- 429：`RATE_LIMITED` + `detail.retry_after_s` + `Retry-After`；检查在认证/角色之后、业务之前，所以
  404/403 优先、429 不写审计/不写打卡/不返回复评数据；429 只记一条 warning 日志（user id/category/retry_after，无 PII）。
- 配置：`RATE_LIMIT_ENABLED` 与四个 `RATE_LIMIT_*`；0/负数启动报错；每测试前重置限流器。
- 前端：PDF 原件遇到 429 显示「请求太频繁」；打卡/复评直接展示后端中文 message。
- 局限：多 worker 各自计数（限额 × 进程数）；`X-User-Email` 可伪造；分布式/按 IP 限流另立 feature。

## 十四、复评审计与运维面（v0.9）

- 复评两个 GET 成功后写 `review.view` 审计：`object_type="customer"`、`after.endpoint` 区分
  `metric-trend`/`review-diff`；趋势还记**实际命中**的 `codes`/`limit`（不原样落用户输入）。404/429 不写；actor 来自当前身份。
- `ENABLE_API_DOCS` + `APP_ENV` 控制 `/docs`/`/redoc`/`/openapi.json`；`APP_ENV=prod|production`（首尾空白忽略）强制关闭；
  `redoc` 已加入 SPA 保留前缀，关闭时 404 不会被 index.html 兜底。
- `/health` 公开；`/health/deps`、`/health/workers` 在 `HEALTH_TOKEN` 非空时必须带 `X-Health-Token`
  （至少 16 字符，1–15 字符启动失败；去空白、按 bytes 做 `secrets.compare_digest`），为空时只允许 loopback/testclient/testserver。
- 反向代理下 `request.client.host` 是代理 IP，必须配 `HEALTH_TOKEN`；不信任 `X-Forwarded-For`。
- 未做：审计查询页/去重/保留期、docs 登录、SSO。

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
