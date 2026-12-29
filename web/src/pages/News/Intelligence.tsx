import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import client from '@/api/client';
import PageShell from '@/components/PageShell';
import { EventCategoryTag, SOURCE_LABELS } from '@/components/NewsCard';
import ReviewDraft from '@/components/ReviewDraft';
import { formatDateTime } from '@/utils/datetime';
import MyBookmarks from '../Learning/MyBookmarks';
import KnowledgeFeed from '../Learning/KnowledgeFeed';
import '../Learning/styles.css';
import './reading.css';

type Item = {
  id:number; title:string; title_zh:string|null; source:string; published_at:string;
  event_category:string|null; summary_zh:string; importance:number|null;
};
type Edition = { start:string; end:string; items:Item[]; limited:boolean };
const when = (s:string) => formatDateTime(s, 'MM-DD HH:mm', '时间待核');
const byline = (a:Item) => (SOURCE_LABELS[a.source]?.label || a.source)+' · '+when(a.published_at);

function Reading() {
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
  const topic = topics.find(t=>t===params.get('event')) || '';
  const shown = items.filter(a=>!topic || topic===a.event_category);
  const picked = items.filter(a=>requested.has(String(a.id))).slice(0,2);
  const toggle = (a:Item) => {
    const next = new URLSearchParams(params);
    next.delete('read');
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
    {isError && <p role="alert">读取失败，请刷新重试。{data && '当前保留上次读取的内容。'}</p>}
    {data && !items.length && <p>近 24 小时暂无可展示摘要。<Link to="/news">看原始报道 →</Link></p>}
    {data && !isError && Array.from(requested).some(id => !items.some(a => String(a.id) === id)) &&
      <p role="status">有已选报道不在当前摘要窗口内，请重新选择。没有自动补入其他报道。</p>}
    {!!items.length && <div className={comparing ? 'wire-reading-grid wire-reading-review' : 'wire-reading-grid'}>
      <aside id="reading-selection" tabIndex={-1} aria-label="已选报道">
        <h2>已选报道 · {picked.length} / 2</h2>
        <p aria-live="polite">{!picked.length ? '挑两篇报道，对照不同来源的说法。' :
          picked.length===1 ? '再选一篇，可跨主题对照。' :
          picked[0].source===picked[1].source ? '两篇来自同一来源。' : '不同来源也可能引用同一份材料。'}</p>
        <div className="wire-reading-pair">{picked.map(a=><section key={a.id}>
          <small>{byline(a)}</small><strong>{a.title_zh || a.title}</strong><p>{a.summary_zh}</p>
          <Link to={'/news/'+a.id} state={{fromList:'/intelligence'}}>查看报道</Link>{' '}
          <button type="button" onClick={()=>toggle(a)}>移除</button>
        </section>)}</div>
        {picked.length===2 && <ReviewDraft label="找出分歧" question="先判断两篇是否讨论同一件事。只比较摘要中可见的陈述，区分时间差、不同口径、实质冲突与共同遗漏。列出需查原文的疑点。"
          evidence={picked.map(a=>a.published_at+' · '+(SOURCE_LABELS[a.source]?.label || a.source)+' · '+a.title+' · AI 摘要 '+a.summary_zh)} />}
      </aside>
      <div>
        <div className="wire-reading-tools" role="group" aria-label="摘要主题">
          {['',...topics].map(t=>
            <button type="button" key={t} aria-pressed={topic===t} onClick={()=>{
              const next = new URLSearchParams(params);
              if(t) next.set('event',t); else next.delete('event');
              setParams(next,{replace:true});
            }}>{t?<EventCategoryTag value={t}/>:'全部'}</button>)}
        </div>
        {!shown.length && <p>这个主题在当前窗口暂无摘要，切回全部查看。</p>}
        {shown.map(a=><article key={a.id}>
          {picked.length === 2 && picked.includes(a) &&
            <a className="wire-reading-return" href="#reading-selection">查看已选的两篇报道 ↑</a>}
          <div className="wire-reading-line"><small>{byline(a)}{a.importance!=null && ' · 重要度 '+a.importance}</small>
            <button type="button" aria-pressed={picked.includes(a)} disabled={picked.length===2 && !picked.includes(a)}
              onClick={()=>toggle(a)}>{picked.includes(a)?'已选中':'加入对读'}</button></div>
          <h2><Link state={{fromList:'/intelligence'}} to={'/news/'+a.id}>{a.title_zh || a.title}</Link></h2>
          <p><small>AI 摘要</small> {a.summary_zh}</p>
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
      <Link to={destination('')} aria-current={!deep&&!bookmarks&&!comparing?'page':undefined}>24 小时摘要</Link>
      <Link to={destination('compare')} aria-current={comparing?'page':undefined}>核对两篇</Link>
      <Link to={destination('deep')} aria-current={deep?'page':undefined}>深度阅读</Link>
      <Link to={destination('bookmarks')} aria-current={bookmarks?'page':undefined}>我的收藏</Link>
    </nav>
    <h1>{comparing?'两篇报道，说的是同一件事吗？':bookmarks?'我的收藏':deep?'从一个主题读下去':'过去一天，哪些事值得细读？'}</h1>
    <p>{comparing?'先核对时间、消息出处和原文。两篇摘要不能证明消息已获独立证实。需要辅助时可预览问题，带入助手后手动发送。':
      bookmarks?'这里与教程中心共用深度阅读收藏。':deep?'近 90 天 · 按来源归类的研究与方法文章，与教程中心共用已读和收藏。':
      '仅收录已有中文摘要的报道，按发布时间倒序。摘要可能遗漏条件或混淆时间，请点标题查证。'}</p>
    {deep?<KnowledgeFeed/>:bookmarks?<MyBookmarks/>:<Reading/>}
  </PageShell>;
}
