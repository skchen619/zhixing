/** 与后端 schema 对齐的类型（手写，字段名以各模块 schemas.py 为准）。 */

export interface MetricRow {
  metric_code: string
  name_cn: string
  value_num: number | null
  unit: string
  ref_low: number | null
  ref_high: number | null
  judgment: 'normal' | 'high' | 'low' | 'unknown' | string
  review_status: 'pending' | 'adopted' | 'corrected' | string
  confidence: number
  source_quote: string | null
  page_no: number | null
  row_version: number
}

export interface BasicInfo {
  name: string | null
  gender: string
  birth_date: string | null
  report_date: string | null
  phone_masked: string | null
}

export interface RevisionDetail {
  id: string
  rev_no: number
  status: string
  basic: BasicInfo
  metrics: MetricRow[]
  doctor_notes: { text: string; page_no: number | null; confirmed: boolean }[]
}

export interface JobStage {
  name: string
  seq: number
  status: string
  attempts: number
  error_code: string | null
  checkpoint: Record<string, unknown>
}

export interface JobProgress {
  id: string
  kind: string
  status: string
  error_code: string | null
  progress: number
  stages: JobStage[]
}

export interface ReportInfo {
  id: string
  customer_name: string | null
  status: string
  error_code: string | null
  page_count: number | null
  report_date: string | null
  created_at: string | null
  received_at?: string | null
}

export interface ReportDetail {
  report: ReportInfo
  revisions: { id: string; rev_no: number; status: string; is_effective: boolean }[]
  current_revision: RevisionDetail | null
  job: JobProgress | null
}

export interface ReportListItem {
  id: string
  customer_name: string
  report_date: string | null
  status: string
  error_code: string | null
  page_count: number | null
  metric_count: number
  pending_review: number
  revision_id: string | null
  revision_status: string | null
  created_at: string | null
}

export interface ListResponse<T> {
  items: T[]
  total: number
}

export interface ClaimRow {
  id: string
  seq: number
  domain: string
  text: string
  metric_refs: string[]
  evidence_chunk_ids: string[]
  status: 'verified' | 'needs_human' | 'rejected' | string
  min_similarity: number | null
  reject_reason: string | null
}

export interface PlanTaskRow {
  id: string
  week_no: number
  day_no: number
  scheduled_date: string | null
  domain: string
  title: string
  detail: string
  metric_codes: string[]
  claim_id: string | null
  status: string
}

export interface PlanDetail {
  id: string
  org_id: string
  customer_id: string
  revision_id: string
  status: string
  start_date: string | null
  summary: string | null
  refusal_reason: string | null
  guideline_ids: string[]
  claims: ClaimRow[]
  tasks: PlanTaskRow[]
  approved_by: string | null
  approved_at: string | null
  created_at: string | null
}

export interface PlanListItem {
  id: string
  customer_name: string
  status: string
  revision_id: string
  summary: string | null
  refused: boolean
  refusal_reason: string | null
  approved_by: string | null
  approved_at: string | null
  claim_count: number
  verified_claim_count: number
  created_at: string | null
}

export interface DashboardOverview {
  reports: { total: number; pending: number; effective: number; failed: number }
  plans: { total: number; draft: number; approved: number }
  citation: { verified: number; total: number; ratio: number }
  cost: { cny_7d: number; calls_7d: number }
  recent_reports: ReportListItem[]
}

export interface SearchHit {
  chunk_id: string
  guideline_id: string
  clause_no: string
  heading_path: string
  text: string
  score_vector: number
  score_bm25: number
  score_fused: number
  score_rerank: number
}

export interface SearchResult {
  query: string
  hits: SearchHit[]
  top_score: number
}

export interface AnswerabilityResult {
  allowed: boolean
  gate: string
  refusal_reason: string | null
  top_score: number
  threshold: number
  hits: { clause_no: string; score_rerank: number; text: string }[]
}

export interface GuidelineRow {
  id: string
  title: string
  publisher: string
  version: string
  status: string
  org_id: string | null
  chunk_count: number
  effective_date: string | null
}

export interface CheckinRow {
  id: string
  plan_id: string
  task_id: string
  checkin_date: string
  status: 'done' | 'skipped' | string
  note: string | null
  actor_id: string | null
  created_at: string | null
  updated_at: string | null
}

export interface CheckinSummary {
  planned_days: number
  done_days: number
  skipped_days: number
  completion_rate: number
  by_task: { task_id: string; done_days: number; skipped_days: number }[]
}

export interface CheckinsResponse {
  items: CheckinRow[]
  summary: CheckinSummary
}

export interface ReviewTrendPoint {
  revision_id: string
  report_id: string
  report_date: string | null
  value_num: number | null
  unit: string
  judgment: string
  ref_low: number | null
  ref_high: number | null
}

export interface ReviewTrend {
  customer_id: string
  customer_name: string
  series: Record<string, ReviewTrendPoint[]>
  metrics: Record<string, { name_cn: string }>
  revisions: { revision_id: string; report_id: string; report_date: string | null }[]
}

export type ReviewTrendKind = 'improved' | 'worsened' | 'flat' | 'new' | 'missing' | 'unknown'

export interface ReviewDiffItem {
  metric_code: string
  name_cn: string
  unit: string
  before: number | null
  after: number | null
  delta: number | null
  before_judgment: string | null
  after_judgment: string | null
  ref_low: number | null
  ref_high: number | null
  trend: ReviewTrendKind
  reason: string
}

export interface ReviewDiff {
  available: boolean
  customer_id: string
  customer_name?: string
  reason?: string
  rule?: string
  base?: { revision_id: string; report_id: string; report_date: string | null }
  latest?: { revision_id: string; report_id: string; report_date: string | null }
  items: ReviewDiffItem[]
}
