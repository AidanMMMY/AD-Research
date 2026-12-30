import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import Newsroom from '@/pages/Dashboard/Newsroom';

const get=vi.hoisted(()=>vi.fn());
vi.mock('@/api/client',()=>({default:{get}}));
vi.mock('@/components/NewsCard',()=>({SOURCE_LABELS:{}}));
const item={id:8,kind:'fetching',source:'test',at:'2026-12-29T00:00:00Z',title:'报道'};
function mount(){
  const client=new QueryClient();
  render(<QueryClientProvider client={client}><MemoryRouter><Newsroom/></MemoryRouter></QueryClientProvider>);
  return client;
}
afterEach(()=>{cleanup();vi.useRealTimers();get.mockReset();});

it('links to the same article and only polls the read endpoint as its status changes',async()=>{
  get.mockResolvedValueOnce({data:{items:[item]}})
    .mockResolvedValue({data:{items:[{...item,kind:'stored'},{...item,kind:'received'}]}});
  const client=mount();
  expect((await screen.findByText('获取正文中')).closest('a')).toHaveAttribute('href','/news/8');
  fireEvent.click(screen.getByRole('button',{name:/处理记录/}));
  expect(screen.getByRole('button',{name:/收起/})).toHaveAttribute('aria-expanded','true');
  await client.refetchQueries();
  expect(await screen.findByText('正文已入库')).toBeVisible();
  expect(screen.getByText('新收录')).toBeVisible();
  expect(screen.queryByText('获取正文中')).toBeNull();
  expect(get.mock.calls.map(c=>c[0])).toEqual(['/news/newsroom','/news/newsroom']);
});
it('retires stale progress when the next response stalls',async()=>{
  vi.useFakeTimers();
  get.mockResolvedValueOnce({data:{items:[item]}}).mockReturnValue(new Promise(()=>{}));
  mount();
  await act(async()=>vi.advanceTimersByTimeAsync(100));
  expect(screen.getByText('获取正文中')).toBeVisible();
  await act(async()=>vi.advanceTimersByTimeAsync(23000));
  expect(screen.getByText('动态暂不可用')).toBeVisible();
  expect(get).toHaveBeenCalledTimes(2);
});
it('distinguishes no activity from a failed read',async()=>{
  get.mockResolvedValueOnce({data:{items:[]}}).mockRejectedValue(new Error('offline'));
  const client=mount();
  expect(await screen.findByText('近 15 分钟暂无处理记录')).toBeVisible();
  await client.refetchQueries();
  expect(await screen.findByText('动态暂不可用')).toBeVisible();
});

it('exposes the feed immediately and only animates new events, keeping a keyboard reader in place',async()=>{
  const items=Array.from({length:9},(_,id)=>({...item,id:id+1,title:'报道 '+id,kind:'received'}));
  const feed={observed_at:'2026-12-29T00:00:01Z',items};
  get.mockResolvedValueOnce({data:feed}).mockResolvedValue({data:{...feed,items:[{...item,id:20},...items]}});
  const client=mount();
  const link=(await screen.findByText('报道 4')).closest('a')!;
  expect(screen.getAllByRole('listitem')).toHaveLength(9);
  expect(screen.getByText(/北京时间 08:00:01/)).toBeVisible();
  expect(link).toHaveAttribute('data-new','false');
  link.focus();
  await act(async()=>{await client.refetchQueries();});
  expect((await screen.findByText('获取正文中')).closest('a')).toHaveAttribute('data-new','true');
  expect(link).toHaveFocus();
  expect(link).toHaveAttribute('data-new','false');
  get.mockRejectedValueOnce(new Error('offline'));
  await act(async()=>{await client.refetchQueries();});
  expect(await screen.findByText('动态暂不可用')).toBeVisible();
  expect(screen.queryAllByRole('listitem')).toHaveLength(0);
  await act(async()=>{await client.refetchQueries();});
  expect(await screen.findByText('报道 4')).toBeVisible();
});

it('keeps the collapsed viewport through empty, live and unavailable responses', async () => {
  get.mockResolvedValueOnce({data:{items:[]}})
    .mockResolvedValueOnce({data:{items:[item]}})
    .mockRejectedValueOnce(new Error('offline'));
  const client = mount();
  const toggle = screen.getByRole('button', {name:/处理记录/});
  const viewport = document.getElementById(toggle.getAttribute('aria-controls')!);
  expect(viewport).toHaveAttribute('data-expanded', 'false');
  expect(await screen.findByText('近 15 分钟暂无处理记录')).toBeVisible();
  await act(async () => { await client.refetchQueries(); });
  expect(viewport).toContainElement(await screen.findByText('获取正文中'));
  await act(async () => { await client.refetchQueries(); });
  expect(viewport).toContainElement(await screen.findByText('动态暂不可用'));
  expect(viewport).toHaveAttribute('data-expanded', 'false');
  fireEvent.click(toggle);
  expect(viewport).toHaveAttribute('data-expanded', 'true');
});

it('distinguishes six real stages without replaying completed events on a refresh',async()=>{
  const kinds=['received','fetching','stored','translating','title','body'];
  const items=kinds.map((kind,id)=>({...item,id:id+1,kind}));
  get.mockResolvedValueOnce({data:{items:[]}})
    .mockResolvedValueOnce({data:{items,observed_at:'2026-12-29T00:00:01Z'}})
    .mockResolvedValue({data:{items,observed_at:'2026-12-29T00:00:11Z'}});
  const client=mount();
  await screen.findByText('近 15 分钟暂无处理记录');
  await act(async()=>{await client.refetchQueries();});
  const links=await screen.findAllByRole('link');
  expect(links).toHaveLength(6);
  links.forEach((link,index)=>{
    const mark=link.querySelector('[data-stage]');
    expect(mark).toHaveAttribute('data-stage',kinds[index]);
    expect(mark).toHaveAttribute('data-busy',String([1,3].includes(index)));
    expect(mark?.querySelector('svg')).toHaveAttribute('aria-hidden','true');
    expect(link).toHaveAttribute('data-new','true');
  });
  links[2].focus();
  await act(async()=>{await client.refetchQueries();});
  await screen.findByText(/北京时间 08:00:11/);
  expect(links[2]).toHaveFocus();
  links.forEach(link=>expect(link).toHaveAttribute('data-new','false'));
});
