/**
 * ETF 持仓分析组件集（2026-07-27 独立页 → 详情页合并）。
 *
 * 从 ``pages/EtfHoldingsHistory`` 抽出的三块可复用能力：
 *
 *   - ``EtfHoldingsKpiRow``      — 最新期 / 上期 / 累计前10权重变化 / 可用期数
 *   - ``EtfHoldingsWeightTrend`` — 累计前 10 权重走势 sparkline（仅内容，
 *                                  不带 Panel 外壳，调用方自行包裹）
 *   - ``EtfHoldingsDiffView``    — 两期持仓 diff（自带 from/to 状态与查询）
 *
 * 深链页 ``/etfs/:code/holdings-history`` 与标的详情页的 EtfHoldingsModule
 * 共用这三块，后端端点零改动（见 ``api/etfHoldingsHistory.ts``）。
 */
import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { Select, Space, Table, Tooltip } from 'antd';
import { ArrowRightOutlined, DiffOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import Panel from '@/components/Panel';
import StatCard from '@/components/StatCard';
import EmptyState from '@/components/EmptyState';
import Sparkline from '@/components/Sparkline';
import LoadingBlock from '@/components/LoadingBlock';
import ThemeTag from '@/components/ThemeTag';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import { etfHoldingsHistoryApi } from '@/api/etfHoldingsHistory';
import { useSettingsStore } from '@/stores/settings';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { NULL_PLACEHOLDER } from '@/utils/format';
import { fmtShares, fmtWeight, isNavigableCode } from '@/utils/etfHoldings';
import { clickableProps } from '@/utils/a11y';
import './EtfHoldingsAnalytics.css';
import type { ETFHoldingDiffEntry, ETFHoldingSnapshot } from '@/types/instrument';

const EMPTY_ARRAY: never[] = [];

/** Status → ThemeTag variant + label, used in the diff table. */
const STATUS_META: Record<
  string,
  { label: string; variant: 'success' | 'error' | 'warning' | 'neutral' | 'default' }
> = {
  added: { label: '新披露', variant: 'neutral' },
  removed: { label: '本期未见', variant: 'neutral' },
  increased: { label: '权重上升', variant: 'success' },
  decreased: { label: '权重下降', variant: 'warning' },
  unknown: { label: '权重缺失', variant: 'neutral' },
  unchanged: { label: '不变', variant: 'neutral' },
};

// ---------------------------------------------------------------------------
// KPI row
// ---------------------------------------------------------------------------

export interface EtfHoldingsKpiRowProps {
  /** Snapshot list, newest first (from /holdings/snapshots). */
  snapshots: ETFHoldingSnapshot[] | undefined;
  /** Aggregate of the latest disclosed rows, null if incomplete. */
  latestTotalWeight: number | null;
  loading?: boolean;
}

export function EtfHoldingsKpiRow({
  snapshots,
  latestTotalWeight,
  loading = false,
}: EtfHoldingsKpiRowProps) {
  const list = snapshots ?? EMPTY_ARRAY;
  const latestDate = list[0]?.holdings_as_of_date ?? null;
  const previous = list[1] ?? null;

  const totalWeightDelta = useMemo(() => {
    if (latestTotalWeight === null || previous?.total_weight == null) return null;
    return latestTotalWeight - previous.total_weight;
  }, [latestTotalWeight, previous]);

  return (
    <div className="ehh-kpi-row">
      <StatCard title="最新期" value={latestDate ?? NULL_PLACEHOLDER} loading={loading} />
      {list.length >= 2 && (
        <>
          <StatCard
            title="上期"
            value={previous?.holdings_as_of_date ?? NULL_PLACEHOLDER}
            loading={loading}
          />
          <StatCard
            title="最新两期差（百分点）"
            value={
              totalWeightDelta === null
                ? NULL_PLACEHOLDER
                : `${totalWeightDelta > 0 ? '+' : ''}${(totalWeightDelta * 100).toFixed(2)}`
            }
            loading={loading}
          />
        </>
      )}
      <StatCard title="可用期数" value={list.length} loading={loading} />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Weight trend sparkline (content only — caller supplies the Panel wrapper)
// ---------------------------------------------------------------------------

export interface EtfHoldingsWeightTrendProps {
  snapshots: ETFHoldingSnapshot[] | undefined;
  loading?: boolean;
}

export function EtfHoldingsWeightTrend({ snapshots, loading = false }: EtfHoldingsWeightTrendProps) {
  const isMobile = useIsMobile();

  const known = (snapshots ?? EMPTY_ARRAY).filter(s => typeof s.total_weight === 'number');
  const sparklineData = known.map(s => s.total_weight as number).reverse();

  if (loading) {
    return (
      <div className="ehh-skeleton-full">
        <LoadingBlock size="sm" />
      </div>
    );
  }
  if (sparklineData.length < 2) {
    // A single point would draw a meaningless flat line — compact empty state.
    return (
      <EmptyState
        title="暂无权重走势数据"
        description={
          sparklineData.length === 1
            ? '仅有 1 期权重完整，至少需要 2 期。'
            : '暂无可汇总的完整权重。'
        }
      />
    );
  }
  return (
    <div className="ehh-sparkline-row">
      <div className="ehh-sparkline-chart">
        <Sparkline data={sparklineData} width="100%" height={isMobile ? 32 : 48} />
      </div>
      <div className="ehh-sparkline-stats">
        <span className="ad-text-small ad-text-tertiary">{known[0].holdings_as_of_date}</span>
        <span className="tabular-nums ad-text-primary">
          {fmtWeight(sparklineData[sparklineData.length - 1])}
        </span>
        <span className="ad-text-small ad-text-tertiary">
          {known[known.length - 1].holdings_as_of_date} · {fmtWeight(sparklineData[0])}
        </span>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------
// Diff view (from → to)
// ---------------------------------------------------------------------------

export interface EtfHoldingsDiffViewProps {
  code: string;
  /** Snapshot list (newest first) — used to seed the default from/to. */
  snapshots: ETFHoldingSnapshot[] | undefined;
  /**
   * 2026-08-01 去卡片化：调用方已把本视图嵌在另一个 Panel 里时传 true，
   * 两节改为「标题层级 + hairline」代替嵌套 Panel（卡中卡拍平）。
   * 顶层使用（EtfHoldingsHistory 深链页）保持默认 false。
   */
  bare?: boolean;
}

export function EtfHoldingsDiffView({ code, snapshots, bare = false }: EtfHoldingsDiffViewProps) {
  const navigate = useNavigate();
  const colorConvention = useSettingsStore((s) => s.colorConvention);

  const dates = (snapshots ?? EMPTY_ARRAY).map(s => s.holdings_as_of_date);
  const [selection, setSelection] = useState<{ code: string; from: string; to: string }>();
  const valid = selection?.code === code && dates.includes(selection.from) && dates.includes(selection.to);
  const diffFrom = valid ? selection.from : dates[1];
  const diffTo = valid ? selection.to : dates[0];

  const diffQ = useQuery({
    queryKey: ['etf-holdings-diff', code, diffFrom, diffTo],
    queryFn: () =>
      etfHoldingsHistoryApi.diffHoldings(code, { from: diffFrom!, to: diffTo! }),
    enabled: !!code && !!diffFrom && !!diffTo && diffFrom !== diffTo,
    retry: 1,
  });

  const diffColumns: ColumnsType<ETFHoldingDiffEntry> = useMemo(
    () => [
      {
        title: '状态',
        dataIndex: 'status',
        key: 'status',
        width: 80,
        render: (v: string) => {
          const meta = STATUS_META[v] ?? { label: v, variant: 'default' as const };
          return <ThemeTag variant={meta.variant}>{meta.label}</ThemeTag>;
        },
      },
      {
        title: '代码',
        dataIndex: 'holding_code',
        key: 'holding_code',
        width: 220,
        render: (v: string) =>
          // No `name` prop — the adjacent 名称 column already shows it.
          // 2026-08-25：整行点击收敛为仅代码 chip 可点（跳标的详情）。
          isNavigableCode(v) ? (
            <span
              className="instrument-code-tag--clickable"
              {...clickableProps(
                () => navigate(`/instruments/${v}`),
                { role: 'link' },
              )}
            >
              <InstrumentCodeTag code={v} />
            </span>
          ) : (
            <InstrumentCodeTag code={v} />
          ),
      },
      {
        title: '名称',
        dataIndex: 'holding_name',
        key: 'holding_name',
        ellipsis: true,
        render: (v: string | null) => v ?? <span className="ad-text-tertiary">{NULL_PLACEHOLDER}</span>,
      },
      {
        title: '上期权重',
        dataIndex: 'from_weight',
        key: 'from_weight',
        width: 110,
        align: 'right',
        render: (v: number | null) => (
          <span className="tabular-nums ad-text-tertiary">{fmtWeight(v)}</span>
        ),
      },
      {
        title: '本期权重',
        dataIndex: 'to_weight',
        key: 'to_weight',
        width: 110,
        align: 'right',
        render: (v: number | null) => (
          <span className="tabular-nums">{fmtWeight(v)}</span>
        ),
      },
      {
        title: '变化 (百分点)',
        dataIndex: 'weight_change',
        key: 'weight_change',
        width: 120,
        align: 'right',
        render: (v: number | null) => {
          if (v === null) return <span className="ad-text-tertiary">{NULL_PLACEHOLDER}</span>;
          const riseClass =
            v > 0.00005
              ? colorConvention === 'us'
                ? 'theme-tag--fall'
                : 'theme-tag--rise'
              : v < -0.00005
              ? colorConvention === 'us'
                ? 'theme-tag--rise'
                : 'theme-tag--fall'
              : 'theme-tag--neutral';
          const sign = v > 0 ? '+' : '';
          return (
            <span className={`tabular-nums ${riseClass.replace('theme-tag--', 'ad-color-')}`}>
              {sign}
              {(v * 100).toFixed(2)}
            </span>
          );
        },
      },
      {
        title: '股数变化',
        dataIndex: 'shares_change',
        key: 'shares_change',
        width: 130,
        align: 'right',
        render: (v: number | null) => (
          <span className="tabular-nums">
            {v === null ? NULL_PLACEHOLDER : `${v > 0 ? '+' : ''}${fmtShares(v)}`}
          </span>
        ),
      },
    ],
    [colorConvention, navigate],
  );

  const pickerTitle = (
    <Space>
      <DiffOutlined />
      <span>选择对比期</span>
    </Space>
  );

  const pickerBody = (
    <Space size="small" wrap>
      <Select
        aria-label="较早披露期"
        value={diffFrom}
        placeholder="较早披露期"
        onChange={from => setSelection({ code, from, to: diffTo })}
        options={dates.filter(d => d < diffTo).map(value => ({ value, label: value }))}
      />
      <ArrowRightOutlined className="ad-text-tertiary" />
      <Select
        aria-label="较晚披露期"
        value={diffTo}
        placeholder="较晚披露期"
        onChange={to => setSelection({ code, from: diffFrom, to })}
        options={dates.filter(d => d > diffFrom).map(value => ({ value, label: value }))}
      />
    </Space>
  );

  const resultTitle = (
    <Space>
      <span>对比结果</span>
      {diffQ.data && (
        <ThemeTag variant="accent">
          {diffQ.data.from_date} → {diffQ.data.to_date}
        </ThemeTag>
      )}
    </Space>
  );

  const resultExtra = diffQ.data ? (
    <Space wrap>
      {!!diffQ.data.unknown_count && <ThemeTag variant="warning">{diffQ.data.unknown_count} 项权重缺失</ThemeTag>}
      <Tooltip title="上期名单未见，无法据此判断实际买入">
        <ThemeTag variant="neutral">{diffQ.data.added_count} 新披露</ThemeTag>
      </Tooltip>
      <Tooltip title="本期名单未见，无法据此判断实际卖出">
        <ThemeTag variant="neutral">{diffQ.data.removed_count} 本期未见</ThemeTag>
      </Tooltip>
      <Tooltip title="任一期有缺失权重时，不计算合计差值">
        <ThemeTag variant="accent">
          权重{' '}
          {diffQ.data.total_weight_change === null
            ? NULL_PLACEHOLDER
            : `${diffQ.data.total_weight_change > 0 ? '+' : ''}${(
                diffQ.data.total_weight_change * 100
              ).toFixed(2)} 个百分点`}
        </ThemeTag>
      </Tooltip>
    </Space>
  ) : undefined;

  const resultBody = diffQ.isLoading ? (
    <LoadingBlock size="md" label="对比持仓中…" />
  ) : diffQ.isError ? (
    <EmptyState title="持仓对比加载失败" description="请稍后刷新重试" />
  ) : !diffQ.data || diffQ.data.entries.length === 0 ? (
    <EmptyState
      title="暂无对比数据"
      description="至少需要两个有持仓明细的披露期"
    />
  ) : (
    <div className="ad-table-scroll">
      <Table
        size="small"
        rowKey={(r) => r.holding_code}
        columns={diffColumns}
        dataSource={diffQ.data.entries}
        pagination={false}
        scroll={{ x: 900 }}
      />
    </div>
  );

  /* bare：嵌套在外层 Panel 内时的拍平形态 — 标题层级 + hairline 分节 */
  if (bare) {
    return (
      <div className="ehh-diff-layout ehh-diff-layout--bare">
        <section className="ehh-diff-section">
          <div className="ehh-diff-section__header">
            <span className="ehh-diff-section__title">{pickerTitle}</span>
          </div>
          {pickerBody}
        </section>
        <section className="ehh-diff-section">
          <div className="ehh-diff-section__header">
            <span className="ehh-diff-section__title">{resultTitle}</span>
            {resultExtra ? (
              <div className="ehh-diff-section__extra">{resultExtra}</div>
            ) : null}
          </div>
          {resultBody}
        </section>
      </div>
    );
  }

  return (
    <div className="ehh-diff-layout">
      <Panel title={pickerTitle}>
        {pickerBody}
      </Panel>

      <Panel title={resultTitle} extra={resultExtra}>
        {resultBody}
      </Panel>
    </div>
  );
}
