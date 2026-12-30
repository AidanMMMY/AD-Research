import type { MouseEvent } from 'react';
import { TransmissionPanel } from '@/components/AITransmission';
import { useQuery } from '@tanstack/react-query';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { fetchAIChain, type ChainSegment, type ChainStory } from '@/api/aiChain';
import { mediaNote, originalUrl } from '@/components/ArticleReading';
import { SOURCE_LABELS } from '@/components/NewsCard';
import { formatDateTime } from '@/utils/datetime';
import { useRadarReturn } from '../Digest/useRadarReturn';
import './ai-chain.css';

const states = {full:'有来源文本', excerpt:'仅摘录', title:'仅标题'};
const when = (value: string) => formatDateTime(value, 'YYYY-MM-DD HH:mm', '时间待核');

// Keep the notebook as the previous history entry when crossing the two columns on mobile.
function jump(event: MouseEvent<HTMLAnchorElement>) {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  const target = document.getElementById(event.currentTarget.hash.slice(1));
  if (!target) return;
  event.preventDefault();
  target.focus({preventScroll:true});
  target.scrollIntoView?.({block:'start'});
}

function amount(value: number | null) {
  if (value == null || !Number.isFinite(value)) return '—';
  return <span className={value > 0 ? 'ad-color-rise' : value < 0 ? 'ad-color-fall' : undefined}>
    {value > 0 && '+'}{value.toFixed(2)}
  </span>;
}

function Markets({segments, dates}: {segments: ChainSegment[]; dates: string[]}) {
  const rows = Array.from(new Map(segments.flatMap(s => s.markets)
    .map(m => [m.sector_type + '/' + m.name, m])).values());
  return <aside className="chain-markets" id="chain-markets" tabIndex={-1}>
    <h2>A 股资金样本</h2>
    {!dates.length || !rows.length ? <p>暂无对应板块资金样本。</p> : <>
      <p>板块主力净额估算 · 亿元 · 截至 {dates[dates.length-1]}</p>
      <table aria-label="板块主力净额，单位亿元">
        <thead><tr><th scope="col">板块</th><th scope="col">当日</th><th scope="col">近 5 日</th></tr></thead>
        <tbody>{rows.map(m => <tr key={m.sector_type+'/'+m.name}>
          <th scope="row">{m.name} <small>{m.sector_type}</small></th><td>{amount(m.net_yi)}</td>
          <td>{dates.length === 5 && m.days === 5 ? amount(m.five_day_net_yi) :
            <small>缺样 · {m.days}/5</small>}</td>
        </tr>)}</tbody>
      </table>
      <p>资金按交易日统计，独立于报道时段。板块可能重叠，不能相加或据此判断事件影响。— 表示缺测。</p>
      <details><summary>样本交易日与口径</summary>{dates.join(' · ')}<p>采用平台板块资金流数据，逐行未记录上游渠道。仅在五个样本交易日都有记录时显示合计。</p></details>
    </>}
    <a href="#chain-news" className="chain-jump" onClick={jump}>回到报道 ↑</a>
  </aside>;
}

type StoryProps = {
  item: ChainStory;
  labels: Map<string,string>;
  remember: ReturnType<typeof useRadarReturn>['remember'];
};
function Story({item, labels, remember}: StoryProps) {
  const title = item.title_zh || item.title;
  const url = originalUrl(item.url || '');
  const source = item.source_name && item.source_name !== item.source
    ? item.source_name : SOURCE_LABELS[item.source]?.label || item.source || '来源待核';
  return <article className="chain-story">
    <div className="chain-meta">
      <span>{source}</span>
      <time dateTime={item.published_at}>{formatDateTime(item.published_at,'MM-DD HH:mm','时间待核')}</time>
      <span>{item.text_state === 'title' ? states.title : mediaNote(item.source) ?? states[item.text_state]}</span>
      {item.merged_count > 0 && <span>另折叠 {item.merged_count} 条</span>}
    </div>
    <h3><Link to={'/news/'+item.id} dir="auto" state={{fromList:'/intelligence'}}
      data-radar-link={'story-'+item.id} onClick={remember}>{title}</Link></h3>
    {title !== item.title && <p dir="auto">{item.title}</p>}
    <div className="chain-meta">
      <strong>{item.event === '仅标题线索' ? '主题线索' : item.event}</strong>
      <span>{item.scope === 'direct' ? '含 AI 相关词' : '仅环节相关'} · {item.matched}</span>
      <span>{item.segments.map(key=>labels.get(key) || key).join(' / ')}</span>
    </div>
    <div className="chain-links">
      {item.text_state !== 'title' && <Link to={'/news/'+item.id+'?check=1'}
        state={{fromList:'/intelligence'}} data-radar-link={'check-'+item.id}
        aria-label={'核查报道 · '+title} onClick={remember}>核查报道 →</Link>}
      {url ? <a href={url} target="_blank" rel="noreferrer" aria-label={'查出处 · '+title}>查出处 ↗</a>
        : <span>暂无原站链接</span>}
    </div>
  </article>;
}

