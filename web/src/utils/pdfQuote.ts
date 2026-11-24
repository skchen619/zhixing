/** PDF.js 文本层与引文匹配的纯函数（不依赖 DOM，可被 vitest 直接测）。
 *
 * 为什么单独抽出来：核对页高亮是「文本层坐标 + 引文匹配」的纯计算，
 * 把它和 canvvas 渲染拆开后，边界（全半角、空白、跨 item）都能用单测盯住，
 * 不用依赖 jsdom 里无法工作的 canvas。
 */

export interface TextItemLike {
  str: string
  /** PDF.js text item 的仿射矩阵：[a,b,c,d,e,f]，e/f 是设备无关坐标 */
  transform: number[]
  /** 文本项宽度（PDF 用户单位） */
  width: number
  /** 文本项高度 */
  height: number
}

export interface Rect {
  x: number
  y: number
  w: number
  h: number
}

/** 归一化：去所有空白、全角转半角，便于「引文」和「页面文本」比较。 */
export function normalizeText(input: string): string {
  if (!input) return ''
  return input
    .replace(/[\uff01-\uff5e]/g, (ch) => String.fromCharCode(ch.charCodeAt(0) - 0xfee0))
    .replace(/\u3000/g, '')
    .replace(/\s+/g, '')
}

/** 页码夹紧到 [1, total]；非法输入回 1。 */
export function clampPage(page: number, total: number): number {
  if (!Number.isFinite(page) || !Number.isFinite(total) || total < 1) return 1
  return Math.min(Math.max(1, Math.trunc(page)), Math.trunc(total))
}

/** 把一段文字（引文）在文本层里定位成矩形列表；找不到返回空数组。
 *
 * 返回坐标是 PDF 用户单位，调用方按渲染 scale 换算到 canvas 像素。
 */
export function findQuoteRects(items: TextItemLike[], quote: string): Rect[] {
  const target = normalizeText(quote)
  if (!target) return []

  const normalizedItems = items
    .filter((item) => item && typeof item.str === 'string')
    .map((item) => ({ item, text: normalizeText(item.str) }))
    .filter((entry) => entry.text.length > 0)

  if (!normalizedItems.length) return []

  // 拼接成整页文本，同时记录每个 item 在拼接串里的起止下标
  let stream = ''
  const spans: { start: number; end: number; item: TextItemLike }[] = []
  for (const entry of normalizedItems) {
    const start = stream.length
    stream += entry.text
    spans.push({ start, end: stream.length, item: entry.item })
  }

  const hitStart = stream.indexOf(target)
  if (hitStart < 0) return []
  const hitEnd = hitStart + target.length

  const rects: Rect[] = []
  for (const span of spans) {
    if (span.end <= hitStart || span.start >= hitEnd) continue
    const itemLen = span.end - span.start
    const localStart = Math.max(0, hitStart - span.start)
    const localEnd = Math.min(itemLen, hitEnd - span.start)
    const ratioStart = localStart / itemLen
    const ratioEnd = localEnd / itemLen
    const height = Number(span.item.height) || 10
    const width = Number(span.item.width) || 0
    const transform = span.item.transform || []
    const x = (Number(transform[4]) || 0) + width * ratioStart
    const y = (Number(transform[5]) || 0) - height
    rects.push({ x, y, w: Math.max(1, width * (ratioEnd - ratioStart)), h: Math.max(1, height) })
  }
  return rects
}
