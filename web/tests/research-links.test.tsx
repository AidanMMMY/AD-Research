import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import Screen from '@/pages/Screen';
import InstrumentDetail from '@/pages/InstrumentDetail';
import ScoreRanking from '@/pages/ScoreRanking';
import { useAuthStore } from '@/stores/auth';
import client from '@/api/client';

vi.mock('@/components/ScoreRadar', () => ({ default: () => null }));
vi.mock('@/components/TypeAwareModules', () => ({ default: () => null }));
vi.mock('@/components/NewsListPanel', () => ({ default: () => null }));
vi.mock('@/hooks/useAIHelp', () => ({ useAIHelp: () => ({ open: vi.fn() }) }));
vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }));

const requests: Record<string, unknown>[] = [];
let additionalScores = 0;
const score = {
  etf_code: 'AAA', etf_name: 'Alpha', market: 'US', trade_date: '2026-12-16',
  composite_score: 76, rank_overall: 1, rank_overall_original: 87,
};
beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({
    matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
  }));
  const getStyle = window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle', (element: Element) => getStyle(element));
  additionalScores = 0;
  requests.length = 0;
  useAuthStore.setState({ user: { id: 1, username: 'one', role: 'user' } });
  vi.mocked(client.get).mockImplementation(async (path, config) => {
    if (path === '/screen') {
      requests.push(config?.params);
      return { data: { items: [], count: 0 } };
    }
    if (path === '/screen/categories') return { data: { categories: [] } };
    if (path === '/screen/presets') return { data: { presets: [] } };
    if (path === '/etfs/markets/list') return { data: { markets: ['US'] } };
    if (path === '/scores/templates') return { data: [
      { id: 1, name: '均衡', is_default: true, weights: {} },
      { id: 2, name: '动量', is_default: false, weights: {} },
    ] };
    if (path === '/scores') {
      requests.push(config?.params);
      return { data: { template_id: config?.params?.template_id ?? 1,
        total: 2 + additionalScores, items: [score, { ...score, etf_code: 'BBB', rank_overall: 2, rank_overall_original: null },
          ...Array.from({ length: additionalScores }, (_, i) => ({
            ...score, etf_code: `X${i + 3}`, rank_overall: i + 3, rank_overall_original: 99 + i,
          }))] } };
    }
    if (path === '/etfs/AAA') return { data: { code: 'AAA', name: 'Alpha', market: 'US' } };
    if (path === '/scores/AAA') {
      requests.push(config?.params);
      return { data: { ...score, rank_overall: 87, rank_overall_original: null } };
    }
    if (path === '/market-data/AAA/history') return { data: { items: [] } };
    if (path === '/indicators/AAA') return { data: {} };
    if (path.includes('/sparkline')) return { data: { points: [] } };
    throw new Error(path);
  });
});

afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.unstubAllGlobals();
});

function Location() {
  const location = useLocation();
  const navigate = useNavigate();
  return <button onClick={() => navigate(-1)}>{location.pathname + location.search}</button>;
}
function page(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <div className="app-layout__content">
      <Location />
      <Routes>
        <Route path="/screen" element={<Screen />} />
        <Route path="/scores" element={<ScoreRanking />} />
        <Route path="/instruments/:code" element={<InstrumentDetail />} />
      </Routes>
      </div>
    </MemoryRouter>
  </QueryClientProvider>);
}

it('uses only explicit screen parameters, including the first request, until the user opts in', async () => {
  const initial = page('/screen');
  fireEvent.change(screen.getByLabelText('评分最小'), { target: { value: '95' } });
  await waitFor(() => expect(requests.at(-1)).toMatchObject({ score_min: 95 }));
  initial.unmount();
  requests.length = 0;
  page('/screen?market=US&category=ETF');
  await screen.findByText('暂无筛选结果');
  expect(requests).toEqual([{ market: 'US', category: 'ETF', limit: 50, offset: 0,
    sort_by: 'composite_score', sort_order: 'desc' }]);
  expect(screen.getByText('/screen?market=US&category=ETF')).toBeInTheDocument();
  fireEvent.click(screen.getByText('沿用上次条件'));
  await waitFor(() => expect(requests.at(-1)).toMatchObject({ score_min: 95 }));
});

it('never reuses a prior user’s saved score threshold', async () => {
  const initial = page('/screen');
  fireEvent.change(screen.getByLabelText('评分最小'), { target: { value: '95' } });
  await waitFor(() => expect(requests.at(-1)).toMatchObject({ score_min: 95 }));
  initial.unmount();
  requests.length = 0;
  useAuthStore.setState({ user: { id: 2, username: 'two', role: 'user' } });
  page('/screen');
  await screen.findByText('暂无筛选结果');
  expect(requests[0].score_min).toBeUndefined();
});

it('distinguishes original and filtered ranks and preserves template and filters across a detail visit', async () => {
  page('/scores?market=us&instrument_type=ETF&template_id=2&sort_by=score_return&sort_order=asc');
  await screen.findByText('87');
  expect(requests[0]).toMatchObject({ market: 'us', instrument_type: 'ETF', template_id: 2 });
  expect(screen.getAllByText('当前范围排名').length).toBeGreaterThan(0);
  expect(screen.getAllByText(/2026-12-16/).length).toBeGreaterThan(0);
  expect(screen.getByText('BBB').closest('tr')).toHaveTextContent('—');
  const container = document.querySelector<HTMLElement>('.app-layout__content')!;
  container.scrollTop = 365;
  fireEvent.click(screen.getByText('87'));
  container.scrollTop = 0;
  const detail = await screen.findByText(/^\/instruments\/AAA/);
  expect(detail).toHaveTextContent('template_id=2');
  fireEvent.click(await screen.findByRole('tab', { name: /评\s*分/ }));
  await screen.findByText('87');
  expect(requests.at(-1)).toMatchObject({ template_id: 2 });
  expect(screen.getByText(/2026-12-16/)).toBeInTheDocument();
  fireEvent.click(screen.getByText('返回评分排名'));
  await screen.findByText('87');
  await waitFor(() => expect(container.scrollTop).toBe(365));
  expect(screen.getByText('87').closest('tr')).toHaveFocus();
  expect(screen.getByText(/^\/scores\?/)).toHaveTextContent('sort_by=score_return');
});

it('keeps the instrument list entry for a direct visit and requests the default template explicitly', async () => {
  page('/instruments/AAA?tab=score');
  await screen.findByText('87');
  expect(requests.at(-1)).toMatchObject({ template_id: 1 });
  expect(screen.getByText('返回标的列表')).toBeInTheDocument();
});

it('round-trips numeric screen filters, sorting and pagination across devices', async () => {
  page('/screen?score_min=0&return_1y_max=-4.5&sort_by=rsi14&sort_order=asc&limit=20&page=3');
  await screen.findByText('暂无筛选结果');
  expect(requests).toEqual([{ score_min: 0, return_1y_max: -4.5, sort_by: 'rsi14',
    sort_order: 'asc', offset: 40, limit: 20 }]);
});

it('restores sorted pagination and filters when using browser history', async () => {
  additionalScores = 20;
  page('/scores?market=us&sort_by=rank_overall&sort_order=desc&page=2');
  await screen.findByText('87');
  expect(screen.queryByText('X22')).toBeNull();
  fireEvent.click(screen.getByText('87'));
  fireEvent.click(await screen.findByText(/^\/instruments\/AAA/));
  await screen.findByText('87');
  expect(screen.queryByText('X22')).toBeNull();
  expect(screen.getByText(/^\/scores\?/)).toHaveTextContent('page=2');
});
