import { leadOnly, leadReason } from '@/utils/newsEvidence';
import { EVENT_CATEGORY_LABELS } from '@/components/NewsCard';
import Discovery from './Discovery';
import { Replay, RelatedHeadlines, groupHeadlines } from './replay';
import { languageOptions, sourceLanguage } from '@/utils/newsLanguage';
import './styles.css';
import { normalizeSentimentScore, SENTIMENT_COLORS, SENTIMENT_LABELS } from '@/utils/sentiment';
import { useState, useMemo, useEffect, useRef } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import {
  Input,
  Segmented,
  Select,
  DatePicker,
  Tag,
  Spin,
  message,
} from 'antd';
import {
  SearchOutlined,
  FireOutlined,
} from '@ant-design/icons';
import dayjs, { type Dayjs } from 'dayjs';
import { Button } from 'antd';
import { Link } from 'react-router-dom';
import { formatDateTime, formatDateTimeCompact } from '@/utils/datetime';
import './feed.css';
import '@/components/market-summary.css';
import { newsApi } from '@/api/news';
import type {
  NewsArticle,
  NewsMarket,
  NewsWatchlistResponse,
  SentimentLabel,
} from '@/types/news';
import PageShell from '@/components/PageShell';
import { FilterSheetButton } from '@/components/BottomSheet';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import ErrorState from '@/components/ErrorState';
import { EventCategoryTag, SOURCE_LABELS, MARKET_BADGE } from '@/components/NewsCard';
import NewsPreview from '@/components/NewsPreview';
import { useInlineNews } from '@/components/useInlineNews';
import LoadingBlock from '@/components/LoadingBlock';
import { useDebounce } from '@/hooks/useDebounce';
import { useIsMobile } from '@/hooks/useBreakpoint';

const { RangePicker } = DatePicker;

const PAGE_SIZE = 20;

const WORLD_VIEWS = [
  { value: 'world', label: '综合' },
  { value: 'international', label: '国际栏目' },
  { value: 'sea', label: '东南亚媒体' },
  { value: 'sea_trade', label: '涉华经贸' },
  { value: 'africa', label: '非洲' },
  { value: 'mena', label: '中东' },
  { value: 'asia', label: '亚洲' },
  { value: 'pacific', label: '大洋洲' },
  { value: 'americas', label: '美洲' },
  { value: 'europe', label: '欧洲' },
  { value: 'open', label: '不设主题' },
  { value: 'life', label: '生活与兴趣' },
  { value: 'industry', label: '产业与物流' },
  { value: 'science', label: '科学与气候' },
  { value: 'consumer', label: '消费零售' },
  { value: 'culture', label: '文化与生活' },
  { value: 'society', label: '社会与环境' },
  { value: 'aesthetics', label: '医美' },
  { value: 'pets', label: '宠物' },
  { value: 'aging', label: '养老' },
  { value: 'opinion', label: '作者观点' },
] as const;
const fieldViews: readonly string[] = WORLD_VIEWS.slice(4).map(d=>d.value);
type FeedView = NewsMarket | 'all' | typeof WORLD_VIEWS[number]['value'];
const isWorldView = (value: FeedView) => WORLD_VIEWS.some(view => view.value === value);

const MARKET_OPTIONS: { label: string; value: FeedView }[] = [
  { label: '全部', value: 'all' },
  { label: 'A 股', value: 'cn_a' },
  { label: '美股', value: 'us' },
  { label: '加密', value: 'crypto' },
  { label: '全球观察', value: 'world' },
];

const POLITICAL_CATEGORIES: { value: string; label: string; color: string }[] = [
  { value: 'geopolitics', label: '地缘', color: 'volcano' },
  { value: 'central_bank', label: '央行', color: 'geekblue' },
  { value: 'election', label: '选举', color: 'purple' },
  { value: 'trade_war', label: '贸易战', color: 'red' },
  { value: 'macro', label: '宏观', color: 'blue' },
  { value: 'regulation', label: '监管', color: 'cyan' },
  { value: 'sanction', label: '制裁', color: 'magenta' },
];

/** Build ISO date for `dayjs()` value. */
function toIso(d: Dayjs | null | undefined, endOfDay = false): string | undefined {
  if (!d) return undefined;
  return d.format('YYYY-MM-DD') + (endOfDay ? 'T23:59:59.999+08:00' : 'T00:00:00+08:00');
}


