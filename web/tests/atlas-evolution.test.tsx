import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import client from '@/api/client';
import CompanyAtlas from '@/pages/InstrumentDetail/CompanyAtlas';

vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }));
vi.mock('@/components/NewsCard', () => ({ SOURCE_LABELS: {} }));

const url = 'https://static.cninfo.com.cn/finalpage/2026-04-29/1225240548.PDF';
const filing = {
  announcement: '1225240548', title: '华峰测控2026年一季度报告', period: '2026 一季报',
  published: '2026-04-29', recorded_at: '2026-07-13T17:00:00Z', available_on: '2026-07-14',
  extracted_at: null, edition: 'filing', url, fact: '同比增减额 · 测试字段',
  pages: [{ label: '利润表第 8–9 页', url: url + '#page=8' }],
};
const snapshot = {
  code: '688200.SH', as_of: '2026-12-31T01:01:01Z', depth: [], signals: [],
  business: { text: '今日的业务说明', label: '样本' },
  timeline: {
    start: '2025-01-01', historical: false, as_of: '2026-12-31T09:01:01+08:00',
    events: [filing, { ...filing, fact: null, announcement: '2', edition: 'revision', pages: [], url: 'javascript:invalid' },
      { ...filing, fact: null, announcement: '3', pages: [], url: null },
      { ...filing, fact: null, announcement: '4', period: '2025 年报', pages: [], url: null }],
  },
};
const at = '2026-09-01';
function Path() { return <output aria-label="本页地址">{useLocation().search}</output>; }
function open(day = '') {
  const page = '/instruments/688200.SH?tab=atlas&template_id=42' + (day ? '&timeline_at=' + day : '');
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <MemoryRouter initialEntries={[page]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Path /><CompanyAtlas code="688200.SH" />
    </MemoryRouter>
  </QueryClientProvider>);
}
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('retains tab and template, filters on the server and returns to current without mixing contexts', async () => {
  vi.mocked(client.get).mockResolvedValueOnce({ data: snapshot }).mockResolvedValueOnce({
    data: { ...snapshot, timeline: { events: [], historical: true, start: '2024-10-01', as_of: at+'T23:59:59+08:00' } },
  });
  open();
  expect(await screen.findByText(/同比增减额/)).toBeInTheDocument();
  expect(screen.getByText('修订或更正')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: /利润表/ })).toHaveAttribute('href', url+'#page=8');
  expect(screen.getAllByRole('link')).toHaveLength(1);
  fireEvent.click(screen.getByText(/更早披露/));
  expect(screen.getByText('2025 年报')).toBeVisible();
  fireEvent.click(screen.getAllByText('入库 2026-07-14')[0]);
  expect(screen.getAllByText('首次入库 2026-07-14 01:00:00')[0]).toBeVisible();
  fireEvent.change(screen.getByLabelText('时间线回看日期'), { target: { value: at } });
  fireEvent.click(screen.getByRole('button', { name: '按日回看' }));
  expect(await screen.findByText(/页首行情仍为当前数据/)).toBeInTheDocument();
  expect(screen.getByText(/尚无同时满足/)).toBeInTheDocument();
  expect(screen.queryByText('今日的业务说明')).toBeNull();
  expect(screen.queryByText(/同比增减额/)).toBeNull();
  expect(screen.getByLabelText('本页地址')).toHaveTextContent('?tab=atlas&template_id=42&timeline_at='+at);
  expect(vi.mocked(client.get).mock.calls[1][1]?.params).toEqual({ timeline_at: at });
  fireEvent.click(screen.getByRole('button', { name: '返回当前' }));
  expect(await screen.findByText('今日的业务说明')).toBeVisible();
  expect(client.get).toHaveBeenCalledTimes(2);
});

it('does not show current data on a historical deep link with an incorrect response', async () => {
  vi.mocked(client.get).mockResolvedValueOnce({ data: snapshot });
  open(at);
  expect(await screen.findByText('披露时间线加载失败')).toBeInTheDocument();
  expect(screen.queryByText('今日的业务说明')).toBeNull();
  expect(screen.getByRole('button', { name: '返回当前' })).toBeInTheDocument();
});
