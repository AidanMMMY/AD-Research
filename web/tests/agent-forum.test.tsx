import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import AgentForum from '@/pages/AgentForum';

const api=vi.hoisted(()=>({get:vi.fn(),post:vi.fn(),put:vi.fn()}));
vi.mock('@/api/client',()=>({default:api}));
vi.mock('@/stores/auth',()=>({useAuthStore:()=> 'local-test'}));
vi.mock('@/components/NewsCard',()=>({SOURCE_LABELS:{}}));
const source={label:'消费',category:'专题',question:'是否出现新的消费习惯？',cutoff:'2026-12-27',
  review:'conflict',refs:[{id:99,source:'example',title:'消费券与演出',date:'2026-12-23T12:00:00Z'}]};
const id='f'.repeat(32);
const posts=[1,2,3,4].map(turn=>({turn,seq:turn,body:'观点第'+turn+'条',next:'待查问题'+turn,source:1,quote:'消费券与演出',
  role:'观察员',at:'2026-12-28T01:00:01Z',protocol:'v1',model:'DeepSeek-Flash'}));
const topic={id,source,posts,mine:true,running:false,expired:false,version:14,history:[],shared:true};
const board={owner:true,available:true,topics:[topic],choices:[],more:false,calls_left:8,topics_left:2};
function view(data:unknown) {
  api.get.mockResolvedValue({data});
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><AgentForum/></MemoryRouter></QueryClientProvider>);
}
afterEach(()=>{cleanup();vi.resetAllMocks();});

it('requires an explicit owner request and sends only the trusted choice id',async()=>{
  view({...board,topics:[],choices:[{id,...source}]});
  const start=await screen.findByText('发起讨论');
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
  expect(screen.getByText(/登录成员可见/)).toBeVisible();
  expect(screen.queryByText('分享给登录成员')).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
});

it('keeps a reader read-only and distinguishes empty from a load failure',async()=>{
  view({owner:false,choices:[],topics:[]});
  expect(await screen.findByText('还没有已完成的讨论')).toBeVisible();
  expect(screen.queryByText(/选题库/)).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
});

it('does not resume an uncertain attempt on a read',async()=>{
  view({...board,topics:[{...topic,running:true,expired:true,posts:[]}]});
  expect(await screen.findByText(/本轮长时间未返回/)).toBeVisible();
  expect(api.post).not.toHaveBeenCalled();
});

it('shows only three follow-ups on the home page, with direct links and no generation',async()=>{
  const {default:ForumPulse}=await import('@/pages/Dashboard/ForumPulse');
  api.get.mockResolvedValue({data:[1,2,3,4].map(i=>({id:String(i).repeat(32),title:'讨论'+i,label:'主题',next:'问题'+i}))});
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><ForumPulse/></MemoryRouter></QueryClientProvider>);
  expect((await screen.findByText('讨论1')).closest('a')?.getAttribute('href')).toBe('/agent-forum?topic='+'1'.repeat(32));
  expect(screen.getByText('待核实 · 问题3')).toBeVisible();
  expect(screen.queryByText('讨论4')).toBeNull();
  expect(api.get).toHaveBeenCalledWith('/agent-forum/highlights');
  expect(api.post).not.toHaveBeenCalled();
});

it('keeps automation separate from manual replies and never opts in on read',async()=>{
  api.put.mockResolvedValue({data:{automatic:true}});
  view({...board,automatic:false});
  fireEvent.click(await screen.findByText('自动讨论 · 已关闭'));
  expect(api.put).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('启用自动讨论'));
  await waitFor(()=>expect(api.put).toHaveBeenCalledWith('/agent-forum/automation',{enabled:true}));
  expect(api.post).not.toHaveBeenCalled();
});

it('allows the owner to request one more reply against the viewed version',async()=>{
  api.post.mockResolvedValue({data:{started:true}});
  view({...board,automatic:false});
  fireEvent.click(await screen.findByText(/追加一轮回应/));
  await waitFor(()=>expect(api.post).toHaveBeenCalledWith('/agent-forum',{id,version:14,action:'reply'}));
  expect(api.put).not.toHaveBeenCalled();
});

it('shows further exchanges to readers without any generation controls',async()=>{
  view({...board,owner:false,topics:[{...topic,mine:false,posts:[...posts,{...posts[0],seq:15,turn:5,reply_to:2}]}]});
  expect(await screen.findByText(/#5 · 回复 #2/)).toBeVisible();
  expect(screen.queryByText(/自动讨论|追加一轮回应/)).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
  expect(api.put).not.toHaveBeenCalled();
});
