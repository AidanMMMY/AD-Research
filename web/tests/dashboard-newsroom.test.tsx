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
