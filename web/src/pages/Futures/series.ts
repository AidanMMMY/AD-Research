import type { FuturesDailyBarOut as Bar } from '@/api/futures';
import dayjs from 'dayjs';

export const ranges = { '1M': '1月', '3M': '3月', '6M': '6月', '1Y': '1年', '5Y': '5年', ALL: '全部' };
export type Range = keyof typeof ranges;

export function validDay(value: string) {
  return /^\d{4}-\d\d-\d\d$/.test(value) && dayjs(value).format('YYYY-MM-DD') === value;
}

function numeric(value: unknown) {
  if (value == null || (typeof value === 'string' && !value.trim())) return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

const numberFormat = new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 8 });
export function price(value: unknown) {
  const n = numeric(value);
  return n == null ? '—' : numberFormat.format(n);
}

export function candle(bar: Bar) {
  const [open, close, low, high] = [bar.open, bar.close, bar.low, bar.high].map(numeric);
  if (open == null || close == null || high == null || low == null ||
      high < Math.max(open, close) || low > Math.min(open, close)) return null;
  // ECharts expects open/close/low/high, not database column order.
  return [open, close, low, high];
}

export function historySeries(bars: Bar[], range: Range, from: string, to: string) {
  const last = bars[bars.length - 1]?.trade_date;
  const start = from || (last && range !== 'ALL'
    ? dayjs(last).subtract(parseInt(range), range.endsWith('Y') ? 'year' : 'month').format('YYYY-MM-DD')
    : '');
  const points = bars.filter(row => row.trade_date >= start && (!to || row.trade_date <= to)).map((bar, i, rows) => {
    const interval = i > 0 ? (Date.parse(bar.trade_date) - Date.parse(rows[i - 1].trade_date)) / 86400000 : 0;
    return { bar, ohlc: candle(bar), settle: numeric(bar.settle), gap: interval > 14 ? interval : null };
  });
  const count = (condition: (row: typeof points[number]) => boolean) => points.filter(condition).length;
  return {
    points,
    gaps: count(row => !!row.gap),
    missing: count(row => !row.ohlc),
    rollovers: count(row => row.bar.rollover === true),
    mapped: count(row => !!row.bar.underlying_instrument),
    settled: count(row => row.settle != null),
    volume: count(row => row.bar.volume != null),
    interest: count(row => row.bar.open_interest != null),
    turnover: count(row => numeric(row.bar.turnover) != null),
  };
}

export type Observations = ReturnType<typeof historySeries>['points'];
