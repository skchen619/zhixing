<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import { kbApi } from '@/api/endpoints'
import type { GuidelineRow } from '@/api/types'
import { useSessionStore } from '@/stores/session'
import { can } from '@/utils/permissions'

const session = useSessionStore()
const canIngest = computed(() => can(session.role, 'guideline.ingest'))

const rows = ref<GuidelineRow[]>([])
const loading = ref(false)
const error = ref('')
const importing = ref(false)
const importError = ref('')
const importHint = ref('')

const form = reactive({ title: '', version: 'v1', text: '' })

const empty = computed(() => !loading.value && !rows.value.length)

async function load() {
  loading.value = true
  error.value = ''
  try {
    rows.value = await kbApi.listGuidelines()
  } catch (exc) {
    rows.value = []
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    loading.value = false
  }
}

onMounted(load)

async function ingest() {
  importError.value = ''
  importHint.value = ''
  if (!form.title.trim() || !form.text.trim()) {
    importError.value = '请填写标题与正文'
    return
  }
  importing.value = true
  try {
    const result = await kbApi.ingestGuideline({
      title: form.title.trim(),
      version: form.version.trim() || 'v1',
      text: form.text,
    })
    importHint.value = `已导入：${result.id}（${result.chunk_count} 个条款分片）`
    form.title = ''
    form.text = ''
    await load()
  } catch (exc) {
    importError.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    importing.value = false
  }
}
</script>

<template>
  <div class="guidelines-page">
    <div class="page-head">
      <div>
        <h1>指南库</h1>
        <p class="muted">条款级切分 → 向量化 → 建索引；方案生成只引用这里检索到的条款。</p>
      </div>
      <div class="page-head-actions">
        <button class="btn ghost" @click="load">刷新</button>
        <button v-if="canIngest" class="btn primary" :disabled="importing" @click="ingest">
          {{ importing ? '入库中（切分+向量化）…' : '导入指南' }}
        </button>
        <span v-else class="muted small">仅管理员可导入指南</span>
      </div>
    </div>

    <div v-if="error" class="alert danger">加载失败：{{ error }}</div>
    <div v-if="importHint" class="alert info">{{ importHint }}</div>

    <div v-if="canIngest" class="panel">
      <div class="panel-title">导入指南文本</div>
      <div class="form-grid" style="grid-template-columns: 2fr 1fr">
        <label>标题<input v-model="form.title" data-role="guideline-title" type="text" placeholder="如：代谢综合征干预指南" /></label>
        <label>版本<input v-model="form.version" data-role="guideline-version" type="text" placeholder="v1" /></label>
      </div>
      <label class="muted small">正文（按「第N条」切分，可粘贴 Markdown）</label>
      <textarea
        v-model="form.text"
        data-role="guideline-text"
        class="search-input"
        rows="6"
        placeholder="## 第二章 代谢综合征干预&#10;第1条 ……"
      ></textarea>
      <div v-if="importError" class="alert danger" style="margin-top: 10px">{{ importError }}</div>
      <div class="gate-actions">
        <button class="btn primary" :disabled="importing" @click="ingest">
          {{ importing ? '入库中（切分+向量化）…' : '导入指南' }}
        </button>
        <span class="muted small">同一标题+版本重复导入是幂等操作，不会产生新版本。</span>
      </div>
    </div>

    <div v-if="loading" class="panel muted">正在加载指南列表…</div>
    <div v-else-if="empty" class="panel empty-panel">
      还没有指南。点右上角「导入指南」粘贴一份指南正文（按「第N条」切分）。
    </div>

    <table v-else class="data-table">
      <thead>
        <tr>
          <th>标题</th>
          <th>版本</th>
          <th>分片数</th>
          <th>可见范围</th>
          <th>发布方</th>
          <th>状态</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="row.id">
          <td>{{ row.title }}</td>
          <td>{{ row.version }}</td>
          <td>{{ row.chunk_count }}</td>
          <td>
            <span class="tag" :class="row.org_id ? 'tag-extracted' : 'tag-effective'">
              {{ row.org_id ? '机构私有' : '平台公共' }}
            </span>
          </td>
          <td class="muted">{{ row.publisher || '—' }}</td>
          <td class="muted">{{ row.status }}</td>
        </tr>
      </tbody>
    </table>
  </div>
</template>
