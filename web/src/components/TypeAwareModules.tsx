import { formatCryptoPrice, quoteTimeUtc } from '@/utils/cryptoQuote';
import { isAxiosError } from 'axios';
import React, { useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import {
  Alert,
  Button,
  Segmented,
  Skeleton,
  Select,
  Space,
  Table,
} from 'antd';
import { useQuery } from '@tanstack/react-query';
import {
  instrumentApi,
  stockFundamentalApi,
  cryptoApi,
} from '@/api';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import HelpPopover from '@/components/HelpPopover';
import { useSettingsStore } from '@/stores/settings';
import { useCryptoSignals } from '@/hooks/useCrypto';
import {
  EtfHoldingsDiffView,
  EtfHoldingsKpiRow,
  HoldingEvidence,
  EtfHoldingsWeightTrend,
} from '@/components/EtfHoldingsAnalytics';
import { holdingSource, isNavigableCode } from '@/utils/etfHoldings';
import { shanghaiDate } from '@/utils/market';
import type { DailyValuation } from '@/api/stockFundamental';
import './TypeAwareModules.css';
import type { ETFHoldingSnapshot } from '@/types/instrument';
import type { InstrumentInfo } from '@/types/instrument';

export interface TypeAwareModulesProps {
  /** The instrument whose type drives which module is rendered. */
  instrument: InstrumentInfo;
}

type ModuleKind = 'holdings' | 'fundamentals' | 'market-data' | 'basic-info';

/**
 * Pick the "third-slot" module for an instrument, based on its
 * ``instrument_type``.
 *
 * Extension point
 * ---------------
 * This helper is intentionally trivial so the inline-layout refactor
 * (parallel task) can simply call it and then render the matching
 * component from a flat list. Keep it pure: no JSX, no hooks.
 */
export function getInstrumentModuleKind(instrumentType?: string | null): ModuleKind {
  switch (instrumentType) {
    case 'ETF':
      return 'holdings';
    case 'STOCK':
      return 'fundamentals';
    case 'CRYPTO':
      return 'market-data';
    default:
      // Unknown type (or loading). Fall back to a light basic-info card
      // so we never render an obviously wrong module.
      return 'basic-info';
  }
}

/**
 * Snapshot date picker for the ETF holdings view. Extracted here so the
 * component owns its own data fetching and doesn't pollute the parent
 * page with state.
 */
function HoldingsSnapshotPicker({
  snapshots,
  snapshotsLoading,
  value,
  onChange,
}: {
  snapshots: ETFHoldingSnapshot[] | undefined;
  snapshotsLoading: boolean;
  value: string | null;
  onChange: (next: string | null) => void;
}) {
  const options = useMemo(() => {
    const list: { label: React.ReactNode; value: string }[] = [
      { label: '最新报告期', value: '__latest__' },
    ];
    if (snapshots && snapshots.length) {
      for (const s of snapshots) {
        const date = s.holdings_as_of_date;
        list.push({
          value: date,
          label: (
            <span className="type-aware-option">
              <span className="tabular-nums">{date}</span>
              <span className="ad-text-small ad-text-tertiary">
                · {s.holding_count} 条{s.quality_issues?.length ? ' · 待核' : ''}
              </span>
            </span>
          ),
        });
      }
    }
    return list;
  }, [snapshots]);

  const sortedOptions = useMemo(() => {
    const [latest, ...rest] = options;
    const sortedRest = [...rest].sort((a, b) => (b.value > a.value ? 1 : -1));
    return [latest, ...sortedRest];
  }, [options]);

  return (
    <Select
      size="small"
      aria-label="持仓报告期"
      className="type-aware-picker"
      value={value ?? '__latest__'}
      loading={snapshotsLoading}
      disabled={snapshotsLoading && !snapshots}
      onChange={(next) => onChange(next === '__latest__' ? null : next)}
      options={sortedOptions}
      placeholder="选择报告期"
    />
  );
}

/**
 * ETF branch — top-10 holdings with snapshot picker.
 *
 * 2026-07-27 合并独立「ETF 持仓」页后的增强版：
 *   - 「明细 / 对比」Segmented：明细 = 单期快照表；对比 = 两期 diff
 *     （新增/减少/加仓/减仓，复用 EtfHoldingsAnalytics）
 *   - KPI 行（最新期/上期/累计权重变化/期数）+ 累计前10权重 sparkline
 *   - 原样展示各来源明细，不推断代码等价关系
 *   - 「持仓历史对比 →」深链到 /etfs/:code/holdings-history 完整页
 */
function EtfHoldingsModule({ instrument }: { instrument: InstrumentInfo }) {
  const navigate = useNavigate();
  const [selectedSnapshotDate, setSelectedSnapshotDate] = useState<string | null>(null);
  const [view, setView] = useState<'snapshot' | 'diff'>('snapshot');

  const { data: holdingsData, isLoading: holdingsLoading, error: holdingsError } = useQuery({
    queryKey: ['instrument-holdings', instrument.code, selectedSnapshotDate],
    queryFn: () =>
      instrumentApi
        .holdings(instrument.code, selectedSnapshotDate ? { date: selectedSnapshotDate } : undefined)
        .then((r) => r.data),
    enabled: !!instrument.code,
    retry: 1,
  });

  const { data: holdingsSnapshotsData, isLoading: snapshotsLoading, isError: snapshotError } = useQuery({
    queryKey: ['instrument-holdings-snapshots', instrument.code],
    queryFn: () => instrumentApi.holdingsSnapshots(instrument.code).then((r) => r.data),
    enabled: !!instrument.code,
    staleTime: 5 * 60 * 1000,
    retry: 1,
  });

  const snapshots = holdingsSnapshotsData?.items;

  const rows = holdingsData?.holdings ?? [];

  return (
    <Panel
      title="披露持仓"
      padding="md"
      extra={
        <Space size={8} wrap>
          <Segmented
            size="small"
            value={view}
            onChange={(v) => setView(v as 'snapshot' | 'diff')}
            options={[
              { label: '明细', value: 'snapshot' },
              { label: '对比', value: 'diff' },
            ]}
          />
          {view === 'snapshot' && (
            <HoldingsSnapshotPicker
              snapshots={snapshots}
              snapshotsLoading={snapshotsLoading}
              value={selectedSnapshotDate}
              onChange={setSelectedSnapshotDate}
            />
          )}
          <Link
            className="type-aware-history"
            to={`/etfs/${instrument.code}/holdings-history` + (selectedSnapshotDate ? `?date=${selectedSnapshotDate}` : '')}
          >
            持仓历史对比 →
          </Link>
        </Space>
      }
    >
      <EtfHoldingsKpiRow
        snapshots={snapshots}
        loading={snapshotsLoading}
      />
      <div key={view} className="ehh-mode-fade">
        {snapshotError && <Alert type="warning" message="历史持仓日期加载失败，暂时无法确认历史覆盖。" />}
        {view === 'snapshot' ? (
          <>
            <div className="type-aware-weight-trend">
              <div className="ad-text-small ad-text-tertiary type-aware-weight-trend__label">
                披露权重合计 · 最近连续同源记录
              </div>
              <EtfHoldingsWeightTrend snapshots={snapshots} loading={snapshotsLoading} />
            </div>
            {holdingsLoading ? (
              <Skeleton active paragraph={{ rows: 6 }} />
            ) : holdingsError ? (
              <Alert type="error" message="加载持仓数据失败" />
            ) : !holdingsData || !rows.length ? (
              <EmptyState
                title="暂无持仓数据"
                description={
                  selectedSnapshotDate
                    ? `该报告期 (${selectedSnapshotDate}) 暂无持仓数据`
                    : '该标的暂无持仓数据'
                }
              />
            ) : (
              <div>
                <HoldingEvidence data={holdingsData} />
                <Table
                  dataSource={rows.map((h, idx) => ({ ...h, key: idx }))}
                  pagination={false}
                  size="small"
                  scroll={{ x: 'max-content' }}
                  onRow={(row) => !isNavigableCode(row.holding_code) ? {} : ({
                    onClick: () => navigate(`/instruments/${row.holding_code}`),
                    onKeyDown: (e: React.KeyboardEvent<HTMLTableRowElement>) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        navigate(`/instruments/${row.holding_code}`);
                      }
                    },
                    tabIndex: 0,
                    role: 'link',
                    'aria-label': `${row.holding_name ?? row.holding_code} — 查看持仓详情`,
                    style: { cursor: 'pointer' },
                  })}
                  columns={[
                    { title: '股票代码', dataIndex: 'holding_code', key: 'holding_code' },
                    {
                      title: '股票名称',
                      dataIndex: 'holding_name',
                      key: 'holding_name',
                      render: (v: string | null) => v ?? '—',
                    },
                    {
                      title: '持仓权重',
                      dataIndex: 'weight',
                      key: 'weight',
                      align: 'right',
                      render: (v: number | null) => (v != null ? `${(v * 100).toFixed(2)}%` : '—'),
                    },
                    {
                      title: '来源', dataIndex: 'source', render: holdingSource,
                    },
                    {
                      title: '持股数',
                      dataIndex: 'shares',
                      key: 'shares',
                      align: 'right',
                      // Keep the source beside the observed weight on mobile.
                      responsive: ['md'],
                      render: (v: number | null) => (v != null ? v.toLocaleString() : '—'),
                    },
                    {
                      title: '持仓市值',
                      dataIndex: 'market_value',
                      key: 'market_value',
                      align: 'right',
                      responsive: ['md'],
                      render: (v: number | null) => (v != null ? v.toLocaleString() : '—'),
                    },
                    {
                      title: '报告期',
                      dataIndex: 'holdings_as_of_date',
                      key: 'holdings_as_of_date',
                      responsive: ['md'],
                      render: (v: string | null) => v ?? '—',
                    },
                  ]}
                />
              </div>
            )}
          </>
        ) : (
          <EtfHoldingsDiffView code={instrument.code} snapshots={snapshots} bare />
        )}
      </div>
    </Panel>
  );
}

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

