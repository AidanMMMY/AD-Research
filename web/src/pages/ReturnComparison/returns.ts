import type { OHLCV } from '@/types/instrument';

export function validCloses(items: OHLCV[]) {
  const prices = new Map<string, number>();
  for (const { trade_date, close } of items) {
    if (trade_date && Number.isFinite(close) && close > 0) prices.set(trade_date, close);
  }
  return prices;
}

/** Compare each quote with the common base or its own previous trading day's close. */
export function compareReturns(
  instruments: { name: string; prices: Map<string, number> }[],
  mode: 'normalized' | 'percentage',
) {
  const union = [...new Set(instruments.flatMap(({ prices }) => [...prices.keys()]))].sort();
  const start = mode === 'normalized'
    ? union.findIndex(date => instruments.every(({ prices }) => prices.has(date)))
    : 0;
  if (start < 0) return null;

  const dates = union.slice(start);
  const series = instruments.map(({ name, prices }) => {
    let base = mode === 'normalized' ? prices.get(dates[0]) : undefined;
    const values = dates.map(date => {
      const close = prices.get(date);
      if (close == null) return null;
      const value = base == null ? null : ((close - base) / base) * 100;
      if (mode === 'percentage') base = close;
      return value;
    });
    return { name, values };
  });
  // No return can be calculated on an instrument's first observation.
  const first = dates.findIndex((_, i) => series.some(line => line.values[i] != null));
  return {
    dates: first < 0 ? [] : dates.slice(first),
    series: series.map(line => ({ ...line, values: first < 0 ? [] : line.values.slice(first) })),
  };
}
