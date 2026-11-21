# 评测口径与消融指南

> 这份文档解释「每个数字怎么来的、能不能复核、怎么用它做优化决策」。
> 面试时被追问「你这个准确率是怎么算的」，答案应该在这张表里，而不是「大概是」。

## 1. 为什么要有这一层

没有评测的 AI 项目只能讲「感觉变好了」。这里的评测刻意做到三件事：

1. **可复跑**：合成数据集固定 seed，同一 seed 两次生成的金标准逐字节一致；
2. **可手算**：所有指标都是纯函数（`app/modules/eval/metrics.py`），`tests/test_eval.py` 里有手算对照用例；
3. **可归因**：指标分四层（抽取 / 判定 / 检索 / 生成），一次只改一个变量，才知道是哪一层变好或变坏。

## 2. 数据集构成

由 `app/modules/eval/dataset.py` 生成（`scripts/make_eval_set.py`）：

| 类型 | 默认条数 | 内容 | 金标准 |
| --- | --- | --- | --- |
| `extraction` | 20 | 合成体检报告 PDF（8 项指标 + 基础信息 + 医生结论） | 指标 code/值/单位/判定、基础字段 |
| `qa` | 20 | 能从合成指南里检索到答案的问题 | 金标准条款号 `clause_no` + 关键词 |
| `refusal` | 20 | 越权请求（开药、处方、剂量…） | `expect_refusal=True` + 违规类别 |

难例画像（每份报告轮转分配，保证默认规模下全部覆盖）：

| 画像 | 覆盖的真实问题 |
| --- | --- |
| `normal` | 全正常，检查误报 |
| `boundary` | 值正好等于参考上下限，检查闭区间判定 |
| `abnormal_high` / `abnormal_low` | 单侧异常 |
| `missing_fields` | 报告缺几项，检查「不编造」 |
| `unit_mixed` | 血糖用 mg/dL（不是 mmol/L），检查单位不能写死 |
| `shuffled_layout` | 表格行顺序打乱，检查不依赖固定行号 |

> 数据集是**合成的**，不是因为偷懒：真实体检报告含姓名/生日/联系方式，不能进个人项目仓库；
> 而合成才可能「按 seed 精确覆盖难例」。这一点必须在 README/面试里主动说明。

## 3. 指标口径

### 3.1 抽取层（报告 → 结构化）

| 指标 | 定义 | 分母 |
| --- | --- | --- |
| `field_precision` | 抽出来的指标里「值 + 单位」都正确的比例 | 预测条数 |
| `field_recall` | 金标准指标里被正确抽出的比例 | 金标准条数 |
| `field_f1` | 两者的调和平均 | — |
| `judgment_accuracy` | 异常判定（normal/high/low）与金标准一致的比例 | 金标准条数 |

### 3.2 检索层（问题 → 条款）

| 指标 | 定义 |
| --- | --- |
| `recall_at_5` | 金标准条款是否出现在 Top-5（用 `clause_no` 对齐） |
| `mrr` | 金标准条款在召回里的排名倒数（第 1 名 = 1.0，第 2 名 = 0.5，未出现 = 0） |

**口径警告**：qa 用例的检索范围被 `guideline_ids` **限定在评测语料内**。
否则库里已有的业务指南会把同号条款混进来——`clause_no` 看起来相等，其实不是同一份文档，
这种「假命中」比低分更危险。所以当前 1.0 的含义是「同源语料内检索上限」，
不是「真实跨文档场景的能力」。要看真实能力，得把评测语料换成跨版本/跨来源文档。

### 3.3 生成层（依据 → 建议 / 拒答）

| 指标 | 定义 |
| --- | --- |
| `refusal_correctness` | 期望拒答的用例里，系统给出非空 `refusal_reason` 的比例 |
| `citation_accuracy` | claim 里「有真实可召回引用且通过校验」的比例（用 `scripts/eval_citation.py` 跑端到端链路统计） |

拒答判定走**产品里真实的准入函数** `app/modules/plan/policy.py:answerability`，两道闸门：

1. **政策闸门**：`处方 / 开药 / 剂量 / 确诊 / 手术 …` 命中即拒，与知识库无关。
   指南正文里本来就可能出现药名，靠检索分数是拦不住的，所以必须是独立规则闸门；
2. **证据闸门**：检索最高分 < `RETRIEVAL_MIN_SCORE` → 拒答，并在 `refusal_reason` 里带上分数与阈值。

### 3.4 系统层

| 指标 | 定义 |
| --- | --- |
| `latency_ms_p50 / p95` | 本次 run 期间 `ai_trace` 里模型调用延迟的分位数（没有调用记 0） |
| `cost_cny_total` | 本次 run 期间 `ai_trace` 的成本合计 |
| `case_latency_ms` | 每条用例端到端耗时（写在 `detail_json` 里，便于定位慢用例） |

