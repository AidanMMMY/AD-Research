import { useEffect, useMemo, useState } from 'react';
import { Alert, Segmented, Select, Table, Tabs, Tag, Tooltip } from 'antd';
import { Link } from 'react-router-dom';
import { DatePicker } from 'antd';
import dayjs from 'dayjs';
import MarketSummary from '@/components/MarketSummary';
import ErrorState from '@/components/ErrorState';
import { useMarketQuery } from '@/hooks/useMarketQuery';
import ReactECharts from 'echarts-for-react/lib/core';
import echarts from '@/utils/echarts';
import type { EChartsOption } from 'echarts';
import {
  useSectorConstituents,
  useSectorList,
  useSectorRotation,
} from '@/hooks/useSectorRotation';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import ResponsiveGrid from '@/components/ResponsiveGrid';
import EmptyState from '@/components/EmptyState';
import HelpPopover from '@/components/HelpPopover';
import LastUpdated from '@/components/LastUpdated';
import LoadingBlock from '@/components/LoadingBlock';
import ReturnTag from '@/components/ReturnTag';
import ThemeTag from '@/components/ThemeTag';
import { useSettingsStore } from '@/stores/settings';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';
import { useChartMotion } from '@/hooks/useChartMotion';
import { resolveChartColor, subscribeChartThemeCache } from '@/utils/chartColors';
import type {
  SectorClassification,
  SectorConstituent,
  SectorPerformance,
  SectorReturnPeriod,
} from '@/types/sector_rotation';
import { SECTOR_RETURN_LABELS, SECTOR_RETURN_PERIODS } from '@/types/sector_rotation';
import './styles.css';

// ---------------------------------------------------------------------------
// Phase 3 ReturnTag wrapper
// ---------------------------------------------------------------------------
// 官方指数回报下，hover 时显示等权回报作为对照；GICS / fallback 模式
// 直接透传 ReturnTag。
// ---------------------------------------------------------------------------

const CONSTITUENT_RETURN_KEY: Record<SectorReturnPeriod, keyof SectorPerformance> = {
  '1w': 'constituent_return_1w',
  '1m': 'constituent_return_1m',
  '3m': 'constituent_return_3m',
  '6m': 'constituent_return_6m',
  '1y': 'constituent_return_1y',
};

function formatPct(v: number | null | undefined): string {
  if (v == null) return '—';
  const sign = v >= 0 ? '+' : '';
  return `${sign}${(v * 100).toFixed(2)}%`;
}

function Phase3ReturnTag({
  value,
  sector,
  period,
}: {
  value: number;
  sector: SectorPerformance;
  period: SectorReturnPeriod;
}) {
  // SW 模式 + 官方指数 + 有等权对照：hover 显示
  if (
    sector.return_source === 'official_index' &&
    sector.sw_l1_code
  ) {
    const eqField = CONSTITUENT_RETURN_KEY[period];
    const eqValue = sector[eqField] as number | null | undefined;
    const tooltip = (
      <div style={{ lineHeight: 1.6 }}>
        <div>
          申万一级指数 <strong>{sector.sw_l1_code}</strong> 官方回报
        </div>
        {eqValue != null && (
          <div>
            等权 ETF+STOCK 回报对照：
            {/* 2026-08-03 波 1：fallback 对齐 theme.css 现行暗色默认
                （--color-rise #FF8585 / --color-fall #7DCB99，dark-first） */}
            <strong style={{ color: eqValue >= 0 ? 'var(--color-rise, #FF8585)' : 'var(--color-fall, #7DCB99)' }}>
              {' '}
              {formatPct(eqValue)}
            </strong>
          </div>
        )}
      </div>
    );
    return (
      <Tooltip title={tooltip} mouseEnterDelay={0.1}>
        <span style={{ cursor: 'help' }}>
          <ReturnTag value={value} />
        </span>
      </Tooltip>
    );
  }
  return <ReturnTag value={value} />;
}

const PERIOD_RETURN_KEY: Record<SectorReturnPeriod, keyof SectorPerformance> = {
  '1w': 'return_1w',
  '1m': 'return_1m',
  '3m': 'return_3m',
  '6m': 'return_6m',
  '1y': 'return_1y',
};

