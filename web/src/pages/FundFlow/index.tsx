import { useQuery } from '@tanstack/react-query';
import { useMarketQuery } from '@/hooks/useMarketQuery';
import ErrorState from '@/components/ErrorState';
import { CapitalHeader, CapitalLink, CapitalSwitch, SignalEvidence, capitalPath } from '../Capital';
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
  ExperimentOutlined,
  CaretRightOutlined,
  FireOutlined,
} from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { useNavigate } from 'react-router-dom';
import PageShell from '@/components/PageShell';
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
  const { data, isLoading, isError, refetch } = useFundFlowIndividualHistory(tsCode, 7, asOf);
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
function SectorTrace({row}: {row:SectorFundFlow}) {
  const result = useQuery({
    queryKey: ['fund-flow','sector-history',row.sector_type,row.sector_name,row.trade_date],
    queryFn: () => fundFlowApi.sectorHistory(row),
    staleTime: 300000, retry:false,
  });
  if(result.isError) return <ErrorState title="历史资金读取失败" onRetry={()=>void result.refetch()}/>;
  if(!result.data) return <LoadingBlock size="sm"/>;
  const points = result.data.filter(r=>r.main_net_inflow!=null && r.trade_date<=row.trade_date)
    .sort((a,b)=>a.trade_date.localeCompare(b.trade_date));
  if(!points.length) return <span className="capital-caption">近 30 日没有可用净流入</span>;
  const limit = Math.max(1,...points.map(p=>Math.abs(p.main_net_inflow)));
  return <div className="sector-trace">
    <div className="capital-meta">{row.sector_name} · 截至 {row.trade_date} 近 30 日，{points.length} 期有值
      <b>观测合计 {moneyCell(points.reduce((sum,p)=>sum+p.main_net_inflow,0))}</b>
    </div>
    <div className="trace-plot">{points.map(p=>
      <Tooltip key={p.trade_date} trigger={['hover','focus','click']} title={p.trade_date+' · '+formatMoney(p.main_net_inflow)}>
        <button type="button" aria-label={p.trade_date+' 净流入 '+formatMoney(p.main_net_inflow)}>
          <i style={{height:Math.abs(p.main_net_inflow)*48/limit+'%', background:'var(--color-'+signClass(p.main_net_inflow)+')',
            [p.main_net_inflow>=0?'bottom':'top']:'50%'}}/>
        </button>
      </Tooltip>)}</div>
    <div className="trace-endpoints"><span>{points[0].trade_date}</span><span>{points[points.length-1].trade_date}</span></div>
  </div>;
}

const factors: Record<string,string> = {main:'主力资金',lhb:'龙虎榜',margin:'融资',block:'大宗交易',shareholder:'股东户数',ah:'AH 溢价'};
function contributions(r:FlowSignal) {
  const evidence:Record<string,unknown> = {main:r.main_net_inflow,lhb:r.lhb_net_buy,block:r.block_trade_net,margin:r.margin_net_change,shareholder:r.shareholder_count_change,ah:r.ah_premium};
  return Object.entries(r.score_breakdown ?? {}).filter(([k,v])=>evidence[k]!=null && Number.isFinite(v));
}
function limitedScore(record: FlowSignal) {
  if (!Number.isFinite(record.composite_score)) return '暂无得分';
  if (record.main_net_inflow == null && record.margin_net_change == null) return '缺资金观测';
  if (!Number.isFinite(record.score_breakdown?.coverage)) return '权重待核';
  if (record.score_breakdown.coverage < 0.5) return '权重偏低';
  return null;
}

