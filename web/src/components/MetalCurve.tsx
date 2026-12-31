import { useMarketQuery } from '@/hooks/useMarketQuery';
import { useQuery } from '@tanstack/react-query';
import client from '@/api/client';
import CommodityInquiry from './CommodityInquiry';
import './MetalCurve.css';

type Num = number | null;
type Curve = {
  code: string; previous?: string | null; trade_date: string; matched: string[]; mapped: string | null;
  sources: Record<string, { observed: string; versions: number }>;
  months: Array<{ ts_code: string; close: Num; settle: Num; vol: Num; oi: Num; amount: Num }>;
  warrants: null | { count: number; tonnes: number; change: Num;
    rows: Array<{ warehouse: string; vol: number; vol_chg: Num }> };
};
const show = (v: Num) => v == null ? '—' : v.toLocaleString('zh-CN', {maximumFractionDigits: 4});
const codeLabel = (v: string) => v.replace(/\.SHF$/, '');
const docs = {fut_daily: '138', fut_mapping: '189', fut_wsr: '140'};
function Evidence({code, date}: {code: string; date: string}) {
  const {update} = useMarketQuery();
  const request = useQuery({
    queryKey: ['shfe-evidence',code,date],
    queryFn: async ({signal}) => {
      const {data} = await client.get<Curve>(`/futures/evidence/${code}`, {params:{trade_date: date},signal});
      if(data.code !== code || data.trade_date !== date) throw new Error('date');
      return data;
    },
    staleTime: 300_000, retry: false,
  });
  const v = request.data;
  const w = v?.warrants;
  const pair = v?.months?.filter(m => m.settle != null).slice(0,2) ?? [];
  const spread = pair.length===2 ? Number(pair[0].settle)-Number(pair[1].settle) : null;
  return <section className="metal-curve" aria-label="期现核对">
    <header><h2>月合约与仓单</h2><span>上期所 · {date} · 按交易日回看</span></header>
    {request.isError ? <p role="alert">当日资料未能读取。<button type="button" onClick={() => void request.refetch()}>重新读取</button></p>
      : !v ? <p role="status">正在读取当日原始合约…</p>
      : !Object.keys(v.sources).length ? <p>当日未收录月合约、主力映射或仓单。可从下方交易日表选择其他日期。
        {v.previous && <button type="button" onClick={() => update({date:v.previous, from:null,to:null,span:'ALL',rows:null,metalAsOf:null})}>
          查看上次收录的月合约 · {v.previous}</button>}</p>
      : <>
        <div className="metal-strip">
          <div><span>两份最近可得结算价之差 · 元/吨</span>
            <strong>{spread == null ? '—' : (spread>0 ? '+' : '')+show(spread)}</strong>
            {spread!=null && <small>{codeLabel(pair[0].ts_code)} − {codeLabel(pair[1].ts_code)} · 非持仓收益</small>}</div>
          <div><span>仓单明细合计 · 吨</span><strong>{show(w?.tonnes??null)}</strong>
            {w && <small>{w.count} 个仓库 · 较前日 {w.change!=null && w.change>0 ? '+' : ''}{show(w.change)} 吨</small>}</div>
          <div><span>Tushare 主力映射</span><strong>{v.mapped ? codeLabel(v.mapped) : '—'}</strong>
            <small>与站内主连收盘、结算、量、仓四项一致的月合约：{v.matched.map(codeLabel).join('、')||'未确认'}</small></div>
        </div>
        {v.mapped && v.matched.length>0 && !v.matched.includes(v.mapped) &&
          <p className="metal-difference">两种口径指向不同月份。下表按实际月份对照，站内主连保持原样。</p>}
        <div className="metal-tables">
          {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- overflow table needs a keyboard scroll target on Safari */}
          {v.months.length>0 && <div className="metal-window" role="region" tabIndex={0} aria-label="同日月合约期限结构">
            <table><caption>交割月由近到远 · 价格为元/吨</caption><thead><tr>
              {['合约','结算','收盘','成交量（手）','持仓（手）','成交额（万元）'].map(k=><th scope="col" key={k}>{k}</th>)}
            </tr></thead><tbody>{v.months.map(m=><tr key={m.ts_code}>
              <th scope="row">{codeLabel(m.ts_code)}</th>
              <td>{show(m.settle)}</td><td>{show(m.close)}</td><td>{show(m.vol)}</td><td>{show(m.oi)}</td><td>{show(m.amount)}</td>
            </tr>)}</tbody></table>
          </div>}
          {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- overflow table needs a keyboard scroll target on Safari */}
          {w && <div className="metal-window" role="region" tabIndex={0} aria-label="当日仓单">
            <table><caption>仓单明细 · 不代表社会库存</caption><thead><tr><th scope="col">仓库</th><th scope="col">吨</th><th scope="col">增减</th></tr></thead>
              <tbody>{w.rows.map(row=><tr key={row.warehouse}><th scope="row">{row.warehouse}</th><td>{show(row.vol)}</td><td>{show(row.vol_chg)}</td></tr>)}</tbody></table>
          </div>}
        </div>
        <p>按当前已收录版本展示，四项一致仅供核查。取数时间为北京时间，非当时的公开发布时间。</p>
        <div className="metal-sources">{Object.entries(v.sources).map(([name,o])=>
          <a key={name} href={'https://tushare.pro/document/2?doc_id='+docs[name as keyof typeof docs]} target="_blank" rel="noreferrer">
            {name} · {new Date(o.observed).toLocaleString('zh-CN',{timeZone:'Asia/Shanghai'})} · {o.versions} 版
          </a>)}</div>
      </>}
    <p>现货基差暂不可比。缺少同日、同规格、同地区及税费口径可核实的现货价。</p>
  </section>;
}
export default function MetalCurve(props: {code: string; date: string}) {
  return ['AL0','CU0'].includes(props.code) ? <><Evidence {...props}/><CommodityInquiry {...props}/></> : null;
}
