import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import type { ChainEdition, ChainStory, ChainWindow } from '@/api/aiChain';
import client from '@/api/client';
import Intelligence from '@/pages/News/Intelligence';
import Notebooks from '@/pages/Digest/Notebooks';

vi.mock('@/api/client',()=>({default:{get:vi.fn(),post:vi.fn()}}));
afterEach(()=>{cleanup();vi.resetAllMocks();});

const story: ChainStory = {
  id:11, title:'AI optical interconnect contract', title_zh:'光互连签约样例', event:'订单或签约线索',
  url:'https://example.org/11', source:'fixture', source_name:'隔离信源', published_at:'2026-12-29T17:30:00Z',
  segments:['network','datacenter'], text_state:'full', scope:'direct', merged_count:2, matched:'optical interconnect',
};
function sample(window: ChainWindow): ChainEdition {
  return {
    window, start_at:window==='7d'?'2026-12-23T00:00:00Z':'2026-12-29T00:00:00Z',
    end_at:'2026-12-30T00:00:00Z', unique_count:2,merged_count:2,limited:window==='7d',
    market_dates:['2026-12-24','2026-12-25','2026-12-28','2026-12-29','2026-12-30'],
    segments:[
      {key:'network',label:'光通信与网络',count:1,direct_count:1,source_count:1,items:[story],
        markets:[{name:'光通信模块',sector_type:'概念',net_yi:null,five_day_net_yi:null,days:4}]},
      {key:'datacenter',label:'数据中心',count:2,direct_count:1,source_count:1,
        items:[story,{...story,id:12,title:'机柜液冷需求',title_zh:null,segments:['datacenter'],event:'仅标题线索',
          url:null,text_state:'title',scope:'adjacent',matched:'机柜液冷',merged_count:0}],
        markets:[{name:'液冷服务器',sector_type:'概念',net_yi:0,five_day_net_yi:-1.25,days:5}]},
      {key:'power',label:'供电与电网',count:0,direct_count:0,source_count:0,items:[],markets:[]},
    ],
  };
}

function Location() {
  const loc=useLocation();
  return <output data-testid="path">{loc.pathname+loc.search}</output>;
}
function Back() {
  const navigate=useNavigate();
  return <button onClick={()=>navigate(-1)}>返回列表</button>;
}
function open(path:string, fixture=sample) {
  vi.mocked(client.get).mockImplementation(async (url,config)=>{
    if(url==='/digest/notebooks') return {data:{issues:[]}};
    if(url==='/news/reading-desk') return {data:{items:[]}};
    if(url==='/ai-chain') return {data:fixture(config?.params.window)};
    throw new Error('Unexpected API '+url);
  });
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={[path]}>
    <Location/>
    <Routes>
      <Route path="/intelligence" element={<Intelligence/>}/>
      <Route path="/digest" element={<Notebooks/>}/>
      <Route path="/news/:id" element={<Back/>}/>
    </Routes>
  </MemoryRouter></QueryClientProvider>);
}
const path=()=>screen.getByTestId('path').textContent;
const button=(name:RegExp)=>fireEvent.click(screen.getByRole('button',{name}));

it('leaves reading untouched until chosen, deduplicates multi-label stories and keeps both prior selections',async()=>{
  open('/intelligence?event=product&read=11&read=12');
  expect(client.get).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('link',{name:'AI 产业链'}));
  const title=await screen.findByText('光互连签约样例');
  expect(title).toHaveAttribute('href','/news/11');
  expect(screen.getByText('光通信与网络 / 数据中心')).toBeVisible();
  expect(screen.getAllByText('12-30 01:30')[0]).toBeVisible();
  expect(screen.getByText('另折叠 2 条')).toBeVisible();
  expect(screen.getByText('查出处 ↗')).toHaveAttribute('href','https://example.org/11');
  expect(screen.getByText('仅环节相关 · 机柜液冷')).toBeVisible();
  expect(screen.getAllByRole('link',{name:/核查报道/})).toHaveLength(1);
  const rows=within(screen.getByRole('table',{name:/板块主力净额/}));
  expect(rows.getByText('—')).toBeVisible();
  expect(rows.getByText('缺样 · 4/5')).toBeVisible();
  expect(rows.getByText('0.00')).toBeVisible();
  expect(rows.getByText('-1.25')).toBeVisible();
  button(/光通信与网络/);
  expect(screen.queryByText('机柜液冷需求')).toBeNull();
  expect(screen.queryByText('液冷服务器')).toBeNull();
  expect(client.get).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole('link',{name:/核查报道/}));
  expect(path()).toBe('/news/11?check=1');
  button(/返回列表/);
  expect(path()).toContain('read=11&read=12&view=ai-chain&segment=network');
  expect(await screen.findByRole('button',{name:/光通信与网络/})).toHaveAttribute('aria-pressed','true');
  expect(client.post).not.toHaveBeenCalled();
});

