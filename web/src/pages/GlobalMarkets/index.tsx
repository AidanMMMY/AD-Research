import { useMarketQuery } from '@/hooks/useMarketQuery';
import { numericOrder } from '@/utils/market';
import { useMemo } from 'react';
import axios from 'axios';
import { SOURCE_LABELS } from '@/components/NewsCard';
import { formatDateTime } from '@/utils/datetime';
import './styles.css';
import '../market-lens.css';
import QuoteMove from '@/components/QuoteMove';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { useChartMotion } from '@/hooks/useChartMotion';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import ErrorState from '@/components/ErrorState';
import LoadingBlock from '@/components/LoadingBlock';
import Sparkline from '@/components/Sparkline';
import LastUpdated from '@/components/LastUpdated';
import HelpTrigger from '@/components/HelpTrigger';
import { newsApi } from '@/api/news';
import { useAIHelp } from '@/hooks/useAIHelp';
import {
  buildGlobalMarketsContext,
  type NewsArticleSummary,
} from '@/utils/helpContext';
import { getQuickQuestions } from '@/utils/helpPrompts';
import {
  macroApi,
} from '@/api/macro';

const CATEGORY_LABELS: Record<string, string> = {
  rate: '美债利率',
  fx: '外汇',
  commodity: '大宗商品',
  index: '主要指数',
  vol: '情绪 / 波动',
};
const CATEGORY_ORDER = ['index', 'rate', 'fx', 'commodity', 'vol'];

// Display order only. Source and dates come from the selected series.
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
  'global_ndx',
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
  source: string;
  asOf: string | null;
  baseDate: string | null;
  sparkline: number[];
}

function detailPath(row: RowVm) {
  return '/global/' + encodeURIComponent(row.code) +
    (row.source ? '?source=' + encodeURIComponent(row.source) : '');
}

