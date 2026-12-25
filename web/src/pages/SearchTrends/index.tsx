import { useChartPalette } from '@/hooks/useChartPalette';
import { useMemo, type ReactNode } from 'react';
import './styles.css';
import {
  Table, List, Input, Select, Button, Space, message, Tabs,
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
import { relativeHeat, usableHeat } from '@/utils/market';
import LastUpdated from '@/components/LastUpdated';
import ThemeTag from '@/components/ThemeTag';
import LoadingBlock from '@/components/LoadingBlock';
import { useDebounce } from '@/hooks/useDebounce';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { NULL_PLACEHOLDER } from '@/utils/format';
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
  { value: 'baidu', label: '百度' },
  { value: 'google', label: 'Google' },
];

const CATEGORIES = [
  { value: 'indices', label: '指数' },
  { value: 'stocks', label: '个股' },
  { value: 'macro', label: '宏观' },
];

/**
 * Baidu caps its index at 9999 — values ≥ 9999 are sentinel placeholders
 * for saturated rankings, not real heat, so render them as the null dash.
 */
function fmtTrendValue(v: number, source: string): string {
  return !Number.isFinite(v) || (source === 'baidu' && v >= 9999) ? NULL_PLACEHOLDER : v.toLocaleString();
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
    useSearchTrendCompare(tab === 'compare' ? debouncedCompareKeyword : null, 30);
  const sample = [...dashboard?.baidu?.top_keywords ?? [], ...dashboard?.google?.top_keywords ?? []];
  const usable = sample.filter(usableHeat);
  const refreshMutation = useRefreshSearchTrends();

  const handleRefresh = async () => {
    try {
      const res = await refreshMutation.mutateAsync();
      message.success(`搜索热度刷新完成: ${res.records} 条`);
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(`刷新失败: ${detail ?? '未知错误'}`);
    }
  };

  const listColumns: ColumnsType<SearchTrend> = [
    { title: '日期', dataIndex: 'trade_date', key: 'trade_date', width: 110 },
    { title: '来源', dataIndex: 'source', key: 'source', width: 80, render: (v: string) => <ThemeTag variant={v === 'baidu' ? 'accent' : 'success'}>{v}</ThemeTag> },
    { title: '区域', dataIndex: 'region', key: 'region', width: 80 },
    { title: '关键词', dataIndex: 'keyword', key: 'keyword', render: (v: string) => <button type="button" className="market-name" onClick={() => compare(v)}>{v}</button> },
    { title: '分类', dataIndex: 'category', key: 'category', width: 80, render: (v: string | null) => v ? <ThemeTag variant="neutral">{v}</ThemeTag> : '-' },
    { title: '指数值', dataIndex: 'value', key: 'value', align: 'right', render: (v: number, row) => fmtTrendValue(v, row.source) },
    { title: '是否完整', dataIndex: 'is_partial', key: 'is_partial', width: 100, render: (v: boolean) => v ? <ThemeTag variant="warning">部分</ThemeTag> : <ThemeTag variant="success">完整</ThemeTag> },
  ];

  const compareColumns: ColumnsType<SearchTrend> = isMobile ? [
    {title:'日期', dataIndex:'trade_date', width:108},
    {title:'来源与地区', key:'region', render:(_,row) =>
      <span>{row.source}<br/><small>{row.region}</small></span>},
    {title:'原值', key:'value', align:'right', render:(_,row) =>
      <span className="tabular-nums">{fmtTrendValue(row.value,row.source)}<br/><small>{row.is_partial ? '部分' : '完整'}</small></span>},
  ] : listColumns.filter(c => c.key !== 'keyword' && c.key !== 'category');
  const renderTrendMobileRow = (r: SearchTrend) => (
    <div key={r.id} className="mobile-list-item mobile-list-item--static">
      <div className="mobile-list-item__row">
        <div className="mobile-list-item__main ad-flex ad-items-center ad-gap-2">
          <button type="button" onClick={() => compare(r.keyword)} className="market-name search-trends__keyword-ellipsis">
            {r.keyword}
          </button>
          <ThemeTag variant={r.source === 'baidu' ? 'accent' : 'success'}>{r.source}</ThemeTag>
        </div>
        <div className="mobile-list-item__metrics">
          <span className="mobile-list-item__metric">
            <span className="mobile-list-item__metric-label">指数值</span>
            <span className="tabular-nums">{fmtTrendValue(r.value, r.source)}</span>
          </span>
        </div>
      </div>
      <div className="mobile-list-item__tags">
        <span className="mobile-list-item__meta tabular-nums">{r.trade_date}</span>
        <span className="mobile-list-item__meta">{r.region}</span>
        {r.category && <ThemeTag variant="neutral">{r.category}</ThemeTag>}
        {r.is_partial ? (
          <ThemeTag variant="warning">部分</ThemeTag>
        ) : (
          <ThemeTag variant="success">完整</ThemeTag>
        )}
      </div>
    </div>
  );

  /* Dual-source trend chart: one line per source (baidu / google) across the
     compare window. The table below stays as the secondary detail view. */
  const palette = useChartPalette();
  const compareChartOption: EChartsOption | null = useMemo(() => {
    if (!compareData || compareData.series.length === 0) return null;
    const { dates, lines } = relativeHeat(compareData.series);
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
        min: 0, max: 100,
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
          title="搜索热度"
        description="百度排名映射与 Google 相对热度采用不同量纲。选词查看同一来源和地区的变化。"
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
        { label:'百度样本', value:dashboard.baidu?.count, hint:dashboard.baidu?.trade_date },
        { label:'Google 样本', value:dashboard.google?.count, hint:dashboard.google?.trade_date },
        { label:'展示中完整有效', value:`${usable.length} / ${sample.length}` },
        { label:'其中非零', value:usable.filter(r => r.value > 0).length },
      ]} note={sample.length && !usable.some(r => r.value > 0)
        ? '当前展示的样本没有完整的正值，无法判断热度排名。部分数据中的 0 也可能代表采集缺口。'
        : '仅展示来源返回的样本。部分数据保留原值，排除在相对走势之外。'} />}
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
                  <Panel title="百度热搜" padding="sm">
                    <TopKeywordList onSelect={compare} items={dashboard?.baidu?.top_keywords ?? []} />
                  </Panel>
                  <Panel title="Google Trends" padding="sm">
                    <TopKeywordList onSelect={compare} items={dashboard?.google?.top_keywords ?? []} />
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
                    <EmptyState title="暂无搜索热度数据" />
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
                      placeholder="输入关键词 (如 上证指数)"
                      value={compareKeyword ?? ''}
                      onChange={(e) => update({ keyword:e.target.value })}
                      prefix={<SearchOutlined />}
                      allowClear
                    />
                  </FilterToolbar>
                  {!compareKeyword ? (
                    <EmptyState title="请输入关键词以查看对比" />
                  ) : compareError ? <ErrorState onRetry={() => void retryCompare()} /> : compareLoading || compareKeyword !== debouncedCompareKeyword ? (
                    <LoadingBlock size="md" />
                  ) : !compareData || compareData.series.length === 0 ? (
                    <EmptyState title="暂无该关键词数据" />
                  ) : (
                    <>
                      <p className="market-note">
                        {compareData.keyword} · 近 30 天返回 {compareData.series.length} 条，
                        完整有效 {compareData.series.filter(usableHeat).length} 条。
                        {compareChartOption
                          ? '各来源及地区以窗口内自身峰值为 100。缺失和部分数据留空，无有效正值的序列仅见原始明细。'
                          : '缺少完整的正值，无法绘制相对走势。以下为来源原始明细。'}
                      </p>
                      {compareChartOption && (
                        <div className="ad-chart-container">
                          <ReactECharts echarts={echarts} option={compareChartOption} notMerge />
                        </div>
                      )}
                      <div className="ad-table-scroll ad-table-sticky">
                        <Table
                          rowKey="id"
                          dataSource={[...compareData.series].sort((a,b) => b.trade_date.localeCompare(a.trade_date))}
                          columns={compareColumns}
                          size="small"
                          scroll={isMobile ? undefined : { x: 'max-content' }}
                          pagination={false}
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
        <small>{item.region} · {CATEGORIES.find(c => c.value === item.category)?.label ?? item.category ?? '未分类'}</small>
      </button>
      <Space className="tabular-nums">
        <span>{fmtTrendValue(item.value, item.source)}</span>
        <ThemeTag variant={item.is_partial ? 'neutral' : 'success'}>{item.is_partial ? '部分' : '完整'}</ThemeTag>
      </Space>
    </div>
  ))}</div>;
}
