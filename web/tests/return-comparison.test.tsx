import { MemoryRouter } from 'react-router-dom';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import ReturnComparison from '@/pages/ReturnComparison';
import { marketApi } from '@/api/market';
vi.mock('@/hooks/useAIHelp', () => ({ useAIHelp: () => ({ open: vi.fn() }) }));

vi.mock('@/api/market', () => ({
  marketApi: { history: vi.fn(), snapshot: async () => ({ data: { items: [] } }) },
}));
vi.mock('@/components/InstrumentSelector', () => ({
  default: ({ onChange }: { onChange: (codes: string[]) => void }) =>
    <button onClick={() => onChange(['AAA', 'BBB'])}>比较</button>,
}));
vi.mock('@/hooks/useBreakpoint', () => ({ useIsMobile: () => false }));
vi.mock('echarts-for-react/lib/core', () => ({
  default: ({ option }: { option: object }) => <output aria-label="图表数据">{JSON.stringify(option)}</output>,
}));

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({
    matches: false, addEventListener() {}, removeEventListener() {},
  }));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

function compare(a: number[], b: number[] | Error) {
  vi.mocked(marketApi.history).mockImplementation(async (code) => {
    const prices = code === 'AAA' ? a : b;
    if (prices instanceof Error) throw prices;
    const items = prices.flatMap((close, i) => close === -1 ? [] : [{ trade_date: '2026-12-' + (21 + i), close }]);
    return { data: { items } } as Awaited<ReturnType<typeof marketApi.history>>;
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><MemoryRouter future={{v7_startTransition:true,v7_relativeSplatPath:true}}><ReturnComparison /></MemoryRouter></QueryClientProvider>);
  fireEvent.click(screen.getByText('比较'));
}

async function chart() {
  return JSON.parse((await screen.findByRole('status', { name: '图表数据' })).textContent!);
}

it.each([false, true])('aligns gaps on the date union with either selection order (%s)', async (reverse) => {
  const full = [100, 101, 102];
  const sparse = [100, -1, 115];
  compare(reverse ? sparse : full, reverse ? full : sparse);
  const option = await chart();
  expect(option.xAxis.data).toEqual(['2026-12-21', '2026-12-22', '2026-12-23']);
  expect(option.series[reverse ? 0 : 1].data).toEqual([0, null, 15]);
  fireEvent.click(screen.getByText('查看收益数据表'));
  expect(await screen.findByText('无报价')).toBeInTheDocument();
});

it('normalizes at the first shared positive close, and uses each prior quote for daily returns', async () => {
  compare([80, 100, 120], [0, 50, 55]);
  const option = await chart();
  expect(option.xAxis.data).toEqual(['2026-12-22', '2026-12-23']);
  expect(option.series[0].data).toEqual([0, 20]);
  fireEvent.click(screen.getByRole('radio', { name: /日收益/ }));
  expect((await chart()).series[0].data).toEqual([25, 20]);
});

it('does not draw unrelated baselines when dates do not overlap', async () => {
  compare([100, 102], [-1, -1, 99]);
  await screen.findByText(/无共同/);
  expect(screen.queryByRole('status', { name: '图表数据' })).toBeNull();
});

it('retains successful series after a partial failure and requests calendar boundaries', async () => {
  vi.setSystemTime(new Date('2026-03-31T12:00:00Z'));
  compare([100, 105], new Error('503'));
  fireEvent.click(screen.getByText('1月'));
  await waitFor(() => expect(marketApi.history).toHaveBeenCalledWith('AAA',
    expect.objectContaining({ start_date: '2026-02-28', end_date: '2026-03-31' })));
  expect((await chart()).series[0].data).toEqual([0, 5]);
  expect(screen.getByText(/BBB.*失败/)).toBeInTheDocument();
});
