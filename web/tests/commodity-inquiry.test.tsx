import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useSearchParams } from 'react-router-dom';
import client from '@/api/client';
import CommodityInquiry from '@/components/CommodityInquiry';
import { commodityDraft, commodityReference } from '@/components/commodityEvidence';
import ResearchDesk from '@/pages/ResearchDesk';

vi.mock('@/api/client', () => ({default: {get: vi.fn(), request: vi.fn()}}));
beforeEach(() => {
  const style = window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle', (e: Element) => style(e));
});
afterEach(() => { cleanup(); vi.resetAllMocks(); vi.unstubAllGlobals(); });

function Detail() {
  const [params] = useSearchParams();
  return <CommodityInquiry code={params.get('contract')!} date={params.get('date') ?? undefined} />;
}

function Desk() {
  const [params] = useSearchParams();
  return <div data-case={params.get('case_code')}><ResearchDesk /></div>;
}

function mount(query: string) {
  let cases: unknown[] = [];
  vi.mocked(client.get).mockImplementation(async url => {
    if (url !== '/research-desk') throw Error('unexpected request');
    return { data: { cases, today: '2026-12-31', incoming: [] } };
  });
  vi.mocked(client.request).mockImplementation(async config => {
    cases = [{ ...config.data, id: 9, version: 1, created_on: '2026-12-31', reviews: [], shared: [] }];
    return { data: { id: 9 } };
  });
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={['/futures?' + query]}
    future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
    <Routes>
      <Route path="/futures" element={<Detail />} />
      <Route path="/research-desk" element={<Desk />} />
    </Routes>
  </MemoryRouter></QueryClientProvider>);
}

it.each(['contract=AL0&date=2026-03-28', 'contract=AL0&date=2026-02-31',
  'contract=CU0&date=2025-12-31', 'contract=CU0&date=2026-04-30&metalAsOf=2026-08-20'])(
  'fails closed on missing samples and unavailable cutoffs %s', query => {
    mount(query);
    expect(screen.getByRole('status')).toHaveTextContent(/暂无|不符/);
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.queryByText(/94%|34.04%/)).toBeNull();
    expect(client.get).not.toHaveBeenCalled();
  });

it('never attaches the aluminum trial to alumina or another product', () => {
  mount('contract=AO0');
  expect(screen.queryByRole('region')).toBeNull();
});

it('separates company stock, sales and margin and returns to the chosen sample on cancel', async () => {
  mount('contract=AL0&date=2026-12-30');
  expect(screen.getByText(/34.04%/)).toHaveTextContent('19.02 个百分点');
  expect(screen.getByRole('link', {name:/电解铝毛利/})).toHaveAttribute('href',
    'https://static.cninfo.com.cn/finalpage/2026-08-28/1225522152.PDF#page=21');
  fireEvent.click(screen.getByRole('button', {name:'截至 2026-03-30'}));
  expect(screen.getByText(/59.14%/)).toHaveTextContent('33.62%');
  expect(screen.getByText(/323.44/)).toHaveTextContent('4.31 万吨');
  expect(screen.queryByText(/34.04%/)).toBeNull();
  expect(client.get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText(/起草云铝股份/));
  expect(await screen.findByLabelText('标的代码')).toHaveValue('000807.SZ');
  expect(screen.getByLabelText('标的代码')).toHaveAttribute('readonly');
  expect((screen.getByLabelText('我的判断') as HTMLTextAreaElement).value).not.toContain('半年报');
  fireEvent.click(screen.getByRole('button', {name:/取\s*消/}));
  expect(await screen.findByText(/起草云铝股份/)).toBeVisible();
  await waitFor(() => expect(screen.getByRole('region', {name:'产业链研究'})).toHaveFocus());
  expect(screen.queryByText(/34.04%/)).toBeNull();
  expect(client.request).not.toHaveBeenCalled();
});

it('keeps copper plans distinct from shipments, writes only on confirmation and reopens sources', async () => {
  mount('contract=CU0&date=2026-12-30');
  expect(screen.getByText(/3,185/)).toHaveTextContent('同比增长 94%');
  expect(screen.getByText(/计划在越南/)).toHaveTextContent('3 万吨');
  expect(screen.getByRole('status')).toHaveTextContent('未核实新增订单');
  fireEvent.click(screen.getByText(/起草金田股份/));
  const thesis = await screen.findByLabelText('我的判断') as HTMLTextAreaElement;
  const edited = '个人判断 · ' + thesis.value;
  fireEvent.change(thesis, {target:{value:edited}});
  expect(client.request).not.toHaveBeenCalled();
  fireEvent.submit(document.querySelector('.rd-form')!);
  await waitFor(() => expect(client.request).toHaveBeenCalledWith({
    method:'post', url:'/research-desk/cases', data:expect.objectContaining({symbol:'601609.SH',thesis:edited}),
  }));
  expect(await screen.findByText(/回看当期商品研究/)).toHaveAttribute('href',
    '/futures?contract=CU0&date=2026-08-20&span=ALL#commodity-inquiry');
  expect(screen.getByText(/算力出货 第 14 页/)).toHaveAttribute('href',
    'https://static.cninfo.com.cn/finalpage/2026-08-19/1225479837.PDF#page=14');
  await waitFor(() => expect(document.querySelector('[data-case]')).toHaveAttribute('data-case','601609.SH'));
  fireEvent.click(screen.getByText('核对证据'));
  expect(await screen.findByRole('radio',{name:'证据不足'})).toBeChecked();
  expect(client.request).toHaveBeenCalledTimes(1);
});

it('rejects ambiguous drafts, arbitrary destinations, wrong issuers and modified citations', () => {
  const args = 'symbol=000807.SZ&question=AL0&metalAsOf=2026-03-30';
  const parse = (q: string) => commodityDraft('000807.SZ', new URLSearchParams(q));
  const draft = parse(args)!;
  expect(draft.filings).toHaveLength(1);
  expect(commodityReference('601609.SH', draft.thesis)).toBeUndefined();
  expect(commodityReference('000807.SZ', draft.thesis.replace('1225043142','1225000000'))).toBeUndefined();
  expect(parse(args.replace('AL0','CU0'))).toBeUndefined();
  expect(parse(args.replace('03-30','02-01'))).toBeUndefined();
  for (const extra of ['symbol=000807.SZ','track=1','case=1','report=1','metalAsOf=2026-08-31','url=//invalid']) {
    expect(parse(args + '&' + extra)).toBeUndefined();
  }
});
