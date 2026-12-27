import { useRef } from 'react';
import { Pagination, Select } from 'antd';
import { useQuery } from '@tanstack/react-query';
import { Link, useSearchParams } from 'react-router-dom';
import { newsApi } from '@/api';
import { originalUrl } from '@/components/ArticleReading';
import DataFreshnessHint, { QueryStatusAlert, readableData } from '@/components/DataFreshnessHint';
import EmptyState from '@/components/EmptyState';
import ExportButton from '@/components/ExportButton';
import LoadingBlock from '@/components/LoadingBlock';
import { EVENT_CATEGORY_LABELS, MARKET_BADGE, SOURCE_LABELS } from '@/components/NewsCard';
import Panel from '@/components/Panel';
import ThemeTag from '@/components/ThemeTag';
import { useInlineNews } from '@/components/useInlineNews';
import type { EventSignal, NewsMarket } from '@/types/news';
import { formatDateTime } from '@/utils/datetime';

const categories = [
  { value: 'all', label: '全部事件' },
  ...Object.entries(EVENT_CATEGORY_LABELS)
    .filter(([key]) => key !== 'unclassified')
    .map(([value, label]) => ({ value, label })),
];
const markets = [
  { value: 'all', label: '全部市场' },
  { value: 'cn_a', label: 'A 股' },
  { value: 'us', label: '美股' },
  { value: 'crypto', label: '加密' },
  { value: 'macro', label: '全球宏观' },
];
const levels = [3, 4, 5].map(value => ({ value, label: `重要度 ≥ ${value}` }));
const tones = {
  bullish: ['正面', 'rise'],
  bearish: ['负面', 'fall'],
  neutral: ['中性', 'neutral'],
  unknown: ['未判定', 'default'],
} as const;
const pageSize = 20;
const limit = 50;

function EventRow({ item, anchor, remember }: {
  item: EventSignal;
  anchor: string;
  remember: () => void;
}) {
  // Older servers mapped a missing sentiment label to neutral.
  const [label, variant] = item.sentiment_label
    ? tones[item.signal_direction] ?? tones.unknown
    : tones.unknown;
  const title = item.title_zh?.trim() || item.title;
  const summary = item.link_only ? '' : item.summary_zh?.trim() || item.summary?.trim();
  const source = originalUrl(item.url);
  return (
    <li className="event-wire__row">
      <div className="event-wire__origin">
        <time dateTime={item.published_at} title={formatDateTime(item.published_at)}>
          {formatDateTime(item.published_at, 'MM-DD HH:mm', '时间未知')}
        </time>
        <span>{SOURCE_LABELS[item.source]?.label ?? item.source}</span>
        <span>{MARKET_BADGE[item.market]?.label ?? item.market}</span>
      </div>
      <div className="event-wire__story">
        <Link id={anchor} className="event-wire__headline" to={'/news/' + item.id}
          state={{ fromList: '/signals' }} onClick={remember}
          title={item.title_zh?.trim() ? item.title : undefined}>
          {title}
        </Link>
        {summary && summary !== title && <p title={summary}>{item.summary_zh?.trim() && <small>AI 摘要</small>}{summary}</p>}
        <div className="event-wire__links">
          {item.symbols.map(s => (
            <Link key={s.symbol} to={'/instruments/' + encodeURIComponent(s.symbol)}
              state={{ fromList: '/signals' }} onClick={remember}>
              {s.name_zh || s.name} {s.symbol}
            </Link>
          ))}
          {source && <a href={source} target="_blank" rel="noopener noreferrer">查看原文 ↗</a>}
        </div>
      </div>
      <div className="event-wire__rating">
        <span>{EVENT_CATEGORY_LABELS[item.event_category] || item.event_category}</span>
        <span className="tabular-nums">重要度 {item.importance}</span>
        <ThemeTag variant={variant}>{label}</ThemeTag>
      </div>
    </li>
  );
}

