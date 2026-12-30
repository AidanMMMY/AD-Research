import peerSamples from '../../app/services/filing_peers.json';
import { cleanup, within, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useNavigate, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, expect, it, vi } from 'vitest';
import PeerComparison from '@/pages/CninfoReports/PeerComparison';

const get=vi.hoisted(()=>vi.fn());
vi.mock('@/api/client',()=>({default:{get}}));
afterEach(()=>{cleanup();get.mockReset();});
function view() {
  const open=vi.fn();
  render(<MemoryRouter><QueryClientProvider client={new QueryClient()}><PeerComparison openReport={open}/></QueryClientProvider></MemoryRouter>);
  return open;
}
it('loads only when requested and exposes both inputs for a computed percentage',async()=>{
  const cell={header:22,page:23,table:'合并利润表',label:'其中：营业收入',current:'200000000',prior:'100000000',growth:'100.00'};
  get.mockResolvedValue({data:{as_of:'2026-12-26T21:29:00+08:00',companies:[
    {name:'甲',symbol:'600000.SH',report_id:31,margin:'-50.00',cells:{sales:cell,operating:{...cell,table:'合并现金流量表',current:'-100000000',page:30}}},
    {name:'乙',symbol:'600001.SH',issue:'版本待核对'},
  ]}});
  const open=view();
  expect(get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('同业对照'));
  expect(await screen.findByText(/乙 · 版本待核对/)).toBeVisible();
  fireEvent.click(screen.getByRole('button',{name:/甲 经营现金流 \/ 营收/}));
  expect(screen.getByText(/合并利润表 · 表头第 22 页/)).toBeVisible();
  expect(screen.getByText(/合并现金流量表 .*第 30 页/)).toBeVisible();
  fireEvent.click(screen.getByText('查看站内报告'));
  expect(open).toHaveBeenCalledWith(31);
  expect(get).toHaveBeenCalledTimes(1);
});
it('keeps failures distinct from missing samples',async()=>{
  get.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({data:{companies:[]}});
  view();
  fireEvent.click(screen.getByText('同业对照'));
  fireEvent.click(await screen.findByText('重试'));
  expect(await screen.findByText('暂无可核对样本')).toBeVisible();
});

function NewsDestination() {
  const back = useNavigate();
  return <button onClick={() => back(-1)}>返回对照</button>;
}

function Sheet({ open }: { open: (id: number) => void }) {
  const { search } = useLocation();
  return <><output aria-label="查询条件">{search}</output><PeerComparison openReport={open} /></>;
}

function businessView(overrides = {}, issuer = '600779.SH') {
  const open = vi.fn();
  const companies = peerSamples.map((c, i) => ({
    ...c, report_id: 30 + i, source: 'cninfo',
    url: `https://static.cninfo.com.cn/finalpage/${c.date}/${c.announcement}.PDF`,
    ...(i === 0 ? overrides : {}),
  }));
  get.mockResolvedValue({ data: { as_of: '2026-12-26T21:29:00+08:00', companies } });
  render(<MemoryRouter initialEntries={[`/cninfo-reports?peers=liquor-2025&issuer=${issuer}&metric=sales&type=annual`]}>
    <QueryClientProvider client={new QueryClient()}>
      <Routes>
        <Route path="/cninfo-reports" element={<Sheet open={open} />} />
        <Route path="/news" element={<NewsDestination />} />
      </Routes>
    </QueryClientProvider>
  </MemoryRouter>);
  return open;
}

