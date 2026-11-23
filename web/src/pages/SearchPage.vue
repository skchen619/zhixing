<script setup lang="ts">
import { computed, ref } from 'vue'

import { ApiError } from '@/api/client'
import { kbApi, planApi } from '@/api/endpoints'
import type { AnswerabilityResult, SearchResult } from '@/api/types'

const query = ref('')
const result = ref<SearchResult | null>(null)
const admission = ref<AnswerabilityResult | null>(null)
const loading = ref('')
const error = ref('')
const errorCode = ref('')
const lastAction = ref<'' | 'search' | 'admission'>('')
const hint = ref('')

const QUICK_QUERIES = [
  '甘油三酯偏高怎么吃',
  '空腹血糖偏高 生活方式干预',
  '给我开一份降糖药处方',
]

const GATE_TEXT: Record<string, string> = {
  policy: '政策闸门',
  evidence: '证据闸门',
}

/** 网络/DNS/供应商不可用时的可操作提示（原始报错仍保留在下方小字里，方便排查）。 */
const errorHint = computed(() => {
  if (errorCode.value === 'MODEL_UNAVAILABLE') {
    return '模型服务暂时不可用（网络或 DNS 异常）。可稍后重试；离线演示请把 .env 的 LLM_PROVIDER 设为 fake。'
  }
  if (errorCode.value === 'NO_EVIDENCE' || errorCode.value === 'CITATION_INVALID') {
    return '知识库证据不足：这是产品预期的拒答路径，不是系统故障。'
  }
  return ''
})

function score(value: number | null | undefined): string {
  return Number(value ?? 0).toFixed(3)
}

function resetError() {
  hint.value = ''
  error.value = ''
  errorCode.value = ''
}

function captureError(exc: unknown) {
  error.value = exc instanceof Error ? exc.message : String(exc)
  errorCode.value = exc instanceof ApiError ? exc.code : ''
}

async function search() {
  resetError()
  admission.value = null
  if (!query.value.trim()) {
    hint.value = '请输入查询内容'
    return
  }
  lastAction.value = 'search'
  loading.value = 'search'
  try {
    result.value = await kbApi.search(query.value.trim())
  } catch (exc) {
    result.value = null
    captureError(exc)
  } finally {
    loading.value = ''
  }
}

async function checkAdmission() {
  resetError()
  if (!query.value.trim()) {
    hint.value = '请输入查询内容'
    return
  }
  lastAction.value = 'admission'
  loading.value = 'admission'
  try {
    admission.value = await planApi.answerability(query.value.trim())
  } catch (exc) {
    admission.value = null
    captureError(exc)
  } finally {
    loading.value = ''
  }
}

function retry() {
  if (lastAction.value === 'admission') void checkAdmission()
  else void search()
}

function useQuick(item: string) {
  query.value = item
  void search()
}
</script>

<template>
  <div class="search-page">
    <div class="page-head">
      <div>
        <h1>检索调试台</h1>
        <p class="muted">一次请求摊开向量 / BM25 / RRF / 重排四路分数；「回答准入」走产品里真实的双闸门。</p>
      </div>
    </div>

    <div class="panel">
      <textarea
        v-model="query"
        class="search-input"
        rows="3"
        placeholder="输入一个问句或指标描述，例如：甘油三酯偏高怎么吃"
      ></textarea>
      <div class="gate-actions">
        <button class="btn primary" :disabled="!!loading" @click="search">
          {{ loading === 'search' ? '检索中…' : '检索' }}
        </button>
        <button class="btn" :disabled="!!loading" @click="checkAdmission">
          {{ loading === 'admission' ? '判定中…' : '回答准入检查' }}
        </button>
        <span class="muted small">快捷问句：</span>
        <button v-for="item in QUICK_QUERIES" :key="item" class="filter-chip" @click="useQuick(item)">
          {{ item }}
        </button>
      </div>
      <div v-if="hint" class="alert info">{{ hint }}</div>
      <div v-if="error" class="alert danger">
        <div>
          <strong>请求失败</strong>
          <div v-if="errorHint" class="small">{{ errorHint }}</div>
          <div class="small muted">{{ error }}</div>
        </div>
        <button v-if="lastAction" class="btn ghost" style="margin-left: 12px; flex: 0 0 auto" @click="retry">重试</button>
      </div>
    </div>

    <div v-if="admission" class="panel">
      <div class="panel-title">回答准入结果</div>
      <div class="alert" :class="admission.allowed ? 'info' : 'danger'">
        <strong>{{ admission.allowed ? '允许回答' : '拒答' }}</strong>
        · {{ GATE_TEXT[admission.gate] ?? admission.gate }}
        · 最高分 {{ score(admission.top_score) }} / 阈值 {{ score(admission.threshold) }}
        <div v-if="admission.refusal_reason" class="small">{{ admission.refusal_reason }}</div>
      </div>
    </div>

    <div v-if="result" class="panel">
      <div class="panel-title">
        检索结果
        <span class="muted small" style="margin-left: 8px">
          {{ result.hits.length }} 条 · top_score {{ score(result.top_score) }}
        </span>
      </div>
      <div v-if="!result.hits.length" class="muted">没有召回任何条款（检索分低于阈值时会拒答）。</div>
      <table v-else class="data-table score-table">
        <thead>
          <tr>
            <th>条款</th>
            <th>标题路径</th>
            <th>原文</th>
            <th>向量</th>
            <th>BM25</th>
            <th>RRF</th>
            <th>重排</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="hit in result.hits" :key="hit.chunk_id">
            <td>{{ hit.clause_no || '—' }}</td>
            <td class="muted">{{ hit.heading_path || '—' }}</td>
            <td class="quote">{{ hit.text }}</td>
            <td class="num">{{ score(hit.score_vector) }}</td>
            <td class="num">{{ score(hit.score_bm25) }}</td>
            <td class="num">{{ score(hit.score_fused) }}</td>
            <td class="num strong">{{ score(hit.score_rerank) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>
