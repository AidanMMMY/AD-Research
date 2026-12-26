/**
 * ETF 持仓共享工具函数（2026-07-27 独立页 → 详情页合并）。
 *
 * 原本散落在 ``pages/EtfHoldingsHistory/index.tsx`` 的纯函数，现在由
 * 深链页 (EtfHoldingsHistory) 与详情页持仓模块 (EtfHoldingsAnalytics)
 * 共用，避免两处实现漂移。
 */
import type { ETFHoldingSnapshot } from '@/types/instrument';
import { NULL_PLACEHOLDER } from '@/utils/format';

/** Format a weight as a percent string (decimal → %). */
export function fmtWeight(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined) return NULL_PLACEHOLDER;
  return `${(v * 100).toFixed(digits)}%`;
}

/** Compact human-readable number (e.g. 12_345_678 → 1234.57万). */
export function fmtShares(v: number | null | undefined): string {
  if (v === null || v === undefined) return NULL_PLACEHOLDER;
  if (Math.abs(v) >= 1e8) return `${(v / 1e8).toFixed(2)} 亿`;
  if (Math.abs(v) >= 1e4) return `${(v / 1e4).toFixed(2)} 万`;
  return v.toFixed(0);
}

export function isNavigableCode(code: string): boolean {
  return /\.(SH|SZ|BJ|HK|US|JP)$/i.test(code);
}

const reasons: Record<string, string> = {
  mixed_sources: '同一期混有多个来源', unknown_source: '来源未确认', source_change: '两期来源不同',
  date_conflict: '报告期与快照日期不一致', undated: '报告期未知', missing_period: '缺少一期记录',
  invalid_order: '日期顺序不正确', ambiguous_codes: '证券代码可能重复或口径不一',
  over_ten: '记录超过十条', under_ten: '记录不足十条', missing_weight: '部分权重缺失',
  invalid_weight: '存在异常权重', excess_weight: '权重合计异常',
};

export function evidenceReason(issues?: string[]) {
  if (!issues) return '尚未取得核验结果';
  return issues.map(issue => reasons[issue] ?? '口径待核对').join('、');
}

export function holdingSource(source?: string | null) {
  if (source === 'eastmoney_f10') return '东方财富 F10';
  if (source === 'tushare') return 'Tushare';
  return source && source !== 'unknown' ? source : '来源未知';
}

export function navBasis(source?: string | null) {
  return source === 'eastmoney_f10' || source === 'akshare';
}

export function holdingBasis(source?: string | null) {
  if (navBasis(source)) return '占基金净值';
  if (source === 'tushare') return '占股票市值比，不能视为基金净值占比';
  return '分母待核对';
}

export function usableSnapshot(item?: ETFHoldingSnapshot) {
  return !!item?.source && item.holding_count === 10 && item.quality_issues?.length === 0
    && typeof item.total_weight === 'number' && Number.isFinite(item.total_weight);
}

/** Don't bridge an unusable period or splice providers into a continuous trend. */
export function comparableRun(items: ETFHoldingSnapshot[]) {
  const end = items.findIndex(item => !usableSnapshot(item) || item.source !== items[0].source);
  return end < 0 ? items : items.slice(0, end);
}
