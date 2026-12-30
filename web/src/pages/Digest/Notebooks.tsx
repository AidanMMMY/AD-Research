import type { Review } from '@/api/digest';
import { reviewInterruption } from './reviewInterruption';
import { useRadarReturn } from './useRadarReturn';
import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import client from '@/api/client';
import { SOURCE_LABELS } from '@/components/NewsCard';
import { formatDateTime } from '@/utils/datetime';

type Evidence = {id:number; source:string; date:string; title:string};
type Desk = {
  name:string; question:string; risk:string; state:string; items:Evidence[];
  reason?:string; quote?:string; finding?:string; previous?:{cutoff:string;finding:string};
};
type Issue = {
  review?: Pick<Review,'status'|'reason'|'stage'> & {completed:number; total:number};
  cutoff:string; due:string; models:string[]; coverage:Record<string,number>; truncated:boolean;
  inspection?:{sample:number;issuers:number;state:string;items:{
    news:Evidence;issuer:{name:string;code:string;url:string;evidence:string;date:string};path:string;test:string
  }[]};
  desks:Record<string,Desk>; open:Evidence[];
  emerging:{term:string;items:Evidence[];sources:number;recurring:boolean}[];
};
const status:Record<string,string> = {
  empty:'暂无可用样本', unchanged:'材料无变化', pending:'复核未完成', pass:'两轮通过',
  unknown:'证据不足', conflict:'存在分歧', unanchored:'未定位到原题',
};
const inspectionNotes:Record<string,string>={
  not_started:'领域复核未完成，跨行业核对尚未启动。',
  pending:'本期核对未完成。',
  insufficient:'可核实材料不足。',
  no_candidates:'初核未发现需要复核的候选关系。',
  reviewed:'本期样本没有通过复核的间接关联。',
};
const desks:Record<string,string>={aesthetics:'aesthetics',aging:'aging',pets:'pets',consumer:'consumer',
  culture:'culture',social:'opinion',work:'society',health:'society',power:'industry',freight:'industry',
  frontier:'science',climate:'science'};
type Remember = ReturnType<typeof useRadarReturn>['remember'];
function Sources({items, group, remember}:{items:Evidence[]; group:string; remember?:Remember}) {
  return <>{items.map(row=><p key={row.id}>
    <small>{formatDateTime(row.date,'MM-DD HH:mm','未知')} · {SOURCE_LABELS[row.source]?.label || row.source}</small>
    <Link to={'/news/'+row.id} state={{fromList:'/digest'}} data-radar-link={group+'-'+row.id} onClick={remember} dir="auto">{row.title} →</Link>
  </p>)}</>;
}

function displayState(d: Desk) {
  if (d.state !== 'pass') return d.state;
  const quote = d.quote;
  return d.finding?.trim() && quote && quote.trim().length >= 4 && d.items.some(e=>e.title.includes(quote))
    ? 'pass' : 'unanchored';
}

function earlierDesk(d:Desk, cutoff:string):Desk {
  const previous = d.previous;
  const prior = previous?.cutoff;
  const valid = prior && /^\d{4}-\d{2}-\d{2}$/.test(prior) && prior < cutoff &&
    Number.isFinite(Date.parse(prior)) && new Date(prior).toISOString().startsWith(prior);
  return {...d, state:displayState(d), previous:valid && previous.finding?.trim() ? previous : undefined};
}

