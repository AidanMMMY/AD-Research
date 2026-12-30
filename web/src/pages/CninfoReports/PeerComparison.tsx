import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import client from '@/api/client';
import CashQuestion from './CashQuestion';
import PeerBusiness from './PeerBusiness';
import './peers.css';

const labels = {sales:'营业收入',profit:'归母净利润',operating:'经营现金净流量',stock:'期末存货',investment:'购建长期资产付现',margin:'经营现金流 / 营收'};
type Field = keyof typeof labels;
type Amount = Exclude<Field,'margin'>;
type Fact = {current:string;prior:string;growth:string|null;table:string;label:string;header:number;page:number};
export type Issuer = {unit_multiplier?:number; hk?:string[]; identity_page?:number;
  operations?:{announcement:string;label:string;volume:number;total:number;scope:string;annual:number}; name:string;symbol:string;issue?:string;cells?:Record<Amount,Fact>;date?:string;url?:string;
  source?:string;report_id?:number;announcement?:string;sha256?:string;title?:string;margin?:string|null};
type Snapshot = {as_of:string;companies:Issuer[]};
const fields = Object.keys(labels) as Field[];
const money = (amount:string) => Number(amount).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
const pct = (v?:string|null) => v==null?'—':(Number(v)>0?'+':'')+v+'%';

