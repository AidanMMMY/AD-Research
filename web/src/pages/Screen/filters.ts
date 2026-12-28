import type { ScreenFilters, ScreenPreset } from '@/types/screen';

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

export const sortLabels: Record<string, string> = {
  composite_score: '评分', rsi14: 'RSI', sharpe_1y: '夏普', volatility_20d: '波动率',
  return_1m: '1 月收益', return_3m: '3 月收益', return_1y: '1 年收益',
};
const sortFields = Object.keys(sortLabels);
const numericKeys = Object.keys(numericFields) as (keyof typeof numericFields)[];

// PresetItem carries the actual thresholds and ordering. Never silently drop a
// constraint if an older server omits metadata or adds an unsupported field.
export function expandPreset(preset?: ScreenPreset & {
  filters?: Record<string, unknown>;
  sort_by?: string;
  sort_order?: string;
}): ScreenFilters | undefined {
  if (!preset?.filters || !preset.sort_by || !sortFields.includes(preset.sort_by) ||
    (preset.sort_order !== 'asc' && preset.sort_order !== 'desc')) return;
  const entries = Object.entries(preset.filters);
  if (!entries.length) return;
  const params = new URLSearchParams({ sort_by: preset.sort_by, sort_order: preset.sort_order });
  for (const [key, value] of entries) {
    if (key === 'market' || key === 'category') {
      if (typeof value !== 'string' || !value.trim()) return;
    } else if (!Object.prototype.hasOwnProperty.call(numericFields, key) || !Number.isFinite(value)) return;
    params.set(key, String(value));
  }
  return readFilters(params);
}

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