/** Right column: per-symbol retail sentiment ranking. */
function HotSymbolSidebar({
  data,
  loading,
  onPickSymbol,
}: {
  data: {
    symbol: string;
    name?: string | null;
    name_zh?: string | null;
    label: SentimentLabel | null;
    score: number | null;
    count: number;
  }[];
  loading: boolean;
  onPickSymbol: (sym: string) => void;
}) {
  return (
    <Panel
      variant="default"
      title={
        <span>
          <FireOutlined className="ad-icon-accent" />
          本页提及排行
        </span>
      }
      padding="md"
    >
      {loading ? (
        <LoadingBlock size="md" />
      ) : data.length === 0 ? (
        <EmptyState title="暂无可靠关联" description="已加载资讯未关联可用标的" />
      ) : (
        <div>
          {data.map((row) => {
            const tone = row.label
              ? SENTIMENT_COLORS[row.label]
              : 'var(--text-tertiary)';
            return (
              <div
                key={row.symbol}
                role="button"
                tabIndex={0}
                aria-label={`筛选 ${row.symbol} 的资讯`}
                onClick={() => onPickSymbol(row.symbol)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onPickSymbol(row.symbol);
                  }
                }}
                className="ad-mover-row"
              >
                <div className="ad-flex-1 ad-min-w-0">
                  <div className="ad-font-medium ad-text-primary ad-truncate">
                    {row.name_zh || row.name} {row.symbol}
                  </div>
                  <div className="ad-text-small ad-text-tertiary ad-mt-2">
                    {row.count} 篇资讯
                  </div>
                </div>
                <div className="ad-text-right">
                  <div
                    className="ad-font-semibold font-mono"
                    style={{ color: tone }}
                  >
                    {row.score != null ? row.score.toFixed(2) : '—'}
                  </div>
                  <div className="ad-text-small" style={{ color: tone }}>
                    {row.label ? SENTIMENT_LABELS[row.label] : '—'}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </Panel>
  );
}

export default function NewsFeed() {
  const isMobile = useIsMobile();
  const [searchParams, setSearchParams] = useSearchParams();
  const [market, setMarket] = useState<FeedView>(
    (searchParams.get('market') as FeedView | null) ?? 'all'
  );
  const [language, setLanguage] = useState(() =>
    languageOptions.find(option => option.value === searchParams.get('language'))?.value
  );
  const [source, setSource] = useState<string | undefined>(searchParams.get('source') ?? undefined);
  const [dateRange, setDateRange] = useState<[Dayjs | null, Dayjs | null] | null>(() => {
    const dates = ['from','to'].map(k => searchParams.get(k)).map(d => d && dayjs(d).format('YYYY-MM-DD') === d ? dayjs(d) : null);
    return dates[0] || dates[1] ? [dates[0],dates[1]] : null;
  });
  const [searchInput, setSearchInput] = useState<string>(searchParams.get('q') ?? '');
  const [activeSymbol, setActiveSymbol] = useState<string | undefined>(
    searchParams.get('symbol') ?? undefined
  );
  // ``watchlist=1`` scopes the feed to the current user's favorites.
  // When on, the page routes through ``/news/watchlist`` instead of
  // ``/news`` so cache stays separate.
  const [watchlistMode, setWatchlistMode] = useState<boolean>(
    searchParams.get('watchlist') === '1'
  );
  // ``important=1`` turns on the "只看重要 ★4+" filter — wires the
  // backend ``importance_min`` query parameter (already supported by
  // ``GET /news``, see ``app/api/v1/news.py``) into the filter bar so
  // the LLM importance rating becomes a noise-reduction switch.
  const [importantOnly, setImportantOnly] = useState<boolean>(
    searchParams.get('important') === '1'
  );
  // Selected political / macro event categories (multi-select).
  // Empty array = no filter (show all categories).
  const [eventCategories, setEventCategories] = useState<string[]>(() => {
    const raw = searchParams.get('event_category');
    if (raw === 'all') return [];
    if (raw) return raw.split(',').filter(Boolean);
    if (searchParams.get('market') === 'global') return ['geopolitics', 'central_bank', 'election', 'trade_war', 'sanction'];
    return [];
  });
  const handleSetMarket = (next: FeedView) => {
    setMarket(next);
    if (isWorldView(next) || isWorldView(market)) setSource(undefined);
    if (fieldViews.includes(next)) {
      setActiveSymbol(undefined);
      setWatchlistMode(false);
      setImportantOnly(false);
    }
    if (isWorldView(next) || market === 'global' || isWorldView(market)) setEventCategories([]);
  };
  const debouncedSearchInput = useDebounce(searchInput, 300);

  // Sync URL params when filters change.
  // NB: drive the URL ``q`` from the debounced value so we are not
  // rewriting history on every keystroke (Response principle — kill
  // latency). The actual list query is also keyed off the debounced
  // value, so the URL stays in lockstep with the rendered result set.
  useEffect(() => {
    const next: Record<string, string> = {};
    if (market !== 'all') next.market = market;
    if (dateRange?.[0]) next.from = dateRange[0].format('YYYY-MM-DD');
    if (dateRange?.[1]) next.to = dateRange[1].format('YYYY-MM-DD');
    if (language) next.language = language;
    if (source) next.source = source;
    if (activeSymbol && !watchlistMode) next.symbol = activeSymbol;
    if (debouncedSearchInput) next.q = debouncedSearchInput;
    if (watchlistMode) next.watchlist = '1';
    if (importantOnly) next.important = '1';
    if (eventCategories.length > 0) next.event_category = eventCategories.join(',');
    else if (market === 'global') next.event_category = 'all';
    if (new URLSearchParams(next).toString() !== searchParams.toString()) {
      setSearchParams(next, { replace: true });
    }
  }, [market, language, source, activeSymbol, debouncedSearchInput, watchlistMode, importantOnly, eventCategories, dateRange, searchParams, setSearchParams]);

  // Source list for the dropdown.
  const { data: sourceStats, isLoading: sourceStatsLoading } = useQuery({
    queryKey: ['news-source-stats'],
    queryFn: () => newsApi.sourceStats().then((r) => r.data),
    staleTime: 5 * 60_000,
  });

  const sourceOptions = useMemo(() => {
    const stats = sourceStats?.sources ?? [];
    return stats.map((s) => ({
      value: s.source,
      label: `${SOURCE_LABELS[s.source]?.label ?? s.source} (${s.total})`,
    }));
  }, [sourceStats]);

  // Avoid an unbounded archive scan for newly added languages and sparse desks.
  // Show the effective scope and allow any explicit dates to override it.
  const recentOnly = !dateRange?.[0] && !dateRange?.[1] && (
    fieldViews.includes(market) || market === 'sea_trade' || market === 'sea' || market === 'international' ||
    (language && !['zh', 'en', 'ja', 'ko'].includes(language))
  );
  const since = recentOnly ? dayjs().subtract(6, 'day').format('YYYY-MM-DD') : undefined;
  const fromDate = toIso(since ? dayjs(since) : dateRange?.[0], false);

  // Article list with infinite scroll.
  const {
    data,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage, isFetchNextPageError,
    isLoading,
    isError,
    refetch,
  } = useInfiniteQuery({
    // Distinct query keys so the watchlist and global feeds do not
    // share a cache entry — the watchlist result set changes the
    // moment the user adds/removes a favorite.
    queryKey: watchlistMode
      ? ['news-watchlist', market, language, source, dateRange, since, eventCategories, debouncedSearchInput, importantOnly]
      : ['news-list', market, language, source, dateRange, since, activeSymbol, debouncedSearchInput, importantOnly, eventCategories],
    initialPageParam: 1, staleTime: 60000, refetchOnWindowFocus: false,
    queryFn: ({ pageParam }) =>
      watchlistMode
        ? newsApi
            .watchlist({
              compact: true, q: debouncedSearchInput || undefined, importance_min: importantOnly ? 4 : undefined,
              language,
              market: market === 'all' ? undefined : market,
              source,
              from_date: fromDate,
              to_date: toIso(dateRange?.[1] ?? null, true),
              event_category: eventCategories.length > 0 ? eventCategories : undefined,
              page: pageParam,
              page_size: PAGE_SIZE,
            })
            .then((r) => r.data)
        : newsApi
            .list({
              compact:true, lookahead: true,
              language,
              market: market === 'all' ? undefined : market,
              symbol: activeSymbol,
              source,
              from_date: fromDate,
              to_date: toIso(dateRange?.[1] ?? null, true),
              q: debouncedSearchInput || undefined,
              importance_min: importantOnly ? 4 : undefined,
              event_category: eventCategories.length > 0 ? eventCategories : undefined,
              page: pageParam,
              page_size: PAGE_SIZE,
            })
            .then((r) => r.data),
    getNextPageParam: (last) =>
      last.page * last.page_size < last.total ? last.page + 1 : undefined,
  });

  // Watchlist metadata is only meaningful while watchlistMode is on.
  // We pull it out of the most recent page; if no pages have loaded
  // yet (initial load), the response falls back to undefined.
  const watchlistMeta = useMemo(() => {
    if (!watchlistMode) return null;
    const last = data?.pages?.[data.pages.length - 1] as
      | (NewsWatchlistResponse | undefined)
      | undefined;
    return last?.watchlist ?? null;
  }, [data, watchlistMode]);

  // Infinite-scroll via IntersectionObserver.
  // NOTE: avoid callback refs that return a cleanup function — React 18
  // warns about it and React 19 treats it as a cleanup, but our current
  // bundle is pinned to React 18 where the behaviour is inconsistent.
  const sentinelNodeRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const node = sentinelNodeRef.current;
    if (!node || !hasNextPage || isFetchingNextPage || isFetchNextPageError) return;
    const obs = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting && hasNextPage && !isFetchingNextPage) {
          fetchNextPage();
        }
      },
      { rootMargin: '200px' }
    );
    obs.observe(node);
    return () => obs.disconnect();
  }, [hasNextPage, isFetchingNextPage, isFetchNextPageError, fetchNextPage]);

  const loaded = useMemo(() => {
    const seen = new Set<number>();
    return (data?.pages ?? [])
      .flatMap((p) => p?.items ?? [])
      .filter((a): a is NewsArticle => a != null && typeof a === 'object')
      .filter(a => {
        if (seen.has(a.id)) return false;
        seen.add(a.id);
        return true;
      });
  }, [data]);

  const {articles, groups} = useMemo(()=>groupHeadlines(loaded),[loaded]);
  // Count only de-duplicated articles already on screen, never all-time source stats.
  const sourcesInView = useMemo(() => {
    const counters = new Map<string, { count: number; rated: number }>();
    for (const article of articles) {
      if (!article.source) continue;
      const stats = counters.get(article.source) ?? { count: 0, rated: 0 };
      stats.count++;
      if (!leadOnly(article) && article.importance != null) stats.rated++;
      counters.set(article.source, stats);
    }
    return Array.from(counters).sort((a, b) => b[1].count - a[1].count).slice(0, 8);
  }, [articles]);

  // Aggregate top-10 symbols by importance-weighted sentiment for sidebar.
  const hotSymbols = useMemo(() => {
    const bucket = new Map<
      string,
      {
        count: number;
        weighted: number;
        scoreSum: number;
        positive: number;
        negative: number;
        neutral: number;
        name: string | null;
        name_zh: string | null;
      }
    >();
    for (const a of articles) {
      if (leadOnly(a)) continue;
      const symbols = a.symbols ?? [];
      for (const s of symbols) {
        if (!s) continue;
        const cur = bucket.get(s.symbol) ?? {
          count: 0,
          weighted: 0,
          scoreSum: 0,
          positive: 0,
          negative: 0,
          neutral: 0,
          name: s.name ?? null,
          name_zh: s.name_zh ?? null,
        };
        cur.count += 1;
        const w = a.importance ?? 3;
        if (a.sentiment_score != null) {
          cur.weighted += w;
          cur.scoreSum += normalizeSentimentScore(a.sentiment_score) * w;
        }
        if (a.sentiment_label === 'positive') cur.positive += 1;
        else if (a.sentiment_label === 'negative') cur.negative += 1;
        else if (a.sentiment_label === 'neutral') cur.neutral += 1;
        bucket.set(s.symbol, cur);
      }
    }
    return Array.from(bucket.entries())
      .map(([symbol, v]) => {
        const score = v.weighted > 0 ? v.scoreSum / v.weighted : null;
        let label: SentimentLabel | null = null;
        if (score != null) {
          if (score > 0.2) label = 'positive';
          else if (score < -0.2) label = 'negative';
          else label = 'neutral';
        }
        return { symbol, name: v.name, name_zh: v.name_zh, count: v.count, score, label };
      })
      .filter((r) => r.count > 0)
      .sort((a, b) => b.count - a.count)
      .slice(0, 10);
  }, [articles]);

  const reader = useInlineNews('feed:' + searchParams.toString(), articles.length > 0);
  const preview = useQuery({
    queryKey: ['news-detail', reader.selected],
    queryFn: async () => (await newsApi.get(reader.selected!)).data,
    enabled: reader.selected != null && articles.some(item => item.id === reader.selected),
    staleTime: 60000, retry:false, refetchOnWindowFocus:false,
  });

  const handlePickSymbol = (sym: string) => {
    setWatchlistMode(false);
    setActiveSymbol(sym);
    document.querySelector('.wire-tools')?.scrollIntoView?.({block:'start'});
    message.info(`已筛选标的: ${sym}`);
  };

  const lastPage = data?.pages[data.pages.length - 1];
  const totalLabel = watchlistMode && watchlistMeta
    ? `自选标的 ${watchlistMeta.symbols.length} 个 · 相关资讯 ${watchlistMeta.total_articles} 条`
    : lastPage?.total_is_lower_bound ? '按时间排序 · 还有更多' : `共 ${lastPage?.total ?? '—'} 条`;

  // Active filter count for the mobile 筛选 badge (P3).
  const activeFilterCount =
    (market !== 'all' ? 1 : 0) +
    (language ? 1 : 0) +
    (source ? 1 : 0) +
    (activeSymbol ? 1 : 0) +
    (debouncedSearchInput ? 1 : 0) +
    (watchlistMode ? 1 : 0) +
    (importantOnly ? 1 : 0) +
    (dateRange?.[0] || dateRange?.[1] ? 1 : 0) +
    eventCategories.length;

  const handleResetFilters = () => {
    setMarket('all');
    setLanguage(undefined);
    setSource(undefined);
    setSearchInput('');
    setActiveSymbol(undefined);
    setWatchlistMode(false);
    setImportantOnly(false);
    setEventCategories([]);
    setDateRange(null);
  };

  // Shared filter controls — inside FilterToolbar on desktop, inside
  // the BottomSheet on mobile. Kept as JSX elements (not closure
  // components) so input focus survives re-renders.
  const filterControls = (
    <>
        <Segmented
          value={isWorldView(market) ? 'world' : market}
          onChange={(v) => handleSetMarket(v as FeedView)}
          options={market === 'global' ? MARKET_OPTIONS.map(o => o.value === 'world' ? {label: '全球宏观', value: 'global'} : o) : MARKET_OPTIONS}
          className="news-market-segmented"
        />
        <Select
          allowClear
          placeholder="来源"
          loading={sourceStatsLoading}
          value={source}
          onChange={(v) => setSource(v)}
          options={sourceOptions}
          // 2026-08-03：来源标签形如「华尔街日报 (1,234)」，原先 Select
          // 无宽度约束收缩到占位符宽度，下拉项全部截断成「新…/yah…」。
          // minWidth 撑开输入框 + popupMatchSelectWidth=false 让下拉面板
          // 按内容自适应；800+ 源加 showSearch 直接输入过滤。
          style={{ minWidth: 160 }}
          popupMatchSelectWidth={false}
          showSearch
          optionFilterProp="label"
        />
        <Select
          aria-label="原文语言"
          placeholder="原文语言"
          className="wire-language"
          allowClear
          value={language}
          onChange={setLanguage}
          options={languageOptions}
        />
        <RangePicker
          value={dateRange}
          onChange={(v) => setDateRange(v as [Dayjs | null, Dayjs | null] | null)}
          allowEmpty={[true, true]}
        />
        {activeSymbol && (
          <Tag
            closable
            onClose={() => setActiveSymbol(undefined)}
            color="accent"
          >
            标的: {activeSymbol}
          </Tag>
        )}
    </>
  );

  const politicalChips = (
    <>
      {/* Political / macro event category chips (K12 addition).
          Multi-select: clicking toggles a category in/out of the
          filter set. The active set is persisted into the URL so
          the view is shareable. */}
      <div className="news-political-chips ad-flex ad-flex-wrap ad-gap-2 ad-mb-3">
        <span className="ad-text-small ad-text-tertiary ad-self-center ad-mr-1 news-political-chips__label">
          事件类型
        </span>
        {POLITICAL_CATEGORIES.map((c) => {
          const checked = eventCategories.includes(c.value);
          return (
            <Tag.CheckableTag
              key={c.value}
              checked={checked}
              onChange={(next) => {
                setEventCategories((prev) =>
                  next
                    ? Array.from(new Set([...prev, c.value]))
                    : prev.filter((v) => v !== c.value),
                );
              }}
              className={`news-political-chip news-political-chip--${c.value} ${checked ? 'news-political-chip--active' : ''}`}
            >
              {c.label}
            </Tag.CheckableTag>
          );
        })}
        <Select mode="multiple" aria-label="更多事件类型" placeholder="更多事件类型" allowClear
          style={{minWidth:155,maxWidth:'100%'}} maxTagCount={2} popupMatchSelectWidth={205}
          value={eventCategories.filter(v=>!POLITICAL_CATEGORIES.some(c=>c.value===v))}
          onChange={(more:string[])=>setEventCategories([...eventCategories.filter(v=>POLITICAL_CATEGORIES.some(c=>c.value===v)),...more])}
          options={Object.entries(EVENT_CATEGORY_LABELS).filter(([k])=>!POLITICAL_CATEGORIES.some(c=>c.value===k)).map(([value,label])=>({value,label}))}/>
        {eventCategories.length > 0 && (
          <Tag.CheckableTag
            checked={false}
            onChange={() => setEventCategories([])}
            className="news-political-chip news-political-chip--clear"
          >
            清除
          </Tag.CheckableTag>
        )}
      </div>
    </>
  );

  return (
    <PageShell maxWidth="full" className="market-news">
      <header className="wire-tools">
        <div className="wire-switch">
          <h1>最新资讯</h1>
          <Input allowClear prefix={<SearchOutlined />} placeholder="搜索标题、摘要或原文" aria-label="搜索资讯"
            value={searchInput} maxLength={200} onChange={e => setSearchInput(e.target.value)} />
          <Button disabled={fieldViews.includes(market)} aria-pressed={watchlistMode} type={watchlistMode ? 'primary' : 'default'} onClick={() => {
            setWatchlistMode(!watchlistMode);setActiveSymbol(undefined);
          }}>我的自选</Button>
          <Button disabled={fieldViews.includes(market)} aria-pressed={importantOnly} type={importantOnly ? 'primary' : 'default'} onClick={() => setImportantOnly(!importantOnly)}>重要度 ≥ 4</Button>
          {isMobile && <FilterSheetButton activeCount={activeFilterCount} onReset={handleResetFilters}>
            {filterControls}{!fieldViews.includes(market) && politicalChips}
          </FilterSheetButton>}
        </div>
        {!isMobile && <><div className="wire-filters">{filterControls}</div>{!fieldViews.includes(market) && politicalChips}</>}
        {isWorldView(market) && <section className="wire-desks" aria-label="全球观察范围">
          {([['视角',[WORLD_VIEWS[10],...WORLD_VIEWS.slice(0,4)]],['地区',WORLD_VIEWS.slice(4,10)],['专题',WORLD_VIEWS.slice(11)]] as const)
            .map(([group,views])=><div className="wire-focus" role="group" aria-label={group==='视角'?'报道视角':group} key={group}>
              <small>{group}</small>
              {views.map(view=><button key={view.value} type="button" aria-pressed={market===view.value}
                onClick={()=>handleSetMarket(view.value)}>{view.label}</button>)}
            </div>)}
          {market==='open' && <span>不按题材、评分或标的筛选。按来源轮流展示截至所选结束时间前 24 小时的最近 15,000 条，组内按时间排序。</span>}
          {fieldViews.includes(market) && market!=='open' && <Discovery market={market} selected={source} choose={setSource}/>}
          <Link to="/digest?view=radar">商业机会雷达 →</Link>
          {fieldViews.includes(market) && market!=='open' && <span>{market === 'opinion' ? 'Medium 主题订阅 · 作者个人观点，可能需要会员阅读。' : '按来源栏目筛选 · 仅收录原题和链接，未补录往期内容。'} <Link to="/digest?view=experts">查看跨领域跟踪 →</Link></span>}
          {market === 'international' && <span>按国际栏目选取，同一媒体的多语种版本可能同源。</span>}
          {market === 'sea' && <span>按媒体选取，含当地和国际报道。可按原文语言继续筛选。</span>}
          {market === 'sea_trade' && <span>原题提及中国、经贸活动和东南亚地区，或当地财经原题指明对华进出口方向。主体及项目阶段待核。</span>}
          {(market === 'sea' || market === 'sea_trade') && <nav aria-label="东南亚官方核对入口">
            <span>查一手资料 ↗</span>
            <a target="_blank" rel="noopener noreferrer" href="https://moit.gov.vn/tin-tuc/thi-truong-nuoc-ngoai">越南工贸部</a>
            <a target="_blank" rel="noopener noreferrer" href="https://satudata.kemendag.go.id/data-informasi/perdagangan-luar-negeri/ekspor-non-migas-negara">印尼出口目的地</a>
            <a target="_blank" rel="noopener noreferrer" href="https://www.boi.go.th/th/index/">泰国投资促进委员会</a>
            <a target="_blank" rel="noopener noreferrer" href="https://open.dosm.gov.my/ms-MY/dashboard/external-trade">马来西亚外贸统计</a>
          </nav>}
        </section>}
        <div className="wire-state">
          {since && <span>近 7 天 · 可自选日期</span>}
          <span>{totalLabel}</span>
          {!!articles.length && <span>最新 {formatDateTimeCompact(articles[0].published_at)} · 已加载 {articles.length} 条 · 已评级 {articles.filter(a=>!leadOnly(a) && a.importance!=null).length} 条</span>}
          {market === 'world' && <span>国际新闻栏目 · 宏观来源 · 政策事件{!eventCategories.length && !importantOnly && ' · 含未评级稿'}</span>}
          {language && <Tag closable onClose={() => setLanguage(undefined)}>
            原文 · {sourceLanguage(language)}（按来源标注）
          </Tag>}
          {importantOnly && <span>未评级新稿不在结果内</span>}
          {sourceStatsLoading === false && !sourceStats && <span>来源目录暂不可用</span>}
          {isMobile && source && <span>{SOURCE_LABELS[source]?.label || source}</span>}
          {isMobile && activeSymbol && <span>{activeSymbol}</span>}
          {eventCategories.map(cat => !POLITICAL_CATEGORIES.some(c=>c.value===cat) || isMobile ?
            <Tag closable key={cat} onClose={()=>setEventCategories(eventCategories.filter(v=>v!==cat))}><EventCategoryTag value={cat}/></Tag> : null)}
          {activeFilterCount > 0 && <Button type="link" size="small" onClick={handleResetFilters}>重置筛选</Button>}
          <Link to={'/sentiment' + (activeSymbol ? '?tab=instrument&code=' + encodeURIComponent(activeSymbol) : '')}>情绪样本 →</Link>
        </div>
        <Replay source={source} query={debouncedSearchInput} />
      </header>
      <div className={hotSymbols.length ? 'wire-layout' : 'wire-layout wire-single'}>
        {/* Feed */}
        <div className="ad-news-feed">
          {isError && !articles.length ? (
            /* N1（2026-08-03）：加载失败给出明确的重试出口，
               不再只能整页刷新。2026-10-25 收敛到统一 ErrorState。 */
            <ErrorState
              title="加载失败，请稍后重试"
              description="网络异常或服务暂不可用，请稍后再试"
              onRetry={() => refetch()}
            />
          ) : isLoading ? (
            <div className="ad-p-5">
              <LoadingBlock size="lg" />
            </div>
          ) : articles.length === 0 ? (
            <EmptyState
              title="暂无符合筛选条件的资讯"
              description={market === 'sea_trade' ? '没有符合地区和经贸条件的原题，可调整日期或切换到东南亚媒体。' : '尝试调整上方筛选条件、清空关键词或切换市场'}
            />
          ) : (
            <>
              {articles.map((a,index) => {
                const date = formatDateTime(a.published_at, 'YYYY-MM-DD','时间未知');
                const first = index === 0 || date !== formatDateTime(articles[index-1].published_at, 'YYYY-MM-DD', '时间未知');
                const open = reader.selected === a.id;
                const lead = leadOnly(a);
                return <div key={a.id}>
                  {first && <h2 className="wire-date">{date} 北京时间</h2>}
                  <article className="wire-item" data-expanded={open} id={'headline-' + a.id}>
                    <div className="wire-time">
                      <time dateTime={a.published_at}>{formatDateTime(a.published_at,'HH:mm','—')}</time>
                      <span data-important={!lead && (a.importance ?? 0) >= 4}>{lead ? '仅线索' : a.evidence_status === 'flash' && !a.importance ? '快讯' : a.importance ? '重要度 '+a.importance : a.evidence_reason === 'stale_analysis' ? '待复核' : '未评级'}</span>
                    </div>
                    <div>
                      <button type="button" className="wire-head" {...reader.trigger(a.id)}
                        onKeyDown={e=>{if (open && e.key === 'Escape') reader.toggle(a.id);}}
                        onClick={() => reader.toggle(a.id)}>
                        <span dir="auto">{a.title_zh || a.title}</span><span aria-hidden="true" className="wire-chevron" />
                      </button>
                      {market === 'sea_trade' && a.title_zh && a.title_zh !== a.title && <p><small>原题</small> {a.title}</p>}
                      <RelatedHeadlines item={a} others={groups.get(a.id)} />
                      {!lead && a.summary_zh && a.summary_zh !== (a.title_zh || a.title) && <p><small>AI 摘要</small> {a.summary_zh}</p>}
                      <div className="wire-meta">
                        {a.evidence_status === 'flash' && a.importance && <span>快讯</span>}
                        {lead && !a.link_only && !open && <span>{leadReason(a)}</span>}
                        <button type="button" onClick={() => setSource(a.source)}>{SOURCE_LABELS[a.source]?.label || a.source}</button>
                        {a.source.startsWith('global_medium_') ? <span>作者观点 · {a.author || '未署名'}</span> : a.link_only ? '行业与媒体原文索引' : !isWorldView(market) && MARKET_BADGE[a.market]?.label}
                        <span title="原文语言，按来源标注">{sourceLanguage(a.language)}</span>
                        {a.event_category && <button type="button" onClick={() => setEventCategories([a.event_category!])}><EventCategoryTag value={a.event_category}/></button>}
                        {!lead && a.sentiment_label && <span style={{color:SENTIMENT_COLORS[a.sentiment_label]}}>{SENTIMENT_LABELS[a.sentiment_label]}</span>}
                        {a.symbols?.slice(0,3).map(s=><button key={s.symbol} onClick={() => handlePickSymbol(s.symbol)}>{s.name_zh || s.symbol}</button>)}
                        {!open && <Link to={'/news/'+a.id} state={{fromList:'/news'}} onClick={()=>reader.remember(a.id)}>{a.link_only ? '出处与原文' : '站内详情'} →</Link>}
                      </div>
                    </div>
                    {open && <NewsPreview {...reader.panel(a.id)} article={preview.data ?? a}
                      loading={preview.isLoading} failed={preview.isError} />}
                  </article>
                </div>;
              })}
              <div
                ref={sentinelNodeRef}
                className="ad-news-sentinel"
              >
                {isFetchNextPageError ? <Button onClick={() => void fetchNextPage()}>继续加载失败，点击重试</Button> : isFetchingNextPage ? (
                  <Spin />
                ) : hasNextPage ? (
                  '加载更多…'
                ) : (
                  <span className="ad-text-small">— 已加载全部 —</span>
                )}
              </div>
            </>
          )}
        </div>

        {!!sourcesInView.length && (
          <aside className="wire-sources" aria-label="已加载资讯的来源分布">
            <h2>来源分布</h2>
            <div><span>已加载 · 最多 8 个来源</span><span>条数</span><span>已评级</span></div>
            {sourcesInView.map(([key, counts]) => (
              <button key={key} type="button" aria-pressed={source === key}
                onClick={() => {
                  setSource(source === key ? undefined : key);
                  document.querySelector('.wire-tools')?.scrollIntoView?.({block:'start'});
                }}>
                <span>{SOURCE_LABELS[key]?.label || key}</span>
                <b>{counts.count}</b><span>{counts.rated}</span>
              </button>
            ))}
            <p className="wire-help">{source ? '再次点击已选来源，清除来源筛选。' : '点击来源筛选，统计随列表加载更新。'}</p>
          </aside>
        )}
        {hotSymbols.length > 0 && <div className="dashboard-side-stack">
          <HotSymbolSidebar
            data={hotSymbols}
            loading={isLoading}
            onPickSymbol={handlePickSymbol}
          />
          <p className="wire-help">按已加载资讯的提及次数排列。情绪分仅统计有分值的文章，按重要度加权。点击标的筛选。</p>
        </div>}
      </div>

    </PageShell>
  );
}
