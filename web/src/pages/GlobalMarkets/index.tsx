/**
 * Global Markets page — covers overseas indices, US Treasury yields,
 * USD index, COMEX commodities and VIX.
 *
 * Data sources (Phase 5d, 2026-07-07):
 *  - FRED (region=us | global): US yields, DXY, USDJPY, Brent, WTI, SP500, Nasdaq, Dow.
 *  - yfinance (region=global, source=yfinance): Hang Seng, Nikkei 225,
 *    DAX, FTSE 100, CAC 40, ASX 200, KOSPI, TWSE, NIFTY 50, SENSEX.
 *  - akshare (region=global, source=akshare): 上证综指, 深证成指, 沪深300.
 *
 * Backed by `/macro/latest?region=global` and
 * `/macro/indicators/{code}`; both transparently serve any code
 * stored in the macro_indicator table, so the same React Query
 * pipeline powers FRED + yfinance + akshare rows.
 *
 * See docs/dev-notes/20260704-global-markets-roadmap.md.
 */

import { useMemo, useState, type CSSProperties } from 'react';
import './styles.css';
import '../market-lens.css';
import QuoteMove from '@/components/QuoteMove';
import { Link, useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { useChartMotion } from '@/hooks/useChartMotion';
import { Table, Tag, Tooltip, Typography } from 'antd';
import { ArrowUpOutlined, ArrowDownOutlined, MinusOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import ErrorState from '@/components/ErrorState';
import LoadingBlock from '@/components/LoadingBlock';
import Sparkline from '@/components/Sparkline';
import ReturnTagPct from '@/components/ReturnTagPct';
import LastUpdated from '@/components/LastUpdated';
import HelpTrigger from '@/components/HelpTrigger';
import ThemeTag from '@/components/ThemeTag';
import { newsApi } from '@/api/news';
import type { NewsArticle } from '@/types/news';
import { useAIHelp } from '@/hooks/useAIHelp';
import {
  buildGlobalMarketsContext,
  type NewsArticleSummary,
} from '@/utils/helpContext';
import { getQuickQuestions } from '@/utils/helpPrompts';
import { clickableProps } from '@/utils/a11y';
import {
  useMacroLatest,
  macroApi,
  type MacroIndicatorSeries,
  type MacroLatestItem,
} from '@/api/macro';

/**
 * GlobalMarkets keeps two page-local deltas on top of the shared
 * `.adx-motion` layer (see useChartMotion):
 *  - a bouncier overshoot spring (applied via the `--adx-spring` inline var
 *    on the wrapper below), and
 *  - a slightly deeper press (scale 0.98 + bg tint) on buttons and the
 *    news-events list rows.
 */
const GM_MOTION_OVERRIDES = `
.gm-motion .ant-btn:active,
.gm-motion .ad-news-events-list__item:active {
  transform: scale(0.98);
  background-color: var(--bg-active);
}
@media (prefers-reduced-motion: reduce) {
  .gm-motion .ant-btn:active,
  .gm-motion .ad-news-events-list__item:active {
    transform: none;
  }
}
`;

/** Overshoot spring override for this page (bouncier than the default). */
const GM_MOTION_STYLE = {
  ['--adx-spring']: 'cubic-bezier(0.5, 1.6, 0.3, 1)',
} as CSSProperties;

const { Text } = Typography;

/** Internal logical category key -> friendly Chinese display label. */
const CATEGORY_LABELS: Record<string, string> = {
  rate: '美债利率',
  fx: '外汇',
  commodity: '大宗商品',
  index: '主要指数',
  vol: '情绪 / 波动',
};
const CATEGORY_ORDER = ['index', 'rate', 'fx', 'commodity', 'vol'];

/** Codes we want to surface on the Global Markets page (in display order).
 *
 *  Coverage by source:
 *  - FRED (`source=fred`): us_dgs*, us_t10y*, global_dxy, global_usdjpy,
 *    global_brent, global_wti, global_sp500, global_nasdaq, global_dow,
 *    us_vix, usd_eur, usd_cny.
 *  - yfinance (`source=yfinance`): global_hsi, global_n225,
 *    global_dax, global_ftse, global_cac, global_asx, global_kospi,
 *    global_twse, global_nifty, global_sensex.
 *  - akshare (`source=akshare`): global_shcomp, global_szse,
 *    global_csi300.
 *
 *  Codes are pulled from both regions (``us`` + ``global``) — see
 *  ``useMacroLatest('us' | 'global')`` calls below.
 *
 *  FRED coverage note (2026-07-07):
 *  - ✅ Have free series: DXY, USDJPY, USDEUR, USDCNY, UST yields,
 *    WTI/Brent, SP500/Nasdaq/Dow, VIX.
 *  - ❌ No free FRED series for: DAX, FTSE, CAC, NIFTY, SENSEX, KOSPI,
 *    TWSE, SHCOMP, SZE, ASX, Nikkei, Hang Seng. Gold (GOLDAMGBD228NLBM)
 *    was discontinued with no direct replacement.
 *    As of 2026-07-07, the yfinance + akshare pipeline now covers
 *    the international index gap (see
 *    ``app/services/macro/global_indices_fetcher.py``).
 */
const PRIMARY_CODES: string[] = [
  // ── Rates (UST curve + policy) ──
  'us_dgs30',
  'us_dgs10',
  'us_dgs2',
  'us_t10y2y',
  'us_t10y3m',
  // ── FX (broad USD + major crosses) ──
  'global_dxy',
  'global_usdjpy',
  'usd_eur',
  'usd_cny',
  // ── Commodities ──
  'global_brent',
  'global_wti',
  // NOTE: FRED discontinued the free gold series (GOLDAMGBD228NLBM). Gold
  // is hidden until a replacement commodity source is wired.
  // 'global_gold',
  // ── Cross-border Index (US — FRED) ──
  'global_sp500',
  'global_nasdaq',
  'global_dow',
  // ── A-share (akshare) ──
  'global_shcomp',
  'global_szse',
  'global_csi300',
  // ── International (yfinance) — Asia Pacific ──
  'global_hsi',
  'global_n225',
  'global_kospi',
  'global_twse',
  'global_asx',
  // ── International (yfinance) — Europe ──
  'global_dax',
  'global_ftse',
  'global_cac',
  // ── International (yfinance) — India ──
  'global_nifty',
  'global_sensex',
  // ── Volatility (CBOE) ──
  'us_vix',
];

interface RowVm {
  code: string;
  name: string;
  region: string;
  unit: string;
  latest: number | null;
  previous: number | null;
  changePct: number | null;
  /** Day-over-day delta in basis points — used for rate/spread series
     where a percent change is meaningless (explodes near zero). */
  changeBp: number | null;
  asOf: string | null;
  sparkline: number[];
}

/** Render a basis-point delta with rise/fall semantics (rate series). */
function BpTag({ value }: { value: number }) {
  const bp = value * 100; // pp → bp
  const cls = bp > 0 ? 'return-tag--rise' : bp < 0 ? 'return-tag--fall' : 'return-tag--flat';
  return (
    <span className={`return-tag tabular-nums ${cls}`}>
      {bp > 0 ? (
        <ArrowUpOutlined className="return-tag__arrow" aria-label="up" />
      ) : bp < 0 ? (
        <ArrowDownOutlined className="return-tag__arrow" aria-label="down" />
      ) : (
        <MinusOutlined className="return-tag__arrow" aria-label="flat" />
      )}
      {`${bp > 0 ? '+' : ''}${bp.toFixed(1)}bp`}
    </span>
  );
}

function formatValue(value: number | null, unit: string): string {
  if (value == null || Number.isNaN(value)) return '—';
  if (unit === '%') return `${value.toFixed(2)}%`;
  if (Math.abs(value) >= 1000)
    return value.toLocaleString(undefined, { maximumFractionDigits: 2 });
  return value.toFixed(2);
}

/**
 * Map a code to its logical category bucket.  Adding a new series
 * only needs an entry here.
 *
 * ``usd_*`` codes live in the ``us`` region (see FredService.SERIES_REGISTRY
 * FX block) but are conceptually FX, so we route them to the ``fx``
 * bucket regardless of the prefix.
 *
 * As of Phase 5d (2026-07-07) every ``global_*`` index code
 * (FRED + yfinance + akshare) collapses into the ``index`` bucket
 * via the fallback return — adding a new international index only
 * requires adding the code to PRIMARY_CODES; no further mapping
 * change is needed.
 */
function inferCategoryKey(code: string): string {
  if (code.startsWith('us_dgs') || code.startsWith('us_t10y')) return 'rate';
  if (code === 'us_vix') return 'vol';
  if (
    code.startsWith('global_dxy') ||
    code.startsWith('global_usdjpy') ||
    code.startsWith('usd_')
  )
    return 'fx';
  if (code.startsWith('global_brent') || code.startsWith('global_wti')) return 'commodity';
  // Everything else global_* falls into the index bucket — covers
  // FRED SP500/Nasdaq/Dow, yfinance HSI/N225/DAX/FTSE/CAC/ASX/KOSPI/
  // TWSE/NIFTY/SENSEX, and akshare SHCOMP/SZSE/CSI300.
  return 'index';
}

/**
 * Single category table (no surrounding section/panel chrome).
 *
 * 2026-07-29 桌面去卡片化：原 ``CategoryBlock``（SectionHeading + Panel
 * 双重标题）拆成纯表格，由外层合并后的 Panel 统一承载标题 —
 * 见下方 ``GlobalMarkets`` 的「主要指数」整表 Panel 与
 * 「利率/外汇/商品/波动」2×2 合并 Panel。
 *
 * ``compact`` 变体（合并 Panel 内的小类目）省略「数据日期 / 区域」两列并
 * 收窄列宽，让两张表能并排落在桌面半栅格里； freshness 由页头
 * LastUpdated 与指数整表的日期列覆盖。移动端两种变体渲染完全一致
 * （日期/区域两列按 isMobile 直接从 columns 剔除）。
 */
function CategoryTable({ rows, isMobile, compact = false, span }: { span: number; rows: RowVm[]; isMobile: boolean; compact?: boolean }): JSX.Element {
  // 行点击 → /global/:code 指数详情页（2026-08-01 Batch C/D）
  const navigate = useNavigate();
  if (isMobile) {
    return <div className="quote-list">
      <div className="quote-line quote-legend">
        <span>指标 · 观测日</span><span className="quote-chart">近30期</span><span>最新值</span><span>{span === 1 ? '较上期' : '近 5 期'}</span>
      </div>
      {rows.map(row => {
        const rate = inferCategoryKey(row.code) === 'rate';
        return <Link key={row.code} className="quote-line" to={'/global/' + row.code}>
          <span className="quote-name">{row.name}<small>{row.asOf || '缺少观测'}</small></span>
          <span className="quote-chart">{row.sparkline.length >= 2 && <Sparkline data={row.sparkline} width="100%" height={22} />}</span>
          <span>{formatValue(row.latest, row.unit)}{row.unit && row.unit !== '%' && <small>{row.unit}</small>}</span>
          <QuoteMove value={rate ? row.changeBp : row.changePct} rate={rate} />
        </Link>;
      })}
    </div>;
  }
  const columns: ColumnsType<RowVm> = [
    {
      title: '指标',
      dataIndex: 'name',
      key: 'name',
      width: isMobile ? 120 : compact ? undefined : 220,
      render: (n: string, row) => (
        <div>
          <Text strong>{n}</Text>
          <div>
            <Text type="secondary" className="ad-text-xs">
              {row.code} · {row.unit || '—'}{(compact || isMobile) && ' · ' + (row.asOf || '日期缺失')}
            </Text>
          </div>
        </div>
      ),
    },
    {
      title: '最新值',
      dataIndex: 'latest',
      key: 'latest',
      width: isMobile ? 80 : compact ? 110 : 140,
      align: 'right',
      render: (v: number | null, row) => (
        <Text strong className="tabular-nums">
          {formatValue(v, row.unit)}
        </Text>
      ),
    },
    {
      title: span === 1 ? '较上期' : '近 5 期',
      dataIndex: 'changePct',
      key: 'changePct',
      width: isMobile ? 70 : compact ? 100 : 110,
      align: 'right',
      render: (_: number | null, row: RowVm) => {
        // Rate / yield-spread series: percent change is meaningless (it
        // explodes when the base crosses zero) — show basis points instead.
        if (inferCategoryKey(row.code) === 'rate') {
          return row.changeBp == null ? (
            <Text type="secondary">—</Text>
          ) : (
            <BpTag value={row.changeBp} />
          );
        }
        return row.changePct == null ? (
          <Text type="secondary">—</Text>
        ) : (
          <ReturnTagPct value={row.changePct} />
        );
      },
    },
    {
      title: '近30期',
      dataIndex: 'sparkline',
      key: 'sparkline',
      width: isMobile ? 80 : compact ? 110 : 160,
      render: (s: number[]) =>
        s.length >= 2 ? (
          <Sparkline
            data={s}
            width={isMobile ? 70 : compact ? 100 : 140}
            height={isMobile ? 20 : 26}
          />
        ) : (
          <Text type="secondary">—</Text>
        ),
    },
    // 移动端 P0（2026-08-03）：原 `ad-hidden-mobile` 死类（全项目无定义）
    // 导致「数据日期/区域」两列在移动端仍占位渲染；改为按 isMobile 直接从
    // columns 数组剔除，移动端不再出现 0 宽幽灵列。
    ...(!compact && !isMobile
      ? ([
          {
            title: '数据日期',
            dataIndex: 'asOf',
            key: 'asOf',
            width: 130,
            render: (p: string | null) =>
              p ? <Text type="secondary">{p}</Text> : <Text type="secondary">未采集</Text>,
          },
          {
            title: '区域',
            dataIndex: 'region',
            key: 'region',
            width: 90,
            render: (r: string) =>
              r === 'global' ? <ThemeTag variant="neutral">全球</ThemeTag> : <ThemeTag variant="accent">美国</ThemeTag>,
          },
        ] as ColumnsType<RowVm>)
      : []),
  ];
  return (
    <div className="ad-table-scroll">
      <Table<RowVm>
        rowKey="code"
        size="small"
        dataSource={rows}
        columns={columns}
        pagination={false}
        showHeader
        scroll={{ x: 'max-content' }}
        onRow={(row) => ({
          onClick: () => navigate(`/global/${encodeURIComponent(row.code)}`),
          style: { cursor: 'pointer' },
        })}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Recent-week political / macro event stream (K12, 2026-07-04).
//
// Reuses the new ``event_category`` filter from the News API to surface
// geopolitics / central_bank / election / trade_war / sanction items in
// the last 7 days at importance >= 4. Each row links into the News
// detail page. Stays self-contained so K11 can drop the rest of the
// page without losing the widget.
// ---------------------------------------------------------------------------

const POLITICAL_CATEGORIES = [
  'geopolitics',
  'central_bank',
  'election',
  'trade_war',
  'sanction',
];

const POLITICAL_CATEGORY_LABEL: Record<string, string> = {
  geopolitics: '地缘',
  central_bank: '央行',
  election: '选举',
  trade_war: '贸易战',
  sanction: '制裁',
};

/**
 * Category -> weak-variant tag class (dim background + coloured text,
 * defined in styles.css). Replaces the former antd preset colours
 * (volcano / geekblue / …) which rendered as saturated solid tags.
 */
const POLITICAL_CATEGORY_TAG_CLASS: Record<string, string> = {
  geopolitics: 'gm-event-tag--geopolitics',
  central_bank: 'gm-event-tag--central-bank',
  election: 'gm-event-tag--election',
  trade_war: 'gm-event-tag--trade-war',
  sanction: 'gm-event-tag--sanction',
};

/**
 * Shared hook: load the most recent political / macro news items
 * (geopolitics / central_bank / election / trade_war / sanction) in
 * the last 7 days with importance >= 4.  Lives at module scope so both
 * the on-page widget and the AI Help button consume the same cache
 * entry (and we only hit /news once per minute).
 */
function useRecentPoliticalEvents() {
  // Lazy useState (not useMemo) so the impure Date.now() runs once at
  // mount instead of during render — satisfies the react-hooks compiler.
  const [since] = useState(
    () => new Date(Date.now() - 7 * 24 * 60 * 60 * 1000).toISOString(),
  );
  return useQuery({
    queryKey: ['global-markets-recent-political', since.slice(0, 13)],
    queryFn: () =>
      newsApi
        .list({
          event_category: POLITICAL_CATEGORIES,
          importance_min: 4,
          from_date: since,
          page: 1,
          page_size: 4,
        })
        .then((r) => r.data),
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });
}

/**
 * Compact "recent week political events" panel. Renders nothing while
 * loading (so the rest of the page is not blocked), then either a
 * 4-row clickable list or an empty-state message.  The query lives in
 * ``useRecentPoliticalEvents`` so the AI Help button can reuse the
 * same cache entry.
 */
function RecentWeekEvents(): JSX.Element | null {
  const navigate = useNavigate();
  const { data, isLoading, isError, refetch } = useRecentPoliticalEvents();

  if (isLoading) {
    return (
      <Panel title="最近一周重大政治 / 地缘事件" padding="md">
        <LoadingBlock size="md" />
      </Panel>
    );
  }
  if (isError) {
    return (
      <Panel title="最近一周重大政治 / 地缘事件" padding="md">
        <ErrorState title="事件流加载失败" onRetry={() => refetch()} />
      </Panel>
    );
  }
  const items: NewsArticle[] = data?.items ?? [];
  if (items.length === 0) {
    return (
      <Panel title="最近一周重大政治 / 地缘事件" padding="md">
        <EmptyState
          title="暂无近一周内重大政治事件"
          description="一旦 LLM 抽取到 importance>=4 的地缘 / 央行 / 选举 / 贸易战 / 制裁事件，会在这里显示。"
        />
      </Panel>
    );
  }

  return (
    <Panel title="最近一周重大政治 / 地缘事件" padding="md">
      <ul className="ad-news-events-list">
        {items.map((a) => (
          <li
            key={a.id}
            className="ad-news-events-list__item"
            {...clickableProps(() => navigate(`/news/${a.id}`), { role: 'link' })}
          >
            <div className="ad-news-events-list__meta">
              {POLITICAL_CATEGORY_TAG_CLASS[a.event_category ?? ''] ? (
                <Tag
                  className={`gm-event-tag ${POLITICAL_CATEGORY_TAG_CLASS[a.event_category ?? '']} ad-mr-1`}
                >
                  {POLITICAL_CATEGORY_LABEL[a.event_category ?? ''] ?? a.event_category}
                </Tag>
              ) : (
                <ThemeTag variant="neutral" className="ad-mr-1">
                  {POLITICAL_CATEGORY_LABEL[a.event_category ?? ''] ?? a.event_category}
                </ThemeTag>
              )}
              <Tooltip title={a.published_at}>
                <span className="ad-text-small ad-text-tertiary ad-news-events-list__time">
                  {new Date(a.published_at).toLocaleString('zh-CN', {
                    hour: '2-digit',
                    minute: '2-digit',
                    month: '2-digit',
                    day: '2-digit',
                  })}
                </span>
              </Tooltip>
              {a.source && (
                <span className="ad-text-small ad-text-tertiary global-markets__event-source">
                  {a.source}
                </span>
              )}
            </div>
            <div className="ad-news-events-list__title">{a.title}</div>
          </li>
        ))}
      </ul>
    </Panel>
  );
}

export default function GlobalMarkets() {
  // Injects the shared `.adx-motion` stylesheet (Apple-pattern press/hover).
  useChartMotion();
  const isMobile = useIsMobile();
  // AI Help wiring (M22-1): pass the current indicator rows plus the
  // most recent 5 political / macro news items into the help drawer
  // so the LLM has both market context and event context.
  const { open: openAIHelp } = useAIHelp();
  const { data: recentPoliticalData } = useRecentPoliticalEvents();

  // Fetch latest for both 'global' and 'us' so we can cover DXY,
  // USDJPY, Brent, WTI, Gold, SP500 *and* the legacy US series
  // (VIX, UST yields, Treasury spreads).
  // 解构 isError / refetch：接口失败时必须显示错误态（带重试），
  // 不能落入「暂无全球市场数据」假空态（审计 P1，2026-08-03）。
  const {
    data: latestGlobal,
    isLoading: gLoading,
    isError: gError,
    refetch: gRefetch,
    dataUpdatedAt: gUpdatedAt,
  } = useMacroLatest('global');
  const {
    data: latestUs,
    isLoading: uLoading,
    isError: uError,
    refetch: uRefetch,
    dataUpdatedAt: uUpdatedAt,
  } = useMacroLatest('us');

  const isLoading = gLoading || uLoading;
  const isError = gError || uError;
  const handleRetry = () => {
    if (gError) gRefetch();
    if (uError) uRefetch();
    void history.refetch();
  };
  // Show the fresher of the two query timestamps in the header.
  const dataUpdatedAt = Math.max(gUpdatedAt, uUpdatedAt) || undefined;
  const allLatest: MacroLatestItem[] = useMemo(
    () => [...(latestGlobal?.items ?? []), ...(latestUs?.items ?? [])],
    [latestGlobal, latestUs],
  );

  const [sector, setSector] = useState('all');
  const [span, setSpan] = useState(1);
  const [order, setOrder] = useState(false);
  const latestByCode = useMemo(() => Object.fromEntries(allLatest.map(item => [item.code, item])), [allLatest]);
  const history = useQuery({
    queryKey: ['global-markets', 'history', 30],
    staleTime: 300_000,
    queryFn: async ({ signal }) => {
      const out: Record<string, MacroIndicatorSeries | null> = {};
      const queue = [...PRIMARY_CODES];
      await Promise.all(Array.from({length: 4}, async () => {
        while (!signal.aborted && queue.length) {
          const code = queue.shift()!;
          try {
            out[code] = (await macroApi.getSeries(code, { limit: 30 })).data;
          } catch {
            out[code] = null;
          }
        }
      }));
      return out;
    },
  });
  const seriesByCode = history.data;
  const rows: RowVm[] = useMemo(
    () =>
      PRIMARY_CODES.map((code) => {
        const latest = latestByCode[code];
        const points = [...(seriesByCode?.[code]?.points ?? [])]
          .filter(p => Number.isFinite(p.value))
          .sort((a, b) => a.period.localeCompare(b.period));
        const last = points[points.length - 1];
        const lastPeriod = latest?.period ?? last?.period ?? null;
        const value = latest?.value ?? (last?.period === lastPeriod ? last?.value : null) ?? null;
        const past = points.filter(p => lastPeriod && p.period < lastPeriod);
        const prev = past[past.length - span]?.value ?? null;
        const lastN = past.map(p => p.value).concat(value == null ? [] : [value]).slice(-30);
        return {
          code,
          name: latest?.name_zh || code,
          region: latest?.region || 'global',
          unit: latest?.unit ?? '',
          latest: value,
          previous: prev,
          changePct:
            value != null && prev != null && prev !== 0
              ? ((value - prev) / prev) * 100
              : null,
          changeBp:
            value != null && prev != null ? value - prev : null,
          asOf: lastPeriod,
          sparkline: lastN,
        };
      }),
    [seriesByCode, latestByCode, span],
  );

  const grouped: Array<{ key: string; label: string; rows: RowVm[] }> =
    useMemo(() => {
      const buckets: Record<string, RowVm[]> = {};
      for (const r of rows) {
        const key = inferCategoryKey(r.code);
        if (!buckets[key]) buckets[key] = [];
        buckets[key].push(r);
      }
      return CATEGORY_ORDER.filter((k) => buckets[k]?.length).map((k) => ({
        key: k,
        label: CATEGORY_LABELS[k] || k,
        rows: buckets[k],
      }));
    }, [rows]);

  const hasAnyData = rows.some(
    (r) => r.latest != null || (r.sparkline && r.sparkline.length > 0),
  );

  // 桌面去卡片化（2026-07-29）：16 行的「主要指数」独占一个整表 Panel；
  // 利率/外汇/商品/波动四个小类目（合计 12 行）合并进一个 Panel，桌面
  // 2×2 栅格、移动端纵向堆叠，类目层级改用排版（小字 label）表达。
  const visible = grouped.filter(g => sector === 'all' || sector === g.key).map(g => ({
    ...g, rows: order ? [...g.rows].sort((a,b) => {
      const magnitude = (v: RowVm) => Math.abs((g.key === 'rate' ? v.changeBp : v.changePct) ?? 0);
      return magnitude(b) - magnitude(a);
    }) : g.rows,
  }));
  const indexGroup = visible.find(g => g.key === 'index');
  const compactGroups = visible.filter(g => g.key !== 'index');
  const indices = grouped.find(g => g.key === 'index')?.rows ?? [];
  const measured = indices.filter(r => r.changePct != null);
  const gain = measured.filter(r => r.changePct! > 0).length;
  const fall = measured.filter(r => r.changePct! < 0).length;
  const missing = PRIMARY_CODES.filter(c => seriesByCode && !seriesByCode[c]?.points?.length).length;

  const handleOpenHelp = () => {
    // Build the indicator rows summary for the LLM context. Flatten
    // the grouped table into one row per code with its category so
    // the prompt can mention e.g. "VIX 32.1 (+18%)" without having to
    // re-walk the Table structure.
    const flatRows = rows.map((r) => ({
      ...r,
      category: inferCategoryKey(r.code),
    }));
    const recentEvents: NewsArticleSummary[] = (recentPoliticalData?.items ?? [])
      .slice(0, 5)
      .map((a: NewsArticle) => ({
        title: a.title,
        published_at: a.published_at,
        event_category: a.event_category ?? null,
        importance: a.importance ?? null,
        market: a.market,
        source: a.source,
        body: a.body ?? null,
      }));
    openAIHelp({
      pageType: 'global_markets',
      pageTitle: '全球市场速览',
      contextData: buildGlobalMarketsContext(flatRows, recentEvents),
      quickQuestions: getQuickQuestions('global_markets'),
      initialQuestion:
        '请基于当前页面指标和最近一周政治 / 地缘事件，帮我快速解读全球资本市场当前的状态，以及可能的传导路径。',
    });
  };

  return (
    <div className="adx-motion gm-motion" style={GM_MOTION_STYLE}>
      <style>{GM_MOTION_OVERRIDES}</style>
      <PageShell maxWidth="wide" className="quote-page">
        <PageHeader
          eyebrow="MARKETS  /  跨市场观察"
        title="全球速览"
        description="指数、利率、外汇与商品按各自最新观测日展示。利率变化以基点计。"
        extra={
          <>
            <HelpTrigger tooltip="AI 解读全球市场 + 最近地缘事件" onClick={handleOpenHelp} />
            <LastUpdated at={dataUpdatedAt} loading={isLoading} />
          </>
        }
      />

      {hasAnyData && <>
        <section className="lens" aria-label="全球指数涨跌分布">
          <div className="lens-intro"><div><small>INDEX BREADTH / 指数广度</small>
            <h2>{measured.length ? <><strong>{gain}</strong> 涨 <strong>{fall}</strong> 跌</> : history.isFetching ? '正在对齐历史数据' : '暂无可比观测'}</h2>
            <p>{measured.length}/{indices.length} 可比 · {measured.length - gain - fall} 平{!isMobile && ' · 各地交易日可能不同'}</p></div>
            <div className="lens-switch">{[1,5].map(n => <button key={n} aria-pressed={span === n} onClick={() => setSpan(n)}>{n === 1 ? '较上期' : '近 5 期'}</button>)}</div>
          </div>
          {!isMobile && <div className="lens-heat">{indices.map(row => {
            const delta = row.changePct;
            return <Link key={row.code} className={delta == null ? '' : delta > 0 ? 'advance' : delta < 0 ? 'decline' : ''}
              to={'/global/' + row.code} title={row.name + ' · ' + (row.asOf ?? '暂无日期')}>
              <b>{row.name}</b><strong>{delta == null ? '—' : (delta > 0 ? '+' : '') + delta.toFixed(2) + '%'}</strong>
              <small>{row.asOf || '缺少观测'}</small></Link>;
          })}</div>}
        </section>
        <div className="lens-filter quote-nav">
          <div className="lens-tabs">{[{ key: 'all', label: '全景' }, ...grouped].map(g =>
            <button key={g.key} aria-pressed={sector === g.key} onClick={() => setSector(g.key)}>{isMobile ? ({ index: '指数', rate: '利率', fx: '外汇', commodity: '商品', vol: '波动' } as Record<string, string>)[g.key] ?? g.label : g.label}</button>)}</div>
          <button aria-pressed={order} onClick={() => setOrder(!order)}>按变动幅度</button>
          <button onClick={() => { void gRefetch(); void uRefetch(); void history.refetch(); }}>刷新数据</button>
        </div>
        {(isError || missing > 0) && <p role="status">部分数据暂缺，{missing} 项缺少历史序列。可刷新重试。</p>}
      </>}

      {isError && !hasAnyData && (
        <section className="ad-section">
          <Panel>
            <ErrorState
              description="全球市场数据加载失败，请检查网络后重试"
              onRetry={handleRetry}
            />
          </Panel>
        </section>
      )}

      {!isError && !hasAnyData && !isLoading && (
        <section className="ad-section">
          <Panel>
            <EmptyState
              title="暂无全球市场数据"
              description={
                '尚无可用观测，稍后再试。'
              }
            />
          </Panel>
        </section>
      )}

      {isLoading && !hasAnyData && (
        <section className="ad-section">
          <Panel>
            <LoadingBlock size="lg" />
          </Panel>
        </section>
      )}

      {hasAnyData && isMobile && visible.map(group => <section key={group.key} className="quote-group">
        <h2>{group.label}</h2>
        <CategoryTable span={span} rows={group.rows} isMobile />
      </section>)}
      {hasAnyData && !isMobile && indexGroup && (
        <Panel title={indexGroup.label}>
          <CategoryTable span={span} rows={indexGroup.rows} isMobile={isMobile} />
        </Panel>
      )}

      {hasAnyData && !isMobile && compactGroups.length > 0 && (
        <Panel
          title={compactGroups.map((g) => g.label).join(' · ')}
          className="gm-merged"
        >
          <div className="gm-merged__grid">
            {compactGroups.map((g) => (
              <div key={g.key} className="gm-merged__cell">
                <div className="gm-merged__label">{g.label}</div>
                <CategoryTable span={span} rows={g.rows} isMobile={isMobile} compact />
              </div>
            ))}
          </div>
        </Panel>
      )}
      <section className="ad-section"><RecentWeekEvents /></section>
    </PageShell>
    </div>
  );
}

