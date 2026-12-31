import client from './client';

/**
 * 每日夜间 AI 综合研报（digest）API 客户端。
 *
 * 契约（2026-08-02 与后端 Agent 对齐，后端按此实现）：
 * - GET /digest                  → 分页列表（不含 content_md）
 * - GET /digest/latest           → 最新一篇完整报告（含 content_md + sections_json）
 * - GET /digest/latest/summary   → 轻量摘要（可能 404 = 还没有任何报告）
 * - GET /digest/by-date/{date}   → 指定日完整报告（404 = 该日无报告）
 *
 * 全部走现有 axios 实例（JWT 拦截器自动附加）。
 */

/** 报告生成状态：partial = 有章节降级/缺失。 */
export type DigestStatus = 'pending' | 'running' | 'success' | 'partial' | 'failed';

/**
 * 单章节采集/生成状态。后端 digest generator 只写 'success' / 'failed'
 * （app/services/digest/generator.py）；「降级」只体现在整篇 status=partial。
 * 2026-10-25 契约对齐：删除前端臆造的 'ok'/'degraded' 与 retries 字段。
 */
export type DigestSectionStatus = 'success' | 'failed';

export interface DigestListItem {
  id: number;
  /** YYYY-MM-DD */
  report_date: string;
  title: string;
  status: DigestStatus;
  summary_md: string | null;
  content_chars: number;
}

export interface DigestListResponse {
  items: DigestListItem[];
  page: number;
  page_size: number;
  total: number;
  total_pages: number;
}

export interface DigestSection {
  key: string;
  title: string;
  status: DigestSectionStatus;
  chars: number;
}

/** 完整报告（/latest 与 /by-date 返回结构）。 */
export interface DigestReport {
  id: number;
  report_date: string;
  title: string;
  status: DigestStatus;
  summary_md: string | null;
  content_md: string | null;
  sections_json: DigestSection[];
  data_snapshot_json?: {
    edition?: string;
    report_date?: string;
    correction?: {status: string; items: string[]; glm_used: boolean};
    coverage_gaps?: string[];
    delivery_gate?: 'eligible' | 'disabled' | 'blocked';
    news_sample?: { timezone: string; high: number; supplement: number };
    sector_erratum?: { notice: string; corrected_at: string; trade_date: string; returns?: Record<string, number> };
    comparison_dates?: string[];
    breadth?: { market: string; instrument_type: string; up: number; down: number; flat: number }[];
    window_end?: string;
    repaired?: boolean;
    snapshot_at?: string;
    degraded?: string[];
    review?: Review;
    package_rows?: Record<string, number | null>;
  } | null;
  llm_model: string | null;
  finished_at: string | null;
}

/** /latest/summary 轻量结构。 */
export interface DigestLatestSummary {
  id: number;
  report_date: string;
  title: string;
  status: DigestStatus;
  summary_md: string | null;
  content_chars: number;
}

/** 后端 404 语义 = 无报告（非错误页），UI 据此走空态。 */
export function isDigestNotFound(error: unknown): boolean {
  return (error as { response?: { status?: number } } | null)?.response?.status === 404;
}

const BASE = '/digest';

export interface ReadingSection {
  news: { id: number; title: string; source: string; published_at: string; cited: boolean; topics: string[] }[];
  codes: string[];
  unavailable: number;
}

export const digestApi = {
  getReading: (id: number) =>
    client.get<{id: number; report_date: string; sections: ReadingSection[]}>(`${BASE}/${id}/reading`),
  getList: (params?: { page?: number; page_size?: number }) =>
    client.get<DigestListResponse>(BASE, { params }),
  getLatest: () => client.get<DigestReport>(`${BASE}/latest`),
  getLatestSummary: () => client.get<DigestLatestSummary>(`${BASE}/latest/summary`),
  getByDate: (date: string) => client.get<DigestReport>(`${BASE}/by-date/${date}`),
};

export const DIGEST_STALE_TIME = 5 * 60_000;

/** react-query retry 策略：404 = 空态不重试，其余错误最多重试 2 次。 */
export function digestRetry(failureCount: number, error: unknown): boolean {
  return !isDigestNotFound(error) && failureCount < 2;
}

export interface RadarTopic {
  key: string;
  subject: string;
  region: string;
  lens: string;
  question: string;
  risk: string;
  repeated: boolean;
  trend: number[];
  desks: number;
  prior_count: number | null;
  symbol?: string;
  filing?: { title: string; id: string; consistent: boolean; day: string; year: number | null } | null;
  count: number;
  evidence: {
    id: number;
    title: string;
    source: string;
    language: string;
    published: string;
    fetched?: string;
    note: { basis: string; label: string; text: string; url: string } | null;
  }[];
}

export type Period = 'week'|'month'|'quarter';
export interface Review {
  rank_conflicts?: {code: string; stated: number; expected: number}[];
  failed_batch?: number;
  completed?: number;
  response_issue?: 'duplicate_key' | 'invalid_json';
  recovery?: {batch: number; stage: 'review'|'evidence'; cause: 'invalid_json'|'gateway'; status: 'attempted'|'validated'|'deferred'};
  dual_status?: 'held' | 'passed';
  third?: {
    status: 'passed' | 'held' | 'pending'; model?: string; at?: string; reason?: string;
    checks?: { key: string; status: string; quote: string; reason: string }[];
  };
  status: 'passed'|'held'|'pending'|'insufficient'|'restricted'|'off';
  stage?: 'prepare'|'evidence'|'review';
  reason?: string;
  total?: number;
  coverage_gap?: boolean;
  models?: string[];
  checks?: { key: string; status: string; quote: string; finding: string; reason: string }[];
}
export interface PeriodicRadar {
  revised?:boolean;
  current: string;
  dates: string[];
  created_at: string | null;
  edition: {
    period: Period;
    review?: Review;
    archive?: boolean;
    correction?:string;
    days: number;
    calendar_days: number;
    buckets: string[];
    lookback: {key:string; question:string; risk:string; prior:string; new:string[]; ids:number[]}[];
    sources?: {name:string; last:string|null; count:number; success:string|null; status:string|null}[];
    start: string;
    cutoff: string;
    headline: string;
    summary: string;
    scanned: number;
    truncated: boolean;
    companies: number;
    regions: number;
    matches: number;
    previous: boolean;
    total: number;
    overview_keys?: string[];
    topics: RadarTopic[];
    languages: Record<string, number>;
  } | null;
}

export function getRadar(period: Period, cutoff?: string, original=false) {
  return client.get<PeriodicRadar>(BASE + '/radar/' + period, { params: { cutoff,original } });
}
