import client from './client';
import type { StockFundamental } from '../types/stockFundamental';

export type DailyValuation = Pick<StockFundamental,
  'trade_date' | 'pe_ttm' | 'pb' | 'volume_ratio' | 'turnover_rate_f' |
  'total_share' | 'float_share' | 'total_mv' | 'circ_mv'
> & {
  pe: number | null;
  turnover_rate: number | null;
  free_share: number | null;
};

export const stockFundamentalApi = {
  /** Get latest valuation + income data for an A-share stock. */
  get: (code: string) =>
    client.get<StockFundamental>(`/stock-fundamentals/${code}`),
  history: (code: string, start: string, end: string, signal?: AbortSignal) =>
    client.get<{ items: DailyValuation[] }>(`/stock-fundamentals/${code}/history`, {
      params: { start_date: start, end_date: end }, signal,
    }),
};
