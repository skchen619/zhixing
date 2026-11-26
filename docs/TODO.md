# 待办总览（TODO / 交接清单）

> 更新：2026-11-26 OIDC 收尾。当前基线 `v0.11.0-oidc`，测试 **pytest 301 / vitest 113 / build 通过**。
> 各阶段细节见 `docs/HANDOVER.md` 与 `.devflow/reviews/`。
> 已完成的 feature：ocr-intake(V0.2) → vue-spa(V0.3) → original-pdf-review(V0.4) → checkin-review(V0.5) → minio-storage(V0.6) → multi-tenant-rbac(V0.7) → api-rate-limit(V0.8) → review-audit-ops-auth(V0.9) → celery-async(V0.10) → local-auth → oidc-sso(V0.11)

## 0. 已收尾：minio-storage（v0.6.0-storage）

- [x] 代码审查：1 阻断（迁移先传后校验）+ 6 major 已修
- [x] 安全复查：0 阻断 / 10 加固（compose 绑定/默认密码、迁移 KEY_RE、空 AK/SK 回落、TLS、Settings repr）
- [x] tag `v0.6.0-storage`
- [ ] 真实 MinIO 冒烟（当前环境没装 boto3、没起 MinIO）：
  `docker compose --profile storage up -d minio` → `pip install ".[s3]"` →
  `python scripts/migrate_storage_to_s3.py --apply --verify` → `.env` 切 `STORAGE_PROVIDER=s3` → 重启验证上传/解析/原件预览

## 1. P1 产品能力（按价值排序）

- [x] **Celery 异步任务**（v0.10）：报告解析/重解析走队列（`app/core/celery_app.py` + `intake/tasks.py`），
  投递失败 503 保留 queued，任务条件认领，前端详情 2s 轮询；默认仍 inline。指南入库/评测仍同步
- [x] **多租户权限矩阵**（v0.7）：角色（咨询师/审核/管理员）+ **存量接口按 id 取对象补 org 过滤**（安全报告 H4/A1；已修）；
  详见 README「多租户与权限矩阵」、HANDOVER 第十二节；默认已本地账号登录，demo 头可伪造但默认关闭；通用 OIDC 已可选实现，真实 IdP 联调仍 P1。
- [ ] **原件水印**：PDF 预览/导出叠加「机构+操作人+时间」（安全报告 H3 预留了钩子位）
- [x] **接口限流**（v0.8）：原件 30/min、打卡 60/min、复评两接口共享 60/min；429 + `Retry-After`，429 不写审计；单进程内存（多 worker 各自计数，分布式另立 feature）
- [x] **复评读取审计**（v0.9）：两个复评 GET 成功写 `review.view`（404/429 不写）；`/docs` 等可关、health 运维面有 token/本机限制
- [x] 本地账号登录：scrypt + HttpOnly Cookie + 登录页/守卫/退出（2026-11-26）
- [x] 通用 OIDC SSO：Discovery + PKCE + JWKS 验签（2026-11-26）；真实 IdP 联调未做
- [ ] SAML/自动角色映射/refresh token

## 2. P2 前端打磨（小项）

- [x] 窄屏（<1180px）只保留页面滚动；PDF 区不再套第二根滚动条，联动后滚回原件区（2026-11-26）
- [ ] 指标行无 `page_no` 时提示「本行无页码，请整页比对」
- [ ] 旋转页（rotate=90/270）PDF 高亮坐标
- [ ] PDF.js 错误信息做错误码映射（不透出内部细节）
- [ ] 方案任务行「完成 N/计划天数」（需要生成时记录每任务计划天数）
- [ ] 打卡日期选择器（补录历史；后端窗口/下界校验已就绪）
- [ ] 列表分页（报告/方案/指南；报告数 >500 前）
- [x] Playwright E2E 冒烟（入口/路由/上传 PDF.js/身份切换；2026-11-25）
- [x] Dockerfile + compose `app` 服务 + CI docker build/run；容器内 E2E 登录流程通过（2026-11-26）
- [ ] 真实 MinIO 冒烟 / 生产部署

## 3. P3 数据 / 文档 / 交付

- [ ] **存量同人客户合并脚本**：历史数据里同一人被拆成多个 customer（当前合并只对之后的抽取生效）
- [ ] 旧失败报告清理/批量重跑（11-21 那批 `EXTRACTION_FAILED`/`PARSE_FAILED`）
- [x] 产品功能图 docx 已不在仓库（`output/` 未入库）；需要交付时再按 README/PRODUCT_MAP 重新生成
- [x] PRD/README/HANDOVER/PRODUCT_MAP 的测试数与能力已同步到 301/113（OIDC 收尾）
- [ ] 无 git remote → PR 需要远程地址；分支/提交已按 feature 拆分好
- [x] 演示脚本 + 常见追问（3 分钟演示路径、10 个问题）——已写入 `docs/DEMO.md`

## 4. 质量基建

- [x] 拆分 `intake/service.py`：facade + common/reads/lifecycle/review/dashboard（2026-11-25，276 pytest 回归）

- [x] CI（GitHub Actions）：`.github/workflows/ci.yml` 跑 ruff + pytest/coverage + vitest + build + Playwright E2E + compileall；独立 docker job 做 build/run/health（不跑 npm audit，镜像 advisories 不可用）
- [x] Ruff（E4/E7/E9/F/I）+ CI 静态检查；覆盖率 84.93%，门槛 80%
- [ ] 前端 ESLint（本次只做 Python；单独 feature）
- [ ] 覆盖率继续提升（当前 84.93%，优先补 OCR/异常分支）
- [ ] 并发打卡测试（SQLite 线程不稳定，换 PG 后补）

## 5. 已知遗留风险（代码/产品都有记录）

| 类别 | 项 | 出处 |
| --- | --- | --- |
| 安全债 | 真实 IdP 未联调；demo 模式仍可伪造头（默认关闭） | 安全报告 H5 |
| 认证 | 本地登录未做 MFA/找回密码/集中式 session 表/完整 CSRF token；OIDC 未按 `(iss, sub)` 绑定 | local-auth / OIDC PRD |
| 数据 | 同人客户历史未合并；合成 PDF 无生日时按姓名合并（演示便利） | 打卡安全报告 H3/H5 |
| 前端 | E2E 5 个冒烟；PDF.js worker 1.27MB；分页缺失 | vue-spa / original-pdf-review 审查报告 |
| 运维 | 原件整块读内存（≤20MB）；无备份策略；`downgrade 0001` 会删打卡数据 | HANDOVER / 安全报告 |

## 6. 新会话启动指引

1. 先读：`docs/TODO.md`（本文件）→ `.devflow/state.json` → `docs/HANDOVER.md`
2. 当前基线：`git log -1`（应为 `v0.11.0-oidc` 对应提交）
3. 验证环境：
   - `python`：`C:\Users\86159\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`
   - `PYTHONPATH`：`C:\Users\86159\Documents\deepseek-harness\default-workspace\.pylibs`
   - 前端：`cd web && npm test && npm run build`（Node/npm 已装在 D 盘；无 pnpm）
4. 建议第一步：真实 MinIO 冒烟或真实 IdP 联调；前端打磨按实际演示需要排
5. 不要并行做两件跨模块的事；新 feature 按 `/dev` 走 PRD → 计划确认 → TDD → review → security → tag
