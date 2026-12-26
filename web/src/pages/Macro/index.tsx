import { useChartPalette } from '@/hooks/useChartPalette';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { useMarketQuery } from '@/hooks/useMarketQuery';
import MarketSummary from '@/components/MarketSummary';
import './styles.css';
import {
  Table,
  Segmented,
  Spin,
  Alert,
  Space,
  Typography,
  Button, Input,
  message,
  Tooltip,
} from 'antd';
import {
  ReloadOutlined,
  ExclamationCircleOutlined,
} from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import ReactECharts from 'echarts-for-react/lib/core';
import echarts from '@/utils/echarts';
import type { EChartsOption } from 'echarts';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import StatCard from '@/components/StatCard';
import SectionHeading from '@/components/SectionHeading';
import EmptyState from '@/components/EmptyState';
import FilterToolbar from '@/components/FilterToolbar';
import LastUpdated from '@/components/LastUpdated';
import LoadingBlock from '@/components/LoadingBlock';
import HelpPopover from '@/components/HelpPopover';
import { useSettingsStore } from '@/stores/settings';
import { useChartMotion } from '@/hooks/useChartMotion';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { useMacroIndicators, useMacroSeries } from '@/hooks/useMacro';
import {
  useMacroLatest,
  useRefreshChinaMacro,
} from '@/api/macro';
import { clickableRow } from '@/utils/a11y';
import type { MacroIndicatorItem, MacroLatestItem } from '@/api/macro';

const { Text } = Typography;

const REGION_OPTIONS = [
  { value: 'us', label: '美国' },
  { value: 'eu', label: '欧元区' },
  { value: 'cn', label: '中国' },
  { value: 'global', label: '全球' },
];

const MACRO_TERM_KEY_MAP: Record<string, string> = {
  us_cpi: 'cpi',
  cpi_yoy: 'cpi',
  eu_cpi: 'cpi',
  us_unrate: 'unemployment_rate',
  us_fed_funds: 'fed_funds',
  us_dgs10: 'treasury_yield',
  us_vix: 'vix',
  gdp_yoy: 'gdp',
  eu_gdp: 'gdp',
  ppi_yoy: 'ppi',
  m2_yoy: 'm2',
  pmi_manufacturing: 'pmi',
  shibor_3m: 'shibor',
};

/**
 * Format a numeric value for display.  Rates stay as-is, big numbers
 * get a thousands separator, percentages get one decimal.
 */
function formatValue(v: number | null | undefined, unit: string): string {
  if (v == null || Number.isNaN(v)) return '—';
  if (unit === '%') return `${v.toFixed(2)}%`;
  if (Math.abs(v) >= 1000) {
    return v.toLocaleString(undefined, { maximumFractionDigits: 2 });
  }
  return v.toFixed(2);
}

// Headline KPIs per region. Order = display order in the strip.
const HEADLINE_CODES: Record<string, string[]> = {
  us: ['us_cpi', 'us_unrate', 'us_fed_funds', 'us_dgs10', 'us_vix'],
  // eu_unrate 已于 2026-08-02 退役（FRED 下架 OECD 失业率族且无 Eurostat 替代）
  eu: ['eu_cpi', 'eu_ecb_deposit_rate', 'eu_gdp'],
  cn: ['gdp_yoy', 'cpi_yoy', 'ppi_yoy', 'm2_yoy', 'pmi_manufacturing', 'shibor_3m'],
  global: [
    'global_sp500', 'global_nasdaq', 'global_dow', 'global_dxy',
    'global_brent', 'global_wti', 'global_shcomp', 'global_hsi',
    'global_n225', 'global_szse',
  ],
};

// Headline cards for CN cannot be derived from the FRED-backed list
// (those indicators only exist in the akshare feed), so we surface them
// directly from the ``/macro/latest`` endpoint.
function buildCnHeadlineFromLatest(items: MacroLatestItem[]): MacroIndicatorItem[] {
  const wanted = HEADLINE_CODES.cn;
  return wanted
    .map((code) => items.find((i) => i.code === code))
    .filter((x): x is MacroLatestItem => !!x)
    .map<MacroIndicatorItem>((it) => ({
      code: it.code,
      region: it.region,
      name_zh: it.name_zh,
      name_en: it.name_en,
      unit: it.unit ?? '',
      source: it.source,
      period: it.period,
      value: it.value,
      fetched_at: it.fetched_at,
    }));
}

