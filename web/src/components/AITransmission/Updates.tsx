import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import client from '@/api/client';
import type { ResearchCase } from '@/api/researchDesk';
import { aiReference, cutoff, trialPath, type Cutoff } from './evidence';
import './updates.css';

type Evidence = {
  symbol: 'TER.US' | 'WEC.US'; kind: 'exhibit' | 'secondary' | 'filing' | 'headline';
  date: string; version: string; title: string; basis: string; detail: string; url: string;
};
type Snapshot = {baseline: Cutoff; as_of: string; items: Evidence[]};
type ReviewProps = {item: ResearchCase; onReview: (excerpt: string) => void};
const labels = {
  exhibit: '已核原件 · 进展', secondary: '二手材料 · 待核',
  filing: '自动候选 · 仅目录', headline: '自动候选 · 仅标题',
};

async function load(baseline: Cutoff, signal: AbortSignal) {
  const {data} = await client.get<Snapshot>('/ai-chain/transmission', {params: {baseline}, signal});
  if (data.baseline !== baseline || !Array.isArray(data.items) || !Number.isFinite(Date.parse(data.as_of))) {
    throw new Error('Invalid transmission window');
  }
  return data;
}

function panelTime(value: string) {
  return value.slice(0, 16).replace('T', ' ');
}

function evidenceRecord(row: Evidence, snapshot: Snapshot, preexisting: boolean) {
  const tag = '算力核对 · ' + row.symbol + ' · ' + row.version;
  const history = preexisting ? ' · 披露未晚于记录日' : '';
  return {
    tag,
    excerpt: tag + '\n' + snapshot.baseline + ' 基准 · 截至 ' + panelTime(snapshot.as_of) + ' 北京时间\n'
      + row.date + ' · ' + labels[row.kind] + history + ' · ' + row.basis + '\n'
      + row.title.replace(/\s+/g, ' ').slice(0, 160) + '\n' + row.detail + '\n' + row.url,
  };
}

function Followup({baseline, review}: {baseline: Cutoff; review?: ReviewProps}) {
  const query = useQuery({
    queryKey: ['compute-updates', baseline],
    queryFn: ({signal}) => load(baseline, signal),
    staleTime: 300_000, refetchInterval: 1_800_000, retry: false,
  });
  if (query.isError) return <div className="ait-follow">
    这次没能核对资料，请勿据此判断没有变化。
    <button type="button" onClick={() => void query.refetch()}>重新读取</button>
  </div>;
  if (!query.data) return <div className="ait-follow">正在核对基准日之后的资料…</div>;
  const snapshot = query.data;
  const rows = snapshot.items.filter(row => !review || row.symbol === review.item.symbol);
  return <section className="ait-follow" aria-label="算力问题后续核对">
    <div className="ait-range">
      <strong>基准日之后的材料</strong>
      <small>{baseline} 之后 · 查至 {panelTime(snapshot.as_of)} 北京时间</small>
    </div>
    {!rows.length && <p>本次范围内没有新增可核材料。{review?.item.symbol === 'TER.US'
      ? '继续查同口径新单和取消量。' : review ? '继续查 Ozaukee 许可决定和实际送电日期。'
        : '继续查同口径设备新单和输电许可决定。'} 缺资料时保留未知。</p>}
    {rows.map(row => {
      const previous = !!review && row.date <= review.item.created_on;
      const {tag, excerpt} = evidenceRecord(row, snapshot, previous);
      const saved = review?.item.reviews.some(r => r.evidence.includes('\n\n' + tag + '\n'));
      return <div className="ait-follow-item" key={row.kind+row.version}>
        <div className="ait-evidence-label">
          <strong>{row.symbol}</strong> · {row.date} · {labels[row.kind]}
          {previous && <span>披露未晚于记录日，不能作事后验证</span>}
        </div>
        <strong>{row.title}</strong>
        <p>{row.detail}</p>
        <div className="ait-range">
          <a href={row.url} target="_blank" rel="noreferrer">{row.basis} ↗</a>
          <small>版本 {row.version}</small>
          {saved ? <small>核对记录已附此版本</small> : review &&
            <button type="button" onClick={() => review.onReview(excerpt)}>带入本次核对</button>}
        </div>
      </div>;
    })}
    <small>公开原件、站内选读及在库 SEC 目录。另查近 30 天内 Yahoo Finance、DigiTimes 和东方财富各最多 240 条标题。仅供查证，候选不代表独立印证。{review && '写下判断并保存后才会附入个人记录。'}</small>
  </section>;
}

export function ComputeUpdates({item, onReview}: ReviewProps) {
  const ref = aiReference(item.symbol, item.thesis);
  if (!ref || item.target || item.archived) return null;
  return <Followup baseline={ref.day} review={{item, onReview}}/>;
}

// Historical snapshots stay frozen unless the reader explicitly opens a later window.
export function ExploreUpdates({day}: {day: Cutoff}) {
  const [open, setOpen] = useState(false);
  return <div className="ait-explore">
    <button type="button" aria-expanded={open} onClick={() => setOpen(value => !value)}>
      {open ? '收起后续资料' : '查看基准日之后的资料'}
    </button>
    {open && <Followup baseline={day}/>}
  </div>;
}

// Never form a URL from a user's note. Compare the entire stored attachment to
// a fresh, issuer-scoped response. A superseded item remains text-only.
function RecheckLink({symbol, baseline, excerpt, stamp}: {
  symbol: string; baseline: Cutoff; excerpt: string; stamp: string;
}) {
  const query = useQuery({
    queryKey: ['compute-updates', baseline],
    queryFn: ({signal}) => load(baseline, signal),
    staleTime: 300_000, retry: false,
  });
  const data = query.data;
  const row = data?.items.find(candidate => candidate.symbol === symbol &&
    candidate.date <= stamp.slice(0, 10) && stamp <= panelTime(data.as_of) &&
    [true,false].some(previous => evidenceRecord(candidate, {...data, as_of: stamp}, previous).excerpt === excerpt));
  return <div className="rd-record-links">
    <div className="rd-actions">
      {row ? <a target="_blank" rel="noreferrer" href={row.url}>查所附版本 · {row.basis} ↗</a>
        : <small>{query.isLoading ? '核对引用版本…' : '未能重现所附版本，保留保存时的文字。'}</small>}
      <Link to={trialPath(baseline)}>回看算力问题基准 →</Link>
    </div>
  </div>;
}

export function ComputeRecordLink({symbol, text}: {symbol: string; text: string}) {
  if (symbol !== 'WEC.US' && symbol !== 'TER.US') return null;
  const marker = '\n\n算力核对 · ' + symbol + ' · ';
  const at = text.lastIndexOf(marker);
  if (at <= 0 || at !== text.indexOf(marker)) return null;
  const excerpt = text.slice(at+2);
  const match = /^(\d{4}-\d{2}-\d{2}) 基准 · 截至 (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) 北京时间$/.exec(excerpt.split('\n')[1] || '');
  const baseline = match && cutoff(match[1]);
  if (!match || !baseline) return null;
  return <RecheckLink baseline={baseline} symbol={symbol} excerpt={excerpt} stamp={match[2]}/>;
}
