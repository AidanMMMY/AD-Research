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

it('shows separate starting dates and recomputes only the summary from the last common price', async () => {
  compare([-1,-1,-1,100,110,-1,-1,121],[-1,-1,-1,100,-1,-1,-1,121]);
  await chart();
  fireEvent.click(screen.getByRole('radio', {name:/日收益/}));
  const option = await chart();
  expect(screen.getByText(/起点不同/)).toBeVisible();
  const rows = document.querySelectorAll('.return-intervals tbody tr');
  expect(rows[0]).toHaveTextContent('2026-12-25 至 2026-12-28');
  expect(rows[0]).toHaveTextContent('10.00%');
  expect(rows[1]).toHaveTextContent('2026-12-24 至 2026-12-28');
  expect(rows[1]).toHaveTextContent('21.00%');
  fireEvent.click(screen.getByRole('button',{name:'按共同区间比较'}));
  for (const row of rows) {
    expect(row).toHaveTextContent('2026-12-24 至 2026-12-28');
    expect(row).toHaveTextContent('21.00%');
  }
  expect((await chart()).series).toEqual(option.series);
  fireEvent.click(screen.getByRole('button',{name:'恢复各自起点'}));
  expect(rows[0]).toHaveTextContent('10.00%');
});

it('does not offer an unnecessary correction for identical start and end dates', async () => {
  compare([80,90,100],[90,100,110]);
  await chart();
  fireEvent.click(screen.getByRole('radio',{name:/日收益/}));
  expect(screen.queryByText('按共同区间比较')).toBeNull();
  expect(screen.getAllByText('2026-12-22',{selector:'time'})).toHaveLength(2);
});

it.each([new Error('503'), []])('labels single surviving history as a preview after %s',async failed=>{
  compare([100,110],failed);
  await screen.findByText(/单标的预览/);
  expect(screen.queryByText(/共同截止/)).toBeNull();
  expect(screen.queryByText(/按共同区间比较/)).toBeNull();
});

it('does not offer a shared baseline if the endpoint is the only shared quote',async()=>{
  compare([100,-1,105],[-1,100,110]);
  await chart();
  fireEvent.click(screen.getByRole('radio',{name:/日收益/}));
  expect(await screen.findByText(/此前没有共同报价日/)).toBeVisible();
  expect(screen.queryByText('按共同区间比较')).toBeNull();
  expect(screen.queryByRole('radio',{name:/查看解释/})).toBeNull();
});
