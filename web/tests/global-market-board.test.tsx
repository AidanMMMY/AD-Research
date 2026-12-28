import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router-dom';
import GlobalMarkets from '@/pages/GlobalMarkets';
import { buildGlobalMarketsContext } from '@/utils/helpContext';

const feed=vi.hoisted(()=>vi.fn());
const history=vi.hoisted(()=>vi.fn());
vi.mock('@/api/news',()=>({newsApi:{marketEvents:feed}}));
vi.mock('@/api/macro',()=>({macroApi:{recent:history}}));
vi.mock('@/hooks/useAIHelp',()=>({useAIHelp:()=>({open:vi.fn()})}));
vi.mock('@/hooks/useChartMotion',()=>({useChartMotion:()=>undefined}));
vi.mock('@/components/Sparkline',()=>({default:({data,color}:{data:number[];color:string})=>
  <span data-testid="trend" data-color={color}>{data.join(',')}</span>}));
afterEach(()=>{cleanup();vi.unstubAllGlobals();feed.mockReset();history.mockReset();});
const item={id:1,event_category:'central_bank',title:'Original',title_zh:'央行公告',importance:4,source:'wire',published_at:'2026-12-25T23:33:00Z'};
const result={as_of:'2026-12-26T00:00:00Z',items:[item]};
function view(){
  vi.stubGlobal('matchMedia',()=>({matches:false,addListener:vi.fn(),removeListener:vi.fn(),addEventListener:vi.fn(),removeEventListener:vi.fn()}));
  const points=[5,5.1,5.2,5.3,5.4,5.35].map((value,i)=>({value,period:'2026-12-2'+i}));
  history.mockResolvedValue({data:{
    us_dgs10:{name_zh:'十年期',unit:'%',source:'fred',points},
    global_sp500:{name_zh:'测试指数',unit:'指数',source:'test',points},
  }});
  return render(<MemoryRouter initialEntries={['/global']}><QueryClientProvider client={new QueryClient()}>
    <GlobalMarkets/>
  </QueryClientProvider></MemoryRouter>);
}

it('keeps point-in-time changes independent of trend and reuses the same event call',async()=>{
  feed.mockResolvedValue({data:result});
  const {container}=view();
  expect(await screen.findByRole('link',{name:/央行公告/})).toHaveAttribute('href','/news/1');
  expect(screen.getByText('12-26 07:33')).toBeInTheDocument();
  expect(screen.getByText('央行 · wire')).toBeInTheDocument();
  expect(container.querySelector('a[href="/global/us_dgs10?source=fred"] .quote-move')).toHaveTextContent('-5.0bp');
  expect(container.querySelector('.gm-indices .quote-move')).toHaveTextContent('-0.93%');
  fireEvent.click(screen.getByRole('button',{name:'近 5 期'}));
  expect(container.querySelector('a[href="/global/us_dgs10?source=fred"] .quote-move')).toHaveTextContent('+35.0bp');
  expect(container.querySelector('.gm-indices .quote-move')).toHaveTextContent('+7.00%');
  expect(container.querySelector('.gm-indices [data-testid=trend]')).toHaveTextContent('5,5.1,5.2,5.3,5.4,5.35');
  expect(container.querySelector('.gm-indices [data-testid=trend]')).toHaveAttribute('data-color','var(--text-secondary)');
  expect(feed).toHaveBeenCalledTimes(1);
});
it('shows a recoverable timeout separately from an empty sample',async()=>{
  feed.mockRejectedValueOnce({isAxiosError:true,code:'ECONNABORTED'}).mockResolvedValueOnce({data:{...result,items:[]}});
  view();
  expect(await screen.findByRole('alert')).toHaveTextContent('事件请求超时');
  expect(feed).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button',{name:'重试'}));
  expect(await screen.findByText(/尚未收录符合条件/)).toBeVisible();
  expect(feed).toHaveBeenCalledTimes(2);
});
it('uses bp and the same seven-day threshold for the analysis context',()=>{
  const data=buildGlobalMarketsContext([{code:'us_dgs10',category:'rate',region:'us',name:'十年期',
    latest:5,unit:'%',asOf:'2026-12-26',changePct:null,changeBp:0.02}],[],168,4);
  expect(data).toContain('168h · 重要性≥4');
  expect(data).toContain('"change_bp": 2');
  expect(data).not.toContain('change_pct');
});

it('keeps events available when the series response is empty and shows no placeholder rows',async()=>{
  history.mockResolvedValueOnce({data:{}});
  feed.mockResolvedValueOnce({data:result});
  const {container}=view();
  expect(await screen.findByText('暂无全球市场数据')).toBeVisible();
  expect(await screen.findByText('央行公告')).toBeVisible();
  expect(container.querySelectorAll('.gm-quote')).toHaveLength(0);
});

it('keeps the same quote metadata and event feed across overview, expanded and single groups', async () => {
  feed.mockResolvedValue({data:result});
  const {container}=view();
  await screen.findByRole('link',{name:/央行公告/});
  const byCode=(code:string)=>container.querySelector('a.gm-quote[href^="/global/'+code+'"]');
  const change=(name:string | RegExp)=>fireEvent.click(screen.getByRole('button',{name}));
  const index=byCode('global_sp500')?.textContent;
  const rate=byCode('us_dgs10')?.textContent;
  expect(index).toContain('test · 指数');
  expect(rate).toContain('fred');
  expect(byCode('us_dgs10')?.querySelector('.gm-date')).toHaveTextContent('2026-12-25');
  change(/展开全部/);
  expect(byCode('global_sp500')?.textContent).toEqual(index);
  change('主要指数');
  expect(byCode('global_sp500')?.textContent).toEqual(index);
  expect(byCode('us_dgs10')).toBeNull();
  change('美债利率');
  expect(screen.getByRole('heading',{name:/美债利率/})).toBeVisible();
  expect(byCode('us_dgs10')?.textContent).toEqual(rate);
  expect(byCode('global_sp500')).toBeNull();
  change('全景');
  expect(byCode('global_sp500')?.textContent).toEqual(index);
  expect(byCode('us_dgs10')?.textContent).toEqual(rate);
  expect(screen.getByRole('link',{name:/央行公告/})).toBeVisible();
  expect(history).toHaveBeenCalledTimes(1);
  expect(feed).toHaveBeenCalledTimes(1);
});
