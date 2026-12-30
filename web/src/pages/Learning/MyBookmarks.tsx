import { useMemo } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useInfiniteQuery, keepPreviousData } from '@tanstack/react-query';
import { Button, Spin } from 'antd';
import { learningApi, type LearningArticle } from '@/api/learning';
import { useInlineNews } from '@/components/useInlineNews';
import NewsCard from '@/components/NewsCard';
import NewsPreview from '@/components/NewsPreview';
import EmptyState from '@/components/EmptyState';
import LoadingBlock from '@/components/LoadingBlock';
import { useArticleStateActions } from './useArticleState';

const PAGE_SIZE = 20;

/**
 * 学习中心「我的收藏」（稍后读）子视图（P1, 2026-08-02）。
 *
 * 数据来自 ``GET /learning/bookmarks``（bookmarked_at DESC）。
 * 在列表里点收藏按钮 = 取消收藏，乐观地把该项从列表移除
 * （见 ``useArticleState``）；打开详情抽屉同样自动标记已读。
 */
export default function MyBookmarks() {
  const navigate = useNavigate();
  const { pathname, search } = useLocation();
  const feed = new URLSearchParams(search);
  if (pathname === '/intelligence') feed.set('view', 'deep');
  else feed.delete('tab');
  const { toggleBookmark, markRead } = useArticleStateActions();

  const {
    data,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
    isLoading,
    isError, refetch,
  } = useInfiniteQuery({
    queryKey: ['learning-bookmarks'],
    initialPageParam: 1,
    queryFn: ({ pageParam }) =>
      learningApi
        .bookmarks({ page: pageParam, page_size: PAGE_SIZE })
        .then((r) => r.data),
    getNextPageParam: (last, allPages) => {
      const loaded = allPages.reduce((acc, p) => acc + (p?.items?.length ?? 0), 0);
      return loaded < (last?.total ?? 0) ? allPages.length + 1 : undefined;
    },
    placeholderData: keepPreviousData,
    retry: 1,
  });

  const articles = useMemo(() => {
    return (data?.pages ?? [])
      .flatMap((p) => p?.items ?? [])
      .filter((a): a is LearningArticle => a != null && typeof a === 'object');
  }, [data]);

  const total = data?.pages?.[0]?.total ?? 0;

  const reader = useInlineNews('bookmarks', articles.length > 0);

  const handlePickSymbol = (id: number, sym: string) => {
    reader.remember(id);
    navigate(`/news?symbol=${encodeURIComponent(sym)}`);
  };

  return (
    <div className="learning-bookmarks">
      {isError ? (
        <EmptyState
          title="收藏列表加载失败"
          description="暂时无法读取已收藏的文章。"
          action={<Button onClick={()=>void refetch()}>重试</Button>}
        />
      ) : isLoading ? (
        <div className="ad-p-5">
          <LoadingBlock size="lg" />
        </div>
      ) : articles.length === 0 ? (
        <EmptyState
          title="还没有收藏"
          description="在知识文章上点书签，稍后就能在这里继续读。"
          action={<Link to={{pathname,search:feed.toString()}}>{pathname === '/intelligence' ? '浏览深度阅读' : '浏览知识库'} →</Link>}
        />
      ) : (
        <>
          <div className="ad-text-small ad-text-tertiary ad-mb-3">
            共 {total} 篇 · 按收藏时间倒序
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
