import { useQuery } from '@tanstack/react-query';
import { useLayoutEffect } from 'react';
import {useAuthStore} from '@/stores/auth';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import client from '@/api/client';
import PageShell from '@/components/PageShell';
import { EventCategoryTag, SOURCE_LABELS } from '@/components/NewsCard';
import ReviewDraft from '@/components/ReviewDraft';
import { formatDateTime } from '@/utils/datetime';
import MyBookmarks from '../Learning/MyBookmarks';
import KnowledgeFeed from '../Learning/KnowledgeFeed';
import AIChain from './AIChain';
import '../Learning/styles.css';
import './reading.css';

type Item = {
  id:number; title:string; title_zh:string|null; source:string; published_at:string;
  event_category:string|null; summary_zh:string; importance:number|null;
};
type Edition = { start:string; end:string; items:Item[]; limited:boolean };
const when = (s:string) => formatDateTime(s, 'MM-DD HH:mm', '时间待核');
const byline = (a:Item) => (SOURCE_LABELS[a.source]?.label || a.source)+' · '+when(a.published_at);

// Keep the last reading position in this tab only. Shared links carry no scroll state.
let visit: {key:string; session:number; id:string; offset:number; panelTop?:number; pageTop:number; windowTop:number} | undefined;
function Reading() {
  const {key}=useLocation();
  const session=useAuthStore(s=>s.session);
  const [params,setParams] = useSearchParams();
  const {data,isLoading,isError,refetch,isFetching} = useQuery({
    queryKey:['news','reading-desk'],
    queryFn: async ({signal}) => (await client.get<Edition>('/news/reading-desk',{signal})).data,
    retry:false, staleTime:300000, refetchOnWindowFocus:false,
  });
  const items = data?.items ?? [];
  const comparing = params.get('view') === 'compare';
  const requested = new Set(params.getAll('read').filter(id => /^[1-9]\d*$/.test(id)));
  const topics = [...new Set(items.map(a=>a.event_category).filter((v):v is string=>!!v))];
  const topic = params.get('event') || '';
  const missingTopic=!!topic&&!topics.includes(topic);
  const manual = requested.size>0 || params.get('manual')==='1';
  const lookup = comparing && !manual;
  const query=params.get('q') ?? '';
  const term=query.trim().toLowerCase();
  const shown = items.filter(a=>(!topic || topic===a.event_category) &&
    (!term ? !lookup : [a.title,a.title_zh,a.summary_zh].some(t=>t?.toLowerCase().includes(term))));
  const remember = (id:string,link:HTMLElement) => {
    visit={key,session,id,offset:link.getBoundingClientRect().top,
      panelTop:link.closest('aside')?.scrollTop,
      pageTop:document.querySelector('.app-layout__content')?.scrollTop??0,
      windowTop:window.scrollY};
  };
  useLayoutEffect(()=>{
    if(!data || visit?.key!==key || visit.session!==session) return;
    const saved=visit;
    const frame=requestAnimationFrame(()=>{
      const link=document.getElementById(saved.id);
      if(link) {
        link.focus({preventScroll:true});
        const content=document.querySelector('.app-layout__content');
        const panel=link.closest('aside');
        if(panel && saved.panelTop!==undefined) {
          if(content) content.scrollTop=saved.pageTop;
          if(window.scrollY!==saved.windowTop) window.scrollTo(0,saved.windowTop);
          panel.scrollTop=saved.panelTop;
          const bounds=link.getBoundingClientRect();
          if(bounds.top<0 || bounds.bottom>window.innerHeight) link.scrollIntoView?.({block:'center'});
        } else {
          link.scrollIntoView?.({block:'center'});
          const delta=link.getBoundingClientRect().top-saved.offset;
          if(content && content.scrollHeight>content.clientHeight && /auto|scroll/.test(getComputedStyle(content).overflowY)) content.scrollTop+=delta;
          else if(delta) window.scrollBy(0,delta);
        }
      }
      visit=undefined;
    });
    return ()=>cancelAnimationFrame(frame);
  },[data,key,session]);
  const picked = items.filter(a=>requested.has(String(a.id))).slice(0,2);
  const toggle = (a:Item) => {
    const next = new URLSearchParams(params);
    next.delete('read');
    if(picked.length===1 && picked.includes(a)) next.set('manual','1');
    for (const item of picked.includes(a) ? picked.filter(x=>x!==a) : [...picked,a].slice(-2)) {
      next.append('read', String(item.id));
    }
    setParams(next,{replace:true,preventScrollReset:true});
  };
  return <>
    <div className="wire-reading-tools">
      {data && <span>{when(data.start)} 至 {when(data.end)} 北京时间 · {items.length} 条
        {data.limited && ' · 仅筛最近 300 条摘要记录'}</span>}
      <button type="button" onClick={()=>void refetch()} disabled={isFetching}>{isLoading?'读取中…':'刷新'}</button>
    </div>
    {!!items.length && <div className="wire-find">
      <input type="search" aria-label="查找报道" maxLength={100} placeholder="输入公司、事件或原题关键词" value={query}
        onChange={e=>{
          const next=new URLSearchParams(params);
          if(e.target.value) next.set('q',e.target.value); else next.delete('q');
          setParams(next,{replace:true,preventScrollReset:true});
        }} />
      {term && <span role="status">{shown.length} 条匹配 · 仅标题与摘要</span>}
      <button type="button" aria-pressed={manual} onClick={()=>{
        const next=new URLSearchParams(params);
        if (manual) {next.delete('manual');next.delete('read');}
        else next.set('manual','1');
        setParams(next,{replace:true});
      }}>{manual?'退出对读并清除选择':'手动对读'}</button>
    </div>}
    {isError && <p role="alert">读取失败，请刷新重试。{data && '当前保留上次读取的内容。'}</p>}
    {data && !items.length && <p>近 24 小时暂无可展示摘要。<Link to="/news">看原始报道 →</Link></p>}
    {data && !isError && Array.from(requested).some(id => !items.some(a => String(a.id) === id)) &&
      <p role="status">有已选报道不在当前摘要窗口内，请重新选择。没有自动补入其他报道。</p>}
    {!!items.length && <div className={manual ? 'wire-reading-grid wire-reading-review' : 'wire-reading-grid'}>
      {manual && <aside id="reading-selection" tabIndex={-1} aria-label="已选报道">
        <h2>已选报道 · {picked.length} / 2</h2>
        <p aria-live="polite">{!picked.length ? '已找到两篇相关材料？选择它们并排读摘要。' :
          picked.length===1 ? '再选一篇，可跨主题对照。' :
          picked[0].source===picked[1].source ? '两篇来自同一来源。' : '不同来源也可能引用同一份材料。'}</p>
        <div className="wire-reading-pair">{picked.map(a=><section key={a.id}>
          <small>{byline(a)}</small><strong>{a.title_zh || a.title}</strong><p>{a.summary_zh}</p>
          <Link id={'pair-'+a.id} onClick={e=>remember('pair-'+a.id,e.currentTarget)}
            to={'/news/'+a.id} state={{fromList:'/intelligence'}}>查看报道</Link>{' '}
          <button type="button" onClick={()=>toggle(a)}>移除</button>
        </section>)}</div>
        {picked.length===2 && <ReviewDraft label="找出分歧" question="先判断两篇是否讨论同一件事。只比较摘要中可见的陈述，区分时间差、不同口径、实质冲突与共同遗漏。列出需查原文的疑点。"
          evidence={picked.map(a=>a.published_at+' · '+(SOURCE_LABELS[a.source]?.label || a.source)+' · '+a.title+' · AI 摘要 '+a.summary_zh)} />}
      </aside>}
      <div>
        {(!lookup || topic) && <div className="wire-reading-tools" role="group" aria-label="摘要主题">
          {['',...topics].map(t=>
            <button type="button" key={t} aria-pressed={topic===t} onClick={()=>{
              const next = new URLSearchParams(params);
              if(t) next.set('event',t); else next.delete('event');
              setParams(next,{replace:true});
            }}>{t?<EventCategoryTag value={t}/>:'全部'}</button>)}
        </div>}
        {missingTopic ? <p role="status">原主题在本期没有摘要。切回「全部」可浏览其他主题。</p> :
          lookup && !term ? <p>也可从<Link to="/news">最新资讯</Link>打开任一篇文章，直接核查原文。或<Link to="/intelligence">浏览全部摘要 →</Link></p> :
          !shown.length && <p>当前范围没有匹配的摘要。{topic && '可切回全部主题，或'}<Link to={'/news?q='+encodeURIComponent(query.trim())}>查资讯库 →</Link></p>}
        {shown.map(a=><article key={a.id}>
          {picked.length === 2 && picked.includes(a) &&
            <a className="wire-reading-return" href="#reading-selection">查看已选的两篇报道 ↑</a>}
          <div className="wire-reading-line"><small><span>{byline(a)}</span>{a.importance!=null && <span>重要度 {a.importance}</span>}</small>
            {manual && <button type="button" aria-pressed={picked.includes(a)} disabled={picked.length===2 && !picked.includes(a)}
              onClick={()=>toggle(a)}>{picked.includes(a)?'已选中':'加入对读'}</button>}</div>
          <h2><Link id={'story-'+a.id} onClick={e=>remember('story-'+a.id,e.currentTarget)} state={{fromList:'/intelligence'}} to={'/news/'+a.id}>{a.title_zh || a.title}</Link></h2>
          <p><small>AI 摘要</small> {a.summary_zh}</p>
          <Link id={'check-'+a.id} className="wire-check" to={'/news/'+a.id+'?check=1'}
            aria-label={'核查这条说法 · '+(a.title_zh || a.title)}
            onClick={e=>remember('check-'+a.id,e.currentTarget)} state={{fromList:'/intelligence'}}>核查这条说法 →</Link>
          {a.title_zh && a.title_zh!==a.title && <details><summary>原文标题</summary><p dir="auto">{a.title}</p></details>}
        </article>)}
      </div>
    </div>}
  </>;
}

