import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import NewsFeed from '@/pages/News';
import NewsDetail from '@/pages/News/detail';
import NewsHealth from '@/pages/NewsHealth';
import { ArticleReading } from '@/components/ArticleReading';
import { newsApi } from '@/api/news';
import { useAuthStore } from '@/stores/auth';
import type { NewsArticle } from '@/types/news';

vi.mock('@/hooks/useAIHelp', () => ({ useAIHelp: () => ({ open: vi.fn() }) }));
vi.mock('@/api/news', () => ({
  newsApi: { list: vi.fn(), get: vi.fn(), sourceStats: vi.fn(), health: vi.fn(),
    fetchContent: vi.fn(), translate: vi.fn() },
}));

const lead = {
  id: 53, title: '某公司发布季度报告', url: 'https://example.org/report',
  source: 'test_daily', published_at: '2026-12-30T08:00:00Z', language: 'zh',
  evidence_status: 'lead_only', evidence_reason: 'storage_clipped',
  full_content: '仍可阅读的来源片段', full_content_fetched_at: '2026-12-30T08:03:00Z',
  importance: 5, sentiment_label: 'positive', summary_zh: '旧稿摘要', symbols: [],
} as NewsArticle;

beforeEach(() => {
  const getStyle = window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle', (el: Element) => getStyle(el));
  vi.stubGlobal('IntersectionObserver', class { observe() {} disconnect() {} unobserve() {} });
  vi.stubGlobal('matchMedia', () => ({
    matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {},
  }));
  vi.spyOn(window, 'scrollBy').mockImplementation(() => {});
  vi.mocked(newsApi.list).mockResolvedValue({ data: { items: [{...lead,full_content:null}], total: 1 } } as never);
  vi.mocked(newsApi.sourceStats).mockResolvedValue({ data: { sources: [] } } as never);
  vi.mocked(newsApi.get).mockResolvedValue({ data: lead } as never);
});

afterEach(() => {
  useAuthStore.setState({ user: null });
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

function visit(path: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={qc}>
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Routes>
        <Route path="/news" element={<NewsFeed/>} />
        <Route path="/news/health" element={<NewsHealth/>} />
        <Route path="/news/:id" element={<NewsDetail/>} />
      </Routes>
    </MemoryRouter>
  </QueryClientProvider>);
}

it('keeps a partial article readable from the feed without presenting its old assessment', async () => {
  visit('/news');
  const headline = await screen.findByRole('button', {name:lead.title});
  expect(screen.getByText('仅线索')).toBeVisible();
  expect(screen.getByText('收录文本可能被截断')).toBeVisible();
  expect(screen.getByText(/已评级 0 条/)).toBeVisible();
  expect(screen.queryByText(/旧稿摘要|重要度 5/)).toBeNull();
  fireEvent.click(headline);
  const preview = within(await screen.findByRole('region',{name:'资讯速读'}));
  expect(await preview.findByText('仍可阅读的来源片段')).toBeVisible();
  expect(preview.getByRole('note')).toHaveTextContent('仅线索 · 收录文本可能被截断');
  expect(preview.getByRole('link',{name:/来源网站/})).toHaveAttribute('href',lead.url);
  fireEvent.click(preview.getByRole('link',{name:/站内详情/}));
  expect(await screen.findByRole('heading',{name:lead.title})).toBeVisible();
  expect(screen.getByRole('note')).toHaveTextContent('收录文本可能被截断');
  expect(screen.getByText('收录文本')).toBeVisible();
  expect(screen.queryByText(/旧稿摘要|已收录正文|文章情绪|重要度 5/)).toBeNull();
  expect(screen.getByRole('link',{name:/到来源网站阅读/})).toHaveAttribute('href',lead.url);
  expect(newsApi.fetchContent).not.toHaveBeenCalled();
  expect(newsApi.translate).not.toHaveBeenCalled();
});

it('keeps verified text visible when only the previous analysis is stale', async () => {
  vi.mocked(newsApi.get).mockResolvedValue({ data: {...lead,evidence_status:'article',
    evidence_reason:'stale_analysis',importance:null,summary_zh:null,sentiment_label:null} } as never);
  visit('/news/53');
  expect(await screen.findByText('已收录正文')).toBeVisible();
  expect(screen.getByRole('note')).toHaveTextContent('已隐藏未核对的结果');
  expect(screen.queryByText('仅线索')).toBeNull();
  expect(screen.getByText('评级待复核')).toBeVisible();
});

it('distinguishes a complete wire from a rejected article', () => {
  render(<ArticleReading item={{ ...lead, evidence_status:'flash', evidence_reason:null }} />);
  expect(screen.getByText('快讯')).toBeVisible();
  expect(screen.getByText('旧稿摘要')).toBeVisible();
});

it.each(['admin','user'] as const)('limits the sampled backlog to administrators (%s)', async role => {
  useAuthStore.setState({ user: {id:12,username:'fixture',role} });
  const backlog = [1,2,3,4].map(i => ({source:'source_' + i,reason:'origin_denied',count:i,sample_id:i,
    action:'等待冷却', first_seen:'2026-12-31T20:05:00Z',last_seen:'2027-01-01T06:00:00+08:00'}));
  const row = {seen:10,articles:4,briefs:2,leads:4,translated:2,foreign:3};
  vi.mocked(newsApi.health).mockResolvedValue({data:{sources:[],reading_review:{
    quality:{trend:[{...row,at:'2027-01-02T10:08:00+08:00'}],sources:[
      {...row,source:'station',reason:'origin_denied',reason_count:3,prior:null}
    ]},
    sample:10,scanned:1,counts:{},held:2,affected:1,backlog,
  }}} as never);
  visit('/news/health');
  await screen.findByText('数据源健康度');
  if (role === 'user') {
    expect(screen.queryByRole('region', {name:'近期入库质量'})).toBeNull();
    expect(screen.queryByText(/正文待办|source_1|等待冷却/)).toBeNull();
    return;
  }
  const report = within(await screen.findByRole('region', {name:'近期入库质量'}));
  expect(report.getByText('4/8（50%）')).toBeVisible();
  expect(report.getByText('2/3')).toBeVisible();
  fireEvent.click(report.getByText(/最近 1 次抽查/));
  expect(report.getByRole('link',{name:'station'})).toHaveAttribute('href','/news?source=station');
  fireEvent.change(report.getByRole('searchbox'),{target:{value:'other'}});
  expect(report.getByText('本次没有匹配的来源样本。')).toBeVisible();
  const panel = within(screen.getByRole('region', {name:'正文待办'}));
  expect(panel.getByText(/抽样发现，非全量/)).toBeVisible();
  expect(panel.getAllByText(/01-01 04:05.*01-01 06:00/)).toHaveLength(3);
  expect(panel.getAllByRole('link')).toHaveLength(3);
  fireEvent.click(panel.getByRole('button',{name:/展开其余/}));
  expect(panel.getByRole('link',{name:/source_4/})).toHaveAttribute('href','/news/4');
  fireEvent.click(panel.getByRole('button',{name:'收起待办'}));
  expect(panel.getAllByRole('link')).toHaveLength(3);
});
