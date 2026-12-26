import { describe, it, expect } from 'vitest';
import { commonPeriods, analyzeHoldings } from '../src/pages/HoldingsOverlap/calculate';

const holding = (holding_code: string, weight: number | null) => ({ holding_code, weight });
const a = { fund: 'a', holdings: [holding('600000.SH', .1), holding('600000', .09), holding('B', .1)], allocation: 1 };
const b = { fund: 'b', holdings: [holding('600000', .06), holding('C', .14)], allocation: 3 };

describe('ETF disclosed holdings', () => {
  it('uses only shared periods newest first', () => {
    expect(commonPeriods([['2026-09-30', '2026-06-30'], ['2026-06-30']])).toEqual(['2026-06-30']);
    expect(commonPeriods([['2026-09-30'], ['2026-06-30']])).toEqual([]);
  });
  it('does not inflate partial weights and does not double count duplicates', () => {
    const summary = analyzeHoldings([a,b])!;
    expect(summary.pairs[0].overlap).toBeCloseTo(.06);
    expect(summary.coverage).toBeCloseTo(.2);
    expect(summary.stocks.find(s => s.code === '600000')?.exposure).toBeCloseTo(.07);
    expect(summary.funds[0].skipped).toBe(1);
  });
  it('does not turn conflicting venue suffixes or share classes into overlap', () => {
    const result = analyzeHoldings([
      {...a, holdings:[holding('000001.SH', .2), holding('BRK.A', .1)]},
      {...b, holdings:[holding('000001.SZ', .2), holding('BRK.B', .1)]},
    ])!;
    expect(result.stocks).toHaveLength(4);
    expect(result.pairs[0].overlap).toBe(0);
  });
  it('rejects unusable weights and empty fund data', () => {
    expect(analyzeHoldings([a,{...b,allocation:0}])).toBeNull();
    expect(analyzeHoldings([a,{...b,holdings:[holding('C',null)]}])).toBeNull();
    expect(analyzeHoldings([a,{...b,holdings:[holding('C',.95),holding('D',.4)]}])).toBeNull();
  });
});
