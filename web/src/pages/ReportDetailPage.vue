<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { ApiError } from '@/api/client'
import { intakeApi, planApi } from '@/api/endpoints'
import type { MetricRow, ReportDetail } from '@/api/types'
import PdfViewer from '@/components/PdfViewer.vue'
import { useSessionStore } from '@/stores/session'
import { can } from '@/utils/permissions'
import {
  GENDER_OPTIONS,
  JUDGMENT_TEXT,
  errorHint,
  formatDate,
  formatDateTime,
  reportStatusText,
  revisionStatusText,
} from '@/utils/format'

const route = useRoute()
const router = useRouter()
const reportId = String(route.params.id ?? '')
const session = useSessionStore()
const canReview = computed(() => can(session.role, 'report.gate1'))
const canGenerate = computed(() => can(session.role, 'report.generate'))
const canReparse = computed(() => can(session.role, 'report.reparse'))
const isReviewer = computed(() => session.role === 'reviewer')

const detail = ref<ReportDetail | null>(null)
const loading = ref(false)
const loadError = ref('')
const pollError = ref('')
const actionError = ref('')
const busy = ref('')
const mustRefresh = ref(false)

const basic = reactive({
  name: '',
  gender: 'unknown',
  birth_date: '',
  report_date: '',
})

/** 门禁 2：每行一个草稿值（字符串，避免输入框被 v-model 转成 number 后光标跳动）。 */
const drafts = reactive<Record<string, string>>({})

const revision = computed(() => detail.value?.current_revision ?? null)
const metrics = computed<MetricRow[]>(() => revision.value?.metrics ?? [])
const job = computed(() => detail.value?.job ?? null)
const JOB_ACTIVE = new Set(['queued', 'running'])
const jobActive = computed(() => !!job.value && JOB_ACTIVE.has(job.value.status))
const jobStatusLabel = computed(() => {
  switch (job.value?.status) {
    case 'queued': return '解析排队中'
    case 'running': return '解析执行中'
    case 'succeeded': return '解析完成'
    case 'failed': return '解析失败'
    default: return job.value?.status ?? ''
  }
})
let pollTimer: number | undefined
let disposed = false
function stopPolling() {
  if (pollTimer !== undefined) {
    window.clearTimeout(pollTimer)
    pollTimer = undefined
  }
}
function schedulePoll() {
  stopPolling()
  if (disposed || !jobActive.value || loadError.value) return
  pollTimer = window.setTimeout(() => {
    pollTimer = undefined
    void load(true)
  }, 2000)
}
const isFailed = computed(() => detail.value?.report.status === 'failed')
// 已抽取但还没被人工确认（draft）的旧报告：允许按当前规则重跑（旧规则可能少抽基础信息）
const canReparseDraft = computed(
  () => detail.value?.report.status === 'extracted' && revision.value?.status === 'draft',
)
const duplicateNotice = computed(() => route.query.duplicate === '1')
const originalUrl = computed(() => `/api/v1/intake/reports/${reportId}/original`)
const viewerVisible = ref(false)
const viewerRef = ref<InstanceType<typeof PdfViewer> | null>(null)
const viewerPanel = ref<HTMLElement | null>(null)

async function openOriginal(pageNo = 1, quote?: string) {
  viewerVisible.value = true
  await nextTick()
  // 窄屏是单栏布局，PDF 在指标表上方；从表格里点「第 N 页」时要把原件区滚回视口
  if (window.matchMedia?.('(max-width: 1180px)')?.matches) {
    viewerPanel.value?.scrollIntoView?.({ behavior: 'smooth', block: 'start' })
  }
  await viewerRef.value?.goToPage(pageNo, quote)
}
const isEffective = computed(
  () => detail.value?.report.status === 'effective' || revision.value?.status === 'effective',
)

const pendingCount = computed(() => metrics.value.filter((row) => row.review_status === 'pending').length)
const gate1Done = computed(() => !!revision.value && revision.value.status !== 'draft')
const gate3Enabled = computed(
  () => !isEffective.value && pendingCount.value === 0 && revision.value?.status === 'confirmed',
)

const ocrPages = computed(() => {
  const stage = job.value?.stages.find((item) => item.name === 'ocr')
  return Number(stage?.checkpoint?.ocr_pages ?? 0)
})

