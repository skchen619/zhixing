<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { intakeApi } from '@/api/endpoints'
import type { ReportListItem } from '@/api/types'
import { useSessionStore } from '@/stores/session'
import { errorHint, formatDate, formatDateTime, reportStatusText } from '@/utils/format'
import { can } from '@/utils/permissions'

const router = useRouter()
const session = useSessionStore()
const canUpload = computed(() => can(session.role, 'report.upload'))
const canDelete = computed(() => can(session.role, 'report.delete'))
const deletingId = ref('')
const deleteError = ref('')
const canReparse = computed(() => can(session.role, 'report.reparse'))

const MAX_UPLOAD_MB = 20
const STATUS_FILTERS: { value: string; label: string }[] = [
  { value: '', label: '全部' },
  { value: 'extracted', label: '待核对' },
  { value: 'effective', label: '已生效' },
  { value: 'failed', label: '解析失败' },
]

const rows = ref<ReportListItem[]>([])
const loading = ref(false)
const loadError = ref('')
const statusFilter = ref('')
const uploading = ref(false)
const uploadError = ref('')
const duplicateHint = ref('')
const reparsingId = ref('')
const fileInput = ref<HTMLInputElement | null>(null)

const empty = computed(() => !loading.value && !rows.value.length)

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const response = await intakeApi.listReports({ status: statusFilter.value || undefined })
    rows.value = response.items
  } catch (exc) {
    rows.value = []
    loadError.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    loading.value = false
  }
}

onMounted(load)

async function selectStatus(value: string) {
  if (statusFilter.value === value) return
  statusFilter.value = value
  await load()
}

function pickFile() {
  uploadError.value = ''
  duplicateHint.value = ''
  fileInput.value?.click()
}

async function onFileChange(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''  // 允许同一文件再次选择（否则 change 不触发）
  if (!file) return
  if (file.size > MAX_UPLOAD_MB * 1024 * 1024) {
    uploadError.value = `文件超过 ${MAX_UPLOAD_MB}MB 上限，请压缩或拆分后上传`
    return
  }
  if (!file.name.toLowerCase().endsWith('.pdf')) {
    uploadError.value = '只支持 PDF 文件'
    return
  }
  await upload(file)
}

async function upload(file: File) {
  uploading.value = true
  try {
    const result = await intakeApi.uploadReport(file)
    if (result.created) {
      await router.push(`/reports/${result.report_id}`)
      return
    }
    // 同一份文件（sha256 相同）重复上传是幂等命中：直接打开旧报告，避免用户以为没传上去
    duplicateHint.value = '该文件已存在（内容完全相同），已为你打开已有报告'
    await router.push(`/reports/${result.report_id}?duplicate=1`)
  } catch (exc) {
    uploadError.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    uploading.value = false
  }
}

function openReport(row: ReportListItem) {
  void router.push(`/reports/${row.id}`)
}

async function reparse(row: ReportListItem) {
  reparsingId.value = row.id
  uploadError.value = ''
  try {
    await intakeApi.reparse(row.id)
    await load()
  } catch (exc) {
    uploadError.value = `重新解析失败：${exc instanceof Error ? exc.message : String(exc)}`
  } finally {
    reparsingId.value = ''
  }
}

function canDeleteReport(row: ReportListItem): boolean {
  // 已生效报告不能物理删除；未生效（含已确认基础信息但未生效）允许删除，后端会再拦一次
  return canDelete.value && ['failed', 'uploaded', 'extracted', 'reviewing'].includes(row.status)
}

async function deleteReport(row: ReportListItem) {
  const name = row.customer_name || '未命名客户'
  if (!window.confirm(`确定删除「${name}」这份报告？报告、修订、解析任务和原件文件都会被删除，且不可恢复。`)) {
    return
  }
  deletingId.value = row.id
  deleteError.value = ''
  try {
    await intakeApi.deleteReport(row.id)
    await load()
  } catch (exc) {
    deleteError.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    deletingId.value = ''
  }
}
</script>

<template>
  <div class="reports">
    <div class="page-head">
      <div>
        <h1>体检报告</h1>
        <p class="muted">上传 → 自动解析（含扫描件 OCR）→ 人工核对 → 生效</p>
      </div>
      <div class="page-head-actions">
        <input ref="fileInput" type="file" accept="application/pdf,.pdf" class="hidden-input" @change="onFileChange" />
        <button v-if="canUpload" class="btn primary" :disabled="uploading" @click="pickFile">
          {{ uploading ? '上传解析中…' : '上传 PDF' }}
        </button>
        <span v-else class="muted small">审核身份只读：上传与重新解析需咨询师操作</span>
      </div>
    </div>

    <div v-if="uploadError" class="alert danger">{{ uploadError }}</div>
    <div v-if="deleteError" class="alert danger">删除失败：{{ deleteError }}</div>
    <div v-if="duplicateHint" class="alert info">{{ duplicateHint }}</div>

    <div class="filter-bar">
      <button
        v-for="item in STATUS_FILTERS"
        :key="item.value"
        class="filter-chip"
        :class="{ active: statusFilter === item.value }"
        @click="selectStatus(item.value)"
      >
        {{ item.label }}
      </button>
      <button class="btn ghost" @click="load">刷新</button>
    </div>

    <div v-if="loadError" class="alert danger">
      加载失败：{{ loadError }}
      <button class="btn ghost" @click="load">重试</button>
    </div>

    <div v-if="loading" class="panel muted">正在加载报告列表…</div>

    <div v-else-if="empty" class="panel empty-panel">
      还没有报告。点右上角「上传 PDF」上传第一份体检报告。
    </div>

    <table v-else class="data-table">
      <thead>
        <tr>
          <th>客户</th>
          <th>体检日期</th>
          <th>状态</th>
          <th>指标</th>
          <th>待审</th>
          <th>上传时间</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row.id">
          <td>
            <a :href="`/reports/${row.id}`">{{ row.customer_name || '未命名客户' }}</a>
            <div v-if="row.error_code" class="muted small">
              {{ row.error_code }} · {{ errorHint(row.error_code) }}
            </div>
          </td>
          <td>{{ formatDate(row.report_date) }}</td>
          <td><span class="tag" :class="`tag-${row.status}`">{{ reportStatusText(row.status) }}</span></td>
          <td>{{ row.metric_count }} 项</td>
          <td>{{ row.pending_review }} 项</td>
          <td class="muted">{{ formatDateTime(row.created_at) }}</td>
          <td>
            <button class="btn primary" @click="openReport(row)">查看详情</button>
            <button
              v-if="row.status === 'failed' && canReparse"
              class="btn link"
              :disabled="reparsingId === row.id"
              @click="reparse(row)"
            >
              {{ reparsingId === row.id ? '重新解析中…' : '重新解析' }}
            </button>
            <button
              v-if="canDeleteReport(row)"
              class="btn link danger-link"
              :disabled="deletingId === row.id"
              @click="deleteReport(row)"
            >
              {{ deletingId === row.id ? '删除中…' : '删除' }}
            </button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
