import './styles.css';
import { useEffect, useMemo, useState } from 'react';
import { useLocation, useParams, useNavigate } from 'react-router-dom';
import { Statistic, Table, Tabs, Alert, Button } from 'antd';
import { ArrowUpOutlined, ArrowDownOutlined, ExperimentOutlined } from '@ant-design/icons';
import Panel from '@/components/Panel';
import LoadingBlock from '@/components/LoadingBlock';
import StrategyGuide from '@/components/workflow/StrategyGuide';
import PageHeader from '@/components/PageHeader';
import PageShell from '@/components/PageShell';
import ResponsiveGrid from '@/components/ResponsiveGrid';
import StatCard from '@/components/StatCard';
import SectionHeading from '@/components/SectionHeading';
import HelpTrigger from '@/components/HelpTrigger';
import HelpPopover from '@/components/HelpPopover';
import { useBacktestDetail } from '@/hooks/useBacktests';
import { useAttribution } from '@/hooks/useAttribution';
import { useAIHelp } from '@/hooks/useAIHelp';
import { useSettingsStore } from '@/stores/settings';
import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';
import ReactECharts from 'echarts-for-react/lib/core';
import echarts from '@/utils/echarts';
import type { EChartsOption } from 'echarts';
import { buildBacktestDetailContext } from '@/utils/helpContext';
import { getQuickQuestions } from '@/utils/helpPrompts';
import { formatDateTime } from '@/utils/datetime';
import { NULL_PLACEHOLDER } from '@/utils/format';
import ExportButton from '@/components/ExportButton';
// dataviz P0-1: ECharts cannot resolve CSS variables inside `option`.
import { resolveChartColor, subscribeChartThemeCache } from '@/utils/chartColors';
import type { BacktestMetrics, BacktestNAV, BacktestTrade } from '@/types/backtest';

function readNavColors() {
  return {
    axisLine: resolveChartColor('--text-tertiary'),
    splitLine: resolveChartColor('--border-default'),
    accent: resolveChartColor('--accent'),
    accentDim: resolveChartColor('--accent-dim'),
  };
}

