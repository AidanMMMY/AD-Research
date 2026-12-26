import type { DigestReport, ReadingSection } from '@/api/digest';
import { SOURCE_LABELS } from '@/components/NewsCard';
import { formatDateTime } from '@/utils/datetime';

const sectors: Record<string,string> = {
  'Broad Market': '宽基', Financials: '金融', 'Information Technology': '信息技术',
  'Consumer Discretionary': '可选消费', 'Consumer Staples': '必需消费', Industrials: '工业',
  'Health Care': '医疗保健', Energy: '能源', Materials: '原材料', 'Real Estate': '房地产',
  'Communication Services': '通信服务', Utilities: '公用事业',
};

export default function Reading({ report, title, section }: {
  report: DigestReport; title: string; section?: ReadingSection;
}) {
  const data = report.data_snapshot_json;
  const correction = /板块/.test(title) && data?.sector_erratum;
  const values = Object.entries(correction && correction.returns || {}).filter(([,v]) => Number.isFinite(v));
  const breadth = /行情复盘/.test(title) ? data?.breadth : undefined;
  if (!section?.news.length && !section?.codes.length && !section?.unavailable && !values.length && !breadth?.length) return null;
  const content = <>
    {correction && !!values.length && <div className="issue-table">
      <strong>板块近一月回报 · 已勘误</strong>
      <small>板块轮动数据 {correction.trade_date}</small>
      {values.map(([key,v]) => <div key={key}><span>{sectors[key] ?? key}</span><b>{(v * 100).toFixed(2)}%</b></div>)}
    </div>}
    {!!breadth?.length && <div className="issue-table">
      <strong>当期样本 · 涨 / 平 / 跌</strong>
      <small>{data?.comparison_dates?.join(' → ')}</small>
      {breadth.map(r => <div key={r.market + r.instrument_type}>
        <span>{r.market} {r.instrument_type === 'STOCK' ? '股票' : r.instrument_type}</span>
        <b>{r.up} / {r.flat} / {r.down}</b>
      </div>)}
    </div>}
    {!!section?.codes.length && <div>
      <small>文中标的 · 打开最新行情 ↗</small>
      <div className="issue-codes">{section.codes.map(c => <a key={c} target="_blank" rel="noopener noreferrer" href={'/instruments/' + encodeURIComponent(c)}>{c}</a>)}</div>
    </div>}
    {section?.news.map(n => <a className="issue-link" href={'/news/' + n.id} target="_blank" rel="noopener noreferrer" key={n.id}>
      <small>{n.cited ? '原稿引用' : '同期线索 · ' + n.topics.join('、')}</small>
      <strong>{n.title} ↗</strong>
      <small>{SOURCE_LABELS[n.source]?.label ?? n.source} {formatDateTime(n.published_at,'MM-DD HH:mm','时间未知')}</small>
    </a>)}
    {!!section?.unavailable && <small>{section.unavailable} 条引用缺少可核实的同期资料</small>}
  </>;
  return <aside aria-label={title + '延伸阅读'} className="issue-notes">
    <div className="issue-wide"><h3>延伸阅读</h3>{content}</div>
    <details><summary>本节延伸阅读</summary>{content}</details>
  </aside>;
}
