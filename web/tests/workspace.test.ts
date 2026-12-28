import { describe, expect, it } from 'vitest';
import { menuRoutes } from '@/routes';
import { primary, workspaceGroups, relatedPath, taskFor } from '@/navigation';
import { analysisCodes } from '@/hooks/useAnalysisCodes';
import { filterPages } from '@/api/globalSearch';
import { closingQuote } from '@/utils/priceBars';

describe('workspace navigation', () => {
  it('has one home for each existing menu entry, including admin tools', () => {
    const paths = workspaceGroups.flatMap(group => group.tasks.flatMap(task => task.paths));
    expect(paths.sort()).toEqual(menuRoutes.map(route => route.path).sort());
    expect(primary.flatMap(g => g.tasks)).toHaveLength(13);
    expect(taskFor('/news/health')?.group.label).toBe('运维');
    expect(taskFor('/news/123')?.path).toBe('/news');
    expect(taskFor('/instruments/000333.SZ')?.path).toBe('/instruments');
    expect(taskFor('/etfs/510300.SH/holdings-history')?.path).toBe('/instruments');
    expect(filterPages('部署',false)).toEqual([]);
    expect(filterPages('部署',true)).toEqual(expect.arrayContaining([expect.objectContaining({path:'/admin/deployments'})]));
  });
  it('passes only comparable filters, excluding positions, drafts and private notes', () => {
    const q = new URLSearchParams('codes=AAA,BBB&weights=1,3&symbol=AAA&case=9&type=q3&current=5&thesis=private');
    expect(relatedPath('/correlation','/comparison',q)).toBe('/correlation?codes=AAA%2CBBB');
    expect(relatedPath('/research','/research-desk',q)).toBe('/research?symbol=AAA');
    expect(relatedPath('/research-desk','/research',q)).toBe('/research-desk');
    expect(relatedPath('/filing-changes','/cninfo-reports',q)).toBe('/filing-changes?symbol=AAA&type=q3');
    expect(relatedPath('/sec-filings','/cninfo-reports',q)).toBe('/sec-filings');
    expect(relatedPath('/scores','/screen',new URLSearchParams('market=A股&template_id=5'))).toBe('/scores?market=cn_a&template_id=5');
    expect(relatedPath('/screen','/scores',new URLSearchParams('market=us'))).toBe('/screen?market=US');
    expect(analysisCodes('aaa,AAA,000333.sz,BRK.B,../invalid,x?y, ,^GSPC')).toEqual(['AAA','000333.SZ','BRK.B','^GSPC']);
  });
});

describe('closing price and K-line adjustment', () => {
  const bar = (date:string, close:number, factor:number) => ({
    trade_date:date, close, open:close, high:close, low:close, volume:1000, adj_factor:factor,
  });
  const bars = [bar('2026-02-02',100,.5),bar('2026-02-03',51,1)];
  it('normalizes the older bar even when the latest factor is one', () => {
    expect(closingQuote(bars,true).dayChange).toBeCloseTo(.02);
    expect(closingQuote(bars,false).dayChange).toBeCloseTo(-.49);
    expect(bars[0].close).toBe(100);
  });
  it('skips incomplete bars and does not invent a zero return', () => {
    const quote = closingQuote([bars[0],bar('2026-02-03',NaN,1)],true);
    expect(quote.latestBar?.trade_date).toBe('2026-02-02');
    expect(quote.dayChange).toBeNull();
    expect(closingQuote([],true).latestBar).toBeUndefined();
  });
});

it('keeps a single outer width across every sibling set',async()=>{
  const {workspaceProfile}=await import('@/navigation');
  for(const group of workspaceGroups) for(const task of group.tasks){
    expect(new Set(task.paths.map(workspaceProfile)).size).toBe(1);
  }
  expect(workspaceProfile('/research-reports')).toBe(workspaceProfile('/agent-forum'));
});