/**
 * Compute a dynamic visualMap domain for the multi-period return heatmap.
 * dataviz P0-3: hard-coded ±6% clamps everything to mid-tone in normal
 * markets and saturates the gradient in bull/bear markets. Use 2σ around
 * the observed mean as the default and fall back to ±3% only when data is
 * too sparse / flat to estimate a meaningful std.
 */
function computeHeatmapDomain(
  sectors: SectorPerformance[],
): { min: number; max: number } {
  // The series contains decimal returns. Keep zero at the centre of the colour scale.
  const bound = Math.max(.03, ...sectors.flatMap(s => SECTOR_RETURN_PERIODS.map(period => {
    const value = s[PERIOD_RETURN_KEY[period]];
    return typeof value === 'number' && Number.isFinite(value) ? Math.abs(value) : 0;
  })));
  return {min:-bound, max:bound};
}

function readSectorPalette() {
    const upHex = resolveChartColor('--color-rise');
    const downHex = resolveChartColor('--color-fall');
    const textPrimary = resolveChartColor('--text-primary');
    const textSecondary = resolveChartColor('--text-secondary');
    const border = resolveChartColor('--border-default');
    const bgBase = resolveChartColor('--bg-elevated');
    const midHex = resolveChartColor('--bg-elevated');
    return { upHex, downHex, textPrimary, textSecondary, border, bgBase, midHex };
}

