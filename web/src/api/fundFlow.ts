import { useQuery, useQueryClient } from '@tanstack/react-query';
import client from './client';

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

/** Sort direction helpers. Backend expects `field` or `-field` (leading
 *  minus = desc). Kept here so call sites stay type-safe. */
export type SortDir = 'asc' | 'desc';

export interface MarketFundFlow {
  trade_date: string | null;
  excluded_count?: number;
  sh_sample_count?: number | null;
  sz_sample_count?: number | null;
  sh_main_net_inflow: number | null;
  sz_main_net_inflow: number | null;
  sh_main_net_pct: number | null;
  sz_main_net_pct: number | null;
  total_main_net_inflow?: number | null;
  total_main_net_pct?: number | null;
}

export type FundFlowSource = 'akshare' | 'eastmoney';

export interface IndividualFundFlow {
  ts_code: string;
  name?: string | null;
  trade_date: string;
  main_net_inflow: number;
  main_net_pct: number;
  super_large_net: number;
  super_large_pct: number;
  large_net: number;
  large_pct: number;
  medium_net: number;
  medium_pct: number;
  small_net: number;
  small_pct: number;
  source: FundFlowSource;
}

export type SectorType = '行业' | '概念' | '地域';

export interface SectorFundFlow {
  sector_name: string;
  sector_type: SectorType;
  trade_date: string;
  main_net_inflow: number;
  main_net_pct: number;
  super_large_net: number;
  large_net: number;
  leading_stock?: string | null;
}

export interface EtfFundFlow {
  ts_code: string;
  name?: string | null;
  trade_date: string;
  price: number | null;
  net_value: number | null;
  premium_rate: number | null;
  shares_outstanding: number | null;
  shares_change: number | null;
  turnover: number | null;
  inferred_net_inflow: number | null;
}

