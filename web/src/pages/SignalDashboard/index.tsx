import { CandidateBar } from '@/components/workflow/ResearchTools';
import './styles.css';
import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Table, Select, Row, Col, Space, Slider, Tooltip, message, Pagination } from 'antd';
import {
  CaretUpOutlined,
  CaretDownOutlined,
  MinusOutlined,
  StarFilled,
  LinkOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import FilterToolbar from '@/components/FilterToolbar';
import EmptyState from '@/components/EmptyState';
import ThemeTag, { ThemeTagVariant } from '@/components/ThemeTag';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import HelpTrigger from '@/components/HelpTrigger';
import ContextHint from '@/components/ContextHint';
import LoadingBlock from '@/components/LoadingBlock';
import DataFreshnessHint, { QueryStatusAlert, readableData } from '@/components/DataFreshnessHint';
import SignalDetailDrawer from '@/components/SignalDetailDrawer';
import ExportButton from '@/components/ExportButton';
import { useSignals } from '@/hooks/useSignals';
import { useAIHelp } from '@/hooks/useAIHelp';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { clickableRow, clickableProps } from '@/utils/a11y';
import { buildSignalDashboardContext } from '@/utils/helpContext';
import { getQuickQuestions } from '@/utils/helpPrompts';
import { signalDateSummary, signalDay } from '@/utils/signalEvidence';
import { formatRelative, formatDateTime } from '@/utils/datetime';
import { newsApi, signalApi } from '@/api';
import type { Signal } from '@/types/signal';
import type { EventSignal, NewsMarket } from '@/types/news';

const SIGNAL_VARIANTS: Record<string, ThemeTagVariant> = {
  BUY: 'rise',
  SELL: 'fall',
  HOLD: 'default',
};

const SIGNAL_LABELS: Record<string, string> = {
  BUY: '买入',
  SELL: '卖出',
  HOLD: '持有',
};

/**
 * WCAG SC 1.4.1 (Use of Color): BUY/SELL/HOLD must not rely on color alone.
 * Each variant gets a distinct icon (up / down / minus) that mirrors the
 * semantic direction; combined with the explicit text label, colorblind
 * users still get the signal from shape + words.
 */
const SIGNAL_ICONS: Record<string, React.ReactNode> = {
  BUY: <CaretUpOutlined aria-hidden="true" className="signal-dashboard__type-icon" />,
  SELL: <CaretDownOutlined aria-hidden="true" className="signal-dashboard__type-icon" />,
  HOLD: <MinusOutlined aria-hidden="true" className="signal-dashboard__type-icon" />,
};

const FAMILY_LABELS: Record<string, string> = {
  trend_following: '趋势跟踪',
  mean_reversion: '均值回归',
  momentum: '动量',
  volatility: '波动率',
  volume: '成交量',
  composite: '复合因子',
  cross_sectional: '横截面',
  event: '事件驱动',
};

/** Event category display labels (mirrors backend LLM prompt taxonomy). */
const EVENT_CATEGORY_LABELS: Record<string, string> = {
  earnings: '财报',
  'm&a': '并购',
  product: '产品',
  macro: '宏观',
  regulation: '监管',
  guidance: '指引',
  analyst: '分析师',
  legal: '法律',
  rumor: '传闻',
  geopolitics: '地缘',
  central_bank: '央行',
  election: '选举',
  trade_war: '贸易战',
  sanction: '制裁',
  other: '其他',
};

const EVENT_CATEGORY_OPTIONS = [
  { label: '全部', value: 'all' },
  ...Object.entries(EVENT_CATEGORY_LABELS).map(([value, label]) => ({ label, value })),
];

const MARKET_OPTIONS: { label: string; value: NewsMarket | 'all' }[] = [
  { label: '全部', value: 'all' },
  { label: 'A股', value: 'cn_a' },
  { label: '美股', value: 'us' },
  { label: '加密', value: 'crypto' },
];

const DIRECTION_VARIANTS: Record<EventSignal['signal_direction'], ThemeTagVariant> = {
  bullish: 'rise',
  bearish: 'fall',
  neutral: 'neutral',
};

const DIRECTION_ICONS: Record<EventSignal['signal_direction'], React.ReactNode> = {
  bullish: <CaretUpOutlined aria-hidden="true" className="signal-dashboard__type-icon" />,
  bearish: <CaretDownOutlined aria-hidden="true" className="signal-dashboard__type-icon" />,
  neutral: <MinusOutlined aria-hidden="true" className="signal-dashboard__type-icon" />,
};

const DIRECTION_LABELS: Record<EventSignal['signal_direction'], string> = {
  bullish: '看多',
  bearish: '看空',
  neutral: '中性',
};

function formatSummary(value: string | null, max = 120): string {
  if (!value) return '';
  const trimmed = value.replace(/\s+/g, ' ').trim();
  return trimmed.length > max ? `${trimmed.slice(0, max)}…` : trimmed;
}

/** 5-star importance indicator, shared by the desktop column and the
 *  mobile row-list side column. */
function ImportanceStars({ value }: { value: number | null }) {
  const filled = value ? Math.max(0, Math.min(5, value)) : 0;
  return (
    <span className="signal-dashboard__importance" aria-label={`重要性 ${filled} / 5`}>
      {Array.from({ length: 5 }).map((_, i) => (
        <StarFilled
          key={i}
          className={`signal-dashboard__star ${i < filled ? 'signal-dashboard__star--filled' : 'signal-dashboard__star--empty'}`}
          aria-hidden="true"
        />
      ))}
    </span>
  );
}

export default function SignalDashboard() {
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const signalsQuery = useSignals();
  const { isLoading, dataUpdatedAt } = signalsQuery;
  const signals = readableData(signalsQuery);
  const { open } = useAIHelp();
  const [familyFilter, setFamilyFilter] = useState<string>('all');
  const [typeFilter, setTypeFilter] = useState<string>('all');
  const [selectedSignal, setSelectedSignal] = useState<Signal | null>(null);
  // Client-side pagination state for the mobile row-lists (desktop
  // tables keep their own built-in pagination).
  const [signalPage, setSignalPage] = useState(1);
  const [eventPage, setEventPage] = useState(1);

  // Event signals state and filters
  const [eventCategoryFilter, setEventCategoryFilter] = useState<string>('all');
  const [eventMarketFilter, setEventMarketFilter] = useState<NewsMarket | 'all'>('all');
  const [eventImportanceMin, setEventImportanceMin] = useState<number>(1);

  const eventQuery = useQuery({
    queryKey: ['news-event-signals', eventMarketFilter, eventCategoryFilter, eventImportanceMin],
    queryFn: async () => {
      const params = {
        days: 7,
        limit: 50,
        market: eventMarketFilter === 'all' ? undefined : eventMarketFilter,
        event_category: eventCategoryFilter === 'all' ? undefined : [eventCategoryFilter],
        importance_min: eventImportanceMin as 1 | 2 | 3 | 4 | 5,
      };
      const res = await newsApi.eventSignals(params);
      return res.data;
    },
    refetchInterval: 60_000,
    staleTime: 60_000,
  });

  const {
    isLoading: eventSignalsLoading,
    dataUpdatedAt: eventSignalsUpdatedAt,
  } = eventQuery;

  const eventSignalsData = readableData(eventQuery);
  const eventSignals = useMemo<EventSignal[]>(() => eventSignalsData?.items ?? [], [eventSignalsData]);

  const filteredEventSignals = useMemo(() => {
    return eventSignals.filter((item) => {
      if (eventCategoryFilter !== 'all' && item.event_category !== eventCategoryFilter) {
        return false;
      }
      if (eventMarketFilter !== 'all' && item.market !== eventMarketFilter) {
        return false;
      }
      if (item.importance < eventImportanceMin) {
        return false;
      }
      return true;
    });
  }, [eventSignals, eventCategoryFilter, eventMarketFilter, eventImportanceMin]);

  const items = useMemo<Signal[]>(() => signals?.items ?? [], [signals]);

  const filteredItems = useMemo(() => {
    if (typeFilter === 'all' && familyFilter === 'all') {
      return items;
    }
    return items.filter((item) => {
      if (typeFilter !== 'all' && item.signal_type !== typeFilter) {
        return false;
      }
      if (familyFilter !== 'all' && item.strategy_type !== familyFilter) {
        return false;
      }
      return true;
    });
  }, [items, typeFilter, familyFilter]);

  const buyCount = filteredItems.filter((s) => s.signal_type === 'BUY').length;
  const sellCount = filteredItems.filter((s) => s.signal_type === 'SELL').length;
  const holdCount = filteredItems.filter((s) => s.signal_type === 'HOLD').length;

  // Mobile row-lists paginate client-side (desktop tables paginate
  // internally). Clamp the page so filtering can't leave an empty view.
  const MOBILE_PAGE_SIZE = 20;
  const safeSignalPage = Math.min(
    signalPage,
    Math.max(1, Math.ceil(filteredItems.length / MOBILE_PAGE_SIZE)),
  );
  const pagedSignals = filteredItems.slice(
    (safeSignalPage - 1) * MOBILE_PAGE_SIZE,
    safeSignalPage * MOBILE_PAGE_SIZE,
  );
  const safeEventPage = Math.min(
    eventPage,
    Math.max(1, Math.ceil(filteredEventSignals.length / MOBILE_PAGE_SIZE)),
  );
  const pagedEventSignals = filteredEventSignals.slice(
    (safeEventPage - 1) * MOBILE_PAGE_SIZE,
    safeEventPage * MOBILE_PAGE_SIZE,
  );

  const handleGenerateSignal = async (signal: EventSignal, symbol: string) => {
    try {
      await signalApi.generate({
        strategy_type: 'event',
        etf_code: symbol,
        event_signal_id: signal.id,
      });
      message.success(`已为 ${symbol} 生成事件驱动信号`);
    } catch (err) {
      message.error('生成信号失败，请稍后重试');
    }
  };

  const columns = [
    { title: '策略ID', dataIndex: 'strategy_id', width: 80, responsive: ['md'] as Array<'md' | 'lg' | 'xl' | 'sm' | 'xs' | 'xxl'>, render: (v: any) => <span className="tabular-nums">{v}</span> },
    {
      title: '标的',
      dataIndex: 'etf_code',
      render: (_: string, record: Signal) => (
        /* 行点击是开信号抽屉；chip 语义统一为跳标的详情，
           必须 stopPropagation 否则被 onRow 吃掉。 */
        <span
          className="instrument-code-tag--clickable"
          {...clickableProps(
            (e) => {
              e.stopPropagation();
              navigate(`/instruments/${record.etf_code}`);
            },
            { role: 'link' },
          )}
        >
          <InstrumentCodeTag code={record.etf_code} name={record.etf_name} name_zh={record.name_zh} />
        </span>
      ),
    },
    {
      title: '信号日期', dataIndex: 'trade_date',
      render: (v: unknown) => <span className="tabular-nums">{signalDay(v) ?? '—'}</span>,
    },
    {
      title: '行情截至', key: 'as_of_date',
      render: (_: unknown, record: Signal) => {
        const day = signalDay(record.trade_date);
        const anchor = signalDay(record.extra_data?.as_of_date);
        return (
          <span className="tabular-nums">
            {anchor ?? '未记录'}
            {day && anchor && anchor > day && <ThemeTag variant="warning">日期异常</ThemeTag>}
          </span>
        );
      },
    },
    {
      title: '信号',
      dataIndex: 'signal_type',
      render: (v: string) => (
        <ThemeTag variant={SIGNAL_VARIANTS[v]}>
          {/* WCAG SC 1.4.1: icon + text label so meaning isn't color-only */}
          {SIGNAL_ICONS[v]}
          <span>{SIGNAL_LABELS[v] || v}</span>
        </ThemeTag>
      ),
      width: 80,
    },
    {
      title: '强度',
      dataIndex: 'strength',
      width: 80,
      // Tiered tag mirrors the page hint: strength ≥ 70 counts as a strong signal.
      render: (v: number) => (
        <ThemeTag variant={v >= 70 ? 'accent' : 'neutral'}>
          <span className="tabular-nums">{v ?? '—'}</span>
        </ThemeTag>
      ),
    },
    {
      title: '',
      key: 'view-instrument',
      width: 80,
      render: (_: unknown, record: Signal) => (
        <span
          role="link"
          tabIndex={0}
          className="signal-dashboard__view-link"
          onClick={(e) => {
            e.stopPropagation();
            navigate(`/instruments/${record.etf_code}`);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              e.stopPropagation();
              navigate(`/instruments/${record.etf_code}`);
            }
          }}
        >
          查看标的
        </span>
      ),
    },
  ];

  const eventColumns = [
    {
      title: '事件分类',
      dataIndex: 'event_category',
      width: 100,
      render: (v: string) => {
        const label = v ? EVENT_CATEGORY_LABELS[v] || v : '未分类';
        return <ThemeTag variant="accent">{label}</ThemeTag>;
      },
    },
    {
      title: '标题',
      dataIndex: 'title',
      render: (v: string, record: EventSignal) => (
        /* 外链只挂标题/链接图标，整行不再跳外站（2026-08-25 收窄） */
        <span className="signal-dashboard__event-title">
          <LinkOutlined
            className="signal-dashboard__event-link"
            {...clickableProps((e) => {
              e.stopPropagation();
              window.open(record.url, '_blank', 'noopener,noreferrer');
            })}
          />
          <span
            {...clickableProps((e) => {
              e.stopPropagation();
              window.open(record.url, '_blank', 'noopener,noreferrer');
            }, { role: 'link' })}
          >
            {v}
          </span>
        </span>
      ),
    },
    {
      title: '来源+时间',
      dataIndex: 'source',
      width: 160,
      responsive: ['md'] as Array<'md' | 'lg' | 'xl' | 'sm' | 'xs' | 'xxl'>,
      render: (_: string, record: EventSignal) => (
        <div className="signal-dashboard__event-meta">
          <span>{record.source}</span>
          <Tooltip title={formatDateTime(record.published_at)}>
            <span className="signal-dashboard__event-time">
              {formatRelative(record.published_at)}
            </span>
          </Tooltip>
        </div>
      ),
    },
    {
      title: '重要性',
      dataIndex: 'importance',
      width: 110,
      render: (v: number | null) => <ImportanceStars value={v} />,
    },
    {
      title: '信号方向',
      dataIndex: 'signal_direction',
      width: 90,
      render: (v: EventSignal['signal_direction']) => (
        <ThemeTag variant={DIRECTION_VARIANTS[v]}>
          {DIRECTION_ICONS[v]}
          <span>{DIRECTION_LABELS[v]}</span>
        </ThemeTag>
      ),
    },
    {
      title: '标的',
      dataIndex: 'symbols',
      width: 180,
      render: (symbols: EventSignal['symbols']) => (
        <Space size="small" wrap className="signal-dashboard__symbols">
          {symbols.length > 0 ? (
            symbols.map((s) => (
              <span
                key={s.symbol}
                className="signal-dashboard__symbol-wrapper"
                {...clickableProps((e) => {
                  e.stopPropagation();
                  navigate(`/instruments/${s.symbol}`);
                })}
              >
                <InstrumentCodeTag
                  code={s.symbol}
                  name={s.name}
                  name_zh={s.name_zh}
                />
              </span>
            ))
          ) : (
            <span className="signal-dashboard__no-symbol">—</span>
          )}
        </Space>
      ),
    },
    {
      title: '摘要',
      dataIndex: 'summary',
      responsive: ['lg'] as Array<'lg' | 'xl' | 'md' | 'sm' | 'xs' | 'xxl'>,
      render: (v: string | null) => {
        const text = formatSummary(v);
        return (
          <Tooltip title={v || ''}>
            <span className="signal-dashboard__event-summary">{text || '—'}</span>
          </Tooltip>
        );
      },
    },
    {
      title: '',
      key: 'generate-signal',
      width: 80,
      render: (_: unknown, record: EventSignal) => {
        const firstSymbol = record.symbols[0]?.symbol;
        return (
          <span
            role="button"
            tabIndex={0}
            className="signal-dashboard__generate-link"
            {...clickableProps((e) => {
              e.stopPropagation();
              if (firstSymbol) {
                handleGenerateSignal(record, firstSymbol);
              } else {
                message.warning('该事件未关联标的');
              }
            })}
          >
            <ThunderboltOutlined /> 生成
          </span>
        );
      },
    },
  ];

  const handleOpenHelp = () => {
    open({
      pageType: 'signal_dashboard',
      pageTitle: '交易信号',
      contextData: buildSignalDashboardContext(filteredItems, columns),
      quickQuestions: getQuickQuestions('signal_dashboard'),
    });
  };

  const familyOptions = [
    { label: '全部家族', value: 'all' },
    ...Object.entries(FAMILY_LABELS).map(([key, label]) => ({ label, value: key })),
  ];

  const typeOptions = [
    { label: '全部信号', value: 'all' },
    { label: '买入', value: 'BUY' },
    { label: '卖出', value: 'SELL' },
    { label: '持有', value: 'HOLD' },
  ];

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <PageHeader
        eyebrow="交易"
        title="信号看板"
        description="在最近 50 条信号中筛选，点击行可核对行情日期与入库时间。"
        extra={<DataFreshnessHint at={signals ? dataUpdatedAt : undefined} prefix="上次刷新" />}
      />

      <div className="phase5c-kpi-strip phase5c-kpi-strip--cols-3">
        {[
          { title: '买入信号', value: buyCount, color: 'rise' },
          { title: '卖出信号', value: sellCount, color: 'fall' },
          { title: '持有信号', value: holdCount, color: 'primary' },
        ].map((m) => (
          <div key={m.title} className="phase5c-kpi-cell">
            <div className="phase5c-kpi-cell__label">{m.title}</div>
            <div className={`phase5c-kpi-cell__value tabular-nums phase5c-kpi-cell__value--${m.color}`}>
              {signals?.items ? m.value : '—'}
            </div>
          </div>
        ))}
      </div>

      <div data-onboard="signals-panel">
        <Panel
          variant="default"
          title="最新交易信号"
          extra={
            <Space size="small">
              <HelpTrigger tooltip="AI 解释信号含义" onClick={handleOpenHelp} />
              <ExportButton
                rows={filteredItems.map(({ extra_data, ...row }) => ({
                  ...row, as_of_date: signalDay(extra_data?.as_of_date),
                }))}
                filename={`signals-${
                  typeFilter !== 'all' || familyFilter !== 'all'
                    ? `${typeFilter}-${familyFilter}`
                    : 'all'
                }`}
                headers={['strategy_id', 'etf_code', 'etf_name', 'trade_date', 'as_of_date', 'signal_type', 'strength', 'strategy_type']}
                successPrefix="已导出信号"
              />
            </Space>
          }
        >
          <ContextHint
            hintId="signal-dashboard-table"
            title="信号怎么读"
            placement="top"
            trigger="click"
            content={
              <>
                行情截至指策略使用的最后一根日线日期。强度达到 70 的信号会高亮，分值不代表获利概率。
              </>
            }
          >
            <FilterToolbar total={signals?.items ? filteredItems.length : undefined} className="signal-dashboard__toolbar">
              <Row gutter={[12, 12]}>
                <Col xs={12} sm={8} md={6}>
                  <Select
                    aria-label="信号类型"
                    value={typeFilter}
                    onChange={setTypeFilter}
                    options={typeOptions}
                    className="ad-w-full"
                  />
                </Col>
                <Col xs={12} sm={8} md={6}>
                  <Select
                    aria-label="策略家族"
                    value={familyFilter}
                    onChange={setFamilyFilter}
                    options={familyOptions}
                    placeholder="按策略家族筛选"
                    className="ad-w-full"
                  />
                </Col>
              </Row>
            </FilterToolbar>
          </ContextHint>

          <CandidateBar rows={filteredItems.map(s=>({code:s.etf_code,name:s.etf_name}))} />
          {filteredItems.length > 0 && (
            <p className="rf-note">
              {new Set(filteredItems.map(s => s.etf_code)).size} 只标的 · {signalDateSummary(filteredItems)}
            </p>
          )}
          <QueryStatusAlert label="交易信号" query={signalsQuery} />
          {!signals?.items ? (
            signalsQuery.isPending ? <LoadingBlock size="md" /> : signalsQuery.isError ? null : <span>信号数据未知</span>
          ) : isMobile ? (
            /* Mobile: hairline row-list. Row click opens the same
               SignalDetailDrawer as desktop rows. */
            <>
              <div className="row-list">
                {pagedSignals.map((record) => (
                  <div
                    key={record.id}
                    {...clickableRow(() => setSelectedSignal(record), { role: 'button' })}
                    className="hairline-row hairline-row--clickable signal-dashboard-mrow"
                  >
                    <div className="signal-dashboard-mrow__main">
                      <div className="signal-dashboard-mrow__title">
                        <InstrumentCodeTag
                          code={record.etf_code}
                          name={record.etf_name}
                          name_zh={record.name_zh}
                        />
                      </div>
                      <div className="signal-dashboard-mrow__meta">
                        <span className="tabular-nums">信号 {signalDay(record.trade_date) ?? '—'}</span>
                        <span className="tabular-nums">行情 {signalDay(record.extra_data?.as_of_date) ?? '未记录'}</span>
                        {record.strategy_type && (
                          <span>{FAMILY_LABELS[record.strategy_type] ?? record.strategy_type}</span>
                        )}
                      </div>
                    </div>
                    <div className="signal-dashboard-mrow__side">
                      <ThemeTag variant={SIGNAL_VARIANTS[record.signal_type]}>
                        {SIGNAL_ICONS[record.signal_type]}
                        <span>{SIGNAL_LABELS[record.signal_type] || record.signal_type}</span>
                      </ThemeTag>
                      <span className="signal-dashboard-mrow__strength tabular-nums">
                        强度 {record.strength ?? '—'}
                      </span>
                    </div>
                  </div>
                ))}
                {filteredItems.length === 0 && !isLoading && (
                  <EmptyState title="暂无信号" description="当前没有符合条件的交易信号" />
                )}
              </div>
              <Pagination
                current={safeSignalPage}
                pageSize={MOBILE_PAGE_SIZE}
                total={filteredItems.length}
                onChange={setSignalPage}
                size="small"
                showSizeChanger={false}
                className="signal-dashboard__pagination"
              />
            </>
          ) : (
          <div className="ad-table-scroll">
            <Table
              dataSource={filteredItems}
              columns={columns}
              rowKey="id"
              size="small"
              loading={isLoading}
              scroll={{ x: 'max-content' }}
              pagination={{ pageSize: 20 }}
              locale={{
                emptyText: <EmptyState title="暂无信号" description="当前没有符合条件的交易信号" />,
              }}
              // Row click opens the signal detail drawer. To navigate to
              // the underlying instrument detail page, use the explicit
              // "查看标的" link in the right-most column.
              onRow={(record) => clickableRow(() => setSelectedSignal(record))}
            />
          </div>
          )}
        </Panel>
      </div>

      {/* Event-driven signals panel */}
      <div data-onboard="event-signals-panel" className="signal-dashboard__event-panel">
        <Panel
          variant="default"
          title="事件信号"
          extra={
            <Space size="small">
              <DataFreshnessHint at={eventSignalsData ? eventSignalsUpdatedAt : undefined} prefix="上次刷新" />
              <ExportButton
                rows={filteredEventSignals as unknown as Record<string, unknown>[]}
                filename={`event-signals-${eventCategoryFilter}-${eventMarketFilter}`}
                headers={['id', 'title', 'source', 'published_at', 'market', 'event_category', 'importance', 'signal_direction']}
                successPrefix="已导出事件信号"
              />
            </Space>
          }
        >
          <ContextHint
            hintId="event-signals-table"
            title="事件信号怎么读"
            placement="top"
            trigger="click"
            content={
              <>
                事件信号从分类新闻中提炼，标注方向、重要性及受影响标的。每 60 秒自动刷新，点击标题可阅读原文，点击「生成」可为首个关联标的创建事件驱动策略信号。
              </>
            }
          >
            <FilterToolbar total={eventSignalsData?.items ? filteredEventSignals.length : undefined} className="signal-dashboard__toolbar">
              <Row gutter={[12, 12]} align="middle">
                <Col xs={12} sm={8} md={5}>
                  <Select
                    aria-label="事件分类"
                    value={eventCategoryFilter}
                    onChange={setEventCategoryFilter}
                    options={EVENT_CATEGORY_OPTIONS}
                    placeholder="事件分类"
                    className="ad-w-full"
                  />
                </Col>
                <Col xs={12} sm={8} md={4}>
                  <Select
                    aria-label="市场"
                    value={eventMarketFilter}
                    onChange={setEventMarketFilter}
                    options={MARKET_OPTIONS}
                    placeholder="市场"
                    className="ad-w-full"
                  />
                </Col>
                <Col xs={24} sm={8} md={6}>
                  <div className="signal-dashboard__importance-filter">
                    <span className="signal-dashboard__importance-label">重要性 ≥ {eventImportanceMin}</span>
                    <Slider
                      min={1}
                      max={5}
                      step={1}
                      value={eventImportanceMin}
                      onChange={setEventImportanceMin}
                      marks={{ 1: '1', 5: '5' }}
                    />
                  </div>
                </Col>
              </Row>
            </FilterToolbar>
          </ContextHint>

          <QueryStatusAlert label="事件信号" query={eventQuery} />
          {!eventSignalsData?.items ? (
            eventQuery.isPending ? <LoadingBlock size="md" /> : eventQuery.isError ? null : <span>信号数据未知</span>
          ) : isMobile ? (
            /* Mobile: hairline row-list. 点标题开原文（外链唯一入口）；
               生成 stays as an inline action in the meta line. */
            <>
              <div className="row-list">
                {pagedEventSignals.map((record) => {
                  const firstSymbol = record.symbols[0]?.symbol;
                  return (
                    <div
                      key={record.id}
                      /* 2026-08-25：整行跳外站太隐晦，行不再可点；
                         外链收窄为标题触发。 */
                      className="hairline-row signal-dashboard-mrow"
                    >
                      <div className="signal-dashboard-mrow__main">
                        <div className="signal-dashboard-mrow__title">
                          <span
                            {...clickableProps(
                              () => window.open(record.url, '_blank', 'noopener,noreferrer'),
                              { role: 'link' },
                            )}
                          >
                            {record.title}
                          </span>
                        </div>
                        <div className="signal-dashboard-mrow__meta">
                          <ThemeTag variant="accent">
                            {record.event_category
                              ? EVENT_CATEGORY_LABELS[record.event_category] || record.event_category
                              : '未分类'}
                          </ThemeTag>
                          <span>{record.source}</span>
                          <span>{formatRelative(record.published_at)}</span>
                          <span
                            role="button"
                            tabIndex={0}
                            className="signal-dashboard__generate-link"
                            {...clickableProps((e) => {
                              e.stopPropagation();
                              if (firstSymbol) {
                                handleGenerateSignal(record, firstSymbol);
                              } else {
                                message.warning('该事件未关联标的');
                              }
                            })}
                          >
                            <ThunderboltOutlined /> 生成
                          </span>
                        </div>
                      </div>
                      <div className="signal-dashboard-mrow__side">
                        <ThemeTag variant={DIRECTION_VARIANTS[record.signal_direction]}>
                          {DIRECTION_ICONS[record.signal_direction]}
                          <span>{DIRECTION_LABELS[record.signal_direction]}</span>
                        </ThemeTag>
                        <span className="signal-dashboard-mrow__stars">
                          <ImportanceStars value={record.importance} />
                        </span>
                      </div>
                    </div>
                  );
                })}
                {filteredEventSignals.length === 0 && !eventSignalsLoading && (
                  <EmptyState
                    title="暂无事件信号"
                    description="当前没有符合条件的事件驱动信号，请调整筛选或稍后重试"
                  />
                )}
              </div>
              <Pagination
                current={safeEventPage}
                pageSize={MOBILE_PAGE_SIZE}
                total={filteredEventSignals.length}
                onChange={setEventPage}
                size="small"
                showSizeChanger={false}
                className="signal-dashboard__pagination"
              />
            </>
          ) : (
          <div className="ad-table-scroll">
            <Table
              dataSource={filteredEventSignals}
              columns={eventColumns}
              rowKey="id"
              size="small"
              loading={eventSignalsLoading}
              scroll={{ x: 'max-content' }}
              pagination={{ pageSize: 20 }}
              locale={{
                emptyText: (
                  <EmptyState
                    title="暂无事件信号"
                    description="当前没有符合条件的事件驱动信号，请调整筛选或稍后重试"
                  />
                ),
              }}
              /* 2026-08-25：整行点击 window.open 外站太隐晦，已移除；
                 外链收窄为「标题 / 链接图标」触发。 */
            />
          </div>
          )}
        </Panel>
      </div>

      <SignalDetailDrawer
        signal={selectedSignal}
        onClose={() => setSelectedSignal(null)}
      />
    </PageShell>
  );
}
