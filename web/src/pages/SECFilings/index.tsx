import { ResearchLinks, Retry, safeSymbol } from '@/components/workflow/ResearchTools';
import { useMemo, useState } from 'react';
import {
  Table, Input, Select, Button, Space, Tag, Row, Col, message, Spin, Pagination,
} from 'antd';
import { ReloadOutlined, SearchOutlined, FileTextOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { useNavigate, useSearchParams } from 'react-router-dom';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import LoadingBlock from '@/components/LoadingBlock';
import Panel from '@/components/Panel';
import FilterToolbar from '@/components/FilterToolbar';
import EmptyState from '@/components/EmptyState';
import ResponsiveGrid from '@/components/ResponsiveGrid';
import StatCard from '@/components/StatCard';
import LastUpdated from '@/components/LastUpdated';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import {
  useSecFilingList,
  useSecFilingCoverage,
  useRefreshSecFilings,
  useSyncSecTicker,
} from '@/api/secFilings';
import type { SecFiling } from '@/api/secFilings';
import { useDebounce } from '@/hooks/useDebounce';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { clickableRow, clickableProps } from '@/utils/a11y';
import './styles.css';

const FORM_TYPES = ['10-K', '10-Q', '20-F', '20-F/A', '10-K/A', '10-Q/A'];
const STATUS_COLORS: Record<string, string> = {
  success: 'green',
  failed: 'red',
  pending: 'gold',
  downloaded: 'blue',
};
const STATUS_LABELS: Record<string, string> = {
  success: '已提取',
  failed: '失败',
  pending: '待提取',
  downloaded: '已下载',
};

export default function SECFilingsPage() {
  const isMobile = useIsMobile();
  const navigate = useNavigate();
  const [query] = useSearchParams();
  const [ticker, setTicker] = useState<string | undefined>(()=>safeSymbol(query.get('symbol'))||undefined);
  const [formType, setFormType] = useState<string | undefined>();
  const [searchText, setSearchText] = useState<string>('');
  const [statusFilter, setStatusFilter] = useState<'all' | 'pending' | 'success' | 'failed'>('all');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const debouncedTicker = useDebounce(ticker, 300);
  const debouncedSearchText = useDebounce(searchText, 300);

  const params = useMemo(
    () => ({
      page,
      page_size: pageSize,
      ticker: debouncedTicker,
      form_type: formType,
      q: debouncedSearchText || undefined,
    }),
    [page, pageSize, debouncedTicker, formType, debouncedSearchText],
  );

  const { data, isLoading, isError, refetch, dataUpdatedAt } = useSecFilingList(params);
  const { data: coverage } = useSecFilingCoverage();
  const refreshMutation = useRefreshSecFilings();
  const syncMutation = useSyncSecTicker();

  const handleRefresh = async () => {
    try {
      const res = await refreshMutation.mutateAsync(50);
      message.success(`SEC EDGAR 刷新完成: 写入 ${res.records} 条`);
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(`刷新失败: ${detail ?? '未知错误'}`);
    }
  };

  const handleSync = async () => {
    if (!ticker) {
      message.warning('请先填写 Ticker');
      return;
    }
    try {
      const res = await syncMutation.mutateAsync(ticker);
      message.success(`已同步 ${res.ticker}: 新增 ${res.written} 条`);
      refetch();
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(`同步失败: ${detail ?? '未知错误'}`);
    }
  };

  const handleReset = () => {
    setTicker(undefined);
    setFormType(undefined);
    setSearchText('');
    setStatusFilter('all');
    setPage(1);
  };

  // Counts per extraction status across the *currently filtered* page payload.
  // Used by the status chip row so the user can see at a glance how many rows
  // of each kind exist in the current result set.
  const statusCounts = useMemo(() => {
    const counts: Record<'all' | 'pending' | 'success' | 'failed', number> = {
      all: 0,
      pending: 0,
      success: 0,
      failed: 0,
    };
    const items = data?.items ?? [];
    counts.all = items.length;
    for (const item of items) {
      const key = (item.extraction_status ?? '') as 'pending' | 'success' | 'failed';
      if (key in counts) counts[key] += 1;
    }
    return counts;
  }, [data?.items]);

  // Client-side apply of the status filter; the server doesn't expose a
  // status filter param for /sec-filings, so we narrow the result list here.
  const visibleItems = useMemo(() => {
    const items = data?.items ?? [];
    if (statusFilter === 'all') return items;
    return items.filter((it) => it.extraction_status === statusFilter);
  }, [data?.items, statusFilter]);

  const columns: ColumnsType<SecFiling> = [
    {
      title: '代码',
      dataIndex: 'ticker',
      key: 'ticker',
      width: 160,
      fixed: 'left',
      render: (v: string, row: SecFiling) => (
        /* 点代码 = 跳标的详情（平台统一语义）；原 <Tag color="blue"> 包裹
           是纯展示却有链接观感，已去掉。 */
        <span
          className="instrument-code-tag--clickable"
          {...clickableProps(
            () => navigate(`/instruments/${encodeURIComponent(v)}`),
            { role: 'link' },
          )}
        >
          <InstrumentCodeTag code={v} name={row.company_name ?? undefined} />
        </span>
      ),
    },
    {
      title: '公司',
      dataIndex: 'company_name',
      key: 'company_name',
      ellipsis: true,
    },
    {
      title: '表单',
      dataIndex: 'form_type',
      key: 'form_type',
      width: 90,
      render: (v: string) => <Tag>{v}</Tag>,
    },
    {
      title: '申报日期',
      dataIndex: 'filing_date',
      key: 'filing_date',
      width: 120,
    },
    {
      title: '报告期',
      dataIndex: 'report_period',
      key: 'report_period',
      width: 120,
    },
    {
      title: '状态',
      dataIndex: 'extraction_status',
      key: 'extraction_status',
      width: 90,
      render: (v: string) => (
        <Tag color={STATUS_COLORS[v] ?? 'default'}>{STATUS_LABELS[v] ?? v}</Tag>
      ),
    },
    {
      title: '备案号',
      dataIndex: 'accession_number',
      key: 'accession_number',
      width: 220,
      render: (v: string, row: SecFiling) =>
        row.filing_url ? (
          <a href={row.filing_url} target="_blank" rel="noopener noreferrer">
            {v}
          </a>
        ) : (
          v
        ),
    },
  ];

  /* Apple "Multimodal feedback" — the full-page refresh no longer
     only shows the button's spinner; we also surface the in-flight
     state + post-refresh result inline near the table header so the
     user sees causality ("refresh in progress → wrote N rows") even
     if the button is scrolled out of view. */
  const refreshInFlight = refreshMutation.isPending;
  const lastRefreshResult = refreshMutation.data;

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <PageHeader
        title="SEC 公告"
        description="由 SEC EDGAR 公开数据自动采集 S&P 500 成分股的 10-K / 10-Q / 20-F 公告及 GAAP 财务指标。每周六 06:00 UTC 自动刷新。"
        extra={
          <Space>
            <LastUpdated at={dataUpdatedAt} />
            <Button
              type="primary"
              icon={<ReloadOutlined />}
              loading={refreshMutation.isPending}
              onClick={handleRefresh}
            >
              全量刷新
            </Button>
          </Space>
        }
      />

      <ResponsiveGrid cols={4} gap="md">
        <StatCard
          title="总公告数"
          value={coverage?.total_filings ?? '—'}
          icon={<FileTextOutlined />}
        />
        <StatCard
          title="覆盖 Ticker"
          value={coverage?.tracked_tickers ?? '—'}
        />
        <div className="sec-filings-kpi-success">
          <StatCard
            title="XBRL 已提取"
            value={coverage?.extractions_completed ?? '—'}
          />
        </div>
        <div className="sec-filings-kpi-warning">
          <StatCard
            title="XBRL 待提取"
            value={coverage?.extractions_pending ?? '—'}
          />
        </div>
      </ResponsiveGrid>

      {/* Inline progress / success / error surface for the refresh
          mutation. Avoids the case where the button spinner is the
          only signal and the user can't see progress while scrolled
          into the list. */}
      {refreshInFlight && (
        <div
          className="sec-filings-refresh-banner sec-filings-refresh-banner--active"
          role="status"
          aria-live="polite"
        >
          <Spin size="small" />
          <span>正在从 SEC EDGAR 全量刷新…</span>
        </div>
      )}
      {!refreshInFlight && lastRefreshResult && (
        <div
          className="sec-filings-refresh-banner sec-filings-refresh-banner--success"
          role="status"
          aria-live="polite"
        >
          <span>
            上次刷新完成 · 写入 {lastRefreshResult.records} 条
            {lastRefreshResult.warnings && lastRefreshResult.warnings.length > 0
              ? ` · ${lastRefreshResult.warnings.length} 个告警`
              : ''}
          </span>
        </div>
      )}

      <ResearchLinks symbol={ticker} omit="查 SEC" />
      <Panel variant="default" title="公告列表 · 提取状态只筛选当前页" className="ad-mt-5">
        <div className="ad-mb-3 ad-flex ad-flex-wrap ad-gap-2 sec-filings__chips">
          {(['all', 'pending', 'success', 'failed'] as const).map((key) => {
            const label =
              key === 'all' ? '全部' : key === 'pending' ? '待提取' : key === 'success' ? '已提取' : '失败';
            const active = statusFilter === key;
            return (
              <button
                key={key}
                type="button"
                onClick={() => setStatusFilter(key)}
                className={`ad-status-chip ${active ? 'ad-status-chip--active' : ''}`}
                aria-pressed={active}
              >
                <Tag color={STATUS_COLORS[key] ?? 'default'} className="ad-detail-tag">
                  {label}
                </Tag>
                <span className="tabular-nums">{statusCounts[key]}</span>
              </button>
            );
          })}
        </div>

        <FilterToolbar
          total={data?.total}
          className="sec-filings__toolbar"
          extra={
            <Space>
              <Button onClick={handleReset}>重置</Button>
              <Button
                type="primary"
                icon={<ReloadOutlined />}
                onClick={handleSync}
                loading={syncMutation.isPending}
              >
                同步当前 Ticker
              </Button>
            </Space>
          }
        >
          <Row gutter={[12, 8]} className="sec-filings__filter-row">
            <Col xs={24} sm={12} md={8} lg={6}>
              <Input
                placeholder="Ticker (如 AAPL)"
                value={ticker ?? ''}
                onChange={(e) => {setPage(1);setTicker(e.target.value.toUpperCase() || undefined);}}
                className="ad-w-full"
                allowClear
              />
            </Col>
            <Col xs={24} sm={12} md={8} lg={6}>
              <Select
                placeholder="Form 类型"
                value={formType}
                onChange={(v) => {setPage(1);setFormType(v);}}
                allowClear
                className="ad-w-full"
                options={FORM_TYPES.map((f) => ({ value: f, label: f }))}
              />
            </Col>
            <Col xs={24} sm={12} md={8} lg={6}>
              <Input
                placeholder="搜索公司名 / Ticker"
                value={searchText}
                onChange={(e) => {setPage(1);setSearchText(e.target.value);}}
                className="ad-w-full"
                prefix={<SearchOutlined />}
                allowClear
              />
            </Col>
          </Row>
        </FilterToolbar>

        {isError ? <Retry label="公告" onRetry={refetch} /> : isLoading ? (
          <LoadingBlock size="md" />
        ) : !data || data.items.length === 0 ? (
          <EmptyState
            icon={<FileTextOutlined />}
            title="暂无 SEC 公告"
            description="尝试调整筛选条件或同步 Ticker"
          />
        ) : isMobile ? (
          /* Mobile: hairline row-list; row click opens the filing on
             SEC EDGAR (same target as the desktop 备案号 link). */
          <>
            <div className="row-list">
              {visibleItems.map((row) => {
                const filingUrl = row.filing_url ?? null;
                return (
                <div
                  key={row.id}
                  /* filing_url 可空：无链接时降级为纯展示行，
                     不挂 clickableRow / role，避免「点了没反应」。 */
                  className={
                    filingUrl
                      ? 'hairline-row hairline-row--clickable sec-filings-mrow'
                      : 'hairline-row sec-filings-mrow'
                  }
                  {...(filingUrl
                    ? clickableRow(
                        () => {
                          window.open(filingUrl, '_blank', 'noopener,noreferrer');
                        },
                        { role: 'link' },
                      )
                    : {})}
                >
                  <div className="sec-filings-mrow__main">
                    <div className="sec-filings-mrow__title">
                      {row.company_name ?? row.ticker}
                    </div>
                    <div className="sec-filings-mrow__meta">
                      <span className="tabular-nums">{row.ticker}</span>
                      <Tag>{row.form_type}</Tag>
                      <span className="tabular-nums">{row.filing_date}</span>
                    </div>
                  </div>
                  <div className="sec-filings-mrow__side">
                    <Tag color={STATUS_COLORS[row.extraction_status] ?? 'default'}>
                      {STATUS_LABELS[row.extraction_status] ?? row.extraction_status}
                    </Tag>
                  </div>
                </div>
                );
              })}
            </div>
            <Pagination
              current={page}
              pageSize={pageSize}
              total={data.total}
              onChange={(p, ps) => {
                setPage(p);
                setPageSize(ps);
              }}
              size="small"
              showSizeChanger={false}
              className="sec-filings__pagination"
            />
          </>
        ) : (
          <div className="ad-table-scroll ad-table-sticky">
            <Table
              rowKey="id"
              dataSource={visibleItems}
              columns={columns}
              size="small"
              scroll={{ x: 'max-content' }}
              pagination={{
                current: page,
                pageSize,
                total: data.total,
                showSizeChanger: true,
                onChange: (p, ps) => {
                  setPage(p);
                  setPageSize(ps);
                },
              }}
            />
          </div>
        )}
      </Panel>
    </PageShell>
  );
}