export interface FlowSignal {
  ts_code: string;
  name?: string | null;
  trade_date: string;
  main_net_inflow: number;
  margin_net_change: number;
  lhb_net_buy: number | null;
  lhb_evidence?: 'no_disclosure' | 'no_daily_amount' | 'conflicting_daily' | 'same_amount' | 'different_amount' | null;
  shareholder_count_change: number;
  ah_premium: number;
  block_trade_net: number;
  composite_score: number;
  score_breakdown: Record<string, number>;
  method_version?: number | null;
  shareholder_notice_date?: string | null;
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

/**
 * Convert a `SortDir` to the backend's `field` / `-field` notation.
 * Backend uses FastAPI's `sort` query param which honors leading minus as
 * descending. Centralizing this avoids `-1` / `desc` / `false` drift across
 * call sites.
 */
export function sortField(field: string, dir: SortDir = 'desc'): string {
  return dir === 'desc' ? `-${field}` : field;
}

// ---------------------------------------------------------------------------
// API client
// ---------------------------------------------------------------------------

export interface IndividualListParams {
  page?: number;
  page_size?: number;
  trade_date?: string;
  sort?: string;
  limit?: number;
  market?: string;
}

export interface SectorListParams {
  page?: number;
  page_size?: number;
  trade_date?: string;
  sector_type?: SectorType;
  sort?: string;
}

export interface EtfListParams {
  page?: number;
  page_size?: number;
  trade_date?: string;
  sort?: string;
  limit?: number;
}

export interface SignalListParams {
  guard_ranking?: boolean;
  page?: number;
  page_size?: number;
  trade_date?: string;
  sort?: string;
  limit?: number;
}

/** Backend list endpoints wrap rows in an envelope `{items, total, ...}`. */
export type EtfCoverage = { shares: number; estimates: number; premiums: number; withheld_estimates?: number };
export type ListEnvelope<T> = T[] | {
  items: T[];
  total?: number;
  coverage?: EtfCoverage;
  signal_coverage?: Record<'main' | 'margin' | 'shareholder' | 'lhb' | 'block', number>;
  ranking_paused?: boolean;
};

/** Unwrap a list endpoint body into a plain row array, tolerating both shapes. */
function unwrapList<T>(data: ListEnvelope<T> | null | undefined): T[] {
  if (Array.isArray(data)) return data;
  if (data && Array.isArray(data.items)) return data.items;
  return [];
}

export const fundFlowApi = {
  /**
   * Aggregated exchange-level main-fund net inflow for a given trade date.
   * SH + SZ main flows plus their share-of-turnover percentage.
   */
  market(trade_date?: string): Promise<{ data: MarketFundFlow }> {
    return client.get<MarketFundFlow>('/fund-flow/market', { params: { trade_date } });
  },

  /**
   * Per-stock main-fund flow ranked by `sort`. Defaults to
   * `-main_net_inflow` (top inflow). Optional `market` filter narrows
   * to SH / SZ / STAR / ChiNext / BSE — caller decides which subset to
   * surface (the backend is permissive about the value).
   */
  individualList(params: IndividualListParams = {}): Promise<{ data: ListEnvelope<IndividualFundFlow> }> {
    return client.get<ListEnvelope<IndividualFundFlow>>('/fund-flow/individual', { params });
  },

  /** Per-stock daily flow history for the trailing N trading days. */
  individualHistory(tsCode: string, days = 60, asOf?: string): Promise<{ data: ListEnvelope<IndividualFundFlow> }> {
    return client.get<ListEnvelope<IndividualFundFlow>>(
      `/fund-flow/individual/${encodeURIComponent(tsCode)}`,
      { params: { days, as_of: asOf } },
    );
  },

  /**
   * Per-sector flow ranked by `sort`. `sector_type` is a literal string
   * the backend stores as-is ("行业" / "概念" / "地域") so we keep the
   * same casing when round-tripping.
   */
  sectorList(params: SectorListParams = {}): Promise<{ data: ListEnvelope<SectorFundFlow> }> {
    return client.get<ListEnvelope<SectorFundFlow>>('/fund-flow/sector', { params });
  },

  sectorHistory(row: SectorFundFlow) {
    return client.get<ListEnvelope<SectorFundFlow>>('/fund-flow/sector/'+encodeURIComponent(row.sector_name), {
      params: {days:30, sector_type:row.sector_type, as_of:row.trade_date},
    }).then(r => unwrapList(r.data));
  },

  /** Per-ETF inferred flow (shares-change × price) and premium/discount. */
  etfList(params: EtfListParams = {}): Promise<{ data: ListEnvelope<EtfFundFlow> }> {
    return client.get<ListEnvelope<EtfFundFlow>>('/fund-flow/etf', { params });
  },

  /**
   * Composite flow signals — cross-source score in `[-100, +100]` plus a
   * breakdown of contributing drivers. Higher = more inflow conviction.
   */
  signalsList(params: SignalListParams = {}): Promise<{ data: ListEnvelope<FlowSignal> }> {
    return client.get<ListEnvelope<FlowSignal>>('/fund-flow/signals', { params });
  },

  signalsHistory(tsCode: string, days = 30): Promise<{ data: ListEnvelope<FlowSignal> }> {
    return client.get<ListEnvelope<FlowSignal>>(
      `/fund-flow/signals/${encodeURIComponent(tsCode)}`,
      { params: { days } },
    );
  },
};

// ---------------------------------------------------------------------------
// React Query hooks (used by the page)
// ---------------------------------------------------------------------------

const SHARED_OPTIONS = {
  staleTime: 60_000,
  refetchOnWindowFocus: false,
} as const;

/** Today's main-fund exchange-level flow. Optional `trade_date` for history. */
export function useFlowPage<T, P extends object>(
  kind: string, load: (p: P) => Promise<{data: ListEnvelope<T>}>,
  params: P, enabled: boolean,
) {
  return useQuery({
    queryKey: ['fund-flow', 'paged', kind, params],
    queryFn: async () => {
      const {data} = await load(params);
      const items = unwrapList(data);
      return {
        items, total: Array.isArray(data) ? items.length : data.total ?? items.length,
        coverage: Array.isArray(data) ? undefined : data.coverage,
        signalCoverage: Array.isArray(data) ? undefined : data.signal_coverage,
        rankingPaused: !Array.isArray(data) && data.ranking_paused,
      };
    },
    enabled,
    ...SHARED_OPTIONS,
  });
}

export function useFundFlowMarket(trade_date?: string) {
  return useQuery({
    queryKey: ['fund-flow', 'market', trade_date ?? 'today'],
    queryFn: () => fundFlowApi.market(trade_date).then((r) => r.data),
    ...SHARED_OPTIONS,
  });
}

/** Per-stock flow list. The page passes its own params object. */
export function useFundFlowIndividual(params: IndividualListParams) {
  return useQuery({
    queryKey: ['fund-flow', 'individual', params],
    queryFn: () => fundFlowApi.individualList(params).then((r) => unwrapList(r.data)),
    ...SHARED_OPTIONS,
  });
}

/** Per-stock daily history (used by the detail placeholder + sparkline). */
export function useFundFlowIndividualHistory(tsCode: string | null, days = 60, asOf?: string) {
  return useQuery({
    queryKey: ['fund-flow', 'individual-history', tsCode, days, asOf],
    queryFn: () =>
      tsCode
        ? fundFlowApi.individualHistory(tsCode, days, asOf).then((r) => unwrapList(r.data))
        : Promise.resolve([]),
    enabled: !!tsCode,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
  });
}

export function useFundFlowSector(params: SectorListParams) {
  return useQuery({
    queryKey: ['fund-flow', 'sector', params],
    queryFn: () => fundFlowApi.sectorList(params).then((r) => unwrapList(r.data)),
    ...SHARED_OPTIONS,
  });
}

export function useFundFlowEtf(params: EtfListParams) {
  return useQuery({
    queryKey: ['fund-flow', 'etf', params],
    queryFn: () => fundFlowApi.etfList(params).then((r) => unwrapList(r.data)),
    ...SHARED_OPTIONS,
  });
}

export function useFundFlowSignals(params: SignalListParams) {
  return useQuery({
    queryKey: ['fund-flow', 'signals', params],
    queryFn: () => fundFlowApi.signalsList(params).then((r) => unwrapList(r.data)),
    ...SHARED_OPTIONS,
  });
}

/**
 * Manual refresh helper: invalidate every fund-flow query key so callers
 * can wire the header "刷新" button without re-implementing the cache map.
 */
export function useRefreshFundFlow() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries({ queryKey: ['fund-flow'] });
}