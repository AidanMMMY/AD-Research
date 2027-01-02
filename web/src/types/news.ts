/**
 * News & Sentiment shared types (mirrors `web/src/api/news.ts`).
 *
 * These types are the single source of truth for any component that
 * consumes the news / sentiment endpoints. Keep them in sync with the
 * backend Pydantic schemas in `app/schemas/news*.py`.
 */

/** Market segment identifier.
 *
 *  ``global`` is a frontend-only sentinel introduced in M22-2 (2026-07-04)
 *  to represent "all markets combined" — it is mapped on the backend
 *  to a union of the concrete markets (``cn_a``, ``us``, ``crypto`` and
 *  any legacy bucket the collector has ever written).
 */
export type NewsMarket = 'cn_a' | 'us' | 'crypto' | 'global' | 'macro';

/** Sentiment label output by the LLM processor. */
export type SentimentLabel = 'negative' | 'neutral' | 'positive';

/** Importance bucket (1 = informational, 5 = market-moving). */
export type ImportanceLevel = 1 | 2 | 3 | 4 | 5;

/** A symbol mentioned by a news article. */
export interface NewsSymbol {
  symbol: string;
  market?: string | null;
  /** How the symbol was matched (e.g. ``ticker``, ``name``, ``alias``). */
  match_type?: string | null;
  /** Instrument display name (cached from ``etf_info``). */
  name?: string | null;
  /** Chinese display name (cached from ``etf_info``). */
  name_zh?: string | null;
}

/** Per-article engagement metrics (likes / shares / …). */
export interface NewsEngagement {
  likes?: number;
  comments?: number;
  shares?: number;
  views?: number;
  [key: string]: number | undefined;
}

/** A single news article surfaced by the news collector. */
export interface NewsArticle {
  content_quality?: string | null;
  evidence_status?: 'lead_only' | 'article' | 'flash';
  evidence_reason?: string | null;
  duplicate_of?: number | null;
  link_only?: boolean;
  can_translate?: boolean;
  translation_restricted?: boolean;
  id: number;
  /** Source identifier, e.g. ``xinhua``, ``xueqiu``, ``reddit``… */
  source: string;
  url: string;
  market: NewsMarket;
  language: string | null;
  title: string;
  /**
   * AI-generated Chinese title translation. Auto-filled at ingestion
   * for non-Chinese sources (``null`` until the pipeline reaches the
   * row, and always ``null`` for Chinese sources). Render
   * ``title_zh ?? title``; when ``title_zh`` exists, surface the
   * original ``title`` as a subtitle / tooltip.
   */
  title_zh?: string | null;
  /**
   * AI one-sentence Chinese summary (方向 D, 2026-07-29). Filled by the
   * ``news_summarize_10m`` drain job for ≥3-importance articles, all
   * languages; ``null`` until the job reaches the row. Render as a
   * single-line digest under the title when present.
   */
  summary_zh?: string | null;
  /** Intro/excerpt handed over by the crawler (RSS blurb, selftext…). */
  body: string | null;
  /** RSS summary; currently the same text as ``body`` in the API payload. */
  summary: string | null;
  author: string | null;
  published_at: string;
  fetched_at: string;
  engagement: NewsEngagement;
  /** Normalized score in ``[-1, 1]`` if processed by the LLM. */
  sentiment_score: number | null;
  sentiment_label: SentimentLabel | null;
  /** Confidence of the LLM sentiment call, in ``[0, 1]``. */
  sentiment_confidence: number | null;
  /** Optional list of driver phrases extracted by the LLM. */
  sentiment_drivers: string[] | null;
  event_category: string | null;
  importance: ImportanceLevel | null;
  symbols: NewsSymbol[];
  /**
   * Cleaned full body stored locally. Fetched at ingestion time
   * (trafilatura → Jina Reader → LLM fallback) and re-fetched on demand
   * via the ``fetch-content`` endpoint. ``null`` when never loaded.
   */
  full_content: string | null;
  /** ISO timestamp of the last successful body fetch (cache TTL anchor). */
  full_content_fetched_at: string | null;
  /** Cached Chinese translation (DeepSeek). Populated only for English articles. */
  translated_zh: string | null;
  /** ISO timestamp of the last successful DeepSeek translation. */
  translation_generated_at: string | null;
  /**
   * AI-cleanup observability (M22-3, 2026-07-05).
   *
   * - ``"cleaned"``  — DeepSeek call succeeded; ``full_content`` is the cleaned body.
   * - ``"skipped"``  — DeepSeek was unconfigured; ``full_content`` is raw Jina Markdown.
   * - ``"failed"``   — DeepSeek raised; ``full_content`` is raw Jina Markdown.
   * - ``"not_attempted"`` — reserved for a future batch path.
   * - ``null``       — scheduler never reached this article. The detail page
   *                    renders the yellow "尚未抓取正文" banner in this case.
   */
  ai_cleanup_status: 'cleaned' | 'skipped' | 'failed' | 'not_attempted' | null;
  /** ISO timestamp of the last AI-cleanup attempt (``null`` if never tried). */
  ai_cleaned_at: string | null;
  /**
   * 当前用户的收藏状态（学习中心 P1, 2026-08-02）。只有挂了
   * ``user_article_state`` LEFT JOIN 的端点（``/learning/feed``、
   * ``/learning/bookmarks``）会返回；``/news`` 端点不含此字段，
   * 所以是 optional——消费方用 ``?? false``。
   */
  bookmarked?: boolean;
  /**
   * 当前用户的已读状态（同上）。已读文章在知识库语境下标题降透明度。
   */
  read?: boolean;
  /**
   * 源级默认难度（学习中心 P2, 2026-08-02）。来自 ``news_source_meta``
   * JOIN，只有 ``/learning/*`` 端点返回；``null`` = 混合/不确定，
   * 消费方不渲染标签。
   */
  difficulty_default?: 'beginner' | 'advanced' | null;
}

