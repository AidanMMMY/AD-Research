import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import Screen from '@/pages/Screen';
import { expandPreset, filterParams, readFilters } from '@/pages/Screen/filters';
import client from '@/api/client';

vi.mock('@/hooks/useAIHelp', () => ({ useAIHelp: () => ({ open: vi.fn() }) }));
vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }));

const trend = {
  key: 'trend_strong', name: '趋势强势', description: '',
  filters: { rsi_min: 50, rsi_max: 80, return_1m_min: 2 },
  sort_by: 'return_1m', sort_order: 'desc',
};
const requests: Record<string, unknown>[] = [];

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({
    matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
  }));
  const getStyle = window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle', (el: Element) => getStyle(el));
  requests.length = 0;
  vi.mocked(client.get).mockImplementation(async (path, config) => {
    if (path === '/screen') {
      requests.push(config?.params);
      return { data: { items: [{ code: 'AAA', name: 'Alpha', rsi14: 55 }], count: 1 } };
    }
    if (path === '/screen/categories') return { data: { categories: [] } };
    if (path === '/screen/presets') return { data: { presets: [trend] } };
    if (path === '/scores/templates') return { data: [] };
    if (path === '/etfs/markets/list') return { data: { markets: [] } };
    throw new Error(path);
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function page(preset = trend.key) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}>
    <MemoryRouter initialEntries={['/screen?preset=' + preset]} future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
      <Screen />
    </MemoryRouter>
  </QueryClientProvider>);
}

it('keeps the original preset request until sorting, then sends every threshold explicitly', async () => {
  page();
  await screen.findByText('AAA');
  expect(requests).toEqual([{ preset: trend.key, offset: 0, limit: 50 }]);
  expect(screen.getByLabelText('RSI最小')).toHaveDisplayValue('50');
  const header = Array.from(document.querySelectorAll('th')).find(th => th.textContent?.includes('评分'));
  fireEvent.click(header!);
  await waitFor(() => expect(requests.at(-1)).toEqual({
    ...trend.filters, sort_by: 'composite_score', sort_order: 'asc', offset: 0, limit: 50,
  }));
});

it('changes only the edited threshold, with preset ordering preserved', async () => {
  page();
  await screen.findByText('AAA');
  fireEvent.change(screen.getByLabelText('RSI最小'), { target: { value: '66' } });
  await waitFor(() => expect(requests.at(-1)).toEqual({
    ...trend.filters, rsi_min: 66, sort_by: 'return_1m', sort_order: 'desc', offset: 0, limit: 50,
  }));
});

it('prevents losing constraints when preset metadata is unavailable', async () => {
  page('obsolete');
  await screen.findByText(/无法核对条件/);
  expect(screen.queryByLabelText('RSI最小')).toBeNull();
  expect(document.querySelector('th.ant-table-column-has-sorters')).toBeNull();
  expect(requests).toEqual([{ preset: 'obsolete', offset: 0, limit: 50 }]);
  expect(expandPreset({ ...trend, filters: { ...trend.filters, future_filter: 2 } })).toBeUndefined();
});

it.each(['sharpe_1y', 'volatility_20d'])('round trips %s order, signed and zero thresholds', sort_by => {
  const filters = { return_1m_min: 0, max_drawdown_1y_max: -15 };
  const expanded = expandPreset({ ...trend, sort_by, filters })!;
  expect(readFilters(filterParams(expanded, 2, 50))).toEqual({ ...filters, sort_by, sort_order: 'desc' });
});
