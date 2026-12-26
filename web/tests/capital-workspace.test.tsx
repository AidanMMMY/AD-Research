import { fireEvent, render, screen, cleanup } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { CapitalSwitch, capitalPath, sessionDate } from '@/pages/Capital';
import { relatedPath } from '@/navigation';
import { fundFlowApi } from '@/api/fundFlow';
import client from '@/api/client';

vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }));
afterEach(cleanup);

it('carries the trading session without leaking unrelated filters or release dates', () => {
  const query = new URLSearchParams('date=2026-12-25&tab=lhb&code=600000.SH&page=7');
  expect(relatedPath('/sector-rotation','/microstructure',query)).toBe('/sector-rotation?date=2026-12-25');
  expect(relatedPath('/microstructure','/fund-flow',query)).toBe('/microstructure?date=2026-12-25');
  query.set('tab','releases');
  expect(relatedPath('/fund-flow','/microstructure',query)).toBe('/fund-flow');
  expect(sessionDate('2026-02-30')).toBeUndefined();
  expect(capitalPath('microstructure','2026-12-25','lhb','600000.SH')).toBe('/microstructure?tab=lhb&date=2026-12-25&code=600000.SH');
});

it('queries both histories at the selected session, including the sector type',async () => {
  const get=vi.mocked(client.get);
  get.mockResolvedValue({data:{items:[]}});
  await fundFlowApi.individualHistory('600000.SH',7,'2025-10-31');
  expect(get).toHaveBeenCalledWith('/fund-flow/individual/600000.SH',{params:{days:7,as_of:'2025-10-31'}});
  expect(await fundFlowApi.sectorHistory({sector_type:'概念',trade_date:'2025-10-31',sector_name:'AI',main_net_inflow:0} as Parameters<typeof fundFlowApi.sectorHistory>[0])).toEqual([]);
  expect(get).toHaveBeenCalledWith('/fund-flow/sector/AI',{params:{days:30,as_of:'2025-10-31',sector_type:'概念'}});
});

it('exposes a selected view and native button actions',()=>{
  const select=vi.fn();
  render(<CapitalSwitch items={['signals','sector'].map(v=>[v,v] as const)} label="资金明细" active="signals" select={select}/>);
  expect(screen.getByRole('button',{pressed:true})).toHaveTextContent('signals');
  fireEvent.click(screen.getByRole('button',{pressed:false}));
  expect(select).toHaveBeenCalledWith('sector');
});
