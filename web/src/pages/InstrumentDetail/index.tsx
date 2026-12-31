import { noteFailure, noteSource } from '@/utils/researchNote';
import { easternTime, profileEvidence } from '../InstrumentList/usProfile';
import { consecutiveUtcDays } from '@/utils/cryptoQuote';
import { ChartWindow, type Dates } from '@/components/ChartWindow';
import { adjustOHLC, closingQuote } from '@/utils/priceBars';
import { useState, useEffect } from 'react';
import { Link, useLocation, useParams, useNavigate, useSearchParams } from 'react-router-dom';
import './styles.css';
import { isAxiosError } from 'axios';
import { Row, Col, Select, Radio, Checkbox, Popover, Alert, Button, message, Tabs } from 'antd';
import { StarOutlined, StarFilled, RobotOutlined, ReadOutlined, SmileOutlined, ArrowLeftOutlined, SearchOutlined } from '@ant-design/icons';
import { useInstrumentDetail } from '@/hooks/useInstrumentList';
import LastUpdated from '@/components/LastUpdated';
import { QueryStatusAlert, readableData } from '@/components/DataFreshnessHint';
import { useInstrumentScore, useScoreTemplates } from '@/hooks/useScores';
import { useFavoriteStatus } from '@/hooks/useFavorites';
import { useAIHelp } from '@/hooks/useAIHelp';
import { marketApi, researchApi } from '@/api';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import KLineChart, { DEFAULT_OVERLAYS } from '@/components/KLineChart';
import ScoreRadar from '@/components/ScoreRadar';
import Panel from '@/components/Panel';
import PageShell from '@/components/PageShell';
import MarketMetrics from './MarketMetrics';
import Evidence from './Evidence';
import CompanyAtlas from './CompanyAtlas';
import { hasCompanyAtlas } from '@/api/atlas';
import AISetupBanner, { useAIStatus } from '@/components/AISetupBanner';
import ReturnTag from '@/components/ReturnTag';
import EmptyState from '@/components/EmptyState';
import NewsListPanel from '@/components/NewsListPanel';
import HelpTrigger from '@/components/HelpTrigger';
import HelpPopover from '@/components/HelpPopover';
import ThemeTag from '@/components/ThemeTag';
import LoadingBlock from '@/components/LoadingBlock';
import TypeAwareModules from '@/components/TypeAwareModules';
import { useSettingsStore } from '@/stores/settings';
import { buildInstrumentDetailContext } from '@/utils/helpContext';
import { getQuickQuestions } from '@/utils/helpPrompts';
import { SENTIMENT_COLORS, SENTIMENT_LABELS, formatSentimentScore, normalizeSentimentScore } from '@/utils/sentiment';
import { formatDateTime } from '@/utils/datetime';
import type { ResearchNote } from '@/api/research';

const TIME_RANGE_OPTIONS = [
  { label: '30日', value: 30 },
  { label: '60日', value: 60 },
  { label: '120日', value: 120 },
  { label: '250日', value: 250 },
  { label: '全部', value: 10000 },
];

const INDICATOR_OPTIONS = [
  { label: 'MA5', value: 'ma5' },
  { label: 'MA10', value: 'ma10' },
  { label: 'MA20', value: 'ma20' },
  { label: 'MA60', value: 'ma60' },
  { label: '布林带', value: 'bb' },
  { label: 'RSI14', value: 'rsi' },
  { label: 'MACD', value: 'macd' },
];

const INDICATOR_OPTION_TERMS: Record<string, string> = {
  ma5: 'ma5',
  ma10: 'ma10',
  ma20: 'ma20',
  ma60: 'ma60',
  bb: 'bollinger_bands',
  rsi: 'rsi14',
  macd: 'macd',
};

const INSTRUMENT_TYPE_LABELS: Record<string, string> = {
  STOCK: '个股',
  CRYPTO: '加密',
  ETF: 'ETF',
};

/**
 * 2026-08-02 IA 调整（审计 P1-6）：原 8 个纵向 Panel 改为 4 个 tab。
 * key 同时作为 URL query `?tab=` 的合法取值，用于深链校验
 * （如 /instruments/BTC?tab=ai 直达「AI 与情绪」）。
 */
const DETAIL_TABS = [
  { key: 'market', label: '行情与指标' },
  { key: 'atlas', label: '公司百科' },
  { key: 'score', label: '评分' },
  { key: 'evidence', label: '研究与披露' },
  { key: 'ai', label: 'AI 情绪' },
  { key: 'news', label: '新闻' },
] as const;
type DetailTabKey = (typeof DETAIL_TABS)[number]['key'];

/**
 * Map A-share board names to a ThemeTag variant so the badge colour
 * reflects the board's risk profile (科创板/创业板/北交所 are highlighted).
 */
const BOARD_VARIANT: Record<string, 'default' | 'accent' | 'success' | 'warning' | 'error'> = {
  主板: 'default',
  创业板: 'accent',
  科创板: 'accent',
  北交所: 'warning',
};

