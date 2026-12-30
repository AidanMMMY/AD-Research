import { Link } from 'react-router-dom';
import { aiReference, trialPath } from '@/components/AITransmission/evidence';
import { cashReference, questionSource } from '../CninfoReports/liquorEvidence';
import { comparisonLink } from '../FilingChanges/draft';

export function RecordText({symbol, text, heading=false}: {symbol:string; text:string; heading?:boolean}) {
  const source = questionSource(symbol) || aiReference(symbol, text)?.citation;
  const pair = text.lastIndexOf('\n\n待核摘录 · ');
  const split = source && text.endsWith('\n'+source) ? text.length-source.length :
    pair > 0 && comparisonLink(symbol,text.slice(pair)) ? pair : -1;
  const statement = split > 0 ? text.slice(0,split).trimEnd() : text;
  return <>
    {heading ? <h2>{statement}</h2> : <p>{statement}</p>}
    {split > 0 && <small className="rd-attached">{text.slice(split).trimStart()}</small>}
  </>;
}

// Links reproduce the cited version. User-entered notes never become independently verified facts.
export function RecordLinks({symbol, text}: {symbol:string; text:string}) {
  const cash = cashReference(symbol, text);
  const ai = aiReference(symbol, text);
  const pair = comparisonLink(symbol, text);
  if (!cash && !pair && !ai) return null;
  return <div className="rd-record-links">
    {cash && <>
      <small>{cash.name} · 2025 合并现金流量表 · 截至 2026-12-26 21:29 北京时间的固定样本</small>
      <div className="rd-actions">
        {cash.pages.map(page=><a key={page} href={cash.pdf+'#page='+page} target="_blank" rel="noreferrer">原件第 {page} 页 ↗</a>)}
        <Link to={cash.peer}>回看三家年报与反证 →</Link>
      </div>
    </>}
    {ai && <div className="rd-actions">
      {ai.originals.map(source => <a key={source.url} href={source.url} target="_blank" rel="noreferrer">{source.label} ↗</a>)}
      <Link to={trialPath(ai.day)}>回看当期产业链证据与反例 →</Link>
    </div>}
    {pair && <Link to={pair}>回查所记两期版本 →</Link>}
  </div>;
}

export function AttachedExcerpt({text}:{text:string}) {
  return <div className="rd-quote">
    <strong>保存时附上以下摘录</strong>
    <p>{text}</p>
    <small>来自同一家公司的两期报告。请核对原页、单位、合并范围和修订关系。摘录本身不能确证判断。</small>
  </div>;
}
