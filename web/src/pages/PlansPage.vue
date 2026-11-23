<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { planApi } from '@/api/endpoints'
import type { PlanListItem } from '@/api/types'
import { formatDateTime, planStatusText } from '@/utils/format'

const router = useRouter()
const rows = ref<PlanListItem[]>([])
const loading = ref(false)
const error = ref('')

const empty = computed(() => !loading.value && !rows.value.length)

async function load() {
  loading.value = true
  error.value = ''
  try {
    rows.value = (await planApi.list()).items
  } catch (exc) {
    rows.value = []
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    loading.value = false
  }
}

function openPlan(row: PlanListItem) {
  void router.push(`/plans/${row.id}`)
}

onMounted(load)
</script>

<template>
  <div class="plans-page">
    <div class="page-head">
      <div>
        <h1>干预方案</h1>
        <p class="muted">每条建议都挂指南引用；没有依据的方案会被拒答，草稿经人工签发才生效。</p>
      </div>
      <button class="btn ghost" @click="load">刷新</button>
    </div>

    <div v-if="error" class="alert danger">加载失败：{{ error }}</div>
    <div v-if="loading" class="panel muted">正在加载方案列表…</div>
    <div v-else-if="empty" class="panel empty-panel">
      还没有方案。去报告核对页完成三道门禁后点「生成干预方案」。
    </div>

    <table v-else class="data-table">
      <thead>
        <tr>
          <th>客户</th>
          <th>状态</th>
          <th title="分子：已核验建议数；分母：建议总数">建议（已核验/总数）</th>
          <th>签发人</th>
          <th>创建时间</th>
          <th>摘要</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row.id">
          <td>
            <a :href="`/plans/${row.id}`">{{ row.customer_name || '未命名客户' }}</a>
          </td>
          <td>
            <span class="tag" :class="`tag-${row.status}`">{{ planStatusText(row.status) }}</span>
            <span v-if="row.refused" class="tag tag-failed" style="margin-left: 6px">拒答</span>
          </td>
          <td>{{ row.verified_claim_count }}/{{ row.claim_count }}</td>
          <td class="muted">{{ row.approved_by || '—' }}</td>
          <td class="muted">{{ formatDateTime(row.created_at) }}</td>
          <td class="muted">{{ row.summary || row.refusal_reason || '—' }}</td>
          <td>
            <button class="btn primary" @click="openPlan(row)">查看方案</button>
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
