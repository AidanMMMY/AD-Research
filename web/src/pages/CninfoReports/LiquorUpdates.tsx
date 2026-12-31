import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import client from '@/api/client';
import type { ResearchCase } from '@/api/researchDesk';
import { formatDateTime } from '@/utils/datetime';
import { cashReference } from './liquorEvidence';
import './liquor-updates.css';

const labels = {
  revenue: '营业收入', receipts: '销售收现', incoming: '经营流入',
  paid: '经营付现', tax: '其中 · 支付税费', net: '经营净额',
};
type Key = keyof typeof labels;
type Origin = {announcement:string; date:string; url:string|null};
type Cell = {page:number; current:string; prior:string; delta:string};
type Quarter = Origin & {sha256:string; cells:Record<Key,Cell>};
type Lead = Origin & {
  registered:string; title:string; revision:boolean; repeated:boolean; later:boolean; late_entry:boolean; extracted:boolean;
};
type Company = {symbol:string; name:string; baseline:Quarter|null; limited:boolean; records:Lead[]};
type Snapshot = {cutoff:string; checked_at:string; companies:Company[]};
type Props = {item?:ResearchCase; onReview?:(excerpt:string)=>void};

function delta(n:string) {
  const amount = Number(n);
  return (amount>0?'+':'')+(amount/1e8).toFixed(2);
}

function citation(symbol:string, source:Origin) {
  return '白酒核对 · '+symbol+' · 巨潮公告 '+source.announcement+' · '+source.date+' 披露';
}

function Attach({item,onReview,source,note}:{source:Origin; note:string} & Props) {
  if (!item || !onReview || !source.url) return null;
  const id = citation(item.symbol,source);
  if (item.reviews.some(r=>r.evidence.split('\n').includes(id))) {
    return <small>该版本已附在核对记录中</small>;
  }
  return <button type="button" title={id} onClick={()=>onReview([id,note,source.url].join('\n'))}>
    带入核对草稿</button>;
}

function Baseline({row,quarter,...props}:{row:Company;quarter:Quarter} & Props) {
  const {cells, date, announcement, sha256, url} = quarter;
  const {revenue, receipts, paid, net} = cells;
  const keys = Object.keys(labels) as Key[];
  const comment = Number(receipts.delta)>0
    ? '反例 · 营收下降，收现却增加，不能假定二者同步。'
    : '收现走弱 · 营收也下降，仍需排除销售规模缩小的影响。';
  const note = [
    '已有材料，早于研究截面。2026 一季度与 2025 一季度同比，合并、未经审计、人民币元。',
    ...keys.map(key=>labels[key]+'增减 '+cells[key].delta+'（PDF 第 '+cells[key].page+' 页）'),
    '回款速度仍待核实。原件 SHA-256 '+sha256,
  ].join('\n');
  return <div className="lq-comparison">
    <strong>{row.name} · {Number(net.current)>0 ? '经营净额为正' : '经营净额仍为负'}</strong>
    <p>{comment}{Number(paid.delta)<0 && '付现减少，与支出增加的解释相反。'}</p>
    <dl>{([['营业收入', revenue],['销售收现',receipts],['经营付现',paid],['经营净额',net]] as const)
      .map(([label,cell])=><div key={label}><dt>{label}</dt><dd>{delta(cell.delta)}</dd></div>)}</dl>
    <details>
      <summary>原值与页码 · {date} 披露</summary>
      <small>巨潮 {announcement} · 2026 / 2025 一季度 · 合并、未经审计 · 元</small>
      {keys.map(k=><p key={k}>{labels[k]} · <a href={url+'#page='+cells[k].page}
        target="_blank" rel="noreferrer">PDF 第 {cells[k].page} 页 ↗</a>
        <br/>{cells[k].current} / {cells[k].prior}</p>)}
      <small>原件 SHA-256 {sha256}</small>
    </details>
    <Attach source={quarter} note={note} {...props}/>
  </div>;
}

