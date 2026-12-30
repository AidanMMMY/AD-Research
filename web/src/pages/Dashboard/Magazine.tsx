import { useLayoutEffect, useRef } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import client from '@/api/client';
import { SOURCE_LABELS } from '@/components/NewsCard';
import Sparkline from '@/components/Sparkline';
import { useAuthStore } from '@/stores/auth';
import { formatDateTime } from '@/utils/datetime';
import ForumPulse from './ForumPulse';
import './magazine.css';

type Slice = {
  week:string; as_of:string|null; eligible:number|null; universe:number|null; reason:string|null;
  pick:{name:string;code:string;quarter:number;volatility:number;window:number[];without_best?:number|null}|null;
};
type Lead = {
  expected:string;markets:Partial<Record<'A股'|'US',Slice>>;
  notebook:{cutoff:string;name:string;question:string;finding?:string;evidence?:string;id?:number}|null;
};
type Item = {id:number;title:string;title_zh:string|null;source:string;published_at:string;
  summary_zh:string;importance:number|null};
const ratio=(v:number)=>(v*100).toFixed(2)+'%';
const change=(v:number)=>(v>0?'+':'')+ratio(v);

function Sample({market,issue,expected,status}:{market:'A股'|'US';issue?:Slice;expected?:string;status:string}) {
  const pick=issue?.pick;
  const link='/discovery-editions?market='+market+(issue?'&week='+issue.week:'');
  return <Link to={link} className="mag-sample">
    <div><b>{market==='US'?'美股':'A 股'} ↗</b><small>{issue&&issue.week!==expected?'往期 · ':''}{issue?.as_of||issue?.week}</small></div>
    {pick?<>
      <div className="mag-name"><strong>{pick.name||pick.code}</strong>{pick.name&&<small>{pick.code}</small>}</div>
      <Sparkline data={pick.window} height={83} width="100%" strokeWidth={2} />
      <dl>
        <div><dt>63 期涨跌</dt><dd className={pick.quarter>=0?'desk-rise':'desk-fall'}>{change(pick.quarter)}</dd></div>
        <div><dt>剔除最佳日</dt><dd>{pick.without_best!=null?change(pick.without_best):'—'}</dd></div>
        <div><dt>年化波动</dt><dd>{ratio(pick.volatility)}</dd></div>
      </dl>
    </>:<p role="status">{issue?.reason||status||'暂无符合条件的样本'}</p>}
    {issue&&<small>可比样本 {issue.eligible?.toLocaleString('zh-CN')??'未知'} / {issue.universe?.toLocaleString('zh-CN')??'未知'}</small>}
  </Link>;
}

function ReadingPicks(){
  const {data,isError,isPending}=useQuery({
    queryKey:['news','reading-desk'],
    queryFn:async({signal})=>(await client.get<{items:Item[]}>('/news/reading-desk',{signal})).data,
    staleTime:300000,retry:false,refetchOnWindowFocus:false,refetchInterval:300000,
  });
  // Independent reading suggestions, never evidence pairs. Preserve recency within each tier.
  const rows = [...(data?.items??[])].sort((a,b)=>(b.importance??0)-(a.importance??0));
  const titles = new Set<string>();
  const sources = new Set<string>();
  const picks:Item[]=[];
  for(const row of rows){
    const title=(row.title_zh||row.title).replace(/\s+/g,'').toLowerCase();
    if(!title||titles.has(title)||sources.has(row.source))continue;
    titles.add(title);
    sources.add(row.source);
    picks.push(row);
    if(picks.length===3)break;
  }
  return <section className="mag-wire" id="journal-reading">
    <Link className="mag-kicker mag-more" to="/intelligence"><b>04</b> 24 小时速读 <span>全部摘要 ↗</span></Link>
    {picks.length?picks.map((row,i)=><Link className="mag-story" key={row.id} state={{fromList:'/dashboard'}} to={'/news/'+row.id}>
      <small>{SOURCE_LABELS[row.source]?.label||row.source} · {formatDateTime(row.published_at,'MM-DD HH:mm')}
        {row.importance!=null&&' · 重要度 '+row.importance}</small>
      <strong title={row.title_zh||row.title}>{row.title_zh||row.title}</strong>
      {i===0&&row.summary_zh&&<p>AI 摘要 · {row.summary_zh}</p>}
    </Link>):<p role="status">{isPending?'正在读取报道…':isError?'报道暂时无法读取':'近一天暂无可用摘要'}</p>}
  </section>;
}