it('changes only the reporting window and shows missing, limited or unsupported results honestly',async()=>{
  open('/intelligence?view=ai-chain&segment=expired');
  expect(await screen.findByText(/找不到该环节/)).toBeVisible();
  expect(screen.queryByText('光互连签约样例')).toBeNull();
  button(/供电与电网/);
  expect(screen.getByText(/暂无匹配报道/)).toBeVisible();
  expect(screen.getByText(/暂无对应板块资金样本/)).toBeVisible();
  button(/近 7 天/);
  expect(await screen.findByText(/扫描达到上限/)).toBeVisible();
  expect(screen.getByText(/2026-12-23 08:00/)).toBeVisible();
  expect(path()).toContain('segment=power&window=7d');
  expect(client.get).toHaveBeenCalledTimes(2);
  expect(client.post).not.toHaveBeenCalled();
});

it('keeps current 7-day samples separate from archived notebooks and returns to their cutoff',async()=>{
  open('/digest?view=experts&cutoff=2026-12-20');
  expect(await screen.findByText(/最近八期没有对应记录/)).toBeVisible();
  expect(client.get).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('link',{name:/AI 产业链/}));
  expect(path()).toBe('/intelligence?view=ai-chain&window=7d');
  await screen.findByText('光互连签约样例');
  button(/光通信与网络/);
  fireEvent.click(screen.getByText('看资金样本 ↓'));
  expect(document.activeElement?.id).toBe('chain-markets');
  fireEvent.click(screen.getByText('回到报道 ↑'));
  expect(document.activeElement?.id).toBe('chain-news');
  button(/返回手记/);
  expect(path()).toBe('/digest?view=experts&cutoff=2026-12-20');
  expect(client.post).not.toHaveBeenCalled();
});

it('rejects a response for a different window without showing stale articles or polling',async()=>{
  open('/intelligence?view=ai-chain&window=7d',()=>sample('24h'));
  expect(await screen.findByText(/未能读取产业链线索/)).toBeVisible();
  expect(screen.queryByText('光互连签约样例')).toBeNull();
  expect(client.get).toHaveBeenCalledTimes(1);
});

it('opens the dated research question in place and keeps the selected segment on close',async()=>{
  open('/intelligence?view=ai-chain&window=7d&segment=network');
  await screen.findByText('光互连签约样例');
  expect(screen.queryByText(/起草 WEC/)).toBeNull();
  fireEvent.click(screen.getByRole('link',{name:/回看两期披露/}));
  expect(screen.getByText(/起草 WEC/)).toBeVisible();
  fireEvent.click(screen.getByText('截至 11 月 7 日'));
  expect(screen.queryByText(/申请材料齐备/)).toBeNull();
  fireEvent.click(screen.getByText(/收起研究问题/));
  expect(path()).toBe('/intelligence?view=ai-chain&window=7d&segment=network');
  expect(screen.getByRole('link',{name:/回看两期披露/})).toBeVisible();
  expect(client.get).toHaveBeenCalledTimes(1);
  expect(client.post).not.toHaveBeenCalled();
});

it('labels a long podcast description as notes without upgrading title-only feeds',async()=>{
  open('/intelligence?view=ai-chain',window=>{
    const edition=sample(window);
    for (const segment of edition.segments) {
      segment.items=segment.items.map(item=>({...item,source:'pod_example'}));
    }
    return edition;
  });
  expect(await screen.findByText('播客说明')).toBeVisible();
  expect(screen.getByText('仅标题')).toBeVisible();
  expect(screen.queryByText('有来源文本')).toBeNull();
});
