import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { hasCompanyAtlas } from '@/api/atlas';
import client from '@/api/client';
import InstrumentList from '@/pages/InstrumentList';
import InstrumentDetail from '@/pages/InstrumentDetail';

vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }));
vi.mock('@/hooks/useAIHelp', () => ({ useAIHelp: () => ({ open: vi.fn() }) }));
vi.mock('@/components/ScoreRadar', () => ({ default: () => null }));
vi.mock('@/components/TypeAwareModules', () => ({ default: () => null }));
vi.mock('@/components/NewsListPanel', () => ({ default: () => null }));

const stock = { code: '600000.SH', name: '测试公司', market: 'A股', instrument_type: 'STOCK', status: 'active' };
const usStock = { ...stock, market: 'US', code: 'ABC.US' };
const etf = { ...stock, code: '510300.SH', name: '测试基金', instrument_type: 'ETF' };
const blank = { ...stock, business: null, signals: [], depth: [], as_of: '2026-12-29T19:30:00Z' };
const atlas = {
  ...blank, industry: '行业甲', sector: '板块乙', listed: '2000-01-02',
  business: { text: '仪器制造', label: '资料采集日', date: '2026-03-30', url: null },
  depth: [
    { title: '测试年报', basis: 'verified', detail: '已核对的原始数字', limit: '不含海外业务', date: '2026-03-29',
      label: '测试年报第 2 页', url: 'https://example.org/annual.pdf#page=2' },
    { title: '季度报告', basis: 'directory', detail: '请查原文', limit: '收入未知', label: '目录',
      date: '2026-10-28', url: 'javascript:alert(1)' },
  ],
  signals: [{ id: 1234, title: '线索样本', source: '测试来源', basis: '标题提及', date: '2026-12-29T18:15:00Z' }],
};

function NewsReturn() {
  const { state } = useLocation();
  const navigate = useNavigate();
  return <button onClick={() => navigate(-1)}>{state.fromList}</button>;
}

function show(initial: string, responses: unknown[] = [atlas]) {
  const requests: string[] = [];
  vi.mocked(client.get).mockImplementation(async path => {
    if (path.startsWith('/company-atlas/')) {
      requests.push(path);
      const data = responses.shift();
      if (!data) throw new Error('offline');
      return { data };
    }
    if (path === '/etfs') return { data: { items: [stock, etf], total: 2 } };
    if (path === '/etfs/markets/list') return { data: { markets: ['A股'] } };
    if (path === '/etfs/' + stock.code) return { data: stock };
    if (path === '/etfs/' + usStock.code) return { data: usStock };
    if (path === '/etfs/' + etf.code) return { data: etf };
    if (path.endsWith('/history')) return { data: { items: [] } };
    if (path.startsWith('/favorites') || path === '/scores/templates') return { data: [] };
    throw new Error(path);
  });
  const clientState = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={clientState}>
    <MemoryRouter initialEntries={[initial]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Routes>
        <Route path="/instruments" element={<InstrumentList />} />
        <Route path="/instruments/:code" element={<InstrumentDetail />} />
        <Route path="/news/:id" element={<NewsReturn />} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>);
  return requests;
}

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({
    matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
  }));
  const getStyle = window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle', (element: Element) => getStyle(element));
});

afterEach(() => {
  cleanup();
  window.history.replaceState(null, '');
  sessionStorage.clear();
  vi.unstubAllGlobals();
});

it('offers stock entries only for active mainland SH/SZ and US', () => {
  expect(hasCompanyAtlas(stock)).toBe(true);
  expect(hasCompanyAtlas({ ...stock, market: 'US', code: 'ABC.US' })).toBe(true);
  expect(hasCompanyAtlas({ ...stock, code: '000001.SZ' })).toBe(true);
  for (const i of [undefined, etf, { ...stock, status: 'delisted' }, { ...stock, code: '812345.BJ' },
    { ...stock, market: 'HK' }, { ...stock, market: 'US' }, { ...stock, status: 'ACTIVE' }]) expect(hasCompanyAtlas(i)).toBe(false);
});