it('keeps business pages, financial cells and topic searches tied to the selected issuer', async () => {
  const open = businessView();
  const panel = () => within(screen.getByRole('region', { name:'主营业务与资讯' }));
  await screen.findByText(/第一坊/);
  for (const [i, c] of peerSamples.entries()) {
    fireEvent.click(panel().getByRole('button', { name:c.name }));
    expect(screen.getByText(new RegExp(c.name + ' · 营业收入'))).toBeVisible();
    for (const p of [[18,19,25],[8,13,20],[9,14,22]][i]) {
      expect(panel().getByRole('link', { name:new RegExp('第 ' + p + ' 页') })).toHaveAttribute(
        'href', `https://static.cninfo.com.cn/finalpage/${c.date}/${c.announcement}.PDF#page=${p}`,
      );
    }
    fireEvent.click(panel().getByRole('button', {name:'打开站内年报'}));
    expect(open).toHaveBeenLastCalledWith(30 + i);
    const link = panel().getByRole('link', { name:'开瓶率' });
    const search = new URL(link.getAttribute('href')!, 'http://localhost').searchParams;
    expect(Object.fromEntries(search)).toEqual({from:'2026-12-23',to:'2026-12-23',q:'开瓶率'});
    expect(panel().getByText(i === 1 ? /未提今世缘/ : /提及一次/)).toBeVisible();
  }
  fireEvent.click(panel().getByRole('link', { name:'开瓶率' }));
  fireEvent.click(screen.getByText('返回对照'));
  expect(panel().getByRole('button', { name:'口子窖' })).toHaveAttribute('aria-pressed','true');
  expect(screen.getByLabelText('查询条件')).toHaveTextContent('type=annual');
  fireEvent.click(screen.getByRole('button', { name:/今世缘 经营现金净流量/ }));
  expect(panel().getByRole('button', { name:'今世缘' })).toHaveAttribute('aria-pressed','true');
  expect(get).toHaveBeenCalledTimes(1);
});

it.each([{ issue:'版本待核' }, { sha256:'mismatch' }, { announcement:'wrong' }, { date:'2026-02-04' }])(
  'withholds curated facts when the selected report cannot be verified %o', async (overrides) => {
    businessView(overrides);
    const panel = within(await screen.findByRole('region',{name:'主营业务与资讯'}));
    expect(panel.getByText(/暂不展示主营业务/)).toBeVisible();
    expect(panel.queryAllByRole('link')).toHaveLength(0);
    fireEvent.click(panel.getByRole('button', {name:'今世缘'}));
    expect(panel.getByText(/国缘/)).toBeVisible();
  },
);

it('keeps the page references and internal report when the upstream link is unavailable', async () => {
  const open = businessView({ url: null });
  const panel = within(await screen.findByRole('region',{name:'主营业务与资讯'}));
  expect(panel.getByText('第 19 页')).toBeVisible();
  expect(panel.queryByRole('link', {name:/第 19 页/})).toBeNull();
  fireEvent.click(panel.getByRole('button', {name:'打开站内年报'}));
  expect(open).toHaveBeenCalledWith(30);
});

it('reconciles cash-flow subtotals, tracks the comparative year and links both pages', async()=>{
  businessView();
  const panel=within(await screen.findByRole('region',{name:'现金流研究问题'}));
  expect(panel.getByText(/为什么只有今世缘/)).toBeVisible();
  expect(panel.getByText('-21.20')).toBeVisible();
  expect(panel.getByText('+8.30')).toBeVisible();
  expect(panel.getByText('-24.17')).toBeVisible();
  expect(panel.getByText(/回款放慢 · 未知/)).toBeInTheDocument();
  expect(panel.getByRole('link',{name:'起草口子窖跟踪判断 →'})).toHaveAttribute('href','/research-desk?symbol=603589.SH&question=liquor-2025');
  for (const page of [80,81]) expect(panel.getAllByText('第 '+page+' 页 ↗')[0]).toHaveAttribute('href',
    'https://static.cninfo.com.cn/finalpage/2026-04-23/1225145285.PDF#page='+page);
});
it.each([{sha256:'replaced'}, {cells:{...peerSamples[0].cells,operating:{...peerSamples[0].cells.operating,prior:'0.00'}}}])(
  'withholds the group conclusion on a changed original or subtotal',async override=>{
    businessView(override);
    const panel=within(await screen.findByRole('region',{name:'现金流研究问题'}));
    expect(panel.getByText(/暂不比较/)).toBeVisible();
    expect(panel.queryByRole('link')).toBeNull();
  });
