import { describe, expect, it } from 'vitest';
import { comparableRun, evidenceReason, isNavigableCode, navBasis, usableSnapshot } from '../src/utils/etfHoldings';

const clean = {
  holdings_as_of_date: '2026-09-30', source: 'eastmoney_f10', quality_issues: [],
  holding_count: 10, total_weight: .12,
};

describe('ETF reporting evidence', () => {
  it('never interprets a stock-market-value ratio as fund NAV', () => {
    expect(navBasis('eastmoney_f10')).toBe(true);
    expect(navBasis('akshare')).toBe(true);
    expect(navBasis('tushare')).toBe(false);
    expect(navBasis()).toBe(false);
  });
  it('does not join periods across mixed sources, interrupted coverage or legacy responses', () => {
    const latest = { ...clean, total_weight: 0 };
    expect(usableSnapshot(latest)).toBe(true);
    for (const period of [
      { ...clean, source: 'other' }, { ...clean, holding_count: 3 },
      { ...clean, quality_issues: ['mixed_sources'] }, { ...clean, quality_issues: undefined },
      { ...clean, total_weight: null }, { ...clean, source: null },
    ]) expect(comparableRun([latest, period, clean])).toEqual([latest]);
    expect(comparableRun([{ ...clean, quality_issues: ['excess_weight'] }, clean])).toEqual([]);
  });
  it('distinguishes missing checks and confirmed zero issues', () => {
    expect(evidenceReason([])).toBe('');
    expect(evidenceReason()).toBeTruthy();
    expect(evidenceReason(['mixed_sources', 'over_ten'])).toMatch(/多个来源.*十条/);
  });
  it('requires an exchange suffix rather than a share class for navigation', () => {
    expect(isNavigableCode('BRK.A')).toBe(false);
    expect(isNavigableCode('BRK.A.US')).toBe(true);
    expect(isNavigableCode('300750')).toBe(false);
  });
});
