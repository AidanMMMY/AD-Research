import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { deskSelection, relatedPath } from '@/navigation';
import BacktestList from '@/pages/BacktestList';
import ResearchDesk from '@/pages/ResearchDesk';
import ETLStatus from '@/pages/ETLStatus';
import client from '@/api/client';

vi.mock('@/api/client', () => ({ default: { get: vi.fn(), post: vi.fn() } }));
vi.mock('@/hooks/useAIHelp', () => ({ useAIHelp: () => ({ open: vi.fn() }) }));
const view = vi.hoisted(() => ({ mobile: false }));
vi.mock('@/hooks/useBreakpoint', () => ({ useIsMobile: () => view.mobile }));

beforeEach(() => {
  vi.stubGlobal('matchMedia', () => ({
    matches:false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
  }));
  const getStyle = window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle', (element: Element) => getStyle(element));
  view.mobile = false;
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

function mount(path: string, child: React.ReactNode) {
  const qc = new QueryClient({defaultOptions: {queries:{retry:false}}});
  render(<QueryClientProvider client={qc}><MemoryRouter initialEntries={[path]}
    future={{v7_startTransition:true,v7_relativeSplatPath:true}}>{child}</MemoryRouter></QueryClientProvider>);
}

function backtest(ids: number[], filter: string) {
  vi.mocked(client.get).mockImplementation(async path => {
    if (path === '/strategies') return {data:{items:ids.map(id => ({
      id, name:'动量', strategy_type:'momentum', params:{lookback:id},
    }))}};
    if (path === '/strategies/templates') return {data:[]};
    if (path === '/backtests') return {data:{items:[]}};
    if (path === '/etfs/options') return {data:[{code:'510300.SH',name:'示例'}]};
    throw new Error(path);
  });
  mount('/backtests?create=1&' + filter, <BacktestList />);
}

it.each([[7,21],[21,7]])('never chooses among same-type configurations, even with %i first', async (a,b) => {
  backtest([a,b], 'strategy_type=momentum');
  await screen.findByText(/有 2 份配置/);
  expect(screen.getByRole('button',{name:'运行回测'})).toBeDisabled();
  expect(screen.queryByText(/lookback/)).toBeNull();
  expect(client.post).not.toHaveBeenCalled();
});

it.each(['strategy_id=21','strategy_type=momentum'])('shows actual parameters for an unambiguous %s draft', async filter => {
  backtest(filter.startsWith('strategy_id') ? [7,21] : [21], filter);
  await screen.findByText(/lookback = 21/);
  expect(client.post).not.toHaveBeenCalled();
});

it('does not fall back to another configuration when a link has expired', async () => {
  backtest([7], 'strategy_id=21');
  await screen.findByText('无法匹配指定的策略配置');
  expect(screen.queryByRole('dialog')).toBeNull();
});

it.each([false,true])('separates ETL read failures, retry, and empty results on mobile=%s', async mobile => {
  view.mobile = mobile;
  vi.mocked(client.get).mockRejectedValueOnce(new Error('503')).mockResolvedValueOnce({data:{items:[]}});
  mount('/etl-status', <ETLStatus />);
  await screen.findByText('ETL 日志加载失败');
  expect(screen.queryByText('暂无 ETL 日志')).toBeNull();
  fireEvent.click(screen.getByRole('button', {name:'重试读取ETL 日志'}));
  await screen.findByText('暂无 ETL 日志');
  expect(client.post).not.toHaveBeenCalled();
});

it('never shows a cached ETL entry after permission denial', async () => {
  vi.mocked(client.get).mockResolvedValueOnce({data:{items:[{id:1,job_name:'example',status:'success'}]}})
    .mockRejectedValueOnce({response:{status:403}});
  mount('/etl-status', <ETLStatus />);
  await screen.findByText('example');
  fireEvent.click(screen.getByText('刷新日志'));
  await screen.findByText('无权查看ETL 日志');
  expect(screen.queryByText('example')).toBeNull();
});

it('round trips the case and pending queue via scenario and notes without draft data', () => {
  const q=deskSelection(21,'AAA','pending');
  q.set('thesis','private');
  const scenario = relatedPath('/scenarios','/research-desk',q);
  expect(scenario).toBe('/scenarios?symbol=AAA&from_case=21&from_view=pending');
  const notes = relatedPath('/research','/scenarios',new URL(scenario,'http://localhost').searchParams);
  expect(relatedPath('/research-desk','/research',new URL(notes,'http://localhost').searchParams))
    .toBe('/research-desk?view=pending&case=21&case_code=AAA');
});

it('uses the server case, not a stale ticker or a second case with the same symbol', async () => {
  vi.mocked(client.get).mockResolvedValue({data:{incoming:[],cases:[1,2].map(id => ({
    id,symbol:'AAA',thesis:'判断'+id,contrary:'反证',due_on:'2026-12-27',reviews:[],shared:[],
  }))}});
  mount('/research-desk?case=1&case_code=OLD&view=pending', <ResearchDesk />);
  await screen.findByRole('heading',{name:'判断1'});
  await waitFor(() => expect(screen.getByText('推算隐含预期').closest('a'))
    .toHaveAttribute('href','/scenarios?symbol=AAA&from_case=1&from_view=active'));
  expect(screen.queryByRole('dialog')).toBeNull();
});
