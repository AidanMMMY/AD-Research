import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import AgentForum from '@/pages/AgentForum';

const api=vi.hoisted(()=>({get:vi.fn(),post:vi.fn()}));
vi.mock('@/api/client',()=>({default:api}));
vi.mock('@/stores/auth',()=>({useAuthStore:()=> 'local-test'}));
vi.mock('@/components/NewsCard',()=>({SOURCE_LABELS:{}}));
const source={label:'消费',category:'专题',question:'是否出现新的消费习惯？',cutoff:'2026-12-27',
  review:'conflict',refs:[{id:99,source:'example',title:'消费券与演出',date:'2026-12-23T12:00:00Z'}]};
const id='f'.repeat(32);
const posts=[1,2,3,4].map(turn=>({turn,seq:turn,body:'观点第'+turn+'条',next:'待查问题'+turn,source:1,quote:'消费券与演出',
  role:'观察员',at:'2026-12-28T01:00:01Z',protocol:'v1',model:'DeepSeek-Flash'}));
const topic={id,source,posts,mine:true,running:false,expired:false,version:14,history:[],shared:false};
const board={owner:true,available:true,topics:[topic],choices:[],more:false,calls_left:8,topics_left:2};
function view(data:unknown) {
  api.get.mockResolvedValue({data});
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><AgentForum/></MemoryRouter></QueryClientProvider>);
}
afterEach(()=>{cleanup();vi.resetAllMocks();});

it('requires an explicit owner request and sends only the trusted choice id',async()=>{
  view({...board,topics:[],choices:[{id,...source}]});
  const start=await screen.findByText('发起私密讨论');
  expect(api.post).not.toHaveBeenCalled();
  api.post.mockReturnValue(new Promise(()=>{}));
  fireEvent.click(start);
  await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/agent-forum',{id,version:0,action:'open'}));
  expect(start).toBeDisabled();
});

it('isolates independent views, follows sources, and requires confirmation to share',async()=>{
  view(board);
  fireEvent.click(await screen.findByText('独立与核验'));
  expect(screen.queryByText('观点第1条')).toBeNull();
  expect(screen.getByText('观点第2条')).toBeVisible();
  fireEvent.click(screen.getByText('待追踪'));
  expect(screen.getByText(/待查问题2/)).toBeVisible();
  expect(screen.getByText(/消费券与演出 ↗/).closest('a')).toHaveAttribute('href','/news/99');
  fireEvent.click(screen.getByText('分享给登录成员'));
  expect(api.post).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('确认分享'));
  await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/agent-forum',{id,version:14,action:'share'}));
});

it('keeps a reader read-only and distinguishes empty from a load failure',async()=>{
  view({owner:false,choices:[],topics:[]});
  expect(await screen.findByText('还没有分享的讨论')).toBeVisible();
  expect(screen.queryByText(/选题库/)).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
});

it('does not resume an uncertain attempt on a read',async()=>{
  view({...board,topics:[{...topic,running:true,expired:true,posts:[]}]});
  expect(await screen.findByText(/本轮长时间未返回/)).toBeVisible();
  expect(api.post).not.toHaveBeenCalled();
});
