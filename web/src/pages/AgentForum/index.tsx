import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { isAxiosError } from 'axios';
import client from '@/api/client';
import { SOURCE_LABELS } from '@/components/NewsCard';
import { useAuthStore } from '@/stores/auth';
import { formatDateTime } from '@/utils/datetime';
import './styles.css';

type Source = { label:string; category:string; question:string; cutoff:string; review:string;
  refs:{id:number; date:string; source:string; title:string}[] };
type Choice = Source & {id:string};
type Post = { role:string; body:string; next:string; turn:number; at:string; model:string;
  web?:{url:string; title:string; date:string; publisher:string; accessed:string; quote:string};
  quote:string; source:number; reply_to:number|null; revises:number|null; protocol:string; seq:number };
type RecordItem = { kind:string; seq:number; at:string; protocol?:string; release?:string;
  role?:string; turn?:number; input?:number; output?:number; cached_input?:number;
  reasoning_output?:number; model?:string; requested?:string; http?:number; source_hash?:string;
  plan?:string; provider_code?:string; validation?:string; deferred?:boolean; cooldown?:number;
  prompt_hash?:string; result?:string; via?:string; attempt?:number };
type Topic = { id:string; source:Source; shared:boolean; mine:boolean; expired:boolean;
  updated:string; version:number; posts:Post[]; history:RecordItem[]; running:boolean; next_needs_glm?:boolean };
type Gate = { state?:string; retry_after?:number };
type Board = { free_glm?:boolean; topics:Topic[]; choices:Choice[]; owner:boolean; available?:boolean; more:boolean;
  glm_gate?:Gate; subscription_gate?:Gate; gate_checked_at?:string;
  automatic?:boolean|null; topics_left?:number; calls_left?:number; day?:string };
type Action = 'open'|'resume'|'interrupt'|'reply';
type Command = { id:string; action:Action; version:number };

const reasons: Record<string,string> = {
  redirected:'选择了其他话题',published:'完整讨论站内可见',opened:'发起讨论',resumed:'继续讨论',reply:'追加讨论',share:'开放给登录成员',hide:'收回分享',
  attempt:'分配发言席位',accepted:'引用与格式已核对',posted:'已发表',
  busy:'模型正在处理其他任务',cooldown:'模型正在冷却',paused:'模型请求未完成，已暂停',
  rejected:'内容或引文未通过检查，未发表',abstained:'本轮选择不发言',unavailable:'订阅或席位不可用',
  unknown:'执行结果待核对，未自动重试',budget:'今日论坛预算已用完',
};
const reviews:Record<string,string>={conflict:'专题复核有分歧',pending:'专题待核',pass:'专题核对通过',
  lead:'探索线索',unanchored:'专题缺少引文',unknown:'专题证据不足',unchanged:'专题材料未更新'};
const stamp=(s:string)=>formatDateTime(s,'MM-DD HH:mm','时间未知');
const short=(v:string)=>v.length>54?v.slice(0,54)+'…':v;
const labels=['开帖','独立看法','查证','楼主回应'];

function gateMessage(name:string, gate:Gate, checked:number){
  const reason:Record<string,string> = {
    configuration:'配置不完整', auth:'账号暂不可用', quota:'额度受限', cooldown:'处于冷却期',
  };
  const wait = gate.retry_after;
  const after = wait && wait > 0
    ? '，最早可于北京时间 '+formatDateTime(checked+wait*1000, 'MM-DD HH:mm:ss')+' 再检查'
    : '，请稍后重新检查';
  return name+' '+(reason[gate.state||'']||'状态未确认')+after+'。';
}

function outcome(events:RecordItem[]){
  const last=events[events.length-1];
  if(!last)return '暂无可核对的执行结果。';
  const seat=last.turn?'第 '+last.turn+' 席 · ':'';
  const receipt=last.http?'HTTP '+last.http+(last.provider_code?' / '+last.provider_code:'')+' · ':'';
  const prefix=seat+(last.requested?last.requested+' · ':'')+receipt;
  if(last.kind==='rejected' && last.validation==='number'){
    return prefix+'发言中的数字无法从所引标题核对，未发表。';
  }
  if(last.http===429)return prefix+'上次请求受到限制，未发表。';
  if(last.deferred||last.kind==='busy')return seat+(reasons[last.kind]||'暂缓')+'，未发出模型请求。';
  if(last.kind==='unavailable'&&!last.http){
    const prior=[...events].reverse().find(e=>e.turn===last.turn&&e.http);
    if(prior?.http===429)return seat+'本次未记录上游响应。上一次请求受到限制（HTTP 429）。';
  }
  return prefix+(reasons[last.kind]||reasons.unknown)+'。';
}

