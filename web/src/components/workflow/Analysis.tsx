import type { CorrelationResult } from '@/api/analysis';
import { analysisHref } from '@/utils/analysisJourney';
import { Link, useSearchParams } from 'react-router-dom';
import { useState } from 'react';
import type { BacktestListItem } from '@/types/backtest';
import './workflow.css';

type Series = {name:string; values:(number|null)[]};
export function commonEndpoint(dates:string[], series:Series[]) {
  for(let i=dates.length-1;i>=0;i--) {
    if(series.length && series.every(line=>Number.isFinite(line.values[i]))) return i;
  }
  return -1;
}
function amount(value:unknown,unit='') {
  return typeof value==='number' && Number.isFinite(value) ? value.toFixed(2)+unit : '—';
}
export function ReturnSummary({dates,series,daily}:{dates:string[];series:Series[];daily:boolean}) {
  const last=commonEndpoint(dates,series);
  if(last<0) return <p className="rf-note">没有全部入图标的均有收益数据的同一天，无法对齐期末值。</p>;
  return <details open>
    <summary>共同截止 {dates[last]} · {daily ? '当日涨跌' : '自 '+dates[0]+' 起的累计涨跌'}</summary>
    <table className="rf-table"><thead><tr><th>标的</th><th>有效点</th><th>涨跌</th></tr></thead>
      <tbody>{series.map(line=><tr key={line.name}>
        <td>{line.name}</td><td>{line.values.slice(0,last+1).filter(Number.isFinite).length}</td>
        <td>{amount(line.values[last],'%')}</td></tr>)}</tbody>
    </table>
    <p className="rf-note">仅含入图标的 · 原币未复权收盘价。分红、拆并股和汇率可能影响解读。图中各自最新报价可晚于共同截止日。</p>
  </details>;
}

export function correlationPairs(codes:string[], matrix:(number|null)[][]) {
  return codes.flatMap((left,i)=>codes.slice(i+1).flatMap((right,offset)=>{
    const value=matrix[i]?.[i+offset+1];
    return typeof value==='number' && Number.isFinite(value) && Math.abs(value)<=1
      ? [{left,right,value}] : [];
  })).sort((a,b)=>Math.abs(b.value)-Math.abs(a.value));
}

export function PairSummary({codes,matrix,observations,interval_bounds:bounds}:CorrelationResult) {
  const [params] = useSearchParams();
  const pairs = correlationPairs(codes,matrix);
  const [all,expand] = useState(false);
  const missing = codes.flatMap((left,i)=>codes.slice(i+1).flatMap((right,offset)=>{
    const j = i + offset + 1;
    if (Number.isFinite(matrix[i]?.[j])) return [];
    const n = observations?.[i]?.[j];
    return [left+' / '+right+' · '+(n == null ? '配对数未知' : n < 3
      ? '仅 '+n+' 段，至少需 3 段' : n+' 段，波动过小或系数不可用')];
  }));
  return <section>
    <div className="rf-strip"><strong>按相关系数绝对值排序</strong>
      <span>有效 {pairs.length} / {codes.length*(codes.length-1)/2} 对</span>
      {pairs.length>4 && <button type="button" className="ant-btn" aria-expanded={all}
        onClick={()=>expand(!all)}>{all?'收起':'查看全部'}</button>}
    </div>
    <p className="rf-note">仅配对起止日都相同的收益段。收盘价乘复权因子，缺因子按 1。首末日期之间可能有缺口，短样本易出现极端值。</p>
    {missing.length > 0 && <details className="rf-note">
      <summary>未能计算 {missing.length} 对 · 查看原因</summary>
      {missing.map(reason=><div key={reason}>{reason}</div>)}
    </details>}
    {pairs.length > 0 && <table className="rf-table"><thead><tr><th>标的组合 / 配对首末日</th><th>共同区间数</th><th>相关系数</th><th>复核</th></tr></thead>
      <tbody>{pairs.slice(0,all?pairs.length:4).map(({left,right,value})=>{
        const i = codes.indexOf(left), j = codes.indexOf(right);
        return <tr key={left+','+right}><td>{left} / {right}
          <div className="rf-note">{bounds?.[i]?.[j]?.join(' 至 ') ?? '日期未知'}</div></td>
          <td>{observations?.[i]?.[j] ?? '—'}</td><td>{value.toFixed(3)}</td>
          <td><Link to={analysisHref('/comparison',[left,right],params.get('via'))}>对比收益</Link></td></tr>;
      })}</tbody>
    </table>}
  </section>;
}

export function BacktestReview({rows}:{rows:BacktestListItem[]}) {
  const [ids,setIds]=useState<number[]>([]);
  const chosen=rows.filter(row=>ids.includes(row.id));
  const same=chosen.length>1 && chosen.every(r=>r.start_date && r.end_date && r.etf_code &&
    r.start_date===chosen[0].start_date && r.end_date===chosen[0].end_date && r.etf_code===chosen[0].etf_code);
  if(rows.length<2)return null;
  return <details className="rf-review">
    <summary>并排复核回测 · 已选 {chosen.length} / 3</summary>
    <div className="rf-options">
      {rows.map(row=><label key={row.id}><input type="checkbox" checked={ids.includes(row.id)}
        disabled={chosen.length>=3 && !ids.includes(row.id)}
        onChange={e=>setIds([...chosen.filter(r=>r.id!==row.id).map(r=>r.id),...(e.target.checked?[row.id]:[])])}/>
        #{row.id} · {row.etf_code || '未注明'} · {row.start_date} 至 {row.end_date}</label>)}
    </div>
    {chosen.length>1 && <>
      <p className="rf-note" role="status">{same?'同标的、同区间。请继续核对成本与参数设置。':'标的或区间不同或缺失，仅并列展示，不宜直接排名。'}</p>
      <table className="rf-table"><thead><tr><th>回测</th><th>总收益</th><th>最大回撤</th><th>夏普</th><th>交易</th></tr></thead>
        <tbody>{chosen.map(r=><tr key={r.id}><td><Link to={'/backtests/'+r.id}>#{r.id}</Link></td>
          <td>{amount(r.metrics?.total_return,'%')}</td><td>{amount(r.metrics?.max_drawdown,'%')}</td>
          <td>{amount(r.metrics?.sharpe_ratio)}</td><td>{r.trade_count ?? '—'}</td></tr>)}</tbody>
      </table>
    </>}
  </details>;
}
