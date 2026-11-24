<script setup lang="ts">
import { onMounted, ref } from 'vue'

import { clampPage, findQuoteRects } from '@/utils/pdfQuote'
import type { Rect as PdfRect } from '@/utils/pdfQuote'

const props = defineProps<{ fileUrl: string }>()
const emit = defineEmits<{ (event: 'loaded', pages: number): void }>()

interface CanvasRect {
  left: number
  top: number
  width: number
  height: number
}

const canvasRef = ref<HTMLCanvasElement | null>(null)
const numPages = ref(0)
const currentPage = ref(1)
const scale = ref(1.2)
const loading = ref(true)
const rendering = ref(false)
const error = ref('')
const notice = ref('')
const hitRects = ref<CanvasRect[]>([])

// PDF.js 文档对象不能进 reactive（会触发深层代理，渲染直接崩），用普通变量持有
let pdfDoc: { numPages: number; getPage: (n: number) => Promise<unknown> } | null = null

async function loadPdfjs() {
  const pdfjs = await import('pdfjs-dist')
  // 测试环境（jsdom）没有真实 worker；生产构建时 worker 随 dist 自托管，不走 CDN
  if (import.meta.env.MODE !== 'test') {
    const worker = await import('pdfjs-dist/build/pdf.worker.min.mjs?url')
    pdfjs.GlobalWorkerOptions.workerSrc = worker.default
  }
  return pdfjs
}

function toCanvasRect(rect: PdfRect, viewport: { transform: number[] }): CanvasRect {
  const [a, b, c, d, e, f] = viewport.transform
  const x1 = rect.x * a + rect.y * c + e
  const y1 = rect.x * b + rect.y * d + f
  const x2 = (rect.x + rect.w) * a + (rect.y + rect.h) * c + e
  const y2 = (rect.x + rect.w) * b + (rect.y + rect.h) * d + f
  return {
    left: Math.min(x1, x2),
    top: Math.min(y1, y2),
    width: Math.abs(x2 - x1),
    height: Math.abs(y2 - y1),
  }
}

async function renderPage(pageNo: number, quote?: string) {
  if (!pdfDoc) return
  currentPage.value = clampPage(pageNo, numPages.value)
  rendering.value = true
  notice.value = ''
  error.value = ''
  try {
    const page = (await pdfDoc.getPage(currentPage.value)) as {
      getViewport: (opts: { scale: number }) => { width: number; height: number; transform: number[] }
      render: (opts: { canvasContext: CanvasRenderingContext2D; viewport: unknown }) => { promise: Promise<void> }
      getTextContent: () => Promise<{ items: unknown[] }>
    }
    const viewport = page.getViewport({ scale: scale.value })
    const canvas = canvasRef.value
    const context = canvas ? canvas.getContext('2d') : null
    if (canvas && context) {
      const dpr = window.devicePixelRatio || 1
      canvas.width = Math.floor(viewport.width * dpr)
      canvas.height = Math.floor(viewport.height * dpr)
      canvas.style.width = `${viewport.width}px`
      canvas.style.height = `${viewport.height}px`
      context.setTransform(dpr, 0, 0, dpr, 0, 0)
      await page.render({ canvasContext: context, viewport }).promise
    }
    if (quote) {
      const content = await page.getTextContent()
      const rects = findQuoteRects((content.items ?? []) as never, quote)
      hitRects.value = rects.map((rect) => toCanvasRect(rect, viewport))
      if (!rects.length) notice.value = '扫描件或引文无法精确定位，请整页比对'
    } else {
      hitRects.value = []
    }
  } catch (exc) {
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    rendering.value = false
  }
}

async function open() {
  loading.value = true
  error.value = ''
  try {
    const pdfjs = await loadPdfjs()
    pdfDoc = (await pdfjs.getDocument({ url: props.fileUrl }).promise) as typeof pdfDoc
    numPages.value = pdfDoc?.numPages ?? 0
    emit('loaded', numPages.value)
    await renderPage(1)
  } catch (exc) {
    pdfDoc = null
    error.value = exc instanceof Error ? exc.message : String(exc)
  } finally {
    loading.value = false
  }
}

onMounted(open)

async function goToPage(pageNo: number, quote?: string) {
  await renderPage(pageNo, quote)
}

function prevPage() {
  if (currentPage.value > 1) void renderPage(currentPage.value - 1)
}

function nextPage() {
  if (currentPage.value < numPages.value) void renderPage(currentPage.value + 1)
}

function jumpFromInput(event: Event) {
  const value = Number((event.target as HTMLInputElement).value)
  void renderPage(Number.isFinite(value) ? value : 1)
}

async function zoom(delta: number) {
  scale.value = Math.min(2.4, Math.max(0.6, Math.round((scale.value + delta) * 10) / 10))
  await renderPage(currentPage.value)
}

defineExpose({ goToPage, numPages, currentPage })
</script>

<template>
  <div class="pdf-viewer">
    <div class="pdf-toolbar">
      <button class="btn" :disabled="currentPage <= 1 || rendering" @click="prevPage">上一页</button>
      <span class="pdf-page">
        <input
          data-role="page-input"
          type="number"
          min="1"
          :value="currentPage"
          @change="jumpFromInput"
        />
        / {{ numPages || '—' }}
      </span>
      <button class="btn" :disabled="currentPage >= numPages || rendering" @click="nextPage">下一页</button>
      <span class="pdf-zoom">
        <button class="btn" :disabled="rendering" @click="zoom(-0.2)">−</button>
        {{ Math.round(scale * 100) }}%
        <button class="btn" :disabled="rendering" @click="zoom(0.2)">＋</button>
      </span>
    </div>

    <div v-if="loading" class="pdf-empty">正在加载原件…</div>

    <div v-else-if="error" class="pdf-empty pdf-error">
      <div>原件加载失败：{{ error }}</div>
      <button class="btn" @click="open">重试</button>
    </div>

    <div v-else class="pdf-stage">
      <div class="pdf-canvas-wrap" :style="{ width: 'fit-content' }">
        <canvas ref="canvasRef"></canvas>
        <span
          v-for="(rect, index) in hitRects"
          :key="index"
          class="pdf-hit"
          :style="{
            left: `${rect.left}px`,
            top: `${rect.top}px`,
            width: `${rect.width}px`,
            height: `${rect.height}px`,
          }"
        ></span>
      </div>
      <div v-if="notice" class="pdf-notice">{{ notice }}</div>
    </div>
  </div>
</template>
