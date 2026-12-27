import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import DataFreshnessHint from '@/components/DataFreshnessHint';
import LastUpdated from '@/components/LastUpdated';
import Microstructure from '@/pages/Microstructure';
import NewsHealth from '@/pages/NewsHealth';
import SignalDashboard from '@/pages/SignalDashboard';
import { useAuthStore } from '@/stores/auth';
import client from '@/api/client';

vi.mock('@/hooks/useAIHelp', () => ({ useAIHelp: () => ({ open: vi.fn() }) }));
vi.mock('@/api/client', () => ({ default: { get: vi.fn() } }));

beforeEach(() => {
  useAuthStore.setState({ user: { id: 7, username: 'admin', role: 'admin' } });
  const getStyle = window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle', (element: Element) => getStyle(element));
  vi.stubGlobal('matchMedia', () => ({
    matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
  }));
  vi.mocked(client.get).mockRejectedValue(new Error('503'));
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function page(element: React.ReactNode, summary?: object) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  if (summary) qc.setQueryData(['microstructure', 'summary'], summary, { updatedAt: Date.now() - 120_000 });
  return render(<QueryClientProvider client={qc}><MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>{element}</MemoryRouter></QueryClientProvider>);
}

it.each([0, -1, '', 'invalid', null, NaN, Infinity])('shows unknown for invalid refresh %s', (at) => {
  render(<DataFreshnessHint at={at} prefix="上次刷新" />);
  expect(screen.getByText('上次刷新 —')).toBeInTheDocument();
});

it('does not present an invalid refresh as recent', () => {
  const { container } = render(<LastUpdated at={Infinity} />);
  expect(container).toBeEmptyDOMElement();
});

it('does not replace an unavailable microstructure summary with zeros', async () => {
  page(<Microstructure />);
  await screen.findByText(/概览.*失败/);
  expect(screen.queryByText('0.00')).toBeNull();
  expect(screen.queryByText('暂无龙虎榜数据')).toBeNull();
});

it('preserves real zeros in a stale summary and leaves absent fields unknown', async () => {
  const { container } = page(<Microstructure />, { hsgt: { north_net: 0 }, release: { upcoming_30d_count: 0 } });
  await screen.findByText(/概览.*上次/);
  expect(Array.from(container.querySelectorAll('.stat-card__value'), el => el.textContent)).toEqual(['—', '0.00', '—', '0']);
});

it('keeps three dated metrics and a separate margin tab when financing has no samples', async () => {
  const { container } = page(<Microstructure />, {
    lhb: { trade_date: '2026-12-24', count: 76 },
    hsgt: { trade_date: '2026-12-23', north_net: -120000000 },
    margin: {},
    release: { upcoming_30d_count: 154 },
  });
  await screen.findByText(/概览.*上次/);
  const strip = container.querySelector('.microstructure__summary')!;
  expect(strip).toHaveClass('responsive-grid--cols-3');
  expect(Array.from(strip.querySelectorAll('.stat-card__value'), el => el.textContent))
    .toEqual(['76', '-1.20', '154']);
  expect(Array.from(strip.querySelectorAll('.stat-card__suffix'), el => el.textContent))
    .toEqual(['2026-12-24', '2026-12-23', '次']);
  expect(screen.getByRole('tab', { name: /融资融券/ })).toBeTruthy();
});

it('does not claim the scheduler is stopped after a 503', async () => {
  page(<NewsHealth />);
  await screen.findByText(/资讯健康.*失败/);
  expect(screen.queryByText(/未运行/)).toBeNull();
  expect(screen.queryByText(/天前/)).toBeNull();
});

it('shows both signal failures independently of empty results', async () => {
  page(<SignalDashboard />);
  await screen.findByText(/交易信号.*失败/);
  await screen.findByText(/事件信号.*失败/);
  expect(screen.queryByText(/暂无.*信号/)).toBeNull();
});

it('does not infer worker metrics or scheduler state from missing fields', async () => {
  vi.mocked(client.get).mockResolvedValue({ data: { sources: [] } });
  page(<NewsHealth />);
  await screen.findByText(/调度状态未知/);
  expect(screen.queryByText(/未运行/)).toBeNull();
  expect(screen.queryByText('0')).toBeNull();
});

it('keeps operations details out of the ordinary user view', async () => {
  useAuthStore.setState({ user: { id: 8, username: 'reader', role: 'user' } });
  vi.mocked(client.get).mockResolvedValue({ data: { sources: [], scheduler_running: false } });
  page(<NewsHealth />);
  await screen.findByText('数据源健康度');
  expect(screen.queryByText(/APScheduler|Worker|AI 清理/)).toBeNull();
});

it('shows a retry for read failures and clears the alert after a real zero response', async () => {
  page(<Microstructure />);
  const button = await screen.findByRole('button', { name: '重试读取微结构概览' });
  vi.mocked(client.get).mockResolvedValue({ data: { hsgt: { north_net: 0 } } });
  fireEvent.click(button);
  await screen.findByText('0.00');
  expect(screen.queryByText(/概览.*失败/)).toBeNull();
});

it('does not display stale operations data after authorization is denied', async () => {
  vi.mocked(client.get).mockRejectedValue({ response: { status: 403 } });
  page(<Microstructure />, { hsgt: { north_net: 753.99 } });
  await screen.findByText(/无权查看微结构概览/);
  expect(screen.queryByText('753.99')).toBeNull();
});

it('converts the summary amount in yuan into the displayed hundred-million yuan unit', async () => {
  vi.mocked(client.get).mockResolvedValue({ data: { hsgt: { north_net: 500_000_000 } } });
  page(<Microstructure />);
  expect(await screen.findByText('5.00')).toBeInTheDocument();
  expect(screen.getByText('亿元')).toBeInTheDocument();
});

it('separates an intentional skip, a successful empty write and an unmapped source', async () => {
  vi.mocked(client.get).mockResolvedValue({ data: { sources: [], scheduler_running: true, workers: [
    { name: 'news_xueqiu_5m', label: '雪球', last_status: 'skipped', last_reason: 'missing_credentials', source_mapped: true, articles_24h: 0 },
    { name: 'news_indie_n_60m', label: '独立订阅', last_status: 'success', last_fetched: 13, last_records: 0, source_mapped: false, articles_24h: 0 },
  ] } });
  page(<NewsHealth />);
  await screen.findByText('未配置访问凭据');
  expect(screen.getByText('取回 13 条 · 写入 0 条')).toBeTruthy();
  expect(screen.getByText('已跳过')).toBeTruthy();
});

it('opens the latest LHB disclosure before historical ranks and defers hidden tabs', async () => {
  const get = vi.mocked(client.get);
  get.mockClear();
  get.mockImplementation(async path => ({
    data: path.includes('/summary') ? {lhb:{trade_date:'2026-12-24',count:76}} : {items:[],total:0},
  }) as Awaited<ReturnType<typeof client.get>>);
  page(<Microstructure />);
  await screen.findByText('最新交易日');
  const urls = () => get.mock.calls.map(([url]) => url);
  expect(urls().filter(x => x.includes('/lhb?'))).toEqual([
    expect.stringContaining('start_date=2026-12-24&end_date=2026-12-24'),
  ]);
  expect(urls().some(x => /margin|hsgt|releases/.test(x))).toBe(false);
  fireEvent.click(screen.getByText('全部记录'));
  await screen.findByText(/全部历史/);
  expect(urls()).toContain('/microstructure/lhb?page=1&page_size=20');
  fireEvent.click(screen.getByText('净卖优先'));
  await screen.findByText(/披露净买额升序/);
  expect(urls()).toContain('/microstructure/lhb?page=1&page_size=20&sort_dir=asc');
  fireEvent.click(screen.getByRole('tab',{name:/融资融券/}));
  await screen.findByText('暂无融资融券数据');
  expect(urls().some(x => x.includes('margin'))).toBe(true);
});

it('shows event evidence without treating missing labels as neutral or triggering generation', async () => {
  const event = {
    id: 75, title: 'Original headline', title_zh: '就业与劳资观察', event_category: 'labor',
    importance: 4, source: 'source', market: 'us', published_at: '2026-12-27T00:02:00Z',
    signal_direction: 'neutral', sentiment_label: null, url: 'https://example.org/a',
    summary_zh: '摘录译文', symbols: [{ symbol: 'AAA.US' }],
  };
  vi.mocked(client.get).mockImplementation(async url => {
    if (url === '/signals/latest') return { data: { items: [] } };
    return { data: { has_more: false, items: [
      event,
      { ...event, id: 76, title_zh: null, sentiment_label: 'neutral', link_only: true,
        url: 'javascript:invalid', summary_zh: '标题来源不得渲染', symbols: [] },
    ] } };
  });
  page(<SignalDashboard />);
  const headline = await screen.findByRole('link', { name: '就业与劳资观察' });
  expect(headline).toHaveAttribute('href', '/news/75');
  expect(screen.getByText('未判定')).toBeInTheDocument();
  expect(screen.getAllByText('中性')).toHaveLength(1);
  expect(screen.getByText(/未判定 1 条/)).toBeInTheDocument();
  expect(screen.getByRole('link', { name: /AAA.US/ })).toHaveAttribute('href', '/instruments/AAA.US');
  expect(screen.getByRole('link', { name: /查看原文/ })).toHaveAttribute('href', event.url);
  expect(screen.getByText('Original headline')).toBeInTheDocument();
  expect(screen.queryByText(/标题来源不得渲染/)).toBeNull();
  expect(screen.queryByText('生成')).toBeNull();
});

it('sends restored category and threshold before the server limit and uses the strategy family', async () => {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  vi.mocked(client.get).mockImplementation(async url => url === '/signals/latest'
    ? { data: { items: [{ id: 1, etf_code: 'ABC.US', strategy_type: 'rsi', strategy_family: 'mean_reversion',
        strategy_id: 2, signal_type: 'HOLD', strength: 0 }] } }
    : { data: { items: [] } });
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={['/signals?event=health&market=macro&importance=4']}
        future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
        <SignalDashboard />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  await screen.findByText('暂无事件信号');
  expect(client.get).toHaveBeenCalledWith('/news/event-signals', {
    params: { days: 7, limit: 50, market: 'macro', category: ['health'], importance_min: 4 },
  });
  expect(screen.getByText('均值回归 #2')).toBeInTheDocument();
  expect(screen.getByText('公共卫生')).toBeInTheDocument();
});

it('separates silent feeds from outages and only links to sources with recent intake', async () => {
  vi.mocked(client.get).mockResolvedValue({ data: { scheduler_running: true, sources: [
    { source: 'coindesk', job_id: 'cd', last_24h: 0, latest_etl: { status: 'skipped' } },
    { source: 'cointelegraph', last_24h: 3 },
    { source: 'decrypt', last_24h: 0 },
    { source: 'cninfo', last_24h: 0, job_id: 'cn', latest_etl: { status: 'skipped' } },
  ].map(s => ({ ...s, total: 5, last_published_at: null, last_fetched_at: null })), workers: [
    { name: 'cd', label: 'CD', last_status: 'skipped', last_reason: 'http_403_cooldown' },
    { name: 'cn', label: 'CN', last_status: 'skipped', last_reason: 'no_recent_verified_filings' },
  ] } });
  page(<NewsHealth />);
  const link = await screen.findByRole('link', { name: 'Cointelegraph' });
  expect(link.getAttribute('href')).toBe('/news?source=cointelegraph');
  expect(screen.queryByRole('link', { name: 'Decrypt' })).toBeNull();
  expect(link.closest('tr')?.textContent).toMatch(/403/);
  expect(link.closest('tr')?.textContent).toContain('异常');
  expect(screen.getByRole('link', { name: '另查 A 股定期报告' }).closest('tr')?.textContent).toContain('暂无新增');
  fireEvent.click(screen.getByText('仅异常与缺记录'));
  expect(screen.getByText('CD')).toBeTruthy();
  expect(screen.queryByText('CN')).toBeNull();
});
