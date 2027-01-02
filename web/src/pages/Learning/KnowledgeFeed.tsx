import { useMemo } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { Button, Spin } from 'antd';
import {
  learningApi,
  LEARNING_TOPIC_LABELS,
  LEARNING_TOPIC_ORDER,
  type LearningArticle,
  type LearningDifficulty,
} from '@/api/learning';
import { useInlineNews } from '@/components/useInlineNews';
import NewsCard from '@/components/NewsCard';
import NewsPreview from '@/components/NewsPreview';
import EmptyState from '@/components/EmptyState';
import LoadingBlock from '@/components/LoadingBlock';
import { useArticleStateActions } from './useArticleState';

const PAGE_SIZE = 20;

/** P2 难度筛选 chips（全部/入门/进阶）——'' 表示不过滤。 */
const DIFFICULTY_OPTIONS: { key: '' | LearningDifficulty; label: string }[] = [
  { key: '', label: '全部' },
  { key: 'beginner', label: '入门' },
  { key: 'advanced', label: '进阶' },
];

/**
 * 学习中心「知识库」feed (2026-08-02).
 *
 * Topic chip strip (中文标签 + 文章计数) + article list reusing the
 * shared ``NewsCard`` / ``NewsPreview`` from the /news page.
 * Ordering is server-side (verified articles first within time groups) — we render as-is.
 *
 */