function ScoreBreakdown({ record }: { record:FlowSignal }) {
  const entries = contributions(record);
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
            <span className="fund-flow__breakdown-label">{factors[k] ?? k}</span>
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
  const tab = choice('tab',['signals','individual','sector','etf'] as const, window.location.hash === '#flow-detail' ? 'individual' : 'signals');
  const isSignal = tab === 'signals';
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
    guard_ranking:true, trade_date:dateParam, sort:sortField('composite_score',signalOrder), page:signalPage,page_size:20,
  }, isSignal);
  const signalRows = useMemo(() => signalQuery.data?.items ?? [],[signalQuery.data]);
  const signalLoading = signalQuery.isLoading;
  const scope = signalQuery.data?.signalCoverage;
  const rankingPaused = signalQuery.data?.rankingPaused;
  const lowCoverage = signalRows.filter(r => (r.score_breakdown?.coverage ?? 1) < 0.5).length;

  // 移动端信号行点击 → 速览 BottomSheet（细分在移动端原本不可达：
  // 桌面靠 expandable 行展开 ScoreBreakdown，移动列表没有展开交互，
  // 改为把综合得分 + 细分前几项塞进 QuickSheet 的 metrics）
  const opened = params.get('trace');
  const traceButton = (r:SectorFundFlow) => <button type="button" className="market-name"
    aria-expanded={opened===r.sector_name} onClick={()=>update({trace:opened===r.sector_name?null:r.sector_name})}>
    {r.sector_name} {opened===r.sector_name?'−':'＋'}
  </button>;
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
  const active = {signals:signalQuery, individual:individualQuery, sector:sectorQuery, etf:etfQuery}[tab];
  const individualRows = individualQuery.data?.items ?? [];
  const sectorRows = sectorQuery.data?.items ?? [];
  const etfRows = etfQuery.data?.items ?? [];
  const individualLoading = individualQuery.isLoading;
  const sectorLoading = sectorQuery.isLoading;
  const etfLoading = etfQuery.isLoading;
  const coverage = tab === 'etf' ? etfQuery.data?.coverage : undefined;
  const etfMissing = tab === 'etf' && etfRows.length > 0 && etfRows.every(row => row.inferred_net_inflow == null);
  const detailDate = active.data?.items[0]?.trade_date;
  const signalDate = signalRows[0]?.trade_date;
  const session = dateParam ?? detailDate ?? market?.trade_date ?? undefined;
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
      title: '代码 / 名称',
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
      width: 152,

      render: (v: number, record) => {
        const warning = limitedScore(record);
        if (warning) return <span>{warning}
          {record.score_breakdown?.coverage != null &&
            <small className="flow-weight">有效权重 {(record.score_breakdown.coverage * 100).toFixed(0)}%</small>}
        </span>;
        const cls = scoreClass(v);
        return (
          <>
          <span className="fund-flow__score-cell">
            <span className="flow-gauge" aria-hidden><i style={{width:Math.min(50,Math.abs(v)/2)+'%',left:(v<0?50-Math.min(50,Math.abs(v)/2):50)+'%',background:v<0?'var(--color-fall)':'var(--color-rise)'}}/></span>
            <span className={`fund-flow__score-cell__chip fund-flow__score-cell__chip--${cls}`}>
              {v > 0 ? '+' : ''}
              {v.toFixed(1)}
            </span>
          </span>
          {record.score_breakdown?.coverage != null &&
            <small className="flow-weight">有效权重 {(record.score_breakdown.coverage * 100).toFixed(0)}%</small>}
          </>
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
      width: 135,
      render: (v: number | null, row) => <>{moneyCell(v)}<SignalEvidence row={row}/></>,
    },
    {
      title: '最近披露户数变化',
      dataIndex: 'shareholder_count_change',
      key: 'shareholder_count_change',
      width: 150,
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
      title: '大宗折溢价估算',
      dataIndex: 'block_trade_net',
      key: 'block_trade_net',
      width: 145,
      render: (v: number | null) => v == null ? <NullCell/> : <Tooltip title="按成交折溢价推定方向，源数值单位待核，不能等同实际净买额"><span>{formatNumber(v,2)}</span></Tooltip>,
    },
    ];
    /* Hide disclosure-driven columns (融资变化 / 股东户数变化 / AH 溢价 /
       大宗折溢价估算 …) when every row is null — a column of em-dashes is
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
      title: '代码 / 名称',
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
      render: (_,row)=>traceButton(row),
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
      title: '代码 / 名称',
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
      title: '净值 / IOPV',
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
        label: '综合得分 · '+quickSignal.trade_date,
        value: limitedScore(quickSignal) ?? (
          <span
            className={`fund-flow__score-cell__chip fund-flow__score-cell__chip--${scoreClass(quickSignal.composite_score)}`}
          >
            {quickSignal.composite_score > 0 ? '+' : ''}
            {quickSignal.composite_score.toFixed(1)}
          </span>
        ),
      },
      ...(limitedScore(quickSignal) && Number.isFinite(quickSignal.composite_score)
        ? [{label:'原始得分 · 仅供核对', value:quickSignal.composite_score.toFixed(1)}] : []),
      { label: '主力净流入', value: moneyCell(quickSignal.main_net_inflow) },
      { label: '交叉核对', value: <CapitalLink to={capitalPath('microstructure',quickSignal.trade_date,'lhb',quickSignal.ts_code)}>该股龙虎榜</CapitalLink> },
      { label: '资金趋势', value: <FlowSparklineCell tsCode={quickSignal.ts_code} asOf={quickSignal.trade_date}/> },
    ];
    if (quickSignal.lhb_net_buy != null) {
      cells.push({label:'同日龙虎榜', value:<SignalEvidence row={quickSignal}/>});
    }
    if (quickSignal.shareholder_count_change != null) {
      cells.push({label:'股东户数公告日', value:quickSignal.shareholder_notice_date ?? '历史未记录'});
    }
    const breakdown = contributions(quickSignal)
      .sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]))
      .slice(0, 4);
    for (const [k, v] of breakdown) {
      cells.push({
        label: factors[k] ?? k,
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
            limitedScore(record) ?? <span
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
        {record.score_breakdown?.coverage != null &&
          <span className="mobile-list-item__meta">有效权重 {(record.score_breakdown.coverage * 100).toFixed(0)}%</span>}
        {record.margin_net_change != null && (
          <span className="mobile-list-item__meta">
            融资 {moneyCell(record.margin_net_change)}
          </span>
        )}
        {record.lhb_net_buy != null && (
          <span className="mobile-list-item__meta">
            龙虎榜 {moneyCell(record.lhb_net_buy)}<SignalEvidence row={record}/>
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
            大宗估算 {formatNumber(record.block_trade_net, 2)}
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
          {traceButton(record)}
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
      {opened===record.sector_name && <SectorTrace row={record}/>}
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
          净值或估值 {record.net_value != null ? record.net_value.toFixed(3) : NULL_PLACEHOLDER}
        </span>
      </div>
    </div>
  );

  /* ============================================================
   * Render
   * ============================================================ */

  return (
    <div className="adx-motion">
      <PageShell maxWidth="wide" className="flow-workspace capital-table">
        <CapitalHeader title="资金流向" actions={
            <Space>
              <DatePicker
                className="fund-flow__date-picker"
                placeholder="最新交易日"
                value={date}
                onChange={v => update({date:v?.format('YYYY-MM-DD'),page:null,signalPage:null})}
                allowClear
              />
              <Tooltip title="重新读取资金流数据">
                <Button className="fund-flow__refresh-btn" icon={<ReloadOutlined />} onClick={() => refreshAll()}>刷新</Button>
              </Tooltip>
            </Space>
          }>
          {market?.trade_date || dateParam || '最新交易日'} · 整体取独立汇总，沪深分列仅计可用样本
          {market?.excluded_count ? ' · 已排除待核 ' + market.excluded_count + ' 只' : ''}
        </CapitalHeader>
        {marketLoading ? <LoadingBlock size="sm"/> : marketQuery.isError ?
          <ErrorState title="大盘资金读取失败" onRetry={() => void marketQuery.refetch()}/> :
          !market?.trade_date ? <p className="capital-caption">该日无沪深汇总，可切换日期或查看下方独立数据。</p> :
          <dl className="capital-strip">
            {([
              ['沪深主力净流入', market.total_main_net_inflow, market.total_main_net_pct, null],
              ['沪市主力净流入', market.sh_main_net_inflow, market.sh_main_net_pct, market.sh_sample_count],
              ['深市主力净流入', market.sz_main_net_inflow, market.sz_main_net_pct, market.sz_sample_count],
            ] as const).map(([label, amount, pct, count]) =>
              <div key={label}><dt>{label}</dt><dd>
                <strong className={'fund-flow__money--'+signClass(amount)}>{formatMoney(amount)}</strong>
                {count != null ? <small>{count.toLocaleString()} 只</small> : <PctChip value={pct}/>}
              </dd></div>)}
          </dl>}
        <div id="flow-detail" className="capital-tools">
          <CapitalSwitch label="资金明细" active={tab} items={[['signals','资金信号'],['individual','个股资金'],['sector','板块资金'],['etf','ETF 资金']]}
            select={k=>update({tab:k,page:null,order:null})}/>
          <div className="capital-meta">
            <CapitalLink to={capitalPath('sector-rotation',session)}>对照行业轮动</CapitalLink>
            <CapitalLink to={capitalPath('microstructure',session,'lhb')}>核对龙虎榜</CapitalLink>
          </div>
        </div>
        {!active.isError && detailDate && market?.trade_date && detailDate !== market.trade_date &&
          <p className="capital-caption">明细为 {detailDate}，大盘汇总为 {market.trade_date}。请选择相同交易日再对照。</p>}
        {isSignal ? <section aria-label="资金信号榜">
        {!signalQuery.isError && scope && signalRows.length > 0 &&
          <div className="capital-caption" role="status">
            {signalDate} 共 {signalQuery.data?.total} 条 · 主力净流入有值 {scope.main} · 融资变化 {scope.margin} · 股东户数 {scope.shareholder} · 龙虎榜 {scope.lhb} · 大宗 {scope.block}
            {rankingPaused
              ? <div><strong>当日主力与融资数据均缺失，暂停评分排名。</strong>按代码展示已披露的线索，缺失不能解读为资金流出。</div>
              : lowCoverage > 0 && <div>本页 {lowCoverage} 条有效权重不足一半，仅在明细保留原分。缺项不贡献分数。</div>}
          </div>}
        <div className="capital-tools">
          {rankingPaused ? <strong>按标的代码排列</strong> :
            <Segmented options={[{label:'高分优先',value:'desc'},{label:'低分优先',value:'asc'}]} value={signalOrder}
              onChange={score => update({score,signalPage:null})}/>}
          <div className="capital-meta">{signalDate || dateParam || '—'} · {signalQuery.data?.total ?? '—'} 条 · 展开查看分项
            <ExportButton
              rows={signalRows.map(row => ({...row, coverage:row.score_breakdown?.coverage, caution:limitedScore(row)}))}
              filename={`fundflow-signals-${detailDate ?? dateParam ?? 'latest'}`}
              headers={['trade_date', 'ts_code', 'name', 'composite_score', 'coverage', 'caution', 'main_net_inflow', 'margin_net_change', 'lhb_net_buy', 'lhb_evidence', 'shareholder_count_change', 'ah_premium', 'block_trade_net', 'method_version', 'shareholder_notice_date']}
              successPrefix="已导出综合信号榜"
            />
          </div>
        </div>
        {!signalLoading && !signalQuery.isError && signalRows.length > 0 && (
          <div className="capital-meta" role="note">
            {signalRows.some(row => row.method_version !== 2)
              ? '含旧口径评分 · 龙虎榜可能合并多日或多条披露，融资基期未核验。请核对明细后使用。'
              : '单日口径 · 龙虎榜重复金额只计一次，冲突不计分。股东户数沿用最近披露。'}
          </div>
        )}
        {signalQuery.isError ? <ErrorState title="资金信号读取失败" onRetry={() => void signalQuery.refetch()}/> : <Panel padding="none">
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
                  <div className="capital-meta">
                    {record.score_breakdown?.coverage != null && '有效权重 ' + (record.score_breakdown.coverage * 100).toFixed(0) + '%'}
                    {record.shareholder_count_change != null &&
                      <span>股东户数公告日 {record.shareholder_notice_date ?? '历史未记录'}</span>}
                    <CapitalLink to={capitalPath('microstructure',record.trade_date,'lhb',record.ts_code)}>核对该股龙虎榜</CapitalLink>
                  </div>
                  {limitedScore(record) && Number.isFinite(record.composite_score) &&
                    <p className="capital-caption">原始得分 {record.composite_score.toFixed(1)} · {limitedScore(record)}，仅供核对。</p>}
                  <ScoreBreakdown record={record} />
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

        </section> : <section aria-label="资金流向明细">
        <div className="capital-meta">{detailDate || dateParam || '—'} · {active.data?.total ?? '—'} 条
          {tab==='sector' && ' · 点击名称查看近 30 日资金，板块分类与申万有别'}
          {tab==='etf' && (coverage
            ? ` · 有份额 ${coverage.shares} · 可估净流入 ${coverage.estimates} · 有折溢价 ${coverage.premiums}`
            : ' · 按份额变化估算净流入')}
        </div>
        {tab === 'etf' && !!coverage?.withheld_estimates && (
          <p className="market-note" role="status">
            {coverage.withheld_estimates} 条历史估算未通过相邻交易日份额、价格或份额单位核验，已从净流入展示和排名中排除。原始观测保留。
            {coverage.premiums > 0 && '可查看折溢价，价格偏离不能说明申赎方向。'}
          </p>
        )}
        {etfMissing && !coverage?.withheld_estimates && <p className="market-note" role="status">
          {coverage?.estimates === 0
            ? (coverage.shares === 0 ? '当日未取得份额，无法推算净流入。' : '缺少连续两个交易日的份额或当日价格，无法推算净流入。')
            : '本页缺少净流入估算。'}
          {coverage?.premiums !== 0 && '可按折溢价查看价格偏离，折溢价不代表申赎方向。'}
        </p>}
        <div className="market-tools">
          <Segmented value={tab === 'etf' ? etfOrder : fundsOrder}
            options={tab === 'etf' ? [{label:'净流入',value:'-inferred_net_inflow'},{label:'溢价优先',value:'-premium_rate'},{label:'折价优先',value:'premium_rate'}]
              : [{label:'净流入优先',value:'-main_net_inflow'},{label:'净流出优先',value:'main_net_inflow'}]}
            onChange={setOrder}/>
        </div>
        <Panel padding="none">
          {active.isError && <ErrorState title="资金明细读取失败" onRetry={() => void active.refetch()}/>}
          {!active.isError && (tab === 'individual' ?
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
                        filename={`fundflow-individual-${board}-${detailDate ?? dateParam ?? 'latest'}`}
                        headers={['trade_date', 'ts_code', 'name', 'main_net_inflow', 'main_net_pct', 'super_large_net', 'large_net', 'medium_net', 'small_net', 'source']}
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
                : tab === 'sector' ?
                  <div className="fund-flow__tab-panel">
                    <Tabs
                      activeKey={sectorType}
                      onChange={(k) => update({type:k,page:null,trace:null})}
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
                        filename={`fundflow-sector-${sectorType}-${detailDate ?? dateParam ?? 'latest'}`}
                        headers={['trade_date', 'sector_name', 'sector_type', 'main_net_inflow', 'main_net_pct', 'super_large_net', 'large_net', 'leading_stock']}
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
                      columns={sectorColumns.filter(col=>col.key!=='sector_type' && (col.key!=='leading_stock' || sectorRows.some(row=>row.leading_stock)))}
                      expandable={{
                        expandedRowKeys:sectorRows.filter(r=>r.sector_name===opened).map(r=>r.trade_date+'-'+r.sector_name),
                        showExpandColumn:false,
                        expandedRowRender:r=><SectorTrace row={r}/>,
                      }}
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
                :
                  <div className="fund-flow__tab-panel">
                    <div className="ad-flex ad-justify-end ad-mb-2">
                      <ExportButton
                        rows={etfRows as unknown as Record<string, unknown>[]}
                        filename={`fundflow-etf-${detailDate ?? dateParam ?? 'latest'}`}
                        headers={['trade_date', 'ts_code', 'name', 'price', 'net_value', 'premium_rate', 'shares_change', 'turnover', 'inferred_net_inflow']}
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
                              description="折溢价率基于净值或 IOPV 与市价估算"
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
                            description="折溢价率基于净值或 IOPV 与市价估算"
                          />
                        ),
                      }}
                    />
                    )}
                  </div>
          )}
          {!active.isError && <Pagination {...detailPager}/>}
        </Panel>
        </section>}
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
                        大盘汇总与个股分单金额分别采集。所选日期以表内交易日为准。
                      </div>
                    </div>
                    <div className="fund-flow__source">
                      <div className="fund-flow__source-title">
                        <FallOutlined /> AkShare
                      </div>
                      <div className="fund-flow__source-desc">
                        ETF 净流入按相邻交易日份额差乘当日价格估算。折溢价按市价相对净值或 IOPV 的偏离计算。
                      </div>
                    </div>
                    <div className="fund-flow__source">
                      <div className="fund-flow__source-title">
                        <ExperimentOutlined /> 交易所公开披露
                      </div>
                      <div className="fund-flow__source-desc">
                        融资变化仅覆盖沪市，需当日和前一交易日均有余额。龙虎榜和大宗交易只覆盖发生对应事件且数据可核验的标的。大宗成交折价记负、溢价记正，平价或折溢率缺失不计分。方向为估算，源单位待核。
                      </div>
                    </div>
                    <div className="fund-flow__source">
                      <div className="fund-flow__source-title">
                        <FireOutlined /> 综合信号评分规则
                      </div>
                      <div className="fund-flow__source-desc">
                        资金流 + 融资变化 + 龙虎榜 + 股东户数 + AH 溢价 + 大宗交易
                        按因子加权，分数范围为 −100 至 +100。有效权重是有观测值的因子权重之和，缺项不重新分配权重。AH 溢价因缺少可比的折算价格，当前暂停采集。导出仅含当前页。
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
          showLatestQuote={false}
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
