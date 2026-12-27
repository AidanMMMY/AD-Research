import { useMarketQuery } from '@/hooks/useMarketQuery';
import { CapitalHeader, CapitalLink, DisclosureEvidence, capitalPath, sessionDate } from '../Capital';
import dayjs from 'dayjs';
import '@/components/market-summary.css';
import { type ReactNode } from 'react';
import './styles.css';
import {
  DatePicker, Table, List, Input, Select, Button, Segmented, Space, Tag, message, Tabs,
} from 'antd';
import { ReloadOutlined, SearchOutlined, FundOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { useNavigate } from 'react-router-dom';
import PageShell from '@/components/PageShell';

import Panel from '@/components/Panel';
import LoadingBlock from '@/components/LoadingBlock';

import EmptyState from '@/components/EmptyState';
import ResponsiveGrid from '@/components/ResponsiveGrid';
import StatCard from '@/components/StatCard';
import { useAuthStore } from '@/stores/auth';
import { QueryStatusAlert, readableData } from '@/components/DataFreshnessHint';
import LastUpdated from '@/components/LastUpdated';
import ReturnTagPct from '@/components/ReturnTagPct';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import { NULL_PLACEHOLDER } from '@/utils/format';
import { getReturnColor } from '@/utils/color';
import { clickableRow } from '@/utils/a11y';
import { useDebounce } from '@/hooks/useDebounce';
import { useIsMobile } from '@/hooks/useBreakpoint';
import {
  useMicrostructureLhb,
  useMicrostructureHsgt,
  useMicrostructureMargin,
  useMicrostructureReleases,
  useMicrostructureSummary,
  useRefreshMicrostructure,
} from '@/api/microstructure';
import type {
  LhbRecord,
  HsgtFlow,
  MarginBalance,
  RestrictedRelease,
} from '@/api/microstructure';

/**
 * Apple-style motion layer (scoped to this page):
 * - Response: feedback lands on pointer-down (:active, 0ms), release springs back.
 * - Springs: critically-damped-ish cubic-bezier; transform-only for frame smoothness.
 * - Typography: size-specific tracking (large tight, small loose).
 * - Reduced motion: cross-fade only, transforms disabled.
 */
const ADX_STYLE = `
.adx-microstructure {
  /* Critically-damped monotonic curve: y2 ≤ 1, no overshoot. */
  --adx-spring: cubic-bezier(0.32, 0.72, 0, 1);
  --adx-ease-out: cubic-bezier(0.22, 0.9, 0.3, 1);
}
.adx-microstructure .ant-btn {
  touch-action: manipulation;
  transition: transform 240ms var(--adx-spring), background-color 140ms var(--adx-ease-out);
}
.adx-microstructure .ant-btn:active {
  transform: scale(0.97);
  transition-duration: 0ms;
}
.adx-microstructure .ant-tabs-tab {
  touch-action: manipulation;
  transition: color 140ms var(--adx-ease-out);
}
.adx-microstructure .ant-table-tbody > tr {
  transition: background-color 140ms var(--adx-ease-out);
}
.adx-microstructure h1,
.adx-microstructure h2,
.adx-microstructure .ant-typography h1,
.adx-microstructure .ant-typography h2 {
  letter-spacing: -0.02em;
  line-height: 1.18;
}
.adx-microstructure .ad-text-xs,
.adx-microstructure .ad-text-small {
  letter-spacing: 0.01em;
}
@media (prefers-reduced-motion: reduce) {
  .adx-microstructure *,
  .adx-microstructure *::before,
  .adx-microstructure *::after {
    animation-duration: 0.001ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.001ms !important;
    scroll-behavior: auto !important;
  }
  .adx-microstructure .ant-btn:active {
    transform: none;
  }
}
`;

function AdxShell({ children }: { children: ReactNode }) {
  return (
    <div className="adx-microstructure">
      <style>{ADX_STYLE}</style>
      {children}
    </div>
  );
}

function formatMoney(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined) return NULL_PLACEHOLDER;
  if (Math.abs(v) >= 1e8) return `${(v / 1e8).toFixed(digits)} 亿`;
  if (Math.abs(v) >= 1e4) return `${(v / 1e4).toFixed(digits)} 万`;
  return v.toFixed(digits);
}

