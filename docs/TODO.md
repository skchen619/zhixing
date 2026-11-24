# 待办总览（TODO / 交接清单）

> 更新：2026-11-24。当前代码基线 `f8c3ed2`（未打 tag），测试 **pytest 167 / vitest 79 / build 通过**。
> 各阶段细节见 `docs/HANDOVER.md` 与 `.devflow/reviews/`。

## 0. 当前在途：minio-storage（T1–T4 已实现，流程未收尾）

- [ ] `/code-review`：审查 `git diff v0.5.0-checkin..HEAD`（存储抽象、S3Storage、迁移脚本、配置）
- [ ] `/security-scan`：S3 凭据是否进日志/错误信息、桶私有、迁移脚本误操作、`get_storage` 单例切换
- [ ] 通过后打 tag `v0.6.0-storage`
- [ ] 真实 MinIO 冒烟（当前环境没装 boto3、没起 MinIO）：
  `docker compose --profile storage up -d minio` → `pip install ".[s3]"` →
  `python scripts/migrate_storage_to_s3.py --apply --verify` → `.env` 切 `STORAGE_PROVIDER=s3` → 重启验证上传/解析/原件预览

## 1. P1 产品能力（按价值排序）

- [ ] **Celery 异步任务**：解析/OCR/向量化从 `TASK_MODE=inline` 改队列（`app/core/jobs.py` 已是 stage 框架，接 celery 主要改投递与 worker）
- [ ] **多租户权限矩阵**：角色（咨询师/审核/管理员）+ **存量接口按 id 取对象补 org 过滤**（安全报告 H4/A1；这是当前最大安全债）
- [ ] **原件水印**：PDF 预览/导出叠加「机构+操作人+时间」（安全报告 H3 预留了钩子位）
- [ ] **接口限流**：原件、打卡、复评（防审计刷写/枚举）
- [ ] **复评读取审计**：`review.view` 事件（安全报告 H1）
- [ ] `/docs`、`/health/deps` 对外关闭或加鉴权（安全报告 H2）
- [ ] 演示身份 `X-User-Email` → SSO/OAuth（安全报告 H5）

## 2. P2 前端打磨（小项）

- [ ] 窄屏（<1180px）复评/核对联动后 `scrollIntoView`；`.review-pane-card` 双滚动条
- [ ] 指标行无 `page_no` 时提示「本行无页码，请整页比对」
- [ ] 旋转页（rotate=90/270）PDF 高亮坐标
- [ ] PDF.js 错误信息做错误码映射（不透出内部细节）
- [ ] 方案任务行「完成 N/计划天数」（需要生成时记录每任务计划天数）
- [ ] 打卡日期选择器（补录历史；后端窗口/下界校验已就绪）
- [ ] 列表分页（报告/方案/指南；报告数 >500 前）
- [ ] Playwright E2E 冒烟（jsdom 测不到路由/Element Plus/PDF.js 交互——历史上漏过 2 个阻断）

## 3. P3 数据 / 文档 / 交付

- [ ] **存量同人客户合并脚本**：历史数据里同一人被拆成多个 customer（当前合并只对之后的抽取生效）
- [ ] 旧失败报告清理/批量重跑（11-21 那批 `EXTRACTION_FAILED`/`PARSE_FAILED`）
- [ ] `output/知衡-产品功能图与流程图.docx` 过期（仍写「扫描件 P1」「59 个测试」）——重生成
- [ ] `docs/PRODUCT_MAP.md` 能力/测试数同步到 167/79；HANDOVER 测试数同步
- [ ] 无 git remote → PR 需要远程地址；分支/提交已按 feature 拆分好
- [ ] 演示脚本 + 面试高频追问（3 分钟演示路径、10 个问题）——还没写

## 4. 质量基建

- [ ] CI（GitHub Actions / 等价）：pytest + vitest + build + npm audit（npmmirror 不支持 advisories，需换 registry 或 OSV 脚本）
- [ ] ruff/flake8 + 前端 eslint（目前没有静态检查门禁）
- [ ] 覆盖率报告（目前只有测试数，无 coverage 数字）
- [ ] 并发打卡测试（SQLite 线程不稳定，换 PG 后补）

## 5. 已知遗留风险（代码/产品都有记录）

| 类别 | 项 | 出处 |
| --- | --- | --- |
| 安全债 | 存量接口按 id 取对象无 org 过滤 | `2026-11-22-ocr-code-review.md` / `2026-11-24-checkin-review-security.md` H4 |
| 安全债 | 原件/打卡/复评无限流；复评读取无审计 | 同上 H1–H2 |
| 数据 | 同人客户历史未合并；合成 PDF 无生日时按姓名合并（演示便利） | 打卡安全报告 H3/H5 |
| 前端 | 无 E2E；PDF.js worker 1.27MB；分页缺失 | vue-spa / original-pdf-review 审查报告 |
| 运维 | 原件整块读内存（≤20MB）；无备份策略；`downgrade 0001` 会删打卡数据 | HANDOVER / 安全报告 |

## 6. 新会话启动指引

1. 先读：`docs/TODO.md`（本文件）→ `.devflow/state.json` → `docs/HANDOVER.md`
2. 当前基线：`git log -1`（应为 `f8c3ed2` 或其后），tag 最新 `v0.5.0-checkin`
3. 验证环境：
   - `python`：`C:\Users\86159\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe`
   - `PYTHONPATH`：`C:\Users\86159\Documents\deepseek-harness\default-workspace\.pylibs`
   - 前端：`cd web && npm test && npm run build`（Node/npm 已装在 D 盘；无 pnpm）
4. 建议第一步：对在途 feature 跑 `/dev` 续作（`stage=tdd`、T1–T4 done）→ `/code-review` → `/security-scan` → tag `v0.6.0-storage`
5. 推荐下一批：多租户权限矩阵（含存量 org 过滤）或 Celery，二选一；不要并行做两件跨模块的事
