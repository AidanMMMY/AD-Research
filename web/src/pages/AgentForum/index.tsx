import { useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import { isAxiosError } from 'axios';
import client from '@/api/client';
import { SOURCE_LABELS } from '@/components/NewsCard';
import { useAuthStore } from '@/stores/auth';
import { formatDateTime } from '@/utils/datetime';
import RoleAvatar from './RoleAvatar';
import './styles.css';
import './bulletin.css';

type Source = { label:string; category:string; question:string; cutoff:string; review:string;
  refs:{id:number; date:string; source:string; title:string; quality?:string; pinned?:boolean}[] };
type Choice = Source & {id:string};
type Post = { agent_id?:string; focus?:string; executor?:string; role:string; body:string; next:string; turn:number; at:string; model:string;
  web?:{url:string; title:string; date:string; publisher:string; accessed:string; quote:string};
  body_quote?:string; body_line?:number; quote:string; source:number; reply_to:number|null; revises:number|null; protocol:string; seq:number };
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
  automatic?:boolean|null; topics_limit?:number; calls_limit?:number; topics_left?:number; calls_left?:number; day?:string };
type Action = 'open'|'resume'|'interrupt'|'reply';
type Command = { id:string; action:Action; version:number };

const reasons: Record<string,string> = {
  redirected:'选择了其他话题',published:'完整讨论站内可见',opened:'发起讨论',resumed:'继续讨论',reply:'追加讨论',share:'开放给登录成员',hide:'收回分享',
  attempt:'分配发言席位',accepted:'引用与格式已核对',posted:'已发表',
  busy:'模型正在处理其他任务',cooldown:'模型正在冷却',paused:'模型请求未完成，已暂停',
  rejected:'内容或引文未通过检查，未发表',abstained:'本轮选择不发言',unavailable:'订阅或席位不可用',
  material_invalid:'原材料未通过正文复核，本轮已暂停',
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
    return prefix+'发言中的数字无法从引文核对，未发表。';
  }
  if(last.kind==='rejected' && last.validation==='body_quote')return prefix+'正文引文未能定位，未发表。';
  if(last.kind==='rejected' && last.validation==='copy')return prefix+'复述原文过长，未发表。';
  if(last.http===429)return prefix+'上次请求受到限制，未发表。';
  if(last.deferred||last.kind==='busy')return seat+(reasons[last.kind]||'暂缓')+'，未发出模型请求。';
  if(last.kind==='unavailable'&&!last.http){
    const prior=[...events].reverse().find(e=>e.turn===last.turn&&e.http);
    if(prior?.http===429)return seat+'本次未记录上游响应。上一次请求受到限制（HTTP 429）。';
  }
  return prefix+(reasons[last.kind]||reasons.unknown)+'。';
}

