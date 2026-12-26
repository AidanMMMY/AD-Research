/**
 * ETF 持仓历史（ETFs Holdings History）— AlloyResearch Phase 1.
 *
 * Route: ``/etfs/:code/holdings-history``（深链保留）
 *
 * 2026-07-27 合并改版：独立「ETF 持仓」菜单已并入标的详情页持仓模块
 * （TypeAwareModules → EtfHoldingsModule），本页降级为深链完整视图。
 * KPI / 权重走势 / 两期 diff 已抽为共享组件 ``components/EtfHoldingsAnalytics``，
 * 来源核验与格式化工具在 ``utils/etfHoldings.ts``。
 *
 * Layout (light-clean, no glass effects):
 *   ┌──────────────────────────────────────────────────┐
 *   │ PageHeader  (标的 + 名称 + 简要描述)                │
 *   ├──────────────────────────────────────────────────┤
 *   │ KPI row       (最新期 / 上期 / 累计变化 / 期数)    │
 *   │ Sparkline     (披露权重合计 · 最近连续同源记录)                │
 *   ├──────────────────────────────────────────────────┤
 *   │ Timeline +   (左侧日期列)                         │
 *   │ Snapshots     (右侧选中期的快照表格)               │
 *   ├──────────────────────────────────────────────────┤
 *   │ Diff panel    (选择 from → to, 查看新增/减少/      │
 *   │                变化)                              │
 *   └──────────────────────────────────────────────────┘
 *
 * Data sources (see ``web/src/api/etfHoldingsHistory.ts``):
 *   - GET /api/v1/etfs/{code}/holdings/snapshots
 *   - GET /api/v1/etfs/{code}/holdings?date=YYYY-MM-DD
 *   - GET /api/v1/etfs/{code}/holdings/diff?from=…&to=…
 */
