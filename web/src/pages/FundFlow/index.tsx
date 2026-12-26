import { useMarketQuery } from '@/hooks/useMarketQuery';
import ErrorState from '@/components/ErrorState';
import MarketSummary from '@/components/MarketSummary';
import './styles.css';

import { useMemo, useState } from 'react';
import dayjs from 'dayjs';
import {
  Table,
  List,
  Tabs,
  Button,
  DatePicker, Pagination, Segmented,
  Space,
  Collapse,
  Tooltip,
  Tag,
} from 'antd';
import {
  ReloadOutlined,
  RiseOutlined,
  FallOutlined,
  StockOutlined,
  AppstoreOutlined,
  FundOutlined,
  ExperimentOutlined,
  CaretRightOutlined,
  FireOutlined,
} from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { useNavigate } from 'react-router-dom';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import SectionHeading from '@/components/SectionHeading';
import StatCard from '@/components/StatCard';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import LoadingBlock from '@/components/LoadingBlock';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import InstrumentQuickSheet, { type QuickMetric } from '@/components/BottomSheet/InstrumentQuickSheet';
import Sparkline from '@/components/Sparkline';
import ExportButton from '@/components/ExportButton';
import ThemeTag from '@/components/ThemeTag';
import ReturnTagPct from '@/components/ReturnTagPct';
import { useChartMotion } from '@/hooks/useChartMotion';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { clickableRow } from '@/utils/a11y';
import { NULL_PLACEHOLDER, formatNumber } from '@/utils/format';
import {
  useFundFlowMarket, fundFlowApi, useFlowPage,
  useFundFlowIndividualHistory,
  useRefreshFundFlow,
  sortField,
  type IndividualFundFlow,
  type SectorFundFlow,
  type EtfFundFlow,
  type FlowSignal,
  type SectorType,
} from '@/api/fundFlow';

/* =============================================================================
 * Helpers
 * =========================================================================== */

/** Money in 万 / 亿. Returns em-dash for null. Sign is preserved. */
function formatMoney(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return NULL_PLACEHOLDER;
  const abs = Math.abs(v);
  const sign = v < 0 ? '-' : '';
  if (abs >= 1e8) return `${sign}${(abs / 1e8).toFixed(digits)} 亿`;
  if (abs >= 1e4) return `${sign}${(abs / 1e4).toFixed(digits)} 万`;
  return `${sign}${abs.toFixed(digits)}`;
}

/** Percent value with optional sign. */
function formatPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return NULL_PLACEHOLDER;
  const sign = v > 0 ? '+' : '';
  return `${sign}${v.toFixed(digits)}%`;
}

/** Decide rise (positive) / fall (negative) / neutral given a numeric flow. */
function signClass(v: number | null | undefined): 'rise' | 'fall' | 'neutral' {
  if (v === null || v === undefined || v === 0 || Number.isNaN(v)) return 'neutral';
  return v > 0 ? 'rise' : 'fall';
}

/** Composite-score classes — same threshold scheme as the spec (>20 / <-20 / mid). */
function scoreClass(v: number | null | undefined): 'rise' | 'fall' | 'neutral' {
  if (v === null || v === undefined || Number.isNaN(v)) return 'neutral';
  if (v > 20) return 'rise';
  if (v < -20) return 'fall';
  return 'neutral';
}

/** Premium / discount classification (±0.5%). */
function premiumClass(v: number | null | undefined): 'rise' | 'fall' | 'neutral' {
  if (v === null || v === undefined || Number.isNaN(v)) return 'neutral';
  if (v > 0.5) return 'rise';
  if (v < -0.5) return 'fall';
  return 'neutral';
}

/* =============================================================================
 * Row components
 * =========================================================================== */

/** Sparkline cell that lazily fetches the individual-flow history. */
function FlowSparklineCell({tsCode, asOf}: {tsCode:string; asOf:string}) {
  const { data, isLoading, isError, refetch } = useFundFlowIndividualHistory(tsCode, 7);
  if (isLoading) {
    return <LoadingBlock size="sm" style={{ width: 80, height: 20 }} />;
  }
  if (isError) return <Button size="small" onClick={() => void refetch()}>趋势读取失败，重试</Button>;
  const usable = (data ?? []).filter(row => row.trade_date <= asOf && row.main_net_inflow != null)
    .sort((a,b) => a.trade_date.localeCompare(b.trade_date));
  if (usable.length < 2) return <span className="market-note">可比观测不足</span>;
  return <span className="market-note">{usable[0].trade_date} 至 {usable[usable.length-1].trade_date} · {usable.length} 期
    <Sparkline data={usable.map(r => r.main_net_inflow)} width={116} height={24}/></span>;
}

