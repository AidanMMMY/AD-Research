import { useEffect, useRef } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useMarketQuery } from '@/hooks/useMarketQuery';
import { inquiryFor, original, sample, type MetalInquiry } from './commodityEvidence';
import './CommodityInquiry.css';

export default function CommodityInquiry({ code, date }: { code: string; date?: string }) {
  const inquiry = inquiryFor(code);
  if (!inquiry) return null;
  return <Inquiry inquiry={inquiry} date={date} />;
}

function Inquiry({ inquiry, date }: { inquiry: MetalInquiry; date?: string }) {
  const { params, update } = useMarketQuery();
  const { hash } = useLocation();
  const section = useRef<HTMLElement>(null);
  useEffect(() => {
    if (hash !== '#commodity-inquiry') return;
    const frame = requestAnimationFrame(() => {
      section.current?.focus({ preventScroll: true });
      section.current?.scrollIntoView?.({ block: 'start' });
    });
    return () => cancelAnimationFrame(frame);
  }, [hash]);
  const validDate = date && /^\d{4}-\d{2}-\d{2}$/.test(date) && Number.isFinite(Date.parse(date)) &&
    new Date(date).toISOString().startsWith(date);
  const available = inquiry.filings.filter(f => date === undefined || (validDate && f.asOf <= date));
  const requested = params.get('metalAsOf');
  const asOf = requested === null ? available[available.length - 1] : available.find(f => f.asOf === requested);
  const replay = asOf && sample(inquiry, asOf.asOf);
  return <section id="commodity-inquiry" className="metal-inquiry" aria-label="产业链研究"
    ref={section} tabIndex={-1}>
    <header>
      <span>产业链研究 · {inquiry.issuer} {inquiry.symbol}</span>
      <div role="group" aria-label="按披露时点回看">
        {available.map(f => <button key={f.id} type="button" aria-pressed={f === asOf}
          onClick={() => update({ metalAsOf: f.asOf })}>截至 {f.asOf}</button>)}
      </div>
    </header>
    <h2>{inquiry.question}</h2>
    {!replay || !asOf ? <p role="status">{available.length
      ? '所选时点与当前行情日期或品种不符，请重新选择上方日期。'
      : '截至所选日期暂无可回放的已核实样本，无法据行情判断公司经营变化。'}</p> : <>
      <small>固定样本 · 仅列截止日前已披露的外部原件，按 PDF 文件页码定位。同一公司的多期披露只算一个来源。</small>
      <div className="metal-evidence">
        {replay.filings.map(f => <article key={f.id}>
          <h3>{f.period} <small>{f.published} 披露</small></h3>
          {f.evidence.map(e => <p key={e.page}>
            <strong>{e.topic}</strong> {e.fact}{' '}
            <a href={original(f, e.page)} target="_blank" rel="noreferrer"
              aria-label={f.period + ' · ' + e.topic + ' · PDF 第 ' + e.page + ' 页（新窗口）'}>第 {e.page} 页 ↗</a>
          </p>)}
        </article>)}
      </div>
      <p role="status"><strong>截至 {replay.day}</strong> {asOf.limit}</p>
      <p><strong>下一步核对</strong> {inquiry.contrary}</p>
      <footer>
        <Link to={replay.draft}>起草{inquiry.issuer}跟踪判断 →</Link>
        <small>确认后才保存。期货价格和仓单变化不能单独证明订单增长或成本下降。</small>
      </footer>
    </>}
  </section>;
}