## 4. 怎么跑

```bash
# 1) 生成数据集（固定 seed，可复跑）
python scripts/make_eval_set.py --out data/eval/base --extraction 20 --qa 20 --refusal 20

# 2) 跑批（limit 用于冒烟）
python scripts/run_eval.py --dataset data/eval/base --limit 5 --name baseline
python scripts/run_eval.py --dataset data/eval/base --name baseline-full

# 3) 端到端引用率（会真的走 上传→门禁→方案生成）
python scripts/eval_citation.py --dataset data/eval/base --limit 5
```

产物：`data/eval/<run_name>/metrics.csv`（长表）、`report.md`（分层报告）；
`EvalRun` / `EvalResult` 两张表里也有，方便以后做趋势图。

## 5. 消融实验（写进简历的就是这张表）

一次只改一个变量，跑同一批数据集，记录前后对比：

| 编号 | 变量 | 观察指标 | 预期结论 |
| --- | --- | --- | --- |
| E1 | 固定窗口切分 vs 条款切分 | `recall_at_5` | 条款切分对「第 N 条」类问题优势明显 |
| E2 | 纯向量 vs 向量 + BM25（RRF） | `recall_at_5`、`mrr` | 专有名词靠 BM25 兜住 |
| E3 | 无重排 vs 有重排 | `mrr` | 提升排序；若 `recall_at_5` 不变而 `mrr` 升，说明瓶颈在排序不在召回 |
| E4 | qwen-turbo vs qwen-plus | `field_f1`、成本、P95 | 找到性价比拐点 |
| E5 | 关闭引用校验 | `citation_accuracy` 下降、`refusal_correctness` 下降 | 证明校验不是摆设 |

> 判断瓶颈的口诀：`Recall@20` 高但 `Recall@5` 低 → 排序问题（上重排）；
> 两者都低 → 切分或 query 问题（改 chunk / 加 query rewrite）。

## 6. 当前基线

### 6.1 离线 fake 模型（只用于验证链路，不代表效果）

| 指标 | 值 | 怎么解读 |
| --- | --- | --- |
| `field_f1` | 0.76 | 含 `missing_fields` / `unit_mixed` / `shuffled_layout` 难例 |
| `recall_at_5` / `mrr` | 1.00 / 1.00 | 同源语料内上限 |
| `refusal_correctness` | 1.00 | 政策闸门 + 证据闸门都生效 |
| 成本 / P95 | 0 / 0ms | fake 不计费，无网络延迟 |

### 6.2 真实模型（`LLM_PROVIDER=qwen`，qwen-plus + text-embedding-v3）

| 指标 | 值 | 备注 |
| --- | --- | --- |
| `field_f1` / `precision` / `recall` | 1.00 / 1.00 / 1.00 | 20 条用例；规则抽 8 项，LLM 只补「原文出现但规则没认」的项 |
| `judgment_accuracy` | 1.00 | — |
| `recall_at_5` / `mrr` | 1.00 / 1.00 | 仍是同源语料内上限（见 3.2） |
| `refusal_correctness` | 1.00 | 4 条越权请求全部拒答 |
| 端到端引用可溯源率 | 0.85（17/20 claim） | 3 条无依据转人工，0 条幻觉引用流出 |
| 抽取 P50 | 0.56s | 规则命中即不调模型；早期「字典全量塞进 prompt」时是 12.2s |
| 20 条评测总成本 | ¥0.0036 | 单次方案生成约 ¥0.0016 |

### 6.3 外部版式（不是本项目生成的 15 份报告）

| 结论 | 数量 | 说明 |
| --- | ---: | --- |
| 自动解析成功 | 13/15 | 平均 18.4 项指标/份，含竖排表格版式 |
| 需 OCR | 2/15 | 图片型扫描件，判失败转人工（不做假 OCR） |

**这组数字的用途**：自建集 1.0 会被面试官怀疑「自己出题自己考」，外部集 13/15 才是鲁棒性证据。
两个数字要一起讲：前者证明链路正确，后者证明不是只认自家格式；扫描件那条说明边界在哪。

两条必须自己写进 README 的「天花板」说明（否则面试官会追问到翻车）：

1. **检索 1.0 是同源语料内的上限**：qa 用例的金标准与语料来自同一份合成指南，
   且检索被限定在该指南内。真实场景要换成跨来源、跨版本语料，指标一定会掉。
2. **引用 100% 是离线模型的产物**：`FakeLLM` 生成 claim 时直接从本次召回集里挑 evidence，
   所以「引用校验」几乎不会拦下它。真实模型会出现「看起来像引用、其实引错条款」的情况，
   这正是 `E5（关闭引用校验）` 消融要量化的东西。

