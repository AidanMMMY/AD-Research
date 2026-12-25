import { normalizeAggregateRows } from '@/api/research';
import { describe, expect, it } from 'vitest';
import { listingPhase, ipoFunds, shanghaiDate, relativeHeat, breadth, numericOrder, relativeMove } from '../src/utils/market';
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

it('uses Shanghai dates and preserves funds in 亿元', () => {
  const today = shanghaiDate(new Date('2026-12-24T16:15:00Z'));
  expect(today).toBe('2026-12-25');
  expect(listingPhase({issue_date:'2026-06-01',list_date:null},today)).toBe('上市日待核');
  expect(listingPhase({issue_date:'2026-12-31',list_date:null},today)).toBe('计划发行');
  expect(ipoFunds(7.32)).toBe('7.32 亿元');
  expect(ipoFunds(0)).toBe('待核');
});

it('does not rank partial zeros or compare raw scores across regions', () => {
  const base = {source:'baidu', region:'CN', trade_date:'2026-12-21', value:0, is_partial:true};
  expect(relativeHeat([base]).lines).toEqual([]);
  const a = {...base, is_partial:false, value:15};
  const chart = relativeHeat([a,{...a, region:'HK',value:3},
    {...a, trade_date:'2026-12-23',value:30}, {...base,trade_date:'2026-12-24',value:90}]);
  expect(chart.lines).toEqual([
    {name:'baidu · CN',data:[50,null,100,null]},
    {name:'baidu · HK',data:[100,null,null,null]},
  ]);
});

it('keeps the backend instrument code for search and navigation', () => {
  const base = {count:2,avg_score:0,label:'neutral' as const,bull:1,bear:1,neutral:0,sparkline:[]};
  const rows = normalizeAggregateRows([{...base, instrument_code:'GOOGL.US'}, {...base, symbol:'TM.US'}, base]);
  expect(rows.map(row => row.symbol)).toEqual(['GOOGL.US','TM.US']);
});