import { useMemo, useState } from 'react';
import { Link, Navigate, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Button, Segmented, Space, Table, Tag, message } from 'antd';
import { ArrowLeftOutlined, ReloadOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import SectionHeading from '@/components/SectionHeading';
import EmptyState from '@/components/EmptyState';
import LoadingBlock from '@/components/LoadingBlock';
import ThemeTag from '@/components/ThemeTag';
import LastUpdated from '@/components/LastUpdated';
import {
  EtfHoldingsDiffView,
  EtfHoldingsKpiRow,
  HoldingEvidence,
  EtfHoldingsWeightTrend,
} from '@/components/EtfHoldingsAnalytics';
import { useInstrumentDetail } from '@/hooks/useInstrumentList';
import { etfHoldingsHistoryApi } from '@/api/etfHoldingsHistory';
import { NULL_PLACEHOLDER } from '@/utils/format';
import { fmtShares, fmtWeight, isNavigableCode, holdingSource, usableSnapshot, comparableRun } from '@/utils/etfHoldings';
import './styles.css';
import type { ETFHoldingItem, ETFHoldingSnapshot } from '@/types/instrument';

const EMPTY_ARRAY: never[] = [];

// ---------------------------------------------------------------------------
// Page
// ---------------------------------------------------------------------------

type ViewMode = 'snapshot' | 'diff';

export default function EtfHoldingsHistoryPage() {
  const { code = '' } = useParams<{ code: string }>();
  const navigate = useNavigate();
  const client = useQueryClient();

  const instrumentQ = useInstrumentDetail(code);

  // -- Snapshot list -------------------------------------------------------
  const snapshotsQ = useQuery({
    queryKey: ['etf-holdings-snapshots', code],
    queryFn: () => etfHoldingsHistoryApi.listSnapshots(code),
    enabled: !!code,
    staleTime: 5 * 60 * 1000,
  });

  const snapshots: ETFHoldingSnapshot[] = snapshotsQ.data?.items ?? EMPTY_ARRAY;
  const latestDate = snapshots[0]?.holdings_as_of_date ?? null;

  // -- Selected snapshot (timeline → table) --------------------------------
  const [params, setParams] = useSearchParams();
  const requested = params.get('date');
  const selectedDate = requested && snapshots.some(s => s.holdings_as_of_date === requested)
    ? requested : latestDate;
  const unknownDate = !!requested && !!latestDate && selectedDate !== requested;

  const holdingsQ = useQuery({
    queryKey: ['etf-holdings', code, selectedDate],
    queryFn: () =>
      etfHoldingsHistoryApi.getHoldings(code, selectedDate ? { date: selectedDate } : undefined),
    enabled: !!code && !!selectedDate,
    retry: 1,
  });

  // -- View mode (snapshot vs diff) ----------------------------------------
  const [view, setView] = useState<ViewMode>('snapshot');

  // -- Handlers ------------------------------------------------------------
  const handleRefresh = async () => {
    const result = await snapshotsQ.refetch();
    if (result.isError || (selectedDate && view === 'snapshot' && (await holdingsQ.refetch()).isError)) {
      message.error('刷新失败，请稍后重试');
      return;
    }
    if (view === 'diff') {
      try {
        await client.invalidateQueries({ queryKey: ['etf-holdings-diff', code] }, { throwOnError: true });
      } catch {
        message.error('持仓对比刷新失败');
        return;
      }
    }
    message.success('已刷新');
  };

  // -- Columns: snapshot table --------------------------------------------
  const snapshotColumns: ColumnsType<ETFHoldingItem> = useMemo(
    () => [
      {
        title: '证券 / 代码',
        dataIndex: 'holding_code',
        key: 'holding_code',
        render: (code: string, row) => {
          const label = (
            <span className="ehh-security">
              {row.holding_name && <span>{row.holding_name}</span>}
              <span className="tabular-nums">{code}</span>
            </span>
          );
          return isNavigableCode(code)
            ? <Link to={'/instruments/' + encodeURIComponent(code)}>{label}</Link>
            : label;
        },
      },
      {
        title: '权重',
        dataIndex: 'weight',
        key: 'weight',
        width: 88,
        align: 'right',
        render: (v: number | null) => (
          <span className="tabular-nums ad-text-primary">{fmtWeight(v)}</span>
        ),
      },
      {
        title: '来源', dataIndex: 'source', width: 114, render: holdingSource,
      },
      {
        title: '股数',
        dataIndex: 'shares',
        key: 'shares',
        width: 130,
        align: 'right',
        render: (v: number | null) => <span className="tabular-nums">{fmtShares(v)}</span>,
      },
      {
        title: '市值',
        dataIndex: 'market_value',
        key: 'market_value',
        width: 130,
        align: 'right',
        render: (v: number | null) => (
          <span className="tabular-nums ad-text-tertiary">
            {v == null || !Number.isFinite(v) ? NULL_PLACEHOLDER : `${(v / 1e8).toFixed(2)} 亿`}
          </span>
        ),
      },
    ],
    [],
  );

  // ------------------------------------------------------------------------
  // Render
  // ------------------------------------------------------------------------
  const instrument = instrumentQ.data;
  const pageTitle = instrument
    ? `${instrument.name}（${instrument.code}）持仓历史`
    : `ETF 持仓历史 ${code}`;

  // 无 code 的 picker 版已随侧边栏菜单一并移除（2026-07-27）；直接访问
  // /etfs/holdings-history 的兜底走标的列表。
  if (!code) {
    return <Navigate to="/instruments" replace />;
  }

  return (
    <PageShell maxWidth="wide">
      {/* Back link + PageHeader */}
      <Button
        type="text"
        icon={<ArrowLeftOutlined />}
        onClick={() => navigate(`/instruments/${code}`)}
        className="ad-mb-3"
      >
        返回标的详情
      </Button>

      <PageHeader
        eyebrow="ETF 投研"
        title={pageTitle}
        description={
          instrument
            ? `${instrument.market ?? ''} · ${instrument.category ?? 'ETF'} · ${
                instrument.underlying_index ?? ''
              }`
            : '查看 ETF 季度披露的持仓变化、累计权重走势与单期明细。'
        }
        extra={
          <Space>
            <LastUpdated at={snapshotsQ.dataUpdatedAt} />
            <Button icon={<ReloadOutlined />} onClick={handleRefresh}>
              刷新
            </Button>
          </Space>
        }
        tutorial={
          <>
            选择披露期查看当期持仓，切换到 <b>两期对比</b> 查看披露名单和权重变化。
            名单变化不代表实际买卖。任一期权重缺失时不计算合计差值。
          </>
        }
      />

      {/* KPI Row — comparison cards only render with ≥2 disclosure periods. */}
      <EtfHoldingsKpiRow
        snapshots={snapshots}
        loading={snapshotsQ.isLoading}
      />

      {/* Sparkline — cumulative top-10 weight trend */}
      <Panel
        title="披露权重合计 · 最近连续同源记录"
        extra={
          <span className="ad-text-small ad-text-tertiary">
            {comparableRun(snapshots).length} 个披露期
          </span>
        }
        className="ad-mb-5"
      >
        <EtfHoldingsWeightTrend snapshots={snapshots} loading={snapshotsQ.isLoading} />
      </Panel>

      {/* Mode switch */}
      <div className="ehh-mode-switch">
        <SectionHeading
          title={view === 'snapshot' ? '单期持仓' : '两期对比'}
          eyebrow={view === 'snapshot' ? 'Snapshot' : 'Diff'}
        />
        <Segmented
          value={view}
          onChange={(v) => setView(v as ViewMode)}
          options={[
            { label: '单期持仓', value: 'snapshot' },
            { label: '两期对比', value: 'diff' },
          ]}
        />
      </div>

      {/* Body: timeline (left) + content (right) */}
      <div key={view} className="ehh-mode-fade">
        {view === 'snapshot' ? (
          <div className="ehh-snapshot-layout">
            {/* Timeline */}
            <Panel title="披露期">
              {snapshotsQ.isLoading ? (
                <LoadingBlock size="md" />
              ) : snapshotsQ.isError ? (
                <EmptyState title="披露期加载失败" description="请稍后刷新重试" />
              ) : snapshots.length === 0 ? (
                <EmptyState
                  title="尚无披露期"
                  description="该 ETF 暂无季度披露数据"
                />
              ) : (
                <ul className="ehh-timeline">
                  {snapshots.map((s) => {
                    const isActive = s.holdings_as_of_date === selectedDate;
                    return (
                      <li key={s.holdings_as_of_date}>
                        <button
                          type="button"
                          onClick={() => {
                            const next = new URLSearchParams(params);
                            next.set('date', s.holdings_as_of_date);
                            setParams(next, { replace: true });
                          }}
                          aria-pressed={isActive}
                          className={`ehh-timeline-btn${isActive ? ' ehh-timeline-btn--active' : ''}`}
                        >
                          <div className="ehh-timeline-btn__row">
                            <span className="tabular-nums">{s.holdings_as_of_date}</span>
                            <Tag>{s.holding_count}</Tag>
                          </div>
                          {usableSnapshot(s) ? (
                            <div className="ad-text-small ad-text-tertiary ehh-timeline-btn__weight">
                              合计 {fmtWeight(s.total_weight)}
                            </div>
                          ) : <div className="ad-text-small ehh-timeline-btn__weight">仅供核对</div>}
                        </button>
                      </li>
                    );
                  })}
                </ul>
              )}
            </Panel>

            {/* Selected snapshot table */}
            <Panel
              title={
                selectedDate ? (
                  <Space>
                    <span>持仓明细</span>
                    <ThemeTag variant="accent">{selectedDate}</ThemeTag>
                  </Space>
                ) : (
                  '持仓明细'
                )
              }
            >
              {unknownDate && <p role="status">未收录指定报告期，现展示最新一期。</p>}
              {holdingsQ.isLoading ? (
                <LoadingBlock size="md" label="加载持仓中…" />
              ) : holdingsQ.isError || snapshotsQ.isError ? (
                <EmptyState title="持仓加载失败" description="请稍后刷新重试" />
              ) : !holdingsQ.data || holdingsQ.data.holdings.length === 0 ? (
                <EmptyState
                  title="该期暂无持仓数据"
                  description="可能是新披露期或数据未拉取"
                />
              ) : (
                <div>
                  <HoldingEvidence data={holdingsQ.data} />
                  <Table
                    size="small"
                    rowKey="rowId"
                    columns={snapshotColumns}
                    dataSource={holdingsQ.data.holdings.map((row, rowId) => ({ ...row, rowId }))}
                    pagination={false}
                    scroll={{ x: 602 }}
                  />
                </div>
              )}
            </Panel>
          </div>
        ) : (
          <EtfHoldingsDiffView code={code} snapshots={snapshots} />
        )}
      </div>
    </PageShell>
  );
}
