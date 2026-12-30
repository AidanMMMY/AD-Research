import { analysisHref, rememberList, listVisit } from '@/utils/analysisJourney';
import { useLayoutEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { relatedPath, taskFor } from '@/navigation';
import { Select } from 'antd';
import { create } from 'zustand';
import { useAuthStore } from '@/stores/auth';
import { analysisCodes } from '@/hooks/useAnalysisCodes';
import './workflow.css';

export function safeSymbol(value?:string|null) {
  const code = value?.trim().toUpperCase();
  return code && analysisCodes(code)[0] === code ? code : '';
}

export function ResearchLinks({symbol, omit, separate=false}: {symbol?:string|null;omit?:string;separate?:boolean}) {
  const code = safeSymbol(symbol);
  const location = useLocation();
  if (!code) return null;
  const id = encodeURIComponent(code);
  const query = new URLSearchParams(location.search);
  const same = query.get('symbol')?.toUpperCase() === code;
  const desk = same ? relatedPath('/research-desk', location.pathname, query) : '/research-desk';
  const linked = desk !== '/research-desk';
  const peer = (path: string) => linked ? relatedPath(path, location.pathname, query) : path + '?symbol=' + id;
  const links = [
    ['行情', '/instruments/'+id],
    ...( /^\d{6}(\.(SZ|SH|BJ))?$/.test(code) ?
      [['定期报告','/cninfo-reports?symbol='+id],['变化对比','/filing-changes?symbol='+id],['券商研报','/research-reports?symbol='+id]]
      : /^[A-Z][A-Z.-]{0,9}$/.test(code) && !/\.(HK|JP|SH|SZ|BJ)$/.test(code) ? [['查 SEC','/sec-filings?symbol='+id]] : []),
    ['情景分析',peer('/scenarios')],['笔记',peer('/research')],
    ...(linked && omit !== '情景分析' ? [['返回原判断',desk]] : []),
    [linked ? '新增判断' : '跟踪判断','/research-desk?symbol='+id],['提问草稿','/chat?symbol='+id],
  ];
  return <nav className="rf-links" aria-label={code+' 研究工具'}>
    <strong>{code}</strong>
    <span>相关工具</span>
    {links.filter(([label])=>label!==omit).map(([label,href])=>{
      const destination = taskFor(href.split('?')[0]);
      const jumps = destination && destination.task !== taskFor(location.pathname)?.task;
      const context = jumps ? destination.group.label + ' / ' + destination.task.label : undefined;
      return <Link key={label} to={href} title={context} target={separate?'_blank':undefined} rel={separate?'noopener':undefined}>
        {label}{jumps && <span className="rf-jump" aria-hidden="true">↗</span>}
      </Link>;
    })}
  </nav>;
}

type Candidate = {code:string; name?:string|null};
// In-memory only. No cross-account persistence or automated quote fetching.
const useCandidates = create<{owner:string; items:Candidate[]}>(()=>({owner:'',items:[]}));
export function CandidateBar({rows,returnParams}:{rows:Candidate[];returnParams?:URLSearchParams}) {
  const location = useLocation();
  const owner=useAuthStore(s=>[s.user?.id,s.session].join('/'));
  const state=useCandidates();
  const items=state.owner===owner ? state.items : [];
  const choices=new Map(items.map(r=>[r.code,r]));
  for(const row of rows) {
    const code=safeSymbol(row.code);
    if(code) choices.set(code,{...row,code});
  }
  const codes=items.map(r=>r.code);
  const isList = location.pathname === '/screen' || location.pathname === '/scores';
  const via = isList ? location.pathname.slice(1) + '.' + location.key : undefined;
  const remember = () => {
    if (via) rememberList(owner, via, returnParams?.toString() ?? location.search);
  };
  const ready = rows.length > 0;
  const returnKey = location.state?.analysisReturn ?? via;
  useLayoutEffect(() => {
    const visit = listVisit(owner, via) ?? listVisit(owner, returnKey);
    if (!ready || !visit) return;
    const frame = requestAnimationFrame(() => {
      const content = document.querySelector('.app-layout__content');
      if (content) content.scrollTop = visit.top;
      document.getElementById('rf-selection')?.focus({preventScroll:true});
    });
    return () => cancelAnimationFrame(frame);
  }, [owner, returnKey, ready, via]);
  if(!choices.size) return null;
  return <div className="rf-pick">
    <label htmlFor="rf-selection">对比清单 <small>{items.length}/10</small></label>
    <Select id="rf-selection" mode="multiple" allowClear maxCount={10} maxTagCount={3}
      placeholder="从当前结果选择，跨页保留" optionFilterProp="label"
      value={codes} options={[...choices.values()].map(({code,name})=>({value:code,label:name ? code+' · '+name : code}))}
      onChange={next=>useCandidates.setState({owner,items:next.map(code=>choices.get(code)!)})} />
    {items.length>0 && <div className="rf-links">
      <Link to={analysisHref('/comparison',codes,via)} onClick={remember}>收益对比</Link>
      {items.length>1 && <Link to={analysisHref('/correlation',codes,via)} onClick={remember}>相关性</Link>}
      {items.length===1 && <Link to={'/instruments/'+encodeURIComponent(codes[0])}>标的详情</Link>}
    </div>}
  </div>;
}

export function Retry({label,onRetry}:{label:string;onRetry:()=>void}) {
  return <div className="rf-retry" role="alert">{label}暂时无法读取 <button type="button" onClick={onRetry}>重试</button></div>;
}

export function LocalFilter({value,onChange,label}:{value:string;onChange:(s:string)=>void;label:string}) {
  return <input type="search" className="rf-search" aria-label={label} placeholder={label} value={value}
    onChange={e=>onChange(e.target.value)} />;
}

export function DraftIdeas({symbol,select}:{symbol?:string|null;select:(text:string)=>void}) {
  const [picked,pick]=useState('');
  const topic=safeSymbol(symbol)||'这份材料';
  return <div className="rf-ideas">
    <span>起草问题</span>
    {[
      ['盈利质量','对照'+topic+'的利润、经营现金流和应收变动，标出报告期与证据，缺项留空。'],
      ['反向验证','针对'+topic+'，列出最强的反面证据、能推翻原判断的条件和下次核对指标。'],
      ['核对预期','核对'+topic+'中管理层目标与实际进展，区分原文、推断和未知，注明披露日期。'],
    ].map(([label,text])=><button key={label} type="button" aria-pressed={picked===label}
      onClick={()=>{pick(label);select(text);}}>{label}</button>)}
  </div>;
}
