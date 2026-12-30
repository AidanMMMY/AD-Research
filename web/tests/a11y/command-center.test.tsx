import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import axe from 'axe-core';
import Dashboard from '@/pages/Dashboard';
import { latestQuotes } from '@/pages/Dashboard/MarketPanel';
import { historyPoints } from '@/pages/Dashboard/TrendChart';
import type { MacroIndicatorDetail } from '@/types/macro';

vi.mock('@/hooks/useMarketStream', () => ({
  useMarketStream: () => ({
    latest: { '510300.SH': { price: 4.321, change_pct: -1.5, ts: Date.parse('2026-12-14') } },
    isConnected: false,
    error: 'Disconnected',
    reconnect: vi.fn(),
  }),
}));

afterEach(cleanup);

function renderDashboard(day?:string) {
  // Exercise real components, query hooks and navigation without external IO.
  const client = new QueryClient({ defaultOptions: { queries: { enabled: false } } });
  const points = [
    { period: '2026-12-14', value: 3100 },
    { period: '2026-12-15', value: 3162 },
  ];
  for (const code of ['global_shcomp', 'global_sp500']) {
    client.setQueryData(['macro', 'detail', code, '3M'], { points, source: 'test' });
  }
  client.setQueryData(['macro', 'latest', 'global'], {
    items: [{ code: 'global_shcomp', ...points[1], change_pct: 2 }],
  });
  client.setQueryData(['macro', 'latest', 'us'], { items: [] });
  client.setQueryData(['macro', 'indices', 'global', 'realtime'], { items: [] });
  client.setQueryData(['favorites', 6], { count: 1, items: [{ etf_code: '510300', etf_name: '沪深300ETF' }] });
  client.setQueryData(['digest', 'latest-summary'], {
    report_date: '2026-12-15', status: 'partial', title: '每日研报摘要',
  });
  client.setQueryData(['fund-flow', 'market', 'today'], { trade_date:day, sh_main_net_inflow: 120000000, sz_main_net_inflow: 30000000 });
  client.setQueryData(['scores', { limit: 25 }], {
    trade_date: '2026-12-14', items: [{ etf_code: 'AAPL.US', return_1m: 0.035, composite_score: 0 }],
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter><main><Dashboard /></main></MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('投研工作台', () => {
  it('links dated exchange samples without fabricating a combined flow', () => {
    const view=renderDashboard('2026-12-30');
    expect(view.getByRole('link',{name:/全市场汇总缺失/})).toHaveAttribute('href','/fund-flow?date=2026-12-30');
  });
  it('真实页面的搜索、走势图和导航入口可访问', async () => {
    const view = renderDashboard();
    expect(view.getByRole('searchbox', { name: '搜索标的' })).toBeInTheDocument();
    expect(view.getByRole('link', { name: /沪深300ETF/ })).toHaveAttribute('href', '/instruments/510300');
    expect(await axe.run(view.container, {
      runOnly: { type: 'tag', values: ['wcag2a', 'wcag2aa'] },
      rules: { 'color-contrast': { enabled: false } },
    })).toHaveNoViolations();
  });

  it('切换指数与时间范围，不能沿用上个区间的走势', () => {
    const view = renderDashboard();
    const chart = view.getByRole('slider', { name: /上证指数/ });
    expect(chart).toHaveAttribute('aria-valuetext', expect.stringContaining('3,162.00'));
    fireEvent.change(chart, { target: { value: '0' } });
    expect(chart).toHaveAttribute('aria-valuetext', expect.stringContaining('3,100.00'));
    fireEvent.click(view.getByRole('button', { name: /标普 500/ }));
    expect(view.getByRole('slider', { name: /标普 500/ })).toBeInTheDocument();
    fireEvent.click(view.getByRole('button', { name: '近1年' }));
    expect(view.queryByRole('slider')).toBeNull();
    expect(view.getByText('正在加载走势…')).toBeInTheDocument();
  });

  it('区分百分比口径、断流、报告部分完成和单边资金数据', () => {
    const view = renderDashboard();
    const market = within(view.getByRole('region', { name: '全球市场' }));
    expect(market.getByRole('button', { name: /上证指数/ })).toHaveTextContent('+2.00%');
    expect(market.getAllByText('+2.00%')).toHaveLength(2);
    expect(view.getByText('-1.50%')).toBeInTheDocument();
    expect(view.getByText('+3.50%')).toBeInTheDocument();
    expect(view.getByText('0.0')).toBeInTheDocument();
    expect(view.getByText('部分完成')).toBeInTheDocument();
    expect(view.getByText('暂无沪深资金数据')).toBeInTheDocument();
    const watch = within(view.getByRole('region', { name: '关注行情' }));
    expect(watch.getByText('12/14')).toBeInTheDocument();
    expect(watch.queryByText('行情已连接')).toBeNull();
    expect(watch.getByRole('button', { name: '行情重连' })).toBeInTheDocument();
  });

  it('旧快照与空值不会覆盖新报价', () => {
    const quote = { code: 'global_shcomp', value: 3162, change_pct: 2 };
    const map = latestQuotes([{ ...quote, period: '2026-12-15' }], [
      { ...quote, as_of: '2026-12-14', value: 3100 },
      { ...quote, as_of: '2026-12-16', value: null },
    ]);
    expect(map.get(quote.code)?.value).toBe(3162);
  });

  it('按交易日排列收盘价，不修改缓存中的原始数据', () => {
    const ohlc = [{ date: '2026-12-15', close: 3162 }, { date: '2026-12-14', close: 3100 }];
    expect(historyPoints({ ohlc } as MacroIndicatorDetail).map(p => p.value)).toEqual([3100, 3162]);
    expect(ohlc[0].close).toBe(3162);
  });
});
