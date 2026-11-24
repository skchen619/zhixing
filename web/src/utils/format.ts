/** 展示层格式化：金额/日期/状态文案统一放这里，避免各页面写法不一致。 */

export function formatCny(value: number | null | undefined, digits = 4): string {
  const amount = Number(value ?? 0)
  if (!Number.isFinite(amount)) return '¥0.00'
  return `¥${amount.toFixed(digits)}`
}

export function formatDate(value: string | null | undefined): string {
  if (!value) return '—'
  return value.slice(0, 10)
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return '—'
  return value.replace('T', ' ').slice(0, 16)
}

export function formatPercent(ratio: number | null | undefined): string {
  const value = Number(ratio ?? 0)
  if (!Number.isFinite(value)) return '0.0%'
  return `${(value * 100).toFixed(1)}%`
}

const REPORT_STATUS_TEXT: Record<string, string> = {
  uploaded: '待解析',
  parsing: '解析中',
  extracted: '待核对',
  reviewing: '核对中',
  effective: '已生效',
  failed: '解析失败',
}

const PLAN_STATUS_TEXT: Record<string, string> = {
  draft: '草稿',
  approved: '已签发',
  superseded: '已作废',
}

const REVISION_STATUS_TEXT: Record<string, string> = {
  draft: '草稿',
  confirmed: '已确认',
  effective: '已生效',
  superseded: '已作废',
}

const CLAIM_STATUS_TEXT: Record<string, string> = {
  verified: '已核验',
  needs_human: '待补依据',
  rejected: '已丢弃',
}

export function reportStatusText(status: string): string {
  return REPORT_STATUS_TEXT[status] ?? status
}

export function planStatusText(status: string): string {
  return PLAN_STATUS_TEXT[status] ?? status
}

export function revisionStatusText(status: string): string {
  return REVISION_STATUS_TEXT[status] ?? status
}

export function claimStatusText(status: string): string {
  return CLAIM_STATUS_TEXT[status] ?? status
}

/** 错误码 → 运营能照着做的一句话（与后端 /legacy 页面口径一致）。 */
const ERROR_HINTS: Record<string, string> = {
  OCR_UNAVAILABLE: '扫描件需要 OCR：请确认已配置 DASHSCOPE_API_KEY，或转人工录入',
  OCR_FAILED: 'OCR 调用失败（网络或供应商异常）：原始图片未落盘，可点「重新解析」重试',
  OCR_EMPTY: 'OCR 没识别出文字：图片可能过糊/倾斜/空白，建议重拍或转人工录入',
  OCR_PAGE_LIMIT: '扫描件待识别页数超过上限：请拆分后重新上传',
  EXTRACTION_FAILED: '抽取到的指标不足：先看 OCR 阶段是否成功，再核对报告版式',
  PARSE_FAILED: 'PDF 解析失败：文件可能损坏或加密，请重新导出后再传',
}

export function errorHint(code: string | null | undefined): string {
  return ERROR_HINTS[code ?? ''] ?? ''
}

export const GENDER_OPTIONS = [
  { value: 'male', label: '男' },
  { value: 'female', label: '女' },
  { value: 'unknown', label: '未提供' },
]

export const JUDGMENT_TEXT: Record<string, string> = {
  normal: '正常',
  high: '偏高',
  low: '偏低',
  unknown: '未知',
}

/** 客户当地日期（YYYY-MM-DD）。不能用 toISOString(): 它取 UTC，东八区 0-8 点会退一天。 */
export function todayIso(): string {
  const now = new Date()
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}