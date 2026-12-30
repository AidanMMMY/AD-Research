// Only public filing excerpts cross the route. The user's judgement stays in the form.
export const periods = { annual: '年报', semi: '半年报', q1: '一季报', q3: '三季报' };
type Source = {
  id: number; fiscal_year: number; announcement_id: string; published: string;
  limited: boolean; source_url: string | null;
};
type Change = {before: string | null; after: string | null};

export function draftExcerpt(symbol: string, period: string, previous: Source | null, current: Source | null, change: Change) {
  if (!previous || !current || previous.fiscal_year >= current.fiscal_year ||
    !Object.prototype.hasOwnProperty.call(periods, period) || (!change.before && !change.after)) return;
  const label = periods[period as keyof typeof periods];
  const line = (v: Source, quote: string | null) => [
    v.fiscal_year + ' 财年', v.published + ' 披露', '公告 ' + v.announcement_id,
    !v.source_url && '缺原件链接', v.limited && '可能截断', quote || '未匹配，不能据此认定增减',
  ].filter(Boolean).join(' · ');
  return [
    '待核摘录 · ' + symbol + ' · ' + label + ' · 站内版本 ' + previous.id + ' / ' + current.id,
    line(previous, change.before), line(current, change.after),
  ].join('\n');
}

export function comparisonLink(symbol: string, text: string) {
  const match = text.match(/^待核摘录 · (\d{6}\.(?:SH|SZ|BJ)) · (年报|半年报|一季报|三季报) · 站内版本 ([1-9]\d*) \/ ([1-9]\d*)$/m);
  if (!match || symbol !== match[1] || match[3] === match[4] || !match.slice(3).every(id=>Number.isSafeInteger(+id))) return;
  const type = Object.entries(periods).find(([,label])=>label===match[2])?.[0];
  if (type) return '/filing-changes?' + new URLSearchParams({symbol,type,previous:match[3],current:match[4]});
}

export function readExcerpt(symbol: string, id: string | null, state: unknown) {
  const data = state as {filing?:{text?:unknown;caseId?:unknown}} | null;
  const text = data?.filing?.text;
  if (data?.filing?.caseId !== id || typeof text !== 'string' || text.length > 1100 || !comparisonLink(symbol,text)) return;
  return text;
}
