import { useState, useEffect, useRef } from 'react';
import { useLocation, useParams, useNavigate, useSearchParams } from 'react-router-dom';
import './styles.css';
import { Row, Col, Statistic, Descriptions, Radio, Checkbox, Space, Alert, Button, message, Tabs } from 'antd';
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
import PageHeader from '@/components/PageHeader';
import ResponsiveGrid from '@/components/ResponsiveGrid';
import StatCard from '@/components/StatCard';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import ReturnTag from '@/components/ReturnTag';
import EmptyState from '@/components/EmptyState';
import NewsListPanel from '@/components/NewsListPanel';
import HelpTrigger from '@/components/HelpTrigger';
import HelpPopover from '@/components/HelpPopover';
import ThemeTag from '@/components/ThemeTag';
import LoadingBlock from '@/components/LoadingBlock';
import TypeAwareModules from '@/components/TypeAwareModules';
import { formatNumber } from '@/utils/format';
import { useSettingsStore } from '@/stores/settings';
import { getReturnColor } from '@/utils/color';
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
  { key: 'score', label: '评分' },
  { key: 'ai', label: 'AI 与情绪' },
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

export default function InstrumentDetail() {
  const { code } = useParams<{ code: string }>();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const fromList = location.state?.fromList;
  const listName = fromList === '/scores' ? '评分排名' : fromList === '/screen' ? '筛选结果' : null;
  const backButton = (
    <Button type="text" icon={<ArrowLeftOutlined />} className="ad-mb-3"
      onClick={() => listName ? navigate(-1) : navigate('/instruments')}>
      返回{listName ?? '标的列表'}
    </Button>
  );
  const { open } = useAIHelp();
  const queryClient = useQueryClient();
  const colorConvention = useSettingsStore((s) => s.colorConvention);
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
  const score = readableData(scoreQuery);
  const { isFavorite: serverIsFavorite, toggle } = useFavoriteStatus(code || '');
  /* Response: optimistic favorite flip — the UI reflects the new state on
     pointer-down instead of waiting for the network round-trip. We roll
     back on error and re-sync with the server result when it arrives. */
  const [optimisticFav, setOptimisticFav] = useState<boolean | null>(null);
  const isFavorite = optimisticFav ?? serverIsFavorite;
  const [timeRange, setTimeRange] = useState(120);
  const [adjusted, setAdjusted] = useState(true);

  /* Tab 状态入 URL query 支持深链（P1-6）；非法值回落默认 market。
     默认 tab 不写 query，保持旧链接 /instruments/:code 语义不变。 */
  const tabParam = searchParams.get('tab');
  const activeTab: DetailTabKey = DETAIL_TABS.some((t) => t.key === tabParam)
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
      setOptimisticFav(previous);
      message.error('操作失败');
    }
  };

  const { data: historyData, isLoading: historyLoading } = useQuery({
    queryKey: ['instrument-history', code, timeRange, adjusted],
    queryFn: () => marketApi.history(code || '', { limit: timeRange, adjusted }).then((r) => r.data),
    enabled: !!code,
    retry: 1,
  });

  const { data: indicator } = useQuery({
    queryKey: ['instrument-indicator', code],
    queryFn: () => marketApi.indicators(code || '').then((r) => r.data),
    enabled: !!code,
    retry: 1,
  });

  const { data: researchNotes, isLoading: notesLoading } = useQuery({
    queryKey: ['research-notes', code],
    queryFn: () => researchApi.getNotes(code || '').then((r) => r.data),
    enabled: !!code,
  });

  const { data: sentiment, isLoading: sentimentLoading } = useQuery({
    queryKey: ['sentiment', code],
    queryFn: () => researchApi.getSentiment(code || '').then((r) => r.data),
    enabled: !!code,
  });

  const generateMutation = useMutation({
    mutationFn: () => researchApi.generateNote(code || ''),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['research-notes', code] });
      // I2（2026-08-03）：生成是异步任务——15s / 30s 各轮询一次
      // invalidate，研报就绪后自动刷新，不再让用户手动刷新页面。
      message.success('研报生成中，完成后将自动展示（通常 1 分钟内）');
      window.setTimeout(() => {
        queryClient.invalidateQueries({ queryKey: ['research-notes', code] });
      }, 15_000);
      window.setTimeout(() => {
        queryClient.invalidateQueries({ queryKey: ['research-notes', code] });
      }, 30_000);
    },
    onError: (err: any) => {
      message.error(err?.response?.data?.detail || '生成失败');
    },
  });

  /* NOTE: hooks below must run on every render, including the loading /
     error / not-found branches, so React keeps a stable hook order across
     renders (otherwise error #310 fires when the early-return paths give
     way to the success path). */
  const safeHistoryItems = historyData?.items || [];

  /* Spatial consistency: when the user switches time range or复权 mode,
     keep the previous chart rendered underneath and cross-fade so the
     transition feels like the same panel turning over, not a hard cut. */
  const [prevHistoryItems, setPrevHistoryItems] = useState<typeof safeHistoryItems>([]);
  const [prevAdjusted, setPrevAdjusted] = useState(adjusted);
  const [fading, setFading] = useState(false);
  const isFirstRenderRef = useRef(true);
  useEffect(() => {
    if (isFirstRenderRef.current) {
      isFirstRenderRef.current = false;
      return;
    }
    /* When new data arrives, hold the previous snapshot for one frame, then
       cross-fade by overlaying old on top of new. */
    setPrevHistoryItems(safeHistoryItems);
    setPrevAdjusted(adjusted);
    setFading(true);
    const t = window.setTimeout(() => setFading(false), 320);
    return () => window.clearTimeout(t);
    /* We deliberately only re-run when the data or adjusted mode changes,
       not on every safeHistoryItems reference identity. */
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [historyData, adjusted]);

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
      contextData: buildInstrumentDetailContext(code, instrument, score, indicator, sentiment, timeRange),
      quickQuestions: getQuickQuestions('instrument_detail'),
    });
  };

  const latestNote: ResearchNote | null = researchNotes?.[0] || null;

  /* Primary hero KPI: latest close + day-over-day change derived from the
     history series (decimal semantics, matching ReturnTag). */
  const latestBar = safeHistoryItems[safeHistoryItems.length - 1];
  const prevBar = safeHistoryItems[safeHistoryItems.length - 2];
  const dayChange =
    latestBar && prevBar && prevBar.close !== 0
      ? (latestBar.close - prevBar.close) / prevBar.close
      : null;

  const metaParts = [
    instrument.category,
    instrument.sector,
    instrument.industry,
    instrument.exchange,
    instrument.fund_manager,
    instrument.fund_size ? `规模: ${formatFundSize(instrument.fund_size, instrument.market)}` : null,
    instrument.market_cap ? `市值: ${formatMarketCap(instrument.market_cap, instrument.market)}` : null,
  ].filter(Boolean);

  const heroStats = [
    {
      title: '1月收益',
      value: indicator?.return_1m,
      suffix: '%',
      color: (indicator?.return_1m ?? 0) >= 0 ? 'detail-kpi-rise' : 'detail-kpi-fall',
      term: 'return_1m',
    },
    { title: 'RSI14', value: indicator?.rsi14, suffix: undefined, color: 'detail-kpi-accent', term: 'rsi14' },
    { title: '波动率20日', value: indicator?.volatility_20d, suffix: '%', color: undefined, term: 'volatility_20d' },
    { title: '最大回撤', value: indicator?.max_drawdown_1y, suffix: '%', color: 'detail-kpi-fall', term: 'max_drawdown_1y' },
  ];

  // Percentage stats (return/volatility/drawdown) use decimal semantics, so ×100 here.
  const formatSigned = (v?: number | null) => {
    if (v == null) return '—';
    const pct = v * 100;
    return `${pct >= 0 ? '+' : ''}${pct.toFixed(2)}`;
  };

  return (
    <PageShell maxWidth="wide" className="instrument-detail">
      {backButton}
      <PageHeader
        eyebrow="标的详情"
        title={instrument.name}
        description={metaParts.join(' · ') || '—'}
        extra={
          <div className="detail-hero__actions">
            <Button onClick={() => navigate('/research-desk?symbol=' + encodeURIComponent(instrument.code))}>跟踪判断</Button>
            <Button
              type={isFavorite ? 'primary' : 'default'}
              icon={isFavorite ? <StarFilled /> : <StarOutlined />}
              onClick={handleToggleFavorite}
            >
              {isFavorite ? '已自选' : '加入自选'}
            </Button>
            <Button
              icon={<SearchOutlined />}
              onClick={() => navigate(`/screen?market=${encodeURIComponent(instrument.market || '')}&category=${encodeURIComponent(instrument.category || '')}`)}
            >
              查找类似标的
            </Button>
            {latestBar && (
              <div className="detail-hero__kpi">
                <div className="detail-hero__kpi-value tabular-nums">
                  {formatNumber(latestBar.close)}
                </div>
                <div className="detail-hero__kpi-label">最新价（{latestBar.trade_date}）</div>
                <div className="detail-hero__kpi-tag">
                  <ReturnTag value={dayChange} />
                </div>
              </div>
            )}
          </div>
        }
      />

      <div className="detail-hero">
        {/* hero 区 chip 是纯展示（当前页即该标的详情），用 static 中性变体，
            避免 accent 可点外观误导。 */}
        <InstrumentCodeTag code={instrument.code} name_zh={instrument.name_zh} variant="static" />
        {instrument.instrument_type && (
          <ThemeTag variant={instrument.instrument_type === 'ETF' ? 'default' : 'accent'}>
            {INSTRUMENT_TYPE_LABELS[instrument.instrument_type] || instrument.instrument_type}
          </ThemeTag>
        )}
        {instrument.market && <ThemeTag>{instrument.market}</ThemeTag>}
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
        {instrument.status && (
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

      {/* 2026-08-02 IA 调整（审计 P1-6）：纵向堆叠改为 tab 容器——
          行情与指标 / 评分 / AI 与情绪 / 新闻，tab 状态入 ?tab= 深链。 */}
      <Tabs
        className="instrument-detail__tabs"
        activeKey={activeTab}
        onChange={handleTabChange}
        items={[
          {
            key: 'market',
            label: '行情与指标',
            children: (
              <>
      {/* ─── 1) 行情核心区：K线 + 关键数据右栏（桌面双列，窄屏回落单列） ───
           2026-07-29 去卡片化 B 组：原「K线 Panel → 关键数据 SectionHeading+4卡
           → 技术指标 SectionHeading+Panel」三段纵向堆叠，合并为 K线 + 一个
           关键数据 Panel（4 张 hairline StatCard + 4 个增量指标，标题层级代替
           容器层级），桌面 ≥1200px 双列让首屏同时见到行情与核心指标。 */}
      <div className="detail-section instrument-detail__market-row">
        <Panel
          className="instrument-detail__market-kline"
          title="K线行情"
          padding="md"
          extra={<HelpTrigger tooltip="AI 解释K线" onClick={handleOpenHelp} />}
        >
        <div className="detail-toolbar">
          <Space size="large" wrap>
            <Space>
              <HelpPopover termKey="time_range" mode={mode}>时间范围</HelpPopover>：
              <Radio.Group
                value={timeRange}
                onChange={(e) => setTimeRange(e.target.value)}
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
            </Space>
            <Space>
              <span>技术指标：</span>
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
            </Space>
            <Space>
              <span>复权：</span>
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
            </Space>
          </Space>
        </div>
        {historyLoading && safeHistoryItems.length === 0 ? <LoadingBlock size="sm" /> : (
          safeHistoryItems.length ? (
            <div className="detail-chart-stack">
              <KLineChart data={safeHistoryItems} overlays={overlays} adjusted={adjusted} />
              {/* Cross-fade overlay: previous chart sits on top and fades out
                  while the new chart underneath is fully painted (Spatial
                  consistency: enter/exit same path). */}
              {fading && prevHistoryItems.length > 0 && (
                <div
                  className="detail-chart-fade"
                  aria-hidden
                >
                  <KLineChart data={prevHistoryItems} overlays={overlays} adjusted={prevAdjusted} />
                </div>
              )}
            </div>
          ) : (
            <Alert className="detail-chart__empty" message="暂无历史行情数据" type="info" showIcon />
          )
        )}
        </Panel>

        <Panel
          className="instrument-detail__market-kpi"
          title="关键数据"
          padding="md"
          extra={<HelpTrigger tooltip="AI 解释技术指标" onClick={handleOpenHelp} />}
        >
          <ResponsiveGrid cols={4} gap="md" className="instrument-detail__kpi-strip" stretch>
            {heroStats.map((stat) => (
              <div key={stat.title} className={stat.color}>
                <StatCard
                  title={stat.title}
                  value={
                    stat.value != null
                      ? // RSI14 is an absolute indicator value, not a decimal percentage.
                        stat.suffix === '%'
                        ? formatSigned(stat.value)
                        : stat.value.toFixed(1)
                      : '—'
                  }
                  suffix={stat.suffix}
                  term={stat.term}
                />
              </div>
            ))}
          </ResponsiveGrid>
          <div className="detail-indicator-grid instrument-detail__indicator-grid">
            {/* Incremental indicators only — 1月收益 / RSI14 / 波动率20日 /
                最大回撤 already live in the StatCard strip above. */}
            {[
              { title: <HelpPopover termKey="sharpe_1y" mode={mode}>夏普1年</HelpPopover>, value: indicator?.sharpe_1y, precision: 2 },
              { title: <HelpPopover termKey="return_3m" mode={mode}>3月收益</HelpPopover>, value: indicator?.return_3m != null ? indicator.return_3m * 100 : undefined, precision: 2, suffix: '%', color: getReturnColor(indicator?.return_3m, colorConvention) },
              { title: <HelpPopover termKey="return_1y" mode={mode}>1年收益</HelpPopover>, value: indicator?.return_1y != null ? indicator.return_1y * 100 : undefined, precision: 2, suffix: '%', color: getReturnColor(indicator?.return_1y, colorConvention) },
              { title: <HelpPopover termKey="ma5" mode={mode}>MA5</HelpPopover>, value: indicator?.ma5, precision: 2 },
            ].map((m, i) => (
              <div key={i} className="detail-indicator-item">
                <Statistic title={m.title} value={m.value} precision={m.precision} suffix={m.suffix} valueStyle={{ color: m.color }} />
              </div>
            ))}
          </div>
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
        <QueryStatusAlert label="评分模板" query={templates} />
        <QueryStatusAlert label="标的评分" query={scoreQuery} />
        {score ? (
          <>
          <p className="ad-text-small">
            评分交易日 {score.trade_date ?? '—'} · 市场 {score.market ?? instrument.market ?? '—'} · 模板 {templateName}
            {' · '}<LastUpdated prefix="刷新于" at={scoreQuery.dataUpdatedAt} />
          </p>
          <Row gutter={[16, 16]}>
            <Col xs={24} md={12}>
              <ScoreRadar data={score} />
            </Col>
            <Col xs={24} md={12}>
              {/* 去卡片化：原 Panel variant="minimal" 卡中卡，改为小标题 +
                  hairline 分隔（标题层级代替容器层级）。 */}
              <div className="instrument-detail__score-detail">
                <h3 className="instrument-detail__score-detail-title">评分详情</h3>
                <Descriptions column={1}>
                  <Descriptions.Item label={<HelpPopover termKey="composite_score" mode={mode}>综合评分</HelpPopover>}>{score.composite_score}</Descriptions.Item>
                  <Descriptions.Item label="原始排名">{score.rank_overall ?? '—'}</Descriptions.Item>
                  <Descriptions.Item label={<HelpPopover termKey="rank_category" mode={mode}>分类排名</HelpPopover>}>{score.rank_category ?? '—'}</Descriptions.Item>
                  <Descriptions.Item label={<HelpPopover termKey="score_return" mode={mode}>收益得分</HelpPopover>}>{score.score_return}</Descriptions.Item>
                  <Descriptions.Item label={<HelpPopover termKey="score_risk" mode={mode}>风险得分</HelpPopover>}>{score.score_risk}</Descriptions.Item>
                  <Descriptions.Item label={<HelpPopover termKey="score_sharpe" mode={mode}>夏普得分</HelpPopover>}>{score.score_sharpe}</Descriptions.Item>
                  <Descriptions.Item label={<HelpPopover termKey="score_liquidity" mode={mode}>流动性得分</HelpPopover>}>{score.score_liquidity}</Descriptions.Item>
                  <Descriptions.Item label={<HelpPopover termKey="score_trend" mode={mode}>趋势得分</HelpPopover>}>{score.score_trend}</Descriptions.Item>
                </Descriptions>
              </div>
            </Col>
          </Row>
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
            key: 'ai',
            label: 'AI 与情绪',
            // ─── 原 4) AI 分析（研报 / 情绪 / AI 助手 CTA） ───
            children: (
      <div className="detail-tab-panel detail-section">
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
                    disabled={generateMutation.isPending}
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
                    <p>暂无AI研报</p>
                    <p className="ai-empty__hint">点击上方"生成研报"按钮开始分析</p>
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
                {sentiment ? (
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
                    <p>暂无情绪数据</p>
                    <p className="ai-empty__hint">尚未采集该标的的情绪数据，可前往情绪页分析</p>
                    {/* 审计 P1-5：空态不再踢用户去找页面，直接带 code 跳单标情绪 Tab */}
                    <Button
                      type="primary"
                      size="small"
                      icon={<SmileOutlined />}
                      onClick={() =>
                        navigate(`/sentiment?tab=instrument&code=${encodeURIComponent(code || '')}`)
                      }
                    >
                      前往分析
                    </Button>
                  </div>
                )}
              </Panel>
            </Col>
          </Row>
        )}

        <Panel variant="default" className="ai-assistant-cta" padding="md">
          <RobotOutlined className="ai-assistant-cta__icon" />
          <span className="ai-assistant-cta__text">想问AI关于 {code} 的分析？</span>
          <Button
            type="primary"
            icon={<RobotOutlined />}
            onClick={() => navigate(`/chat?symbol=${encodeURIComponent(code || '')}`)}
          >
            打开AI助手
          </Button>
        </Panel>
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