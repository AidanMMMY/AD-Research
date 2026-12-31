import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import TypeAwareModules from '@/components/TypeAwareModules';
import client from '@/api/client';

vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }));
vi.mock('@/api', () => import('@/api/stockFundamental'));
vi.mock('@/utils/market', () => ({ shanghaiDate: () => '2026-12-31' }));

const get = vi.mocked(client.get);
const stock = { code: '600000.SH', name: '隔离样本', market: 'A股', instrument_type: 'STOCK', inception_date: '1999-11-10' };
function mount(instrument = stock) {
  const cache = new QueryClient();
  const view = (info: typeof stock) => <QueryClientProvider client={cache}><TypeAwareModules instrument={info} /></QueryClientProvider>;
  const { rerender } = render(view(instrument));
  return (info: typeof stock) => rerender(view(info));
}

const open = () => fireEvent.click(screen.getByRole('button', {name: '逐日估值与换手率'}));
const select = (name: string, value: string) => fireEvent.change(screen.getByRole('combobox', {name}), { target: { value } });

afterEach(() => { cleanup(); vi.resetAllMocks(); });

it('loads only on request, clips leap years and preserves observed dates, real zeroes and missing fields', async () => {
  get.mockResolvedValueOnce({ data: { trade_date: '2026-12-29' } })
    .mockResolvedValueOnce({ data: { items: [] } })
    .mockResolvedValueOnce({ data: { items: [
      { trade_date: '2000-01-04', pe: 7.4111, pe_ttm: null, pb: 2 },
      { trade_date: '2000-01-06', pe: null, pe_ttm: 12, pb: 4, turnover_rate: 0, turnover_rate_f: 1.4, total_mv: 9876.5 },
    ] } });
  mount();
  await screen.findByText('估值日 2026-12-29');
  expect(get).toHaveBeenCalledTimes(1);
  open();
  await screen.findByText(/暂无逐日记录/);
  expect(get).toHaveBeenLastCalledWith('/stock-fundamentals/600000.SH/history',
    expect.objectContaining({ params: { start_date: '2026-01-01', end_date: '2026-12-31' } }));
  expect(screen.queryByText('1999 年')).toBeNull();
  select('估值年份', '2000');
  const table = within(await screen.findByRole('table'));
  expect(get).toHaveBeenLastCalledWith('/stock-fundamentals/600000.SH/history',
    expect.objectContaining({ params: { start_date: '2000-01-01', end_date: '2000-12-31' } }));
  expect(table.getAllByRole('rowheader').map(el => el.textContent)).toEqual(['2000-01-06', '2000-01-04']);
  expect(table.getAllByRole('cell').map(el => el.textContent)).toEqual(['12.00', '—', '4.00', '—', '7.4111', '2.00']);
  select('逐日指标', '换手与量比');
  expect(table.getByText('0.00')).toBeVisible();
  expect(table.getByText('1.40')).toBeVisible();
  expect(screen.getByText(/2 条记录，其中 1 天有本组数据/)).toBeVisible();
  select('逐日指标', '股本与市值');
  expect(table.getByText('总市值（万元）')).toBeVisible();
  expect(table.getByText('9,876.50')).toBeVisible();
  expect(get).toHaveBeenCalledTimes(3);
  open();
  expect(screen.queryByRole('table')).toBeNull();
});

it('uses the listing date, retries explicitly and does not reuse a previous security on navigation', async () => {
  get.mockResolvedValueOnce({ data: { trade_date: '2024-12-30' } })
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce({ data: { items: [{trade_date:'2024-03-12', pe: 10}] } })
    .mockResolvedValueOnce({ data: { trade_date: '2025-03-31' } });
  const change = mount({...stock, inception_date: '2024-03-12'});
  await screen.findByText('估值日 2024-12-30');
  open();
  await screen.findByText('逐日估值读取失败');
  expect(get).toHaveBeenCalledTimes(2);
  expect(screen.queryByText('2023 年')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name:/重\s*试/}));
  await screen.findByRole('table');
  expect(get).toHaveBeenLastCalledWith('/stock-fundamentals/600000.SH/history',
    expect.objectContaining({ params: { start_date: '2024-03-12', end_date: '2024-12-31' } }));
  change({...stock, code:'000001.SZ'});
  await screen.findByText('估值日 2025-03-31');
  expect(screen.queryByRole('table')).toBeNull();
  expect(get).toHaveBeenCalledTimes(4);
});

it('does not offer A-share data for US stocks', async () => {
  get.mockResolvedValueOnce({ data: { trade_date: '2026-01-05' } });
  mount({...stock, code:'ABT.US', market:'US'});
  await screen.findByText('估值日 2026-01-05');
  expect(screen.queryByText('逐日估值与换手率')).toBeNull();
  expect(get).toHaveBeenCalledTimes(1);
});
