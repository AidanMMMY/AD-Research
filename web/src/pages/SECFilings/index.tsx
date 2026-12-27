import { ResearchLinks, Retry, safeSymbol } from '@/components/workflow/ResearchTools';
import { useEffect, useMemo, useState } from 'react';
import { useAuthStore } from '@/stores/auth';
import {
  Table, Input, Select, Button, Space, Tag, Row, Col, message, Spin, Pagination,
} from 'antd';
import { ReloadOutlined, SearchOutlined, FileTextOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import { Link, useSearchParams } from 'react-router-dom';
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
import type { SecFiling, SecFilingListItem } from '@/api/secFilings';
import { useDebounce } from '@/hooks/useDebounce';
import { useIsMobile } from '@/hooks/useBreakpoint';
import FilingEvidence from './FilingEvidence';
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
  const isAdmin = useAuthStore(s => s.user?.role === 'admin');
  const [query, setQuery] = useSearchParams();
  const ticker = query.get('symbol')?.toUpperCase().slice(0, 32) || undefined;
  const formType = FORM_TYPES.find(form => form === query.get('form'));
  const searchText = query.get('q') ?? '';
  const statusFilter = (['pending', 'success', 'failed'] as const)
    .find(value => query.get('status') === value);
  const page = /^[1-9]\d{0,5}$/.test(query.get('page') ?? '') ? Number(query.get('page')) : 1;
  const pageSize = [10, 20, 50, 100].find(size => size === Number(query.get('size'))) ?? 20;
  const update = (patch: Record<string, string | undefined>) => {
    const next = new URLSearchParams(query);
    next.delete('page');
    next.delete('filing');
    next.delete('version');
    for (const [key, value] of Object.entries(patch)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setQuery(next, { replace: true });
  };
  const paginate = (nextPage: number, size: number) => update({
    size: size === 20 ? undefined : String(size),
    page: size !== pageSize || nextPage === 1 ? undefined : String(nextPage),
  });
  const debouncedTicker = useDebounce(ticker, 300);
  const debouncedSearchText = useDebounce(searchText, 300);

  const params = useMemo(
    () => ({
      page,
      page_size: pageSize,
      ticker: debouncedTicker?.trim(),
      extraction_status: statusFilter,
      form_type: formType,
      q: debouncedSearchText.trim() || undefined,
    }),
    [page, pageSize, debouncedTicker, formType, debouncedSearchText, statusFilter],
  );

  const { data, isLoading, isError, refetch, dataUpdatedAt } = useSecFilingList(params);
  const { data: coverage } = useSecFilingCoverage();
  const refreshMutation = useRefreshSecFilings();
  const syncMutation = useSyncSecTicker();

  const handleRefresh = async () => {
    try {
      const res = await refreshMutation.mutateAsync(50);
      if (res.warnings.length) message.warning('刷新部分完成，请核对下方提示');
      else message.success(`刷新完成，新增及提取共 ${res.records} 项`);
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(`刷新失败，${detail ?? '未知错误'}`);
    }
  };

  const handleSync = async () => {
    if (!ticker) {
      message.warning('请先填写证券代码');
      return;
    }
    try {
      const res = await syncMutation.mutateAsync(ticker);
      message.success(`已同步 ${res.ticker}，新增 ${res.written} 条`);
    } catch (err) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      message.error(`同步失败，${detail ?? '未知错误'}`);
    }
  };

  const handleReset = () => update({
    symbol: undefined, q: undefined, form: undefined, status: undefined, size: undefined,
  });
  const statusCounts = data?.status_counts;
  const visibleItems = data?.items ?? [];

  const linkedCode = ticker && ticker === debouncedTicker
    ? visibleItems.find(item => item.instrument_code && item.ticker === ticker.trim().replace(/\.US$/, ''))?.instrument_code
    : undefined;
  const opened = visibleItems.find(item => String(item.id) === query.get('filing'));
  const evidenceButton = (row: SecFiling) => {
    const expanded = row.id === opened?.id;
    return (
      <button type="button" className="sec-proof-toggle" aria-expanded={expanded}
        aria-controls={expanded ? `sec-proof-${row.id}` : undefined}
        aria-label={`${expanded ? '收起证据' : '查看证据'} · ${row.ticker} ${row.form_type} ${row.filing_date}`}
        onClick={() => {
          const next = new URLSearchParams(query);
          next.delete('version');
          if (expanded) next.delete('filing');
          else next.set('filing', String(row.id));
          setQuery(next, { replace: true, preventScrollReset: true });
        }}>
        {expanded ? '收起证据' : '查看证据'}
      </button>
    );
  };

  const [tableHost, setTableHost] = useState<HTMLDivElement | null>(null);
  const [compact, setCompact] = useState(false);
  useEffect(() => {
    if (!tableHost || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(([entry]) => setCompact(entry.contentRect.width < 1000));
    observer.observe(tableHost);
    return () => observer.disconnect();
  }, [tableHost]);

  const columns: ColumnsType<SecFilingListItem> = [
    {
      title: compact ? '代码与公司' : '代码',
      dataIndex: 'ticker',
      key: 'ticker',
      width: compact ? undefined : 106,
      ellipsis: true,
      render: (v: string, row) => (
        <>
          {row.instrument_code ? (
            <Link className="instrument-code-tag--clickable" to={`/instruments/${encodeURIComponent(row.instrument_code)}`}>
              <InstrumentCodeTag code={v} />
            </Link>
          ) : <InstrumentCodeTag code={v} variant="static" />}
          {compact && <div className="sec-filings-company" title={row.company_name ?? undefined}>{row.company_name}</div>}
        </>
      ),
    },
    {
      title: '公司',
      dataIndex: 'company_name',
      key: 'company_name',
      hidden: compact,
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
      title: compact ? '申报日 / 报告期' : '申报日期',
      dataIndex: 'filing_date',
      key: 'filing_date',
      width: compact ? 136 : 120,
      render: (v: string, row) => <>{v}{compact && <div className="sec-filings-period">{row.report_period ?? '未提供'}</div>}</>,
    },
    {
      title: '报告期',
      dataIndex: 'report_period',
      key: 'report_period',
      hidden: compact,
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
      title: '版本与数值',
      key: 'evidence',
      width: 115,
      render: (_, row) => evidenceButton(row),
    },
    {
      title: compact ? 'SEC 原件' : '申报编号 · SEC 原件',
      dataIndex: 'accession_number',
      key: 'accession_number',
      width: compact ? 94 : 220,
      render: (v: string, row: SecFiling) =>
        row.filing_url ? (
          <a href={row.filing_url} target="_blank" rel="noopener noreferrer">
            {compact ? <span title={v}>原件 ↗</span> : v}
          </a>
        ) : (
          compact ? '未核实' : v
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
        description="跟踪名单内的年报、季报与修订版 · 每周六 14:00 北京时间分批更新"
        extra={
          <Space>
            <LastUpdated at={dataUpdatedAt} />
            {isAdmin && <Button
              type="primary"
              icon={<ReloadOutlined />}
              loading={refreshMutation.isPending}
              disabled={syncMutation.isPending}
              onClick={handleRefresh}
            >
              分批刷新
            </Button>}
          </Space>
        }
      />

      <ResponsiveGrid cols={4} gap="md">
        <StatCard
          title="全库公告"
          value={coverage?.total_filings ?? '—'}
          icon={<FileTextOutlined />}
        />
        <StatCard
          title="覆盖代码"
          value={coverage?.tracked_tickers ?? '—'}
        />
        <div className="sec-filings-kpi-success">
          <StatCard
            title="已提取 XBRL 的申报"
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
      {isAdmin && refreshInFlight && (
        <div
          className="sec-filings-refresh-banner sec-filings-refresh-banner--active"
          role="status"
          aria-live="polite"
        >
          <Spin size="small" />
          <span>正在从 SEC EDGAR 分批刷新…</span>
        </div>
      )}
      {isAdmin && !refreshInFlight && lastRefreshResult && (
        <div
          className={`sec-filings-refresh-banner sec-filings-refresh-banner--${lastRefreshResult.warnings.length ? 'partial' : 'success'}`}
          role="status"
          aria-live="polite"
        >
          <span>
            {lastRefreshResult.warnings.length ? '部分完成' : '刷新完成'} · 新增及提取共 {lastRefreshResult.records} 项
            {lastRefreshResult.warnings && lastRefreshResult.warnings.length > 0
              ? ` · ${lastRefreshResult.warnings.length} 个告警`
              : ''}
          </span>
        </div>
      )}

      <ResearchLinks symbol={linkedCode} omit="查 SEC" />
      <Panel variant="default" title="公告列表 · 按筛选范围统计" className="ad-mt-5">
        <div className="ad-mb-3 ad-flex ad-flex-wrap ad-gap-2 sec-filings__chips">
          {(['all', 'pending', 'success', 'failed'] as const).map((key) => {
            const label =
              key === 'all' ? '全部' : key === 'pending' ? '待提取' : key === 'success' ? '已提取' : '失败';
            const active = (statusFilter ?? 'all') === key;
            return (
              <button
                key={key}
                type="button"
                onClick={() => update({status: key === 'all' ? undefined : key})}
                className={`ad-status-chip ${active ? 'ad-status-chip--active' : ''}`}
                aria-pressed={active}
              >
                <Tag color={STATUS_COLORS[key] ?? 'default'} className="ad-detail-tag">
                  {label}
                </Tag>
                <span className="tabular-nums">{statusCounts?.[key] ?? '—'}</span>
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
              {isAdmin && <Button
                type="primary"
                icon={<ReloadOutlined />}
                disabled={!safeSymbol(ticker) || refreshInFlight}
                onClick={handleSync}
                loading={syncMutation.isPending}
              >
                同步当前代码
              </Button>}
            </Space>
          }
        >
          <Row gutter={[12, 8]} className="sec-filings__filter-row">
            <Col xs={24} sm={12} md={8} lg={6}>
              <Input
                placeholder="代码，如 AAPL"
                value={ticker ?? ''}
                onChange={(e) => {update({symbol: e.target.value.toUpperCase()});}}
                className="ad-w-full"
                allowClear
              />
            </Col>
            <Col xs={24} sm={12} md={8} lg={6}>
              <Select
                placeholder="表单类型"
                value={formType}
                onChange={(v) => {update({form: v});}}
                allowClear
                className="ad-w-full"
                options={FORM_TYPES.map((f) => ({ value: f, label: f }))}
              />
            </Col>
            <Col xs={24} sm={12} md={8} lg={6}>
              <Input
                placeholder="搜索公司名或代码"
                value={searchText}
                onChange={(e) => {update({q: e.target.value});}}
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
            description={page > 1 && data?.total ? (
              <Button type="link" onClick={() => update({})}>回到第一页</Button>
            ) : '请调整提取状态、表单或代码筛选。目录仅覆盖已收录的申报主体。'}
          />
        ) : isMobile ? (
          <>
            <div className="row-list">
              {visibleItems.map(row => {
                const content = (
                  <>
                    <div className="sec-filings-mrow__main">
                      <div className="sec-filings-mrow__title">{row.company_name ?? row.ticker}</div>
                      <div className="sec-filings-mrow__meta">
                        <span>{row.ticker}</span><Tag>{row.form_type}</Tag>
                        <span className="tabular-nums">申报 {row.filing_date}</span>
                      </div>
                      <div className="sec-filings-mrow__meta">
                        <span className="tabular-nums">报告期 {row.report_period ?? '未提供'}</span>
                        {row.filing_url && <span>SEC 原件 ↗</span>}
                      </div>
                    </div>
                    <Tag color={STATUS_COLORS[row.extraction_status] ?? 'default'}>
                      {STATUS_LABELS[row.extraction_status] ?? row.extraction_status}
                    </Tag>
                  </>
                );
                return <div key={row.id} className="row-list sec-filings-record">
                  {row.filing_url ? (
                    <a className="hairline-row hairline-row--clickable sec-filings-mrow"
                      href={row.filing_url} target="_blank" rel="noopener noreferrer">{content}</a>
                  ) : <div className="hairline-row sec-filings-mrow">{content}</div>}
                  <div className="sec-filings-actions">
                    {evidenceButton(row)}
                    {row.instrument_code &&
                      <Link to={`/instruments/${encodeURIComponent(row.instrument_code)}`}>标的详情</Link>}
                  </div>
                  {opened?.id === row.id && <FilingEvidence row={row} />}
                </div>;
              })}
            </div>
            <Pagination
              current={page}
              pageSize={pageSize}
              total={data.total}
              onChange={paginate}
              size="small"
              showSizeChanger={false}
              className="sec-filings__pagination"
            />
          </>
        ) : (
          <div ref={setTableHost} className="ad-table-scroll ad-table-sticky">
            <Table
              rowKey="id"
              dataSource={visibleItems}
              columns={columns}
              size="small"
              expandable={{
                showExpandColumn: false,
                expandedRowKeys: opened ? [opened.id] : [],
                expandedRowRender: row => opened?.id === row.id ? <FilingEvidence key={row.id} row={row} /> : null,
              }}
              tableLayout="fixed"
              pagination={{
                current: page,
                pageSize,
                total: data.total,
                showSizeChanger: true,
                onChange: paginate,
              }}
            />
          </div>
        )}
      </Panel>
    </PageShell>
  );
}