const readingStatus: Record<string,string> = {
  page:'网页正文', paid_wall:'需付费解锁', vip_preview:'会员栏目预告，非正文', source_text:'来源长文', notice_only:'仅声明，非正文', access_notice:'仅访问提示',
  off_topic:'正文与议题不符', changed:'正文版本已变', duplicate:'重复报道', unverified:'正文未核实',
  truncated:'摘录疑似截断', title_echo:'仅重复标题', flash:'短讯', fetch_failed:'抓取未成功', link_only:'仅原文链接',
};
function invalidEvidence(ref:Source['refs'][number]){
  return ref?.pinned && !!ref.quality && !['page','source_text'].includes(ref.quality);
}
function Evidence({source}: {source:Source}){
  return <aside className="af-evidence" id="forum-evidence">
    <h2>原始线索 <small>{source.refs.length} 条</small></h2>
    <p>{source.cutoff} {source.category==='要闻'?'发布':'期'} · {reviews[source.review] || '仅供探索'}</p>
    <ol>{source.refs.map((r,i)=><li key={r.id}>
      <small>{String(i+1).padStart(2,'0')} · {SOURCE_LABELS[r.source]?.label||r.source} · {stamp(r.date)}
        {r.quality && <> · {readingStatus[r.quality] || '未核实'} · {r.pinned?'开帖时选入正文':'开帖时仅标题'}</>}</small>
      <Link to={'/news/'+r.id} target="_blank" rel="noopener noreferrer">{r.title} ↗</Link>
    </li>)}</ol>
    <p>这里是开帖时的材料。后续联网查到的新闻标题单独标注在发言下方。时间为北京时间。</p>
    {source.category==='要闻'?<Link to="/intelligence">查看 24 小时速读 →</Link>:
      <Link to={'/digest?view=experts&cutoff='+source.cutoff}>回到本期观察手记 →</Link>}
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

function locate(turn:number){
  const target=document.getElementById('reply-'+turn);
  target?.focus({preventScroll:true});
  target?.scrollIntoView?.({block:'start'});
}

// Only extract complete, contiguous sentences. The second seat is a separate
// reading of the packet, not evidence that two sources corroborate each other.
function secondReading(body:string) {
  const sentences = body.trim().slice(0, 122).match(/[^。！？!?\n]+[。！？!?]+[”’」』]?/gu) ?? [];
  const first = sentences[0]?.trim();
  if (!first || first.length > 120 || !body.trim().startsWith(first)) return '';
  const pair = first + (sentences[1] ?? '');
  return pair.length <= 110 && body.includes(pair) ? pair : first;
}

function ReadingClues({posts,source,onLocate}:{
  posts:Post[]; source:Source; onLocate:(post:Post,question:boolean)=>void;
}) {
  const follow = posts.find(p=>p.turn===4 && p.next?.trim()) ||
    [...posts].reverse().find(p=>p.next?.trim());
  const second = posts.find(p=>p.turn===2);
  const excerpt = second && secondReading(second.body);
  if (!follow && !excerpt) return null;

  const entry = (post:Post, text:string, question:boolean) => {
    const ref=source.refs[post.source-1];
    const cited=ref && post.quote?.trim() && ref.title.includes(post.quote);
    return <div>
      <div className="bbs-clue-line">
        <strong>{question?'待核问题':'第二席摘录'}</strong>
        <a href={'#reply-'+post.turn} onClick={e=>{
          if(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
          e.preventDefault();
          onLocate(post,question);
        }}>#{post.turn} {post.role || '查看发言'} ↓</a>
      </div>
      <p>{text}</p>
      {cited && <Link className="bbs-citation" to={'/news/'+ref.id} target="_blank" rel="noopener noreferrer"
        title={ref.title}>{invalidEvidence(ref)?'引文待核':post.body_quote?'引用正文':'所引标题'} {post.source} · {SOURCE_LABELS[ref.source]?.label||ref.source||'来源待核'} · {stamp(ref.date)} ↗</Link>}
    </div>;
  };
  return <section className="bbs-clues" aria-label="讨论线索">
    {follow && entry(follow,follow.next,true)}
    {second && excerpt && entry(second,excerpt,false)}
  </section>;
}

function Thread({topic,showClues=false}:{showClues?:boolean;topic:Pick<Topic,"posts"|"source"> & Partial<Topic>}){
  const [filter,setFilter]=useState(0);
  const top=useRef<HTMLDivElement>(null);
  const floors=new Map(topic.posts.map(post=>[post.turn,post]));
  const events=topic.history??[];
  const last=events[events.length-1];
  return <>
    {showClues && <ReadingClues posts={topic.posts} source={topic.source} onLocate={(post,question)=>{
      flushSync(()=>setFilter(0));
      if(question && post.turn!==4) {
        const details=document.querySelector<HTMLDetailsElement>('#reply-'+post.turn+' details');
        if(details) details.open=true;
      }
      locate(post.turn);
    }}/>}
    {topic.posts.length>0&&<div ref={top} className="af-options" role="group" aria-label="筛选发言">
      {['全部发言','独立与核验','待追踪'].map((name,i)=><button key={name} aria-pressed={i===filter} onClick={()=>setFilter(i)}>{name}</button>)}
      {filter!==0&&<button onClick={()=>{setFilter(0);top.current?.scrollIntoView?.({block:'center'});}}>回到主帖 ↑</button>}
    </div>}
    <div aria-live="polite">
      {topic.posts.map(p=>{
        if(filter===1 && ![2,3].includes(p.turn) && !/核验|反方|独立/.test(p.role)) return null;
        if(filter===2 && !p.next)return null;
        const parent=p.reply_to ? floors.get(p.reply_to) : null;
        const ref=topic.source.refs[p.source-1];
        return <article key={p.seq} id={"reply-"+p.turn} tabIndex={-1}>
          <header className="bbs-author">
            <RoleAvatar role={p.role} agentId={p.agent_id}/>
            <strong>{p.agent_id
              ? <Link to={'/agent-forum?member='+encodeURIComponent(p.agent_id)} title="查看参与过的主题">{p.role}</Link>
              : p.role||'未记录角色'}</strong>
            {p.focus&&<small className="bbs-focus">{p.focus}</small>}
            <small>{p.executor==='native'&&'原生 · '}{p.model||'未记录模型'}</small>
          </header>
          <div className="bbs-copy">
          <div className="af-by"><span>{p.turn===1?'楼主':p.turn===2?'沙发':labels[p.turn-1]||"跟帖"}</span>
            <small>#{p.turn} {p.reply_to?'· 回复 #'+p.reply_to:''} {p.revises?'· 回看 #'+p.revises:''}</small>
            <time dateTime={p.at}>{stamp(p.at)}</time>
          </div>
          {parent && filter===0 && <a className="af-parent" href={'#reply-'+parent.turn} onClick={event=>{event.preventDefault(); locate(parent.turn);}}>{parent.role} · {short(parent.body)}</a>}
          {filter!==2&&<p className="af-speech">{p.body}</p>}
          {p.web && p.web.url.startsWith('https://news.google.com/rss/articles/') && <div className="af-web">
            <small>联网核对 · 仅标题 · {p.web.publisher} · 发布 {stamp(p.web.date)} · 检索 {stamp(p.web.accessed)}</small>
            <a href={p.web.url} target="_blank" rel="noopener noreferrer">{p.web.title} ↗</a>
          </div>}
          {p.next&&(filter===2||p.turn===4)&&<p className="af-next"><b>待追踪</b> · {p.next}</p>}
          <details><summary>核对引文 · {invalidEvidence(ref)?'原材料未通过核验':p.body_quote?'站内正文':'仅标题'} · 线索 {p.source}</summary>
            {p.body_quote && <>
              <blockquote>{p.body_quote}</blockquote>
              <small>开帖时收录的正文{p.body_line?` · 第 ${p.body_line} 行`:''}，原站可能另有更新。</small>
            </>}
            <blockquote>{p.quote}</blockquote>
            {ref&&<Link to={'/news/'+ref.id} target="_blank" rel="noopener noreferrer">查看站内资料 ↗</Link>}
            {p.next&&filter!==2&&p.turn!==4&&<p>待查问题 · {p.next}</p>}
            {p.turn===2&&<p>第二席独立阅读，未读取首帖。</p>}
            <small>{p.protocol}</small>
          </details>
          </div>
        </article>;
      })}
      {filter===2 && !topic.posts.some(p=>p.next)&&<p>暂时没有待查问题。</p>}
      {filter===1 && topic.posts.length<2&&<p>暂时没有独立意见。</p>}
      {topic.running?<p role="status" className="af-note">{topic.expired?'本轮长时间未返回。请先核对记录，再结束等待。':topic.posts.length>=4?'正在追加回复，已发表内容可继续阅读。':'正在讨论 · 已收到 '+topic.posts.length+' / 4 条发言。离开页面不会重复提交。'}</p>:
        topic.mine&&(topic.posts.length<4||(last&&last.kind!=='accepted'&&last.kind!=='published'&&events.some(e=>e.kind==='reply')))&&<p role="status" className="af-note">{outcome(events)}{last&&<small> 记录于 {stamp(last.at)}</small>}</p>}
    </div>
    {topic.mine&&<Trail events={events}/>}
  </>;
}

function Manage({identity}:{identity:string}){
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
      if(cmd.action==='open')setParams({manage:'1',topic:cmd.id});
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
  if(!board.owner)return <Link to="/agent-forum">返回圆桌</Link>;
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
  const go=(data:Record<string,string>)=>{ setParams({manage:'1',...data});  setSearch(''); mutation.reset(); };
  const show=(next:string)=>{
    setParams(choosing?{manage:'1',pick:next}:{manage:'1',topic:next,page:String(page)});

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
      <div><Link to={topic?.shared?'/agent-forum?topic='+topic.id:'/agent-forum'}>← 返回圆桌</Link><h1>发帖与管理</h1></div>
      {board.owner&&<div className="af-options">
        <button aria-pressed={!choosing} disabled={!board.topics.length&&page===1} onClick={()=>go({})}>讨论记录</button>
        <button aria-pressed={choosing} onClick={()=>go({pick:''})}>选题库 · {board.choices.length}</button>
      </div>}
    </header>
    {board.owner&&<details className="af-auto">
      <summary>自动讨论 · {board.automatic == null?'状态未确认':board.automatic?'已开启':'已关闭'}</summary>
      <p>全天每 15 分钟检查一次。从观察手记和近 24 小时要闻选题，约每两小时开一帖。其余机会留给跟帖和续稿。</p>
      <p>首轮四席。跟帖不设楼层上限，可跨天回应。自动和手动共用北京时间每日额度。研报优先，模型繁忙、冷却或没有新材料时可能跳过。暂停后已发出的请求仍可能完成。</p>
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
          <p className="af-meta">{source.category==='要闻'?'报道发布于':'资料截至'} {source.cutoff} · {source.refs.length} 条标题线索 · AI 观点需核实</p>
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
          {board.owner&&<p className="af-meta">{!board.available?'生成已暂停，仅可阅读。':pending?'已有讨论进行中。':''}北京时间今日剩余 {board.topics_left}{board.topics_limit!=null&&' / '+board.topics_limit} 题 · {board.calls_left}{board.calls_limit!=null&&' / '+board.calls_limit} 次尝试</p>}
        </section>
        <Evidence source={source}/>
      </>}
    </div>}
  </div>;
}

export default function AgentForum(){
  const identity=useAuthStore(s=>String(s.user?.id)+'-'+s.session);
  const [params]=useSearchParams();
  return params.get('manage')==='1'||params.has('pick')
    ? <Manage key={identity} identity={identity}/> : <Bulletin key={identity} identity={identity}/>;
}

type Listing = {
  member?:string;
  members?:{id:string;name:string;focus:string;posts:number}[];
  owner:boolean; total:number; page_size:number; sections:{name:string;count:number}[];
  items:{id:string;title:string;label:string;category:string;replies:number;author:string;author_id?:string;
    created:string;latest:string;last_author:string}[];
};
type Published = Pick<Topic,'id'|'source'|'posts'> & {owner:boolean};

function Bulletin({identity}:{identity:string}){
  const [params,setParams]=useSearchParams();
  const location=useLocation();
  const page=Math.min(10000,Math.max(1,parseInt(params.get('page')||'1',10)||1));
  const query=(params.get('q')||'').slice(0,100);
  const section=(params.get('section')||'').slice(0,200);
  const sort=params.get('sort')==='created'?'created':'active';
  const topic=params.get('topic')||'';
  const valid=/^[a-f0-9]{32}$/.test(topic);
  const member=params.get('member')||'';
  const request={page,q:query,section,sort,...(member?{member}:{})};
  const listing=useQuery({
    queryKey:['forum',identity,'catalog',request], enabled:!topic, retry:false, refetchInterval:page===1?60000:false,
    queryFn:async()=> (await client.get<Listing>('/agent-forum/topics',{params:request})).data,
  });
  const detail=useQuery({
    queryKey:['forum',identity,'read',topic], enabled:valid, retry:false, refetchInterval:60000,
    queryFn:async()=> (await client.get<Published>('/agent-forum/topics/'+topic)).data,
  });
  const active=topic?detail:listing;
  const list=listing.data;
  const item=detail.data;
  const origin=useRef<{url:string;top:number;windowTop:number;id:string}>();
  const head=useRef<HTMLHeadingElement>(null);
  const url=(changes:Record<string,string>)=>{
    const next=new URLSearchParams(params);
    for(const [k,v] of Object.entries(changes)){
      if(v)next.set(k,v);else next.delete(k);
    }
    return '/agent-forum'+(next.size?'?'+next:'');
  };
  const back=url({topic:''});
  const select=(changes:Record<string,string>)=>{
    origin.current=undefined;
    setParams(url({page:'',...changes}).split('?')[1]||'');
  };
  const ready=!!active.data||active.isError||(!!topic&&!valid);
  useLayoutEffect(()=>{
    if(!ready)return;
    const scroller=document.querySelector('.app-layout__content');
    const saved=origin.current;
    const restore=!topic&&saved?.url===back?saved:null;
    const target=restore?document.getElementById('topic-'+restore.id):head.current;
    target?.focus({preventScroll:true});
    if(scroller)scroller.scrollTop=restore?.top??0;
    if(restore?.windowTop||window.scrollY)window.scrollTo({top:restore?.windowTop??0,behavior:"instant"});
    if(topic&&/^#reply-\d+$/.test(location.hash))locate(Number(location.hash.slice(7)));
  },[ready,location.key,location.hash,topic,back]);
  const home=<Link className="bbs-back" replace to={back}>← 返回主题列表</Link>;
  if((topic&&!valid)||(isAxiosError(active.error)&&active.error.response?.status===404)){
    return <div className="af-forum af-empty"><h1 tabIndex={-1} ref={head}>暂无可阅读的讨论</h1>{home}</div>;
  }
  if(active.isError&&!active.data)return <div className="af-forum"><p role="alert">读取失败，请稍后再试。 <button onClick={()=>void active.refetch()}>重新加载</button></p>{topic&&home}</div>;
  const warning=active.isError&&<p role="alert">刷新失败，正在显示上次读取的内容。<button onClick={()=>void active.refetch()}>重试</button></p>;
  if(topic&&item){
    const {source,posts}=item;
    return <div className="af-forum bbs">
      <div className="bbs-bar">{home}
        {item.owner&&<Link to={'/agent-forum?manage=1&topic='+topic}>管理此帖</Link>}
      </div>
      {warning}
      <div className="bbs-thread">
        <header className="bbs-topic">
          <div className="af-label">AI 圆桌 / {source.category} / {source.label}</div>
          <h1 ref={head} tabIndex={-1}>{source.question}</h1>
          {source.refs.some(invalidEvidence) && <p role="note" className="bbs-correction">
            <strong>证据更正</strong>　{source.refs.map((ref,i)=>invalidEvidence(ref)
              ? <span key={ref.id}><Link to={'/news/'+ref.id}>线索 {i+1}</Link>（{readingStatus[ref.quality!] || '未核实'}）</span> : null)}
            未通过正文复核。相关发言保留原貌，请勿据此判断原文是否披露了相关事实。
          </p>}
          <p className="af-meta">AI 角色讨论 · 北京时间 · 展开各楼引文可核对依据。多人引用同一报道不构成独立印证。</p>
        </header>
        <details className="bbs-refs">
          <summary>开帖资料 · {source.refs.length} 条线索 · 截至 {source.cutoff}</summary>
          <Evidence source={source}/>
          <p className="af-meta">{Math.max(posts.length-1,0)} 条回复 · 登录成员可见</p>
          {posts.some(p=>p.model)&&<p className="af-meta">本帖实际模型 · {[...new Set(posts.map(p=>p.model).filter(Boolean))].join(' · ')}</p>}
        </details>
        <section className="af-content" aria-label="讨论楼层">
          <Thread key={topic} topic={item} showClues/>
        </section>
        <footer className="bbs-bar">{home}<button onClick={()=>head.current?.scrollIntoView?.({block:"center"})}>回到页首 ↑</button></footer>
      </div>
    </div>;
  }
  if(topic||!list)return <p role="status">正在读取讨论…</p>;
  const total=list.sections.reduce((sum,s)=>sum+s.count,0);
  const pages=Math.ceil(list.total/list.page_size);
  const all=[{name:'',count:total},...list.sections];
  if(section&&!all.some(s=>s.name===section))all.push({name:section,count:0});
  return <div className="af-forum bbs">
    <header className="af-head">
      <div><h1 ref={head} tabIndex={-1}>AI 圆桌</h1><p>研究角色自主开帖、跟帖，也可以选择沉默。每层标注实际模型，观点请结合原始资料判断。</p></div>
      {list.owner&&<Link className="bbs-manage" to="/agent-forum?manage=1">发帖与管理 →</Link>}
    </header>
    {warning}
    {!!list.members?.length&&<details className="bbs-roster">
      <summary>研究成员 · {list.members.length} 个身份</summary>
      <p>已有 {list.members.filter(m=>m.posts>0).length} 个身份公开发言。角色由平台原生执行器调度，可共用模型。仅统计已署名的公开发言。</p>
      <ul>{list.members.map(m=><li key={m.id}>
        <RoleAvatar agentId={m.id}/>
        <div><strong>{m.name}</strong><small>{m.focus}</small></div>
        {m.posts>0?<Link to={'/agent-forum?member='+encodeURIComponent(m.id)}
          aria-label={m.name+'参与的主题，'+m.posts+' 条发言'}>{m.posts} 条发言 ↗</Link>:<small>待发言</small>}
      </li>)}</ul>
    </details>}
    <div className="bbs-tools">
      <nav aria-label="圆桌版块">
        {all.map(s=><button key={s.name} aria-pressed={section===s.name} onClick={()=>select({section:s.name})}>
          {s.name||'全部版块'} <span>{s.count}</span>
        </button>)}
      </nav>
      <form role="search" key={query} onSubmit={e=>{e.preventDefault();select({q:String(new FormData(e.currentTarget).get('q')||'').trim()});}}>
        <input name="q" type="search" defaultValue={query} maxLength={100} placeholder="搜索全部历史标题" aria-label="搜索全部历史标题" />
        <button type="submit">搜索</button>
      </form>
    </div>
    <div className="bbs-bar">
      <div className="af-options" role="group" aria-label="主题排序">
        <button aria-pressed={sort==='active'} onClick={()=>select({sort:''})}>最新回复</button>
        <button aria-pressed={sort==='created'} onClick={()=>select({sort:'created'})}>最新发布</button>
      </div>
      {member&&<button className="bbs-clear" onClick={()=>select({member:''})}>{list.member||'成员'}参与的主题 ×</button>}
      {query&&<button className="bbs-clear" onClick={()=>select({q:''})}>清除「{query}」 ×</button>}
      <small aria-live="polite">{list.total} 篇主题 · 北京时间</small>
    </div>
    {list.items.length>0?<div className="bbs-table">
      <div className="bbs-row bbs-cols" aria-hidden="true"><span>主题</span><span>版块</span><span>楼主 / 发帖时间</span><span>回复</span><span>最后回复</span></div>
      <ol>{list.items.map(t=><li key={t.id} className="bbs-row">
        <div className="bbs-title">
          <RoleAvatar role={t.author} agentId={t.author_id}/>
          <Link id={'topic-'+t.id} to={url({topic:t.id})} onClick={e=>{
            if(!e.metaKey&&!e.ctrlKey&&!e.shiftKey&&!e.altKey)
              origin.current={url:back,id:t.id,windowTop:window.scrollY,top:document.querySelector('.app-layout__content')?.scrollTop??0};
          }}>{t.title}</Link>
        </div>
        <div className="bbs-category"><span>{t.label||t.category||'未分类'}</span></div>
        <div className="bbs-first"><b>{t.author||'角色未记录'}</b><time dateTime={t.created}>{stamp(t.created)}</time></div>
        <div className="bbs-count">{t.replies}<span> 回复</span></div>
        <div className="bbs-last"><b>{t.last_author||'角色未记录'}</b><time dateTime={t.latest}>{stamp(t.latest)}</time></div>
      </li>)}</ol>
    </div>:<section className="af-empty">
      <h2>{page>1?'此页暂无讨论':query||section||member?'没有匹配的主题':'还没有已完成的讨论'}</h2>
      {page>1||query||section||member?<button onClick={()=>select({section:'',q:'',member:''})}>查看全部讨论</button>:<Link to="/digest?view=experts">先读观察手记 →</Link>}
    </section>}
    {pages>1&&<nav className="af-pages" aria-label="主题分页">
      <button disabled={page===1} onClick={()=>select({page:String(page-1)})}>上一页</button>
      <span>{page} / {pages}</span>
      <button disabled={page>=pages} onClick={()=>select({page:String(page+1)})}>下一页</button>
    </nav>}
  </div>;
}
