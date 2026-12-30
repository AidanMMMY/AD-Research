import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import Magazine from '@/pages/Dashboard/Magazine';

const api=vi.hoisted(()=>({get:vi.fn(),post:vi.fn(),put:vi.fn()}));
vi.mock('@/api/client',()=>({default:api}));
vi.mock('@/stores/auth',()=>({useAuthStore:()=> 'isolated'}));
vi.mock('@/components/NewsCard',()=>({SOURCE_LABELS:{}}));
vi.mock('@/components/Sparkline',()=>({default:()=> <svg/>}));
const sample={week:'2026-12-21',as_of:'2026-12-25',eligible:42,universe:50,
  pick:{name:'隔离样本',code:'test',quarter:0.25,without_best:0.12,window:[1,1.25],volatility:0.14}};
const story={id:5,title:'题目甲',source:'来源甲',published_at:'2026-12-29T01:25:12Z',event_category:'product'};

function view(){
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><Magazine/></MemoryRouter></QueryClientProvider>);
}
afterEach(()=>{cleanup();vi.resetAllMocks();});

it('previews saved snapshots and shows separate stories from distinct sources without generating anything',async()=>{
  api.get.mockImplementation(async(path:string)=>{
    if(path.endsWith('preview'))return {data:{markets:{'A股':sample},expected:sample.week,notebook:{cutoff:'2026-12-27',name:'文化',question:'有后续吗？'}}};
    if(path.endsWith('highlights'))return {data:[{id:'f'.repeat(32),title:'讨论',label:'专题',role:'观察员',next:'能否验证？'}]};
    return {data:{items:[story,{...story,id:6},{...story,id:9,source:'来源乙',title:'题目乙'}]}};
  });
  view();
  expect((await screen.findByText('隔离样本')).closest('a')).toHaveAttribute('href','/discovery-editions?market=A股&week=2026-12-21');
  expect(screen.getByText('+25.00%')).toBeVisible();
  expect(screen.getByText('+12.00%')).toBeVisible();
  expect(screen.getByText('题目甲').closest('a')).toHaveAttribute('href','/news/5');
  expect(screen.getByText('题目乙').closest('a')).toHaveAttribute('href','/news/9');
  expect(screen.getByText('待核实问题',{exact:false})).toBeVisible();
  expect(screen.getByText('讨论').closest('a')).toHaveAttribute('href','/agent-forum?topic='+'f'.repeat(32));
  expect(api.get).toHaveBeenCalledTimes(3);
  expect(api.post).not.toHaveBeenCalled();
  expect(api.put).not.toHaveBeenCalled();
});

it('does not fill gaps with an unrelated pair or invent a missing issue',async()=>{
  api.get.mockImplementation(async(path:string)=>{
    if(path.endsWith('preview'))throw new Error('unavailable');
    if(path.endsWith('highlights'))return {data:[]};
    return {data:{items:[story,{...story,id:6},{...story,id:8,event_category:'other',source:'来源乙'}]}};
  });
  view();
  expect(await screen.findByText('暂无已完成的讨论')).toBeVisible();
  expect(screen.getAllByText('题目甲')).toHaveLength(1);
  expect(screen.getAllByText('本期暂时无法读取')).toHaveLength(3);
  expect(screen.queryByText('并排读这两篇 →')).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
});

it('tracks each section as text reflows without changing keyboard order or fetching again', async () => {
  const disconnect = vi.fn();
  let measure = () => {};
  const observed: HTMLElement[] = [];
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback: () => void) { measure = callback; }
    observe(el: HTMLElement) { observed.push(el); }
    disconnect = disconnect;
  });
  try {
    api.get.mockImplementation(async(path:string)=>({data:path.endsWith('highlights')?[]:{}}));
    view();
    await screen.findByText('暂无已完成的讨论');
    expect(observed.map(el=>el.className)).toEqual(['mag-lead','forum-pulse','mag-notes','mag-wire']);
    const grid = observed[0].parentElement!;
    grid.style.setProperty('--journal-track','4px');
    grid.style.columnGap='24px';
    const heights=[400,640,320,300];
    observed.forEach((el,i)=>vi.spyOn(el,'getBoundingClientRect').mockImplementation(
      ()=>new DOMRect(0,0,550,heights[i])));
    const schedule = vi.spyOn(window, 'requestAnimationFrame');
    measure();
    measure();
    expect(schedule).toHaveBeenCalledTimes(1);
    await new Promise(requestAnimationFrame);
    expect(grid).toHaveAttribute('data-measured');
    const rows=()=>observed.map(el=>el.style.getPropertyValue('--journal-rows'));
    expect(rows()).toEqual(['106','166','86','81']);
    heights[1]=157;
    measure();
    await new Promise(requestAnimationFrame);
    expect(rows()).toEqual(['106','46','86','81']);
    expect(api.get).toHaveBeenCalledTimes(3);
    const cancel=vi.spyOn(window,'cancelAnimationFrame');
    measure();
    cleanup();
    expect(cancel).toHaveBeenCalledTimes(1);
    expect(disconnect).toHaveBeenCalled();
  } finally {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  }
});
