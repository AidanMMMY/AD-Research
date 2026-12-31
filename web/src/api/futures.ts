import { useQuery } from '@tanstack/react-query';
import client from './client';

export interface FuturesContractOut {
  code: string;
  name: string;
  exchange: string;
  exchange_label: string | null;
  product: string;
  underlying_instrument: string | null;
  contract_size: string | null;
  price_unit: string | null;
  quote_unit: string | null;
  is_main: boolean;
  list_date: string | null;
  delist_date: string | null;
  last_seen_at: string | null;
  latest_trade_date?: string | null;
  mapping_warning?: string | null;
}

export interface FuturesContractListResponse {
  items: FuturesContractOut[];
  total: number;
  page: number;
  page_size: number;
}

export interface FuturesDashboardSection {
  product: string;
  product_label: string | null;
  items: FuturesDailyBarOut[];
  best_performer: FuturesDailyBarOut | null;
  worst_performer: FuturesDailyBarOut | null;
  count: number;
}

export interface FuturesDashboardResponse {
  sections: FuturesDashboardSection[];
  trade_date: string | null;
  total_contracts: number;
}

export interface FuturesDailyBarOut {
  code: string;
  name: string | null;
  trade_date: string;
  open: string | null;
  high: string | null;
  low: string | null;
  close: string | null;
  settle: string | null;
  pre_settle: string | null;
  volume: number | null;
  open_interest: number | null;
  turnover: string | null;
  warehouse_receipts: number | null;
  source?: string | null;
  underlying_instrument?: string | null;
  rollover?: boolean | null;
  turnover_unit?: string | null;
  settle_change_pct: number | null;
  change_pct: number | null;
}

export interface FuturesHistory {
  code: string;
  count: number;
  items: FuturesDailyBarOut[];
  has_more?: boolean;
  warnings?: string[];
}

export interface FuturesLeaderboardRow {
  code: string;
  name: string;
  exchange: string;
  product: string;
  close: string | null;
  settle: string | null;
  pre_settle: string | null;
  change_pct: number | null;
  volume: number | null;
  open_interest: number | null;
  turnover: string | null;
}

export interface FuturesLeaderboardResponse {
  items: FuturesLeaderboardRow[];
  direction: 'gainers' | 'losers';
  exchange: string | null;
  trade_date: string | null;
}

export interface FuturesStats {
  total_contracts: number;
  total_bars: number;
  latest_trade_date: string | null;
}

const BASE = '/futures';

export const futuresApi = {
  contracts: (params?: { exchange?: string; product?: string; is_main?: boolean; search?: string; page?: number; page_size?: number }) => {
    const parts: string[] = [];
    const append = (k: string, v: unknown) => {
      if (v === undefined || v === null || v === '') return;
      parts.push(`${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
    };
    append('exchange', params?.exchange);
    append('product', params?.product);
    if (params?.is_main !== undefined) append('is_main', params.is_main);
    append('search', params?.search);
    append('page', params?.page ?? 1);
    append('page_size', params?.page_size ?? 200);
    const qs = parts.length === 0 ? '' : `?${parts.join('&')}`;
    return client.get<FuturesContractListResponse>(`${BASE}/contracts${qs}`);
  },
  daily: (code: string, limit: number, signal: AbortSignal, before?: string) =>
    client.get<FuturesHistory>(BASE + '/daily', { params: { code, limit, before }, signal }),
  dashboard: () => client.get<FuturesDashboardResponse>(`${BASE}/dashboard`),
  leaderboard: (direction: 'gainers' | 'losers', exchange?: string, top = 30) => {
    const parts = [`direction=${direction}`, `top=${top}`];
    if (exchange) parts.push(`exchange=${encodeURIComponent(exchange)}`);
    return client.get<FuturesLeaderboardResponse>(`${BASE}/leaderboard?${parts.join('&')}`);
  },
  stats: () => client.get<FuturesStats>(`${BASE}/stats`),
};

export function useFuturesDashboard() {
  return useQuery({
    queryKey: ['futures', 'dashboard'],
    queryFn: async () => {
      const res = await futuresApi.dashboard();
      return res.data;
    },
    staleTime: 60_000,
  });
}

export function useFuturesLeaderboard(direction: 'gainers' | 'losers', exchange?: string) {
  return useQuery({
    queryKey: ['futures', 'leaderboard', direction, exchange ?? null],
    queryFn: async () => {
      const res = await futuresApi.leaderboard(direction, exchange);
      return res.data;
    },
    staleTime: 60_000,
  });
}

export function useFuturesStats() {
  return useQuery({
    queryKey: ['futures', 'stats'],
    queryFn: async () => {
      const res = await futuresApi.stats();
      return res.data;
    },
    staleTime: 60_000,
  });
}

export function useFuturesContracts() {
  return useQuery({
    queryKey: ['futures', 'contracts', 'main'],
    queryFn: async () => (await futuresApi.contracts({ page_size: 500 })).data,
    staleTime: 60_000,
  });
}

export function useFuturesHistory(code: string, full: boolean) {
  return useQuery({
    queryKey: ['futures', 'daily', code, full],
    enabled: /^[A-Z]{1,6}0$/i.test(code),
    staleTime: 5 * 60_000,
    queryFn: async ({ signal }) => {
      const limit = full ? 10000 : 365;
      const items: FuturesDailyBarOut[] = [];
      const warnings = new Set<string>();
      let hasMore = false;
      // Pages use an exclusive cursor. Keep the scan bounded even on a broken upstream.
      for (let page = 0; page < 3; page++) {
        const before = items[0]?.trade_date;
        const { data } = await futuresApi.daily(code, limit, signal, before);
        if (data.code !== code || data.items.some((bar, i) =>
          bar.code !== code || !/^\d{4}-\d\d-\d\d$/.test(bar.trade_date) ||
          (i > 0 && bar.trade_date <= data.items[i - 1].trade_date) ||
          (before && bar.trade_date >= before))) {
          throw new Error('期货代码或日期顺序异常');
        }
        items.unshift(...data.items);
        data.warnings?.forEach(warning => warnings.add(warning));
        hasMore = data.has_more ?? data.items.length >= limit;
        if (!full || !hasMore || !data.items.length) break;
      }
      return { items, hasMore, warnings: [...warnings] };
    },
  });
}