/** Response shape for ``POST /news/{id}/fetch-content``. */
export interface NewsFetchContentResponse {
  success: boolean;
  /** Cached Markdown body, or a fallback to the intro on failure. */
  content: string | null;
  full_content_fetched_at?: string | null;
  ai_cleanup_status?: NewsArticle['ai_cleanup_status'];
  cached: boolean;
  error: string | null;
}

/** Response shape for ``POST /news/{id}/translate``. */
export interface NewsTranslateResponse {
  /** The Chinese translation (Markdown). May equal the cached value. */
  translation: string;
  /** True if we returned a previously-stored row (no LLM call). */
  cached: boolean;
  /** Tokens consumed by the LLM call; null on cache hit or no-usage response. */
  tokens_used: number | null;
  /** ISO timestamp of the translation (cache anchor). */
  generated_at: string | null;
  /** Source language code as stored on the article. */
  source_language: string;
  /** Target language code, e.g. ``zh``. */
  target_language: string;
}

/** Paginated list response. */
export interface NewsListResponse {
  total_is_lower_bound?: boolean;
  items: NewsArticle[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}

/** List query parameters. */
export interface NewsListParams {
  lookahead?: boolean;
  compact?: boolean;
  language?: string;
  market?: NewsMarket | string;
  symbol?: string;
  source?: string;
  from_date?: string;
  to_date?: string;
  /** Full-text search query (best-effort, server-side). */
  q?: string;
  page?: number;
  page_size?: number;
  importance_min?: ImportanceLevel;
  /**
   * Filter by one or more ``event_category`` values. The backend
   * accepts a list (``?event_category=geopolitics&event_category=central_bank``)
   * — repeat the query parameter to OR multiple categories together.
   *
   * Allowed values mirror the LLM prompt in
   * ``app/services/news/sentiment/prompts.py``:
   * earnings|m&a|product|macro|regulation|guidance|analyst|legal|rumor
   * |geopolitics|central_bank|election|trade_war|sanction|other
   */
  event_category?: string[];
}

/** Watchlist-scoped metadata returned by /news/watchlist. */
export interface NewsWatchlistMeta {
  /** All favorite instrument codes the user has on file. */
  symbols: string[];
  /** How many of those symbols have at least one matching article. */
  symbols_with_news: number;
  /** Total matching articles across all pages. */
  total_articles: number;
}

/** Response shape for /news/watchlist — same as ``NewsListResponse``
 *  plus a ``watchlist`` metadata block. */
export interface NewsWatchlistResponse extends NewsListResponse {
  watchlist: NewsWatchlistMeta;
}

/** Query parameters for the watchlist-scoped list endpoint.
 *  Note: ``symbol`` is intentionally absent — the symbol set comes from
 *  the user's favorites on the server side. */
export interface NewsWatchlistParams {
  compact?: boolean;
  q?: string;
  importance_min?: number;
  language?: string;
  market?: NewsMarket | string;
  source?: string;
  from_date?: string;
  to_date?: string;
  page?: number;
  page_size?: number;
  event_category?: string[];
}

/** Per-source count summary returned by `/news/stats/sources`. */
export interface NewsSourceStat {
  source: string;
  total: number;
  last_7d: number;
  last_24h: number;
}

/** Last etl_log row for a single news source. */
export interface NewsSourceLatestEtl {
  status: string;
  records: number | null;
  error_msg: string | null;
  finished_at: string | null;
  started_at: string | null;
}

/** Per-source diagnostics row returned by /news/health. */
export interface NewsSourceHealth {
  source: string;
  job_id: string | null;
  total: number;
  last_24h: number;
  last_published_at: string | null;
  last_fetched_at: string | null;
  latest_etl: NewsSourceLatestEtl | null;
}

/** APScheduler job snapshot entry. */
export interface NewsSchedulerJob {
  id: string;
  name: string;
  next_run_time: string | null;
}

/** Status of a single news / sentiment worker job. */
export interface NewsWorkerStatus {
  name: string;
  label: string;
  schedule: string;
  last_run: string | null;
  last_status: 'success' | 'failed' | 'running' | 'partial' | 'skipped' | 'never_run' | 'unknown';
  source_mapped?: boolean;
  last_reason?: string | null;
  last_fetched?: number | null;
  translation_60m?: {
    completed: number;
    written: number;
    unknown_counts: number;
    failed: number;
    rejected: number;
    skipped: number;
    cooldown: number;
    busy: number;
    last_write_at: string | null;
  } | null;
  last_yahoo?: {
    attempted: number;
    errors: number;
    deferred: number;
    http_status: number;
    cooldown_seconds: number;
    fallback_missing: number;
    fallback_attempted: number;
    fallback_errors: number;
    fallback_articles: number;
    rejected_items: number;
    state_error: number;
  } | null;
  last_feeds?: { attempted: number; errors: number; deferred: number } | null;
  last_records: number | null;
  last_error: string | null;
  articles_24h: number;
}

export interface ReadingCounts {
  seen: number;
  articles: number;
  briefs: number;
  leads: number;
  foreign: number;
  translated: number;
}

/** Full response shape of /news/health. */
export interface NewsHealthResponse {
  reading_review?: {
    archive_counts?: Record<string, number>;
    batch?: number;
    exhausted?: boolean;
    quality?: {
      trend: Array<ReadingCounts & { at: string }>;
      sources: Array<ReadingCounts & {
        source: string; prior: ReadingCounts | null; reason: string | null; reason_count: number;
      }>;
    };
    backlog?: Array<{source:string; reason:string; count:number; sample_id:number | null; action:string;
      first_seen:string; last_seen:string}>;
    at:string; scanned:number; sample:number; counts:Record<string,number>;
    affected:number; held:number; last_suggestion?:{source:string; hint:string; at:string}|null} | null;
  as_of: string;
  scheduler_running: boolean;
  scheduler_jobs: NewsSchedulerJob[];
  scheduler_total_jobs: number;
  sources: NewsSourceHealth[];
  /**
   * M22-4 (2026-07-18) worker health grid — one row per news / sentiment
   * scheduler job.  Mirrors the diagnostics shown on the NewsHealth page.
   */
  workers: NewsWorkerStatus[];
  /**
   * M22-3 (2026-07-05) AI-cleanup observability — breakdown of the
   * last 24 hours of ``news_article`` rows whose
   * ``ai_cleaned_at`` is within the window.
   */
  ai_cleanup_24h: {
    /** Total rows the scheduler reached in the last 24h. */
    total: number;
    /** Rows whose AI cleanup actually ran (DeepSeek returned a body). */
    cleaned: number;
    /** Rows where DeepSeek was unconfigured (``skipped``). */
    skipped: number;
    /** Rows where DeepSeek raised or returned a too-short body. */
    failed: number;
    /** cleaned / (cleaned + failed) * 100, 1 decimal place. */
    cleaned_pct: number;
    /** Threshold below which the dashboard flips the alert card on. */
    alert_threshold_pct: number;
    /** Convenience flag — ``cleaned_pct < alert_threshold_pct``. */
    alert: boolean;
  };
}

/** A single event-driven signal returned by ``/news/event-signals``. */
export interface EventSignal {
  id: number;
  title: string;
  /** AI Chinese title translation (auto-filled at ingestion; null for Chinese sources). */
  title_zh?: string | null;
  source: string;
  url: string;
  market: NewsMarket;
  event_category: string;
  importance: ImportanceLevel;
  sentiment_score: number | null;
  sentiment_label: SentimentLabel | 'bullish' | 'bearish' | null;
  published_at: string;
  summary: string | null;
  summary_zh?: string | null;
  link_only?: boolean;
  symbols: NewsSymbol[];
  signal_direction: 'bullish' | 'bearish' | 'neutral' | 'unknown';
  signal_strength: number;
}

/** Query parameters for ``GET /news/event-signals``. */
export interface EventSignalsParams {
  days?: number;
  market?: NewsMarket | string;
  category?: string[];
  event_category?: string[];
  importance_min?: number;
  limit?: number;
}

/** Response shape for ``GET /news/event-signals``. */
export interface EventSignalsResponse {
  items: EventSignal[];
  has_more?: boolean;
  as_of?: string;
}

/** Theme weight in retail sentiment aggregation. */
export interface RetailTheme {
  theme: string;
  percentage: number;
}

/** Aggregated retail-sentiment output. */
export interface RetailSentiment {
  /** Overall sentiment score in ``[-1, 1]``. */
  overall: number;
  bull_bear_ratio: { bull: number; bear: number };
  main_themes: RetailTheme[];
  /** Controversy index, ``[0, 1]`` (higher = more disagreement). */
  controversy: number;
  /** LLM-generated summary of retail discussion. */
  summary: string;
}

/**
 * Per-symbol sentiment aggregate returned by ``GET /research/sentiment-data/aggregate``.
 */
export interface SentimentAggregateItem {
  symbol: string;
  /** Backend alias used by the research API; mapped to ``symbol`` if needed. */
  instrument_code?: string | null;
  name?: string | null;
  name_zh?: string | null;
  market?: string | null;
  /** Average sentiment score in ``[-1, 1]``. */
  avg_score: number;
  /** Overall sentiment label derived from ``avg_score``. */
  label: SentimentLabel;
  /** Number of contributing records. */
  count: number;
  /** Count of positive-labeled records. */
  bull: number;
  /** Count of negative-labeled records. */
  bear: number;
  /** Count of neutral-labeled records. */
  neutral: number;
  /** Daily average scores over the requested window (oldest -> newest). */
  sparkline: number[];
  /** Local trading research clock (Beijing), missing observations remain null. */
  daily_scores?: [day: string, average: number | null, count: number][];
  /** Title of the most recent record. */
  latest_title?: string | null;
  /** ``news_article.id`` of the most recent record, when available. */
  latest_id?: number | null;
  /** Direct URL of the most recent record, when available. */
  latest_url?: string | null;
  /** ISO timestamp of the most recent record. */
  latest_published_at?: string | null;
}

/** Alias for consumers that expect the older name. */
export type EventSignalListResponse = EventSignalsResponse;