// lift_ratio is stored as a decimal ratio (0.0281 = 2.81%), unlike
// pct_change which is already a percent value.
function formatRatioPct(v: number | null | undefined): string {
  if (v === null || v === undefined) return NULL_PLACEHOLDER;
  return `${(v * 100).toFixed(2)}%`;
}

// Keep the raw observation visible. A zero without either leg or a balance
// cannot establish the absence of cross-border trading.
function needsCheck(r: HsgtFlow) {
  return r.net_amount === 0 && r.balance === 0 && r.buy_amount == null && r.sell_amount == null;
}

export default function MicrostructurePage() {
  const isAdmin = useAuthStore(s => s.user?.role === 'admin');
  const {params,update,choice,positive} = useMarketQuery();
  const tab = choice('tab',['lhb','hsgt','margin','releases'] as const,'lhb');
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const ticker = params.get('code') || undefined;
  const lhbPage = positive('page');
  const releasePage = lhbPage;
  const setLhbPage = (page:number) => update({page});
  const setReleasePage = setLhbPage;
  const marginExchange = choice('exchange',['SSE','SZSE',''] as const,'') || undefined;
  const debouncedTicker = useDebounce(ticker, 250);

  const overview = useMicrostructureSummary();
  const summary = readableData(overview);
  const allDates = params.get('scope') === 'history';
  const selected = sessionDate(params.get('date'));
  const day = selected ?? (!allDates && !debouncedTicker ? summary?.lhb?.trade_date ?? undefined : undefined);
  const north = summary?.hsgt?.rows?.find(row=>row.type==='北向');
  const unverified = north && needsCheck(north);
  const from = !allDates ? new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Shanghai'}).format(new Date()) : undefined;
  const filters = {page:lhbPage, page_size:20, ts_code:debouncedTicker};
  const order = choice('order', ['asc', 'desc'] as const, 'desc');
  const lhbParams = {...filters, start_date:day, end_date:day, sort_dir:order === 'asc' ? order : undefined};
  const marginParams = {...filters, exchange:marginExchange, start_date:selected, end_date:selected};
  const releaseParams = {...filters, start_date:selected ?? from, end_date:selected};

  const lhb = useMicrostructureLhb(lhbParams, tab === 'lhb' && (!!day || !!debouncedTicker || allDates || !overview.isPending));
  const lhbData = readableData(lhb);
  const hsgt = useMicrostructureHsgt({ days: 30 }, tab === 'hsgt');
  const hsgtData = readableData(hsgt);
  const uncheckedCount = hsgtData?.items?.filter(needsCheck).length ?? 0;
  const margin = useMicrostructureMargin(marginParams, tab === 'margin');
  const marginData = readableData(margin);
  const release = useMicrostructureReleases(releaseParams, tab === 'releases');
  const releaseData = readableData(release);
  const refreshMutation = useRefreshMicrostructure();

  const handleRefresh = async () => {
    try {
      const res = await refreshMutation.mutateAsync();
      if (res.warnings?.length) message.warning('刷新返回 ' + res.warnings.length + ' 项警告，请核对各表日期');
      else message.success('微结构数据刷新完成 · ' + res.records + ' 条');
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(`刷新失败: ${detail ?? '未知错误'}`);
    }
  };

  const windowLabel = (r: LhbRecord) =>
    r.disclosure_window === 'daily' ? '单日' : r.disclosure_window === 'multi' ? '多日累计' : '周期待核';

  const lhbColumns: ColumnsType<LhbRecord> = [
    { title: '日期', dataIndex: 'trade_date', key: 'trade_date', width: 110 },
    /* 桌面端与移动端一致：整行可点进标的详情（onRow），代码列用统一的
       InstrumentCodeTag，不再用 accent ThemeTag 假可点外观。 */
    { title: '代码', dataIndex: 'ts_code', key: 'ts_code', width: 110, render: (v: string) => <InstrumentCodeTag code={v} /> },
    { title: '名称', dataIndex: 'name', key: 'name', width: 100, ellipsis: true },
    { title: '涨跌幅', dataIndex: 'pct_change', key: 'pct_change', width: 90, className: 'tabular-nums', align:'right', render: (v: number | null) => <ReturnTagPct value={v} /> },
    { title: '披露净买额', dataIndex: 'lhb_net_amount', key: 'lhb_net_amount', width: 136, className: 'tabular-nums', align:'right',
      render: (v: number | null, row) => <>
        <span style={{ color: getReturnColor(v) }}>{formatMoney(v)}</span>
        <DisclosureEvidence row={row}/>
      </> },
    { title: '榜单买入', dataIndex: 'lhb_buy_amount', align: 'right', width: 110, render: (v:number|null) => formatMoney(v) },
    { title: '榜单卖出', dataIndex: 'lhb_sell_amount', align: 'right', width: 110, render: (v:number|null) => formatMoney(v) },
    { title: '原因', dataIndex: 'reason', key: 'reason', render: (v:string,r) => <span className="capital-reason">{windowLabel(r)} · {v || '—'}</span> },
  ];

  const hsgtColumns: ColumnsType<HsgtFlow> = [
    { title: '日期', dataIndex: 'trade_date', key: 'trade_date', width: 110 },
    { title: '类型', dataIndex: 'type', key: 'type', width: 90, render: (v: string) => <Tag>{v}</Tag> },
    { title: '净流入', dataIndex: 'net_amount', key: 'net_amount', width: 120, className: 'tabular-nums', align:'right', render: (v: number | null) => formatMoney(v) },
    { title: '核对状态', key:'quality', render: (_,r) => needsCheck(r) ? '买卖分项缺失 · 零值待核' : '按原始记录展示' },
    { title: '来源', dataIndex: 'source' },
    { title: '当日余额', dataIndex: 'balance', key: 'balance', width: 120, className: 'tabular-nums', align:'right', render: (v: number | null) => formatMoney(v) },
  ];

  const marginColumns: ColumnsType<MarginBalance> = [
    { title: '日期', dataIndex: 'trade_date', key: 'trade_date', width: 110 },
    { title: '代码', dataIndex: 'ts_code', key: 'ts_code', width: 110, render: (v: string) => <InstrumentCodeTag code={v} /> },
    { title: '名称', dataIndex: 'name', key: 'name', width: 100, ellipsis: true },
    { title: '交易所', dataIndex: 'exchange', key: 'exchange', width: 80, render: (v: string) => <Tag>{v}</Tag> },
    { title: '融资余额', dataIndex: 'financing_balance', key: 'financing_balance', width: 120, className: 'tabular-nums', align:'right', render: (v: number | null) => formatMoney(v) },
    { title: '融券余额', dataIndex: 'securities_balance', key: 'securities_balance', width: 120, className: 'tabular-nums', align:'right', render: (v: number | null) => formatMoney(v) },
  ];

  const releaseColumns: ColumnsType<RestrictedRelease> = [
    { title: '解禁日', dataIndex: 'restricted_date', key: 'restricted_date', width: 120 },
    { title: '代码', dataIndex: 'ts_code', key: 'ts_code', width: 110, render: (v: string) => <InstrumentCodeTag code={v} /> },
    { title: '名称', dataIndex: 'name', key: 'name', width: 100, ellipsis: true },
    { title: '类型', dataIndex: 'restricted_type', key: 'restricted_type', width: 90 },
    { title: '解禁数量', dataIndex: 'restricted_number', key: 'restricted_number', width: 120, className: 'tabular-nums', align:'right', render: (v: number | null) => v?.toLocaleString() ?? NULL_PLACEHOLDER },
    { title: '解禁市值', dataIndex: 'restricted_amount', key: 'restricted_amount', width: 120, className: 'tabular-nums', align:'right', render: (v: number | null) => formatMoney(v) },
    { title: '占比 %', dataIndex: 'lift_ratio', key: 'lift_ratio', width: 90, className: 'tabular-nums', align:'right', render: formatRatioPct },
  ];

  // A filtered empty result must not remove the active view or its filters.
  const hideMargin = !!summary?.margin && !summary.margin.trade_date && summary.margin.total_financing_balance == null;
  const marginPager = {current: lhbPage, pageSize:20, total:marginData?.total, onChange:setLhbPage, showSizeChanger:false, simple:isMobile};
  const activeQuery = {
    lhb: { label: '龙虎榜', query: lhb, total: lhbData?.total },
    hsgt: { label: '沪深港通', query: hsgt, total: hsgtData?.total },
    margin: { label: '融资融券', query: margin, total: marginData?.total },
    releases: { label: '限售解禁', query: release, total: releaseData?.total },
  }[tab];

  /* ============================================================
   * 移动端行式降级（2026-08-03 移动端审计）：4 个 tab 的宽表在 375px
   * 视口全部挤成横向滚动条，改为 .mobile-list-item 行式卡片；
   * 有 ts_code 的行整行可点进标的详情，沪深港通为大盘聚合数据，静态行。
   * ============================================================ */

  /** 整行可点进标的详情的通用 props */
  const mobileNavRowProps = (code: string, name?: string | null) => ({
    role: 'button' as const,
    tabIndex: 0,
    'aria-label': `查看 ${name ?? code} 详情`,
    className: 'mobile-list-item',
    onClick: () => navigate(`/instruments/${code}`, {state:{fromList:'/microstructure'}}),
    onKeyDown: (e: React.KeyboardEvent<HTMLElement>) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        navigate(`/instruments/${code}`, {state:{fromList:'/microstructure'}});
      }
    },
  });

  /** 右侧 label-over-value 堆叠指标 */
  const mobileMetric = (label: string, value: ReactNode) => (
    <span className="mobile-list-item__metric">
      <span className="mobile-list-item__metric-label">{label}</span>
      {value}
    </span>
  );

  const renderLhbMobileRow = (r: LhbRecord) => (
    <div key={r.id} {...mobileNavRowProps(r.ts_code, r.name)}>
      <div className="mobile-list-item__row">
        <div className="mobile-list-item__main">
          <InstrumentCodeTag code={r.ts_code} name={r.name ?? undefined} />
        </div>
        <div className="mobile-list-item__metrics">
          {mobileMetric(
            windowLabel(r) + '净买额',
            <span className="tabular-nums" style={{ color: getReturnColor(r.lhb_net_amount) }}>
              {formatMoney(r.lhb_net_amount)}
            </span>,
          )}
          <ReturnTagPct value={r.pct_change} />
        </div>
      </div>
      <div className="mobile-list-item__tags">
        <span className="mobile-list-item__meta tabular-nums">{r.trade_date}</span>
        <DisclosureEvidence row={r}/>
        {r.reason && <span className="mobile-list-item__meta">{r.reason}</span>}
      </div>
    </div>
  );

  const renderHsgtMobileRow = (r: HsgtFlow) => (
    <div key={r.id} className="mobile-list-item mobile-list-item--static">
      <div className="mobile-list-item__row">
        <div className="mobile-list-item__main ad-flex ad-items-center ad-gap-2">
          <span className="mobile-list-item__value tabular-nums">{r.trade_date}</span>
          <Tag>{r.type}</Tag>{needsCheck(r) && <span className="capital-caption">零值待核</span>}
        </div>
        <div className="mobile-list-item__metrics">
          {mobileMetric('净流入', <span className="tabular-nums">{formatMoney(r.net_amount)}</span>)}
          {mobileMetric('当日余额', <span className="tabular-nums">{formatMoney(r.balance)}</span>)}
        </div>
      </div>
    </div>
  );

  const renderMarginMobileRow = (r: MarginBalance) => (
    <div key={r.id} {...mobileNavRowProps(r.ts_code, r.name)}>
      <div className="mobile-list-item__row">
        <div className="mobile-list-item__main">
          <InstrumentCodeTag code={r.ts_code} name={r.name ?? undefined} />
        </div>
        <div className="mobile-list-item__metrics">
          {mobileMetric('融资余额', <span className="tabular-nums">{formatMoney(r.financing_balance)}</span>)}
          {mobileMetric('融券余额', <span className="tabular-nums">{formatMoney(r.securities_balance)}</span>)}
        </div>
      </div>
      <div className="mobile-list-item__tags">
        <span className="mobile-list-item__meta tabular-nums">{r.trade_date}</span>
        <Tag>{r.exchange}</Tag>
      </div>
    </div>
  );

  const renderReleaseMobileRow = (r: RestrictedRelease) => (
    <div key={r.id} {...mobileNavRowProps(r.ts_code, r.name)}>
      <div className="mobile-list-item__row">
        <div className="mobile-list-item__main">
          <InstrumentCodeTag code={r.ts_code} name={r.name ?? undefined} />
        </div>
        <div className="mobile-list-item__metrics">
          {mobileMetric('解禁市值', <span className="tabular-nums">{formatMoney(r.restricted_amount)}</span>)}
          {mobileMetric('占比', <span className="tabular-nums">{formatRatioPct(r.lift_ratio)}</span>)}
        </div>
      </div>
      <div className="mobile-list-item__tags">
        <span className="mobile-list-item__meta tabular-nums">解禁日 {r.restricted_date}</span>
        {r.restricted_type && <span className="mobile-list-item__meta">{r.restricted_type}</span>}
        <span className="mobile-list-item__meta tabular-nums">
          数量 {r.restricted_number?.toLocaleString() ?? NULL_PLACEHOLDER}
        </span>
      </div>
    </div>
  );

  return (
    <AdxShell>
      <PageShell maxWidth="wide" className="microstructure capital-table">
        <CapitalHeader title="市场微结构" actions={
          <Space>
            <LastUpdated prefix="概览刷新于" at={summary ? overview.dataUpdatedAt : undefined} />
            {isAdmin && <Button
              type="primary"
              icon={<ReloadOutlined />}
              loading={refreshMutation.isPending}
              onClick={handleRefresh}
            >
              全量刷新
            </Button>}
          </Space>
        }>
          最新披露概览 · 下方筛选只影响明细{hideMargin && ' · 融资融券暂无样本'}
        </CapitalHeader>

      <QueryStatusAlert label="微结构概览" query={overview} />

      <ResponsiveGrid cols={hideMargin ? 3 : 4} gap="md" className="ad-mb-5 microstructure__summary">
        {/* KPI 统一走共享 StatCard（原裸 antd Statistic 套 Panel） */}
        <StatCard
          loading={overview.isPending}
          title="最新龙虎榜条数"
          value={summary?.lhb?.count ?? NULL_PLACEHOLDER}
          icon={<FundOutlined />}
          suffix={summary?.lhb?.trade_date ?? undefined}
        />
        <StatCard
          loading={overview.isPending}
          title={<>北向净流入 · <span>亿元</span></>}
          value={
            <span style={{ color: getReturnColor(summary?.hsgt?.north_net) }}>
              {unverified ? '零值待核' : summary?.hsgt?.north_net == null ? NULL_PLACEHOLDER : (summary.hsgt.north_net / 1e8).toFixed(2)}
            </span>
          }
          suffix={summary?.hsgt?.north_net == null ? undefined : summary.hsgt.trade_date ?? undefined}
        />
        {!hideMargin && <StatCard
          loading={overview.isPending}
          title={summary?.margin?.exchanges?.join(',') === 'SSE' ? '上交所样本融资余额' : '样本融资余额'}
          value={formatMoney(summary?.margin?.total_financing_balance)}
          suffix={[summary?.margin?.trade_date, summary?.margin?.samples ? `${summary.margin.samples} 条` : null].filter(Boolean).join(' · ')}
        />}
        <StatCard
          loading={overview.isPending}
          title="30 日内解禁"
          value={summary?.release?.upcoming_30d_count ?? NULL_PLACEHOLDER}
          suffix={summary?.release?.upcoming_30d_count == null ? undefined : '次'}
        />
      </ResponsiveGrid>

      <Panel padding={isMobile ? 'none' : 'md'}>
        {activeQuery && <QueryStatusAlert {...activeQuery} />}
        <Tabs
          renderTabBar={(props, TabBar) => <>
            <TabBar {...props}/>
            <div className="micro-lens">
              {tab !== 'hsgt' && <Input aria-label="证券代码" placeholder="代码，如 000001.SZ" value={ticker ?? ''}
                onChange={e=>update({code:e.target.value.toUpperCase().trim(),page:null})}
                prefix={<SearchOutlined/>} allowClear/>}
              {tab !== 'hsgt' && <DatePicker placeholder={tab==='releases'?'指定解禁日':'指定交易日'} allowClear
                value={selected ? dayjs(selected) : null}
                onChange={v=>update({date:v?.format('YYYY-MM-DD'),page:null,scope:null})}/>}
              {tab==='margin' && <Select aria-label="交易所" placeholder="交易所" value={marginExchange}
                onChange={v=>update({exchange:v,page:null})} allowClear
                options={[{value:'SSE',label:'上交所'},{value:'SZSE',label:'深交所'}]}/>}
              {!selected && ((tab==='lhb' && !ticker && summary?.lhb?.trade_date) || tab==='releases') &&
                <Segmented options={[{label:tab==='lhb'?'最新交易日':'今日起',value:'latest'},{label:'全部记录',value:'history'}]}
                value={allDates?'history':'latest'} onChange={v=>update({scope:v,page:null})}/>}
              {tab === 'lhb' && <Segmented aria-label="披露净买额排序" value={order}
                options={[{label:'净买优先',value:'desc'},{label:'净卖优先',value:'asc'}]}
                onChange={v=>update({order:v === 'asc' ? v : null,page:null})}/>}
              {tab !== 'hsgt' && (ticker || selected || allDates || marginExchange || lhbPage>1 || order==='asc') &&
                <Button type="link" onClick={()=>update({code:null,date:null,page:null,exchange:null,scope:null,order:null})}>重置</Button>}
              <CapitalLink to={capitalPath('fund-flow',tab==='lhb'?day:tab==='margin'?selected:undefined,'signals')}>资金信号</CapitalLink>
            </div>
            <div className="capital-meta micro-basis" role="status">
              <b>{activeQuery.total ?? '—'} 条</b>
              {{
                lhb:(day || '全部历史')+' · 披露净买额'+(order==='asc'?'升序':'降序')+' · 占比以披露期市场成交额为分母，同股跨期不可相加',
                hsgt:'近 30 天市场汇总，不受个股及日期筛选影响'+(uncheckedCount ? ' · '+uncheckedCount+' 条缺买卖分项，原始零值待核' : ''),
                margin:(selected || '全部历史')+' · 当前采集上交所样本，融资余额为存量，缺值不计为零',
                releases:(selected || from && '今日起' || '全部历史')+' · 计划解禁数量不代表实际减持量',
              }[tab]}
            </div>
          </>}
          tabBarGutter={isMobile ? 12 : 26}
          activeKey={tab}
          onChange={next => update({tab:next,page:null,scope:null,exchange:null,order:null,
            date: next==='releases' || tab==='releases' ? null : selected})}
          items={[
            {
              key: 'lhb',
              label: (
                <span className="microstructure__tab-label">
                  龙虎榜

                </span>
              ),
              children: lhb.isLoading ? (
                <LoadingBlock size="md" />
              ) : !lhbData?.items ? (
                lhb.isError ? null : <span>明细数据未知</span>
              ) : lhbData.items.length === 0 ? (
                <EmptyState title="暂无龙虎榜数据" />
              ) : isMobile ? (
                /* 移动端：行式列表，整行可点进详情；分页走服务端 */
                <List
                  className="ad-list-compact mobile-list"
                  dataSource={lhbData.items}
                  renderItem={renderLhbMobileRow}
                  pagination={{
                    current: lhbPage,
                    pageSize: 20,
                    total: lhbData.total,
                    onChange: setLhbPage,
                    showSizeChanger: false,
                    className: 'mobile-list-pagination',
                  }}
                />
              ) : (
                <div className="ad-table-scroll ad-table-sticky ad-scroll-hint">
                  <Table
                    rowKey="id"
                    dataSource={lhbData.items}
                    columns={lhbColumns}
                    size="small"
                    scroll={{ x: 'max-content' }}
                    onRow={(r) => clickableRow(() => navigate(`/instruments/${r.ts_code}`, {state:{fromList:'/microstructure'}}))}
                    pagination={{
                      current: lhbPage,
                      pageSize: 20,
                      total: lhbData.total,
                      onChange: setLhbPage, showSizeChanger:false,
                    }}
                  />
                </div>
              ),
            },
            {
              key: 'hsgt',
              label: (
                <span className="microstructure__tab-label">
                  沪深港通

                </span>
              ),
              children: hsgt.isLoading ? (
                <LoadingBlock size="md" />
              ) : !hsgtData?.items ? (
                hsgt.isError ? null : <span>明细数据未知</span>
              ) : hsgtData.items.length === 0 ? (
                <EmptyState title="暂无沪深港通数据" />
              ) : isMobile ? (
                /* 移动端：行式列表（大盘聚合数据，无标的详情，静态行） */
                <List
                  className="ad-list-compact mobile-list"
                  dataSource={hsgtData.items}
                  renderItem={renderHsgtMobileRow}
                />
              ) : (
                <div className="ad-table-scroll ad-table-sticky ad-scroll-hint">
                  <Table
                    rowKey="id"
                    dataSource={hsgtData.items}
                    columns={hsgtColumns}
                    size="small"
                    scroll={{ x: 'max-content' }}
                    pagination={false}
                  />
                </div>
              ),
            },
            {
              key: 'margin',
              label: (
                <span className="microstructure__tab-label">
                  融资融券

                </span>
              ),
              children: margin.isLoading ? (
                <LoadingBlock size="md" />
              ) : !marginData?.items ? (
                margin.isError ? null : <span>明细数据未知</span>
              ) : marginData.items.length === 0 ? (
                <EmptyState title={debouncedTicker || marginExchange ? '当前筛选无融资融券记录' : '暂无融资融券数据'} description="缺失记录不代表融资余额为零。可切换至龙虎榜或限售解禁。" />
              ) : isMobile ? (
                /* 移动端：行式列表，整行可点进详情 */
                <List
                  className="ad-list-compact mobile-list"
                  dataSource={marginData.items}
                  pagination={marginPager}
                  renderItem={renderMarginMobileRow}
                />
              ) : (
                <div className="ad-table-scroll ad-table-sticky ad-scroll-hint">
                  <Table
                    rowKey="id"
                    dataSource={marginData.items}
                    columns={marginColumns}
                    size="small"
                    scroll={{ x: 'max-content' }}
                    onRow={(r) => clickableRow(() => navigate(`/instruments/${r.ts_code}`, {state:{fromList:'/microstructure'}}))}
                    pagination={marginPager}
                  />
                </div>
              ),
            },
            {
              key: 'releases',
              label: (
                <span className="microstructure__tab-label">
                  限售解禁

                </span>
              ),
              children: release.isLoading ? (
                <LoadingBlock size="md" />
              ) : !releaseData?.items ? (
                release.isError ? null : <span>明细数据未知</span>
              ) : releaseData.items.length === 0 ? (
                <EmptyState title="暂无限售解禁数据" />
              ) : isMobile ? (
                /* 移动端：行式列表，整行可点进详情；分页走服务端 */
                <List
                  className="ad-list-compact mobile-list"
                  dataSource={releaseData.items}
                  renderItem={renderReleaseMobileRow}
                  pagination={{
                    current: releasePage,
                    pageSize: 20,
                    total: releaseData.total,
                    onChange: setReleasePage,
                    showSizeChanger: false,
                    className: 'mobile-list-pagination',
                  }}
                />
              ) : (
                <div className="ad-table-scroll ad-table-sticky ad-scroll-hint">
                  <Table
                    rowKey="id"
                    dataSource={releaseData.items}
                    columns={releaseColumns}
                    size="small"
                    scroll={{ x: 'max-content' }}
                    onRow={(r) => clickableRow(() => navigate(`/instruments/${r.ts_code}`, {state:{fromList:'/microstructure'}}))}
                    pagination={{
                      current: releasePage,
                      pageSize: 20,
                      total: releaseData.total,
                      onChange: setReleasePage, showSizeChanger:false,
                    }}
                  />
                </div>
              ),
            },
          ]}
        />
      </Panel>
      </PageShell>
    </AdxShell>
  );
}