export default function Intelligence() {
  const [params]=useSearchParams();
  const view = params.get('view');
  const deep = view === 'deep';
  const chain = view === 'ai-chain';
  const bookmarks = view === 'bookmarks';
  const comparing = view === 'compare';
  // Keep the reading context across views, including both repeated read IDs.
  const destination = (mode: string) => {
    const next = new URLSearchParams(params);
    if (mode) next.set('view',mode);
    else next.delete('view');
    return {pathname:'/intelligence', search:next.toString()};
  };
  return <PageShell className="wire-reading" maxWidth="full">
    <nav aria-label="阅读方式" className="wire-reading-tools">
      <Link to={destination('')} aria-current={!deep&&!bookmarks&&!chain?'page':undefined}>24 小时摘要</Link>
      <Link to={destination('ai-chain')} aria-current={chain?'page':undefined}>AI 产业链</Link>
      <Link to={destination('deep')} aria-current={deep?'page':undefined}>深度阅读</Link>
      <Link to={destination('bookmarks')} aria-current={bookmarks?'page':undefined}>深读收藏</Link>
    </nav>
    {chain ? <AIChain /> : <>
    <h1>{comparing?(params.has('read') || params.get('manual')==='1'?'手动对读':'想核实哪条消息？'):bookmarks?'深读收藏':deep?'从一个主题读下去':'过去一天，哪些事值得细读？'}</h1>
    <p>{comparing?'在最近 24 小时的摘要里查找报道，逐句回到同篇原文。关键词匹配不能证明消息属实。':
      bookmarks?'这里保存你在深度阅读或教程中心手动收藏的文章。阅读速读摘要不会自动收藏。':
      deep?'近 90 天的知识库文章，主题与难度按来源划分。点书签存入「深读收藏」，与教程中心共用。':
      '按报道发布时间倒序，只列已有中文摘要的资讯。点标题看报道，想收藏知识文章请切到「深度阅读」。'}</p>
    {deep?<KnowledgeFeed/>:bookmarks?<MyBookmarks/>:<Reading/>}
    </>}
  </PageShell>;
}
