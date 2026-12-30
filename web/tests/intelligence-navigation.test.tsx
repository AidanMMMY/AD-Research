import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import Intelligence from '@/pages/News/Intelligence';
import client from '@/api/client';

vi.mock('@/api/client',()=>({default:{get:vi.fn(),post:vi.fn()}}));
vi.mock('@/pages/Learning/KnowledgeFeed',()=>({default:()=> <div>主题材料</div>}));
vi.mock('@/components/NewsCard',()=>({default:()=>null, SOURCE_LABELS:{}, EventCategoryTag:()=>null}));
afterEach(()=>{cleanup();vi.resetAllMocks();});

function Path() {
  const loc = useLocation();
  return <output data-testid="path">{loc.pathname+loc.search}</output>;
}

function start(path:string) {
  const items = [10,20,30].map(id=>({id,title:'报道'+id,summary_zh:'摘要'+id,
    source:'样本'+id,published_at:'2026-12-29T09:23:00Z',event_category:'product'}));
  vi.mocked(client.get).mockImplementation(async url=>({data:url==='/news/reading-desk'?
    {items,start:'2026-12-28T12:00:00Z',end:'2026-12-29T12:00:00Z'}:{items:[],total:0}}));
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={[path]}>
    <Path/><Intelligence/>
  </MemoryRouter></QueryClientProvider>);
}

it('preserves both selected articles and the topic across reading, review and bookmarks',async()=>{
  start('/intelligence?event=product');
  fireEvent.click(await screen.findByText('手动对读'));
  fireEvent.click(screen.getAllByText('加入对读')[0]);
  fireEvent.click(screen.getAllByText('加入对读')[0]);
  const nav = (name:string) => fireEvent.click(screen.getByRole('link',{name}));
  nav('深度阅读');
  nav('24 小时摘要');
  expect(screen.getAllByText('查看报道')).toHaveLength(2);
  nav('深读收藏');
  expect(await screen.findByText('还没有收藏')).toBeTruthy();
  expect(screen.getByTestId('path').textContent).toBe('/intelligence?event=product&manual=1&read=10&read=20&view=bookmarks');
  nav('深度阅读');
  nav('24 小时摘要');
  expect(await screen.findAllByText('已选中')).toHaveLength(2);
  expect(screen.getByTestId('path').textContent).toBe('/intelligence?event=product&manual=1&read=10&read=20');
  expect(client.post).not.toHaveBeenCalled();
});

it('warns when one saved source left the window and never substitutes another',async()=>{
  start('/intelligence?view=compare&read=15&read=30');
  expect(await screen.findByText(/不在当前摘要窗口/)).toBeTruthy();
  expect(screen.getAllByText('查看报道')).toHaveLength(1);
  expect(screen.getByText('查看报道')).toHaveAttribute('href','/news/30');
  expect(screen.queryByText('带入 AI 助手')).toBeNull();
  expect(client.post).not.toHaveBeenCalled();
});

it('does not present unrelated stories as evidence when entering via the home slogan',async()=>{
  start('/intelligence?view=compare');
  const input=await screen.findByRole('searchbox',{name:'查找报道'});
  expect(screen.queryAllByRole('article')).toHaveLength(0);
  fireEvent.change(input,{target:{value:'摘要20'}});
  expect(screen.getAllByRole('article')).toHaveLength(1);
  expect(screen.getByRole('link',{name:/核查这条说法/})).toHaveAttribute('href','/news/20?check=1');
  expect(screen.queryByText('加入对读')).toBeNull();
  expect(client.get).toHaveBeenCalledTimes(1);
  expect(client.post).not.toHaveBeenCalled();
});

it('does not fall back to all topics when a saved reading filter leaves the window',async()=>{
  start('/intelligence?event=expired');
  expect(await screen.findByText(/原主题在本期没有摘要/)).toBeVisible();
  expect(screen.queryByRole('article')).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'全部'}));
  expect(screen.getAllByRole('article')).toHaveLength(3);
  expect(client.post).not.toHaveBeenCalled();
});
