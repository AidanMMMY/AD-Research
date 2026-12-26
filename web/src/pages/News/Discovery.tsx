import { useQuery } from '@tanstack/react-query';
import client from '@/api/client';
import { sourceLanguage } from '@/utils/newsLanguage';
import { formatDateTime } from '@/utils/datetime';

type Observation = {
  at: string;
  result: string;
  found: number;
  written: number;
  diagnostics?: Record<string, number>;
};

type Feed = {
  source: string;
  label: string;
  desk: string;
  language: string;
  last: Observation | null;
};

const reasons: Record<string, string> = {
  older: '早于窗口',
  future: '时间超前',
  undated: '无有效时间',
  origin_mismatch: '链接来源不符',
  missing_fields: '缺标题或链接',
  missing_author: '缺作者',
  too_long: '字段超长',
  duplicate_url: '链接重复',
  not_checked: '达到上限后未筛选',
};

const readErrors: Record<string, string> = {
  invalid_xml: '订阅内容无法解析',
  unsupported_feed: '返回内容不是可识别的订阅',
  oversized: '订阅响应超出大小限制',
  ReadTimeout: '读取超时',
  TimeoutError: '轮询超时',
  ConnectTimeout: '连接超时',
  UnicodeDecodeError: '无法识别订阅编码',
  http_429: '来源限频',
};

function outcome(last: Feed['last']) {
  if (!last) return '暂无可用的轮询记录';
  if (last.result === 'saved') return '候选 ' + last.found + ' 条 · 新增 ' + last.written + ' 条';
  if (last.result === 'no_insert') return '候选 ' + last.found + ' 条 · 未新增';
  if (last.result === 'no_recent_match') {
    const counts = last.diagnostics;
    if (counts?.empty_feed) return '订阅为空';
    if (counts?.sampled) {
      return Object.entries(reasons)
        .filter(([key]) => counts[key] > 0)
        .map(([key, label]) => label + ' ' + counts[key])
        .join(' · ') || '暂无匹配';
    }
    return '无符合时间和来源条件的条目';
  }
  return readErrors[last.result] || '暂未读取 · ' + last.result;
}

type Props = { market: string; selected?: string; choose: (source?: string) => void };

export default function Discovery({ market, selected, choose }: Props) {
  const query = useQuery({
    queryKey: ['news', 'discovery'],
    staleTime: 90000,
    queryFn: async () => (await client.get<{ feeds: Feed[] }>('/news/discovery')).data.feeds,
  });
  const feeds = (query.data || []).filter(f =>
    market === 'opinion' ? f.source.startsWith('global_medium_') : f.desk === market,
  );
  if (query.isError) return <button type="button" onClick={() => void query.refetch()}>重试读取来源状态</button>;
  if (query.isLoading) return <span>读取来源状态…</span>;
  if (!feeds.length) return <span>本栏目暂无启用的订阅。</span>;
  const added = feeds.filter(f => f.last?.result === 'saved').length;
  const active = feeds.find(f => f.source === selected);
  return (
    <details className="wire-catalog">
      <summary>本栏 {feeds.length} 个订阅 · {added} 个上次有新增 · 查看轮询详情{active && ' · 已选 ' + active.label}</summary>
      <p>每源约每小时检查前 50 条，选取近 90 分钟内最多 3 条原题。各源显示最近一次结果，时间为北京时间。候选未新增可能是重复或写入失败。点击来源筛选，再次点击取消。</p>
      <div>
        {feeds.map(f => (
          <button type="button" key={f.source} aria-pressed={f.source === selected}
            onClick={() => choose(f.source === selected ? undefined : f.source)}>
            <b>{f.label}</b> · {sourceLanguage(f.language)}
            <span>{f.last && formatDateTime(f.last.at, 'MM-DD HH:mm', '') + '　'}{outcome(f.last)}</span>
          </button>
        ))}
      </div>
    </details>
  );
}