/** Composite-score breakdown (rendered inside the signals expandable row). */
function ScoreBreakdown({ breakdown }: { breakdown: Record<string, number> }) {
  const entries = Object.entries(breakdown ?? {});
  if (entries.length === 0) {
    return <div className="ad-text-tertiary ad-text-small">无细分数据</div>;
  }
  // Map score contributions to a 0–1 ratio bar. We assume individual drivers are
  // bounded in [-100, 100]; normalise by max-abs for visualisation.
  const maxAbs = entries.reduce((m, [, v]) => Math.max(m, Math.abs(v)), 1);
  return (
    <div className="fund-flow__breakdown">
      {entries.map(([k, v]) => {
        const cls = signClass(v);
        const ratio = Math.min(1, Math.abs(v) / maxAbs);
        return (
          <div key={k} className="fund-flow__breakdown-item">
            <span className="fund-flow__breakdown-label">{k}</span>
            <div className="fund-flow__breakdown-bar">
              <div
                className={`fund-flow__breakdown-bar__fill fund-flow__breakdown-bar__fill--${cls}`}
                style={{ transform: `scaleX(${ratio.toFixed(3)})` }}
              />
            </div>
            <span
              className={`fund-flow__breakdown-value ${
                cls === 'rise'
                  ? 'fund-flow__money--rise'
                  : cls === 'fall'
                  ? 'fund-flow__money--fall'
                  : ''
              }`}
            >
              {v > 0 ? '+' : ''}
              {v.toFixed(1)}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function sampleTitle(market: string, count?: number | null) {
  if (count == null) return market + '市净流入 · 样本量未知';
  if (count === 0) return market + '市净流入 · 无有效样本';
  return market + '市样本净流入 · ' + count.toLocaleString('zh-CN') + ' 只';
}

/** Pct chip next to a money value (used inside a StatCard's `suffix` slot). */
function PctChip({ value }: { value: number | null | undefined }) {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return null; // the StatCard value already renders the '—' placeholder
  }
  const cls = value > 0 ? 'rise' : value < 0 ? 'fall' : 'flat';
  return (
    <span className={`fund-flow__kpi-pct fund-flow__kpi-pct--${cls}`}>
      {value > 0 ? '+' : ''}
      {value.toFixed(2)}%
    </span>
  );
}

/** Muted em-dash cell for null values — de-emphasised vs real numbers. */
function NullCell() {
  return <span className="fund-flow__null-cell">{NULL_PLACEHOLDER}</span>;
}

/** Money cell that falls back to the muted null dash. */
function moneyCell(v: number | null | undefined) {
  if (v === null || v === undefined || Number.isNaN(v)) return <NullCell />;
  return (
    <span className={`fund-flow__money fund-flow__money--${signClass(v)}`}>
      {formatMoney(v)}
    </span>
  );
}

/* =============================================================================
 * Main page
 * =========================================================================== */

export default function FundFlowPage() {
  const navigate = useNavigate();
  // Injects the shared `.adx-motion` stylesheet (Apple-pattern press/hover).
  useChartMotion();
  const isMobile = useIsMobile();

  // Single shared date — drives market, individual, sector, etf, signals tables.
  const {params, update, choice, positive} = useMarketQuery();
  const dateText = params.get('date');
  const date = dateText && dayjs(dateText).format('YYYY-MM-DD') === dateText ? dayjs(dateText) : null;
  const tab = choice('tab',['individual','sector','etf'] as const,'individual');
  const page = positive('page');
  const signalPage = positive('signalPage');
  const signalOrder = choice('score',['asc','desc'] as const,'desc');
  const order = params.get('order');
  const sortKey = order && /^-?(main_net_inflow|price|premium_rate|shares_change|inferred_net_inflow)$/.test(order) ? order : null;
  const setOrder = (key:string | null) => update({order:key,page:null});
  const dateParam = date ? date.format('YYYY-MM-DD') : undefined;

  // Header refresh — invalidate all fund-flow keys.
  const refreshAll = useRefreshFundFlow();

  /* --- Section 1: market KPIs --- */
  const marketQuery = useFundFlowMarket(dateParam);
  const { data:market, isLoading:marketLoading } = marketQuery;
  const signalQuery = useFlowPage('signals', fundFlowApi.signalsList, {
    trade_date:dateParam, sort:sortField('composite_score',signalOrder), page:signalPage,page_size:20,
  }, true);
  const signalRows = useMemo(() => signalQuery.data?.items ?? [],[signalQuery.data]);
  const signalLoading = signalQuery.isLoading;

  // 移动端信号行点击 → 速览 BottomSheet（细分在移动端原本不可达：
  // 桌面靠 expandable 行展开 ScoreBreakdown，移动列表没有展开交互，
  // 改为把综合得分 + 细分前几项塞进 QuickSheet 的 metrics）
  const [quickSignal, setQuickSignal] = useState<FlowSignal | null>(null);

  // Individual: per-board sub-tabs.
  const INDIVIDUAL_BOARDS = ['全部', '沪市', '深市', '创业板', '科创板', '北交所'] as const;
  type IndividualBoard = (typeof INDIVIDUAL_BOARDS)[number];
  const BOARD_TO_MARKET: Record<IndividualBoard, string | undefined> = {
    全部: undefined,
    沪市: 'SH',
    深市: 'SZ',
    创业板: 'CYB',
    科创板: 'KCB',
    北交所: 'BJ',
  };
  const board = choice('board', INDIVIDUAL_BOARDS,'全部');
  const SECTOR_TYPES: SectorType[] = ['行业', '概念', '地域'];
  const sectorType = choice('type',SECTOR_TYPES,'行业');
  const base = {trade_date:dateParam, page, page_size:20};
  const fundsOrder = sortKey?.includes('main_net_inflow') ? sortKey : '-main_net_inflow';
  const etfOrder = sortKey && !sortKey.includes('main_net_inflow') ? sortKey : '-inferred_net_inflow';
  const individualQuery = useFlowPage('individual', fundFlowApi.individualList,
    {...base, sort: fundsOrder, market: BOARD_TO_MARKET[board]}, tab === 'individual');
  const sectorQuery = useFlowPage('sector', fundFlowApi.sectorList,
    {...base, sector_type:sectorType,sort:fundsOrder},tab === 'sector');
  const etfQuery = useFlowPage('etf', fundFlowApi.etfList, {...base, sort:etfOrder}, tab === 'etf');
  const active = {individual:individualQuery, sector:sectorQuery, etf:etfQuery}[tab];
  const individualRows = individualQuery.data?.items ?? [];
  const sectorRows = sectorQuery.data?.items ?? [];
  const etfRows = etfQuery.data?.items ?? [];
  const individualLoading = individualQuery.isLoading;
  const sectorLoading = sectorQuery.isLoading;
  const etfLoading = etfQuery.isLoading;
  const etfMissing = tab === 'etf' && etfRows.length > 0 && etfRows.every(row => row.inferred_net_inflow == null);
  const detailDate = active.data?.items[0]?.trade_date;
  const signalDate = signalRows[0]?.trade_date;
  const signalPager = {current:signalPage,pageSize:20,total:signalQuery.data?.total,showSizeChanger:false,hideOnSinglePage:true,simple:isMobile,
    onChange:(signalPage:number) => update({signalPage})};
  const detailPager = {current:page,pageSize:20,total:active.data?.total,showSizeChanger:false,hideOnSinglePage:true,simple:isMobile,
    onChange:(page:number) => update({page})};
  const showSort = (field:string, key:string) => field === key ? 'ascend' : field === '-' + key ? 'descend' : null;

  /* ============================================================
   * Columns
   * ============================================================ */

  const signalColumns = useMemo<ColumnsType<FlowSignal>>(() => {
    const all: ColumnsType<FlowSignal> = [
    {
      title: '代码',
      dataIndex: 'ts_code',
      key: 'ts_code',
      width: 130,
      render: (_, record) => (
        <InstrumentCodeTag code={record.ts_code} name={record.name ?? undefined} />
      ),
    },
    {
      title: '综合得分',
      dataIndex: 'composite_score',
      key: 'composite_score',
      width: 110,

      render: (v: number) => {
        const cls = scoreClass(v);
        return (
          <span className="fund-flow__score-cell">
            <span className={`fund-flow__score-cell__chip fund-flow__score-cell__chip--${cls}`}>
              {v > 0 ? '+' : ''}
              {v.toFixed(1)}
            </span>
          </span>
        );
      },
    },
    {
      title: '主力净流入',
      dataIndex: 'main_net_inflow',
      key: 'main_net_inflow',
      width: 130,
      render: (v: number | null) => moneyCell(v),
    },
    {
      title: '融资变化',
      dataIndex: 'margin_net_change',
      key: 'margin_net_change',
      width: 120,
      render: (v: number | null) => moneyCell(v),
    },
    {
      title: '龙虎榜净买',
      dataIndex: 'lhb_net_buy',
      key: 'lhb_net_buy',
      width: 120,
      render: (v: number | null) => moneyCell(v),
    },
    {
      title: '股东户数变化',
      dataIndex: 'shareholder_count_change',
      key: 'shareholder_count_change',
      width: 130,
      // Fewer shareholders → more concentrated → bullish. Invert the colour cue.
      render: (v: number | null) =>
        v === null || v === undefined || Number.isNaN(v) ? (
          <NullCell />
        ) : (
          <span className={`fund-flow__money fund-flow__money--${signClass(-v)}`}>
            {formatNumber(v, 0)}
          </span>
        ),
    },
    {
      title: 'AH 溢价',
      dataIndex: 'ah_premium',
      key: 'ah_premium',
      width: 100,
      render: (v: number | null) =>
        v === null || v === undefined || Number.isNaN(v) ? (
          <NullCell />
        ) : (
          <ReturnTagPct value={v} />
        ),
    },
    {
      title: '大宗交易净买',
      dataIndex: 'block_trade_net',
      key: 'block_trade_net',
      width: 120,
      render: (v: number | null) => moneyCell(v),
    },
    ];
    /* Hide disclosure-driven columns (融资变化 / 股东户数变化 / AH 溢价 /
       大宗交易净买 …) when every row is null — a column of em-dashes is
       noise. Columns reappear automatically once the feed has data. */
    if (signalRows.length === 0) return all;
    return all.filter((col) => {
      const key = (col as { dataIndex?: string }).dataIndex;
      if (!key) return true;
      return signalRows.some((r) => {
        const v = (r as unknown as Record<string, unknown>)[key];
        return v !== null && v !== undefined;
      });
    });
  }, [signalRows]);

  const individualColumns: ColumnsType<IndividualFundFlow> = [
    {
      title: '代码',
      dataIndex: 'ts_code',
      key: 'ts_code',
      width: 110,
      fixed: 'left',
      render: (_, record) => (
        <InstrumentCodeTag code={record.ts_code} name={record.name ?? undefined} />
      ),
    },
    {
      title: '主力净流入',
      dataIndex: 'main_net_inflow',
      key: 'main_net_inflow',
      width: 130,
      sorter: true, sortOrder: showSort(fundsOrder, 'main_net_inflow'),
      render: (v: number) => (
        <span className={`fund-flow__money fund-flow__money--${signClass(v)}`}>
          {formatMoney(v)}
        </span>
      ),
    },
    {
      title: '主力净占比',
      dataIndex: 'main_net_pct',
      key: 'main_net_pct',
      width: 110,
      render: (v: number) => <ReturnTagPct value={v} />,
    },
    {
      title: '超大单',
      dataIndex: 'super_large_net',
      key: 'super_large_net',
      width: 120,
      render: (v: number) => (
        <span className={`fund-flow__money fund-flow__money--${signClass(v)}`}>
          {formatMoney(v)}
        </span>
      ),
    },
    {
      title: '大单',
      dataIndex: 'large_net',
      key: 'large_net',
      width: 120,
      render: (v: number) => (
        <span className={`fund-flow__money fund-flow__money--${signClass(v)}`}>
          {formatMoney(v)}
        </span>
      ),
    },
    {
      title: '中单',
      dataIndex: 'medium_net',
      key: 'medium_net',
      width: 120,
      render: (v: number) => (
        <span className={`fund-flow__money fund-flow__money--${signClass(v)}`}>
          {formatMoney(v)}
        </span>
      ),
    },
    {
      title: '小单',
      dataIndex: 'small_net',
      key: 'small_net',
      width: 120,
      render: (v: number) => (
        <span className={`fund-flow__money fund-flow__money--${signClass(v)}`}>
          {formatMoney(v)}
        </span>
      ),
    },
    {
      title: '来源',
      dataIndex: 'source',
      key: 'source',
      width: 90,
      render: (v: string) => (
        <Tag color={v === 'akshare' ? 'geekblue' : 'gold'}>{v}</Tag>
      ),
    },
  ];

  const sectorColumns: ColumnsType<SectorFundFlow> = [
    {
      title: '板块',
      dataIndex: 'sector_name',
      key: 'sector_name',
      width: 180,
      fixed: 'left',
    },
    {
      title: '类型',
      dataIndex: 'sector_type',
      key: 'sector_type',
      width: 90,
      render: (v: SectorType) => (
        <ThemeTag variant={v === '行业' ? 'accent' : v === '概念' ? 'default' : 'warning'}>
          {v}
        </ThemeTag>
      ),
    },
    {
      title: '主力净流入',
      dataIndex: 'main_net_inflow',
      key: 'main_net_inflow',
      width: 130,
      sorter: true, sortOrder: showSort(fundsOrder, 'main_net_inflow'),
      render: (v: number) => (
        <span className={`fund-flow__money fund-flow__money--${signClass(v)}`}>
          {formatMoney(v)}
        </span>
      ),
    },
    {
      title: '净占比',
      dataIndex: 'main_net_pct',
      key: 'main_net_pct',
      width: 110,
      render: (v: number) => <ReturnTagPct value={v} />,
    },
    {
      title: '超大单',
      dataIndex: 'super_large_net',
      key: 'super_large_net',
      width: 120,
      render: (v: number) => (
        <span className={`fund-flow__money fund-flow__money--${signClass(v)}`}>
          {formatMoney(v)}
        </span>
      ),
    },
    {
      title: '大单',
      dataIndex: 'large_net',
      key: 'large_net',
      width: 120,
      render: (v: number) => (
        <span className={`fund-flow__money fund-flow__money--${signClass(v)}`}>
          {formatMoney(v)}
        </span>
      ),
    },
    {
      title: '领涨股',
      dataIndex: 'leading_stock',
      key: 'leading_stock',
      width: 140,
      ellipsis: true,
    },
  ];

  const etfColumns: ColumnsType<EtfFundFlow> = [
    {
      title: '代码',
      dataIndex: 'ts_code',
      key: 'ts_code',
      width: 110,
      fixed: 'left',
      render: (_, record) => (
        <InstrumentCodeTag code={record.ts_code} name={record.name ?? undefined} />
      ),
    },
    {
      title: '现价',
      dataIndex: 'price',
      key: 'price',
      width: 100,
      sorter: true, sortOrder: showSort(etfOrder, 'price'),
      render: (v: number) => (v != null ? v.toFixed(3) : NULL_PLACEHOLDER),
    },
    {
      title: 'IOPV',
      dataIndex: 'net_value',
      key: 'net_value',
      width: 100,
      render: (v: number) => (v != null ? v.toFixed(3) : NULL_PLACEHOLDER),
    },
    {
      title: '折溢价率',
      dataIndex: 'premium_rate',
      key: 'premium_rate',
      width: 110,
      sorter: true, sortOrder: showSort(etfOrder, 'premium_rate'),
      render: (v: number) => (
        <span className={`fund-flow__premium fund-flow__premium--${premiumClass(v)}`}>
          {formatPct(v)}
        </span>
      ),
    },
    {
      title: '份额变化（万份）',
      dataIndex: 'shares_change',
      key: 'shares_change',
      width: 140,
      sorter: true, sortOrder: showSort(etfOrder, 'shares_change'),
      render: (v: number) => formatNumber((v ?? 0) / 10000, 0),
    },
    {
      title: '成交额（元）',
      dataIndex: 'turnover',
      key: 'turnover',
      width: 140,
      render: (v: number) => formatNumber(v ?? 0, 0),
    },
    {
      title: '估算净流入',
      dataIndex: 'inferred_net_inflow',
      key: 'inferred_net_inflow',
      width: 140,
      sorter: true, sortOrder: showSort(etfOrder, 'inferred_net_inflow'),
      render: (v: number) => (
        <span className={`fund-flow__money fund-flow__money--${signClass(v)}`}>
          {formatMoney(v)}
        </span>
      ),
    },
  ];

  /* ---------- Sort wiring: push sorter result into the API params ---------- */
  const applySortChange = (
    sorter: unknown,
    setField: (v: string | null) => void,
  ) => {
    const s = sorter as { field?: string; order?: string } | undefined;
    if (!s?.field || !s.order) {
      setField(null);
      return;
    }
    setField((s.order === 'ascend' ? '' : '-') + s.field);
  };

  /* ============================================================
   * Mobile row renderers (≤767px) — hairline 行式降级。
   * 几何由 .mobile-list-item（density token）提供；每行主信息 +
   * 右对齐关键数值（.tabular-nums），整行可点进标的详情。桌面 Table 不变。
   * ============================================================ */

  /** Click-to-detail props shared by all navigable mobile rows. */
  const mobileNavRowProps = (code: string, name?: string | null) => ({
    role: 'button' as const,
    tabIndex: 0,
    'aria-label': `查看 ${name ?? code} 详情`,
    className: 'mobile-list-item',
    onClick: () => navigate(`/instruments/${code}`, {state:{fromList:'/fund-flow'}}),
    onKeyDown: (e: React.KeyboardEvent<HTMLElement>) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        navigate(`/instruments/${code}`, {state:{fromList:'/fund-flow'}});
      }
    },
  });

  /** 移动端信号行：开速览 Sheet 而非直接跳详情（保住列表滚动位置 + 暴露细分） */
  const mobileSignalRowProps = (record: FlowSignal) => ({
    role: 'button' as const,
    tabIndex: 0,
    'aria-label': `查看 ${record.name ?? record.ts_code} 信号速览`,
    className: 'mobile-list-item',
    onClick: () => setQuickSignal(record),
    onKeyDown: (e: React.KeyboardEvent<HTMLElement>) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        setQuickSignal(record);
      }
    },
  });

  /** QuickSheet metrics：综合得分 + score_breakdown 按绝对值排序的前 4 项 */
  const quickSignalMetrics = useMemo<QuickMetric[]>(() => {
    if (!quickSignal) return [];
    const cells: QuickMetric[] = [
      {
        label: '综合得分',
        value: (
          <span
            className={`fund-flow__score-cell__chip fund-flow__score-cell__chip--${scoreClass(quickSignal.composite_score)}`}
          >
            {quickSignal.composite_score > 0 ? '+' : ''}
            {quickSignal.composite_score.toFixed(1)}
          </span>
        ),
      },
      { label: '主力净流入', value: moneyCell(quickSignal.main_net_inflow) },
      { label: '资金趋势', value: <FlowSparklineCell tsCode={quickSignal.ts_code} asOf={quickSignal.trade_date}/> },
    ];
    const breakdown = Object.entries(quickSignal.score_breakdown ?? {})
      .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
      .slice(0, 4);
    for (const [k, v] of breakdown) {
      cells.push({
        label: k,
        value: (
          <span className={`tabular-nums fund-flow__money fund-flow__money--${signClass(v)}`}>
            {v > 0 ? '+' : ''}
            {v.toFixed(1)}
          </span>
        ),
      });
    }
    return cells;
  }, [quickSignal]);

  /** Label-over-value stacked metric for the right-aligned column. */
  const mobileMetric = (label: string, value: React.ReactNode) => (
    <span className="mobile-list-item__metric">
      <span className="mobile-list-item__metric-label">{label}</span>
      {value}
    </span>
  );

  const renderSignalMobileRow = (record: FlowSignal) => (
    <div key={record.ts_code} {...mobileSignalRowProps(record)}>
      <div className="mobile-list-item__row">
        <div className="mobile-list-item__main">
          <InstrumentCodeTag code={record.ts_code} name={record.name ?? undefined} />
        </div>
        <div className="mobile-list-item__metrics">
          {mobileMetric(
            '综合得分',
            <span
              className={`fund-flow__score-cell__chip fund-flow__score-cell__chip--${scoreClass(record.composite_score)}`}
            >
              {record.composite_score > 0 ? '+' : ''}
              {record.composite_score.toFixed(1)}
            </span>,
          )}
          {mobileMetric('主力净流入', moneyCell(record.main_net_inflow))}
        </div>
      </div>
      <div className="mobile-list-item__tags">
        {record.margin_net_change != null && (
          <span className="mobile-list-item__meta">
            融资 {moneyCell(record.margin_net_change)}
          </span>
        )}
        {record.lhb_net_buy != null && (
          <span className="mobile-list-item__meta">
            龙虎榜 {moneyCell(record.lhb_net_buy)}
          </span>
        )}
        {record.shareholder_count_change != null && (
          <span className="mobile-list-item__meta">
            股东户数{' '}
            <span
              className={`tabular-nums fund-flow__money fund-flow__money--${signClass(-record.shareholder_count_change)}`}
            >
              {formatNumber(record.shareholder_count_change, 0)}
            </span>
          </span>
        )}
        {record.ah_premium != null && (
          <span className="mobile-list-item__meta">
            AH <ReturnTagPct value={record.ah_premium} />
          </span>
        )}
        {record.block_trade_net != null && (
          <span className="mobile-list-item__meta">
            大宗 {moneyCell(record.block_trade_net)}
          </span>
        )}
      </div>
    </div>
  );

  const renderIndividualMobileRow = (record: IndividualFundFlow) => (
    <div
      key={`${record.trade_date}-${record.ts_code}`}
      {...mobileNavRowProps(record.ts_code, record.name)}
    >
      <div className="mobile-list-item__row">
        <div className="mobile-list-item__main">
          <InstrumentCodeTag code={record.ts_code} name={record.name ?? undefined} />
        </div>
        <div className="mobile-list-item__metrics">
          {mobileMetric(
            '主力净流入',
            <span
              className={`tabular-nums fund-flow__money fund-flow__money--${signClass(record.main_net_inflow)}`}
            >
              {formatMoney(record.main_net_inflow)}
            </span>,
          )}
          <ReturnTagPct value={record.main_net_pct} />
        </div>
      </div>
      <div className="mobile-list-item__tags">
        <span className="mobile-list-item__meta">
          超大单 {moneyCell(record.super_large_net)}
        </span>
        <span className="mobile-list-item__meta">
          大单 {moneyCell(record.large_net)}
        </span>
        {record.source && (
          <Tag color={record.source === 'akshare' ? 'geekblue' : 'gold'}>
            {record.source}
          </Tag>
        )}
      </div>
    </div>
  );

  const renderSectorMobileRow = (record: SectorFundFlow) => (
    <div
      key={`${record.trade_date}-${record.sector_name}`}
      className="mobile-list-item mobile-list-item--static"
    >
      <div className="mobile-list-item__row">
        <div className="mobile-list-item__main ad-flex ad-items-center ad-gap-2">
          <span className="mobile-list-item__value">{record.sector_name}</span>
          <ThemeTag
            variant={
              record.sector_type === '行业'
                ? 'accent'
                : record.sector_type === '概念'
                  ? 'default'
                  : 'warning'
            }
          >
            {record.sector_type}
          </ThemeTag>
        </div>
        <div className="mobile-list-item__metrics">
          {mobileMetric(
            '主力净流入',
            <span
              className={`tabular-nums fund-flow__money fund-flow__money--${signClass(record.main_net_inflow)}`}
            >
              {formatMoney(record.main_net_inflow)}
            </span>,
          )}
          <ReturnTagPct value={record.main_net_pct} />
        </div>
      </div>
      <div className="mobile-list-item__tags">
        <span className="mobile-list-item__meta">
          超大单 {moneyCell(record.super_large_net)}
        </span>
        <span className="mobile-list-item__meta">
          大单 {moneyCell(record.large_net)}
        </span>
        {record.leading_stock && (
          <span className="mobile-list-item__meta">领涨 {record.leading_stock}</span>
        )}
      </div>
    </div>
  );

  const renderEtfMobileRow = (record: EtfFundFlow) => (
    <div
      key={`${record.trade_date}-${record.ts_code}`}
      {...mobileNavRowProps(record.ts_code, record.name)}
    >
      <div className="mobile-list-item__row">
        <div className="mobile-list-item__main">
          <InstrumentCodeTag code={record.ts_code} name={record.name ?? undefined} />
        </div>
        <div className="mobile-list-item__metrics">
          {mobileMetric(
            '估算净流入',
            <span
              className={`tabular-nums fund-flow__money fund-flow__money--${signClass(record.inferred_net_inflow)}`}
            >
              {formatMoney(record.inferred_net_inflow)}
            </span>,
          )}
          <span
            className={`tabular-nums fund-flow__premium fund-flow__premium--${premiumClass(record.premium_rate)}`}
          >
            {formatPct(record.premium_rate)}
          </span>
        </div>
      </div>
      <div className="mobile-list-item__tags">
        <span className="tabular-nums mobile-list-item__meta">
          现价 {record.price != null ? record.price.toFixed(3) : NULL_PLACEHOLDER}
        </span>
        <span className="tabular-nums mobile-list-item__meta">
          IOPV {record.net_value != null ? record.net_value.toFixed(3) : NULL_PLACEHOLDER}
        </span>
      </div>
    </div>
  );

  /* ============================================================
   * Render
   * ============================================================ */

  return (
    <div className="adx-motion">
      <PageShell maxWidth="wide" className="flow-workspace">
        <PageHeader
          eyebrow="市场脉搏"
          title="资金流监控"
          description="个股、板块与 ETF 资金流向 · 来源为 AKShare 与东方财富，按表核对实际交易日。"
          extra={
            <Space>
              <DatePicker
                className="fund-flow__date-picker"
                placeholder="请选择日期"
                value={date}
                onChange={v => update({date:v?.format('YYYY-MM-DD'),page:null,signalPage:null})}
                allowClear
              />
              <Tooltip title="刷新本页所有资金流缓存">
                <Button
                  className="fund-flow__refresh-btn"
                  icon={<ReloadOutlined />}
                  onClick={() => refreshAll()}
                >
                  刷新
                </Button>
              </Tooltip>
            </Space>
          }
        />

        {/* ─────────────────────────────────────────────────────────
            Section 1 — exchange-level KPIs
           ───────────────────────────────────────────────────────── */}
        <MarketSummary items={[
          {label:'沪深整体 · 交易日',value:market?.trade_date},
          {label:'信号样本',value:signalQuery.data?.total,hint:signalDate},
          {label:'当前明细',value:active.data?.total,hint:detailDate},
          {label:'分市场可用',value:market ? [market.sh_main_net_inflow,market.sz_main_net_inflow].filter(v => v != null).length + ' / 2' : null},
        ]} note={market?.excluded_count
          ? `大盘交易日 ${market.trade_date} 有 ${market.excluded_count} 只个股的备用源金额待核，已从分市场样本和相关排名中排除。沪深整体取独立汇总源。`
          : '默认各表取最近交易日。分市场仅统计净流入有值的个股。沪深整体金额和占比取独立汇总源。'}/>
        <div className="market-tools">
          <Button href="#flow-detail">查看个股、板块与 ETF</Button>
          <Button onClick={() => navigate('/microstructure?tab=lhb')}>核对龙虎榜</Button>
          <Button onClick={() => navigate('/sector-rotation' + (detailDate ? '?date=' + detailDate : ''))}>对照板块轮动</Button>
        </div>
        <SectionHeading
          eyebrow="大盘资金流"
          title="沪深主力资金概览"
          action={
            market?.trade_date ? (
              <ThemeTag variant="default">{market.trade_date}</ThemeTag>
            ) : null
          }
          className="ad-mt-5"
        />
        <Panel padding="md">
          {marketLoading ? (
            <LoadingBlock size="md" />
          ) : marketQuery.isError ? <ErrorState title="大盘资金读取失败" onRetry={() => void marketQuery.refetch()}/> : !market || !market.trade_date ? (
            <EmptyState
              title="暂无大盘资金流数据"
              description={dateParam ? `日期：${dateParam}` : '请等待后台刷新'}
            />
          ) : (
            <div className="fund-flow__kpi-grid responsive-grid responsive-grid--gap-md">
              <StatCard
                title={sampleTitle("沪", market.sh_sample_count)}
                value={
                  <>
                    <span className="tabular-nums">{formatMoney(market.sh_main_net_inflow)}</span>
                    <PctChip value={market.sh_main_net_pct} />
                  </>
                }
              />
              <StatCard
                title={sampleTitle("深", market.sz_sample_count)}
                value={
                  <>
                    <span className="tabular-nums">{formatMoney(market.sz_main_net_inflow)}</span>
                    <PctChip value={market.sz_main_net_pct} />
                  </>
                }
              />
              <StatCard
                title="沪深整体净流入"
                value={
                  <>
                    <span className="tabular-nums">
                      {formatMoney(
                        market.total_main_net_inflow,
                      )}
                    </span>
                    <PctChip value={market.total_main_net_pct} />
                  </>
                }
              />
            </div>
          )}
        </Panel>

        {/* ─────────────────────────────────────────────────────────
            Section 2 — composite signals Top 20
           ───────────────────────────────────────────────────────── */}
        <div className="flow-comparison">
        <section aria-label="资金信号榜">
        <SectionHeading
          eyebrow="综合信号"
          title="资金信号榜"
          action={
            <ThemeTag variant="accent">
              <FireOutlined /> 跨源打分
            </ThemeTag>
          }
          className="ad-mt-5"
        />
        <div className="market-tools">
          <Segmented options={[{label:'高分优先',value:'desc'},{label:'低分优先',value:'asc'}]} value={signalOrder}
            onChange={score => update({score,signalPage:null})}/>
          <span className="market-note">{signalDate || '—'} · 跨源评分，缺失因子见明细 · 导出当前页</span>
        </div>
        {signalQuery.isError ? <ErrorState title="资金信号读取失败" onRetry={() => void signalQuery.refetch()}/> : <Panel
          padding="none"
          extra={
            <ExportButton
              rows={signalRows as unknown as Record<string, unknown>[]}
              filename={`fundflow-signals-${dateParam ?? 'latest'}`}
              headers={['ts_code', 'name', 'composite_score', 'main_net_inflow', 'margin_net_change', 'lhb_net_buy', 'shareholder_count_change', 'ah_premium', 'block_trade_net']}
              successPrefix="已导出综合信号榜"
            />
          }
        >
          {isMobile ? (
            /* 移动端：hairline 行式列表，整行可点进详情 */
            <List
              className="ad-list-compact mobile-list"
              dataSource={signalRows}
              loading={signalLoading}
              renderItem={renderSignalMobileRow}
              locale={{
                emptyText: (
                  <EmptyState
                    title="暂无综合信号数据"
                    description={`${
                      dateParam ? `日期：${dateParam} · ` : ''
                    }请等待后台刷新或换个日期`}
                  />
                ),
              }}
            />
          ) : (
          <Table<FlowSignal>
            rowKey="ts_code"
            size="small"
            columns={signalColumns}
            dataSource={signalRows}
            loading={signalLoading}
            scroll={{ x: Math.min(1100, signalColumns.reduce((total, col) => total + Number(col.width ?? 130), 58)) }}
            pagination={false}
            onRow={(record) => ({
              ...clickableRow(() => navigate(`/instruments/${record.ts_code}`, {state:{fromList:'/fund-flow'}})),
              style: { cursor: 'pointer' },
            })}
            expandable={{
              expandedRowRender: (record) => (
                <>
                  <FlowSparklineCell tsCode={record.ts_code} asOf={record.trade_date}/>
                  <ScoreBreakdown breakdown={record.score_breakdown ?? {}} />
                </>
              ),
              expandIcon: ({expanded,onExpand,record}) => (
                <Button type="text" size="small" aria-label={'资金趋势与评分细分 ' + record.ts_code}
                  aria-expanded={expanded} icon={<CaretRightOutlined rotate={expanded ? 90 : 0}/>}
                  onKeyDown={e => e.stopPropagation()} onClick={e => {e.stopPropagation();onExpand(record,e);}}/>
              ),
            }}
            locale={{
              emptyText: (
                <EmptyState
                  title="暂无综合信号数据"
                  description={`${
                    dateParam ? `日期：${dateParam} · ` : ''
                  }请等待后台刷新或换个日期`}
                />
              ),
            }}
          />
          )}
          <Pagination {...signalPager}/>
        </Panel>}

        </section>
        <section id="flow-detail" aria-label="资金流向明细">
        {/* ─────────────────────────────────────────────────────────
            Section 3 — tabbed individual / sector / ETF tables
           ───────────────────────────────────────────────────────── */}
        <SectionHeading
          eyebrow="明细"
          title="个股 · 板块 · ETF 资金流向"
          className="ad-mt-5"
        />
        <p className="market-note">{detailDate || '—'} · 当前匹配 {active.data?.total ?? '—'} 条 · ETF 净流入按份额变动推算，缺失时不作零处理</p>
        {etfMissing && <p className="market-note" role="status">本页没有可用的净流入估算。请核对份额变化，或按溢价率查看。</p>}
        <div className="market-tools">
          <Segmented value={tab === 'etf' ? etfOrder : fundsOrder}
            options={tab === 'etf' ? [{label:'净流入',value:'-inferred_net_inflow'},{label:'溢价优先',value:'-premium_rate'},{label:'折价优先',value:'premium_rate'}]
              : [{label:'净流入优先',value:'-main_net_inflow'},{label:'净流出优先',value:'main_net_inflow'}]}
            onChange={setOrder}/>
        </div>
        <Panel padding="none">
          {active.isError && <ErrorState title="资金明细读取失败" onRetry={() => void active.refetch()}/>}
          <Tabs
            activeKey={tab}
            onChange={(k) => update({tab:k,page:null,order:null})}
            className="fund-flow__tabs"
            items={[
              {
                key: 'individual',
                label: (
                  <span className="fund-flow__tab-label">
                    <StockOutlined /> 个股资金流
                    {tab === 'individual' && individualQuery.data ? (
                      <span className="fund-flow__tab-badge">{individualQuery.data.total}</span>
                    ) : null}
                  </span>
                ),
                children: (
                  <div className="fund-flow__tab-panel">
                    <Tabs
                      activeKey={board}
                      onChange={(k) => update({board:k,page:null})}
                      size="small"
                      className="fund-flow__sub-tabs"
                      items={INDIVIDUAL_BOARDS.map((b) => ({
                        key: b,
                        label: b,
                      }))}
                    />
                    <div className="ad-flex ad-justify-end ad-mb-2">
                      <ExportButton
                        rows={individualRows as unknown as Record<string, unknown>[]}
                        filename={`fundflow-individual-${board}-${dateParam ?? 'latest'}`}
                        headers={['ts_code', 'name', 'main_net_inflow', 'main_net_pct', 'super_large_net', 'large_net', 'medium_net', 'small_net', 'source']}
                        successPrefix="已导出个股资金流"
                      />
                    </div>
                    {isMobile ? (
                      /* 移动端：hairline 行式列表，整行可点进详情 */
                      <List
                        className="ad-list-compact mobile-list"
                        dataSource={individualRows}
                        loading={individualLoading}
                        renderItem={renderIndividualMobileRow}
                        pagination={false}
                        locale={{
                          emptyText: (
                            <EmptyState
                              title={`${board} 个股暂无资金流数据`}
                              description="请尝试切换板块或日期"
                            />
                          ),
                        }}
                      />
                    ) : (
                    <Table<IndividualFundFlow>
                      rowKey={(r) => `${r.trade_date}-${r.ts_code}`}
                      size="small"
                      columns={individualColumns}
                      dataSource={individualRows}
                      loading={individualLoading}
                      onChange={(_p, _f, sorter) =>
                        applySortChange(sorter, setOrder)
                      }
                      pagination={false}
                      scroll={{ x: 900 }}
                      onRow={(record) => ({
                        ...clickableRow(() => navigate(`/instruments/${record.ts_code}`, {state:{fromList:'/fund-flow'}})),
                        style: { cursor: 'pointer' },
                      })}
                      locale={{
                        emptyText: (
                          <EmptyState
                            title={`${board} 个股暂无资金流数据`}
                            description="请尝试切换板块或日期"
                          />
                        ),
                      }}
                    />
                    )}
                  </div>
                ),
              },
              {
                key: 'sector',
                label: (
                  <span className="fund-flow__tab-label">
                    <AppstoreOutlined /> 板块资金流
                    {tab === 'sector' && sectorQuery.data ? (
                      <span className="fund-flow__tab-badge">{sectorQuery.data.total}</span>
                    ) : null}
                  </span>
                ),
                children: (
                  <div className="fund-flow__tab-panel">
                    <Tabs
                      activeKey={sectorType}
                      onChange={(k) => update({type:k,page:null})}
                      size="small"
                      className="fund-flow__sub-tabs"
                      items={SECTOR_TYPES.map((t) => ({
                        key: t,
                        label: t,
                      }))}
                    />
                    <div className="ad-flex ad-justify-end ad-mb-2">
                      <ExportButton
                        rows={sectorRows as unknown as Record<string, unknown>[]}
                        filename={`fundflow-sector-${sectorType}-${dateParam ?? 'latest'}`}
                        headers={['sector_name', 'sector_type', 'main_net_inflow', 'main_net_pct', 'super_large_net', 'large_net', 'leading_stock']}
                        successPrefix="已导出板块资金流"
                      />
                    </div>
                    {isMobile ? (
                      /* 移动端：hairline 行式列表（板块无详情页，静态行） */
                      <List
                        className="ad-list-compact mobile-list"
                        dataSource={sectorRows}
                        loading={sectorLoading}
                        renderItem={renderSectorMobileRow}
                        pagination={false}
                        locale={{
                          emptyText: (
                            <EmptyState
                              title={`${sectorType} 板块暂无资金流数据`}
                              description="请切换板块类型或日期重试"
                            />
                          ),
                        }}
                      />
                    ) : (
                    <Table<SectorFundFlow>
                      rowKey={(r) => `${r.trade_date}-${r.sector_name}`}
                      size="small"
                      columns={sectorColumns}
                      onChange={(_p,_f,sorter) => applySortChange(sorter,setOrder)}
                      dataSource={sectorRows}
                      loading={sectorLoading}
                      pagination={false}
                      scroll={{ x: 800 }}
                      locale={{
                        emptyText: (
                          <EmptyState
                            title={`${sectorType} 板块暂无资金流数据`}
                            description="请切换板块类型或日期重试"
                          />
                        ),
                      }}
                    />
                    )}
                  </div>
                ),
              },
              {
                key: 'etf',
                label: (
                  <span className="fund-flow__tab-label">
                    <FundOutlined /> ETF 资金流
                    {tab === 'etf' && etfQuery.data ? (
                      <span className="fund-flow__tab-badge">{etfQuery.data.total}</span>
                    ) : null}
                  </span>
                ),
                children: (
                  <div className="fund-flow__tab-panel">
                    <div className="ad-flex ad-justify-end ad-mb-2">
                      <ExportButton
                        rows={etfRows as unknown as Record<string, unknown>[]}
                        filename={`fundflow-etf-${dateParam ?? 'latest'}`}
                        headers={['ts_code', 'name', 'price', 'net_value', 'premium_rate', 'shares_change', 'turnover', 'inferred_net_inflow']}
                        successPrefix="已导出 ETF 资金流"
                      />
                    </div>
                    {isMobile ? (
                      /* 移动端：hairline 行式列表，整行可点进详情 */
                      <List
                        className="ad-list-compact mobile-list"
                        dataSource={etfRows}
                        loading={etfLoading}
                        renderItem={renderEtfMobileRow}
                        pagination={false}
                        locale={{
                          emptyText: (
                            <EmptyState
                              title="ETF 暂无资金流数据"
                              description="折溢价率基于 IOPV 与现价估算"
                            />
                          ),
                        }}
                      />
                    ) : (
                    <Table<EtfFundFlow>
                      rowKey={(r) => `${r.trade_date}-${r.ts_code}`}
                      size="small"
                      columns={etfColumns}
                      dataSource={etfRows}
                      loading={etfLoading}
                      onChange={(_p, _f, sorter) => applySortChange(sorter, setOrder)}
                      pagination={false}
                      scroll={{ x: 900 }}
                      onRow={(record) => ({
                        ...clickableRow(() => navigate(`/instruments/${record.ts_code}`, {state:{fromList:'/fund-flow'}})),
                        style: { cursor: 'pointer' },
                      })}
                      locale={{
                        emptyText: (
                          <EmptyState
                            title="ETF 暂无资金流数据"
                            description="折溢价率基于 IOPV 与现价估算"
                          />
                        ),
                      }}
                    />
                    )}
                  </div>
                ),
              },
            ]}
          />
          <Pagination {...detailPager}/>
        </Panel>
        </section>
        </div>

        {/* ─────────────────────────────────────────────────────────
            Section 4 — disclosure block
           ───────────────────────────────────────────────────────── */}
        <Panel variant="minimal" className="ad-mt-5" padding="md">
          <Collapse
            ghost
            expandIcon={({ isActive }) => (
              <CaretRightOutlined rotate={isActive ? 90 : 0} />
            )}
            items={[
              {
                key: 'sources',
                label: (
                  <span className="ad-text-small">
                    <ExperimentOutlined /> 数据来源与说明
                  </span>
                ),
                children: (
                  <div className="fund-flow__sources">
                    <div className="fund-flow__source">
                      <div className="fund-flow__source-title">
                        <RiseOutlined /> 东方财富（eastmoney）
                      </div>
                      <div className="fund-flow__source-desc">
                        提供大盘主力资金 / 个股超大单大单中单小单拆分；盘中 5 分钟刷新一次。
                      </div>
                    </div>
                    <div className="fund-flow__source">
                      <div className="fund-flow__source-title">
                        <FallOutlined /> AkShare
                      </div>
                      <div className="fund-flow__source-desc">
                        提供 ETF 份额变化、IOPV 与个股资金流，同源去重后入库。
                      </div>
                    </div>
                    <div className="fund-flow__source">
                      <div className="fund-flow__source-title">
                        <ExperimentOutlined /> 交易所公开披露
                      </div>
                      <div className="fund-flow__source-desc">
                        龙虎榜、大宗交易、融资融券为沪深交易所收盘后披露的官方数据。
                      </div>
                    </div>
                    <div className="fund-flow__source">
                      <div className="fund-flow__source-title">
                        <FireOutlined /> 综合信号评分规则
                      </div>
                      <div className="fund-flow__source-desc">
                        资金流 + 融资变化 + 龙虎榜 + 股东户数 + AH 溢价 + 大宗交易
                        线性加权，截断在 [-100, +100]。
                      </div>
                    </div>
                  </div>
                ),
              },
            ]}
          />
        </Panel>

        {/* 移动端信号速览 Sheet：行点击打开，附综合得分细分前几项；
            「查看详情」再跳完整标的页 */}
        <InstrumentQuickSheet
          fromList="/fund-flow"
          open={!!quickSignal}
          onClose={() => setQuickSignal(null)}
          code={quickSignal?.ts_code ?? null}
          name={quickSignal?.name ?? undefined}
          metrics={quickSignalMetrics}
        />
      </PageShell>
    </div>
  );
}

// Re-export dayjs so the date picker import is never flagged as unused by TS noUnused checks.
export const _dayjsBrand = dayjs;
