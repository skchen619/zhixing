<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { dashboardApi } from '@/api/endpoints'
import type { DashboardOverview } from '@/api/types'
import {
  formatCny,
  formatDate,
  formatPercent,
  reportStatusText,
} from '@/utils/format'

const data = ref<DashboardOverview | null>(null)
const loading = ref(false)
const error = ref('')

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await dashboardApi.overview()
  } catch (exc) {
    data.value = null
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    loading.value = false
  }
}

onMounted(load)

const reports = computed(() => data.value?.reports ?? { total: 0, pending: 0, effective: 0, failed: 0 })
const plans = computed(() => data.value?.plans ?? { total: 0, draft: 0, approved: 0 })
const citation = computed(() => data.value?.citation ?? { verified: 0, total: 0, ratio: 0 })
const cost = computed(() => data.value?.cost ?? { cny_7d: 0, calls_7d: 0 })
const recentReports = computed(() => data.value?.recent_reports ?? [])
</script>

<template>
  <div class="dash">
    <div v-if="loading && !data" class="dash-loading">正在加载工作台数据…</div>

    <div v-else-if="error" class="dash-error">
      <div>
        <strong>加载失败</strong>
        <p class="muted">{{ error }}</p>
      </div>
      <button class="btn" @click="load">重试</button>
    </div>

    <template v-else>
      <div class="dash-cards">
        <div class="dash-card">
          <div class="dash-card-label">报告总数</div>
          <div class="dash-card-value">{{ reports.total }}</div>
          <div class="dash-card-foot">
            待处理报告 {{ reports.pending }} · 已生效 {{ reports.effective }} · 失败 {{ reports.failed }}
          </div>
        </div>
        <div class="dash-card">
          <div class="dash-card-label">待签发方案</div>
          <div class="dash-card-value">{{ plans.draft }}</div>
          <div class="dash-card-foot">方案总数 {{ plans.total }} · 已签发 {{ plans.approved }}</div>
        </div>
        <div class="dash-card">
          <div class="dash-card-label">引用可溯源率</div>
          <div class="dash-card-value">{{ formatPercent(citation.ratio) }}</div>
          <div class="dash-card-foot">已核验 {{ citation.verified }} / 共 {{ citation.total }} 条建议</div>
        </div>
        <div class="dash-card">
          <div class="dash-card-label">近 7 天模型成本</div>
          <div class="dash-card-value">{{ formatCny(cost.cny_7d) }}</div>
          <div class="dash-card-foot">{{ cost.calls_7d }} 次模型/OCR 调用</div>
        </div>
      </div>

      <div class="dash-panel">
        <div class="dash-panel-head">
          <h2>最近报告</h2>
          <button class="btn ghost" @click="load">刷新</button>
        </div>

        <div v-if="!recentReports.length" class="dash-empty">
          还没有上传过报告。去 <a href="/reports">体检报告</a> 上传第一份 PDF。
        </div>

        <table v-else class="dash-table">
          <thead>
            <tr>
              <th>客户</th>
              <th>体检日期</th>
              <th>状态</th>
              <th>指标</th>
              <th>待审</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in recentReports" :key="row.id">
              <td>
                <a :href="`/reports/${row.id}`">{{ row.customer_name }}</a>
              </td>
              <td>{{ formatDate(row.report_date) }}</td>
              <td>
                <span class="tag" :class="`tag-${row.status}`">{{ reportStatusText(row.status) }}</span>
              </td>
              <td>{{ row.metric_count }} 项</td>
              <td>{{ row.pending_review }} 项</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
</template>