export default function BacktestDetail() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const { state } = useLocation();
  const source = new URLSearchParams(state?.backtestFilters ?? '');
  const filters = new URLSearchParams();
  for (const key of ['strategy_id', 'strategy_type']) {
    const value = source.get(key);
    if (value) filters.set(key, value);
  }
  const returnToList = () => navigate({ pathname: '/backtests', search: filters.toString() });
  const { data, isLoading, error } = useBacktestDetail(id || '');
  const { data: attribution, isLoading: attributionLoading } = useAttribution(id || '');
  const { open } = useAIHelp();
  const mode = useSettingsStore((s) => s.mode);
  // Apple Design #14: react to live changes of prefers-reduced-motion via a
  // matchMedia subscription (the existing hook handles listener registration
  // and teardown).
  const prefersReducedMotion = usePrefersReducedMotion();
  const [navColors, setNavColors] = useState(readNavColors);
  useEffect(() => subscribeChartThemeCache(() => setNavColors(readNavColors())), []);
  const navData = useMemo(() => data?.daily_nav ?? [], [data?.daily_nav]);
  const navOption: EChartsOption = useMemo(
    () => ({
      // Apple Design #4 Springs: critically-damped equivalent (cubicOut,
      // no overshoot) for the initial draw; disabled under reduced motion.
      animation: !prefersReducedMotion,
      animationDuration: prefersReducedMotion ? 0 : 350,
      animationEasing: 'cubicOut',
      tooltip: {
        trigger: 'axis',
        transitionDuration: prefersReducedMotion ? 0 : 0.2,
        axisPointer: { type: 'line', snap: true },
      },
      grid: { left: 50, right: 20, top: 30, bottom: 30 },
      xAxis: {
        type: 'category',
        data: navData.map((d: BacktestNAV) => d.date),
        axisLine: { lineStyle: { color: navColors.axisLine } },
      },
      yAxis: {
        type: 'value',
        splitLine: { lineStyle: { color: navColors.splitLine } },
      },
      series: [
        {
          type: 'line',
          data: navData.map((d: BacktestNAV) => d.nav),
          smooth: true,
          lineStyle: { color: navColors.accent, width: 2 },
          itemStyle: { color: navColors.accent },
          areaStyle: { color: navColors.accentDim },
        },
      ],
    }),
    [navData, navColors, prefersReducedMotion],
  );

  if (isLoading) {
    return (
      <PageShell className="rf-work" maxWidth="wide">
        <div role="status" aria-live="polite" className="empty-state detail-loading-wrapper">
          <LoadingBlock size="lg" />
          <div className="detail-loading-message">
            正在加载回测结果…
          </div>
        </div>
      </PageShell>
    );
  }
  if (error) {
    return (
      <PageShell className="rf-work" maxWidth="wide">
        <div className="detail-error">
          <Alert
            message="加载回测失败"
            description={(error as Error)?.message ?? '网络异常，请稍后重试'}
            type="error"
            showIcon
            action={
              <Button size="small" onClick={returnToList}>
                返回回测列表
              </Button>
            }
          />
        </div>
      </PageShell>
    );
  }
  if (!data) {
    return (
      <PageShell className="rf-work" maxWidth="wide">
        <div className="detail-error">
          <Alert
            message="回测不存在"
            description={`未找到 ID 为 ${id} 的回测记录，可能已被删除或尚未生成`}
            type="warning"
            showIcon
            action={
              <Button size="small" onClick={returnToList}>
                返回回测列表
              </Button>
            }
          />
        </div>
      </PageShell>
    );
  }

  const metrics: Partial<BacktestMetrics> = data.metrics ?? {};
  const snapshot = data.config_snapshot;
  const parameters = Object.entries(snapshot?.params ?? {}).map(([name, value]) =>
    name + ' = ' + JSON.stringify(value)).join(' · ');
  const asPercent = (value: unknown) => typeof value === 'number' && Number.isFinite(value)
    ? (value * 100).toLocaleString('zh-CN', { maximumFractionDigits: 6 }) + '%' : '—';

  const handleOpenHelp = () => {
    open({
      pageType: 'backtest_detail',
      pageTitle: '回测详情',
      contextData: buildBacktestDetailContext(data),
      quickQuestions: getQuickQuestions('backtest_detail'),
    });
  };

  // Apple Design #14: respect prefers-reduced-motion — the NAV curve renders
  // instantly instead of animating in (cross-fade/instant is the Apple
  // reduced-motion pattern for non-interactive content). Uses the
  // usePrefersReducedMotion hook above so live OS changes are observed.

  const formatSigned = (v?: number | null) => {
    if (v == null) return '—';
    return `${v >= 0 ? '+' : ''}${v.toFixed(2)}`;
  };

  const kpiItems = [
    { label: '总收益', value: metrics.total_return, suffix: '%', color: metrics.total_return == null ? '' : metrics.total_return >= 0 ? 'detail-kpi-rise' : 'detail-kpi-fall', term: 'total_return' },
    { label: '夏普比率', value: metrics.sharpe_ratio, suffix: undefined, color: 'detail-kpi-accent', term: 'sharpe_ratio' },
    { label: '最大回撤', value: metrics.max_drawdown, suffix: '%', color: 'detail-kpi-fall', term: 'max_drawdown_1y' },
    { label: '胜率', value: metrics.win_rate, suffix: '%', color: 'detail-kpi-accent', term: 'win_rate' },
  ];

  const tradeColumns = [
    { title: '入场日期', dataIndex: 'entry_date' },
    { title: '出场日期', dataIndex: 'exit_date' },
    { title: '入场原价', dataIndex: 'raw_entry_price', render: (v?: number) => <span className="tabular-nums">{v ?? NULL_PLACEHOLDER}</span> },
    { title: '出场原价', dataIndex: 'raw_exit_price', render: (v?: number) => <span className="tabular-nums">{v ?? NULL_PLACEHOLDER}</span> },
    { title: '入场复权价', dataIndex: 'entry_price', render: (v: number) => <span className="tabular-nums">{v}</span> },
    { title: '出场复权价', dataIndex: 'exit_price', render: (v: number) => <span className="tabular-nums">{v}</span> },
    {
      title: '收益',
      dataIndex: 'pnl_pct',
      render: (v: number) => (
        <span
          className={`tabular-nums detail-return-cell ${v >= 0 ? 'detail-return-cell--rise' : 'detail-return-cell--fall'}`}
        >
          {v > 0 ? (
            <ArrowUpOutlined className="detail-arrow-icon" aria-label="up" />
          ) : v < 0 ? (
            <ArrowDownOutlined className="detail-arrow-icon" aria-label="down" />
          ) : null}
          {v}%
        </span>
      ),
    },
  ];

  // 概览 Panel 只放顶部 4 张 StatCard 之外的增量指标（总收益/夏普/最大回撤/
  // 胜率已在 Tab 上方展示，不再重复）
  const overviewMetrics = [
    { title: <HelpPopover termKey="annualized_return" mode={mode}>年化收益</HelpPopover>, value: metrics.annualized_return, suffix: '%' },
    { title: <HelpPopover termKey="trade_count" mode={mode}>交易次数</HelpPopover>, value: metrics.trade_count, precision: undefined },
  ];

  const overviewTab = (
    <div className="detail-tab-panel">
      <Panel title="核心指标概览" padding="md" extra={<HelpTrigger tooltip="AI 解释回测指标" onClick={handleOpenHelp} />}>
        <ResponsiveGrid cols={3} gap="md">
          {overviewMetrics.map((m, idx) => (
            <Statistic
              key={idx}
              title={m.title}
              value={m.value ?? NULL_PLACEHOLDER}
              suffix={m.value == null ? undefined : m.suffix}
              precision={m.suffix ? 2 : 0}
            />
          ))}
        </ResponsiveGrid>
      </Panel>

      <Panel
        title={<HelpPopover termKey="nav_curve" mode={mode}>净值曲线</HelpPopover>}
        padding="md"
        extra={
          navData.length > 0 && <ExportButton
            rows={navData as unknown as Record<string, unknown>[]}
            filename={`backtest-${data.id}-daily-nav`}
            headers={['date', 'nav']}
            successPrefix="已导出净值曲线"
          />
        }
      >
        {navData.length > 0 ? (
          <ReactECharts echarts={echarts} option={navOption} className="detail-chart" role="img" aria-label="回测净值图" />
        ) : (
          <Alert type="info" showIcon message="这次回测没有保存每日净值，重新运行后可查看曲线。" />
        )}
      </Panel>
    </div>
  );

  const attributionTab = attributionLoading ? (
    <LoadingBlock size="sm" />
  ) : !attribution ? (
    <Alert type="warning" showIcon message="暂时无法加载归因数据。" />
  ) : (
    <div className="detail-tab-panel">
      <Panel title="单标的收益比较" padding="md">
        <ResponsiveGrid cols={3} gap="md">
          {[
            { title: '策略净收益', value: attribution.total_return, suffix: '%' },
            { title: '买入并持有收益', value: attribution.benchmark_return, suffix: '%' },
            { title: '净超额收益', value: attribution.excess_return, suffix: ' 个百分点' },
          ].map((m) => (
            <Statistic key={m.title} title={m.title} value={m.value ?? NULL_PLACEHOLDER} suffix={m.value == null ? undefined : m.suffix} precision={2} />
          ))}
        </ResponsiveGrid>
        <p>基准按同一标的首日收盘买入、末日收盘卖出计算，使用复权价且不计费用。策略的闲置现金按零收益计算。</p>
      </Panel>

      <Panel title="择时与交易成本" padding="md">
        {attribution.method === 'single_instrument_timing' ? (
          <>
            <ResponsiveGrid cols={3} gap="md">
              <Statistic title="扣费前择时贡献" value={attribution.attribution?.gross_timing_effect ?? NULL_PLACEHOLDER} precision={2} suffix=" 个百分点" />
              <Statistic title="交易成本影响" value={attribution.attribution?.cost_effect ?? NULL_PLACEHOLDER} precision={2} suffix=" 个百分点" />
              <Statistic title="持仓交易日占比" value={attribution.summary?.in_market_pct ?? NULL_PLACEHOLDER} precision={2} suffix="%" />
            </ResponsiveGrid>
            <p>扣费前择时贡献与交易成本影响相加得到净超额收益。持仓天数含买入和卖出当日，同一天只计一次。</p>
          </>
        ) : (
          <Alert type="info" showIcon message={attribution.method === 'benchmark_unavailable'
            ? '缺少同期行情，无法计算基准与超额收益。'
            : '历史回测未保存逐笔费用。基准按当前可用行情重建，无法单独拆分择时与交易成本。'} />
        )}
      </Panel>

      <Panel title="交易统计" padding="md">
        <ResponsiveGrid cols={3} gap="md">
          {[
            { title: '总交易次数', value: attribution?.trade_stats?.total_trades, suffix: undefined },
            { title: '盈利次数', value: attribution?.trade_stats?.winning_trades, suffix: undefined },
            { title: '亏损次数', value: attribution?.trade_stats?.losing_trades, suffix: undefined },
            { title: '胜率', value: metrics.win_rate, suffix: '%' },
            { title: '平均收益', value: attribution.summary?.avg_trade_return, suffix: '%' },
          ].map((m) => (
            <Statistic key={m.title} title={m.title} value={m.value ?? NULL_PLACEHOLDER} suffix={m.value == null ? undefined : m.suffix} precision={m.suffix === '%' ? 2 : 0} />
          ))}
        </ResponsiveGrid>
      </Panel>
    </div>
  );

  const tradesTab = (
    <div className="detail-tab-panel">
      <Panel
        title={<HelpPopover termKey="trade_record" mode={mode}>交易记录</HelpPopover>}
        padding="md"
        extra={
          <ExportButton
            rows={(data.trades || []) as unknown as Record<string, unknown>[]}
            filename={`backtest-${data.id}-trades`}
            headers={['entry_date', 'exit_date', 'raw_entry_price', 'raw_exit_price', 'entry_price', 'exit_price', 'pnl_pct']}
            successPrefix="已导出交易记录"
          />
        }
      >
        <Table
          dataSource={data.trades || []}
          columns={tradeColumns}
          rowKey={(r: BacktestTrade) => `${r.entry_date}-${r.entry_price}`}
          size="small"
          scroll={{ x: 'max-content' }}
          pagination={{ pageSize: 10 }}
        />
      </Panel>
    </div>
  );

  const tabItems = [
    { key: 'overview', label: '概览', children: overviewTab },
    { key: 'attribution', label: '绩效归因', children: attributionTab },
    { key: 'trades', label: '交易记录', children: tradesTab },
  ];

  const dateRange = (data.daily_nav && data.daily_nav.length > 0)
    ? `${data.daily_nav[0].date} ~ ${data.daily_nav[data.daily_nav.length - 1].date}`
    : `${data.start_date} ~ ${data.end_date}`;

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <PageHeader
        eyebrow={<span><ExperimentOutlined className="detail-eyebrow-icon" />回测</span>}
        title={`回测详情 #${data.id}`}
        description={
          [
            snapshot?.etf_code,
            data.strategy_id ? `策略 ID：${data.strategy_id}` : null,
            dateRange,
            data.created_at ? `创建于 ${formatDateTime(data.created_at)}` : null,
          ].filter(Boolean).join(' · ')
        }
        extra={<HelpTrigger tooltip="AI 解释回测指标" onClick={handleOpenHelp} />}
      />
      <StrategyGuide topic="result" />

      <div className="rf-links">
        <Button onClick={returnToList}>回测列表</Button>
        {data.strategy_id && <Button onClick={()=>navigate('/backtests?strategy_id='+data.strategy_id)}>同策略历史</Button>}
        <Button onClick={()=>navigate('/signals')}>查看信号看板</Button>
      </div>
      {snapshot && <details className="rf-review">
        <summary>核对本次回测配置 · {snapshot.strategy_type || '策略类型未知'}</summary>
        <p style={{overflowWrap:'anywhere'}}>保存的参数 · {parameters || '未记录自定义参数'}</p>
        <p>初始资金 {snapshot.initial_capital?.toLocaleString() ?? '—'} {snapshot.currency} ·
          单边费率 {asPercent(snapshot.commission_rate)} · 滑点 {asPercent(snapshot.slippage_rate)} ·
          仓位 {asPercent(snapshot.position_size)}</p>
      </details>}
      <SectionHeading title="核心指标" />
      <ResponsiveGrid cols={4} gap="md" className="detail-section">
        {kpiItems.map((kpi) => (
          <div key={kpi.label} className={kpi.color}>
            <StatCard
              title={kpi.label}
              value={kpi.value != null ? formatSigned(kpi.value) : '—'}
              suffix={kpi.value == null ? undefined : kpi.suffix}
              term={kpi.term}
            />
          </div>
        ))}
      </ResponsiveGrid>

      <Tabs items={tabItems} defaultActiveKey="overview" />
    </PageShell>
  );
}