export default function SectorRotation() {
  const mode = useSettingsStore((s) => s.mode);
  const prefersReducedMotion = usePrefersReducedMotion();
  // Injects the shared `.adx-motion` stylesheet (Apple-pattern press/hover).
  useChartMotion();
  const {choice, params, update} = useMarketQuery();
  const classification = choice('classification',['SW','GICS'] as const,'SW');
  const clsLabel = classification === 'SW' ? '申万一级' : 'GICS';
  const requested = params.get('date');
  const day = requested && dayjs(requested).format('YYYY-MM-DD') === requested ? requested : undefined;
  const {data,isLoading,isFetching,dataUpdatedAt,isError,refetch} = useSectorRotation(day,undefined,classification);
  const {data:sectorsData} = useSectorList(classification);
  const view = choice('view',['table','charts','heat'] as const,'table');
  const detailTab = choice('detail',['summary','constituents'] as const,'summary');
  const drill = (sector:string) => update({sector,detail:'constituents',view:null},true);
  // Re-render when the theme toggles so chart colours pick up new vars.
  const [palette, setPalette] = useState(readSectorPalette);
  useEffect(
    () => subscribeChartThemeCache(() => setPalette(readSectorPalette())),
    [],
  );

  const sectors = useMemo(() => data?.sectors ?? [],[data]);
  const isMobile = useIsMobile();
  // Responsive heatmap height: give each sector row enough breathing room.
  // Margins ~82px (grid top+bottom) + labels; mobile allows vertical scroll.
  const heatmapHeight = isMobile
    ? Math.max(480, 82 + sectors.length * 25)
    : Math.max(720, 82 + sectors.length * 22);
  const signals = data?.rotation_signals || [];
  const marketAvg = data?.market_avg;


  // Pre-resolve palette for heatmap once per render.
  // 2026-08-03 波 1：改为运行时经统一解析器读 token，不再写字面量
  // fallback（旧值 '#c96b6b'/'#5fa87a'/'#ef232a'/'#14b143'/'#666666'/
  // '#1f1f1f' 均为 AA 修复前的过时色）；resolveChartColor 的内置
  // DEFAULT_FALLBACKS 已对齐 theme.css 暗色默认（dark-first）。


  // ------------------ Charts ------------------

  /** Horizontal bar — sectors ranked by 1m return (best on top). */
  const rankOption: EChartsOption = useMemo(() => {
    const ordered = [...sectors].reverse(); // ECharts draws first at the bottom
    return {
      // Reduced motion: drop the canvas animation so the chart appears
      // instantly without re-drawing every paint frame.
      animation: !prefersReducedMotion,
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        valueFormatter: value => (Number(value) * 100).toFixed(2) + '%',
        backgroundColor: palette.bgBase,
        textStyle: { color: palette.textPrimary },
      },
      grid: { left: 130, right: 32, top: 20, bottom: 28 },
      xAxis: {
        type: 'value',
        axisLabel: { formatter: (n:number) => +(n * 100).toFixed(2) + '%', color: palette.textSecondary },
        splitLine: { lineStyle: { color: palette.border } },
      },
      yAxis: {
        type: 'category',
        data: ordered.map((s) => s.sector),
        axisLabel: { color: palette.textPrimary, fontSize: 12 },
      },
      series: [
        {
          type: 'bar',
          data: ordered.map((s) => ({
            value: s.return_1m,
            itemStyle: {
              color: s.return_1m >= 0 ? palette.upHex : palette.downHex,
              opacity: 0.85,
            },
          })),
          label: {
            show: true,
            formatter: (params: any) => {
              const v = Number(params?.value ?? 0);
              // sector returns are decimals (e.g. 0.025 = +2.5%); multiply by 100 before display.
              return `${(v * 100).toFixed(2)}%`;
            },
            fontSize: 11,
            color: palette.textPrimary,
            position: 'right',
          },
        },
      ],
    };
  }, [sectors, palette, prefersReducedMotion]);

  /** Heatmap: rows = sectors, cols = [1w, 1m, 3m, 6m, 1y], colour = return. */
  const heatmapOption: EChartsOption = useMemo(() => {
    const ordered = [...sectors].sort((a, b) => b.return_1m - a.return_1m);
    const data: [number, number, number][] = [];
    ordered.forEach((s, rowIdx) => {
      SECTOR_RETURN_PERIODS.forEach((period, colIdx) => {
        const key = PERIOD_RETURN_KEY[period];
        const v = s[key];
        if (typeof v === 'number' && Number.isFinite(v)) data.push([colIdx, rowIdx, v]);
      });
    });
    // dataviz P0-3: dynamic visualMap domain — see computeHeatmapDomain above.
    const { min: vmMin, max: vmMax } = computeHeatmapDomain(ordered);
    return {
      // Reduced motion: skip the canvas animation; the cells simply appear.
      animation: !prefersReducedMotion,
      tooltip: {
        position: 'top',
        formatter: (p: any) => {
          const [c, r, v] = p.value as [number, number, number];
          const sector = ordered[r]?.sector ?? '';
          const period = SECTOR_RETURN_LABELS[SECTOR_RETURN_PERIODS[c]];
          return `${sector} · ${period}<br/><b>${v >= 0 ? '+' : ''}${(v * 100).toFixed(2)}%</b>`;
        },
      },
      grid: { left: isMobile ? 84 : 150, right: isMobile ? 8 : 30, top: 32, bottom: 50 },
      xAxis: {
        type: 'category',
        data: SECTOR_RETURN_PERIODS.map((p) => SECTOR_RETURN_LABELS[p]),
        splitArea: { show: true },
        axisLabel: { color: palette.textPrimary, fontSize: 12 },
      },
      yAxis: {
        type: 'category',
        data: ordered.map((s) => s.sector),
        splitArea: { show: true },
        axisLabel: { color: palette.textPrimary, fontSize: 12, width:isMobile ? 75 : 136, overflow:'truncate' },
      },
      visualMap: {
        min: vmMin,
        max: vmMax,
        calculable: true,
        orient: 'horizontal',
        left: 'center',
        bottom: 6,
        text: [`+${(vmMax * 100).toFixed(1)}%`, `${(vmMin * 100).toFixed(1)}%`],
        textStyle: { color: palette.textSecondary, fontSize: 11 },
        inRange: { color: [palette.downHex, palette.midHex, palette.upHex] },
        itemWidth: 12,
        itemHeight: 80,
      },
      series: [
        {
          type: 'heatmap',
          data,
          label: {
            show: true,
            formatter: (p: any) => {
              const v = p.value[2] as number;
              // Heatmap values come from etf_indicator.return_* (decimals); ×100 before display.
              return isMobile ? (v * 100).toFixed(1) : `${v >= 0 ? '+' : ''}${(v * 100).toFixed(1)}%`;
            },
            fontSize: 11,
            color: palette.textPrimary,
          },
          itemStyle: {
            borderColor: palette.border,
            borderWidth: 1,
          },
        },
      ],
    };
  }, [sectors, palette, prefersReducedMotion, isMobile]);

  /** Relative-strength bar — quick view of who is beating the market. */
  const rsOption: EChartsOption = useMemo(() => {
    return {
      // Reduced motion: drop the canvas animation for the bar enter.
      animation: !prefersReducedMotion,
      tooltip: {
        trigger: 'axis',
        axisPointer: { type: 'shadow' },
        formatter: (params: any) => {
          const p = Array.isArray(params) ? params[0] : params;
          const v = Number(p?.value ?? 0);
          return `${p?.name ?? ''}<br/>1月超额收益 <b>${v >= 0 ? '+' : ''}${(v * 100).toFixed(2)} 个百分点</b>`;
        },
      },
      grid: { left: 130, right: 32, top: 20, bottom: 32 },
      xAxis: {
        type: 'value',
        name: '百分点',
        nameTextStyle: { color: palette.textSecondary, padding: [0, 0, 0, -40] },
        axisLabel: { color: palette.textSecondary, formatter: (n:number) => String(+(n * 100).toFixed(2)) },
        splitLine: { lineStyle: { color: palette.border } },
      },
      yAxis: {
        type: 'category',
        data: [...sectors].reverse().map((s) => s.sector),
        axisLabel: { color: palette.textPrimary, fontSize: 11 },
      },
      series: [
        {
          type: 'bar',
          data: [...sectors].reverse().map((s) => ({
            value: s.relative_strength_1m,
            itemStyle: {
              color:
                s.relative_strength_1m >= 0 ? palette.upHex : palette.downHex,
              opacity: 0.85,
            },
          })),
          label: {
            show: true,
            formatter: (params: {value:unknown}) => (Number(params.value) * 100).toFixed(2) + 'pp',
            fontSize: 11,
            color: palette.textPrimary,
            position: 'right',
          },
          markLine: {
            symbol: 'none',
            data: [
              {
                xAxis: 0,
                label: {
                  formatter: '市场基准 = 0',
                  color: palette.textSecondary,
                },
                lineStyle: {
                  color: palette.textSecondary,
                  type: 'dashed',
                },
              },
            ],
          },
        },
      ],
    };
  }, [sectors, palette, prefersReducedMotion]);

  // ------------------ Table ------------------

  const columns = [
    {
      title: <HelpPopover termKey="momentum_rank" mode={mode}>排名</HelpPopover>,
      dataIndex: 'momentum_rank',
      width: 60,
      render: (v: number) => (
        <span className="font-mono ad-table-accent">{v}</span>
      ),
    },
    {
      title: `行业板块 (${clsLabel})`,
      dataIndex: 'sector',
      width: 220,
      render: (v: string, r: SectorPerformance) => (
        <div className="ad-stack-xs">
          <span className="ad-table-text-primary">
            <button className="market-name" onClick={() => drill(v)}>{v} ↗</button>
            {r.return_source === 'official_index' && (
              <Tag
                color="blue"
                style={{ marginLeft: 6 }}
                title={`申万一级指数 ${r.sw_l1_code ?? ''} 当日收盘 ${
                  r.official_close != null
                    ? r.official_close.toLocaleString('zh-CN', { maximumFractionDigits: 2 })
                    : '—'
                }`}
              >
                官方
              </Tag>
            )}
            {r.return_source === 'constituents_equal_weight' && r.sw_l1_code && (
              <Tag
                color="default"
                style={{ marginLeft: 6 }}
                title={`申万一级 ${r.sw_l1_code} 暂无官方指数回报,当前显示等权 ETF+STOCK 回报`}
              >
                等权
              </Tag>
            )}
          </span>
          <span className="ad-table-text-secondary">
            {r.stock_count} 只个股 / {r.etf_count} 只 ETF
          </span>
        </div>
      ),
    },
    {
      title: <HelpPopover termKey="return_1w" mode={mode}>1周</HelpPopover>,
      dataIndex: 'return_1w',
      width: 90,
      render: (v: number, r: SectorPerformance) => (
        <Phase3ReturnTag value={v} sector={r} period="1w" />
      ),
    },
    {
      title: <HelpPopover termKey="return_1m" mode={mode}>1月</HelpPopover>,
      dataIndex: 'return_1m',
      width: 90,
      render: (v: number, r: SectorPerformance) => (
        <Phase3ReturnTag value={v} sector={r} period="1m" />
      ),
    },
    {
      title: <HelpPopover termKey="return_3m" mode={mode}>3月</HelpPopover>,
      dataIndex: 'return_3m',
      width: 90,
      render: (v: number, r: SectorPerformance) => (
        <Phase3ReturnTag value={v} sector={r} period="3m" />
      ),
    },
    {
      title: <HelpPopover termKey="return_6m" mode={mode}>6月</HelpPopover>,
      dataIndex: 'return_6m',
      width: 90,
      render: (v: number, r: SectorPerformance) => (
        <Phase3ReturnTag value={v} sector={r} period="6m" />
      ),
    },
    {
      title: <HelpPopover termKey="return_1y" mode={mode}>1年</HelpPopover>,
      dataIndex: 'return_1y',
      width: 90,
      render: (v: number, r: SectorPerformance) => (
        <Phase3ReturnTag value={v} sector={r} period="1y" />
      ),
    },
    {
      title: <HelpPopover termKey="sharpe_1y" mode={mode}>夏普</HelpPopover>,
      dataIndex: 'sharpe_1y',
      width: 80,
      render: (v: number) => (
        <span className="font-mono ad-table-mono">{v.toFixed(2)}</span>
      ),
    },
    {
      title: <HelpPopover termKey="rsi14" mode={mode}>RSI</HelpPopover>,
      dataIndex: 'rsi14',
      width: 70,
      render: (v: number) => (
        <span className="font-mono ad-table-mono">{v.toFixed(0)}</span>
      ),
    },
    {
      title: <HelpPopover termKey="relative_strength" mode={mode}>相对强弱（超额收益）</HelpPopover>,
      dataIndex: 'relative_strength_1m',
      width: 110,
      render: (v: number) => {
        let variant: 'rise' | 'fall' | 'neutral' = 'neutral';
        if (v > 0) variant = 'rise';
        if (v < 0) variant = 'fall';
        return <ThemeTag variant={variant}>{((v ?? 0) * 100).toFixed(2)}%</ThemeTag>;
      },
    },
  ];

  // ------------------ Render ------------------

  const showSkeleton = isLoading && !data;
  const totalInstruments = sectors.reduce((sum, s) => sum + s.count, 0);
  const stockCount = sectors.reduce((sum, s) => sum + s.stock_count, 0);
  const etfCount = sectors.reduce((sum, s) => sum + s.etf_count, 0);

  return (
    <div className="adx-motion">
      <PageShell maxWidth="wide">
        <PageHeader
          eyebrow="行业研究"
        title="行业板块轮动"
        description={`基于${clsLabel}行业分类的 A 股板块表现跟踪，相对强弱与轮动信号`}
        extra={
          <div className="ad-flex ad-flex-wrap ad-items-center ad-gap-3 sector-rotation__header-extra">
            <Segmented<SectorClassification>
              size="small"
              value={classification}
              onChange={classification => update({classification,sector:null,detail:null})}
              options={[
                { label: 'GICS', value: 'GICS' },
                { label: '申万一级', value: 'SW' },
              ]}
            />
            <LastUpdated
              at={dataUpdatedAt}
              loading={isFetching && !data}
            />
          </div>
        }
      />

      <div className="market-tools">
        <Segmented value={view} options={[{label:'行业明细',value:'table'},{label:'动量与强弱',value:'charts'},{label:'收益热图',value:'heat'}]} onChange={view => update({view})}/>
        <DatePicker placeholder="最新交易日" value={day ? dayjs(day) : null} onChange={v => update({date:v?.format('YYYY-MM-DD')})}/>
        <Link to={'/fund-flow?tab=sector' + (data?.trade_date ? '&date=' + data.trade_date : '')}>行业资金流 →</Link>
      </div>
      {isError ? <ErrorState title="轮动分析暂时无法读取" onRetry={() => void refetch()}/> :
        showSkeleton ? <LoadingBlock size="lg"/> : !sectors.length ? <EmptyState title="该日没有可用的板块观测" description="请选择其它交易日，或清空日期查看最近样本。"/> : <>
      <MarketSummary items={[
        {label:'交易日',value:data?.trade_date,hint:clsLabel + ' · A 股'},
        {label:'行业 / 标的',value:sectors.length + ' / ' + totalInstruments, hint:stockCount + ' 股 · ' + etfCount + ' ETF'},
        {label:'样本平均 · 1 月',value:marketAvg?.return_1m == null ? null : (marketAvg.return_1m * 100).toFixed(2)+'%',hint:'标的等权'},
        {label:'轮动信号',value:signals.length,hint:'较 5 个交易日前变动 ≥ 3 位'},
      ]} note={classification === 'SW' ? '申万行业指数覆盖 ' + sectors.filter(s => s.return_source === 'official_index').length + ' / ' + sectors.length + ' 个行业，其余采用成份等权。ETF 按跟踪标的匹配。' : '仅含 A 股个股与 ETF，行业映射自证监会分类与跟踪标的，按成份等权计算。'}/>
      {/* Rotation signals */}
      {signals.length > 0 && (
        <details className="ad-mb-4"><summary>展开 {signals.length} 条轮动信号</summary><Panel
          title={<HelpPopover termKey="rotation_signal" mode={mode}>轮动信号</HelpPopover>}
          variant="default"
          className="ad-mb-4"
        >
          <div className="sector-rotation__signal-grid">
            {signals.map((signal, idx) => (
              <Alert
                key={`${signal.sector}-${idx}`}
                message={
                  <div className="sector-rotation__signal-row">
                    <span
                      className="sector-rotation__signal-sector"
                      title={signal.sector}
                    >
                      {signal.sector}
                    </span>
                    <span className="sector-rotation__signal-meta">
                      <span
                        className={`sector-rotation__signal-indicator ${
                          signal.type === 'up'
                            ? 'sector-rotation__signal-up'
                            : 'sector-rotation__signal-down'
                        }`}
                      >
                        {signal.type === 'up' ? '↑' : '↓'} {Math.abs(signal.rank_change)} 位
                      </span>
                      <span className="sector-rotation__signal-ranks">
                        #{signal.previous_rank} → #{signal.current_rank}
                      </span>
                    </span>
                  </div>
                }
                type={signal.type === 'up' ? 'success' : 'warning'}
                showIcon
              />
            ))}
          </div>
        </Panel></details>
      )}

      {view === 'charts' && <>
      {/* Charts row 1 — ranking + relative strength */}
      <div className="ad-mb-4">
        <ResponsiveGrid cols={2} gap="md" className="sector-rotation__charts-row">
          <Panel
            title="行业板块 1月收益排名"
            extra={
              <span className="ad-table-text-secondary sector-rotation__chart-hint">
                按 1月平均收益降序
              </span>
            }
            variant="default"
            className="sector-rotation__chart-panel"
          >
            <div className="ad-chart-container sector-rotation__chart-container">
              {showSkeleton ? (
                <div className="sector-rotation__chart-loader">
                  <LoadingBlock size="sm" />
                </div>
              ) : sectors.length === 0 ? (
                <EmptyState
                  title="暂无板块数据"
                  description={`当前 A 股范围内无${clsLabel}板块数据，请稍后重试或检查 ETL。`}
                />
              ) : (
                <ReactECharts echarts={echarts} option={rankOption} role="img" aria-label="行业轮动排名" />
              )}
            </div>
          </Panel>
          <Panel
            title="行业相对强弱 (vs 市场平均)"
            extra={
              <span className="ad-table-text-secondary sector-rotation__chart-hint">
                1月超额收益 = 板块收益 - 市场平均
              </span>
            }
            variant="default"
            className="sector-rotation__chart-panel"
          >
            <div className="ad-chart-container sector-rotation__chart-container">
              {showSkeleton ? (
                <div className="sector-rotation__chart-loader">
                  <LoadingBlock size="sm" />
                </div>
              ) : sectors.length === 0 ? (
                <EmptyState
                  title="暂无板块数据"
                  description={`当前 A 股范围内无${clsLabel}板块数据。`}
                />
              ) : (
                <ReactECharts echarts={echarts} option={rsOption} role="img" aria-label="相对强弱图" />
              )}
            </div>
          </Panel>
        </ResponsiveGrid>
      </div>

      {/* Heatmap — multi-period returns by sector */}
      </>}
      {view === 'heat' && <div className="ad-mb-4">
        <Panel
          title="多周期收益热力图（%）"
          extra={
            <span className="ad-table-text-secondary sector-rotation__chart-hint">
              行：{clsLabel}板块 · 列：收益周期 · 色：涨跌强度
            </span>
          }
          variant="default"
        >
          {showSkeleton ? (
            <LoadingBlock size="sm" />
          ) : sectors.length === 0 ? (
            <EmptyState
              title="暂无板块数据"
              description={`当前 A 股范围内无${clsLabel}板块数据。`}
            />
          ) : (
            <div
              className="ad-chart-container sector-rotation__heatmap-container"
              style={{ height: heatmapHeight, minHeight: heatmapHeight }}
            >
              <ReactECharts echarts={echarts} option={heatmapOption} role="img" aria-label="行业多周期收益热力图（%）" />
            </div>
          )}
        </Panel>
      </div>

      }
      {view === 'table' && <>
      {/* Detail panel — split into 板块汇总 + 成份股构成 tabs */}
      <Panel
        title="行业与成份"
        variant="default"
        padding="none"
        className="sector-rotation__detail-panel"
      >
        <Tabs
          className="ad-px-4"
          activeKey={detailTab}
          onChange={(k) => update({detail:k})}
          items={[
            { key: 'summary', label: '板块汇总' },
            { key: 'constituents', label: '成份股构成' },
          ]}
        />
        {detailTab === 'summary' ? (
          <div className="ad-table-scroll ad-table-sticky ad-px-4 ad-pb-4">
            <Table
              dataSource={sectors}
              columns={columns}
              rowKey="sector"
              size="small"
              scroll={{ x: 'max-content' }}
              pagination={false}
              loading={isLoading}
            />
          </div>
        ) : (
          <ConstituentsTab
            defaultSector={
              sectors[0]?.sector ?? sectorsData?.items?.[0]?.sector ?? null
            }
            sectors={sectorsData?.items ?? sectors}
            tradeDate={data?.trade_date ?? day}
            classification={classification}
          />
        )}
      </Panel></>}</>}
      </PageShell>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Constituents tab — top-N instruments inside a selected sector (STOCK + ETF).
// ---------------------------------------------------------------------------

function ConstituentsTab({
  defaultSector,
  tradeDate,
  sectors,
  classification,
}: {
  defaultSector: string | null;
  tradeDate?: string;
  sectors: { sector: string; stock_count: number; etf_count: number }[];
  classification: SectorClassification;
}) {
  const {params,update,choice} = useMarketQuery();
  const selectedSector = params.get('sector') || defaultSector;
  const topN = Number(choice('top',['10','20','50','100','200'] as const,'20'));
  const {data,isLoading,isFetching,isError,refetch} = useSectorConstituents(
    selectedSector,topN,tradeDate,classification,
  );

  const items = data?.items ?? [];


  const constituentsColumns = useMemo(
    () => [
      {
        title: '名称 / 代码',
        dataIndex: 'code',
        width: 142,
        fixed: 'left' as const,
        render: (v: string,r:SectorConstituent) =>
          <Link className="market-name" to={'/instruments/'+encodeURIComponent(v)} state={{fromList:'/sector-rotation'}}>
            {r.name || v}<small>{v} · {r.instrument_type === 'STOCK' ? '个股' : 'ETF'}</small>
          </Link>,
      },
      {
        title: '市值 / 基金规模（元）',
        dataIndex: 'weight',
        width: 150,
        align: 'right' as const,
        sorter: (a: SectorConstituent, b: SectorConstituent) =>
          (a.weight ?? -Infinity) - (b.weight ?? -Infinity),
        render: (v: number | null) =>
          v == null ? (
            <span className="ad-table-text-secondary">—</span>
          ) : (
            <span className="font-mono ad-table-mono">{formatWeight(v)}</span>
          ),
      },
      {
        title: '1周',
        dataIndex: 'return_1w',
        width: 80,
        render: (v: number | null) =>
          v == null ? <span className="ad-table-text-secondary">—</span> : <ReturnTag value={v} />,
      },
      {
        title: '1月',
        dataIndex: 'return_1m',
        width: 80,
        render: (v: number | null) =>
          v == null ? <span className="ad-table-text-secondary">—</span> : <ReturnTag value={v} />,
      },
      {
        title: '3月',
        dataIndex: 'return_3m',
        width: 80,
        render: (v: number | null) =>
          v == null ? <span className="ad-table-text-secondary">—</span> : <ReturnTag value={v} />,
      },
      {
        title: '6月',
        dataIndex: 'return_6m',
        width: 80,
        render: (v: number | null) =>
          v == null ? <span className="ad-table-text-secondary">—</span> : <ReturnTag value={v} />,
      },
      {
        title: '1年',
        dataIndex: 'return_1y',
        width: 80,
        render: (v: number | null) =>
          v == null ? <span className="ad-table-text-secondary">—</span> : <ReturnTag value={v} />,
      },
      {
        title: '夏普',
        dataIndex: 'sharpe_1y',
        width: 70,
        render: (v: number | null) =>
          v == null ? (
            <span className="ad-table-text-secondary">—</span>
          ) : (
            <span className="font-mono ad-table-mono">{v.toFixed(2)}</span>
          ),
      },
      {
        title: 'RSI',
        dataIndex: 'rsi14',
        width: 60,
        render: (v: number | null) =>
          v == null ? (
            <span className="ad-table-text-secondary">—</span>
          ) : (
            <span className="font-mono ad-table-mono">{v.toFixed(0)}</span>
          ),
      },
    ],
    [],
  );

  return (
    <div className="ad-px-4 ad-pb-4 ad-pt-2">
      {/* Filter strip */}
      <div className="ad-flex ad-flex-wrap ad-items-center ad-gap-3 ad-mb-3 sector-rotation__filter-bar">
        <div className="ad-flex ad-flex-wrap ad-items-center ad-gap-2 sector-rotation__filter-group">
          <span className="ad-table-text-secondary sector-rotation__filter-label">板块</span>
          <Select
            value={selectedSector ?? undefined}
            onChange={(v) => update({sector:v})}
            className="sector-rotation__sector-select"
            placeholder={`选择${classification === 'SW' ? '申万一级' : 'GICS'}板块`}
            options={sectors.map((s) => ({
              label: `${s.sector} (${s.stock_count}股 / ${s.etf_count}基)`,
              value: s.sector,
            }))}
            showSearch
            optionFilterProp="label"
          />
        </div>
        <div className="ad-flex ad-flex-wrap ad-items-center ad-gap-2 sector-rotation__filter-group">
          <span className="ad-table-text-secondary sector-rotation__filter-label">TOP</span>
          <Select
            value={topN}
            onChange={(v) => update({top:v})}
            className="sector-rotation__topn-select"
            options={[
              { label: '10', value: 10 },
              { label: '20', value: 20 },
              { label: '50', value: 50 },
              { label: '100', value: 100 },
              { label: '200', value: 200 },
            ]}
          />
        </div>
        {data && (
          <span className="ad-table-text-secondary sector-rotation__filter-label">
            展示 {data.count} / {data.total_in_sector} （股票按市值、基金按规模混排，缺权重时参考月收益）
            {data.trade_date ? ` · 快照 ${data.trade_date}` : ''}
          </span>
        )}
      </div>

      {isError ? <ErrorState title="成份股读取失败" onRetry={() => void refetch()}/> : isLoading && !data ? (
        <LoadingBlock size="sm" />
      ) : !selectedSector ? (
        <EmptyState
          title="请选择板块"
          description={`从上方下拉框选择要查看的${classification === 'SW' ? '申万一级' : 'GICS'}板块。`}
        />
      ) : items.length === 0 ? (
        <EmptyState
          title="暂无成份股"
          description={
            data?.total_in_sector === 0
              ? `板块 ${selectedSector} 当前没有任何 ETF/个股。`
              : `板块 ${selectedSector} 没有可显示的成份股（可能尚未刷新指标）。`
          }
        />
      ) : (
        <div className="ad-table-scroll ad-table-sticky">
          <Table
            dataSource={items.map((i) => ({ ...i, key: i.code }))}
            columns={constituentsColumns}
            rowKey="code"
            size="small"
            scroll={{ x: 'max-content' }}
            pagination={false}
            loading={isFetching && !!data}
          />
        </div>
      )}
    </div>
  );
}

/** Format a CNY 元 weight (e.g. 2_500_000_000 → "25.00亿"). */
function formatWeight(value: number): string {
  const abs = Math.abs(value);
  if (abs >= 1e8) return `${(value / 1e8).toFixed(2)}亿`;
  if (abs >= 1e4) return `${(value / 1e4).toFixed(2)}万`;
  return value.toFixed(0);
}