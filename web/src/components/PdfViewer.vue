<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'

import { identityHeaders } from '@/api/client'
import { isRateLimitedError } from '@/utils/errors'
import { clampPage, findQuoteRects } from '@/utils/pdfQuote'
import type { Rect as PdfRect } from '@/utils/pdfQuote'

const props = defineProps<{ fileUrl: string }>()
const emit = defineEmits<{ (event: 'loaded', pages: number): void }>()

function isSameOrigin(url: string): boolean {
  try {
    return new URL(url, window.location.href).origin === window.location.origin
  } catch {
    return false
  }
}

interface CanvasRect {
  left: number
  top: number
  width: number
  height: number
}

interface PdfDoc {
  numPages: number
  getPage: (n: number) => Promise<unknown>
  destroy?: () => Promise<void>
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
let pdfDoc: PdfDoc | null = null
let unmounted = false
// 「查看原件」还没加载完就点「第 N 页」时，把请求存下来，加载完再执行（否则跳页会丢）
let pendingPage: number | null = null
let pendingQuote: string | undefined
// 记住当前高亮的引文，缩放重绘时才能保持高亮
let lastQuote: string | undefined
// 同一 canvas 上不允许并发 page.render（pdf.js v6 会直接抛错），渲染串行化，后到的请求覆盖前一个
let activeRender: Promise<void> | null = null
let queuedRender: { pageNo: number; quote?: string } | null = null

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

async function drawPage(pageNo: number, quote?: string) {
  if (!pdfDoc) return
  currentPage.value = clampPage(pageNo, numPages.value)
  notice.value = ''
  // 手动翻页传 undefined 会清掉高亮；联动/缩放会重新传入——避免把旧引文套到别的页上
  lastQuote = quote

  const page = (await pdfDoc.getPage(currentPage.value)) as {
    getViewport: (opts: { scale: number }) => { width: number; height: number; transform: number[] }
    render: (opts: { canvasContext: CanvasRenderingContext2D; viewport: unknown }) => { promise: Promise<void> }
    getTextContent: () => Promise<{ items: unknown[] }>
  }
  const viewport = page.getViewport({ scale: scale.value })

  // 首屏：loading 刚置 false，canvas 要等下一帧才挂上；这里等一次，否则会"静默不绘制"
  if (!canvasRef.value) await nextTick()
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
}

/** 串行化渲染：连点两条指标行时，后一个请求覆盖前一个，不会在同一个 canvas 上并发 render。 */
function requestRender(pageNo: number, quote?: string): Promise<void> {
  if (!pdfDoc) return Promise.resolve()
  if (activeRender) {
    queuedRender = { pageNo, quote }
    return activeRender
  }
  const run = async () => {
    rendering.value = true
    let request: { pageNo: number; quote?: string } | null = { pageNo, quote }
    try {
      while (request && !unmounted) {
        await drawPage(request.pageNo, request.quote)
        request = queuedRender
        queuedRender = null
      }
    } catch (exc) {
      error.value = exc instanceof Error ? exc.message : String(exc)
    } finally {
      rendering.value = false
      activeRender = null
    }
  }
  activeRender = run()
  return activeRender
}

async function open() {
  loading.value = true
  error.value = ''
  if (pdfDoc) {
    // 重试时先销毁旧文档，避免 worker/内存泄漏
    await pdfDoc.destroy?.()
    pdfDoc = null
  }
  try {
    const pdfjs = await loadPdfjs()
    const doc = (await pdfjs.getDocument({
      url: props.fileUrl,
      httpHeaders: isSameOrigin(props.fileUrl) ? identityHeaders() : {},
    }).promise) as PdfDoc
    if (unmounted) {
      await doc.destroy?.()
      return
    }
    pdfDoc = doc
    numPages.value = doc.numPages
    emit('loaded', doc.numPages)
    loading.value = false
    await nextTick()
    const target = pendingPage ?? 1
    const quote = pendingQuote
    pendingPage = null
    pendingQuote = undefined
    await requestRender(target, quote)
  } catch (exc) {
    if (unmounted) return
    error.value = isRateLimitedError(exc)
      ? '请求太频繁，请稍后再试'
      : exc instanceof Error ? exc.message : String(exc)
  } finally {
    if (!unmounted) loading.value = false
  }
}

onMounted(open)

onBeforeUnmount(() => {
  // 释放 PDF.js worker / 文档内存；否则每次进报告页都会留一份（尤其大 PDF）
  unmounted = true
  queuedRender = null
  void pdfDoc?.destroy?.()
  pdfDoc = null
})

async function goToPage(pageNo: number, quote?: string) {
  if (!pdfDoc) {
    // 文档还在加载：先记下来，open() 完成后立即跳到这一页
    pendingPage = pageNo
    pendingQuote = quote
    return
  }
  await requestRender(pageNo, quote)
}

function prevPage() {
  if (currentPage.value > 1) void requestRender(currentPage.value - 1)
}

function nextPage() {
  if (currentPage.value < numPages.value) void requestRender(currentPage.value + 1)
}

function jumpFromInput(event: Event) {
  const value = Number((event.target as HTMLInputElement).value)
  void requestRender(Number.isFinite(value) ? value : 1)
}

async function zoom(delta: number) {
  scale.value = Math.min(2.4, Math.max(0.6, Math.round((scale.value + delta) * 10) / 10))
  await requestRender(currentPage.value, lastQuote)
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
    </div>
    <div v-if="notice" class="pdf-notice">{{ notice }}</div>
  </div>
</template>