function formatFundSize(value: number, market?: string) {
  if (market === 'US') {
    if (value >= 1e12) return `${(value / 1e12).toFixed(2)}T USD`;
    if (value >= 1e9) return `${(value / 1e9).toFixed(1)}B USD`;
    return `${(value / 1e6).toFixed(1)}M USD`;
  }
  return `${(value / 1e8).toFixed(1)}亿`;
}

function formatMarketCap(value: number, market?: string) {
  if (market === 'A股') return `${(value / 1e8).toFixed(1)}亿 CNY`;
  if (value >= 1e12) return `${(value / 1e12).toFixed(2)}T USD`;
  if (value >= 1e9) return `${(value / 1e9).toFixed(1)}B USD`;
  return `${(value / 1e6).toFixed(1)}M USD`;
}

function adjustmentRejected(error: unknown) {
  return isAxiosError(error) && error.response?.status === 422 &&
    error.response?.data?.detail?.code === 'adjustment_discontinuity';
}

export default function InstrumentDetail() {
  const { code } = useParams<{ code: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const fromList = location.state?.fromList;
  const marketNames: Record<string,string> = {'/crypto':'数字资产','/fund-flow':'资金流','/sector-rotation':'板块轮动','/microstructure':'微结构','/listing-preview':'上市预告','/news':'资讯','/sentiment':'市场情绪'};
  const listName = Object.prototype.hasOwnProperty.call(marketNames, fromList) ? marketNames[fromList] : fromList === '/instruments' ? '标的库' : fromList === '/scores' ? '评分排名' : fromList === '/screen' ? '筛选结果' : fromList === '/favorites' ? '我的自选' : fromList === '/research-desk' ? '研究跟踪' : null;
  const backButton = (
    <Button type="text" icon={<ArrowLeftOutlined />} className="symbol-back"
      onClick={() => listName ? navigate(-1) : navigate('/instruments')}>
      返回{listName ?? '标的列表'}
    </Button>
  );
  const { open } = useAIHelp();
  const queryClient = useQueryClient();
  const mode = useSettingsStore((s) => s.mode);
  const { data: instrument, isLoading: instrumentLoading, error: instrumentError } = useInstrumentDetail(code || '');
  // A 股无后缀直达（/instruments/510300）时，后端会归一到规范 code
  // （510300.SH）。拿到规范 code 后重定向，让 sparkline/history/score
  // 等次级请求全部使用规范 code（2026-08-08 功能审计）。
  useEffect(() => {
    if (instrument?.code && instrument.code !== code) {
      navigate({ pathname: `/instruments/${encodeURIComponent(instrument.code)}`, search: location.search },
        { replace: true, state: location.state });
    }
  }, [instrument, code, navigate, location.search, location.state]);
  // The detail API omits template_id and may pick any template if it isn't specified.
  const templates = useScoreTemplates();
  const requestedTemplate = Number(searchParams.get('template_id'));
  const templateId = Number.isSafeInteger(requestedTemplate) && requestedTemplate > 0
    ? requestedTemplate : readableData(templates)?.find(t => t.is_default)?.id;
  const templateName = readableData(templates)?.find(t => t.id === templateId)?.name ?? (templateId ? `#${templateId}` : '未知');
  const scoreQuery = useInstrumentScore(code || '', templateId);
  const { isFavorite: serverIsFavorite, toggle, isToggling } = useFavoriteStatus(code || '');
  /* Response: optimistic favorite flip — the UI reflects the new state on
     pointer-down instead of waiting for the network round-trip. We roll
     back on error and re-sync with the server result when it arrives. */
  const [optimisticFav, setOptimisticFav] = useState<boolean | null>(null);
  const isFavorite = optimisticFav ?? serverIsFavorite;
  const [shortcut, setShortcut] = useState(120);
  const [selection, setSelection] = useState<{code?: string; dates?: Dates}>();
  const dates = selection?.code === code ? selection?.dates : undefined;
  const timeRange = dates ? 10000 : shortcut;
  const [adjustPrices, setAdjusted] = useState(true);
  const crypto = instrument?.market === 'CRYPTO';
  const adjusted = !crypto && adjustPrices;

  /* Tab 状态入 URL query 支持深链（P1-6）；非法值回落默认 market。
     默认 tab 不写 query，保持旧链接 /instruments/:code 语义不变。 */
  const tabParam = searchParams.get('tab');
  const showAtlas = hasCompanyAtlas(instrument);
  const activeTab: DetailTabKey = (tabParam !== 'atlas' || showAtlas) && DETAIL_TABS.some((t) => t.key === tabParam)
    ? (tabParam as DetailTabKey)
    : 'market';
  const handleTabChange = (key: string) => {
    setSearchParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (key === 'market') next.delete('tab');
        else next.set('tab', key);
        return next;
      },
      { replace: true, state: location.state },
    );
  };

  const [overlays, setOverlays] = useState(() => {
    try {
      const saved = localStorage.getItem('instrument-detail-overlays');
      return saved ? { ...DEFAULT_OVERLAYS, ...JSON.parse(saved) } : DEFAULT_OVERLAYS;
    } catch {
      return DEFAULT_OVERLAYS;
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem('instrument-detail-overlays', JSON.stringify(overlays));
    } catch {
      // ignore storage errors
    }
  }, [overlays]);

  const handleToggleFavorite = async () => {
    const previous = serverIsFavorite;
    setOptimisticFav(!previous);
    try {
      const result = await toggle();
      message.success(result.data.message);
      setOptimisticFav(null);
    } catch {
      /* Rollback the optimistic flip — server's value remains authoritative. */
      setOptimisticFav(null);
      message.error('操作失败');
    }
  };

  const ai = useAIStatus(activeTab === 'ai');
  const { data: historyData, isLoading: historyLoading, isError: historyError, error: historyFailure, refetch: retryHistory } = useQuery({
    queryKey: ['instrument-history', code, timeRange, adjusted],
    queryFn: () => marketApi.history(code || '', { limit: timeRange, adjusted }).then((r) => r.data),
    enabled: !!code && !!instrument,
    retry: (count, error) => count < 1 && !adjustmentRejected(error),
  });
  const adjustmentBlocked = adjusted && adjustmentRejected(historyFailure);
  const gap = adjustmentBlocked && isAxiosError(historyFailure) ? historyFailure.response?.data?.detail : null;
  const gapWindow = /^\d{4}-\d{2}-\d{2}$/.test(gap?.start) && /^\d{4}-\d{2}-\d{2}$/.test(gap?.end)
    ? gap.start + ' 至 ' + gap.end + ' 的复权因子衔接待核。' : '';

  const indicatorQuery = useQuery({
    queryKey: ['instrument-indicator', code],
    queryFn: async () => {
      try { return (await marketApi.indicators(code || '')).data; }
      catch (e) {
        if (isAxiosError(e) && e.response?.status === 404) return null;
        throw e;
      }
    },
    enabled: !!code && activeTab === 'market',
    retry: 1,
  });
  const missingPrices = crypto ? historyData?.excluded_prices ?? 0 : 0;
  const spotEnd = crypto && historyData?.spot_last_day;
  const unreliable = missingPrices > 0 && !historyData?.items.length;
  const score = unreliable ? undefined : readableData(scoreQuery);
  const indicator = unreliable || indicatorQuery.isError ? undefined : indicatorQuery.data ?? undefined;

  const { data: researchNotes, isLoading: notesLoading, isError: notesError } = useQuery({
    queryKey: ['research-notes', code],
    queryFn: () => researchApi.getNotes(code || '').then((r) => r.data),
    enabled: !!code && activeTab === 'ai', retry: false,
  });

  const { data: sentiment, isLoading: sentimentLoading, isError: sentimentError } = useQuery({
    queryKey: ['sentiment', code],
    queryFn: () => researchApi.getSentiment(code || '').then((r) => r.data),
    enabled: !!code && activeTab === 'ai', retry: false,
  });

  const generateMutation = useMutation({
    mutationFn: () => researchApi.generateNote(code || ''),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['research-notes', code] });
      queryClient.invalidateQueries({ queryKey: ['research-notes', 'history'] });
      message.success('已保存到研究笔记');
    },
    onError: (err: unknown) => { message.error(noteFailure(err)); },
  });

  /* NOTE: hooks below must run on every render, including the loading /
     error / not-found branches, so React keeps a stable hook order across
     renders (otherwise error #310 fires when the early-return paths give
     way to the success path). */
  const safeHistoryItems = adjustmentBlocked ? [] : historyData?.items || [];
  // Adjust against the latest known factor before slicing the historical viewport.
  const candles = dates ? (adjusted ? adjustOHLC(safeHistoryItems) : safeHistoryItems)
    .filter(b => b.trade_date >= dates.from && b.trade_date <= dates.to) : safeHistoryItems;

  if (instrumentLoading) {
    return (
      <PageShell maxWidth="wide">
        <LoadingBlock size="lg" label="加载中…" />
      </PageShell>
    );
  }
  if (instrumentError) {
    return (
      <PageShell maxWidth="wide">
        {backButton}
        <Alert
          className="detail-error"
          message="加载标的详情失败"
          description={(instrumentError as Error).message}
          type="error"
        />
      </PageShell>
    );
  }
  if (!instrument) {
    return (
      <PageShell maxWidth="wide">
        {backButton}
        <Alert
          className="detail-error"
          message="标的不存在"
          description={`未找到代码为 ${code} 的标的`}
          type="warning"
        />
      </PageShell>
    );
  }

  const handleOpenHelp = () => {
    open({
      pageType: 'instrument_detail',
      pageTitle: `标的详情 - ${instrument.name || code}`,
      contextData: buildInstrumentDetailContext(code, instrument, score, indicator, sentiment, candles.length),
      quickQuestions: getQuickQuestions('instrument_detail'),
    });
  };

  const latestNote: ResearchNote | null = researchNotes?.[0] || null;

  const { latestBar, dayChange: relativeChange } = closingQuote(safeHistoryItems, adjusted);
  const dayChange = crypto && !consecutiveUtcDays(safeHistoryItems[safeHistoryItems.length - 2]?.trade_date, latestBar?.trade_date)
    ? null : relativeChange;
  const precision = latestBar && latestBar.close < 1 ? 8 :
    instrument.market === 'A股' ? (instrument.instrument_type === 'ETF' ? 3 : 2) : 4;
  const dimensions = [
    ['score_return', '收益'], ['score_risk', '风险'], ['score_sharpe', '夏普'],
    ['score_liquidity', '流动性'], ['score_trend', '趋势'],
  ] as const;
  const activeLines = INDICATOR_OPTIONS.filter(opt => overlays[opt.value]);
  const completeRadar = score && dimensions.every(([k]) => Number.isFinite(score[k]));

  const metaParts = [
    instrument.category,
    activeTab !== 'atlas' && instrument.sector,
    activeTab !== 'atlas' && instrument.industry,
    instrument.venue_as_of ? instrument.exchange+' · 名录 '+instrument.venue_as_of :
      instrument.exchange || (instrument.market==='US' ? '交易所待核' : null),
    instrument.fund_manager,
    instrument.instrument_type !== 'STOCK' && instrument.fund_size ? `规模 ${formatFundSize(instrument.fund_size, instrument.market)}` : null,
    !instrument.us_profile && instrument.instrument_type !== 'ETF' && instrument.market_cap ? `市值 ${formatMarketCap(instrument.market_cap, instrument.market)}` : null,
  ].filter(Boolean);

  return (
    <PageShell maxWidth="wide" className="instrument-detail">
      <div className="symbol-nav">
        {backButton}
        {instrument.venue_as_of && <a href="https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs" target="_blank" rel="noreferrer">交易所目录说明 ↗</a>}
        {instrument.instrument_type === 'STOCK' && /^\d{6}\.(SH|SZ)$/.test(instrument.code) && <>
          <Link to={'/cninfo-reports?symbol='+instrument.code}>查公司资料</Link>
          <Link to={'/filing-changes?symbol='+instrument.code}>核对财报变化</Link>
        </>}
        {['600779.SH','603369.SH','603589.SH'].includes(instrument.code) &&
          <Link to={'/cninfo-reports?peers=liquor-2025&issuer='+instrument.code}>主营业务与同业对照 →</Link>}
        {['601633.SH','002594.SZ'].includes(instrument.code) &&
          <Link to={'/cninfo-reports?peers=auto-2025&metric=sales&issuer='+instrument.code}>年报与海外销售 →</Link>}
        <Link to={'/comparison?codes=' + encodeURIComponent(instrument.code)}>收益对比</Link>
        <Link to={'/scenarios?symbol=' + encodeURIComponent(instrument.code)}>情景推演</Link>
      </div>
      <div className="symbol-header">
        <div className="symbol-title">
          <h1>{instrument.name_zh || instrument.name}</h1>
          <span>{instrument.code} · {instrument.market}{instrument.currency && ' · ' + instrument.currency}</span>
        </div>
        <div className="symbol-price">
          <strong>{latestBar ? latestBar.close.toLocaleString('zh-CN', {minimumFractionDigits: instrument.instrument_type === 'ETF' ? 3 : 2, maximumFractionDigits: precision}) : '—'}</strong>
          <ReturnTag value={dayChange} />
          <small>{latestBar ? latestBar.trade_date + (spotEnd ? ' · 下架前收盘' : adjusted ? ' · 前复权收盘' : crypto ? ' · 收盘' : ' · 不复权收盘') : adjustmentBlocked ? '前复权基准待核' : historyLoading ? '正在读取行情' : historyError ? '行情读取失败' : '暂无收盘数据'}</small>
        </div>
        <div className="symbol-actions">
          <Button icon={isFavorite ? <StarFilled /> : <StarOutlined />} loading={isToggling}
            aria-pressed={isFavorite} onClick={handleToggleFavorite}>{isFavorite ? '已自选' : '加入自选'}</Button>
          <Button icon={<SearchOutlined />} onClick={() => navigate('/screen?' + new URLSearchParams({
            market:instrument.market || '',category:instrument.category || '',
          }))}>找相似</Button>
          <Button type="primary" onClick={() => navigate('/research-desk?symbol=' + encodeURIComponent(instrument.code))}>跟踪判断</Button>
        </div>
      </div>
      <div className="symbol-meta">
        {instrument.instrument_type && (
          <ThemeTag variant={instrument.instrument_type === 'ETF' ? 'default' : 'accent'}>
            {INSTRUMENT_TYPE_LABELS[instrument.instrument_type] || instrument.instrument_type}
          </ThemeTag>
        )}
        {metaParts.length > 0 && <span>{[...new Set(metaParts)].join(' · ')}</span>}
        {instrument.listing_market && (
          <ThemeTag title={`上市市场: ${instrument.listing_market}`}>
            {instrument.listing_market}
          </ThemeTag>
        )}
        {instrument.board && (
          <ThemeTag
            variant={BOARD_VARIANT[instrument.board] || 'default'}
            title={`所属板块: ${instrument.board}`}
          >
            {instrument.board}
          </ThemeTag>
        )}
        {spotEnd && <ThemeTag variant="warning">现货交易对已下架</ThemeTag>}
        {!crypto && instrument.status && (
          <ThemeTag
            variant={
              instrument.status === 'active' || instrument.status === 'listed'
                ? 'success'
                : instrument.status === 'suspended'
                  ? 'warning'
                  : 'error'
            }
            title={`状态: ${instrument.status}`}
          >
            {instrument.status === 'active' || instrument.status === 'listed'
              ? '上市'
              : instrument.status === 'suspended'
                ? '停牌'
                : instrument.status === 'delisted'
                  ? '退市'
                  : instrument.status}
          </ThemeTag>
        )}
      </div>
      {instrument.us_profile && <details className="symbol-profile">
        <summary>{instrument.us_profile.kind === 'ADS' ? '美国存托股 · 市值口径待核' :
          '市值快照 ' + (instrument.market_cap != null ? formatMarketCap(instrument.market_cap, 'US') : '—')}
          {' · ' + easternTime(instrument.us_profile.observed_at) + ' 美东 · 查看来源'}
        </summary>
        {profileEvidence(instrument)}{' '}
        <a href={'https://finance.yahoo.com/quote/'+encodeURIComponent(instrument.code.replace(/\.US$/, ''))+'/'} target="_blank" rel="noreferrer">核对原始报价 ↗</a>
      </details>}

      <Tabs
        className="instrument-detail__tabs"
        activeKey={activeTab}
        onChange={handleTabChange}
        items={[
          {
            key: 'market',
            label: '行情',
            children: (
              <>
      <div className="detail-section instrument-detail__market-row">
        <Panel
          className="instrument-detail__market-kline"
          title="K线行情"
          padding="md"
          extra={<HelpTrigger tooltip="AI 解释K线" onClick={handleOpenHelp} />}
        >
        <div className="symbol-tools">
          <span><HelpPopover termKey="time_range" mode={mode}>周期</HelpPopover></span>
              <Radio.Group aria-label="行情周期"
                value={dates ? null : shortcut}
                onChange={(e) => { setSelection(undefined); setShortcut(e.target.value); }}
                optionType="button"
                buttonStyle="solid"
                size="small"
              >
                {TIME_RANGE_OPTIONS.map((opt) => (
                  <Radio.Button key={opt.value} value={opt.value}>
                    {opt.label}
                  </Radio.Button>
                ))}
              </Radio.Group>
        <ChartWindow key={code} value={dates} onChange={value => setSelection({code, dates:value})}/>
          <Popover trigger="click" placement="bottomRight" title="图表设置" content={
            <div className="symbol-settings">
              <strong>技术指标</strong>
              <Checkbox.Group
                value={Object.entries(overlays)
                  .filter(([, v]) => v)
                  .map(([k]) => k)}
                onChange={(checkedValues) => {
                  const newOverlays: Record<string, boolean> = {};
                  INDICATOR_OPTIONS.forEach((opt) => {
                    newOverlays[opt.value] = checkedValues.includes(opt.value);
                  });
                  setOverlays(newOverlays as typeof overlays);
                }}
              >
                {INDICATOR_OPTIONS.map((opt) => (
                  <Checkbox key={opt.value} value={opt.value}>
                    <HelpPopover termKey={INDICATOR_OPTION_TERMS[opt.value]} mode={mode}>{opt.label}</HelpPopover>
                  </Checkbox>
                ))}
              </Checkbox.Group>
              {!crypto && <>
              <strong>价格口径</strong>
              <Radio.Group
                value={adjusted}
                onChange={(e) => setAdjusted(e.target.value)}
                optionType="button"
                buttonStyle="solid"
                size="small"
              >
                <Radio.Button value={false}>不复权</Radio.Button>
                <Radio.Button value={true}>前复权</Radio.Button>
              </Radio.Group>
              </>}
            </div>}>
            <Button>指标 · {crypto ? 'UTC 日线' : adjusted ? '前复权' : '不复权'} ▾</Button>
          </Popover>
        </div>
        {spotEnd && <p className="chart-coverage">该交易对已下架，最后交易日 {spotEnd}（UTC）。</p>}
        {missingPrices > 0 && <Alert type="warning" showIcon message={`已隔离 ${missingPrices} 条异常日线`}
          description="本次读取中有价格为零或无效的记录，已从图表排除。滚动报价请看下方现货行情。" />}
        {historyLoading && safeHistoryItems.length === 0 ? <LoadingBlock size="sm" /> : (
          adjustmentBlocked ? <Alert type="warning" showIcon message="前复权基准可能不连续"
            description={<div>{gapWindow}已暂停显示该区间的前复权行情。查看原始成交价格时，请留意分红、送转或拆股带来的价格变化。
              <div><Button onClick={() => setAdjusted(false)}>切换到不复权</Button></div></div>} /> :
          historyError ? <Alert type="warning" message="行情读取失败" action={<Button onClick={() => retryHistory()}>重试</Button>} /> :
          latestBar ? (
            <div className="detail-chart-stack">
              <div className="daily-ohlc" aria-label="最近交易日">
                {([['开',latestBar.open],['高',latestBar.high],['低',latestBar.low],['收',latestBar.close]] as const)
                  .map(([label, price]) => <span key={label}>{label}<b>{price.toFixed(precision)}</b></span>)}
              </div>
              <div className="daily-legend" aria-label="图层从上至下">
                {activeLines.filter(l => !['rsi','macd'].includes(l.value)).map(l =>
                  <span key={l.value} data-line={l.value}>{l.label}</span>)}
                <span>成交量</span>{overlays.rsi && <span data-line="rsi">RSI 14 · 0–100</span>}
                {overlays.macd && <span data-line="macd">MACD</span>}
              </div>
              {dates && <span className="chart-coverage">已载入 {safeHistoryItems[0]?.trade_date} 至 {latestBar.trade_date} · {safeHistoryItems.length} 期</span>}
              {candles.length ? <KLineChart precision={precision} data={candles} overlays={overlays} adjusted={!dates && adjusted} />
                : <p role="status">所选区间没有交易记录，请重新选择日期。</p>}
            </div>
          ) : (
            missingPrices ? null : <Alert className="detail-chart__empty" message="暂无历史行情数据" type="info" showIcon />
          )
        )}
        </Panel>

        <Panel
          className="instrument-detail__market-kpi"
          title="关键数据"
          padding="md"
          extra={<HelpTrigger tooltip="AI 解释技术指标" onClick={handleOpenHelp} />}
        >
          {unreliable ? <EmptyState title="无有效日线" description="暂停展示基于异常日线计算的技术指标。" /> :
            indicatorQuery.isLoading ? <LoadingBlock size="sm" /> :
            indicatorQuery.isError ? <Alert type="warning" message="技术指标读取失败"
              action={<Button onClick={() => indicatorQuery.refetch()}>重试</Button>} /> :
            indicator ? <MarketMetrics data={indicator} quoteDate={latestBar?.trade_date} precision={precision} /> :
              <EmptyState title="暂无技术指标" description="该标的暂未返回可用的日线指标。" />}
        </Panel>
      </div>

      {/* ─── 2) Type-aware module (ETF holdings / STOCK fundamentals / CRYPTO market-data) ─── */}
      {/* Branches on `instrument.instrument_type` internally. See
          `components/TypeAwareModules.tsx` and the `getInstrumentModuleKind`
          helper for the routing rules. */}
      <div className="detail-section">
        <TypeAwareModules instrument={instrument} />
      </div>
              </>
            ),
          },
          ...(showAtlas ? [{
            key: 'atlas',
            label: '公司百科',
            children: activeTab === 'atlas' ? <CompanyAtlas code={instrument.code} /> : null,
          }] : []),
          {
            key: 'score',
            label: '评分',
            // ─── 原 3) 综合评分（雷达图 + 评分详情） ───
            children: (
      <Panel
        className="detail-section"
        title="综合评分"
        padding="md"
        extra={<HelpTrigger tooltip="AI 解释评分维度" onClick={handleOpenHelp} />}
      >
        <div className="score-context">
          <span>评分模板</span>
          <Select title={templateName} aria-label="评分模板" value={templateId} placeholder="选择模板" loading={templates.isLoading}
            options={readableData(templates)?.map(t => ({value:t.id,label:t.name}))}
            onChange={id => {
              const params = new URLSearchParams(searchParams);
              params.set('template_id', String(id));
              setSearchParams(params, {replace:true,state:location.state});
            }}/>
          {score && <span>评分交易日 {score.trade_date ?? '—'} · 市场 {score.market ?? instrument.market ?? '—'}</span>}
          {score && <LastUpdated prefix="刷新于" at={scoreQuery.dataUpdatedAt} />}
        </div>
        <QueryStatusAlert label="评分模板" query={templates} />
        <QueryStatusAlert label="标的评分" query={scoreQuery} />
        {unreliable ? (
          <EmptyState title="暂停展示评分" description="日线价格异常，无法核对这份评分的计算依据。" />
        ) : score ? (
          <>
          <dl className="score-top">
            <div><dt><HelpPopover termKey="composite_score" mode={mode}>综合评分</HelpPopover></dt><dd>{score.composite_score ?? '—'}</dd></div>
            <div><dt>原始排名</dt><dd>{score.rank_overall ?? '—'}</dd></div>
            <div><dt><HelpPopover termKey="rank_category" mode={mode}>分类排名</HelpPopover></dt><dd>{score.rank_category ?? '—'}</dd></div>
          </dl>
          <div className="score-breakdown">
            <dl>{dimensions.map(([field,label]) => {
              const n = score[field];
              return <div key={field}>
                <dt><HelpPopover termKey={field} mode={mode}>{label}得分</HelpPopover></dt>
                {Number.isFinite(n) ? <meter aria-label={label+'得分'} min={0} max={100} value={n}/> : <span />}
                <dd>{Number.isFinite(n) ? n.toFixed(2) : '—'}</dd>
              </div>;
            })}</dl>
            {completeRadar ? <ScoreRadar data={score} /> : <p>维度不全，暂不绘制雷达图。</p>}
          </div>
          <p className="ad-text-small">原始排名取自同模板的评分批次，可能包含加密资产。评分榜的当前范围排名另按筛选条件计算。</p>
          </>
        ) : scoreQuery.isLoading || (!templateId && templates.isLoading) ? (
          <LoadingBlock size="md" />
        ) : scoreQuery.isError || (!templateId && templates.isError) ? null : !templateId ? (
          <EmptyState title="未找到默认评分模板" />
        ) : (
          <EmptyState
            title="暂无评分数据"
            description="该标的尚未生成综合评分，可稍后再来查看"
          />
        )}
      </Panel>
            ),
          },
          {
            key: 'evidence',
            label: '研究与披露',
            children: <Evidence code={instrument.code} isStock={instrument.instrument_type === 'STOCK'} />,
          },
          {
            key: 'ai',
            label: 'AI 情绪',
            // ─── 原 4) AI 分析（研报 / 情绪 / AI 助手 CTA） ───
            children: (
      <div className="detail-tab-panel detail-section">
        <AISetupBanner />
        {notesError && <Alert type="warning" message="研究笔记读取失败" />}
        {notesLoading || sentimentLoading ? (
          <Panel title="AI分析" padding="md">
            <LoadingBlock size="lg" />
          </Panel>
        ) : (
          <Row gutter={[16, 16]}>
            <Col xs={24} md={12}>
              <Panel
                variant="default"
                className="ai-analysis-panel"
                title={
                  <span>
                    <ReadOutlined className="detail-tab-icon detail-tab-icon--lg" />
                    <HelpPopover termKey="ai_research_note" mode={mode}>AI 研究笔记</HelpPopover>
                  </span>
                }
                extra={
                  <Button
                    size="small"
                    type="primary"
                    icon={<RobotOutlined />}
                    loading={generateMutation.isPending}
                    disabled={generateMutation.isPending || !ai.data?.available}
                    onClick={() => generateMutation.mutate()}
                  >
                    生成研报
                  </Button>
                }
                padding="md"
              >
                {latestNote ? (
                  <div>
                    <div className="ai-note-meta">
                      {latestNote.sentiment && (
                        <ThemeTag
                          variant={
                            latestNote.sentiment === 'bullish' || latestNote.sentiment === 'positive'
                              ? 'rise'
                              : latestNote.sentiment === 'bearish' || latestNote.sentiment === 'negative'
                                ? 'fall'
                                : 'neutral'
                          }
                        >
                          {SENTIMENT_LABELS[latestNote.sentiment] || latestNote.sentiment}
                        </ThemeTag>
                      )}
                      {latestNote.confidence && (
                        <span className="ai-note-confidence">
                          置信度 {latestNote.confidence}/10
                        </span>
                      )}
                      <span className="ai-note-time">
                        {/* I1（2026-08-03）：slice(0,16) → 统一时区安全的
                            formatDateTime（naive UTC 会按本地时区渲染）。 */}
                        {formatDateTime(latestNote.generated_at ?? latestNote.created_at, 'YYYY-MM-DD HH:mm', '')}
                      </span>
                    </div>
                    {(latestNote.quote_date || latestNote.generation_model) && (
                      <div className="ai-note-time">
                        {noteSource(latestNote)}
                      </div>
                    )}
                    <p className="ai-note-summary">{latestNote.summary}</p>
                    <Button
                      type="link"
                      size="small"
                      onClick={() => navigate(`/research?symbol=${encodeURIComponent(code || '')}`)}
                      className="detail-link-button"
                    >
                      查看全部研报 →
                    </Button>
                  </div>
                ) : (
                  <div className="ai-empty">
                    <RobotOutlined className="ai-empty__icon" />
                    <p>{notesError ? '未能获取历史研报' : '暂无 AI 研报'}</p>
                    {ai.data?.available ? <p className="ai-empty__hint">可点击上方「生成研报」开始分析</p>
                      : <Button onClick={() => handleTabChange('evidence')}>查看研究与披露</Button>}
                  </div>
                )}
              </Panel>
            </Col>

            <Col xs={24} md={12}>
              <Panel
                variant="default"
                className="ai-analysis-panel"
                title={
                  <span>
                    <SmileOutlined className="detail-tab-icon detail-tab-icon--lg" />
                    <HelpPopover termKey="market_sentiment" mode={mode}>市场情绪</HelpPopover>
                  </span>
                }
                padding="md"
              >
                {sentiment && sentiment.total_articles > 0 ? (
                  /* 有数据态用紧凑容器（padding 与相邻 AI 笔记面板对齐），
                     .ai-empty 仅保留给空态。 */
                  <div className="sentiment-panel-body">
                    <div
                      className="sentiment-score"
                      style={{ color: SENTIMENT_COLORS[sentiment.label] || 'var(--text-secondary)' }}
                    >
                      {/* I3（2026-08-03）：avg_score 双标度（-100..100
                          或 -1..1）先归一化再展示。 */}
                      {sentiment.avg_score != null ? formatSentimentScore(sentiment.avg_score) : '—'}
                    </div>
                    <ThemeTag
                      variant={
                        sentiment.label === 'bullish' || sentiment.label === 'positive'
                          ? 'rise'
                          : sentiment.label === 'bearish' || sentiment.label === 'negative'
                            ? 'fall'
                            : 'neutral'
                      }
                      className="sentiment-tag"
                    >
                      {SENTIMENT_LABELS[sentiment.label] || sentiment.label}
                    </ThemeTag>

                    <div className="sentiment-bar">
                      <div
                        className="sentiment-bar__fill"
                        style={{
                          /* Transform-only fill: scaleX tracks 1:1 with the
                             score and animates via the critically-damped spring
                             curve (frame smoothness: no layout-affecting width). */
                          width: '100%',
                          /* I3（2026-08-03）：scaleX 前先走统一归一化，
                             -100..+100 标度的分数不会再顶满整条。 */
                          transform: `scaleX(${Math.max(0, Math.min(1, (normalizeSentimentScore(sentiment.avg_score ?? 0) + 1) / 2))})`,
                          transformOrigin: 'left center',
                          transition: 'transform var(--transition-spring-fast)',
                          willChange: 'transform',
                          background: SENTIMENT_COLORS[sentiment.label] || 'var(--text-secondary)',
                        }}
                      />
                    </div>

                    <div className="sentiment-counts">
                      <span className="sentiment-counts__item sentiment-counts__item--positive tabular-nums">正面 {sentiment.positive_count}</span>
                      <span className="sentiment-counts__item sentiment-counts__item--neutral tabular-nums">中性 {sentiment.neutral_count}</span>
                      <span className="sentiment-counts__item sentiment-counts__item--negative tabular-nums">负面 {sentiment.negative_count}</span>
                    </div>
                    <div className="sentiment-meta">
                      共 {sentiment.total_articles} 篇 · 近 {sentiment.period_days} 天
                    </div>
                  </div>
                ) : (
                  <div className="ai-empty">
                    <SmileOutlined className="ai-empty__icon" />
                    <p>{sentimentError ? '情绪数据读取失败' : '暂无情绪数据'}</p>
                    <p className="ai-empty__hint">缺失数据不代表情绪中性。</p>
                    {ai.data?.available ? <Button
                      type="primary"
                      size="small"
                      icon={<SmileOutlined />}
                      onClick={() =>
                        navigate(`/sentiment?tab=instrument&code=${encodeURIComponent(code || '')}`)
                      }
                    >
                      前往分析
                    </Button> : <Button onClick={() => handleTabChange('news')}>查看相关新闻</Button>}
                  </div>
                )}
              </Panel>
            </Col>
          </Row>
        )}

        {ai.data?.available && <Panel variant="default" className="ai-assistant-cta" padding="md">
          <RobotOutlined className="ai-assistant-cta__icon" />
          <span className="ai-assistant-cta__text">想问AI关于 {code} 的分析？</span>
          <Button
            type="primary"
            icon={<RobotOutlined />}
            onClick={() => navigate(`/chat?symbol=${encodeURIComponent(code || '')}`)}
          >
            打开AI助手
          </Button>
        </Panel>}
      </div>
            ),
          },
          {
            key: 'news',
            label: '新闻',
            // ─── 原 5) 相关新闻 ───
            children: (
      <Panel className="detail-section" title="相关新闻" padding="md">
        <NewsListPanel symbol={code || ''} limit={15} bare />
      </Panel>
            ),
          },
        ]}
      />
    </PageShell>
  );
}