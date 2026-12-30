import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import ResearchReports from '@/pages/ResearchReports';

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), role: 'user' }));
vi.mock('@/api/client', () => ({ default: api }));
vi.mock('@/stores/auth', () => ({
  useAuthStore: (select: (s: unknown) => unknown) => select({ user: { role: api.role } }),
}));
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  api.get.mockReset();
  api.post.mockReset();
});

function show(role: string, summary: string | null, source?:string) {
  vi.stubGlobal('matchMedia', (media: string) => ({
    media, matches: false,
    addListener: vi.fn(), removeListener: vi.fn(),
    addEventListener: vi.fn(), removeEventListener: vi.fn(),
  }));
  api.role = role;
  const report = {
    id: 17, source, title: '样本公司季报点评', name: '样本', ts_code: '600519.SH',
    org_name: '样本机构', publish_date: '2026-12-23', summary,
    target_price: 123, pdf_url: 'data:text/plain,unavailable',
  };
  api.get.mockImplementation(async (path: string) => {
    if (path.endsWith('/facets')) return { data: {} };
    if (path.endsWith('/17')) return { data: report };
    return { data: { items: [report], total: 1 } };
  });
  render(
    <MemoryRouter initialEntries={['/research-reports?symbol=600519.SH']}>
      <QueryClientProvider client={new QueryClient()}>
        <ResearchReports />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

it('reads an existing guide and refreshes the list without collecting or generating', async () => {
  show('user', '已存导读');
  await screen.findByText('样本公司季报点评');
  expect(screen.getByRole('columnheader',{name:'机构'})).toBeInTheDocument();
  expect(screen.getByRole('columnheader',{name:'评级'})).toBeInTheDocument();
  expect(screen.getByText('目录导读')).toBeInTheDocument();
  expect(screen.queryByText('手动采集')).toBeNull();
  fireEvent.click(screen.getByText('刷新列表'));
  await waitFor(() => expect(api.get.mock.calls.filter(([path]) =>
    path.includes('ts_code=600519.SH'))).toHaveLength(2));
  fireEvent.click(screen.getByText('样本公司季报点评'));
  const dialog = within(await screen.findByRole('dialog'));
  expect(await dialog.findByText('已存导读')).toBeInTheDocument();
  expect(dialog.getByText('历史目标价（未核验）')).toBeInTheDocument();
  expect(dialog.getByText('暂无可用原文链接')).toBeInTheDocument();
  expect(dialog.queryByText('生成目录导读')).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
});

it('requires an explicit admin decision for upstream collection', async () => {
  show('admin', null);
  await screen.findByText('样本公司季报点评');
  expect(screen.getByText('暂无导读')).toBeInTheDocument();
  fireEvent.click(screen.getByText('手动采集'));
  expect(await screen.findByText('启动券商研报采集？')).toBeInTheDocument();
  expect(api.post).not.toHaveBeenCalled();
  api.post.mockResolvedValueOnce({ data: { status: 'partial', records: '9' } });
  fireEvent.click(screen.getByText('开始采集'));
  await screen.findByText(/部分标的采集失败，新增或更新 9 条记录/);
  expect(api.post).toHaveBeenCalledWith('/research-reports/refresh');
  expect(api.post).toHaveBeenCalledTimes(1);
});

it('opens owner-only pages explicitly, pins the selected version and clears it on revocation', async () => {
  show('user', '已存导读');
  fireEvent.click(await screen.findByText('样本公司季报点评'));
  const dialog = within(await screen.findByRole('dialog'));
  const open = await dialog.findByText('查询个人归档');
  expect(api.get.mock.calls.filter(([path]) => path.includes('/private-copy'))).toHaveLength(0);
  const data = {copy_id:33, source_ref:'broker-test', extractor:'test', sha256:'abc',
    version:'v1', pages:2, page:1, content:'原件第一页', blank_pages:1};
  api.get.mockResolvedValueOnce({data});
  fireEvent.click(open);
  expect(await dialog.findByText('原件第一页')).toBeInTheDocument();
  api.get.mockResolvedValueOnce({data:{...data,page:2,content:''}});
  fireEvent.click(dialog.getByRole('button',{name:'下一页'}));
  expect(await dialog.findByText(/本页未提取到文字/)).toBeInTheDocument();
  expect(api.get).toHaveBeenLastCalledWith('/research-reports/17/private-copy',
    expect.objectContaining({params:{page:2,copy_id:33}}));
  api.get.mockRejectedValueOnce({isAxiosError:true,response:{status:404}});
  fireEvent.click(dialog.getByRole('button',{name:'上一页'}));
  expect(await dialog.findByText(/当前账号没有可用的授权原件/)).toBeInTheDocument();
  expect(dialog.queryByText('下载存档 PDF')).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
});


it.each([['eastmoney','东方财富'],['tushare_report_rc','Tushare 盈利预测目录'],['other','未知'],[undefined,'未知']])(
  'shows the catalog channel for %s independently of the publisher and PDF',async (source,label)=>{
    show('user',null,source);
    const title=await screen.findByText('样本公司季报点评');
    expect(screen.getByRole('columnheader',{name:'获取来源'})).toBeInTheDocument();
    const row=within(title.closest('tr')!);
    expect(row.getByText('样本机构')).toBeInTheDocument();
    expect(row.getAllByText(label!)).toHaveLength(1);
    fireEvent.click(title);
    const dialog = within(await screen.findByRole('dialog'));
    expect(await dialog.findByText('获取来源 · '+label+'（研报目录）')).toBeInTheDocument();
    expect(api.post).not.toHaveBeenCalled();
  });