export default function AIChain() {
  const [params,setParams] = useSearchParams();
  const {state} = useLocation();
  const navigate = useNavigate();
  const period = params.get('window') === '7d' ? '7d' : '24h';
  const key = params.get('segment') || '';
  const {data,isError,isLoading,isFetching,refetch} = useQuery({
    queryKey:['news','ai-chain',period],
    queryFn:({signal})=>fetchAIChain(period,signal),
    retry:false, staleTime:300000, refetchOnWindowFocus:false,
  });
  const {root,remember} = useRadarReturn(data ? 'chain-'+period+'-'+key : undefined);
  const segments = data?.segments ?? [];
  const labels = new Map(segments.map(s=>[s.key,s.label]));
  const chosen = key ? segments.filter(s=>s.key===key) : segments;
  const segment = key ? chosen[0] : undefined;
  // A story may occur in the sample of more than one segment. Keep the
  // service's ranking within each segment and show each ID once in the union.
  const stories = Array.from(new Map(chosen.flatMap(s=>s.items).map(item=>[item.id,item])).values());
  if (!key) stories.sort((a,b)=>Date.parse(b.published_at)-Date.parse(a.published_at));

  function select(name: 'segment'|'window', value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(name,value);
    else next.delete(name);
    setParams(next,{replace:true,preventScrollReset:true,state});
  }
  return <div className="ai-chain" ref={root}>
    <div className="chain-heading">
      <h1>AI 产业链</h1>
      <div className="wire-reading-tools" role="group" aria-label="报道时段">
        {state?.fromNotebooks && <button type="button" onClick={()=>navigate(-1)}>← 返回手记</button>}
        <button type="button" aria-pressed={period==='24h'} onClick={()=>select('window','24h')}>近 24 小时</button>
        <button type="button" aria-pressed={period==='7d'} onClick={()=>select('window','7d')}>近 7 天</button>
        <button type="button" disabled={isFetching} onClick={()=>void refetch()}>{isError?'重试':'刷新'}</button>
      </div>
    </div>
    {isLoading && <p role="status">正在整理已收录的报道…</p>}
    {isError && <p role="alert">未能读取产业链线索。{data && '保留上次读取的样本，请留意截止时间。'}</p>}
    {data && <>
      <p>北京时间 {when(data.start_at)} 至 {when(data.end_at)} · 折叠重复后 {data.unique_count} 条线索</p>
      {data.limited && <strong role="status">扫描达到上限，仅覆盖部分报道。</strong>}
      <div className="chain-filter" role="group" aria-label="产业链环节">
        <button type="button" aria-pressed={!key} onClick={()=>select('segment','')}>
          全部环节 <b>{data.unique_count}</b></button>
        {segments.map(s=><button type="button" key={s.key} aria-pressed={key===s.key}
          onClick={()=>select('segment',s.key)}>{s.label} <b>{s.count}</b></button>)}
      </div>
      <details className="chain-method">
        <summary>按原标题筛选，环节可重叠，事件均待核实</summary>
        <p>按发布时间取截止前已收录的报道。每个环节选录至多 12 条，优先展示有具体事件与 AI 相关词的线索。全部环节合并选录，按发布时间倒序排列。</p>
        <p>同标题或同链接折叠了 {data.merged_count} 条。近似转载仍可能重复，来源数按渠道统计，不能当作独立核证。来源文本可能只含节目说明或部分原文。</p>
      </details>
    </>}
    <TransmissionPanel filtersReady={!isLoading}/>
    {data && (key && !segment ? <p role="status">找不到该环节，请选择「全部环节」。</p> :
      <div className="chain-grid">
        <section id="chain-news" tabIndex={-1} aria-labelledby="chain-title">
          <div className="chain-heading">
            <h2 id="chain-title">{segment?.label || '全部环节'} · 报道选录</h2>
            <a className="chain-jump" href="#chain-markets" onClick={jump}>看资金样本 ↓</a>
          </div>
          <div className="chain-meta" aria-live="polite">
            {segment && <><span>共 {segment.count} 条</span><span>含 AI 相关词 {segment.direct_count} 条</span><span>{segment.source_count} 个来源渠道</span></>}
            <span>{stories.length ? '展示 '+stories.length+' 条' : '该时段暂无匹配报道，可换时段或环节。'}</span>
          </div>
          <div className="chain-list">{stories.map(item=><Story key={item.id} item={item} labels={labels} remember={remember}/>)}</div>
        </section>
        <Markets segments={chosen} dates={data.market_dates}/>
      </div>)}
  </div>;
}