export function NotebookIssue({issue, remember}:{issue:Issue; remember?:Remember}) {
  const entries=Object.entries(issue.desks).map(([key,d])=>[key,earlierDesk(d,issue.cutoff)] as const);
  const passed=entries.filter(([,d])=>d.state==='pass').length;
  const pending=entries.filter(([,d])=>d.state==='pending').length;
  const questions = entries.filter(([,d]) => d.items.length && ['conflict','unknown'].includes(d.state));
  const changes = entries.filter(([,d]) => d.state === 'pass' && d.previous &&
    d.previous.finding.trim() !== d.finding?.trim());
  const review=issue.review;
  const indexCount=Object.values(issue.coverage).reduce((a,b)=>a+b,0);
  return <>
    <header className="digest-hero">
      <div>
        <div className="digest-hero__meta">每周日复看 · 截至 {issue.cutoff} 00:00 前七天 · 北京时间</div>
        <h1 className="digest-hero__title">跨领域观察手记</h1>
        <p className="radar-lead">先看本周有哪些新信号，再看什么证据会改变判断。</p>
        <p>根据已收录原题整理，每个领域最多选取五个不同来源。来源之间可能转载，标题不能替代全文核实。</p>
        {issue.truncated && <p className="digest-correction">本期扫描达到上限，较早材料可能未纳入。</p>}
      </div>
      <div className="digest-facts">
        <div className="radar-stats"><div>领域<strong>{entries.length}</strong></div><div>通过复核<strong>{passed}</strong></div><div>候选话题<strong>{issue.emerging.length}</strong></div></div>
        {review?.status==='pending' ? <p className="digest-correction">
          已核对 {review.completed} / {review.total} 个送审领域。{reviewInterruption(review)}。
        </p> : pending>0 && <p className="digest-correction">有 {pending} 个领域尚未完成复核。本期未记录中断环节。</p>}
        <p>{issue.models.join(' · ') || '本期未取得模型结果'} · 下次复看 {issue.due}</p>
        {indexCount>0 && <p>另有 {indexCount} 条新增栏目索引，仅供读者查阅，不参与模型判断。</p>}
        <Link to="/news?market=opinion">浏览作者观点 →</Link>
      </div>
    </header>
    {questions.length + changes.length > 0 && <nav className="field-priority" aria-label="本期复看">
      {questions.map(([k,d]) => <a href={'#desk-'+k} key={k}>
        <small>待核 · {d.name}</small>{d.question} ↓
      </a>)}
      {changes.map(([k,d]) => <a href={'#desk-'+k} key={k}>
        <small>对照前期表述 · {d.name}</small>{d.question} ↓
      </a>)}
    </nav>}
    {issue.inspection && <>
      <div className="radar-strip"><strong>跨行业假设 · 待证伪</strong><span>
        {issue.inspection.sample>0 && <>选取 {issue.inspection.sample} 条无明确关联的原题，对照 {issue.inspection.issuers} 家有业务证据的公司。</>}
        不会写入标的评分。
      </span></div>
      {issue.inspection.items.map(v=><section key={v.news.id} className="radar-story">
        <div><h3>{v.issuer.name} · {v.issuer.code}</h3>
          <a href={v.issuer.url} target="_blank" rel="noreferrer">{v.issuer.date} · {v.issuer.evidence} ↗</a></div>
        <div><p>{v.path}</p><p>下一步核实 · {v.test}</p></div>
        <div className="radar-evidence"><Sources group="inspection" remember={remember} items={[v.news]}/></div>
      </section>)}
      {!issue.inspection.items.length && <p>{inspectionNotes[issue.inspection.state] || '本期核对状态待确认。'}</p>}
    </>}
    <div className="radar-strip"><strong>长期跟踪</strong><span>选择领域直接跳转，未通过的判断不展示</span></div>
    <nav className="field-index" aria-label="跟踪领域">{entries.map(([k,d])=>
      <a key={k} href={'#desk-'+k}>{d.name}</a>)}<a href="#desk-open">新话题 ↓</a></nav>
    {entries.map(([key,d])=><section className="radar-story field-entry" key={key} id={'desk-'+key}>
      <div><small>{status[d.state] || '待核实'}</small><h2>{d.name}</h2>
        {desks[key] && <Link to={'/news?market='+desks[key]}>查阅相关栏目 →</Link>}</div>
      <div>
        <h3>{d.question}</h3>
        {d.state==='pass' && (d.previous ? <div className="field-history">
          <div><small>此前判断 · {d.previous.cutoff}</small><p>{d.previous.finding}</p></div>
          <div><small>本期判断 · {issue.cutoff}</small><p>{d.finding}</p></div>
        </div> : <p>{d.finding}</p>)}
        {(d.state==='conflict' || d.state==='unknown') && d.reason &&
          <p className="digest-correction">模型复核意见 · {d.reason}</p>}
        {d.state!=='pass' && d.previous && <details><summary>此前判断 · {d.previous.cutoff}</summary><p>{d.previous.finding}</p></details>}
        <p><small>反证条件</small> · {d.risk}</p>
      </div>
      <div className="radar-evidence">
        {d.state==='pass' && <><small>原题摘录</small><p dir="auto">{d.quote}</p></>}
        {d.items.length>0 ? <details><summary>核对 {d.items.length} 条原题与出处</summary><Sources group={'desk-'+key} remember={remember} items={d.items}/></details> :
          <p>本期未匹配到可分析的原题，不能据此判断行业没有变化。</p>}
      </div>
    </section>)}
    <div className="radar-strip field-entry" id="desk-open"><strong>新话题 · 先观察</strong>
      <span>从多来源标题中发现的同名词组，可能同名异义或来自同一通稿。</span></div>
    <div className="field-clusters">{issue.emerging.map((c,index)=><details key={c.term}>
      <summary>{c.term} · {c.sources} 个来源{c.recurring?' · 上周也出现':''}</summary>
      <Sources group={'cluster-'+index} remember={remember} items={c.items}/></details>)}</div>
    {issue.open.length>0 && <details><summary>另看 {issue.open.length} 条异常变化线索</summary><Sources group="open" remember={remember} items={issue.open}/></details>}
    {!issue.open.length && !issue.emerging.length && <p>本周没有匹配到新话题。</p>}
  </>;
}

export default function Notebooks() {
  const [params,setParams]=useSearchParams();
  const q=useQuery({queryKey:['digest','notebooks'],staleTime:300000,
    queryFn:async()=>(await client.get<{issues:Issue[]}>('/digest/notebooks')).data.issues});
  const cutoff=params.get('cutoff');
  const issue=cutoff?q.data?.find(i=>i.cutoff===cutoff):q.data?.[0];
  const {root,remember}=useRadarReturn(issue ? 'notebooks-'+issue.cutoff : undefined);
  return <div ref={root} className="page-shell digest-page opportunity">
    <div className="radar-strip"><strong>研究观察员 · 最近八期</strong>
      <Link to="/intelligence?view=ai-chain&window=7d" state={{fromNotebooks:true}}
        data-radar-link="ai-chain" onClick={remember}>AI 产业链 · 当前近 7 天 →</Link>
      <Link to="/agent-forum">打开 AI 圆桌 →</Link>
      {!!q.data?.length && <select aria-label="手记期次" value={issue?.cutoff || ''}
        onChange={e=>setParams({view:'experts',cutoff:e.target.value})}>
        {!issue && <option value="" disabled>选择期次</option>}
        {q.data.map(i=><option key={i.cutoff}>{i.cutoff}</option>)}
      </select>}</div>
    {q.isLoading?<p role="status">正在读取手记…</p>:q.isError?<p role="alert">读取失败。 <button onClick={()=>void q.refetch()}>重试</button></p>:
      issue?<NotebookIssue issue={issue} remember={remember}/>:<p>{cutoff?'最近八期没有对应记录。':'首期尚未生成。'}打开页面不会发起模型请求。</p>}
  </div>;
}