function Notebook({note,status}:{note?:Lead['notebook'];status:string}){
  const destination='/digest?view=experts'+(note?'&cutoff='+note.cutoff:'');
  return <section id="journal-notes" className="mag-notes">
    <Link className="mag-kicker" to={destination}><b>03</b> 观察手记 <span>{note?.cutoff} ↗</span></Link>
    {note?<div className="note-essay">
      <small>{note.name} · {note.finding?'已核对报道标题':'待核实问题'}</small>
      <h3><Link to={destination}>{note.finding||note.question}</Link></h3>
      {note.finding&&note.finding!==note.question&&<p>待追踪 · {note.question}</p>}
      {note.id&&<Link className="mag-evidence" state={{fromList:'/dashboard'}} to={'/news/'+note.id}>原始线索 · {note.evidence||'查阅报道'} ↗</Link>}
    </div>:<p role="status">{status||'尚无可引用的观察资料'}</p>}
    <div className="mag-related"><Link to="/intelligence?view=deep">深度阅读 ↗</Link>
      <Link to="/cninfo-reports?peers=liquor-2025">同业试点 · 白酒三家年报 ↗</Link></div>
  </section>;
}

function CoverQuestion({markets}:{markets?:Lead['markets']}){
  const cn=markets?.['A股']?.pick;
  const us=markets?.US?.pick;
  const names=[cn?.name,us?.name].filter(Boolean).join(' 和 ');
  return <h3><Link to="/discovery-editions">
    {cn?.name&&us?.name&&names.length<=26&&cn.without_best!=null&&us.without_best!=null
      ? <><span>{names} 的涨幅，</span><span>有多少靠最好的一天？</span></>
      : <><span>错过涨幅最大的一天，</span><span>还剩多少收益？</span></>}
  </Link></h3>;
}

// Let Grid place the next section in the first free column. The DOM (and
// keyboard order) stays 01–04. Without measurement the normal grid is usable.
function useJournalLayout() {
  const ref = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const grid = ref.current;
    if (!grid || typeof ResizeObserver === 'undefined') return;
    const sections = Array.from(grid.children) as HTMLElement[];
    let frame: number | null = null;
    const measure = () => {
      frame = null;
      const style = getComputedStyle(grid);
      const unit = parseFloat(style.getPropertyValue('--journal-track'));
      const gap = parseFloat(style.columnGap);
      const spans = sections.map(section => Math.ceil((section.getBoundingClientRect().height + gap) / unit));
      if (!spans.every(span => Number.isFinite(span) && span > 0)) return;
      sections.forEach((section, i) => {
        const rows = String(spans[i]);
        if (section.style.getPropertyValue('--journal-rows') !== rows) {
          section.style.setProperty('--journal-rows', rows);
        }
      });
      if (!grid.hasAttribute('data-measured')) grid.setAttribute('data-measured', '');
    };
    // WebKit can re-enter resize delivery on a column change. Batch writes
    // outside delivery, including when fonts and several queries settle together.
    const observer = new ResizeObserver(() => {
      if (frame === null) frame = requestAnimationFrame(measure);
    });
    sections.forEach(section => observer.observe(section, {box:'border-box'}));
    return () => {
      observer.disconnect();
      if (frame !== null) cancelAnimationFrame(frame);
    };
  }, []);
  return ref;
}

export default function Magazine(){
  const layout = useJournalLayout();
  const identity=useAuthStore(s=>String(s.user?.id)+'-'+s.session);
  const {data,isError,isPending}=useQuery({
    queryKey:['discovery-preview',identity],
    queryFn:async({signal})=>(await client.get<Lead>('/discovery-editions/preview',{signal})).data,
    staleTime:300000,retry:false,refetchOnWindowFocus:false,
  });
  const status=isPending?'正在读取…':isError?'本期暂时无法读取':'';
  return <section className="desk-magazine" aria-label="本期看点">
    <header className="mag-mast">
      <h2>本期看点</h2>
      <span aria-hidden="true">RESEARCH JOURNAL</span>
      <nav aria-label="本期目录">
        <a href="#journal-discussion">圆桌</a>
        <a href="#journal-notes">手记</a>
        <a href="#journal-reading">速读</a>
        <a href="#desk-data">数据工作台 ↓</a>
      </nav>
    </header>
    <div className="mag-layout" ref={layout}>
      <section className="mag-lead">
        <Link to="/discovery-editions" className="mag-kicker"><b>01</b> 选股专题 <span>每周 · 趋势与波动 ↗</span></Link>
        <CoverQuestion markets={data?.markets}/>
        <p>先筛出近 21 期和 63 期都上涨、波动率排在较低一半的股票，再看两个市场中各自 63 期涨幅最大的样本。</p>
        <div className="mag-samples">{(['A股','US'] as const).map(m=>
          <Sample key={m} market={m} expected={data?.expected} issue={data?.markets?.[m]} status={status}/>)}</div>
        <small>把涨幅最大那天的收益设为零，其余交易日不变。两地交易日可能不同。</small>
      </section>
      <ForumPulse/>
      <Notebook note={data?.notebook} status={status}/>
      <ReadingPicks/>
    </div>
  </section>;
}
