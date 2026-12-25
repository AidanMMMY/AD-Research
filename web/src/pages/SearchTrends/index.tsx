import { useChartPalette } from '@/hooks/useChartPalette';
import { useMemo, type ReactNode } from 'react';
import './styles.css';
import {
  Segmented, Table, List, Input, Select, Button, Space, message, Tabs,
} from 'antd';
import { ReloadOutlined, SearchOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import ReactECharts from 'echarts-for-react/lib/core';
import echarts from '@/utils/echarts';
import type { EChartsOption } from 'echarts';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import FilterToolbar from '@/components/FilterToolbar';
import Panel from '@/components/Panel';
import ResponsiveGrid from '@/components/ResponsiveGrid';
import EmptyState from '@/components/EmptyState';
import MarketSummary from '@/components/MarketSummary';
import ErrorState from '@/components/ErrorState';
import { useAuthStore } from '@/stores/auth';
import { useMarketQuery } from '@/hooks/useMarketQuery';
import { observedRanks, rankingName, usableHeat } from '@/utils/market';
import LastUpdated from '@/components/LastUpdated';
import ThemeTag from '@/components/ThemeTag';
import LoadingBlock from '@/components/LoadingBlock';
import { useDebounce } from '@/hooks/useDebounce';
import { useIsMobile } from '@/hooks/useBreakpoint';
import {
  useSearchTrendList,
  useSearchTrendDashboard,
  useSearchTrendCompare,
  useRefreshSearchTrends,
} from '@/api/searchTrends';
import type { SearchTrend } from '@/api/searchTrends';

/**
 * Apple-style motion layer (scoped to this page):
 * - Response: feedback lands on pointer-down (:active, 0ms), release springs back.
 * - Springs: critically-damped-ish cubic-bezier; transform-only for frame smoothness.
 * - Typography: size-specific tracking (large tight, small loose).
 * - Reduced motion: cross-fade only, transforms disabled.
 */
const ADX_STYLE = `
.adx-search-trends {
  /* Critically-damped monotonic curve: y2 ≤ 1, no overshoot. */
  --adx-spring: cubic-bezier(0.32, 0.72, 0, 1);
  --adx-ease-out: cubic-bezier(0.22, 0.9, 0.3, 1);
}
.adx-search-trends .ant-btn {
  touch-action: manipulation;
  transition: transform 240ms var(--adx-spring), background-color 140ms var(--adx-ease-out);
}
.adx-search-trends .ant-btn:active {
  transform: scale(0.97);
  transition-duration: 0ms;
}
.adx-search-trends .ant-tabs-tab {
  touch-action: manipulation;
  transition: color 140ms var(--adx-ease-out);
}
.adx-search-trends .ant-select-selector {
  transition: border-color 140ms var(--adx-ease-out), box-shadow 140ms var(--adx-ease-out);
}
.adx-search-trends .ant-table-tbody > tr {
  transition: background-color 140ms var(--adx-ease-out);
}
.adx-search-trends h1,
.adx-search-trends h2,
.adx-search-trends .ant-typography h1,
.adx-search-trends .ant-typography h2 {
  letter-spacing: -0.02em;
  line-height: 1.18;
}
.adx-search-trends .ad-text-xs,
.adx-search-trends .ad-text-small {
  letter-spacing: 0.01em;
}
@media (prefers-reduced-motion: reduce) {
  .adx-search-trends *,
  .adx-search-trends *::before,
  .adx-search-trends *::after {
    animation-duration: 0.001ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.001ms !important;
    scroll-behavior: auto !important;
  }
  .adx-search-trends .ant-btn:active {
    transform: none;
  }
}
`;

function AdxShell({ children }: { children: ReactNode }) {
  return (
    <div className="adx-search-trends">
      <style>{ADX_STYLE}</style>
      {children}
    </div>
  );
}

const SOURCES = [
  { value: 'baidu', label: '关注榜' },
  { value: 'google', label: '分享交易榜' },
];

const CATEGORIES = [
  { value: 'indices', label: '指数' },
  { value: 'stocks', label: '个股' },
  { value: 'macro', label: '宏观' },
];

function rankLabel(row: SearchTrend): string {
  return usableHeat(row) ? `第 ${10000 - row.value} 名` : '待核';
}

export default function SearchTrendsPage() {
  const { params, update, choice, positive } = useMarketQuery();
  const tab = choice('tab', ['dashboard','list','compare'], 'dashboard');
  const source = SOURCES.find(s => s.value === params.get('source'))?.value;
  const category = CATEGORIES.find(s => s.value === params.get('category'))?.value;
  const searchText = params.get('q') ?? '';
  const page = positive('page');
  const setPage = (page: number) => update({page});
  const compareKeyword = params.get('keyword') || null;
  const days = choice('days', ['30','90','180'] as const, '30');
  const compare = (keyword: string) => update({ tab: 'compare', keyword }, true);
  const isAdmin = useAuthStore(s => s.user?.role === 'admin');
  const isMobile = useIsMobile();

  // Debounce the text inputs that flow into React Query keys. Each input
  // fires a fresh request on every keystroke otherwise — coalescing into
  // 250 ms keeps the network/UI in sync without feeling laggy.
  const debouncedSearchText = useDebounce(searchText, 250);
  const debouncedCompareKeyword = useDebounce(compareKeyword, 250);

  const listParams = useMemo(
    () => ({
      page,
      page_size: 20,
      source,
      category,
      keyword: debouncedSearchText || undefined,
    }),
    [page, source, category, debouncedSearchText],
  );

  const { data: dashboard, dataUpdatedAt, isLoading: dashLoading, isError: dashError, refetch: retryDash } = useSearchTrendDashboard();
  const { data: listData, isLoading: listLoading, isError: listError, refetch: retryList } = useSearchTrendList(listParams, tab === 'list');
  const { data: compareData, isLoading: compareLoading, isError: compareError, refetch: retryCompare } =
    useSearchTrendCompare(tab === 'compare' ? debouncedCompareKeyword : null, Number(days));
  const sample = [...dashboard?.baidu?.top_keywords ?? [], ...dashboard?.google?.top_keywords ?? []];
  const usable = sample.filter(usableHeat);
  const refreshMutation = useRefreshSearchTrends();

  const handleRefresh = async () => {
    try {
      const res = await refreshMutation.mutateAsync();
      if (res.status === 'partial' || res.warnings?.length) message.warning(`仅部分榜单更新，写入 ${res.records} 条`);
      else message.success(`关注热度已更新 ${res.records} 条`);
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(`刷新失败: ${detail ?? '未知错误'}`);
    }
  };

  const listColumns: ColumnsType<SearchTrend> = [
    { title: '日期', dataIndex: 'trade_date', key: 'trade_date', width: 110 },
    { title: '雪球榜单', dataIndex: 'source', key: 'source', width: 115, render: rankingName },
    { title: '关键词', dataIndex: 'keyword', key: 'keyword', render: (v: string) => <button type="button" className="market-name" onClick={() => compare(v)}>{v}</button> },
    { title: '分类', dataIndex: 'category', key: 'category', width: 80, render: (v: string | null) => v ? <ThemeTag variant="neutral">{v}</ThemeTag> : '-' },
    { title: '存储值', dataIndex:'value', key:'value', align:'right' },
    { title: '榜单位置', key:'rank', align:'right', render: (_,row) => rankLabel(row) },
    { title: '记录类型', key:'kind', render:(_,row) => usableHeat(row) ? '榜单快照' : '历史零值或缺口' },
  ];

  const compareColumns: ColumnsType<SearchTrend> = isMobile ? [
    {title:'日期', dataIndex:'trade_date', width:106},
    {title:'雪球榜单', key:'source', render:(_,row) => rankingName(row.source)},
    {title:'名次', key:'value', align:'right', render:(_,row) =>
      <span className="tabular-nums">{rankLabel(row)}<br/><small>原值 {row.value}</small></span>},
  ] : listColumns.filter(c => c.key !== 'keyword' && c.key !== 'category');

  const renderTrendMobileRow = (r: SearchTrend) => (
    <div key={r.id} className="mobile-list-item mobile-list-item--static">
      <div className="mobile-list-item__row">
        <div className="mobile-list-item__main ad-flex ad-items-center ad-gap-2">
          <button type="button" onClick={() => compare(r.keyword)} className="market-name search-trends__keyword-ellipsis">
            {r.keyword}
          </button>
          <ThemeTag variant={r.source === 'baidu' ? 'accent' : 'success'}>{rankingName(r.source)}</ThemeTag>
        </div>
        <div className="mobile-list-item__metrics">
          <span className="mobile-list-item__metric">
            <span className="mobile-list-item__metric-label">名次</span>
            <span className="tabular-nums">{rankLabel(r)}</span>
          </span>
        </div>
      </div>
      <div className="mobile-list-item__tags">
        <span className="mobile-list-item__meta tabular-nums">{r.trade_date}</span>
        <span className="mobile-list-item__meta">原值 {r.value}</span>
        {r.category && <ThemeTag variant="neutral">{r.category}</ThemeTag>}
        <ThemeTag variant="neutral">{usableHeat(r) ? '榜单快照' : '历史缺口'}</ThemeTag>
      </div>
    </div>
  );

  /* Dual-source trend chart: one line per source (baidu / google) across the
     compare window. The table below stays as the secondary detail view. */
  const palette = useChartPalette();
  const compareChartOption: EChartsOption | null = useMemo(() => {
    if (!compareData || compareData.series.length === 0) return null;
    const { dates, lines } = observedRanks(compareData.series);
    if (lines.length === 0) return null;
    return {
      color: palette.series,
      textStyle: palette.textStyle,
      tooltip: { ...palette.tooltip, trigger: 'axis' },
      legend: { type: 'scroll', data: lines.map(l => l.name), textStyle: palette.textStyle },
      grid: { left: 60, right: 20, top: 40, bottom: 50 },
      xAxis: {
        type: 'category',
        data: dates,
        axisLabel: { rotate: 45, fontSize: 11, color: palette.label },
      },
      yAxis: {
        type: 'value',
        min: 1, inverse:true, minInterval:1,
        axisLabel: { fontSize: 11, color: palette.label },
        nameTextStyle: palette.textStyle,
        splitLine: palette.splitLine,
      },
      series: lines.map(line => ({ ...line, type: 'line', smooth: false, connectNulls: false, symbolSize: 5 })),
    };
  }, [compareData, palette]);

  return (
    <AdxShell>
      <PageShell maxWidth="wide">
        <PageHeader
          title="关注热度"
        description="雪球 A 股关注榜与分享交易榜快照，按股票简称匹配。仅反映榜单位置，不能推算搜索量或成交额。"
        extra={
          <Space>
            <LastUpdated at={dataUpdatedAt} />
            {isAdmin && <Button
              type="primary"
              icon={<ReloadOutlined />}
              loading={refreshMutation.isPending}
              onClick={handleRefresh}
            >
              全量刷新
            </Button>}
          </Space>
        }
      />

      {dashboard && tab === 'dashboard' && <MarketSummary items={[
        { label:'关注榜最近非零', value:dashboard.baidu?.unavailable ? '读取失败' : dashboard.baidu?.last_positive_date ?? '暂无', hint:'最近记录 ' + (dashboard.baidu?.trade_date || '—') },
        { label:'分享交易榜最近非零', value:dashboard.google?.unavailable ? '读取失败' : dashboard.google?.last_positive_date ?? '暂无', hint:'最近记录 ' + (dashboard.google?.trade_date || '—') },
        { label:'展示中有名次', value:`${usable.length} / ${sample.length}` },
      ]} note={sample.length && !usable.length
        ? '本批仅有历史占位值。未匹配与采集失败都可能留下 0，无法判断实际热度。可点词核对历史。'
        : '名次按原始榜单位置显示。数据仅供参考，非精确值。历史零值保留，不计入走势。'} />}
      <Panel padding="sm">
        <Tabs
          activeKey={tab}
          onChange={tab => update({ tab })}
          items={[
            {
              key: 'dashboard',
              label: '关键词观察',
              children: dashError ? <ErrorState onRetry={() => void retryDash()} /> : dashLoading ? (
                <LoadingBlock size="md" />
              ) : (
                <ResponsiveGrid cols={2} gap="md">
                  <Panel title="雪球 · 关注榜" padding="sm">
                    {dashboard?.baidu?.unavailable
                      ? <ErrorState title="榜单读取失败" onRetry={() => void retryDash()} />
                      : <TopKeywordList onSelect={compare} items={dashboard?.baidu?.top_keywords ?? []} />}
                  </Panel>
                  <Panel title="雪球 · 分享交易榜" padding="sm">
                    {dashboard?.google?.unavailable
                      ? <ErrorState title="榜单读取失败" onRetry={() => void retryDash()} />
                      : <TopKeywordList onSelect={compare} items={dashboard?.google?.top_keywords ?? []} />}
                  </Panel>
                </ResponsiveGrid>
              ),
            },
            {
              key: 'list',
              label: '历史明细',
              children: (
                <Space direction="vertical" className="ad-stack-full" size="middle">
                  <FilterToolbar total={listData?.total}>
                    <Select
                      placeholder="来源"
                      value={source}
                      onChange={source => update({ source, page:null })}
                      allowClear
                      options={SOURCES}
                    />
                    <Select
                      placeholder="分类"
                      value={category}
                      onChange={category => update({ category, page:null })}
                      allowClear
                      options={CATEGORIES}
                    />
                    <Input
                      placeholder="搜索关键词"
                      value={searchText}
                      onChange={(e) => update({ q:e.target.value, page:null })}
                      prefix={<SearchOutlined />}
                      allowClear
                    />
                  </FilterToolbar>
                  {listError ? <ErrorState onRetry={() => void retryList()} /> : listLoading ? (
                    <LoadingBlock size="md" />
                  ) : !listData || listData.items.length === 0 ? (
                    <EmptyState title="暂无榜单记录" />
                  ) : isMobile ? (
                    /* 移动端：行式列表（静态行，分页走服务端） */
                    <List
                      className="ad-list-compact mobile-list"
                      dataSource={listData.items}
                      renderItem={renderTrendMobileRow}
                      pagination={{
                        current: page,
                        pageSize: 20,
                        total: listData.total,
                        onChange: setPage,
                        showSizeChanger: false,
                        className: 'mobile-list-pagination',
                      }}
                    />
                  ) : (
                    <div className="ad-table-scroll ad-table-sticky">
                      <Table
                        rowKey="id"
                        dataSource={listData.items}
                        columns={listColumns}
                        size="small"
                        scroll={{ x: 'max-content' }}
                        pagination={{
                          current: page,
                          pageSize: 20,
                          total: listData.total,
                          showSizeChanger:false, onChange: setPage,
                        }}
                      />
                    </div>
                  )}
                </Space>
              ),
            },
            {
              key: 'compare',
              label: '关键词对比',
              children: (
                <Space direction="vertical" className="ad-stack-full" size="middle">
                  <FilterToolbar>
                    <Input
                      placeholder="输入股票简称（如 宁德时代）"
                      value={compareKeyword ?? ''}
                      onChange={(e) => update({ keyword:e.target.value })}
                      prefix={<SearchOutlined />}
                      allowClear
                    />
                  </FilterToolbar>
                  <Segmented aria-label="对比区间" value={days} options={['30','90','180'].map(value => ({value, label:value+' 天'}))}
                    onChange={next => update({days: next})} />
                  {!compareKeyword ? (
                    <EmptyState title="请输入关键词以查看对比" />
                  ) : compareError ? <ErrorState onRetry={() => void retryCompare()} /> : compareLoading || compareKeyword !== debouncedCompareKeyword ? (
                    <LoadingBlock size="md" />
                  ) : !compareData || compareData.series.length === 0 ? (
                    <EmptyState title="暂无该关键词数据" />
                  ) : (
                    <>
                      <p className="market-note">
                        {compareData.keyword} · 近 {days} 天返回 {compareData.series.length} 条，
                        有名次 {compareData.series.filter(usableHeat).length} 条。
                        {compareChartOption
                          ? '越靠上名次越高。缺日断开，历史排名由 10000 减去原值还原。'
                          : '没有可核对的名次。原值 0 可能来自未匹配或采集失败，可拉长区间核对。'}
                      </p>
                      {compareChartOption && (
                        <div className="ad-chart-container">
                          <ReactECharts echarts={echarts} option={compareChartOption} notMerge />
                        </div>
                      )}
                      <div className="ad-table-scroll ad-table-sticky">
                        <Table
                          rowKey="id"
                          key={compareData.keyword+days}
                          dataSource={[...compareData.series].sort((a,b) => b.trade_date.localeCompare(a.trade_date))}
                          columns={compareColumns}
                          size="small"
                          scroll={isMobile ? undefined : { x: 'max-content' }}
                          pagination={{pageSize:20, showSizeChanger:false, hideOnSinglePage:true, simple:isMobile}}
                        />
                      </div>
                    </>
                  )}
                </Space>
              ),
            },
          ]}
        />
      </Panel>
      </PageShell>
    </AdxShell>
  );
}

function TopKeywordList({ items, onSelect }: { items: SearchTrend[]; onSelect: (keyword: string) => void }) {
  if (!items.length) return <EmptyState title="暂无样本" />;
  return <div>{items.map(item => (
    <div key={item.id} className="search-trends__keyword-row">
      <button type="button" className="market-name" onClick={() => onSelect(item.keyword)}>
        {item.keyword}
        <small>{CATEGORIES.find(c => c.value === item.category)?.label ?? item.category ?? '未分类'}</small>
      </button>
      <Space className="tabular-nums ad-whitespace-nowrap">
        <span>{rankLabel(item)}</span>
        <small className="market-note">原值 {item.value}</small>
      </Space>
    </div>
  ))}</div>;
}