function leadNote(record:Lead, item?:ResearchCase) {
  if (record.revision) return '修订线索，先核对原版本';
  if (record.repeated) return '同一期有多个版本，不能重复采信';
  if (record.late_entry) return '旧披露，截面后补录';
  if (item && record.date <= item.created_on) return '未晚于个人判断日';
  return record.later ? '后续披露，待核实' : '原截面当日或以前披露';
}

function Leads({row,...props}:{row:Company} & Props) {
  return <div className="lq-leads">
    {row.limited && <p role="alert">{row.name} · 目录超限或主体待核，无法确认是否齐全。</p>}
    {row.records.map(record=>{
      const note = leadNote(record, props.item);
      const scope = record.extracted ? '标有提取记录，原页待核' : '仅目录，缺可核正文';
      return <div key={record.announcement}>
        <small>{record.date} 披露 · {record.registered} 入库 · {note}</small>
        <div>{record.url ? <a href={record.url} target="_blank" rel="noreferrer">{record.title} ↗</a> : record.title}</div>
        <small>巨潮 {record.announcement} · {scope}</small>
        {!row.limited && !record.repeated && <Attach {...props} source={record} note={record.title+' · '+note+'。'+scope+'，尚不能判断收现与回款变化。'}/>}
      </div>;
    })}
  </div>;
}

function UpdateBody({snapshot,...props}:{snapshot:Snapshot} & Props) {
  const {item} = props;
  const rows = snapshot.companies.filter(row=>!item || row.symbol===item.symbol);
  if (!rows.length) return <p role="alert">未匹配原判断对应的公司，暂不展示候选。</p>;
  const since = item && item.created_on > snapshot.cutoff.slice(0,10) ? item.created_on : snapshot.cutoff.slice(0,10);
  const changed = rows.some(row=>row.records.some(record=>record.date>since));
  const limited = rows.some(row=>row.limited);
  return <>
    <p className="lq-status"><strong>{limited ? '目录覆盖待核' :
      changed ? '有后续披露待核对' : since+' 后，库内暂无更新的定期报告'}</strong>
      <small>北京时间 {formatDateTime(snapshot.checked_at)} 核对 · 巨潮目录 · 同日不计后验</small>
    </p>
    {changed && <p>新版本只列为候选，修订或补录不会自动改变原判断。</p>}
    <div className="lq-grid">
      {rows.map(row=><div key={row.symbol}>
        {(changed || item) && <Leads row={row} {...props}/>}
        {!row.baseline ? <p>{row.name} · 一季报原件、版本或时点待核，暂不列值。</p> :
          <Baseline row={row} quarter={row.baseline} {...props}/>}
        {!changed && !item && <Leads row={row}/>}
      </div>)}
    </div>
  </>;
}

function ReadUpdates(props: Props) {
  // Deliberately shared public evidence only. Filter the user's own reviews locally.
  const query = useQuery({
    queryKey:['cninfo-reports','liquor-updates'],
    queryFn: async ({signal}) => (await client.get<Snapshot>('/cninfo-reports/peers/liquor-updates',{signal})).data,
    staleTime: 300_000, refetchInterval: 1_800_000, retry:false,
  });
  if (query.isError) return <p role="alert">披露核对暂不可用。
    <button type="button" onClick={()=>void query.refetch()}>重试</button></p>;
  if (!query.data) return <p role="status">正在核对披露时间和版本…</p>;
  return <UpdateBody snapshot={query.data} {...props}/>;
}

export default function LiquorUpdates({item,onReview}:Props) {
  const [expanded,setExpanded] = useState(!!item);
  if (item && (item.archived || item.target || !cashReference(item.symbol,item.thesis))) return null;
  return <div className="liquor-updates">
    <button type="button" className="lq-trigger" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
      回看一季报与新增披露 <span aria-hidden="true">{expanded?'−':'＋'}</span>
    </button>
    {expanded && <>
      <p>一季报与各自年报同日披露，属于原有证据。以下增减为 2026 年一季度对比上年同期的合并数，单位为人民币亿元。净额改善不能证明回款加快。</p>
      <ReadUpdates item={item} onReview={onReview}/>
      {item && <small>候选仅供核对。需要你写下判断并确认保存，才会追加到这条私人记录。</small>}
    </>}
  </div>;
}