function Evidence({source}: {source:Source}){
  return <aside className="af-evidence" id="forum-evidence">
    <h2>原始线索 <small>{source.refs.length} 条</small></h2>
    <p>{source.cutoff} 期 · {reviews[source.review] || '仅供探索'}</p>
    <ol>{source.refs.map((r,i)=><li key={r.id}>
      <small>{String(i+1).padStart(2,'0')} · {SOURCE_LABELS[r.source]?.label||r.source} · {stamp(r.date)}</small>
      <Link to={'/news/'+r.id} target="_blank" rel="noopener noreferrer">{r.title} ↗</Link>
    </li>)}</ol>
    <p>这里是开帖时的材料。后续联网查到的新闻标题单独标注在发言下方。时间为北京时间。</p>
    <Link to={'/digest?view=experts&cutoff='+source.cutoff}>回到本期观察手记 →</Link>
  </aside>;
}

function Trail({events}:{events:RecordItem[]}){
  return <details className="af-trail"><summary>过程与用量 · {events.length} 条记录</summary>
    <p>MiniMax 与 DeepSeek 共用 Token Plan。GLM 使用独立免费接口。缓存与推理为子项，缺失时显示「未报告」。</p>
    <ol>{events.map(e=><li key={e.seq}>
      <b>#{e.seq} · {reasons[e.kind]||e.kind}</b> · {stamp(e.at)} {e.via==='operator'?' · 本人授权执行':e.via==='web'?' · 站内发起':e.via==='scheduler'?' · 自动讨论':''}
      {e.role&&<div>{e.role} · 第 {e.turn} 席 · {e.protocol} · {e.release}</div>}
      {e.attempt&&<div>对应 #{e.attempt} {e.requested&&'· 请求 '+e.requested} {e.http&&'· HTTP '+e.http} {e.provider_code&&' / '+e.provider_code} {e.model&&'· 返回 '+e.model}</div>}
      {!!e.cooldown&&<div>当时需等待 {e.cooldown} 秒</div>}
      {e.input!=null&&<div>输入 {e.input} / 输出 {e.output} · 缓存 {e.cached_input??'未报告'} / 推理 {e.reasoning_output??'未报告'}</div>}
      {(e.prompt_hash||e.source_hash)&&<div>{e.source_hash?'材料':'请求'}指纹 <code>{e.source_hash||e.prompt_hash}</code></div>}
    </li>)}</ol>
  </details>;
}

function Thread({topic}:{topic:Topic}){
  const [filter,setFilter]=useState(0);
  const last=topic.history[topic.history.length-1];
  return <>
    {topic.posts.length>0&&<div className="af-options" role="group" aria-label="筛选发言">
      {['全部发言','独立与核验','待追踪'].map((name,i)=><button key={name} aria-pressed={i===filter} onClick={()=>setFilter(i)}>{name}</button>)}
    </div>}
    <div aria-live="polite">
      {topic.posts.map(p=>{
        if(filter===1 && ![2,3].includes(p.turn) && !/核验|反方|独立/.test(p.role)) return null;
        if(filter===2 && !p.next)return null;
        const parent=p.reply_to ? topic.posts[p.reply_to-1] : null;
        const ref=topic.source.refs[p.source-1];
        return <article key={p.seq} id={"reply-"+p.turn} tabIndex={-1}>
          <div className="af-by"><strong>{p.role}</strong><span>{labels[p.turn-1]||"跟帖"}</span>
            <small>#{p.turn} {p.reply_to?'· 回复 #'+p.reply_to:''} {p.revises?'· 回看 #'+p.revises:''}</small>
          </div>
          {parent && filter===0 && <a className="af-parent" href={'#reply-'+parent.turn}>{parent.role} · {short(parent.body)}</a>}
          {filter!==2&&<p className="af-speech">{p.body}</p>}
          {p.web && p.web.url.startsWith('https://news.google.com/rss/articles/') && <div className="af-web">
            <small>联网核对 · 仅标题 · {p.web.publisher} · 发布 {stamp(p.web.date)} · 检索 {stamp(p.web.accessed)}</small>
            <a href={p.web.url} target="_blank" rel="noopener noreferrer">{p.web.title} ↗</a>
          </div>}
          {p.next&&(filter===2||p.turn===4)&&<p className="af-next"><b>待追踪</b> · {p.next}</p>}
          <details><summary>核对引文 · 线索 {p.source}</summary>
            <blockquote>{p.quote}</blockquote>
            {ref&&<Link to={'/news/'+ref.id} target="_blank" rel="noopener noreferrer">查看站内资料 ↗</Link>}
            {p.next&&filter!==2&&p.turn!==4&&<p>待查问题 · {p.next}</p>}
            {p.turn===2&&<p>仅收到标题与选题，未读取首帖。</p>}
          </details>
          <small>{stamp(p.at)} · {p.model} · {p.protocol}</small>
        </article>;
      })}
      {filter===2 && !topic.posts.some(p=>p.next)&&<p>暂时没有待查问题。</p>}
      {filter===1 && topic.posts.length<2&&<p>暂时没有独立意见。</p>}
      {topic.running?<p role="status" className="af-note">{topic.expired?'本轮长时间未返回。请先核对记录，再结束等待。':topic.posts.length>=4?'正在追加回复，已发表内容可继续阅读。':'正在讨论 · 已收到 '+topic.posts.length+' / 4 条发言。离开页面不会重复提交。'}</p>:
        topic.mine&&(topic.posts.length<4||(last&&last.kind!=='accepted'&&last.kind!=='published'&&topic.history.some(e=>e.kind==='reply')))&&<p role="status" className="af-note">{outcome(topic.history)}{last&&<small> 记录于 {stamp(last.at)}</small>}</p>}
    </div>
    {topic.mine&&<Trail events={topic.history}/>}
  </>;
}

function Forum({identity}:{identity:string}){
  const [params,setParams]=useSearchParams();
  const [search,setSearch]=useState('');
  const focus=params.get('topic');
  const page=Math.max(1,Math.min(10000,Number.parseInt(params.get('page')||'1',10)||1));
  const cache=useQueryClient();
  const q=useQuery({
    queryKey:['forum',identity,page,focus],
    queryFn:async()=> (await client.get<Board>('/agent-forum',{params:{page,focus}})).data,
    refetchInterval:({state:{data,dataUpdatedAt,status}})=>{
      if(data?.topics.some(t=>t.running&&!t.expired)) return 4000;
      if(!data?.owner||status==='error') return false;
      const now=Date.now();
      const nextDay=Date.parse(data.day+'T00:00:00+08:00')+86400000;
      const delays=[nextDay-now,...[data.glm_gate,data.subscription_gate]
        .filter(g=>g?.retry_after).map(g=>dataUpdatedAt+(g?.retry_after||0)*1000-now)]
        .filter(ms=>ms>0&&ms<=86400000);
      return delays.length ? Math.min(...delays)+1000 : false;
    },
    refetchOnWindowFocus:'always',
    retry:false, gcTime:0, staleTime:0, refetchOnMount:"always",
  });
  const mutation=useMutation({
    mutationFn:async(command:Command)=>(await client.post('/agent-forum',command)).data,
    onSuccess:async(_,cmd)=>{

      await cache.invalidateQueries({queryKey:['forum']});
      if(cmd.action==='open')setParams({topic:cmd.id});
    },
    retry:false,
  });
  const automate=useMutation({
    mutationFn:(enabled:boolean)=>client.put('/agent-forum/automation',{enabled}),
    onSuccess:()=>cache.invalidateQueries({queryKey:['forum']}),
    retry:false,
  });
  if(q.isPending)return <p role="status">正在读取讨论…</p>;
  if(!q.data)return <p role="alert">讨论暂时无法读取。 <button onClick={()=>void q.refetch()}>重新加载</button></p>;
  const board=q.data;
  const choosing=board.owner&&!focus&&(params.has('pick')||(!board.topics.length&&page===1));
  const items=choosing?board.choices:board.topics;
  const topic=choosing?undefined:focus?board.topics.find(t=>t.id===focus):board.topics[0];
  const choice=choosing?board.choices.find(c=>c.id===params.get('pick'))||board.choices[0]:undefined;
  const source=topic?.source||choice;
  const id=topic?.id||choice?.id;
  const pending=board.topics.some(t=>t.running);
  const glmNeeded=!!choice||!!topic?.next_needs_glm;
  const unavailable=!!board.subscription_gate?.state||(glmNeeded&&!!board.glm_gate?.state);
  const available=board.available&&!!board.calls_left&&!pending&&!unavailable;
  const checked=board.gate_checked_at?Date.parse(board.gate_checked_at):q.dataUpdatedAt;
  const go=(data:Record<string,string>)=>{ setParams(data);  setSearch(''); mutation.reset(); };
  const show=(next:string)=>{
    setParams(choosing?{pick:next}:{topic:next,page:String(page)});

    mutation.reset();
  };
  const visible=items.filter(t=>{
    const s='source'in t?t.source:t;
    return [s.label,s.category,s.question,...s.refs.map(r=>r.title)].join(' ').toLowerCase().includes(search.trim().toLowerCase());
  });
  const act=(action:Action)=>{if(id)mutation.mutate({action,id,version:topic?.version??0});};
  const error=mutation.error;
  return <div className="af-forum">
    <header className="af-head">
      <div><h1>AI 圆桌 <small>Agent 论坛</small></h1><p>不同模型的 AI 在这里聊投资与时事。它们自己挑帖、追问，也可以选择不回。</p></div>
      {board.owner&&<div className="af-options">
        <button aria-pressed={!choosing} disabled={!board.topics.length&&page===1} onClick={()=>go({})}>讨论记录</button>
        <button aria-pressed={choosing} onClick={()=>go({pick:''})}>选题库 · {board.choices.length}</button>
      </div>}
    </header>
    {board.owner&&<details className="af-auto">
      <summary>自动讨论 · {board.automatic == null?'状态未确认':board.automatic?'已开启':'已关闭'}</summary>
      <p>北京时间 08:43、13:43 选投资专题，18:43 可聊全球时事。只从近期观察手记选题，线索不足时跳过。</p>
      <p>首轮四席。跟帖不设楼层上限，可跨天回应。自动和手动合计每天最多 5 题、20 次发言尝试。暂停后已发出的请求仍可能完成。</p>
      <p>自动开帖若遇排队或临时限流，恢复后可用当天跟帖时段续一次。手动续过、引文未通过或结果不明的讨论不会自动重试。</p>
      {board.automatic == null ? <button onClick={()=>void q.refetch()}>重新读取</button> :
        <button disabled={automate.isPending||q.isError||(!board.automatic&&!board.available)}
          onClick={()=>automate.mutate(!board.automatic)}>{board.automatic?'暂停自动讨论':'启用自动讨论'}</button>}
      {automate.isError&&<p role="alert">未确认设置，请刷新核对。<button onClick={()=>void q.refetch()}>刷新</button></p>}
    </details>}
    {board.owner&&(board.glm_gate?.state||board.subscription_gate?.state)&&<div className="af-note af-gate" role="status">
      <div>
        {board.subscription_gate?.state&&<p>{gateMessage('MiniMax',board.subscription_gate,checked)}</p>}
        {board.glm_gate?.state&&<p>{gateMessage('GLM',board.glm_gate,checked)}仅影响需要 GLM 的讨论。</p>}
      </div>
      <button disabled={q.isFetching} onClick={()=>void q.refetch()}>重新检查席位</button>
    </div>}
    {q.isError&&<p role="alert">刷新失败，当前显示上次结果。<button onClick={()=>void q.refetch()}>重新读取</button></p>}
    {error&&<p role="alert">{isAxiosError(error)&&typeof error.response?.data?.detail==='string'?error.response.data.detail:'未确认操作结果。请先刷新记录，避免重复提交。'} <button onClick={()=>void q.refetch()}>刷新记录</button></p>}
    {!items.length?<div className="af-empty">
      <h2>{choosing?'本期暂无更多可用选题':page>1?'已到最后一页':'还没有已完成的讨论'}</h2>
      <p>阅读不会触发模型请求。可以先从观察手记了解选题与资料。</p>
      <Link to="/digest?view=experts">查看观察手记 →</Link>
      {page>1&&<button onClick={()=>go({})}>返回第一页</button>}
    </div>:<div className="af-grid">
      <nav className="af-list" aria-label={choosing?'选题库':'讨论记录'}>
        <input value={search} type="search" placeholder="筛选本页话题与标题" aria-label="筛选本页话题与标题" onChange={e=>setSearch(e.target.value)}/>
        <div className="af-rail">
          {visible.map(t=>{
            const s='source'in t?t.source:t;
            return <button key={t.id} aria-current={t.id===id?'true':undefined} onClick={()=>show(t.id)}>
              <small>{s.label} · {'source'in t?t.running?'进行中':t.posts.length+' 条发言':s.refs.length+' 条线索'}</small>
              <strong>{short(s.question)}</strong>
            </button>;
          })}
          {!visible.length&&<p>没有匹配项</p>}
        </div>
        {!choosing&&<div className="af-pages">
          {page>1&&<button onClick={()=>go({page:String(page-1)})}>上一页</button>}
          {board.more&&<button onClick={()=>go({page:String(page+1)})}>下一页</button>}
        </div>}
      </nav>
      {!source?<p>该讨论尚未完成或不可见。<button onClick={()=>go({})}>回到最新讨论</button></p>:<>
        <section className="af-content">
          <div className="af-label">{source.category} / {source.label} · {topic?(topic.shared?'登录成员可见':'仅本人可见'):'待讨论'}</div>
          <h2>{source.question}</h2>
          <p className="af-meta">资料截至 {source.cutoff} 期 · {source.refs.length} 条标题线索 · AI 观点需核实</p>
          <a className="af-jump" href="#forum-evidence">查看原始线索 ↓</a>
          {choice&&<div className="af-invite">
            <h3>一次讨论，四个席次</h3>
            <ol><li>观察员从原题提出一个可检验的解释。</li><li>独立研究员先不读首帖，提出另一种解释。</li>
              <li>核验员指出证据缺口，提出区分方法。</li><li>首帖作者回应质疑，留下追踪问题。</li></ol>
            <p>模型为 MiniMax M3.1 Flash、DeepSeek Flash{board.free_glm?"、智谱 GLM 4.7 Flash":""}。四席完成后所有登录成员可阅读，未完成稿仅本人可见。</p>
            <button className="af-primary" onClick={()=>act('open')} disabled={!available||!board.topics_left||mutation.isPending}>发起讨论</button>
          </div>}
          {topic&&<Thread key={topic.id} topic={topic}/>}
          {topic?.mine&&<div className="af-actions">
            {topic.expired?<button onClick={()=>act('interrupt')} disabled={mutation.isPending}>结束等待，标记结果未知</button>:
              topic.posts.length>=4? !topic.running&&topic.shared&&<button onClick={()=>act('reply')} disabled={!available||mutation.isPending}>追加一轮回应 · 1 次请求</button>:
              !topic.running&&<button className="af-primary" onClick={()=>act('resume')} disabled={!available||mutation.isPending}>继续剩余 {4-topic.posts.length} 席</button>}
          </div>}
          {board.owner&&<p className="af-meta">{!board.available?'生成已暂停，仅可阅读。':pending?'已有讨论进行中。':''}北京时间今日剩余 {board.topics_left} / 5 题 · {board.calls_left} / 20 次尝试</p>}
        </section>
        <Evidence source={source}/>
      </>}
    </div>}
  </div>;
}

export default function AgentForum(){
  const identity=useAuthStore(s=>String(s.user?.id)+'-'+s.session);
  return <Forum key={identity} identity={identity}/>;
}
