import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import client from '@/api/client';
import MetalCurve from '@/components/MetalCurve';

vi.mock('@/components/CommodityInquiry', () => ({default: () => null}));
vi.mock('@/api/client', () => ({default: {get: vi.fn()}}));
afterEach(() => { cleanup(); vi.mocked(client.get).mockReset(); });

function Current() { return <output>{useLocation().search}</output>; }
function show(code = 'AL0') {
  render(<MemoryRouter initialEntries={['/futures?contract='+code+'&metalAsOf=2026-03-30']}>
    <QueryClientProvider client={new QueryClient()}>
      <MetalCurve code={code} date="2026-12-30"/><Current/>
    </QueryClientProvider>
  </MemoryRouter>);
}
const empty = {code:'AL0',trade_date:'2026-12-30',sources:{},months:[],matched:[]};

it('separates alternate mappings from same-day spreads and missing warrants', async () => {
  vi.mocked(client.get).mockResolvedValue({data:{...empty,matched:['AL2703.SHF'],mapped:'AL2702.SHF',
    sources:{fut_daily:{versions:1,observed:'2026-12-31T05:10:01Z'}},
    months:[{ts_code:'AL2701.SHF',settle:18400},{ts_code:'AL2702.SHF',settle:18000}]}});
  show();
  expect(await screen.findByText('+400')).toBeTruthy();
  expect(screen.getByText(/指向不同月份/)).toBeTruthy();
  expect(screen.getByText(/基差暂不可比/)).toBeTruthy();
  expect(screen.queryByText(/个仓库/)).toBeNull();
});

it('links an earlier receipt without replacing today’s data or keeping a stale replay', async () => {
  vi.mocked(client.get).mockResolvedValue({data:{...empty,previous:'2026-12-29'}});
  show();
  fireEvent.click(await screen.findByRole('button',{name:/查看上次/}));
  expect(screen.getByRole('status').textContent).toBe('?contract=AL0&date=2026-12-29&span=ALL');
});

it('refuses mismatched evidence and does not auto-retry', async () => {
  vi.mocked(client.get).mockResolvedValue({data:{...empty,code:'CU0'}});
  show();
  expect(await screen.findByRole('alert')).toBeTruthy();
  expect(client.get).toHaveBeenCalledTimes(1);
});

it('does not request other products', () => {
  show('SC0');
  expect(client.get).not.toHaveBeenCalled();
});
