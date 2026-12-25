import type { InstrumentFilterParams, InstrumentInfo } from '@/types/instrument';

export const types = { STOCK: '股票', ETF: 'ETF', CRYPTO: '加密货币' };
export const markets: Record<string, string> = { US: '美股', HK: '港股', JP: '日股', CRYPTO: '加密货币' };
export const labels = {
  category: '分类', sector: '板块', industry: '行业', sub_category: '细分分类',
  listing_market: '上市地', board: '上市板块', exchange: '交易所', country: '国家或地区',
  currency: '币种', manager: '管理公司', underlying_index: '跟踪指数', is_qdii: 'QDII',
  min_fund_size: '最小规模', max_fund_size: '最大规模',
};
export type Key = keyof typeof labels;

// A dropdown portal can bubble through its React row without belonging to the row's DOM.
export function isRowClick(row: HTMLElement, target: EventTarget) {
  return target instanceof Element && row.contains(target)
    && !target.closest('button,a,.lib-actions,.lib-flag');
}
export const advanced = Object.keys(labels) as Key[];
export const sortLabels: Record<string, string> = {
  date: '交易日', close: '收盘价', change: '涨跌幅', size: '规模 / 市值', code: '代码',
};
export function currencySortNote(sort?: string, type?: string) {
  const key = sort?.replace(/^-/, '');
  if (key === 'close') return '收盘价按原币数值排序，未换汇';
  if (key !== 'size') return '';
  return type ? '规模或市值按原币数值排序，未换汇' : '基金规模与股票市值按原币数值混排，未换汇';
}

const amount = (v: string | null) => v?.trim() && Number.isFinite(+v) && +v >= 0 ? +v : undefined;

export function parseLibrary(query: URLSearchParams): InstrumentFilterParams {
  const get = (key: string) => query.get(key)?.trim() || undefined;
  const sort = get('sort');
  const page = Number(get('page'));
  const limit = Number(get('limit'));
  const flags = Object.fromEntries(advanced.map(k => [k, get(k)]));
  return {
    ...flags,
    search: get('q'), market: get('market'), instrument_type: get('type')?.toUpperCase(),
    status: get('status'), with_quotes: true,
    is_qdii: ['true', 'false'].includes(get('is_qdii') ?? '') ? get('is_qdii') === 'true' : undefined,
    min_fund_size: amount(query.get('min_fund_size')), max_fund_size: amount(query.get('max_fund_size')),
    sort: sort && Object.keys(sortLabels).includes(sort.replace(/^-/, '')) ? sort : undefined,
    page: Number.isSafeInteger(page) && page > 0 && page < 1e7 ? page : 1,
    page_size: [25, 50, 100].includes(limit) ? limit : 50,
  };
}

export function price(value?: number | null) {
  if (value == null) return '—';
  return value.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 4 });
}

export function percent(value?: number | null) {
  if (value == null) return '—';
  const num = Number(value.toFixed(2));
  return (num > 0 ? '+' : '') + num.toFixed(2) + '%';
}

export function sizeLabel(item: InstrumentInfo) {
  const v = item.market_cap ?? item.fund_size;
  if (v == null) return '—';
  if (v >= 1e12) return (v / 1e12).toFixed(2) + '万亿';
  if (v >= 1e8) return (v / 1e8).toFixed(2) + '亿';
  if (v >= 1e4) return (v / 1e4).toFixed(1) + '万';
  return item.instrument_type === 'ETF' ? '待核' : price(v);
}

export function peerOf(item: InstrumentInfo) {
  const fields = item.instrument_type === 'ETF'
    ? ['underlying_index', 'sub_category', 'category'] as const
    : ['industry', 'sector', 'category'] as const;
  const key = fields.find(k => item[k]?.trim());
  return key ? { key, value: item[key]! } : null;
}
