import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Button, Input } from 'antd';
import { deskKey, fetchSources, type Selection, type Snapshot, type Outcome } from '@/api/researchDesk';

export const outcomes: Record<Outcome, string> = {
  unclear: '证据不足', met: '已达到', partial: '部分达到', missed: '未达到', changed: '口径变化',
};

function SourceLink({url}: {url: string | null}) {
  return url ? <a href={url} target="_blank" rel="noopener noreferrer">原始 PDF ↗</a> : null;
}

export function Excerpt({source, label}: {source: Snapshot; label: string}) {
  return <blockquote className="rd-quote">
    <strong>{label} · {source.keyword}</strong>
    <p>{source.quote}</p>
    <small>{source.title} · {source.published} · {source.announcement_id}
      {source.limited && ' · 可能截断'} <SourceLink url={source.source_url} /></small>
  </blockquote>;
}

interface Props {
  symbol: string; initialReport?: number; caseId?: number;
  selection: Selection | null; onSelect: (line: Selection | null) => void;
}

export default function Targets({symbol, initialReport, caseId, selection, onSelect}: Props) {
  const [report, setReport] = useState(initialReport);
  const valid = /^[0-9]{6}\.(SH|SZ|BJ)$/.test(symbol);
  const {data, isError, refetch} = useQuery({
    queryKey: [...deskKey, 'sources', symbol, caseId, report],
    queryFn: () => fetchSources(symbol, caseId, report),
    enabled: valid, retry: false, gcTime: 0, refetchOnWindowFocus: false,
  });
  function changeReport(value: string) {
    onSelect(null);
    setReport(Number(value) || undefined);
  }
  if (!valid) return <small>输入带交易所后缀的 A 股代码，例如 600519.SH。</small>;
  if (isError) return <div role="alert">无法读取该版本。
    <Button size="small" onClick={() => report ? changeReport('') : refetch()}>{report ? '查看最近报告' : '重试'}</Button>
  </div>;
  if (!data) return <small role="status">正在查找库内原文…</small>;
  if (!data.versions.length) return <small role="status">{caseId ? '未找到目标披露日之后的可用报告，可先记录证据不足。' : '未找到可用报告，可关闭目标跟踪，手动记录判断。'}</small>;
  const chosen = data.groups.find(g => g.id === selection?.report_id);
  if (selection && chosen) return <section className="rd-picker">
    <Excerpt source={{...chosen, ...selection, keyword:caseId ? '后续披露' : '目标原文'}} label="已选择" />
    {!caseId && <label htmlFor="rd-keyword">后续匹配关键词
      <Input id="rd-keyword" required minLength={2} maxLength={40} placeholder="原文中的连续词语，例如营业收入"
        value={selection.keyword} onChange={e => onSelect({...selection, keyword:e.target.value})} />
    </label>}
    <div><Button size="small" onClick={() => onSelect(null)}>取消选择并重新查找</Button></div>
  </section>;
  return <section className="rd-picker">
    <small>{caseId ? '仅匹配披露日和报告期均更晚的原文。请核对期间、单位与统计范围，再判断进展。' :
      '从报告中筛选计划和目标表述。请确认发言主体及适用期间，前瞻性描述不保证兑现。'}</small>
    <select aria-label="选择披露版本" value={report ?? ''} onChange={e => changeReport(e.target.value)}>
      <option value="">最近四份报告</option>
      {data.versions.map(v => <option key={v.id} value={v.id}>{v.published} · {v.title} · {v.announcement_id}</option>)}
    </select>
    <div className="rd-options">
      {data.groups.map(g => <section key={g.id}>
        <small>{g.published} · {g.title} <SourceLink url={g.source_url} /></small>
        <small>{!g.has_text ? '缺少可用正文' : !g.count ? '提取范围内未命中' :
          g.count > g.lines.length ? '显示前 ' + g.lines.length + ' / ' + g.count + ' 段' : g.count + ' 段候选'}
          {g.limited && ' · 正文可能截断'}</small>
        {g.lines.map(line => <button key={line.quote} type="button"
          onClick={() => onSelect({report_id:g.id, quote:line.quote, keyword:line.suggestion})}>
          {line.quote}
        </button>)}
      </section>)}
    </div>
    <small role="status">{caseId ? '未引用原文时只能记录证据不足。' : '点选一段原文，再核对关键词。'}</small>
  </section>;
}