function formatValue(value: number | null, unit: string, code:string): string {
  if (value == null || !Number.isFinite(value)) return '—';
  const precision=code==='usd_cny' || code==='usd_eur' ? 4 : 2;
  return value.toLocaleString('zh-CN',{minimumFractionDigits:precision,maximumFractionDigits:precision})+(unit==='%'?'%':'');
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

function QuoteHeader({span}:{span:number}) {
  return <div className="gm-line gm-legend">
    <span>指标</span><span className="gm-date">观测日</span>
    <span className="gm-base">{span===1?'上期值':'5 期前'}</span><span>最新值</span>
    <span>{span === 1 ? '较上期' : '较 5 期前'}</span><span className="gm-chart">近 30 期</span>
  </div>;
}

function QuoteRows({rows,span}:{rows:RowVm[];span:number}) {
  return <>{rows.map(row=>{
    const rate = inferCategoryKey(row.code)==='rate';
    const units=row.unit && row.unit!=='%' ? row.unit : '';
    const count=row.sparkline.length;
    const date=row.asOf || '缺少观测';
    const source = row.source || '来源待核';
    const move = rate ? row.changeBp : row.changePct;
    const period = span===1?'较上期':'较 5 期前';
    return <Link key={row.code} className="gm-line gm-quote" state={{fromList:'/global'}}
      to={detailPath(row)}>
      <span className="gm-name"><strong>{row.name}</strong>
        <small>{source}{units && ' · '+units}</small>
      </span>
      <span className="gm-date">{date}</span>
      <span className="gm-base" title={row.baseDate || undefined}>{formatValue(row.previous,row.unit,row.code)}</span>
      <strong className="gm-value">{formatValue(row.latest,row.unit,row.code)}</strong>
      <span className="gm-delta" title={row.baseDate ? period+' · '+row.baseDate : '缺少比较期'}>
        <span className="gm-reader">{period}</span><QuoteMove value={move} rate={rate} precise/>
      </span>
      <span className="gm-chart" role="img" aria-label={count>=2?row.name+'最近 '+count+' 期走势':'观测不足'} title={count>=2?'最近 '+count+' 个观测，按时间从左到右':'缺少连续观测'}>
        {count>=2 ? <Sparkline data={row.sparkline} width="100%" height={24} color="var(--text-secondary)" /> : '—'}
      </span>
    </Link>;
  })}</>;
}

const POLITICAL_CATEGORY_LABEL: Record<string, string> = {
  geopolitics: '地缘',
  central_bank: '央行',
  election: '选举',
  trade_war: '贸易战',
  sanction: '制裁',
};

const eventFilters = Object.keys(POLITICAL_CATEGORY_LABEL).join(',');
const newsLink = '/news?important=1&event_category='+eventFilters;
function useRecentPoliticalEvents() {
  return useQuery({
    queryKey: ['global-markets','market-events'],
    queryFn: async ({signal}) => (await newsApi.marketEvents(signal)).data,
    staleTime: 60_000,
    retry: false,
    refetchOnWindowFocus: true,
  });
}

function RecentWeekEvents({feed}: {feed: ReturnType<typeof useRecentPoliticalEvents>}) {
  const {data,error,isFetching,isError,refetch}=feed;
  const timedOut=axios.isAxiosError(error) && ['ECONNABORTED','ETIMEDOUT'].includes(error.code || '');
  return <section className="gm-unit gm-events" aria-labelledby="gm-events-title">
    <div className="gm-heading">
      <h2 id="gm-events-title">政策与地缘事件</h2>
      <Link to={newsLink}>更多相关资讯 →</Link>
    </div>
    <div className="gm-range">
      <span>近 7 天 · 重要度 ≥ 4 · 北京时间</span>
      {data && <time dateTime={data.as_of}>截至 {formatDateTime(data.as_of,'MM-DD HH:mm')}</time>}
    </div>
    {isFetching && !data && <p role="status">正在读取已收录事件…</p>}
    {isError && <p role="alert">{timedOut?'事件请求超时':'事件加载失败'}{data?'，保留上次结果。':'。'}
      <button type="button" disabled={isFetching} onClick={()=>void refetch()}>重试</button></p>}
    {feed.isPaused && <p role="status">网络离线，恢复连接后更新。</p>}
    {data && !data.items.length && !isError && <p>近 7 天尚未收录符合条件的已评级事件。</p>}
    {!!data?.items.length && <ul>{data.items.map(a=><li key={a.id}>
      <Link to={'/news/'+a.id} state={{fromList:'/global'}}>
        <time dateTime={a.published_at} title={formatDateTime(a.published_at)}>{formatDateTime(a.published_at,'MM-DD HH:mm')}</time>
        <span className="gm-story">
          <strong>{a.title_zh?.trim() || a.title}</strong>
          <small>{POLITICAL_CATEGORY_LABEL[a.event_category] || a.event_category} · {SOURCE_LABELS[a.source]?.label || a.source || '来源待核'}</small>
        </span>
      </Link>
    </li>)}</ul>}
  </section>;
}

export default function GlobalMarkets() {
  useChartMotion();
  const isMobile = useIsMobile();
  const { open: openAIHelp } = useAIHelp();
  const events=useRecentPoliticalEvents();
  const recentPoliticalData=events.data;
  const { params, choice, update } = useMarketQuery();
  const sector = choice('sector', ['all', ...CATEGORY_ORDER], 'all');
  const span = params.get('span') === '5' ? 5 : 1;
  const expanded=params.get('indices')==='all';
  const limit=isMobile?8:14;
  const order = params.get('order') === 'move';
  const direction = choice('move', ['up', 'down', 'all'] as const, 'all');
  const history = useQuery({
    queryKey: ['global-markets', 'recent', PRIMARY_CODES],
    staleTime: 300_000,
    queryFn: async () => (await macroApi.recent(PRIMARY_CODES)).data,
  });
  const {data: seriesByCode, isLoading, isError, dataUpdatedAt, refetch: handleRetry} = history;
  const rows: RowVm[] = useMemo(
    () =>
      PRIMARY_CODES.map((code) => {
        const latest = seriesByCode?.[code];
        const points = [...(seriesByCode?.[code]?.points ?? [])]
          .filter(p => Number.isFinite(p.value))
          .sort((a, b) => a.period.localeCompare(b.period));
        const last = points[points.length - 1];
        const lastPeriod = last?.period ?? null;
        const value = last?.value ?? null;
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
            inferCategoryKey(code) !== 'rate' && value != null && prev != null && prev !== 0
              ? ((value - prev) / prev) * 100
              : null,
          changeBp:
            value != null && prev != null ? value - prev : null,
          asOf: lastPeriod,
          baseDate: past[past.length-span]?.period ?? null,
          source: latest?.source ?? '',
          sparkline: lastN,
        };
      }),
    [seriesByCode, span],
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

  const visible = (hasAnyData ? grouped : []).filter(g => sector === 'all' || sector === g.key).map(g => ({
    ...g, rows: g.rows.filter(row => {
      const delta = g.key === 'rate' ? row.changeBp : row.changePct;
      return direction === 'all' || (delta != null && (direction === 'up' ? delta > 0 : delta < 0));
    }).sort((a, b) => {
      const magnitude = (v: RowVm) => {
        const d = g.key === 'rate' ? v.changeBp : v.changePct;
        return d == null ? null : Math.abs(d);
      };
      return order ? numericOrder(magnitude(a), magnitude(b)) : 0;
    }),
  })).filter(g => g.rows.length);
  const indexGroup = visible.find(g => g.key === 'index');
  const compactGroups = visible.filter(g => g.key !== 'index');
  const indices = grouped.find(g => g.key === 'index')?.rows ?? [];
  const measured = indices.filter(r => r.changePct != null);
  const gain = measured.filter(r => r.changePct! > 0).length;
  const fall = measured.filter(r => r.changePct! < 0).length;
  const missing = PRIMARY_CODES.filter(c => seriesByCode && !seriesByCode[c]?.points?.length).length;

  const handleOpenHelp = () => {
    const flatRows = rows.map((r) => ({
      ...r,
      category: inferCategoryKey(r.code),
    }));
    const recentEvents: NewsArticleSummary[] = (recentPoliticalData?.items ?? [])
      .slice(0, 5)
      .map((a) => ({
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
      contextData: buildGlobalMarketsContext(flatRows, recentEvents, 168, 4) + '\n变动基期：' + span + ' 个观测期前，收益率与利差按基点计。',
      quickQuestions: getQuickQuestions('global_markets'),
      initialQuestion:
        '请基于当前页面指标和最近一周政治 / 地缘事件，帮我快速解读全球资本市场当前的状态，以及可能的传导路径。',
    });
  };

  return (
    <div className="adx-motion gm-motion">
      <PageShell maxWidth="wide" className="quote-page">
        <PageHeader
          eyebrow="MARKETS  /  跨市场观察"
        title="全球速览"
        description="灰线展示最近最多 30 期走势。涨跌按所选区间计算，利率及利差变动以基点（bp）计。"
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
            <p>{measured.length}/{indices.length} 可比 · {measured.length - gain - fall} 平 · 各地交易日可能不同</p></div>
            <div className="lens-switch">{[1,5].map(n => <button key={n} aria-pressed={span === n} onClick={() => update({span: n === 5 ? 5 : null})}>{n === 1 ? '较上期' : '近 5 期'}</button>)}</div>
          </div>
          {!isMobile && <div className="lens-heat">{indices.map(row => {
            const delta = row.changePct;
            return <Link key={row.code} className={delta == null ? '' : delta > 0 ? 'advance' : delta < 0 ? 'decline' : ''}
              state={{fromList: '/global'}} to={detailPath(row)} title={row.name + ' · ' + (row.asOf ?? '暂无日期')}>
              <b>{row.name}</b><strong>{delta == null ? '—' : (delta > 0 ? '+' : '') + delta.toFixed(Math.abs(delta)>0 && Math.abs(delta)<0.005 ? 4 : 2) + '%'}</strong>
              <small>{row.asOf || '缺少观测'}</small></Link>;
          })}</div>}
        </section>
        <div className="lens-filter quote-nav">
          <div className="lens-tabs">{[{ key: 'all', label: '全景' }, ...grouped].map(g =>
            <button key={g.key} aria-pressed={sector === g.key} onClick={() => update({sector: g.key === 'all' ? null : g.key})}>{isMobile ? ({ index: '指数', rate: '利率', fx: '外汇', commodity: '商品', vol: '波动' } as Record<string, string>)[g.key] ?? g.label : g.label}</button>)}</div>
          <button aria-pressed={order} onClick={() => update({order: order ? null : 'move'})}>按变动幅度</button>
          <div className="lens-switch" aria-label="按变动方向筛选">{([['all','全部方向'],['up','上涨'],['down','下跌']] as const).map(([key,label]) =>
            <button key={key} aria-pressed={direction === key} onClick={() => update({move:key === 'all' ? null : key})}>{label}</button>)}</div>
          <button disabled={history.isFetching} onClick={() => {void handleRetry(); if (!events.isFetching) void events.refetch();}}>刷新数据</button>
        </div>
        {isError && <p role="alert">刷新失败，正在显示上次成功的观测。</p>}
        {missing > 0 && <p role="status">{missing} 项缺少历史序列，未计入涨跌。</p>}
        {!visible.length && <EmptyState title="当前分组没有符合方向的观测" />}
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

      <div className={'gm-board'+(indexGroup && compactGroups.length ? ' gm-complete' : '')}>
        {indexGroup && <section className="gm-unit gm-indices" aria-labelledby="gm-index-title">
          <div className="gm-heading">
            <h2 id="gm-index-title">{indexGroup.label} <small>{indexGroup.rows.length}</small></h2>
            {indexGroup.rows.length>limit && <button type="button" aria-controls="gm-index-rows" aria-expanded={expanded}
              onClick={()=>update({indices:expanded?null:'all'})}>{expanded?'收起':'展开全部 '+indexGroup.rows.length+' 项'}</button>}
          </div>
          <QuoteHeader span={span}/>
          <div id="gm-index-rows" className={!expanded && indexGroup.rows.length>limit?'gm-scroll':undefined}
            aria-label="指数行情" role="region" tabIndex={!expanded && indexGroup.rows.length>limit ? 0 : undefined}
            key={[order,direction,span,sector,expanded].join('-')}>
            <QuoteRows rows={indexGroup.rows} span={span}/>
          </div>
        </section>}
        {!!compactGroups.length && <section className="gm-unit gm-macro" aria-labelledby="gm-macro-title">
          <div className="gm-heading"><h2 id="gm-macro-title">{sector === 'all' ? '跨市场指标' : CATEGORY_LABELS[sector]} <small>{compactGroups.reduce((n,g)=>n+g.rows.length,0)}</small></h2></div>
          <QuoteHeader span={span}/>
          {compactGroups.map(g=><div key={g.key} className="gm-group">
            {sector === 'all' && <h3>{g.label}</h3>}
            <QuoteRows rows={g.rows} span={span}/>
          </div>)}
        </section>}
        <RecentWeekEvents feed={events}/>
      </div>
    </PageShell>
    </div>
  );
}

