import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import client from '@/api/client';
import Portfolio from '@/pages/Portfolio';
import PaperTrading from '@/pages/PaperTrading';
import StrategyLibrary from '@/pages/StrategyLibrary';

vi.mock('@/api/client', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.resetAllMocks(); });

function Position() {
  const location = useLocation();
  return <output data-testid="route">{location.pathname + location.search}</output>;
}

function show(path: string) {
  vi.stubGlobal('matchMedia', () => ({
    matches:false, addListener:vi.fn(), removeListener:vi.fn(),
    addEventListener:vi.fn(), removeEventListener:vi.fn(),
  }));
  const query = new QueryClient({defaultOptions:{queries:{retry:false}}});
  render(<QueryClientProvider client={query}>
    <MemoryRouter initialEntries={[path]} future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
      <Position />
      <Routes>
        <Route path="/portfolio" element={<Portfolio />} />
        <Route path="/paper-trading" element={<PaperTrading />} />
        <Route path="/strategy-library" element={<StrategyLibrary />} />
        <Route path="/backtests" element={<div />} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>);
}

it('opens a cancellable account form directly without creating an account', async () => {
  vi.mocked(client.get).mockResolvedValue({data:{items:[]}});
  show('/portfolio');
  fireEvent.click(await screen.findByText('新建模拟账户'));
  expect(await screen.findByLabelText('账户名称')).toHaveValue('');
  expect(screen.getByTestId('route')).toHaveTextContent('/paper-trading?create=1');
  fireEvent.click(document.querySelector('.ant-modal-close')!);
  await waitFor(() => expect(screen.getByTestId('route').textContent).toBe('/paper-trading'));
  expect(client.post).not.toHaveBeenCalled();
});

it.each([true,false])('uses the newly saved ID only after confirmation, from backtest = %s', async fromTest => {
  const template = {strategy_type:'momentum',name:'动量基线',description:'测试',param_specs:{},family:'momentum',min_bars:10};
  vi.mocked(client.get).mockImplementation(async path => ({
    data:path === '/strategies/catalog' ? [template] : path === '/strategies' ? {items:[]} : [],
  }));
  vi.mocked(client.post).mockResolvedValue({data:{...template,id:821}});
  show('/strategy-library');
  fireEvent.click(await screen.findByText(fromTest ? '回测' : '创建配置'));
  expect(client.post).not.toHaveBeenCalled();
  fireEvent.click(await screen.findByText(fromTest ? '保存并设置回测' : '保存配置'));
  if (!fromTest) fireEvent.click(await screen.findByText('用这份配置回测'));
  await waitFor(() => expect(screen.getByTestId('route').textContent).toBe('/backtests?strategy_id=821&create=1'));
  expect(client.post).toHaveBeenCalledTimes(1);
  expect(client.post).toHaveBeenCalledWith('/strategies',expect.objectContaining({strategy_type:'momentum'}));
});

it('previews the template and links only to matching saved histories without running', async () => {
  const template = {strategy_type:'momentum',name:'动量基线',description:'测试',
    param_specs:{days:{label:'窗口',default:10}},family:'momentum',min_bars:10};
  vi.mocked(client.get).mockImplementation(async path => ({
    data:path === '/strategies/catalog' ? [template] : path === '/strategies' ? {items:[
      {strategy_type:'momentum',id:52,name:'个人动量',params:{days:15}},
      {strategy_type:'other',id:53,name:'其他配置',params:{}},
    ]} : [],
  }));
  show('/strategy-library');
  fireEvent.click(await screen.findByText('预览参数与已有配置'));
  expect(await screen.findByText('窗口 15')).toBeVisible();
  expect(screen.queryByText(/其他配置/)).toBeNull();
  fireEvent.click(screen.getByRole('link',{name:/个人动量/}));
  expect(screen.getByTestId('route').textContent).toBe('/backtests?strategy_id=52');
  expect(client.post).not.toHaveBeenCalled();
});
