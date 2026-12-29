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
  pick:{name:string;code:string;quarter:number;volatility:number;window:number[]}|null;
};
type Lead = {
  expected:string;markets:Partial<Record<'A股'|'US',Slice>>;
  notebook:{cutoff:string;name:string;question:string;finding?:string;evidence?:string;id?:number}|null;
};
type Item = {id:number;title:string;title_zh:string|null;source:string;published_at:string;event_category:string|null};
const ratio=(v:number)=>(v*100).toFixed(2)+'%';

function Sample({market,issue,expected,status}:{market:'A股'|'US';issue?:Slice;expected?:string;status:string}) {
  const pick=issue?.pick;
  const link='/discovery-editions?market='+market+(issue?'&week='+issue.week:'');
  return <Link to={link} className="mag-sample">
    <div><b>{market==='US'?'美股':'A 股'} ↗</b><small>{issue&&issue.week!==expected?'往期 · ':''}{issue?.as_of||issue?.week}</small></div>
    {issue&&<small>可比 {issue.eligible?.toLocaleString('zh-CN')??'未知'} / {issue.universe?.toLocaleString('zh-CN')??'未知'}</small>}
    {pick?<>
      <div className="mag-name"><strong>{pick.name||pick.code}</strong>{pick.name&&<small>{pick.code}</small>}</div>
      <Sparkline data={pick.window} height={62} width="100%" strokeWidth={2} />
      <div className="mag-numbers">
        <span><small>63 期涨跌</small><b className={pick.quarter>=0?'desk-rise':'desk-fall'}>{pick.quarter>0?'+':''}{ratio(pick.quarter)}</b></span>
        <span><small>年化波动</small><b>{ratio(pick.volatility)}</b></span>
      </div>
    </>:<p role="status">{issue?.reason||status||'暂无符合条件的样本'}</p>}
  </Link>;
}

function Compare(){
  const {data,isError,isPending}=useQuery({
    queryKey:['news','reading-desk'],
    queryFn:async({signal})=>(await client.get<{items:Item[]}>('/news/reading-desk',{signal})).data,
    staleTime:300000,retry:false,refetchOnWindowFocus:false,
  });
  const byCategory=new Map<string,Item>();
  let pair:Item[]=[];
  for(const row of data?.items??[]){
    const key=row.event_category;
    if(!key||key==='other')continue;
    const first=byCategory.get(key);
    if(!first)byCategory.set(key,row);
    else if(first.source!==row.source&&first.id!==row.id){pair=[first,row];break;}
  }
  const target='/intelligence?view=compare'+pair.map(r=>'&read='+r.id).join('');
  return <section className="mag-compare">
    <Link className="mag-kicker" to={target}>报道对读 <span>过去 24 小时 ↗</span></Link>
    {pair.length?<><p>同类事件，不同来源。两篇报道在说同一件事吗？</p>
      {pair.map(row=><Link className="mag-story" key={row.id} to={'/news/'+row.id}>
        <small>{SOURCE_LABELS[row.source]?.label||row.source} · {formatDateTime(row.published_at,'MM-DD HH:mm')}</small>
        <strong>{row.title_zh||row.title}</strong>
      </Link>)}
      <Link className="mag-more" to={target}>并排读这两篇 →</Link></>:
      <p role="status">{isPending?'正在查找报道…':isError?'报道暂时无法读取':'近一天暂无同类跨来源报道'}</p>}
  </section>;
}

export default function Magazine(){
  const identity=useAuthStore(s=>String(s.user?.id)+'-'+s.session);
  const {data,isError,isPending}=useQuery({
    queryKey:['discovery-preview',identity],
    queryFn:async({signal})=>(await client.get<Lead>('/discovery-editions/preview',{signal})).data,
    staleTime:300000,retry:false,refetchOnWindowFocus:false,
  });
  const note=data?.notebook;
  const status=isPending?'正在读取…':isError?'本期暂时无法读取':'';
  return <section className="desk-magazine" aria-label="本期看点">
    <header><h2>本期看点</h2><span aria-hidden="true">RESEARCH JOURNAL</span></header>
    <div className="mag-layout">
      <section className="mag-lead">
        <Link to="/discovery-editions" className="mag-kicker">选股专题 <span>每周 · 趋势与波动 ↗</span></Link>
        <h3>上涨时，谁走得更稳？</h3>
        <p>各取本市场低波动筛选首例，按各自交易日观察。样本仅供复核。</p>
        <div className="mag-samples">{(['A股','US'] as const).map(m=>
          <Sample key={m} market={m} expected={data?.expected} issue={data?.markets?.[m]} status={status}/>)}</div>
      </section>
      <ForumPulse/>
      <section className="mag-notes">
        <Link className="mag-kicker" to={'/digest?view=experts'+(note?'&cutoff='+note.cutoff:'')}>观察手记 <span>{note?.cutoff} ↗</span></Link>
        {note?<><small>{note.name} · {note.finding?'两轮核过原题':'待核实问题'}</small>
          <h3>{note.finding||note.question}</h3>
          {note.id&&<Link className="mag-evidence" to={'/news/'+note.id}>原始线索 · {note.evidence} ↗</Link>}</>:<p role="status">{status||'尚无可引用的观察资料'}</p>}
        <div className="mag-related"><Link to="/intelligence?view=deep">深度阅读 ↗</Link>
          <Link to="/cninfo-reports?peers=liquor-2025">同业试点 · 白酒三家年报 ↗</Link></div>
      </section>
      <Compare/>
    </div>
  </section>;
}
