import { describe, expect, it } from 'vitest'

import { clampPage, findQuoteRects, normalizeText } from '../src/utils/pdfQuote'
import type { TextItemLike } from '../src/utils/pdfQuote'

function item(str: string, x: number, y = 700, width = 80): TextItemLike {
  return { str, transform: [1, 0, 0, 1, x, y], width, height: 10 }
}

const ITEMS: TextItemLike[] = [
  item('01.空腹血糖', 50, 700, 90),
  item('7.32 mmol/L', 150, 700, 80),
  item('偏高', 240, 700, 40),
]

describe('normalizeText', () => {
  it('去空白并全角转半角', () => {
    expect(normalizeText('01. 空腹血糖  7.32 mmol/L')).toBe('01.空腹血糖7.32mmol/L')
    expect(normalizeText('７．３２')).toBe('7.32')
    expect(normalizeText('')).toBe('')
  })
})

describe('clampPage', () => {
  it('夹紧到 1..total，非法输入回 1', () => {
    expect(clampPage(0, 10)).toBe(1)
    expect(clampPage(11, 10)).toBe(10)
    expect(clampPage(3.9, 10)).toBe(3)
    expect(clampPage(Number.NaN, 10)).toBe(1)
    expect(clampPage(1, 0)).toBe(1)
  })
})

describe('findQuoteRects', () => {
  it('跨文本项命中时返回每段的矩形', () => {
    const rects = findQuoteRects(ITEMS, '空腹血糖 7.32')
    expect(rects.length).toBe(2)
    expect(rects[0].x).toBeGreaterThanOrEqual(50)
    expect(rects[1].x).toBe(150)
    expect(rects.every((rect) => rect.w > 0 && rect.h > 0)).toBe(true)
  })

  it('全角引文也能命中半角页面文本', () => {
    const rects = findQuoteRects(ITEMS, '７．３２')
    expect(rects.length).toBe(1)
  })

  it('找不到 / 空输入返回空数组', () => {
    expect(findQuoteRects(ITEMS, '完全不存在的文字')).toEqual([])
    expect(findQuoteRects(ITEMS, '')).toEqual([])
    expect(findQuoteRects([], '空腹血糖')).toEqual([])
  })

  it('纯空白文本项被忽略，不影响下标', () => {
    const withBlanks = [item('  ', 0), ...ITEMS]
    const rects = findQuoteRects(withBlanks, '偏高')
    expect(rects.length).toBe(1)
  })
})
