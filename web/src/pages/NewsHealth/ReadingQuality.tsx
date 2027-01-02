import { useState } from 'react';
import { Link } from 'react-router-dom';
import { evidenceReason } from '@/utils/newsEvidence';
import type { NewsHealthResponse, ReadingCounts } from '@/types/news';

type Review = NonNullable<NewsHealthResponse['reading_review']>;
function bodies({ articles, seen, briefs }: ReadingCounts) {
  const base = seen - briefs;
  return base ? `${articles}/${base}（${Math.round(100 * articles / base)}%）` : '无长文样本';
}

function translations({ translated, foreign }: ReadingCounts) {
  return foreign ? `${translated}/${foreign}` : '无外文样本';
}

export default function ReadingQuality({ review }: { review: Review }) {
  const [filter, setFilter] = useState('');
  const quality = review.quality;
  const latest = quality?.trend[0];
  if (!quality || !latest) return null;
  const sources = quality.sources.filter(row => row.source.toLowerCase().includes(filter.trim().toLowerCase()));
  return <section className="health-reading" aria-label="近期入库质量">
    <h3>近期入库 · 去重后 {latest.seen} 条</h3>
    <div className="health-reading-summary">
      <div>可作研究正文<strong>{bodies(latest)}</strong></div>
      <div>完整快讯与单句快讯<strong>{latest.briefs} 条</strong></div>
      <div>仅作线索<strong>{latest.leads} 条</strong></div>
      <div>外文正文有当前译文<strong>{translations(latest)}</strong></div>
    </div>
    <p>按最新 200 条入库记录抽样，剔除重复稿。正文占比扣除快讯，译文只统计注明外语的已验收正文。新稿可能仍在处理，各次抽样可能重叠。</p>
    <details>
      <summary>最近 {quality.trend.length} 次抽查与 {quality.sources.length} 个来源</summary>
      <ol>
        {quality.trend.map(row => <li key={row.at}>
          <time dateTime={row.at}>{row.at.slice(5,16).replace('T',' ')} 北京时间</time>
          <span>正文 {bodies(row)}</span><span>快讯 {row.briefs} · 线索 {row.leads}</span>
          <span>译文 {translations(row)}</span>
        </li>)}
      </ol>
      <label>本次来源 <input type="search" placeholder="输入来源标识" value={filter}
        onChange={e => setFilter(e.target.value)} /></label>
      {!sources.length && <p>本次没有匹配的来源样本。</p>}
      <ul>
        {sources.map(row => <li key={row.source}>
          <Link to={'/news?source='+encodeURIComponent(row.source)}>{row.source}</Link>
          <span>正文 {bodies(row)}<small>上次 {row.prior ? bodies(row.prior) : '未抽到'}</small></span>
          <span>快讯 {row.briefs} · 线索 {row.leads}<small>译文 {translations(row)}</small></span>
          <span>{row.reason ? `${evidenceReason(row.reason)} · ${row.reason_count} 条` : '未发现受限线索'}</span>
        </li>)}
      </ul>
    </details>
  </section>;
}
