<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { planApi, reviewApi } from '@/api/endpoints'
import type { ReviewDiff, ReviewDiffItem, ReviewTrendKind } from '@/api/types'
import { formatDate, JUDGMENT_TEXT } from '@/utils/format'

const route = useRoute()
const router = useRouter()
const customerId = String(route.params.id ?? '')

const diff = ref<ReviewDiff | null>(null)
const loading = ref(false)
const error = ref('')
const generating = ref(false)
const generateError = ref('')

function judgmentText(value: string | null | undefined): string {
  if (!value) return '—'
  return JUDGMENT_TEXT[value] ?? value
}

function deltaClass(item: ReviewDiffItem): string {
  if (item.trend === 'improved') return 'delta-down'
  if (item.trend === 'worsened') return 'delta-up'
  return 'muted'
}

const TREND_TEXT: Record<ReviewTrendKind, string> = {
  improved: '改善',
  worsened: '恶化',
  flat: '持平',
  new: '新增',
  missing: '缺失',
  unknown: '无法判断',
}

const ARROW: Record<ReviewTrendKind, string> = {
  improved: '↓',
  worsened: '↑',
  flat: '→',
  new: '+',
  missing: '−',
  unknown: '?',
}

const showTable = computed(() => diff.value?.available && (diff.value.items.length ?? 0) > 0)

onMounted(load)

async function load() {
  loading.value = true
  error.value = ''
  try {
    diff.value = await reviewApi.diff(customerId)
  } catch (exc) {
    diff.value = null
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    loading.value = false
  }
}

function fmt(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—'
  return Number.isInteger(value) ? String(value) : value.toFixed(2)
}

function trendClass(item: ReviewDiffItem): string {
  return `trend-${item.trend}`
}

async function generatePlan() {
  const latest = diff.value?.latest
  if (!latest) return
  generating.value = true
  generateError.value = ''
  try {
    const plan = await planApi.generate(latest.revision_id)
    await router.push(`/plans/${plan.id}`)
  } catch (exc) {
    // 生成失败只提示，不能把整页复评数据替换成「加载失败」
    generateError.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    generating.value = false
  }
}
</script>

<template>
  <div class="review-page">
    <div class="page-head">
      <div>
        <h1>复评对比</h1>
        <p class="muted">
          对比同一客户「上一次 vs 最新一次」已生效体检；趋势按「数值到参考区间的距离」判定，无参考区间标“无法判断”。
        </p>
      </div>
      <a class="btn" href="/plans">返回方案列表</a>
    </div>

    <div v-if="loading" class="panel muted">正在加载复评数据…</div>
    <div v-else-if="error" class="alert danger">加载失败：{{ error }}</div>

    <template v-else-if="diff">
      <div v-if="!diff.available" class="panel empty-panel">
        <strong>还不能复评</strong>
        <div class="muted">{{ diff.reason }}</div>
        <div class="muted small" style="margin-top: 8px">
          先为该客户上传一份新体检报告，并在报告核对页走完三道门禁使其“生效”，再回来查看变化。
        </div>
      </div>

      <template v-else>
        <div class="panel">
          <div class="panel-title">
            对比区间
            <span class="muted small" style="margin-left: 8px">
              {{ formatDate(diff.base?.report_date ?? null) }} → {{ formatDate(diff.latest?.report_date ?? null) }}
              · 规则 {{ diff.rule === 'distance_to_ref_range' ? '到参考区间距离' : diff.rule }}
            </span>
          </div>
          <div v-if="generateError" class="alert danger">{{ generateError }}</div>
          <div class="gate-actions">
            <button class="btn primary" :disabled="generating" @click="generatePlan">
              {{ generating ? '生成中…' : '用最新报告生成新方案' }}
            </button>
            <span class="muted small">会用最新一次生效修订重新走检索/引用校验，生成新版本方案。</span>
          </div>
        </div>

        <div v-if="!showTable" class="panel muted">两次报告没有可对比的指标。</div>

        <table v-else class="data-table review-table">
          <thead>
            <tr>
              <th>指标</th>
              <th>上次</th>
              <th>本次</th>
              <th>变化</th>
              <th>判定变化</th>
              <th>趋势</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in diff.items" :key="item.metric_code">
              <td>
                {{ item.name_cn || item.metric_code }}
                <span v-if="item.unit" class="muted small">（{{ item.unit }}）</span>
              </td>
              <td>{{ fmt(item.before) }}</td>
              <td class="strong">{{ fmt(item.after) }}</td>
              <td :class="deltaClass(item)">
                {{ item.delta != null ? (item.delta > 0 ? `+${fmt(item.delta)}` : fmt(item.delta)) : '—' }}
              </td>
              <td class="muted small">
                {{ judgmentText(item.before_judgment) }} → {{ judgmentText(item.after_judgment) }}
              </td>
              <td>
                <span class="tag" :class="trendClass(item)">
                  {{ ARROW[item.trend] }} {{ TREND_TEXT[item.trend] }}
                </span>
              </td>
              <td class="muted small">{{ item.reason }}</td>
            </tr>
          </tbody>
        </table>
      </template>
    </template>
  </div>
</template>