it('opens one atlas on demand, distinguishes disclosures, and returns from a news lead', async () => {
  const requests = show('/instruments?q=测试');
  const link = await screen.findByRole('link', { name: '测试公司 公司百科' });
  expect(screen.queryByText('测试基金 公司百科')).not.toBeInTheDocument();
  expect(requests).toHaveLength(0);
  fireEvent.click(link);
  await screen.findByText('仪器制造');
  expect(requests).toEqual(['/company-atlas/600000.SH']);
  expect(screen.getByRole('tab', { name: '公司百科' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByRole('heading', { name: '主营业务' })).toBeInTheDocument();
  expect(screen.getByRole('link', { name: /核对原件/ })).toHaveAttribute('href', atlas.depth[0].url);
  expect(screen.getByText('已核对')).toBeInTheDocument();
  expect(screen.getByText('仅目录')).toBeInTheDocument();
  expect(screen.getByText('收入未知')).toBeInTheDocument();
  expect(document.querySelectorAll('.atlas-depth a')).toHaveLength(1);
  expect(document.querySelector('.atlas-depth a')).toHaveAttribute('href', atlas.depth[0].url);
  expect(screen.getByText('2026-12-30 02:15')).toBeInTheDocument();
  const signal = screen.getByRole('link', { name: /线索样本/ });
  expect(signal).toHaveAttribute('href', '/news/1234');
  fireEvent.click(signal);
  fireEvent.click(await screen.findByText('/instruments/600000.SH?tab=atlas'));
  await waitFor(() => expect(screen.getByRole('link', { name: /线索样本/ })).toHaveFocus());
  expect(requests).toHaveLength(1);
});

it('never requests an atlas via an unsupported ETF deep link', async () => {
  const requests = show('/instruments/510300.SH?tab=atlas');
  expect(await screen.findByRole('tab', { name: '行情' })).toHaveAttribute('aria-selected', 'true');
  expect(screen.queryByRole('tab', { name: '公司百科' })).toBeNull();
  expect(requests).toHaveLength(0);
});

it('isolates an incorrect code and retries manually without inventing missing business or coverage', async () => {
  const requests = show('/instruments/600000.SH?tab=atlas', [{ ...atlas, code: 'OTHER.US' }, blank]);
  await screen.findByText('公司百科加载失败');
  expect(screen.queryByText('仪器制造')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /重\s*试/ }));
  await screen.findByText(/暂无可核实的主营描述/);
  expect(screen.getByText(/暂无可展示的披露材料/)).toBeInTheDocument();
  expect(screen.getByText(/暂无符合核对条件的关联资讯/)).toBeInTheDocument();
  expect(requests).toHaveLength(2);
});

it('retains the entire long profile and shows recurring directory caveats once', async () => {
  const text = 'An English sentence about industrial automation. '.repeat(18) + 'End of profile.';
  show('/instruments/600000.SH?tab=atlas', [{ ...atlas, business: { ...atlas.business, text },
    depth: [atlas.depth[1], { ...atlas.depth[1], title: '半年度报告' }] }]);
  fireEvent.click(await screen.findByText('展开其余描述'));
  expect(document.querySelector('.atlas-business details')).toHaveAttribute('open');
  expect(Array.from(document.querySelectorAll('.atlas-business p'), el => el.textContent).join('')).toBe(text);
  expect(screen.getAllByText('仅目录')).toHaveLength(2);
  expect(screen.getAllByText('收入未知')).toHaveLength(1);
});

it('labels Wikidata as an external lead, separate from issuer disclosures', async () => {
  const business = { text: 'An industrial company', label: 'Wikidata · 资料日期',
    date: '2026-12-01', url: 'https://www.wikidata.org/wiki/Q1' };
  show('/instruments/ABC.US?tab=atlas', [{ ...blank, ...usStock, business }]);
  await screen.findByRole('heading', { name: '业务线索' });
  expect(screen.queryByRole('heading', { name: '主营业务' })).toBeNull();
  expect(screen.queryByRole('link', { name: /核对原件/ })).toBeNull();
  expect(screen.getByRole('link', { name: /查看来源/ })).toHaveAttribute('href', business.url);
  expect(screen.getByText(/公开资料仅作线索/)).toBeInTheDocument();
});
