import type { ScreenFilters } from '@/types/screen';

export const defaultFilters: ScreenFilters = { sort_by: 'composite_score', sort_order: 'desc' };
const numericFields = {
  rsi_min: 'RSI ≥', rsi_max: 'RSI ≤',
  sharpe_min: '夏普 ≥', sharpe_max: '夏普 ≤',
  volatility_min: '波动率 (%) ≥', volatility_max: '波动率 (%) ≤',
  return_1m_min: '1 月收益 (%) ≥', return_1m_max: '1 月收益 (%) ≤',
  return_3m_min: '3 月收益 (%) ≥', return_3m_max: '3 月收益 (%) ≤',
  return_1y_min: '1 年收益 (%) ≥', return_1y_max: '1 年收益 (%) ≤',
  max_drawdown_1y_min: '1 年回撤 (%) ≥', max_drawdown_1y_max: '1 年回撤 (%) ≤',
  score_min: '评分 ≥', score_max: '评分 ≤', template_id: '模板 #',
};

const sortFields = ['composite_score', 'rsi14', 'return_1m', 'return_3m', 'return_1y'];
const numericKeys = Object.keys(numericFields) as (keyof typeof numericFields)[];

export function readFilters(params: URLSearchParams): ScreenFilters {
  // The API applies a preset instead of all individual filters and ordering.
  const preset = params.get('preset');
  if (preset) return { preset };
  const filters = { ...defaultFilters };
  const sortBy = params.get('sort_by');
  if (sortBy && sortFields.includes(sortBy)) filters.sort_by = sortBy;
  if (params.get('sort_order') === 'asc') filters.sort_order = 'asc';
  for (const key of ['market', 'category'] as const) {
    const value = params.get(key)?.trim();
    if (value) filters[key] = value;
  }
  for (const key of numericKeys) {
    const raw = params.get(key)?.trim();
    if (raw && Number.isFinite(Number(raw))) filters[key] = Number(raw);
  }
  return filters;
}

export function filterParams(filters: ScreenFilters, page: number, limit: number) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value != null && value !== '') params.set(key, String(value));
  }
  params.set('page', String(page));
  params.set('limit', String(limit));
  return params;
}

export function describeFilters(filters: ScreenFilters) {
  const fields = [filters.market, filters.category, ...numericKeys.map(key =>
    filters[key] == null ? undefined : `${numericFields[key]} ${filters[key]}`)];
  return fields.filter(Boolean).join(' · ') || '全部标的';
}
