import { Link } from 'react-router-dom';
import { ComputeRecordLink } from '@/components/AITransmission/Updates';
import { aiReference, trialPath } from '@/components/AITransmission/evidence';
import { cashQuestionPath, cashReference, questionSource } from '../CninfoReports/liquorEvidence';
import { comparisonLink } from '../FilingChanges/draft';

// Page links come from the reviewed report, never a URL or page supplied by a note.
const quarter: Record<string, [string, string, number[]]> = {
  '600779.SH': ['1225259501','2026-04-30',[9,11,12]],
  '603369.SH': ['1225244905','2026-04-29',[8,10]],
  '603589.SH': ['1225145247','2026-04-23',[7,9,10]],
};

function attachmentIndex(symbol: string, text: string) {
  const label = questionSource(symbol) ? '白酒' : ['TER.US','WEC.US'].includes(symbol) ? '算力' : null;
  return label ? text.lastIndexOf('\n\n' + label + '核对 · ' + symbol + ' · ') : -1;
}

function ReceiptLinks({symbol, text}: {symbol:string; text:string}) {
  const start = attachmentIndex(symbol, text);
  if (start <= 0) return null;
  if (!questionSource(symbol)) return <ComputeRecordLink symbol={symbol} text={text}/>;
  if (!Object.prototype.hasOwnProperty.call(quarter, symbol)) return null;
  const [id, date, pages] = quarter[symbol];
  const cited = text.slice(start + 2);
  const pdf = 'https://static.cninfo.com.cn/finalpage/' + date + '/' + id + '.PDF';
  const exact = cited.startsWith('白酒核对 · '+symbol+' · 巨潮公告 '+id+' · '+date+' 披露\n') &&
    cited.toLowerCase().endsWith('\n' + pdf.toLowerCase());
  return <div className="rd-record-links rd-actions">
    {exact && pages.map(page => <a key={page} href={pdf+'#page='+page} target="_blank"
      rel="noreferrer">一季报第 {page} 页 ↗</a>)}
    <Link to={cashQuestionPath(symbol)}>回查披露与对照 →</Link>
  </div>;
}

export function RecordText({symbol, text, heading=false}: {symbol:string; text:string; heading?:boolean}) {
  const source = questionSource(symbol) || aiReference(symbol, text)?.citation;
  const pair = text.lastIndexOf('\n\n待核摘录 · ');
  const split = source && text.endsWith('\n'+source) ? text.length-source.length :
    pair > 0 && comparisonLink(symbol,text.slice(pair)) ? pair : -1;
  const attached = attachmentIndex(symbol, text);
  if (attached > 0) return <>
    <p>{text.slice(0, attached)}</p>
    <details className="rd-receipt"><summary>查看当时保存的材料</summary>
      <small className="rd-attached">{text.slice(attached + 2)}</small>
    </details>
  </>;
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
  if (!cash && !pair && !ai) return <ReceiptLinks symbol={symbol} text={text} />;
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
