<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'

import { planApi } from '@/api/endpoints'
import type { PlanDetail } from '@/api/types'
import { claimStatusText, formatDate, planStatusText } from '@/utils/format'

const route = useRoute()
const planId = String(route.params.id ?? '')

const plan = ref<PlanDetail | null>(null)
const loading = ref(false)
const error = ref('')

const dialog = ref<'' | 'approve' | 'reject'>('')
const note = ref('')
const reason = ref('')
const dialogError = ref('')
const busy = ref(false)

const isRefused = computed(() => !!plan.value?.refusal_reason)
const isDraft = computed(() => plan.value?.status === 'draft')
const canAct = computed(() => isDraft.value && !isRefused.value)

const weeks = computed(() => {
  const groups = new Map<number, PlanDetail['tasks']>()
  for (const task of plan.value?.tasks ?? []) {
    const bucket = groups.get(task.week_no) ?? []
    bucket.push(task)
    groups.set(task.week_no, bucket)
  }
  return [...groups.entries()]
    .sort((a, b) => a[0] - b[0])
    .map(([week, tasks]) => ({ week, tasks }))
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    plan.value = await planApi.get(planId)
  } catch (exc) {
    plan.value = null
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    loading.value = false
  }
}

onMounted(load)

function openDialog(kind: 'approve' | 'reject') {
  dialog.value = kind
  dialogError.value = ''
  if (kind === 'approve') note.value = ''
  else reason.value = ''
}

async function confirmApprove() {
  busy.value = true
  dialogError.value = ''
  try {
    plan.value = await planApi.approve(planId, note.value.trim())
    dialog.value = ''
  } catch (exc) {
    dialogError.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    busy.value = false
  }
}

async function confirmReject() {
  dialogError.value = ''
  if (!reason.value.trim()) {
    dialogError.value = '请填写退回原因（会写入审计，供复盘与追责）'
    return
  }
  busy.value = true
  try {
    plan.value = await planApi.reject(planId, reason.value.trim())
    dialog.value = ''
  } catch (exc) {
    dialogError.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="plan-detail">
    <div v-if="loading" class="panel muted">正在加载方案…</div>
    <div v-else-if="error" class="alert danger">加载失败：{{ error }}</div>

    <template v-else-if="plan">
      <div class="page-head">
        <div>
          <h1>方案 {{ plan.id }}</h1>
          <p class="muted">
            修订 <code>{{ plan.revision_id }}</code> · 开始日期 {{ formatDate(plan.start_date) }} ·
            指南 {{ plan.guideline_ids.length }} 份
          </p>
        </div>
        <div class="page-head-actions">
          <span class="tag" :class="`tag-${plan.status}`">{{ planStatusText(plan.status) }}</span>
          <a class="btn" href="/plans">返回列表</a>
        </div>
      </div>

      <div v-if="isRefused" class="alert danger">
        <strong>系统拒答</strong>
        <div class="small">{{ plan.refusal_reason }}</div>
        <div class="small muted">拒答方案没有指南依据，不能签发；请补充指南或人工改写后再生成。</div>
      </div>

      <div class="panel">
        <div class="panel-title">方案摘要</div>
        <p class="plan-summary">{{ plan.summary || '（无摘要）' }}</p>
      </div>

      <div class="panel">
        <div class="panel-title">
          建议与引用（{{ plan.claims.length }} 条）
          <span class="muted small" style="margin-left: 8px">每条建议都必须挂指南条款，无依据的转人工</span>
        </div>
        <div v-if="!plan.claims.length" class="muted">没有建议（拒答方案不产出建议）。</div>
        <table v-else class="data-table">
          <thead>
            <tr>
              <th>#</th>
              <th>领域</th>
              <th>建议</th>
              <th>引用状态</th>
              <th>证据条数</th>
              <th>最低相似度</th>
              <th>关联指标</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="claim in plan.claims" :key="claim.id" :class="{ 'row-warn': claim.status === 'needs_human' }">
              <td>{{ claim.seq }}</td>
              <td class="muted">{{ claim.domain }}</td>
              <td>{{ claim.text }}</td>
              <td>
                <span class="tag" :class="claim.status === 'verified' ? 'tag-effective' : 'tag-extracted'">
                  {{ claimStatusText(claim.status) }}
                </span>
                <div v-if="claim.reject_reason" class="muted small">{{ claim.reject_reason }}</div>
              </td>
              <td>{{ claim.evidence_chunk_ids.length }}</td>
              <td>{{ claim.min_similarity != null ? claim.min_similarity.toFixed(2) : '—' }}</td>
              <td class="muted">{{ claim.metric_refs.length ? claim.metric_refs.join('、') : '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="panel">
        <div class="panel-title">28 天任务计划（{{ plan.tasks.length }} 条）</div>
        <div v-if="!plan.tasks.length" class="muted">没有任务（拒答方案不产出计划）。</div>
        <div v-for="group in weeks" :key="group.week" class="task-week">
          <div class="task-week-title">第 {{ group.week }} 周</div>
          <table class="data-table">
            <tbody>
              <tr v-for="task in group.tasks" :key="`${task.week_no}-${task.day_no}`">
                <td class="muted" style="width: 96px">D{{ task.day_no }} · {{ formatDate(task.scheduled_date) }}</td>
                <td class="muted" style="width: 88px">{{ task.domain }}</td>
                <td>{{ task.title }}</td>
                <td class="muted small">{{ task.detail }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      <div class="panel">
        <div class="panel-title">门禁 4 · 人工签发</div>
        <p class="muted small">
          签发会冻结正文/引用/任务快照，之后不可修改；退回会作废当前版本并记录原因。
        </p>
        <div v-if="canAct" class="gate-actions">
          <button class="btn primary" :disabled="!!busy" @click="openDialog('approve')">签发</button>
          <button class="btn" :disabled="!!busy" @click="openDialog('reject')">退回</button>
        </div>
        <div v-else class="muted small">
          {{ isRefused ? '拒答方案不可签发。' : `当前状态 ${planStatusText(plan.status)}，不可再操作。` }}
          <span v-if="plan.approved_by">签发人：{{ plan.approved_by }}</span>
        </div>

        <div v-if="dialog === 'approve'" class="dialog">
          <div class="dialog-title">确认签发</div>
          <textarea v-model="note" data-role="approve-note" rows="3" placeholder="审核意见（可选）"></textarea>
          <div v-if="dialogError" class="alert danger">{{ dialogError }}</div>
          <div class="gate-actions">
            <button class="btn primary" :disabled="busy" @click="confirmApprove">确认签发</button>
            <button class="btn ghost" @click="dialog = ''">取消</button>
          </div>
        </div>

        <div v-if="dialog === 'reject'" class="dialog">
          <div class="dialog-title">退回方案</div>
          <textarea v-model="reason" data-role="reject-reason" rows="3" placeholder="退回原因（必填）"></textarea>
          <div v-if="dialogError" class="alert danger">{{ dialogError }}</div>
          <div class="gate-actions">
            <button class="btn primary" :disabled="busy" @click="confirmReject">确认退回</button>
            <button class="btn ghost" @click="dialog = ''">取消</button>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>