function sync(data: ReportDetail, preserveDrafts = false) {
  const previousRevisionId = detail.value?.current_revision?.id
  detail.value = data
  const rev = data.current_revision
  if (!rev) return
  if (preserveDrafts && previousRevisionId === rev.id) return
  basic.name = rev.basic.name ?? ''
  basic.gender = rev.basic.gender || 'unknown'
  basic.birth_date = rev.basic.birth_date ?? ''
  basic.report_date = rev.basic.report_date ?? ''
  for (const row of rev.metrics) {
    drafts[row.metric_code] = String(row.value_num ?? '')
  }
}

async function load(silent = false) {
  if (disposed) return
  if (!silent) {
    loading.value = true
    loadError.value = ''
    mustRefresh.value = false
  }
  pollError.value = ''
  try {
    sync(await intakeApi.getReport(reportId), silent)
  } catch (exc) {
    if (silent) {
      // 自动刷新失败不替换整页，保留旧详情并继续下一次轮询
      pollError.value = '自动刷新失败，正在重试…'
    } else {
      loadError.value = exc instanceof Error ? exc.message : String(exc)
    }
  } finally {
    if (!silent) loading.value = false
    if (!disposed) schedulePoll()
  }
}

onMounted(() => {
  void load()
})

onBeforeUnmount(() => {
  disposed = true
  stopPolling()
})

function fail(exc: unknown, prefix = '') {
  if (exc instanceof ApiError && exc.status === 409) {
    mustRefresh.value = true
    actionError.value = `${prefix}${exc.message || '数据已被他人修改'}，请刷新后重试`
    return
  }
  actionError.value = `${prefix}${exc instanceof Error ? exc.message : String(exc)}`
}

async function confirmBasic() {
  actionError.value = ''
  busy.value = 'basic'
  try {
    sync(await intakeApi.confirmBasic(reportId, {
      name: basic.name,
      gender: basic.gender,
      birth_date: basic.birth_date || undefined,
      report_date: basic.report_date || undefined,
    }))
  } catch (exc) {
    fail(exc, '确认基础信息失败：')
  } finally {
    busy.value = ''
  }
}

function isChanged(row: MetricRow) {
  return drafts[row.metric_code] !== String(row.value_num ?? '')
}

async function saveMetrics() {
  actionError.value = ''
  // 空值/非数字不能静默按 0 提交：那等于把一项指标改成 0，下游判定和方案都会跟着错
  const invalid = metrics.value.find((row) => {
    if (!isChanged(row)) return false
    const raw = String(drafts[row.metric_code] ?? '').trim()
    return raw === '' || Number.isNaN(Number(raw))
  })
  if (invalid) {
    actionError.value = `指标「${invalid.name_cn || invalid.metric_code}」的采纳值不能为空或非数字`
    return
  }
  busy.value = 'metrics'
  const items = metrics.value.map((row) => {
    if (isChanged(row)) {
      return {
        metric_code: row.metric_code,
        action: 'corrected',
        // 后端 MetricReviewItem 的字段名是 value_num（不是 corrected_value）
        value_num: Number(drafts[row.metric_code]),
        row_version: row.row_version,
      }
    }
    return { metric_code: row.metric_code, action: 'adopted', row_version: row.row_version }
  })
  try {
    sync(await intakeApi.reviewMetrics(reportId, items))
  } catch (exc) {
    fail(exc, '保存核对结果失败：')
  } finally {
    busy.value = ''
  }
}

async function confirmEffective() {
  actionError.value = ''
  busy.value = 'effective'
  try {
    sync(await intakeApi.confirmEffective(reportId))
  } catch (exc) {
    fail(exc, '确认生效失败：')
  } finally {
    busy.value = ''
  }
}

async function reparse() {
  actionError.value = ''
  busy.value = 'reparse'
  try {
    await intakeApi.reparse(reportId)
    await load()
  } catch (exc) {
    fail(exc, '重新解析失败：')
  } finally {
    busy.value = ''
  }
}

async function generatePlan() {
  if (!revision.value) return
  actionError.value = ''
  busy.value = 'plan'
  try {
    const plan = await planApi.generate(revision.value.id)
    await router.push(`/plans/${plan.id}`)
  } catch (exc) {
    fail(exc, '生成方案失败：')
  } finally {
    busy.value = ''
  }
}
</script>

