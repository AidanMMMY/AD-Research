import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import client from '@/api/client';
import LiquorUpdates from '@/pages/CninfoReports/LiquorUpdates';
import { questionSource } from '@/pages/CninfoReports/liquorEvidence';
import ResearchDesk from '@/pages/ResearchDesk';
import sample from '../../app/services/liquor_q1.json';

vi.mock('@/api/client',()=>({default:{get:vi.fn(),request:vi.fn()}}));
const path='/cninfo-reports/peers/liquor-updates';
const symbol='603369.SH';
const baseline={...sample[symbol],url:'https://static.cninfo.com.cn/finalpage/2026-04-29/1225244905.PDF'};
const company={symbol,name:'今世缘',limited:false,baseline,records:[]};
const data={cutoff:'2026-12-26T21:29:00+08:00',checked_at:'2026-12-31T14:50:00+08:00',companies:[company]};
const item={id:35,version:7,created_on:'2026-12-30',symbol,thesis:'个人待验证假设\n'+questionSource(symbol),
  contrary:'私有反证',due_on:'2027-01-05',reviews:[],shared:[],filing:null};
const order='白酒核对 · 603369.SH · 巨潮公告 1225244905 · 2026-04-29 披露';

function mount(desk=false, snapshot:unknown=data, entry:unknown=item) {
  vi.mocked(client.get).mockImplementation(async url=>{
    if (url==='/research-desk') return {data:{cases:[entry],today:'2026-12-31',incoming:[]}};
    if (url===path && snapshot) return {data:snapshot};
    throw new Error('unavailable');
  });
  vi.mocked(client.request).mockResolvedValue({data:{ok:true}});
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={['/research-desk?case=35']} future={{v7_startTransition:true,v7_relativeSplatPath:true}}>
      {desk ? <ResearchDesk/> : <LiquorUpdates/>}
    </MemoryRouter>
  </QueryClientProvider>);
}
beforeEach(()=>{
  const style=window.getComputedStyle.bind(window);
  vi.stubGlobal('getComputedStyle',(el:Element)=>style(el));
});
afterEach(()=>{cleanup();vi.resetAllMocks();vi.unstubAllGlobals();});

it('reads scoped public evidence on demand, distinguishes earlier figures, and never opens a private record', async()=>{
  mount();
  expect(client.get).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button',{name:/回看一季报/}));
  expect(await screen.findByText(/2026-12-26 后，库内暂无/)).toBeVisible();
  expect(screen.getByText(/反例 · 营收下降/)).toBeVisible();
  expect(screen.getByText('+1.11')).toBeVisible();
  fireEvent.click(screen.getByText(/原值与页码/));
  expect(screen.getByRole('link',{name:'PDF 第 8 页 ↗'})).toHaveAttribute('href',baseline.url+'#page=8');
  expect(screen.queryByText('带入核对草稿')).toBeNull();
  expect(client.get).toHaveBeenCalledTimes(1);
  expect(client.request).not.toHaveBeenCalled();
});

it('requires explicit input and saves only to the pinned original case, with dates and page references', async()=>{
  mount(true);
  await screen.findByText(/2026-12-30 后，库内暂无/);
  const fetch=vi.mocked(client.get).mock.calls.find(c=>c[0]===path);
  expect(fetch).toEqual([path,{signal:expect.any(AbortSignal)}]);
  fireEvent.click(screen.getByText('带入核对草稿'));
  const area=await screen.findByLabelText('依据与新判断');
  expect(area).toHaveValue('');
  await waitFor(()=>expect(screen.getByText(/保存时附上本次核对材料/)).toBeVisible());
  expect(client.request).not.toHaveBeenCalled();
  fireEvent.change(area,{target:{value:'这只能说明本期变化。'}});
  fireEvent.submit(document.querySelector('.rd-form')!);
  await waitFor(()=>expect(client.request).toHaveBeenCalledTimes(1));
  const body=vi.mocked(client.request).mock.calls[0][0];
  expect(body.url).toBe('/research-desk/cases/35/reviews');
  expect(body.data).toMatchObject({version:7,verdict:'uncertain',report_id:null});
  expect(body.data.evidence).toContain('这只能说明本期变化。\n\n'+order);
  expect(body.data.evidence).toContain('销售收现增减 110862931.87（PDF 第 10 页）');
  expect(body.data.evidence).toContain(baseline.sha256);
  expect(body.data.evidence.endsWith(baseline.url)).toBe(true);
});

it('does not count personal same-day filings as later, reattach a saved announcement or infer a verdict',async()=>{
  const entry={...item,reviews:[{day:'2026-12-31',original_due:'2027-01-01',verdict:'uncertain',evidence:'历史记录\n'+order}]};
  const records=[{date:'2026-12-30',announcement:'1234123412',title:'样本 · 同日修订',registered:'2026-12-31',
    revision:true,later:true,extracted:false,url:null}];
  mount(true,{...data,companies:[{...company,records}]},entry);
  await screen.findByText(/该版本已附/);
  expect(screen.getByText(/2026-12-30 后，库内暂无/)).toBeVisible();
  expect(screen.getByText(/先核对原版本/)).toBeVisible();
  expect(screen.queryByText('带入核对草稿')).toBeNull();
  expect(client.request).not.toHaveBeenCalled();
});

it('does not associate an unrelated note on the same stock or pass its text to the evidence API',async()=>{
  mount(true,data,{...item,thesis:'未保留年报出处的独立记录'});
  await screen.findByRole('heading',{name:'未保留年报出处的独立记录'});
  expect(screen.queryByText(/回看一季报/)).toBeNull();
  expect(vi.mocked(client.get).mock.calls.some(c=>c[0]===path)).toBe(false);
});

it('marks failed requests explicitly instead of reporting zero new evidence',async()=>{
  mount(false,null);
  fireEvent.click(screen.getByRole('button',{name:/回看一季报/}));
  await screen.findByText(/披露核对暂不可用/);
  expect(screen.queryByText(/库内暂无/)).toBeNull();
});

it('distinguishes missing originals and delayed uploads from newly disclosed reports',async()=>{
  const records=[{date:'2026-08-18',announcement:'1225476449',title:'半年报',registered:'2026-12-30',late_entry:true},
    {date:'2026-12-29',announcement:'1234123412',title:'隔离样本',registered:'2026-12-31',later:true}];
  mount(false,{...data,companies:[{...company,baseline:null,records}]});
  fireEvent.click(screen.getByRole('button',{name:/回看一季报/}));
  await screen.findByText('有后续披露待核对');
  expect(screen.getByText(/旧披露，截面后补录/)).toBeVisible();
  expect(screen.getByText(/一季报原件、版本或时点待核/)).toBeVisible();
  expect(screen.queryByText(/反例 · 营收下降/)).toBeNull();
});
