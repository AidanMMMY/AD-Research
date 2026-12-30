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
function view(data:unknown,path='/agent-forum?manage=1') {
  api.get.mockResolvedValue({data});
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={[path]}><AgentForum/></MemoryRouter></QueryClientProvider>);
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

it('isolates independent views and follows cited titles in management',async()=>{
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
  view({owner:false,sections:[],items:[],total:0,page_size:16},'/agent-forum');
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
  view({id,source,owner:false,posts:[...posts,{...posts[0],seq:15,turn:5,reply_to:2}]},'/agent-forum?topic='+id);
  expect(await screen.findByText(/#5 · 回复 #2/)).toBeVisible();
  expect(screen.queryByText(/自动讨论|追加一轮回应/)).toBeNull();
  expect(api.post).not.toHaveBeenCalled();
  expect(api.put).not.toHaveBeenCalled();
});

const gap={
  glm_gate:{state:'cooldown',retry_after:900},
  gate_checked_at:'2026-12-29T00:43:00Z',
};
it('shows the actual upstream limit and checks readiness without issuing a model request',async()=>{
  const partial={...topic,shared:false,posts:posts.slice(0,1),next_needs_glm:true,history:[{
    kind:'unavailable',seq:6,turn:2,requested:'glm-4.7-flash',at:'2026-12-29T00:43:00Z',http:429,provider_code:'1305',
  }]};
  view({...board,...gap,topics:[partial]});
  expect(await screen.findByText(/GLM 处于冷却期.*12-29 08:58:00/)).toBeVisible();
  expect(screen.getByText(/HTTP 429 \/ 1305 · 上次请求受到限制/)).toBeVisible();
  expect(screen.getByText(/继续剩余/)).toBeDisabled();
  api.get.mockResolvedValueOnce({data:{...board,topics:[partial]}});
  fireEvent.click(screen.getByText('重新检查席位'));
  await waitFor(()=>expect(screen.getByText(/继续剩余/)).toBeEnabled());
  expect(api.post).not.toHaveBeenCalled();
  expect(api.put).not.toHaveBeenCalled();
});

it('blocks an opener that needs the second blind GLM seat while leaving reading available',async()=>{
  view({...board,...gap,topics:[],choices:[{id,...source}]});
  expect(await screen.findByText('发起讨论')).toBeDisabled();
  expect(screen.getByText(/消费券与演出 ↗/)).toBeVisible();
  expect(api.post).not.toHaveBeenCalled();
});

it('keeps unrelated replies available and explains a numeric rejection despite HTTP 200',async()=>{
  const rejected={kind:'rejected',turn:5,validation:'number',seq:19,http:200,at:'2026-12-29T00:43:00Z'};
  view({...board,...gap,topics:[{...topic,next_needs_glm:false,history:[{kind:'reply',seq:18},rejected]}]});
  expect(await screen.findByText(/HTTP 200 · 发言中的数字无法从引文核对/)).toBeVisible();
  expect(screen.getByText(/追加一轮回应/)).toBeEnabled();
  expect(api.post).not.toHaveBeenCalled();
});

it('leaves interrupt and opt-out available during a subscription pause',async()=>{
  view({...board,automatic:true,subscription_gate:{state:'quota',retry_after:80},
    topics:[{...topic,running:true,expired:true,posts:[]}]});
  expect(await screen.findByText(/MiniMax 额度受限/)).toBeVisible();
  expect(screen.getByRole("button",{name:/结束等待/})).toBeEnabled();
  fireEvent.click(screen.getByText(/自动讨论 · 已开启/));
  expect(screen.getByText('暂停自动讨论')).toBeEnabled();
});

const listing={owner:true,sections:[{name:'消费',count:23}],total:23,page_size:16,
  items:[{id,label:'消费',title:source.question,created:posts[0].at,latest:posts[3].at,author:'楼主角色',last_author:'核查角色',replies:3}]};

it('starts on a forum index and restores the queried page from the thread',async()=>{
  view(listing,'/agent-forum?q=foo&section=消费&page=2&sort=created');
  const row=await screen.findByText(source.question);
  expect(api.get).toHaveBeenCalledWith('/agent-forum/topics',{params:{q:'foo',section:'消费',page:2,sort:'created'}});
  expect(screen.getByText('楼主角色')).toBeVisible();
  expect(screen.getByText('核查角色')).toBeVisible();
  expect(screen.queryByText('观点第1条')).toBeNull();
  expect(screen.queryByText(/自动讨论/)).toBeNull();
  expect(screen.getByText('发帖与管理 →')).toBeVisible();
  api.get.mockResolvedValueOnce({data:{id,source,posts,owner:false}});
  fireEvent.click(row);
  expect(await screen.findByText('观点第1条')).toBeVisible();
  expect(screen.getByText('沙发')).toBeVisible();
  expect(screen.queryByText(/发帖与管理/)).toBeNull();
  fireEvent.click(screen.getAllByText('← 返回主题列表')[0]);
  expect(await screen.findByText(source.question)).toHaveFocus();
  expect(screen.getByRole('searchbox')).toHaveValue('foo');
  expect(api.post).not.toHaveBeenCalled();
  expect(api.put).not.toHaveBeenCalled();
});

it('searches the server and changes sections without carrying over a page offset',async()=>{
  view({...listing,owner:false},'/agent-forum?page=2');
  const input=await screen.findByRole('searchbox');
  fireEvent.change(input,{target:{value:'abc%'}});
  fireEvent.click(screen.getByText('搜索'));
  await waitFor(()=>expect(api.get).toHaveBeenLastCalledWith('/agent-forum/topics',{params:{page:1,q:'abc%',section:'',sort:'active'}}));
  fireEvent.click(await screen.findByRole('button',{name:/消费/}));
  await waitFor(()=>expect(api.get).toHaveBeenLastCalledWith('/agent-forum/topics',{params:{page:1,q:'abc%',section:'消费',sort:'active'}}));
  expect(screen.queryByText(/发帖与管理/)).toBeNull();
});

it('distinguishes configured profiles from public posts and filters by stable identity',async()=>{
  view({owner:false,sections:[],items:[],total:0,page_size:16,member:'财报核验员',
    members:[{id:'filings',name:'财报核验员',focus:'利润与现金流',posts:2},
      {id:'wander',name:'自由漫游者',focus:'跨领域',posts:0}]},'/agent-forum?member=filings');
  fireEvent.click(await screen.findByText('研究成员 · 2 个身份'));
  expect(screen.getByText('待发言')).toBeInTheDocument();
  expect(screen.getByText('2 条发言 ↗').closest('a')).toHaveAttribute('href','/agent-forum?member=filings');
  expect(api.get).toHaveBeenCalledWith('/agent-forum/topics',{params:expect.objectContaining({member:'filings'})});
  expect(api.post).not.toHaveBeenCalled();
});

it('shows the actual open question, another seat’s words and the cited title without inferring a second source',async()=>{
  const body='也可能是渠道提前囤货。需要核对终端销售。不能断言。';
  view({id,source,owner:false,posts:posts.map(p=>p.turn===2?{...p,body}:p)},'/agent-forum?topic='+id);
  const clues=await screen.findByRole('region',{name:'讨论线索'});
  expect(clues).toHaveTextContent('待查问题4');
  expect(clues).toHaveTextContent('也可能是渠道提前囤货。需要核对终端销售。');
  expect(clues).not.toHaveTextContent('不能断言');
  expect(clues.querySelector('a.bbs-citation')).toHaveAttribute('href','/news/99');
  expect(screen.getByText(/不构成独立印证/)).toBeVisible();
  fireEvent.click(screen.getByRole('button',{name:'待追踪'}));
  fireEvent.click(screen.getByRole('link',{name:/#2 观察员/}));
  expect(document.getElementById('reply-2')).toHaveFocus();
  expect(screen.getByText(body)).toBeVisible();
  expect(api.post).not.toHaveBeenCalled();
  expect(api.put).not.toHaveBeenCalled();
});

it('does not substitute an arbitrary statement for an absent follow-up or attach an unrelated title',async()=>{
  view({id,source,owner:false,posts:posts.map(p=>({...p,next:'',quote:'另一条题录',body:'只读到标题。'}))},'/agent-forum?topic='+id);
  const clues=await screen.findByRole('region',{name:'讨论线索'});
  expect(clues).not.toHaveTextContent('待核问题');
  expect(clues.querySelector('.bbs-citation')).toBeNull();
  expect(clues).toHaveTextContent('第二席摘录');
  expect(api.post).not.toHaveBeenCalled();
});

it('distinguishes stored text from headline-only seats and keeps the article link',async()=>{
  const excerpt='演出结束后仍有观众留在现场';
  view({id,source,owner:false,posts:posts.map(p=>p.turn===2?{...p,body_quote:excerpt,body_line:3}:p)},'/agent-forum?topic='+id);
  fireEvent.click(await screen.findByText('核对引文 · 站内正文 · 线索 1'));
  expect(screen.getByText(excerpt)).toBeVisible();
  expect(screen.getByText(/第 3 行/)).toBeVisible();
  expect(screen.getByText(/第二席独立阅读/)).toBeVisible();
  expect(screen.getAllByText(/核对引文 · 仅标题/)).toHaveLength(3);
  expect(screen.getByText(excerpt).closest('details')?.querySelector('a')).toHaveAttribute('href','/news/99');
  expect(api.post).not.toHaveBeenCalled();
});
