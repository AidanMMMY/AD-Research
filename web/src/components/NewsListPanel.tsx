import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { List, Tag, Badge, Spin, Skeleton, Tooltip } from 'antd';
import { StarFilled } from '@ant-design/icons';
import { newsApi } from '@/api/news';
import type { NewsArticle, SentimentLabel } from '@/types/news';
import {
  formatDateTime,
  formatRelative as formatRelativeTz,
} from '@/utils/datetime';
import Panel from './Panel';
import EmptyState from './EmptyState';
import NewsPreview from './NewsPreview';
import { leadOnly, leadReason } from '@/utils/newsEvidence';
import { useInlineNews } from './useInlineNews';

const SENTIMENT_COLORS: Record<SentimentLabel, string> = {
  positive: 'var(--color-rise)',
  neutral: 'var(--text-tertiary)',
  negative: 'var(--color-fall)',
};

const SENTIMENT_LABELS: Record<SentimentLabel, string> = {
  positive: '看多',
  neutral: '中性',
  negative: '看空',
};

export interface NewsListPanelProps {
  /** Stock / ETF / crypto code to filter by. */
  symbol: string;
  /** How many rows to show. */
  limit?: number;
  /** Hide the panel chrome (title bar). Useful when nested in a Tabs pane. */
  bare?: boolean;
}

function formatRelative(iso: string): string {
  // UTC-aware formatter — see ``utils/datetime``.
  return formatRelativeTz(iso, { withTimeAfterDays: 7 });
}

/**
 * Compact, embeddable news list for a single symbol. Used in the
 * ETF/Crypto detail tabs and any other context where a 5-10 row snippet
 * is enough. Full feed lives at ``/news?symbol=...``.
 */
export default function NewsListPanel({ symbol, limit = 10, bare = false }: NewsListPanelProps) {
  const navigate = useNavigate();
  const { data, isLoading, isError } = useQuery({
    queryKey: ['news-by-symbol', symbol, limit],
    queryFn: () =>
      newsApi
        .list({ symbol, page: 1, page_size: limit })
        .then((r) => r.data.items),
    enabled: !!symbol,
    staleTime: 60_000,
  });

  const reader = useInlineNews('instrument:' + symbol, !!data?.length);
  const body = isError ? (
    <EmptyState title="加载失败" description="请稍后重试或检查网络" />
  ) : isLoading ? (
    <Skeleton active paragraph={{ rows: 4 }} />
  ) : !data || data.length === 0 ? (
    <EmptyState title={`暂无 ${symbol} 的相关资讯`} description="该标的暂时没有收录到有效资讯" />
  ) : (
    <List
      rowKey="id" className="ad-list-compact"
      dataSource={data}
      renderItem={(a: NewsArticle) => {
        const lead = leadOnly(a);
        const filled = a.importance ? Math.max(0, Math.min(5, a.importance)) : 0;
        return (
          <List.Item className="news-list-panel__item">
            <div className="news-panel-line">
              <button className="news-panel-trigger" type="button" {...reader.trigger(a.id)}
                onClick={() => reader.toggle(a.id)}
                onKeyDown={e => {if(e.key === 'Escape' && reader.selected === a.id) reader.toggle(a.id);}}>
                <span className="news-list-panel__title-row">
                  <span className="news-list-panel__title-text">
                    {a.title_zh || a.title}
                  </span>
                  {!lead && a.sentiment_label && (
                    <Badge
                      color={SENTIMENT_COLORS[a.sentiment_label]}
                      text={
                        <span
                          className="news-list-panel__badge-text"
                          style={{ color: SENTIMENT_COLORS[a.sentiment_label] }}
                        >
                          {SENTIMENT_LABELS[a.sentiment_label]}
                        </span>
                      }
                    />
                  )}
                </span>
              </button>
                <div className="news-list-panel__meta">
                  <span className="news-list-panel__meta-text">{a.source}</span>
                  <span className="news-list-panel__meta-dot">·</span>
                  <Tooltip title={formatDateTime(a.published_at)}>
                    <span className="news-list-panel__meta-text">
                      {formatRelative(a.published_at)}
                    </span>
                  </Tooltip>
                  {a.evidence_status === 'flash' && <span className="news-list-panel__meta-text">快讯</span>}
                  {lead ? <span className="news-list-panel__meta-text">仅线索 · {leadReason(a)}</span> : a.importance && (
                    <span className="news-list-panel__importance">
                      {Array.from({ length: 5 }).map((_, i) => (
                        <StarFilled
                          key={i}
                          className={`news-list-panel__star ${i < filled ? 'news-list-panel__star--filled' : 'news-list-panel__star--empty'}`}
                        />
                      ))}
                    </span>
                  )}
                  {a.event_category && (
                    <Tag className="news-list-panel__category">{a.event_category}</Tag>
                  )}
                </div>
              {reader.selected === a.id && <NewsPreview article={a} {...reader.panel(a.id)} showSummary
                onPickSymbol={sym => navigate('/news?symbol=' + encodeURIComponent(sym))} />}
            </div>
          </List.Item>
        );
      }}
    />
  );

  if (bare) return body;

  return (
    <Panel
      variant="minimal"
      title="相关新闻"
      extra={
        <Link className="news-list-panel__extra" to={'/news?symbol=' + encodeURIComponent(symbol)}>查看全部 →</Link>
      }
      padding="md"
    >
      {body}
    </Panel>
  );
}

/** Tiny inline loader wrapper for direct embed (no panel chrome). */
export function NewsListLoading() {
  return (
    <div className="news-list-panel__loader">
      <Spin />
    </div>
  );
}