export default function EventSignals({ layoutReady }: { layoutReady: boolean }) {
  const board = useRef<HTMLDivElement>(null);
  const [params, setParams] = useSearchParams();
  const category = categories.find(o => o.value === params.get('event'))?.value ?? 'all';
  const market = markets.find(o => o.value === params.get('market'))?.value ?? 'all';
  const minimum = levels.find(o => String(o.value) === params.get('importance'))?.value ?? 3;
  const requestedPage = Number(params.get('eventPage'));
  const query = useQuery({
    queryKey: ['news-event-signals', market, category, minimum],
    queryFn: async () => (await newsApi.eventSignals({
      days: 7, limit, importance_min: minimum,
      market: market === 'all' ? undefined : market as NewsMarket,
      category: category === 'all' ? undefined : [category],
    })).data,
    refetchInterval: 60_000,
    staleTime: 60_000,
  });
  const data = readableData(query);
  const items = data?.items ?? [];
  const page = Number.isSafeInteger(requestedPage) && requestedPage > 0
    ? Math.min(requestedPage, Math.ceil(items.length / pageSize) || 1) : 1;
  const reader = useInlineNews('signals:' + params.toString(), layoutReady && items.length > 0);

  function change(key: string, value: string | number) {
    const next = new URLSearchParams(params);
    next.delete('eventPage');
    if (value === 'all' || (key === 'importance' && value === 3) || (key === 'eventPage' && value === 1)) {
      next.delete(key);
    } else {
      next.set(key, String(value));
    }
    setParams(next, { replace: true, preventScrollReset: true });
    if (key === 'eventPage') {
      requestAnimationFrame(() => {
        board.current?.scrollIntoView({ block: 'start' });
        board.current?.querySelector<HTMLAnchorElement>('.event-wire__headline')?.focus({ preventScroll: true });
      });
    }
  }

  return (
    <div ref={board} data-onboard="event-signals-panel" className="event-wire">
      <Panel variant="default" title="事件信号" extra={
        <ExportButton rows={items.map(row => ({ ...row }))}
          filename={`event-signals-${category}-${market}-${minimum}`}
          headers={['id', 'title', 'title_zh', 'source', 'published_at', 'market',
            'event_category', 'importance', 'sentiment_label', 'signal_direction', 'url']}
          successPrefix="已导出事件信号" />
      }>
        <div className="event-wire__filters">
          <Select aria-label="事件分类" options={categories} value={category} virtual={false}
            onChange={value => change('event', value)} />
          <Select aria-label="市场" options={markets} value={market}
            onChange={value => change('market', value)} />
          <Select aria-label="最低重要度" options={levels} value={minimum}
            onChange={value => change('importance', value)} />
          <DataFreshnessHint at={data ? query.dataUpdatedAt : undefined} prefix="上次刷新" />
        </div>
        <div className="event-wire__note" aria-live="polite">
          <span>近 7 天 · 北京时间{data?.items && ` · ${data.has_more ? '最新 ' : ''}${items.length} 条 · 未判定 ${items.filter(item => !item.sentiment_label || item.signal_direction === 'unknown').length} 条`}</span>
          <span>情绪来自关联标的的情绪评分均值，不代表涨跌预测。</span>
        </div>
        <QueryStatusAlert label="事件信号" query={query} />
        {!data?.items ? (
          query.isPending ? <LoadingBlock size="md" /> : query.isError ? null : <span>事件数据未知</span>
        ) : items.length === 0 ? (
          <EmptyState title="暂无事件信号" description="近 7 天没有符合条件的已分类资讯，请调整筛选。" />
        ) : (
          <>
            <ul className="event-wire__list">
              {items.slice((page - 1) * pageSize, page * pageSize).map(item => (
                <EventRow key={item.id} item={item} anchor={reader.trigger(item.id).id}
                  remember={() => reader.remember(item.id)} />
              ))}
            </ul>
            <Pagination size="small" current={page} total={items.length} pageSize={pageSize}
              hideOnSinglePage showSizeChanger={false} onChange={value => change('eventPage', value)} />
          </>
        )}
      </Panel>
    </div>
  );
}
