// Analysis links carry only public codes and a bounded source identifier.
// Saved filters, scroll positions and allocations never enter the shared URL.
export function validOrigin(value: string | null) {
  return value && /^(?:(?:screen|scores)\.[a-z0-9_-]{1,32}|edition\.(?:US|CN)\.\d{4}-\d{2}-\d{2})$/.test(value)
    ? value : undefined;
}

export function analysisHref(target: '/comparison' | '/correlation', codes: string[], via?: string | null) {
  const query = new URLSearchParams({ codes: codes.join(',') });
  if (via && validOrigin(via)) query.set('via', via);
  return target + '?' + query;
}

type Visit = { owner: string; via: string; search: string; top: number };
let visit: Visit | undefined;
export function rememberList(owner: string, via: string, search: string) {
  visit = { owner, via, search, top: document.querySelector('.app-layout__content')?.scrollTop ?? 0 };
}

export function listVisit(owner: string, via?: string) {
  if (visit?.owner === owner && visit.via === via) return visit;
}

export function sampleDates(rows: { composite_score?: number | null; trade_date?: string | null }[]) {
  const dates = rows.flatMap(row => row.trade_date && /^\d{4}-\d{2}-\d{2}$/.test(row.trade_date)
    ? [row.trade_date] : []).sort();
  const first = dates[0];
  const last = dates[dates.length-1];
  const unknown = rows.length - dates.length;
  const label = !first ? '日期未知' : first !== last ? first + ' 至 ' + last + '（跨日）'
    : unknown ? first + '（部分已知）' : first + '（同日）';
  return { label, unknown, missingScores: rows.filter(row => !Number.isFinite(row.composite_score)).length };
}

// Count date agreement only when both dates and the score are present.
// Older cached responses may have a score without its own trading date.
export function scoreAlignment(rows: {
  composite_score?: number | null; trade_date?: string | null; score_trade_date?: string | null;
}[]) {
  const counts = {same:0, different:0, unknown:0};
  for (const row of rows) {
    if (!Number.isFinite(row.composite_score)) continue;
    if (!row.trade_date || !row.score_trade_date) counts.unknown++;
    else if (row.trade_date === row.score_trade_date) counts.same++;
    else counts.different++;
  }
  return counts;
}
