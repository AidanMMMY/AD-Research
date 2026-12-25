type Maybe = number | null | undefined;

export function numericOrder(a: Maybe, b: Maybe, ascending = false) {
  if (a == null || !Number.isFinite(a)) return b == null || !Number.isFinite(b) ? 0 : 1;
  if (b == null || !Number.isFinite(b)) return -1;
  return ascending ? a - b : b - a;
}

export function breadth(values: Maybe[]) {
  const observed = values.filter((v): v is number => v != null && Number.isFinite(v));
  return {
    total: values.length, measured: observed.length,
    up: observed.filter(n => n > 0).length, down: observed.filter(n => n < 0).length,
    flat: observed.filter(n => n === 0).length,
  };
}

export function relativeMove(current: string | number | null, base: string | number | null) {
  if (current == null || base == null || current === '' || base === '') return null;
  const a = Number(current);
  const b = Number(base);
  if (!Number.isFinite(a) || !Number.isFinite(b) || b <= 0) return null;
  return (a - b) / b * 100;
}

export function shanghaiDate(at = new Date()) {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' }).format(at);
}

// A provider's subscription status can outlive the event by months.
export function listingPhase(event: { issue_date: string | null; list_date: string | null }, today: string) {
  if (event.list_date) return event.list_date > today ? '计划上市' : '已上市';
  if (event.issue_date && event.issue_date > today) return '计划发行';
  return '上市日待核';
}

type Observation = {
  source: string; region: string; trade_date: string; value: number; is_partial: boolean;
};

export function usableHeat(row: Observation) {
  return !row.is_partial && Number.isFinite(row.value) && row.value >= 0
    && !(row.source === 'baidu' && row.value >= 9999);
}

/** Compare within each series only. Never bridge a missing day or a partial observation. */
export function relativeHeat(rows: Observation[]) {
  const groups = new Map<string, Map<string, number>>();
  const observed = rows.map(row => row.trade_date).sort();
  const start = Date.parse(observed[0]);
  const end = Date.parse(observed[observed.length - 1]);
  const dates: string[] = [];
  for (let t = start; t <= end && dates.length <= 366; t += 86400000) {
    dates.push(new Date(t).toISOString().slice(0, 10));
  }
  for (const row of rows) {
    if (!usableHeat(row)) continue;
    const name = `${row.source} · ${row.region}`;
    const points = groups.get(name) ?? new Map<string, number>();
    points.set(row.trade_date, row.value);
    groups.set(name, points);
  }
  const lines = Array.from(groups).flatMap(([name, points]) => {
    const peak = Math.max(...points.values());
    if (peak <= 0) return [];
    const data = dates.map(day => {
      const value = points.get(day);
      return value == null ? null : Number((value / peak * 100).toFixed(1));
    });
    return [{ name, data }];
  });
  return { dates, lines };
}

export function ipoFunds(value: number | null | undefined) {
  if (value == null || !Number.isFinite(value)) return '—';
  if (value <= 0) return '待核';
  return value.toLocaleString('zh-CN', {minimumFractionDigits:2, maximumFractionDigits:4}) + ' 亿元';
}
