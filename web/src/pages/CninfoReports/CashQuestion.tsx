import { useEffect, useRef } from 'react';
import { Link, useLocation } from 'react-router-dom';
import LiquorUpdates from './LiquorUpdates';
import type { Issuer } from './PeerComparison';
import { evidence, flows, type Pair } from './liquorEvidence';

const yi = (n:number) => (n/1e10).toFixed(2);
const change = ([a,b]:Pair) => (a>b?'+':'')+yi(a-b);
function verified(c:Issuer){
  const f=flows[c.announcement??''];
  const net=c.cells?.operating;
  if(!evidence(c)||!f||!net||net.table!=='合并现金流量表'||net.page!==f.pages[1]||
    net.header!==f.pages[0]||!(Number(c.cells?.profit?.current)>0)) return;
  const cash=[net.current,net.prior].map(v=>Math.round(Number(v)*100));
  if(cash.some((n,i)=>n!==f.incoming[i]-f.paid[i])) return;
  return {c,f,net:cash[0]};
}

export default function CashQuestion({companies,asOf}:{companies:Issuer[];asOf:string}){
  const {hash} = useLocation();
  const question = useRef<HTMLElement>(null);
  useEffect(() => {
    if (hash !== '#cash-question') return;
    const frame = requestAnimationFrame(() => {
      question.current?.focus({preventScroll:true});
      question.current?.scrollIntoView?.({block:'start'});
    });
    return () => cancelAnimationFrame(frame);
  }, [hash]);
  const rows=companies.map(verified).filter(row=>row!==undefined);
  const complete=asOf==='2026-12-26T21:29:00+08:00' && rows.length===3 &&
    companies.length===3 && new Set(rows.map(r=>r.c.symbol)).size===3;
  return <section ref={question} id="cash-question" tabIndex={-1} className="peer-question" aria-label="现金流研究问题">
    <small>研究问题 01 · 白酒年报试点 · 资料截至 {asOf.slice(0,10)}</small>
    {!complete?<p>三家年报原件、时点或现金流勾稽未全部核实，暂不比较。</p>:<>
      <h3>三家都盈利，为什么只有今世缘经营现金流为正？</h3>
      <p>初步判断 · 水井坊与口子窖的经营付现都在减少，但流入降得更多。今世缘付现增加，流入仍能覆盖支出。销售收现减少也可能来自销售规模收缩，回款速度仍待核实。</p>
      <p><Link to="/news/9481817?check=1" state={{fromList:'/cninfo-reports'}}>2026-12-23 · 核对虎嗅开瓶率报道 →</Link>{' '}
        仅作后续渠道线索，提及水井坊与口子窖。转载不增加独立证据，不能倒推 2025 年回款。</p>
      <div className="cash-grid">{rows.map(({c,f,net})=>{
        const [first,last]=f.pages;
        const link=(page:number)=>c.url?<a href={c.url+'#page='+page} target="_blank" rel="noreferrer">第 {page} 页 ↗</a>:<span>第 {page} 页</span>;
        return <article key={c.symbol}>
          <header><strong>{c.name}</strong><span>2025 经营净流量 {yi(net)} 亿</span></header>
          <small>合并 · 人民币亿元 · 同比增减额</small>
          <dl>{([['经营流入',f.incoming],['其中 · 销售收现',f.sales],['经营付现',f.paid],['其中 · 支付税费',f.tax]] as const)
            .map(([name,pair])=><div key={name}><dt>{name}</dt><dd>{change(pair)}</dd></div>)}</dl>
          <details>
            <summary>核对原表 · 2025 / 2024</summary>
            <small>巨潮 · 披露于 {c.date} · 合并现金流量表（元）</small>
            {([['销售商品、提供劳务收到的现金',f.sales,first],['经营活动现金流入小计',f.incoming,last],
              ['经营活动现金流出小计',f.paid,last],['支付的各项税费',f.tax,last]] as const)
              .map(([label,pair,page])=><p key={label}>{label} · {link(page)}<br/>{pair.map(n=>(n/100).toFixed(2)).join(' / ')}</p>)}
          </details>
          <div className="peer-links">
            <Link to={'/filing-changes?type=annual&symbol='+c.symbol+'&current='+c.report_id}>对照两期年报</Link>
            <Link to={'/research-desk?symbol='+c.symbol+'&question=liquor-2025'}>起草{c.name}跟踪判断 →</Link>
          </div>
        </article>;
      })}</div>
      <details className="cash-check">
        <summary>什么会改变判断？查看反证与后续线索</summary>
        <p>付现增加 · 水井坊和口子窖的全年总额与这一解释相反。今世缘的经营付现增加，但其中支付税费减少，需分项核对。</p>
        <p>回款放慢 · 未知。下期按同一合并范围同比核对销售收现、营收、应收与合同负债。若收入稳定、收现下降且应收上升，支持这一假设。若收现恢复、应收未增而经营付现增加，优先核查采购与税费节奏。</p>
        <p>在研究跟踪中确认保存后，按披露日追加证据与页码，保留原判断。资料不足时选择「证据不足」。</p>
      </details>
      <LiquorUpdates/>
    </>}
  </section>;
}
