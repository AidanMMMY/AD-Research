import { describe, expect, it } from 'vitest';
import { breadth, numericOrder, relativeMove } from '../src/utils/market';
import { marketParams } from '../src/hooks/useMarketQuery';

describe('market sample semantics', () => {
  it('keeps missing separate from unchanged and handles no observations', () => {
    expect(breadth([2, -1, NaN, 0, null, undefined])).toEqual({total:6, measured:3, up:1, down:1, flat:1});
    expect(breadth([null]).measured).toBe(0);
  });
  it('puts missing observations last in both directions', () => {
    const v = [null,2,0,-3];
    expect(v.sort((a,b) => numericOrder(a,b))).toEqual([2,0,-3,null]);
    expect(v.sort((a,b) => numericOrder(a,b,true))).toEqual([-3,0,2,null]);
  });
  it('distinguishes the closing price from settlement using prior settlement', () => {
    expect(relativeMove('108','100')).toBe(8);
    expect(relativeMove('98','100')).toBe(-2);
    for (const v of [null, 0, 'bad']) expect(relativeMove(100,v)).toBeNull();
    expect(relativeMove(null,'100')).toBeNull();
  });
  it('updates dependent fields together without discarding unrelated deep links', () => {
    const p = new URLSearchParams('page=8&date=2026-12-24&tab=etf');
    expect(marketParams(p,{page:null, tab:'sector'}).toString()).toBe('date=2026-12-24&tab=sector');
    expect(p.get('page')).toBe('8');
  });
});