/**
 * STOCK branch — basic financial highlights with a clear placeholder
 * for fundamentals that the API doesn't yet expose on
 * ``InstrumentInfo``. We render ``market_cap`` from the instrument
 * itself when available, plus a richer valuation block from
 * ``stockFundamentalApi`` (PE / PB / EPS …) for A-share names.
 */
function StockFundamentalsModule({ instrument }: { instrument: InstrumentInfo }) {
  const { data: stockFund, isLoading: fundLoading, error: fundError, refetch: retryFund } = useQuery({
    queryKey: ['stock-fundamental', instrument.code],
    queryFn: () => stockFundamentalApi.get(instrument.code).then((r) => r.data),
    enabled: !!instrument.code,
    retry: 1,
  });

  const fundAvailable = !fundLoading && !fundError && stockFund != null;
  const missing = isAxiosError(fundError) && fundError.response?.status === 404;

  return (
    <Panel title="估值与财务" padding="md" extra={fundAvailable ? <span className="ad-text-small">估值日 {stockFund.trade_date || '未知'}</span> : undefined}>
      {fundLoading ? (
        <Skeleton active paragraph={{ rows: 4 }} />
      ) : fundError && !missing ? (
        <Alert type="warning" message="基本面读取失败" action={<Button onClick={() => retryFund()}>重试</Button>} />
      ) : !fundAvailable ? (
        <EmptyState
          title="财务数据待接入"
          description="当前 API 尚未返回该个股的基本面数据；可稍后再来查看，或关注综合评分与近期研报获取定性判断。"
        />
      ) : (
        <div>
          <div className="valuation-grid">
            {fundAvailable && stockFund
              ? [
                  { title: 'PE (TTM)', value: stockFund.pe_ttm, suffix: '倍', precision: 2 },
                  { title: 'PB', value: stockFund.pb, suffix: '倍', precision: 2 },
                  {
                    title: '总市值',
                    value: stockFund.total_mv != null ? (stockFund.total_mv / 10000).toFixed(2) : undefined,
                    suffix: '亿 CNY',
                  },
                  {
                    title: '流通市值',
                    value: stockFund.circ_mv != null ? (stockFund.circ_mv / 10000).toFixed(2) : undefined,
                    suffix: '亿 CNY',
                  },
                  {
                    title: '换手率（自由流通）',
                    value: stockFund.turnover_rate_f,
                    suffix: '%',
                    precision: 2,
                  },
                  { title: '量比', value: stockFund.volume_ratio, precision: 2 },
                  stockFund.eps != null
                    ? { title: 'EPS（最新财报）', value: stockFund.eps, suffix: '元', precision: 2 }
                    : null,
                  stockFund.roe != null
                    ? { title: 'ROE（最新财报）', value: stockFund.roe, suffix: '%', precision: 2 }
                    : null,
                  stockFund.revenue_yoy != null
                    ? { title: '营收 YoY', value: stockFund.revenue_yoy, suffix: '%', precision: 2 }
                    : null,
                  stockFund.grossprofit_margin != null
                    ? { title: '毛利率', value: stockFund.grossprofit_margin, suffix: '%', precision: 2 }
                    : null,
                ]
                  .filter(Boolean)
                  .map((m: any) => (
                    <div key={m.title} className="valuation-cell">
                      <div className="valuation-cell__label">{m.title}</div>
                      <div className="valuation-cell__value tabular-nums">
                        {m.value !== undefined && m.value !== null ? (
                          <>
                            {typeof m.value === 'number' && m.precision !== undefined
                              ? m.value.toFixed(m.precision)
                              : m.value}
                            {m.suffix && <span className="valuation-cell__suffix">{m.suffix}</span>}
                          </>
                        ) : (
                          <span className="valuation-cell__empty">—</span>
                        )}
                      </div>
                    </div>
                  ))
              : null}
          </div>
          <Alert
            type="info"
            message="数据来源：Tushare Pro"
            description={`估值日期：${stockFund?.trade_date || '未知'}。`}
            className="valuation-alert ad-mt-3"
          />
        </div>
      )}
      {instrument.market === 'A股' && (
        <ValuationHistory key={instrument.code} instrument={instrument} latest={stockFund?.trade_date} />
      )}
    </Panel>
  );
}