export default function Macro() {
  const mode = useSettingsStore((s) => s.mode);
  const { reducedMotion, enterProps, exitProps } = useChartMotion();
  const isMobile = useIsMobile();
  const {params,update,choice,positive} = useMarketQuery();
  const region = choice('region', ['us','eu','cn','global'] as const, 'us');
  const chart = useRef<HTMLDivElement>(null);
  const selectedCode = params.get('code');
  const setSelectedCode = (code: string | null) => update({code}, !!code && !selectedCode);
  const filter = params.get('q') ?? '';
  // Keep the last entered chart for its exit transition, cancel on re-open.
  const [enteredCode, setEnteredCode] = useState<string | null>(null);
  const mountedCode = selectedCode || (reducedMotion ? null : enteredCode);
  const isExiting = !selectedCode && !!mountedCode;
  const entered = reducedMotion || !!enteredCode;
  useEffect(() => {
    if (selectedCode) {
      const frame = window.requestAnimationFrame(() => {
        setEnteredCode(selectedCode);
        if (selectedCode !== enteredCode) chart.current?.scrollIntoView?.({block: 'nearest'});
      });
      return () => window.cancelAnimationFrame(frame);
    }
    if (enteredCode) {
      const timer = window.setTimeout(() => setEnteredCode(null), reducedMotion ? 0 : 220);
      return () => window.clearTimeout(timer);
    }
  }, [selectedCode, enteredCode, reducedMotion]);

  const { data: indicators, isLoading, error } = useMacroIndicators(region);
  const rows = (indicators ?? []).filter(r => [r.name_zh,r.name_en,r.code,r.source].some(v =>
    v?.toLowerCase().includes(filter.trim().toLowerCase())));
  const periods = rows.flatMap(r => r.period && r.value != null ? [r.period] : []).sort();
  const { data: series, isLoading: seriesLoading, error: seriesError, refetch:retrySeries } = useMacroSeries(mountedCode, {
    limit: 365,
  });
  const { data: latestData, dataUpdatedAt, isFetching: latestFetching } = useMacroLatest(region);
  const refreshMutation = useRefreshChinaMacro();

  // ── KPIs: pick a few headline indicators per region ──
  const headline: MacroIndicatorItem[] = useMemo(() => {
    if (region === 'cn') {
      return buildCnHeadlineFromLatest(latestData?.items ?? []);
    }
    const all = indicators ?? [];
    return (HEADLINE_CODES[region] ?? [])
      .map((code) => all.find((i) => i.code === code))
      .filter((x): x is MacroIndicatorItem => !!x);
  }, [region, indicators, latestData]);

  // FRED freshness hints — keyed by code so each headline KPI tile can
  // surface the small "数据延迟" badge when its underlying row is FRED
  // and lags today by more than one day. The hint copy is owned by the
  // backend so Dashboard and Macro show the same wording.
  const freshnessHints = useMemo(() => {
    const map = new Map<string, string>();
    for (const it of latestData?.items ?? []) {
      if (it.freshness_hint) map.set(it.code, it.freshness_hint);
    }
    return map;
  }, [latestData]);

  const description = useMemo(() => {
    switch (region) {
      case 'cn':
        return '由 akshare 抓取 NBS / PBOC / SHIBOR 等公开数据，覆盖 GDP / CPI / PPI / M2 / PMI / SHIBOR / 存款准备金率 等关键指标。每个工作日 09:30 北京时间自动刷新。';
      case 'eu':
        return '由 FRED 提供欧元区宏观指标，覆盖 GDP / CPI / 失业率 / 欧央行政策利率 等关键指标。随美国宏观刷新任务每个工作日 03:00 北京时间自动刷新。';
      case 'global':
        return '由 FRED 提供跨境市场指标，覆盖全球主要股指、美元指数、美元兑日元、原油等。随美国宏观刷新任务每个工作日 03:00 北京时间自动刷新。';
      default:
        return '由 FRED (Federal Reserve Economic Data) 提供，覆盖 GDP / CPI / 失业率 / 国债收益率 / VIX 等 20+ 关键指标。每个工作日 03:00 北京时间自动刷新。';
    }
  }, [region]);

  const handleRefresh = async () => {
    try {
      const res = await refreshMutation.mutateAsync();
      message.success(
        `中国宏观刷新完成: 写入 ${res.written} 条 (${res.fetched} 条观测, 失败 ${res.failed.length} 项)`,
      );
    } catch (err: any) {
      const detail = err?.response?.data?.detail ?? '刷新失败';
      message.error(detail);
    }
  };

  // ── Table columns ──
  const columns: ColumnsType<MacroIndicatorItem> = [
    {
      title: '指标',
      dataIndex: 'name_zh',
      key: 'name_zh',
      width: isMobile ? 133 : 200,
      fixed: isMobile ? 'left' : undefined,
      render: (name: string, row) => (
        <Space direction="vertical" size={0}>
          <Text strong>{name}</Text>
          <Text type="secondary" className="ad-text-xs">{row.source} · {row.code}</Text>
          {!isMobile && row.name_en && (
            <Text type="secondary" className="ad-text-xs">
              {row.name_en}
            </Text>
          )}
        </Space>
      ),
    },
    {
      title: '最新值',
      dataIndex: 'value',
      key: 'value',
      width: 140,
      align: 'right',
      sorter: (a, b) => (a.value ?? -Infinity) - (b.value ?? -Infinity),
      render: (v: number | null, row) => (
        <Text strong className="tabular-nums">
          {formatValue(v, row.unit)}
        </Text>
      ),
    },
    {
      title: '最新期',
      dataIndex: 'period',
      key: 'period',
      width: 120,
      render: (p?: string | null) =>
        p ? (
          <Text className="tabular-nums">{p}</Text>
        ) : (
          <Text type="secondary">未采集</Text>
        ),
    },
    {
      title: '更新时间',
      dataIndex: 'fetched_at',
      key: 'fetched_at',
      width: 180,
      render: (t?: string | null) =>
        t ? (
          <Text type="secondary" className="ad-text-xs tabular-nums">
            {new Date(t).toLocaleString('zh-CN')}
          </Text>
        ) : (
          <Text type="secondary">—</Text>
        ),
    },
    {
      title: '操作',
      key: 'actions',
      width: 100,
      responsive: ['md'],
      render: (_, row) => (
        <Button
          type="link"
          size="small"
          onClick={e => { e.stopPropagation(); setSelectedCode(row.code); }}
          aria-label={`查看 ${row.name_zh ?? row.code} 的走势`}
        >
          查看走势
        </Button>
      ),
    },
  ];

  // ── Chart option ──
  const palette = useChartPalette();
  const chartOption: EChartsOption | null = useMemo(() => {
    if (!series || !series.points.length) return null;
    return {
      color: palette.series,
      textStyle: palette.textStyle,
      tooltip: { ...palette.tooltip, trigger: 'axis' },
      grid: { left: 60, right: 20, top: 30, bottom: 50 },
      xAxis: {
        type: 'category',
        data: series.points.map((p) => p.period),
        axisLabel: { rotate: 45, fontSize: 11, color: palette.label },
      },
      yAxis: {
        type: 'value',
        name: series.unit,
        axisLabel: { fontSize: 11, color: palette.label },
        nameTextStyle: palette.textStyle,
        splitLine: palette.splitLine,
      },
      series: [
        {
          type: 'line',
          smooth: true,
          showSymbol: false,
          data: series.points.map((p) => p.value),
          lineStyle: { width: 2 },
          areaStyle: { opacity: 0.1 },
        },
      ],
    };
  }, [series, palette]);

  const headlineLoading = region === 'cn' ? latestFetching && !latestData : isLoading;

  return (
    <div className="adx-motion macro-page">
      <PageShell maxWidth="wide" className="macro-workspace">
        <PageHeader
          eyebrow="宏观指标"
        title={
          {
            cn: '中国宏观看板',
            eu: '欧元区宏观看板',
            global: '全球跨市场指标',
            us: '美国宏观看板',
          }[region] ?? '美国宏观看板'
        }
        description={description}
        extra={
          <Space size="middle" wrap>
            <Segmented
              value={region}
              onChange={v => update({region:v,code:null,q:null,page:null})}
              options={REGION_OPTIONS}
            />
            <LastUpdated at={dataUpdatedAt} loading={latestFetching && !latestData} />
            {region === 'cn' && (
              <Button
                icon={<ReloadOutlined />}
                loading={refreshMutation.isPending}
                onClick={handleRefresh}
              >
                刷新
              </Button>
            )}
          </Space>
        }
      />

      {error && (
        <Alert
          type="error"
          showIcon
          message="加载宏观指标失败"
          description={(error as Error).message}
          className="ad-mb-5"
        />
      )}

      {/* ── Headline KPI strip ── */}
      <SectionHeading title="头条指标" />
      {headlineLoading ? (
        <div className="macro__headline-grid ad-mb-5">
          {HEADLINE_CODES[region]?.map((code) => (
            <LoadingBlock size="sm" key={code} />
          ))}
        </div>
      ) : headline.length > 0 ? (
        <div className="macro__headline-grid ad-mb-5">
          {headline.map((item) => {
            const hint = freshnessHints.get(item.code) ?? null;
            return (
              <StatCard
                key={item.code}
                title={
                  <span className="macro__kpi-title">
                    {/* Row 1: indicator name (+ optional freshness badge).
                        Row 2: latest period on its own line so it never
                        breaks mid-string and values stay aligned across
                        cards regardless of name length. */}
                    <span className="macro__kpi-name-row">
                      <span className="macro__kpi-name">
                        {MACRO_TERM_KEY_MAP[item.code] ? (
                          <HelpPopover termKey={MACRO_TERM_KEY_MAP[item.code]} mode={mode}>{item.name_zh}</HelpPopover>
                        ) : (
                          item.name_zh
                        )}
                      </span>
                      {hint && (
                        <Tooltip title={hint}>
                          <span className="macro__freshness-badge" aria-label={hint}>
                            <ExclamationCircleOutlined className="macro__freshness-badge__icon" />
                            <span className="macro__freshness-badge__label">数据延迟</span>
                          </span>
                        </Tooltip>
                      )}
                    </span>
                    {item.period && <span className="macro__kpi-period">{item.period}</span>}
                  </span>
                }
                value={formatValue(item.value, item.unit)}
              />
            );
          })}
        </div>
      ) : null}

      <FilterToolbar total={indicators?.length} />

      {!isLoading && !error && <MarketSummary items={[
        {label:'已观测 / 匹配指标',value:periods.length + ' / ' + rows.length},
        {label:'最早的最新期',value:periods[0]},
        {label:'最近观测期',value:periods[periods.length - 1]},
        {label:'来源',value:[...new Set(rows.map(r => r.source))].join(' · ') || '—'},
      ]} note="日、月、季频指标发布时间不同。按各自观测期阅读，入库时间仅供核对。"/>}
      <div className="market-tools"><Input value={filter} aria-label="查找宏观指标" placeholder="指标名、代码或来源" allowClear onChange={e => update({q:e.target.value,page:null})}/></div>
      <div className="macro-views">
        {/* ── Indicator list ── */}
        <div className="macro-list">
          <Panel title="全部指标">
            {/* Keep antd Spin: overlay loading wrapper not covered by LoadingBlock */}
            <Spin spinning={isLoading}>
              <div className="ad-table-scroll ad-table-sticky">
                <Table<MacroIndicatorItem>
                  rowKey="code"
                  rowClassName={item => item.code === selectedCode ? 'macro-active' : ''}
                  size="small"
                  dataSource={rows}
                  columns={columns}
                  scroll={{x: isMobile ? 590 : 790}}
                  pagination={{ pageSize: 15, showSizeChanger: false, current: Math.min(positive('page'), Math.max(1,Math.ceil(rows.length/15))), onChange:page => update({page}) }}
                  onRow={(record) => ({
                    ...clickableRow(() => setSelectedCode(record.code), { role: 'button' }),
                    'aria-label': `查看 ${record.name_zh ?? record.code} 的走势`,
                  })}
                  locale={{
                    emptyText: isLoading ? '加载中...' : <EmptyState title="暂无指标数据" />,
                  }}
                />
              </div>
            </Spin>
          </Panel>
        </div>

        {/* ── Chart panel ── */}
        {mountedCode && (
          <div
            ref={chart}
            className="macro-trend"
            style={{
              transformOrigin: 'top center',
              ...enterProps.transition,
              ...(isExiting
                ? exitProps.exit
                : entered
                ? enterProps.animate
                : enterProps.initial),
            }}
            aria-hidden={isExiting}
          >
            <Panel
              title={series ? `${series.name_zh} · 走势` : '走势'}
              extra={
                <Button
                  type="link"
                  size="small"
                  onClick={() => setSelectedCode(null)}
                  aria-label="关闭走势面板"
                >
                  关闭
                </Button>
              }
            >
              {/* Keep antd Spin: overlay loading wrapper not covered by LoadingBlock */}
              <Spin spinning={seriesLoading}>
                {seriesError ? <Alert type="error" message="历史走势加载失败" action={<Button onClick={() => void retrySeries()}>重试</Button>}/> : chartOption ? (
                  <div className="ad-chart-container ad-chart-container--tall">
                    <ReactECharts echarts={echarts}
                      option={{
                        ...chartOption,
                        animation: !reducedMotion,
                      }}
                      notMerge
                    />
                  </div>
                ) : (
                  !seriesLoading && <EmptyState title="暂无历史数据" />
                )}
                {series && series.points.length > 0 && (
                  <div className="ad-mt-3 ad-timestamp">
                    {series.source} · {series.points[0].period} 起 · 共 {series.points.length} 个观测点 · 最近一期：
                    {series.points[series.points.length - 1].period}
                    （{formatValue(series.points[series.points.length - 1].value, series.unit)}）
                  </div>
                )}
                {series && <Link state={{fromList:'/macro'}} to={'/global/' + encodeURIComponent(series.code)}>查看区间与历史明细 →</Link>}
              </Spin>
            </Panel>
          </div>
        )}
      </div>
      </PageShell>
    </div>
  );
}
