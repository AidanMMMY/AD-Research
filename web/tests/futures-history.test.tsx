import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import client from '@/api/client';
import type { FuturesDailyBarOut } from '@/api/futures';
import Futures from '@/pages/Futures';
import { candle, historySeries, price, validDay } from '@/pages/Futures/series';

vi.mock('@/components/MetalCurve', () => ({default: () => null}));
vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }));
vi.mock('@/pages/Futures/HistoryChart', () => ({default: () => <div>日行情图</div>}));

const old: FuturesDailyBarOut = {
  code:'AL0', name:'沪铝', trade_date:'2005-01-04', open:'21.375', high:'23', low:'20', close:'22',
  settle:'22.1', pre_settle:null, volume:0, open_interest:null, turnover:null, warehouse_receipts:null,
  source:'akshare', settle_change_pct:null, change_pct:null,
};
const recent = {...old, trade_date:'2026-12-29', underlying_instrument:'AL2701', volume:80};
const latest = {...recent, trade_date:'2026-12-30', source:'akshare:oi:AL2702',
  underlying_instrument:'AL2702', rollover:true, turnover:'4.2', turnover_unit:'万元'};
const contracts = [{code:'AL0', name:'沪铝', product:'金属', price_unit:'元/吨', underlying_instrument:'AL2702'},
  {code:'LC0', name:'碳酸锂', product:'金属', latest_trade_date:'2026-12-25'}];
const get = vi.mocked(client.get);

beforeEach(() => {
  const computed = window.getComputedStyle;
  vi.stubGlobal('getComputedStyle', (element: Element) => computed(element));
  vi.stubGlobal('matchMedia', () => ({matches:false, addListener:vi.fn(), removeListener:vi.fn()}));
  get.mockImplementation(async (url, config) => {
    if (url.startsWith('/futures/contracts?')) return {data:{items:contracts}};
    if (url === '/futures/dashboard') return {data:{sections:[{product:'金属', items:[latest]}],
      trade_date:latest.trade_date, total_contracts:2}};
    if (url !== '/futures/daily') throw Error('unexpected read');
    const { code, before, limit } = config?.params;
    if (code === 'SC0') throw Error('503');
    if (code === 'LC0') return {data:{code,items:[]}};
    if (code === 'AU0') return {data:{code,items:[latest]}};
    if (code === 'CU0') return {data:{code,items:[{...old,code},{...old,code}]}};
    if (before) return {data:{code,items:[old],has_more:false}};
    return {data:{code,items:[recent, latest],has_more:limit===10000}};
  });
});
afterEach(() => {cleanup(); vi.unstubAllGlobals(); vi.clearAllMocks();});

function Location() { return <output aria-label="位置">{useLocation().search}</output>; }
function visit(query: string) {
  const qc = new QueryClient({defaultOptions:{queries:{retry:false}}});
  render(<QueryClientProvider client={qc}><MemoryRouter future={{v7_startTransition:true,v7_relativeSplatPath:true}} initialEntries={['/futures?' + query]}>
    <Futures/><Location/>
  </MemoryRouter></QueryClientProvider>);
}

describe('主连日行情', () => {
  it('preserves price precision, nulls and real zeroes, excluding incoherent candles', () => {
    expect(candle(old)).toEqual([21.375,22,20,23]);
    expect(candle({...old,open:null})).toBeNull();
    expect(candle({...old,high:'19'})).toBeNull();
    expect(candle({...old,low:'NaN'})).toBeNull();
    expect(price(null)).toBe('—');
    expect(price(0)).toBe('0');
    expect(validDay('2026-02-29')).toBe(false);
    expect(historySeries([old,recent,latest],'ALL','','')).toMatchObject({
      gaps:1, mapped:2, rollovers:1, turnover:1, volume:3, interest:0,
    });
    expect(historySeries([old,recent,latest],'6M','','').points).toHaveLength(2);
    expect(historySeries([old,recent,latest],'ALL',recent.trade_date,recent.trade_date).points).toHaveLength(1);
  });

  it('loads historical pages with an exclusive cursor and never applies the current month to old bars', async () => {
    visit('contract=AL0&date=2005-01-04&q=al&sort=volume');
    const selected = within(await screen.findByLabelText('选中日行情'));
    expect(selected.getByText('未记录')).toBeInTheDocument();
    expect(selected.queryByText('AL2702')).toBeNull();
    expect(get).toHaveBeenCalledWith('/futures/daily',expect.objectContaining({
      params:{code:'AL0',limit:10000,before:'2026-12-29'},
    }));
    expect(screen.getByText('2005-01-04 至 2026-12-30 · 3 日')).toBeInTheDocument();
    expect(screen.getByRole('link',{name:/返回商品期货/})).toHaveAttribute('href','/futures?q=al&sort=volume');
    fireEvent.click(selected.getByLabelText('下一条日行情'));
    expect(selected.getByText('AL2701')).toBeInTheDocument();
    expect(screen.getByLabelText('位置')).toHaveTextContent('date=2026-12-29');
    fireEvent.click(selected.getByLabelText('下一条日行情'));
    expect(selected.getByText('AL2702 · 换月')).toBeInTheDocument();
    expect(selected.getByText('4.2 万元')).toBeInTheDocument();
  });

  it('does not silently substitute a nearby trading date', async () => {
    visit('contract=AL0&date=2026-12-27');
    expect(await screen.findByText('所选日期不在当前行情中')).toBeInTheDocument();
    fireEvent.click(screen.getByText('查看区间末日'));
    expect(within(screen.getByLabelText('选中日行情')).getByText('2026-12-30')).toBeInTheDocument();
  });

  it.each(['SC0','AU0','CU0'])('isolates unavailable, foreign or duplicate data for %s', async code => {
    visit('contract=' + code);
    expect(await screen.findByText('历史行情读取失败')).toBeInTheDocument();
    expect(screen.queryByLabelText('选中日行情')).toBeNull();
  });

  it('keeps a direct path to contracts absent from the current dashboard and restores filters', async () => {
    visit('q=LC0&basis=close&sort=volume');
    const link = await screen.findByRole('link',{name:/碳酸锂/});
    expect(link).toHaveTextContent('2026-12-25');
    fireEvent.click(link);
    expect(await screen.findByText('未找到该品种的历史行情')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('link',{name:/返回商品期货/}));
    expect(await screen.findByLabelText('搜索合约')).toHaveValue('LC0');
    expect(screen.getByLabelText('位置')).toHaveTextContent('?q=LC0&basis=close&sort=volume');
  });
});
