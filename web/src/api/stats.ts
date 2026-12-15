import client from './client';

export interface StatsOverview {
  etf_count: number;
  category_count: number;
  market_count: number;
  indicator_count: number;
  score_count: number;
  template_count: number;
  latest_indicator_date: string | null;
  latest_score_date: string | null;
}

export type DashboardMetric = 'etf-count' | 'score-count' | 'category-count' | 'template-count';

// Let React Query distinguish a failed request from a genuine zero.
async function fetchMetric(metric: DashboardMetric): Promise<number> {
  const { data } = await client.get<{ value: number } | number>(`/stats/overview/${metric}`);
  const value = typeof data === 'number' ? data : data?.value;
  if (!Number.isFinite(value)) throw new Error('Invalid dashboard counter');
  return value;
}

/**
 * Payload sent by the Web Vitals reporter. Mirrors the shape of
 * `web-vitals`'s `Metric` plus a `page` so the backend can attribute
 * values to specific routes. See `web/src/utils/webVitals.ts`.
 */
export interface WebVitalsPayload {
  name: 'CLS' | 'FCP' | 'INP' | 'LCP' | 'TTFB';
  value: number;
  id: string;
  rating: 'good' | 'needs-improvement' | 'poor';
  navigationType:
    | 'navigate'
    | 'reload'
    | 'back-forward'
    | 'back-forward-cache'
    | 'prerender'
    | 'restore';
  page: string;
}

export const statsApi = {
  overview: () => client.get<StatsOverview>('/stats/overview'),

  /** Per-metric parallel fetcher used by Dashboard KPI strip. */
  metric(metric: DashboardMetric): Promise<number> {
    return fetchMetric(metric);
  },

  /**
   * Fire-and-forget POST used by the Web Vitals reporter. The endpoint
   * is intentionally allowed to 404 in dev — the reporter swallows
   * network errors so the UI never blocks on telemetry.
   */
  webVitals(payload: WebVitalsPayload): Promise<unknown> {
    return client.post('/stats/web-vitals', payload);
  },
};