import type { Signal } from '@/types/signal';

// Calendar days are exchange labels, not UTC instants.
export function signalDay(raw: unknown): string | null {
  if (typeof raw !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(raw)) return null;
  const date = new Date(raw);
  return Number.isFinite(date.valueOf()) && date.toISOString().slice(0, 10) === raw ? raw : null;
}

export function signalDateSummary(items: Signal[]) {
  const days = new Set<string>();
  let missing = 0;
  let future = 0;
  for (const item of items) {
    const day = signalDay(item.trade_date);
    const anchor = signalDay(item.extra_data?.as_of_date);
    if (day) days.add(day);
    if (!day || !anchor) missing += 1;
    else if (anchor > day) future += 1;
  }
  const sorted = [...days].sort();
  const range = sorted.length > 1 ? `${sorted[0]} 至 ${sorted[sorted.length - 1]}` : sorted[0] ?? '未记录';
  return [
    `信号日 ${range}`,
    missing && `${missing} 条日期不全`,
    future && `${future} 条行情晚于信号日`,
  ].filter(Boolean).join(' · ');
}
