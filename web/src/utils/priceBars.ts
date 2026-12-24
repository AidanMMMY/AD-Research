import type { OHLCV } from '@/types/instrument';

export function validBars(items: OHLCV[]) {
  return items.filter(d => d.trade_date && [d.open,d.high,d.low,d.close].every(Number.isFinite));
}

export function adjustOHLC(data: OHLCV[]): OHLCV[] {
  // Forward adjustment (前复权): scale historical bars so that the
  // latest bar's close equals its raw market price.
  if (data.length === 0) return data;
  const latestFactor = data[data.length - 1].adj_factor ?? 1;
  if (!Number.isFinite(latestFactor) || latestFactor <= 0) return data;
  return data.map((item) => {
    const factor = item.adj_factor ?? 1;
    const scale = Number.isFinite(factor) && factor > 0 ? factor / latestFactor : 1;
    if (scale === 1) return item;
    return {
      ...item,
      open: item.open * scale,
      high: item.high * scale,
      low: item.low * scale,
      close: item.close * scale,
    };
  });
}

export function closingQuote(items: OHLCV[], adjusted: boolean) {
  const pair = validBars(items).slice(-2);
  const bars = adjusted ? adjustOHLC(pair) : pair;
  const latestBar = bars[bars.length - 1];
  const previous = bars[bars.length - 2];
  const dayChange = latestBar && previous && previous.close !== 0
    ? (latestBar.close - previous.close) / previous.close : null;
  return { latestBar, dayChange };
}
