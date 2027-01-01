import { leadOnly } from '@/utils/newsEvidence';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { originalUrl } from '@/components/ArticleReading';
import { SOURCE_LABELS } from '@/components/NewsCard';
import type { NewsArticle } from '@/types/news';
import { formatDateTime } from '@/utils/datetime';
import { cashQuestionPath } from '../CninfoReports/liquorEvidence';
import { sourcePassage, sourceTerms } from './sourcePassage';

type Props = {item:NewsArticle; original:string; label:string; initial:boolean; onChange:(open:boolean)=>void};
export default function SourceCheck({item,original,label,initial,onChange}:Props) {
  const [index,setIndex]=useState(0);
  const [query,setText]=useState('');
  const [cursor,move]=useState(0);
  const setQuery=(value:string)=>{setText(value);move(0);};
  const summary = !leadOnly(item) && item.summary_zh?.trim();
  const claims=(summary || item.title).split(/(?<=[。！？])|\n+/u).map(s=>s.trim()).filter(Boolean);
  const claim=claims[index] ?? claims[0] ?? '';
  const source=item.link_only ? '' : original;
  const posted=formatDateTime(item.published_at,'YYYY-MM-DD HH:mm','未知');
  const duplicate=item.duplicate_of;
  const liquor=item.id===9481817 && item.source==='huxiu' && posted.startsWith('2026-12-23')
    && item.title.includes('开瓶率') && source.includes('水井坊') && source.includes('口子窖')
    && source.includes('开瓶') && !source.includes('今世缘') && (!duplicate || duplicate===item.id);
  const terms=useMemo(()=>sourceTerms(source,claim,(item.symbols??[]).flatMap(s=>[s.name_zh||'',s.name||''])),[item.symbols,source,claim]);
  const shortcuts=liquor ? [...new Set(['口子窖','水井坊',...terms])] : terms;
  const passage=useMemo(()=>sourcePassage(source,item.title,claim,query,cursor),[source,item.title,claim,query,cursor]);
  const control=useRef<HTMLElement>(null);
  useEffect(()=>{
    if (initial) {
      control.current?.focus({preventScroll:true});
      control.current?.scrollIntoView?.({block:'start'});
    }
  },[initial]);
  return <details className="source-check" open={initial} onToggle={e=>onChange(e.currentTarget.open)}>
    <summary ref={control}>核查这条说法</summary>
    <div>
      <small>{summary?'待核 · AI 摘要':'待核 · 原标题'}</small>
      <p>{claim}</p>
      {claims.length>1 && <div className="check-steps">
        <button type="button" disabled={!index} onClick={()=>{setIndex(index-1);setQuery('');}}>上一句</button>
        {index+1} / {claims.length}
        <button type="button" disabled={index+1>=claims.length} onClick={()=>{setIndex(index+1);setQuery('');}}>下一句</button>
      </div>}
      <small>{SOURCE_LABELS[item.source]?.label || item.source} · 北京时间发布 {posted} · 收录 {formatDateTime(item.fetched_at,'YYYY-MM-DD HH:mm','未知')}</small>
      {source ? <>
        <input type="search" aria-label="查找本文原文" placeholder="在本文中查找原文用词或数字" value={query}
          onChange={e=>setQuery(e.target.value)} maxLength={120}/>
        {!!shortcuts.length && <div className="check-steps">查找
          {shortcuts.map(term=><button key={term} type="button" aria-pressed={query===term}
            onClick={()=>setQuery(query===term?'':term)}>{term}</button>)}
        </div>}
        {item.ai_cleanup_status==='cleaned' && <p className="check-limit">已用 AI 整理收录文本，请对照原站。</p>}
        {passage ? <>
          <small>{label} · {passage.kind}{passage.count>1 && ' · '+(cursor%passage.count+1)+' / '+passage.count}</small>
          {passage.count>1 && <button type="button" className="check-next" onClick={()=>move(cursor+1)}>下一处</button>}
          <blockquote key={passage.line} dir="auto">{passage.line}</blockquote>
        </> : <p role="status">{query.trim()?'当前收录文本没有这一写法。':'未定位到对应原句。可用原文语言查找，或直接查出处。'}</p>}
      </> : <p>未收录可核对的原文，无法从标题或译文确认。</p>}
      <p className="check-limit">此处未核实独立来源。请核对主体、时间、单位与生效条件。原站修订记录不完整。</p>
      {originalUrl(item.url) && <a href={item.url} target="_blank" rel="noreferrer">查报道出处 ↗</a>}
      {duplicate && duplicate!==item.id && <p>可能同源，不能重复计证。<Link to={'/news/'+duplicate+'?check=1'} state={{fromList:'/news/'+item.id}}>查看系统匹配的报道 →</Link></p>}
      {liquor && <p>开瓶促销 · 这篇报道提到水井坊和口子窖，未提今世缘。它晚于 2025 财年，不能据此判断销售收现或回款速度。
        <Link to={cashQuestionPath()}>回到三家酒企的现金流问题与年报原页 →</Link></p>}
    </div>
  </details>;
}