export default function KnowledgeFeed() {
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const topic = params.get('topic') || '';
  const difficulty = DIFFICULTY_OPTIONS.find(d => d.key === params.get('difficulty'))?.key ?? '';
  const filter = (key: 'topic' | 'difficulty', value: string) => {
    const query = new URLSearchParams(params);
    if (value) query.set(key, value);
    else query.delete(key);
    setParams(query, {replace:true});
  };

  // Per-topic counts for the chip strip. On failure we fall back to the
  // static taxonomy without counts — the feed below still works.
  const { data: topicsData } = useQuery({
    queryKey: ['learning-topics'],
    queryFn: () => learningApi.topics().then((r) => r.data),
    staleTime: 5 * 60_000,
    retry: 1,
  });

  const topicChips = useMemo(() => {
    const counts = new Map<string, number>();
    for (const t of topicsData?.topics ?? []) {
      counts.set(t.topic, t.count);
    }
    // Union of the canonical taxonomy and any extra topics the backend
    // reports (so a new topic never hides just because the frontend
    // taxonomy lags).
    const keys: string[] = [...LEARNING_TOPIC_ORDER];
    for (const t of topicsData?.topics ?? []) {
      if (!keys.includes(t.topic)) keys.push(t.topic);
    }
    return keys.map((key) => ({
      key,
      label: LEARNING_TOPIC_LABELS[key] ?? key,
      count: counts.get(key),
    }));
  }, [topicsData]);

  const {
    data,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
    isLoading,
    isError, refetch,
  } = useInfiniteQuery({
    queryKey: ['learning-feed', topic, difficulty],
    initialPageParam: 1,
    queryFn: ({ pageParam }) =>
      learningApi
        .feed({
          topic: topic || undefined,
          difficulty: difficulty || undefined,
          page: pageParam,
          page_size: PAGE_SIZE,
          days: 90,
        })
        .then((r) => r.data),
    // The contract guarantees ``total``; ``page``/``page_size`` are
    // optional, so derive the next page from the accumulated item count
    // instead of trusting the echo.
    getNextPageParam: (last, allPages) => {
      const loaded = allPages.reduce((acc, p) => acc + (p?.items?.length ?? 0), 0);
      return loaded < (last?.total ?? 0) ? allPages.length + 1 : undefined;
    },
    // Never leave the previous topic actionable under a new filter.
    retry: 1,
  });

  const articles = useMemo(() => {
    return (data?.pages ?? [])
      .flatMap((p) => p?.items ?? [])
      .filter((a): a is LearningArticle => a != null && typeof a === 'object');
  }, [data]);

  const total = data?.pages?.[0]?.total ?? 0;

  // Symbol chips on cards pivot to the full /news feed filtered by that
  // symbol (the knowledge feed has no per-symbol filter of its own).
  const reader = useInlineNews('learning:' + topic + ':' + difficulty, articles.length > 0);

  const handlePickSymbol = (id: number, sym: string) => {
    reader.remember(id);
    navigate(`/news?symbol=${encodeURIComponent(sym)}`);
  };

  // P1：收藏切换 + 打开详情自动已读（乐观更新，见 useArticleState）。
  const { toggleBookmark, markRead } = useArticleStateActions();

  return (
    <div className="learning-knowledge">
      {/* Topic chip strip — same visual language as the /news filter
          chips (global ``ad-status-chip`` styles).
          L1（2026-08-03）：行首加「主题：」前缀，与下方「难度：」对齐。 */}
      <div role="group" aria-label="知识文章主题" className="learning-topic-chips ad-flex ad-flex-wrap ad-gap-2 ad-mb-4">
        <span className="ad-text-small ad-text-tertiary ad-self-center ad-mr-1">
          主题：
        </span>
        <button type="button"
          aria-pressed={topic === ''}
          onClick={() => filter('topic', '')}
          className={`ad-status-chip ${topic === '' ? 'ad-status-chip--active' : ''}`}
        >
          全部
        </button>
        {topicChips.map((t) => {
          const checked = topic === t.key;
          return (
            <button type="button"
              key={t.key}
              aria-pressed={checked}
              onClick={() => filter('topic', checked ? '' : t.key)}
              className={`ad-status-chip ${checked ? 'ad-status-chip--active' : ''}`}
            >
              {t.label}
              {!difficulty && t.count != null && (
                <span className="learning-topic-chips__count"> {t.count}</span>
              )}
            </button>
          );
        })}
      </div>

      {/* 难度筛选（P2）——后端按 news_source_meta.difficulty_default
          过滤，与主题筛选叠加生效。
          L1（2026-08-03）：行首加「难度：」前缀标签。 */}
      <div role="group" aria-label="文章来源难度" className="learning-topic-chips ad-flex ad-flex-wrap ad-gap-2 ad-mb-4">
        <span className="ad-text-small ad-text-tertiary ad-self-center ad-mr-1">
          难度：
        </span>
        {DIFFICULTY_OPTIONS.map((d) => {
          const checked = difficulty === d.key;
          return (
            <button type="button"
              key={d.key || 'all'}
              aria-pressed={checked}
              onClick={() => filter('difficulty', d.key)}
              className={`ad-status-chip ${checked ? 'ad-status-chip--active' : ''}`}
            >
              {d.label}
            </button>
          );
        })}
      </div>

      {isError ? (
        <EmptyState title="深度阅读加载失败" description="当前无法获取文章，请稍后重试。"
          action={<Button onClick={()=>void refetch()}>重试</Button>} />
      ) : isLoading ? (
        <div className="ad-p-5">
          <LoadingBlock size="lg" />
        </div>
      ) : articles.length === 0 ? (
        <EmptyState
          title="近 90 天没有匹配的文章"
          description={topic || difficulty ? '可清除主题和难度限制，查看全部知识文章。' : '知识库按发布时间滚动更新。'}
          action={(topic || difficulty) && <Button onClick={() => {
            const next = new URLSearchParams(params);
            next.delete('topic');
            next.delete('difficulty');
            setParams(next, {replace:true});
          }}>清除筛选</Button>}
        />
      ) : (
        <>
          <div className="ad-text-small ad-text-tertiary ad-mb-3">
            共 {total} 条 · 从新到旧每 400 条一组，组内优先显示已验收正文，按有效评级排序。其余线索按时间排列。
          </div>
          <div className="ad-news-feed">
            {articles.map((a) => (
              <div key={a.id}>
                <NewsCard
                  disclosure={reader.trigger(a.id)}
                  article={a}
                  onOpen={item => {
                    if (reader.selected !== item.id) markRead(item);
                    reader.toggle(item.id);
                  }}
                  onPickSymbol={sym => handlePickSymbol(a.id, sym)}
                  showBookmark
                  onToggleBookmark={toggleBookmark}
                  showDifficulty
                />
                {reader.selected === a.id &&
                  <NewsPreview article={a} {...reader.panel(a.id)} onPickSymbol={sym => handlePickSymbol(a.id, sym)} />}
              </div>
            ))}
          </div>
          <div className="learning-knowledge__more">
            {isFetchingNextPage ? (
              <Spin />
            ) : hasNextPage ? (
              <Button onClick={() => fetchNextPage()}>加载更多</Button>
            ) : (
              <span className="ad-text-small ad-text-tertiary">— 已加载全部 —</span>
            )}
          </div>
        </>
      )}

    </div>
  );
}