<template>
  <div class="report-detail">
    <div v-if="loading" class="panel muted">正在加载报告详情…</div>
    <div v-else-if="loadError" class="alert danger">加载失败：{{ loadError }}</div>

    <template v-else-if="detail">
      <div v-if="pollError" class="alert info">{{ pollError }}</div>
      <div class="review-layout">
        <aside ref="viewerPanel" class="review-pane">
          <div class="panel review-pane-card">
            <div class="panel-title">原件</div>
            <button v-if="!viewerVisible" class="btn primary" @click="openOriginal(1)">查看原件</button>
            <PdfViewer v-else ref="viewerRef" :file-url="originalUrl" />
            <div v-if="!viewerVisible" class="muted small" style="margin-top: 8px">
              点「查看原件」在本页加载 PDF；核对指标时点「第 N 页」会跳到对应页并尝试高亮原文。
            </div>
          </div>
        </aside>
        <div class="review-body">
      <div class="page-head">
        <div>
          <h1>{{ detail.report.customer_name || '未命名客户' }}</h1>
          <p class="muted">
            报告 <code>{{ detail.report.id }}</code> · {{ formatDate(detail.report.report_date) }} ·
            {{ detail.report.page_count ?? 0 }} 页 · 上传于 {{ formatDateTime(detail.report.created_at || detail.report.received_at) }}
          </p>
        </div>
        <div class="page-head-actions">
          <span class="tag" :class="`tag-${detail.report.status}`">{{ reportStatusText(detail.report.status) }}</span>
          <a class="btn" href="/reports">返回列表</a>
        </div>
      </div>

      <div v-if="duplicateNotice" class="alert info" data-role="duplicate-banner">
        <strong>这份文件此前已上传过（内容完全相同）</strong>
        <div class="small">
          幂等命中后打开的是当时那份报告（旧的解析规则可能少抽基础信息）。
          若升级过抽取规则，可点「按当前规则重新解析」重跑；在「确认基础信息」之前重跑不会影响已核对内容。
        </div>
      </div>

      <div v-if="isReviewer" class="alert info">
        <strong>审核角色只读</strong>
        <div class="small">报告核对、重新解析与生成方案需咨询师操作；你仍可查看原件、指标与引用。</div>
      </div>

      <div v-if="actionError" class="alert danger">
        {{ actionError }}
        <button v-if="mustRefresh" class="btn ghost" @click="load()">刷新</button>
      </div>

      <div v-if="job" class="panel stage-panel">
        <div class="panel-title">解析流水线</div>
        <div class="stage-chips">
          <span
            v-for="stage in job.stages"
            :key="stage.name"
            class="stage-chip"
            :class="`stage-${stage.status}`"
          >
            {{ stage.name }}
            <small>{{ stage.status }}</small>
          </span>
        </div>
        <div class="muted small">
          job <code>{{ job.id }}</code> · <span class="tag" :class="`tag-${job.status}`">{{ jobStatusLabel }}</span>
          <span v-if="job.error_code"> · 错误码 <code>{{ job.error_code }}</code></span>
        </div>
      </div>

      <div v-if="ocrPages" class="alert info">
        <strong>本报告包含 OCR 识别内容</strong>
        <span class="tag tag-extracted" style="margin-left: 8px">OCR 识别 {{ ocrPages }} 页</span>
        <div class="small muted">OCR 文字可能错行/误识，核对指标时请以原件为准；每项指标都带原文引文。</div>
      </div>

      <div v-if="isFailed" class="alert danger">
        <strong>解析失败：{{ detail.report.error_code }}</strong>
        <div class="small">{{ errorHint(detail.report.error_code) }}</div>
        <button v-if="canReparse" class="btn ghost" :disabled="busy === 'reparse' || jobActive" @click="reparse">
          {{ busy === 'reparse' ? '重新解析中…' : '重新解析' }}
        </button>
        <span v-else class="muted small">重新解析需咨询师操作</span>
      </div>

      <div v-else-if="canReparseDraft" class="alert info">
        <div>
          <strong>可以用当前解析规则重跑这份报告</strong>
          <div class="small muted">
            适用于「旧版本抽取、基础信息没填全」的已抽取草稿；重跑会重新解析 PDF 并生成新的底稿。
          </div>
        </div>
        <button v-if="canReparse" class="btn" :disabled="busy === 'reparse' || jobActive" @click="reparse">
          {{ busy === 'reparse' ? '重新解析中…' : '按当前规则重新解析' }}
        </button>
        <span v-else class="muted small">重新解析需咨询师操作</span>
      </div>

      <template v-if="revision">
        <div class="panel">
          <div class="panel-title">
            门禁 1 · 核对基础信息
            <button class="btn ghost" style="margin-left: 8px" @click="openOriginal(1)">查看原件（第 1 页）</button>
          </div>
          <p class="muted small">
            姓名/性别/出生日期/年龄是档案主键，错一处会污染全链；OCR/抽取可能错，必须人工确认。
          </p>
          <div class="form-grid">
            <label>姓名<input v-model="basic.name" type="text" /></label>
            <label>
              生理性别
              <select v-model="basic.gender">
                <option v-for="item in GENDER_OPTIONS" :key="item.value" :value="item.value">{{ item.label }}</option>
              </select>
            </label>
            <label>出生日期<input v-model="basic.birth_date" type="date" /></label>
            <label>体检日期<input v-model="basic.report_date" type="date" /></label>
          </div>
          <div class="gate-actions">
            <button v-if="canReview" class="btn primary" :disabled="!!busy || gate1Done || jobActive || isFailed" @click="confirmBasic">
              {{ gate1Done ? '基础信息已确认' : '确认基础信息' }}
            </button>
            <span v-else class="muted small">审核角色只读，确认基础信息需咨询师操作</span>
            <span class="muted small">当前修订：{{ revisionStatusText(revision.status) }}</span>
          </div>
        </div>

        <div class="panel">
          <div class="panel-title">
            门禁 2 · 指标逐项核查
            <span class="small muted" style="margin-left: 8px">待审 {{ pendingCount }} 项</span>
          </div>
          <div class="metric-scroll">
            <table class="data-table metric-table">
              <thead>
                <tr>
                  <th>指标</th>
                  <th>原值</th>
                  <th>采纳值</th>
                  <th>单位</th>
                  <th>参考区间</th>
                  <th>判定</th>
                  <th>审核状态</th>
                  <th>置信度</th>
                  <th>原文引文</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="row in metrics" :key="row.metric_code">
                  <td>
                    <div>{{ row.name_cn || row.metric_code }}</div>
                    <div class="muted small">{{ row.metric_code }}</div>
                  </td>
                  <td>{{ row.value_num ?? '—' }}</td>
                  <td>
                    <input
                      v-model="drafts[row.metric_code]"
                      data-role="metric-value"
                      type="text"
                      :class="{ changed: isChanged(row) }"
                    />
                  </td>
                  <td>{{ row.unit || '—' }}</td>
                  <td>{{ row.ref_low ?? '—' }} ~ {{ row.ref_high ?? '—' }}</td>
                  <td><span class="tag" :class="`judge-${row.judgment}`">{{ JUDGMENT_TEXT[row.judgment] ?? row.judgment }}</span></td>
                  <td>{{ row.review_status }}</td>
                  <td>{{ Math.round((row.confidence ?? 0) * 100) }}%</td>
                  <td class="quote">
                    {{ row.source_quote || '—' }}
                    <button
                      v-if="row.page_no"
                      class="btn link"
                      data-role="locate-original"
                      @click="openOriginal(row.page_no, row.source_quote || undefined)"
                    >
                      第 {{ row.page_no }} 页
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="gate-actions">
            <button v-if="canReview" class="btn primary" :disabled="!!busy || jobActive || isFailed || revision?.status !== 'confirmed'" @click="saveMetrics">
              {{ busy === 'metrics' ? '保存中…' : '保存核对结果' }}
            </button>
            <span v-else class="muted small">审核角色只读，指标纠偏需咨询师操作</span>
            <span class="muted small">改过的值按「纠偏」提交，未改的按「采纳」提交；提交带 row_version 防并发覆盖。</span>
          </div>
        </div>

        <div class="panel">
          <div class="panel-title">门禁 3 · 确认生效</div>
          <p class="muted small">
            全部指标核对完（待审 0）才能生效；生效会切 effective 指针并冻结快照，之后只能新建修订。
          </p>
          <div class="gate-actions">
            <button v-if="canReview" class="btn primary" :disabled="!gate3Enabled || !!busy || jobActive || isFailed" @click="confirmEffective">
              {{ isEffective ? '本修订已生效' : '确认生效' }}
            </button>
            <button v-if="isEffective && canGenerate" class="btn" :disabled="busy === 'plan'" @click="generatePlan">
              {{ busy === 'plan' ? '生成中…' : '生成干预方案' }}
            </button>
            <span v-if="!canReview" class="muted small">审核角色只读，确认生效与生成方案需咨询师操作</span>
            <span v-if="pendingCount > 0" class="muted small">还有 {{ pendingCount }} 项待审</span>
          </div>
        </div>
      </template>
        </div>
      </div>
    </template>
  </div>
</template>