export default function PeerComparison({openReport}:{openReport:(id:number)=>void}) {
  const [params,setParams]=useSearchParams();
  const auto=params.get('peers')==='auto-2025';
  const expanded=auto || params.get('peers')==='liquor-2025';
  const fieldParam=params.get('metric') as Field;
  const selected=fields.includes(fieldParam)?{company:params.get('issuer'),field:fieldParam}:undefined;
  function select(company:string, field?:Field){
    const next=new URLSearchParams(params);
    next.set('issuer',company);
    if(field) next.set('metric',field); else next.delete('metric');
    setParams(next,{replace:true,preventScrollReset:true});
  }
  const query=useQuery({
    queryKey:['cninfo-reports','peers',auto?'auto-2025':'liquor-2025'],
    queryFn:async()=> (await client.get<Snapshot>('/cninfo-reports/peers'+(auto?'?cohort=auto':''))).data,
    enabled:expanded,staleTime:300000,retry:false,
  });
  const data=query.data;
  const active=data?.companies.find(c=>c.symbol===selected?.company);
  function toggle(){
    const next=new URLSearchParams(params);
    if(expanded) next.delete('peers'); else next.set('peers','liquor-2025');
    setParams(next,{replace:true,preventScrollReset:true});
  }
  return <section className="peer-sheet" aria-label="同业对照">
    <button type="button" className="peer-trigger" onClick={toggle} aria-expanded={expanded} aria-controls="peer-content">
      <strong>同业对照</strong><span>{auto?'汽车 · 2025 年报 · 2 家样本':'白酒 · 2025 年报 · 3 家样本'}</span><b>{expanded?'收起 −':'展开 ＋'}</b>
    </button>
    <div id="peer-content" hidden={!expanded}>
      <nav className="peer-links" aria-label="切换同业样本">
        {['liquor-2025','auto-2025'].map((key,i)=><button type="button" key={key} aria-pressed={i===Number(auto)} onClick={()=>{
          const next=new URLSearchParams(params); next.set('peers',key); next.delete('issuer'); next.delete('metric'); setParams(next);
        }}>{i?'汽车与海外销售':'白酒与主营业务'}</button>)}
      </nav>
      {query.isLoading ? <p role="status">正在核对原件与披露版本…</p> : query.isError ?
        <p role="alert">未能读取同业数据。<button type="button" onClick={()=>void query.refetch()}>重试</button></p> :
        !data?.companies.length ? <p>暂无可核对样本</p> : <>
        <p>截至 {data.as_of.slice(0,10)} {data.as_of.slice(11,16)} 北京时间 · 固定样本，独立于下方筛选。</p>
        <table>
          <caption>合并口径 · 人民币亿元 · 点数字查原表</caption>
          <thead><tr><th scope="col">指标</th>{data.companies.map(c=><th scope="col" key={c.symbol}>
            <Link to={'/instruments/'+c.symbol}>{c.name}</Link><small>{c.symbol}</small>
          </th>)}</tr></thead>
          <tbody>{fields.map(field=><tr key={field}>
            <th scope="row">{labels[field]}</th>
            {data.companies.map(c=>{
              const fact=field==='margin'?undefined:c.cells?.[field];
              const value=fact?(Number(fact.current)/1e8).toFixed(2):field==='margin'&&c.margin!=null?pct(c.margin):null;
              const pressed=selected?.field===field && selected.company===c.symbol;
              return <td key={c.symbol}>{value==null?'—':<button type="button"
                aria-label={c.name+' '+labels[field]+' '+value+(fact?' 亿元，同比 '+pct(fact.growth):'')+' 查看证据'}
                aria-pressed={pressed} aria-controls="peer-proof"
                onClick={()=>select(c.symbol,pressed?undefined:field)}>
                {value}{fact&&<small>{pct(fact.growth)}</small>}
              </button>}</td>;
            })}
          </tr>)}</tbody>
        </table>
        {data.companies.filter(c=>c.issue).map(c=><p key={c.symbol}>{c.name} · {c.issue}，暂不列值。</p>)}
        <div id="peer-proof" aria-live="polite">
          {!active?.cells && <div className="peer-guide"><strong>从利润看到现金</strong>
            <p>先选一家公司的经营现金净流量，核对当年现金流入与流出的净额。再比较期末存货和购建长期资产付现，区分期末余额与全年流量。</p>
            <p>选择最下行可同时核对分子、分母与计算过程。现金流与利润的差异需要结合附注判断。</p>
          </div>}
          {selected && active?.cells && <div className="peer-detail">
            <strong>{active.name} · {labels[selected.field]} · {active.date} 披露</strong>
            {selected.field==='margin' && <p>经营现金净流量 ÷ 营业收入 × 100% = {pct(active.margin)}。分母非正时不计算。</p>}
            {((selected.field==='margin'?['operating','sales']:[selected.field]) as Amount[]).map(key=>{
              const fact=active.cells?.[key];
              return fact && <div className="peer-line" key={key}>
                <span>{fact.table} · 表头第 {fact.header} 页 · {fact.label} · 第 {fact.page} 页</span>
                <strong>2025{key==='stock'?' 年末':' 年'} · {money(fact.current)} 元</strong>
                <span>2024{key==='stock'?' 年末':' 年'} · {money(fact.prior)} 元 · 同比 {pct(fact.growth)}</span>
                {active.url && <a href={active.url+'#page='+fact.page} target="_blank" rel="noreferrer">来源 PDF · 第 {fact.page} 页 ↗</a>}
              </div>;
            })}
            {auto && <p>{active.unit_multiplier===1000?'原表单位为千元（见第 123 页），已乘 1,000 折算为元。':'原表单位为元。'} 比较列沿用本期报告列报口径，可能含重述。页码按 PDF 物理顺序。</p>}
            <p>{active.title} · 巨潮公告 {active.announcement} · 原件 SHA-256 前 12 位 {active.sha256?.slice(0,12)}</p>
            <div className="peer-links">
              {active.report_id && <button type="button" onClick={()=>active.report_id && openReport(active.report_id)}>查看站内报告</button>}
              <Link to={'/filing-changes?type=annual&symbol='+active.symbol+'&current='+active.report_id}>变化对比</Link>
              <Link to={'/research-desk?track=1&symbol='+active.symbol+'&report='+active.report_id}>跟踪判断</Link>
            </div>
          </div>}
        </div>
        <p>金额下方为同比，按本版 2024 年比较列原值计算。基期非正或缺失显示「—」。营业收入不含另列的利息收入。样本不能代表行业整体。</p>
        {auto ? <>
          <h3>同一家公司，两种市场口径</h3>
          <p>下列 2025 年 12 月产销快报于 2026 年 1 月 5 日披露，未经审计。出口量与海外销售口径不同，不能直接排名，也无法推出马来西亚当地销量。</p>
          {data.companies.map(c=>c.operations && c.url && <div className="peer-line" key={c.symbol}>
            <strong>{c.name} · {c.symbol}</strong>
            <a href={c.url+'#page='+c.identity_page} target="_blank" rel="noreferrer">年报第 {c.identity_page} 页 · 香港柜台 {c.hk?.join(' / ')} ↗</a>
            <span>12 月{c.operations.scope}销售 {c.operations.total.toLocaleString()} 辆 · {c.operations.label} {c.operations.volume.toLocaleString()} 辆</span>
            <span>全年{c.operations.scope}销量 {c.operations.annual.toLocaleString()} 辆 · 快报原值，后续修订待对照</span>
            <a href={'https://static.cninfo.com.cn/finalpage/2026-01-05/'+c.operations.announcement+'#page=1'} target="_blank" rel="noreferrer">核查产销快报第 1 页 ↗</a>
            <Link to={'/news?q='+encodeURIComponent(c.name)}>查阅相关资讯 →</Link>
          </div>)}
          <Link to="/digest?view=radar">跟踪海外经营线索 →</Link>
        </> : <>
          <CashQuestion companies={data.companies} asOf={data.as_of} />
          <PeerBusiness companies={data.companies} issuer={params.get('issuer')}
          choose={symbol=>select(symbol,selected?.field)} openReport={openReport} /></>}
      </>}
    </div>
  </section>;
}