const valuationGroups = {
  估值倍数: [['pe_ttm', 'PE（TTM）'], ['pe', 'PE（静态）'], ['pb', 'PB']],
  换手与量比: [['turnover_rate', '换手率（%）'], ['turnover_rate_f', '自由流通换手率（%）'], ['volume_ratio', '量比']],
  股本与市值: [
    ['total_share', '总股本（万股）'], ['float_share', '流通股本（万股）'],
    ['free_share', '自由流通股本（万股）'], ['total_mv', '总市值（万元）'], ['circ_mv', '流通市值（万元）'],
  ],
} as const satisfies Record<string, readonly [Exclude<keyof DailyValuation, 'trade_date'>, string][]>;
type ValuationGroup = keyof typeof valuationGroups;
const valuationNumber = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 4 });

function ValuationHistory({ instrument, latest }: TypeAwareModulesProps & { latest?: string }) {
  const today = shanghaiDate();
  const first = instrument.inception_date && instrument.inception_date > '2000-01-01'
    ? instrument.inception_date : '2000-01-01';
  const thisYear = Number(today.slice(0, 4));
  const years = Array.from({ length: thisYear - Number(first.slice(0, 4)) + 1 }, (_, i) => thisYear - i);
  const [open, setOpen] = useState(false);
  const [year, setYear] = useState(thisYear);
  const [group, setGroup] = useState<ValuationGroup>('估值倍数');
  const start = first > `${year}-01-01` ? first : `${year}-01-01`;
  const end = year === thisYear ? today : `${year}-12-31`;
  const columns = valuationGroups[group];
  const history = useQuery({
    queryKey: ['valuation-history', instrument.code, start, end],
    queryFn: async ({ signal }) =>
      (await stockFundamentalApi.history(instrument.code, start, end, signal)).data.items.slice().reverse(),
    enabled: open && start <= end,
    retry: false,
    refetchOnWindowFocus: false,
    staleTime: 60_000,
  });
  const rows = history.data || [];
  const measured = rows.filter(row => columns.some(([field]) => row[field] != null)).length;

  if (first > today) return null;
  return (
    <section className="valuation-history">
      <button type="button" className="valuation-history__toggle" aria-expanded={open}
        onClick={() => {
          if (!open && !history.isFetched && latest && latest >= first && latest <= today) {
            setYear(Number(latest.slice(0, 4)));
          }
          setOpen(!open);
        }}>
        逐日估值与换手率 <span aria-hidden="true">{open ? '−' : '＋'}</span>
      </button>
      {open && <>
        <div className="valuation-history__tools">
          <select aria-label="估值年份" value={year} onChange={e => setYear(Number(e.target.value))}>
            {years.map(y => <option key={y} value={y}>{y} 年</option>)}
          </select>
          <select aria-label="逐日指标" value={group} onChange={e => setGroup(e.target.value as ValuationGroup)}>
            {Object.keys(valuationGroups).map(g => <option key={g}>{g}</option>)}
          </select>
          <span role="status">
            {start} 至 {end}
            {history.isLoading ? ' · 读取中…' : history.isSuccess && (
              rows.length ? ` · ${rows.length} 条记录，其中 ${measured} 天有本组数据` : ' · 暂无逐日记录'
            )}
          </span>
        </div>
        {history.isError ? (
          <Alert type="warning" message="逐日估值读取失败" action={<Button onClick={() => history.refetch()}>重试</Button>} />
        ) : rows.length > 0 && (
          // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex -- arrow-key scrolling in Safari
          <div key={year} tabIndex={0} role="region" aria-label="逐日指标滚动表" className="valuation-history__scroll">
            <table aria-label={`${instrument.code} ${year} 年${group}`}>
              <thead><tr>
                <th scope="col">交易日</th>
                {columns.map(([field, label]) => <th key={field} scope="col">{label}</th>)}
              </tr></thead>
              <tbody>{rows.map(row => (
                <tr key={row.trade_date}>
                  <th scope="row">{row.trade_date}</th>
                  {columns.map(([field]) => {
                    const value = row[field];
                    return <td key={field}>{value == null ? '—' : valuationNumber.format(value)}</td>;
                  })}
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
        <p>Tushare 逐日数据仍在补录，日期可能不连续。— 表示缺测或不适用。历史估值可能经事后修订，不能据此还原当时已披露的财务信息。</p>
      </>}
    </section>
  );
}

/**
 * CRYPTO branch — live market data card. Pulls ``cryptoApi.get``
 * which returns price, 24h change, 24h volume and 24h high / low.
 * Display only measurements supplied by the spot ticker.
 */
function CryptoMarketDataModule({ instrument }: { instrument: InstrumentInfo }) {
  const { data: cryptoDetail, isLoading, error } = useQuery({
    queryKey: ['crypto-detail', instrument.code],
    queryFn: () => cryptoApi.get(instrument.code),
    enabled: !!instrument.code && instrument.instrument_type === 'CRYPTO',
    retry: 1,
  });

  if (isLoading) {
    return (
      <Panel title="市场数据" padding="md">
        <Skeleton active paragraph={{ rows: 4 }} />
      </Panel>
    );
  }
  if (error || !cryptoDetail) {
    return (
      <Panel title="市场数据" padding="md">
        <EmptyState
          title="市场数据获取失败"
          description="无法加载数字货币实时行情，请稍后重试"
        />
      </Panel>
    );
  }

  const quantity = (value?: number | null) => value == null ? undefined :
    value > 0 && value < 1 ? formatCryptoPrice(value) :
      value.toLocaleString('zh-CN', { maximumFractionDigits: 4 });
  const change = cryptoDetail.change_pct ?? cryptoDetail.change_24h ?? null;
  const cells = [
    {
      title: '最新价',
      value:
        cryptoDetail.price != null
          ? `${formatCryptoPrice(cryptoDetail.price)} ${cryptoDetail.currency || 'USDT'}`
          : undefined,
    },
    {
      title: '24h 涨跌',
      value: change != null ? `${change >= 0 ? '+' : ''}${change.toFixed(2)}%` : undefined,
      color: change ? (change > 0 ? 'detail-kpi-rise' : 'detail-kpi-fall') : undefined,
    },
    {
      title: '24h 最高',
      value: cryptoDetail.high_24h != null ? formatCryptoPrice(cryptoDetail.high_24h) : undefined,
    },
    {
      title: '24h 最低',
      value: cryptoDetail.low_24h != null ? formatCryptoPrice(cryptoDetail.low_24h) : undefined,
    },
    {
      title: '24h 成交量',
      value: quantity(cryptoDetail.volume_24h),
      suffix: instrument.code.replace(/\.US$/, ''),
    },
    {
      title: '24h 成交额',
      value:
        quantity(cryptoDetail.amount_24h),
      suffix: cryptoDetail.currency || 'USDT',
    },
  ].filter((c) => c.value != null);

  const timestamp = quoteTimeUtc(cryptoDetail.last_updated);
  return (
    <Panel title="Binance 现货 · 滚动 24 小时" padding="md"
      extra={timestamp ? <span className="ad-text-small ad-text-tertiary">{timestamp}</span> : null}
    >
      {cryptoDetail.spot_last_day ? (
        <EmptyState title="该现货交易对已下架"
          description={`最后交易日 ${cryptoDetail.spot_last_day}（UTC）。仅展示历史资料，不拼接其他交易对。`} />
      ) : cryptoDetail.price == null ? (
        <EmptyState title="暂未取得现货报价" description="交易所未返回可核实的价格，历史日线仍可单独查看。" />
      ) : (
      <div className="valuation-grid">
        {cells.map((c) => (
          <div key={c.title} className={`valuation-cell ${c.color ?? ''}`}>
            <div className="valuation-cell__label">{c.title}</div>
            <div className="valuation-cell__value tabular-nums">
              {c.value}
              {c.suffix && <span className="valuation-cell__suffix">{c.suffix}</span>}
            </div>
          </div>
        ))}
      </div>
      )}
    </Panel>
  );
}

/**
 * CRYPTO branch — 交易信号表。
 *
 * 2026-08-02 IA 合并（P0-3）：自原 CryptoDetail 页「交易信号」tab 移植，
 * 数据源不变（cryptoApi.signals → SignalService.get_signals_for_etf）。
 */
function CryptoSignalsModule({ instrument }: { instrument: InstrumentInfo }) {
  const mode = useSettingsStore((s) => s.mode);
  const { data: signals, isLoading, error } = useCryptoSignals(
    instrument.instrument_type === 'CRYPTO' ? instrument.code : '',
    20,
  );

  if (isLoading) {
    return (
      <Panel title="交易信号" padding="md">
        <Skeleton active paragraph={{ rows: 4 }} />
      </Panel>
    );
  }
  if (error) {
    return (
      <Panel title="交易信号" padding="md">
        <EmptyState
          title="交易信号获取失败"
          description="无法加载该标的的最近交易信号，请稍后重试"
        />
      </Panel>
    );
  }

  return (
    <Panel title="交易信号" padding="md">
      {!signals || signals.length === 0 ? (
        <EmptyState
          title="暂无交易信号"
          description="该标的近期未产生策略信号，可稍后再来查看"
        />
      ) : (
        <Table
          dataSource={signals}
          rowKey="id"
          size="small"
          pagination={{ pageSize: 10 }}
          scroll={{ x: 'max-content' }}
          columns={[
            { title: '日期', dataIndex: 'trade_date' },
            {
              title: <HelpPopover termKey="signal_type" mode={mode}>信号</HelpPopover>,
              dataIndex: 'signal_type',
            },
            {
              title: <HelpPopover termKey="strength" mode={mode}>强度</HelpPopover>,
              dataIndex: 'strength',
              render: (v: number) => <span className="tabular-nums">{v}</span>,
            },
          ]}
        />
      )}
    </Panel>
  );
}

/**
 * Generic fallback — render whatever descriptive fields the instrument
 * exposes. Used when ``instrument_type`` is unknown / missing so we
 * never accidentally show an ETF-specific holdings table on, say, a
 * future FUND index type.
 */
function BasicInfoModule({ instrument }: { instrument: InstrumentInfo }) {
  const rows: { title: string; value: React.ReactNode }[] = [];

  if (instrument.category) rows.push({ title: '一级分类', value: instrument.category });
  if (instrument.sub_category) rows.push({ title: '二级分类', value: instrument.sub_category });
  if (instrument.sector) rows.push({ title: '板块', value: instrument.sector });
  if (instrument.industry) rows.push({ title: '行业', value: instrument.industry });
  if (instrument.country) rows.push({ title: '国家', value: instrument.country });
  if (instrument.exchange) rows.push({ title: '交易所', value: instrument.exchange });
  if (instrument.underlying_index)
    rows.push({ title: '跟踪指数', value: instrument.underlying_index });
  if (instrument.fund_manager) rows.push({ title: '基金经理', value: instrument.fund_manager });
  if (instrument.fund_size != null) {
    rows.push({
      title: '基金规模',
      value: formatFundSize(instrument.fund_size, instrument.market),
    });
  }
  if (instrument.market_cap != null) {
    rows.push({
      title: '市值',
      value: formatMarketCap(instrument.market_cap, instrument.market),
    });
  }
  if (instrument.inception_date) rows.push({ title: '成立日期', value: instrument.inception_date });
  if (instrument.expense_ratio != null) {
    rows.push({ title: '管理费率', value: `${instrument.expense_ratio.toFixed(2)}%` });
  }

  if (rows.length === 0) {
    return (
      <Panel title="基本信息" padding="md">
        <EmptyState title="暂无基础信息" description="该标的无可展示的基础字段" />
      </Panel>
    );
  }

  return (
    <Panel title="基本信息" padding="md">
      <div className="valuation-grid">
        {rows.map((r) => (
          <div key={r.title} className="valuation-cell">
            <div className="valuation-cell__label">{r.title}</div>
            <div className="valuation-cell__value tabular-nums">{r.value}</div>
          </div>
        ))}
      </div>
    </Panel>
  );
}

/**
 * Type-aware "third-slot" module for the instrument detail page.
 *
 * Branches on ``instrument.instrument_type``:
 *
 *   - ``ETF``   → top-10 holdings (with historical snapshot picker)
 *   - ``STOCK`` → basic financial highlights (placeholder until the
 *                  API exposes per-instrument fundamentals)
 *   - ``CRYPTO``→ market data card (price / 24h volume / 24h change)
 *                 + 交易信号表（2026-08-02 自 CryptoDetail 移植）
 *
 * The component is fully self-contained — it owns its own data
 * fetching and snapshot picker state — so the parent page can drop it
 * in directly without coordinating queries. This keeps the upcoming
 * inline-layout refactor (parallel task) a search-and-replace away.
 */
export default function TypeAwareModules({ instrument }: TypeAwareModulesProps) {
  const kind = getInstrumentModuleKind(instrument.instrument_type);
  switch (kind) {
    case 'holdings':
      return <EtfHoldingsModule key={instrument.code} instrument={instrument} />;
    case 'fundamentals':
      return <StockFundamentalsModule instrument={instrument} />;
    case 'market-data':
      // CRYPTO：实时市场数据卡 + 交易信号（原 CryptoDetail「交易信号」tab）
      return (
        <>
          <CryptoMarketDataModule instrument={instrument} />
          <CryptoSignalsModule instrument={instrument} />
        </>
      );
    case 'basic-info':
    default:
      return <BasicInfoModule instrument={instrument} />;
  }
}
