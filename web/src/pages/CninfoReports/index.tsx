import PeerComparison from './PeerComparison';
import Evidence from './Evidence';
import { ResearchLinks } from '@/components/workflow/ResearchTools';
import QueryFailure from '@/components/QueryFailure';
import { useAuthStore } from '@/stores/auth';
import { useMemo, useState } from 'react';
import {
  Table, Drawer, Input, Select, DatePicker, Button, Space, Tag, message, Pagination,
} from 'antd';
import { SearchOutlined, ReloadOutlined, CalendarOutlined, FileTextOutlined } from '@ant-design/icons';
import { Link, useSearchParams } from 'react-router-dom';
import { type Dayjs } from 'dayjs';
import PageShell from '@/components/PageShell';
import Panel from '@/components/Panel';
import FilterToolbar from '@/components/FilterToolbar';
import EmptyState from '@/components/EmptyState';
import HelpTrigger from '@/components/HelpTrigger';
import PageHeader from '@/components/PageHeader';
import LastUpdated from '@/components/LastUpdated';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import LoadingBlock from '@/components/LoadingBlock';
import {
  useCninfoReportList,
  useCninfoReportCoverage,
  useCninfoReportDetail,
  useRefreshCninfoReports,
} from '@/api/cninfoReportApi';
import type { CninfoReport, CninfoAdjunctType, CninfoReportDetail } from '@/types/cninfoReport';
import { useDebounce } from '@/hooks/useDebounce';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { clickableRow } from '@/utils/a11y';
import { formatDateTime } from '@/utils/datetime';

const ADJUNCT_LABEL: Record<string, string> = {
  annual: '年报',
  semi: '半年报',
  q1: '一季报',
  q3: '三季报',
  other: '其他',
};

const ADJUNCT_COLOR: Record<string, string> = {
  annual: 'purple',
  semi: 'blue',
  q1: 'cyan',
  q3: 'gold',
  other: 'default',
};

const ADJUNCT_OPTIONS = (['annual', 'semi', 'q1', 'q3', 'other'] as CninfoAdjunctType[]).map(
  (v) => ({ label: ADJUNCT_LABEL[v] ?? v, value: v }),
);

const CNINFO_PAGE_STYLE = `
.cninfo-report-row {
  cursor: pointer;
  transition: background var(--transition-fast, 150ms ease);
}
.cninfo-report-row:active {
  background: var(--bg-active) !important;
}
/* Coverage strip already sits inside a bordered Panel — drop its own frame
   so it doesn't read as a card nested in a card. */
.cninfo-coverage .ad-metric-strip {
  border: none;
}
.cninfo-coverage .ad-metric-item {
  border-right: none;
}
@media (prefers-reduced-motion: reduce) {
  .cninfo-report-row { transition: none; }
}
/* ---- Mobile (≤767px): table → hairline row-list (direction A) ---- */
@media (max-width: 767px) {
  .app-layout .cninfo-reports__filters .filter-toolbar__filters {
    display: grid;
    grid-template-columns: repeat(3, minmax(0,1fr));
    gap: 7px;
    width: 100%;
    overflow: visible;
  }
  .app-layout .cninfo-reports__filters .filter-toolbar__filters > * {
    width: 100% !important;
    min-width: 0 !important;
  }
  .app-layout .cninfo-reports__filters .ant-picker { grid-column: 1 / 3; }
  .app-layout .cninfo-reports__filters .ant-input-affix-wrapper { grid-column: 1 / -1; }
  .app-layout .cninfo-reports__filters .ant-picker-input > input { font-size: 13px; }
  .cninfo-mrow {
    display: flex;
    padding: 11px 0;
    align-items: center;
    gap: 6px;
    border-bottom: 1px solid var(--border-default);
    cursor: pointer;
  }
  .cninfo-mrow .ant-tag { margin: 0; font-size: 12px; }
  .cninfo-mrow__side { display: grid; justify-items: end; gap: 4px; text-align: right; color: var(--text-secondary); font-size: 13px; }
  .cninfo-reports__coverage { display: flex; gap: 6px 14px; flex-wrap: wrap; font-size: 13px; color: var(--text-secondary); padding-block: 6px 10px; }
  .cninfo-reports__coverage b { color: var(--text-primary); font-variant-numeric: tabular-nums; }

  .cninfo-mrow:active {
    background: var(--bg-active);
  }
  .cninfo-mrow__main {
    flex: 1 1 auto;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .cninfo-mrow__title {
    font-size: var(--text-body-size);
    font-weight: 500;
    color: var(--text-primary);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .cninfo-mrow__meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--space-1) var(--space-2);
    font-size: var(--text-small-size);
    color: var(--text-tertiary);
  }
  .cninfo-mrow__side {
    flex-shrink: 0;
    margin-left: auto;
  }
  .cninfo-reports__pagination {
    display: flex;
    justify-content: center;
    margin-top: var(--space-3);
  }
}
`;

const formatDate = (v: string | null | undefined): string => formatDateTime(v);

const extractionColor = (v: string): string =>
  v === 'extracted' ? 'green' : v === 'failed' ? 'red' : v === 'downloaded' ? 'blue' : 'default';

const EXTRACTION_LABEL: Record<string, string> = {
  pending: '待提取',
  extracted: '有文本',
  failed: '失败',
  downloaded: '已下载',
};

const formatBytes = (v: number | null | undefined): string => {
  if (v === null || v === undefined) return '-';
  if (v < 1024) return `${v} B`;
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;
  return `${(v / (1024 * 1024)).toFixed(1)} MB`;
};

const sourceName = (key: string) => ({
  eastmoney: '东方财富', sina: '新浪财经', cninfo: '巨潮资讯', sse: '上交所', szse: '深交所', bse: '北交所',
} as Record<string, string>)[key] ?? key;

export default function CninfoReportsPage() {
  const isAdmin = useAuthStore(state => state.user?.role === 'admin');
  const isMobile = useIsMobile();
  const [params, setParams] = useSearchParams();
  const search = params.get('symbol') ?? '';
  const adjunctType = ADJUNCT_OPTIONS.find(option => option.value === params.get('type'))?.value;
  function changeFilter(symbol: string, type?: CninfoAdjunctType) {
    const next = new URLSearchParams();
    if (symbol) next.set('symbol', symbol);
    if (type) next.set('type', type);
    setParams(next, { replace:true });
  }
  const [fiscalYear, setFiscalYear] = useState<number | undefined>();
  const [hasText, setHasText] = useState<boolean | undefined>();
  const [dateRange, setDateRange] = useState<[Dayjs | null, Dayjs | null] | null>(null);
  const [page, setPage] = useState(1);
  const [pageSize] = useState(20);
  const [detailId, setDetailId] = useState<number | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const debouncedSearch = useDebounce(search, 300);

  const listParams = useMemo(
    () => ({
      ts_code: debouncedSearch || undefined,
      fiscal_year: fiscalYear,
      adjunct_type: adjunctType,
      has_text: hasText,
      start_date: dateRange?.[0]?.format('YYYY-MM-DD'),
      end_date: dateRange?.[1]?.format('YYYY-MM-DD'),
      page,
      page_size: pageSize,
    }),
    [debouncedSearch, fiscalYear, adjunctType, hasText, dateRange, page, pageSize],
  );

  const { data, isLoading, isError, refetch, dataUpdatedAt, isFetching } = useCninfoReportList(listParams);
  const { data: coverage } = useCninfoReportCoverage();
  const { data: detail, isLoading: detailLoading } = useCninfoReportDetail(detailId);
  const refreshMutation = useRefreshCninfoReports();

  const handleReset = () => {
    changeFilter('');
    setFiscalYear(undefined);
    setHasText(undefined);
    setDateRange(null);
    setPage(1);
  };

  const handleOpenDetail = (id: number) => {
    setDetailId(id);
    setDetailOpen(true);
  };

  const handleCloseDetail = () => {
    setDetailOpen(false);
    setDetailId(null);
  };

  const handleRefresh = async () => {
    try {
      const res = await refreshMutation.mutateAsync();
      if (res.status === 'queued') {
        message.success('已提交补全任务，稍后重新打开报告库查看进度');
        return;
      }
      message.success(`刷新成功：写入 ${res.records} 条记录`);
      refetch();
    } catch (err: any) {
      const detail = err?.response?.data?.detail ?? '刷新失败';
      message.error(detail);
    }
  };

  const columns = [
    {
      title: '证券代码',
      dataIndex: 'ts_code',
      width: 140,
      render: (v: string, record: CninfoReport) => (
        <Button
          type="link"
          size="small"
          className="tabular-nums"
          onClick={() => handleOpenDetail(record.id)}
        >
          <InstrumentCodeTag code={v} name={record.stock_name} />
        </Button>
      ),
    },
    {
      title: '公告标题',
      dataIndex: 'announcement_title',
      ellipsis: true,
    },
    {
      title: '目录来源', dataIndex: 'source', width: 96, render: sourceName,
    },
    {
      title: '报告类型',
      dataIndex: 'adjunct_type',
      width: 90,
      render: (v: string) => (
        <Tag color={ADJUNCT_COLOR[v] ?? 'default'}>{ADJUNCT_LABEL[v] ?? v}</Tag>
      ),
    },
    {
      title: '报告财年',
      dataIndex: 'fiscal_year',
      width: 80,
      render: (v: number | null, row: CninfoReport) =>
        v !== null && v !== undefined ? (
          <span className="tabular-nums">{v}{row.registered_year!=null && row.registered_year!==v && <small> · 原登记 {row.registered_year}</small>}</span>
        ) : (
          '-'
        ),
    },
    {
      title: '披露时间',
      dataIndex: 'announcement_time',
      width: 160,
      render: formatDate,
    },
    {
      title: '文本提取',
      dataIndex: 'extraction_status',
      width: 100,
      render: (v: string, record: CninfoReport) => {
        const color = extractionColor(v);
        return (
          <Space size={4} direction="vertical">
            <Tag color={color}>{EXTRACTION_LABEL[v] ?? v}</Tag>
            {record.extracted_at && record.file_size ? (
              <span className="last-updated">{formatBytes(record.file_size)}</span>
            ) : null}
          </Space>
        );
      },
    },
  ];

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const yearOptions = (coverage?.fiscal_year_breakdown
    ? Object.keys(coverage.fiscal_year_breakdown).map(Number).sort((a, b) => b - a)
    : []);

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <style>{CNINFO_PAGE_STYLE}</style>
      <PageHeader
        eyebrow="公司披露"
        title="A 股定期报告"
        description={isMobile ? undefined : "按披露日期收录公告，优先补全持仓、研究跟踪、自选与标的池的正文。可筛选已有文本的报告进行对比。"}
        extra={
          <Space size="middle" wrap>
            <LastUpdated at={dataUpdatedAt} loading={isFetching && !data} />
            <HelpTrigger tooltip="AI 解读定期报告数据" />
            {isAdmin && <Button
              icon={<ReloadOutlined />}
              loading={refreshMutation.isPending}
              onClick={handleRefresh}
            >
              补全报告
            </Button>}
          </Space>
        }
      />

      {coverage && isMobile && <div className="cninfo-reports__coverage">
        <span>报告 <b>{coverage.total_reports?.toLocaleString() ?? '—'}</b></span>
        <span>覆盖 <b>{coverage.stocks_covered?.toLocaleString() ?? '—'}</b> 家</span>
        <span>有正文 <b>{coverage.stocks_with_text?.toLocaleString() ?? '—'}</b> 家</span>
      </div>}
      {coverage && !isMobile ? (
        <Panel variant="default" title="覆盖度" className="cninfo-coverage">
          <div className="ad-metric-strip">
            <div className="ad-metric-item">
              <div className="ad-metric-item__label">报告总数</div>
              <div className="ad-metric-item__value">{coverage.total_reports}</div>
            </div>
            <div className="ad-metric-item">
              <div className="ad-metric-item__label">覆盖股票</div>
              <div className="ad-metric-item__value">{coverage.stocks_covered}</div>
            </div>
            <div className="ad-metric-item">
              <div className="ad-metric-item__label">已有正文的公司</div>
              <div className="ad-metric-item__value">{coverage.stocks_with_text}</div>
            </div>
          </div>
        </Panel>
      ) : null}

      <PeerComparison openReport={handleOpenDetail} />
      <ResearchLinks symbol={search} omit="定期报告" />
      <FilterToolbar total={data ? total : undefined} className="cninfo-reports__filters">
        <Input
          aria-label="证券代码" placeholder="证券代码，例如 600519.SH"
          allowClear
          prefix={<SearchOutlined />}
          value={search}
          onChange={(e) => {
            changeFilter(e.target.value.toUpperCase().trim(), adjunctType);
            setPage(1);
          }}
          style={{ width: 240 }}
        />
        <Select
          placeholder="报告类型"
          allowClear
          value={adjunctType}
          onChange={(v) => {
            changeFilter(search, v);
            setPage(1);
          }}
          options={ADJUNCT_OPTIONS}
        />
        <Select
          placeholder="报告财年"
          allowClear
          value={fiscalYear}
          onChange={(v) => {
            setFiscalYear(v);
            setPage(1);
          }}
          options={yearOptions.map((y) => ({ label: String(y), value: y }))}
        />
        <Select
          placeholder="文本提取"
          allowClear
          value={hasText}
          onChange={(v) => {
            setHasText(v);
            setPage(1);
          }}
          options={[
            { label: '已提取', value: true },
            { label: '未提取', value: false },
          ]}
        />
        <DatePicker.RangePicker
          value={dateRange as [Dayjs, Dayjs] | null}
          onChange={(v) => {
            setDateRange(v);
            setPage(1);
          }}
          placeholder={['披露 起', '披露 止']}
          suffixIcon={<CalendarOutlined />}
        />
        <Button onClick={handleReset}>重置</Button>
      </FilterToolbar>

      <Panel variant="default" padding="none">
        {isLoading ? (
          <LoadingBlock size="lg" />
        ) : isError ? <QueryFailure subject="定期报告" retry={refetch} /> : items.length === 0 ? (
          <EmptyState
            icon={<FileTextOutlined />}
            title="暂无符合条件的定期报告"
            description="尝试调整筛选条件或扩大披露日期范围"
          />
        ) : isMobile ? (
          /* Mobile: hairline row-list; row click opens the same detail
             drawer as desktop rows. */
          <>
            <div className="row-list">
              {items.map((r) => (
                <div
                  key={r.id}
                  {...clickableRow(() => handleOpenDetail(r.id), { role: 'button' })}
                  className="hairline-row hairline-row--clickable cninfo-mrow"
                >
                  <div className="cninfo-mrow__main">
                    <div className="cninfo-mrow__title">{r.announcement_title}</div>
                    <div className="cninfo-mrow__meta">
                      <span className="tabular-nums">{r.ts_code}</span>
                      <Tag color={ADJUNCT_COLOR[r.adjunct_type] ?? 'default'}>
                        {ADJUNCT_LABEL[r.adjunct_type] ?? r.adjunct_type}
                      </Tag>
                      {r.fiscal_year != null && <span className="tabular-nums">{r.fiscal_year}{r.registered_year!=null && r.registered_year!==r.fiscal_year && " · 原登记 "+r.registered_year}</span>}
                      <span>{sourceName(r.source)}</span>
                    </div>
                  </div>
                  <div className="cninfo-mrow__side">
                    <span>{formatDateTime(r.announcement_time, 'YYYY-MM-DD')}</span>
                    <Tag color={extractionColor(r.extraction_status)}>
                      {EXTRACTION_LABEL[r.extraction_status] ?? r.extraction_status}
                    </Tag>
                  </div>
                </div>
              ))}
            </div>
            <Pagination
              current={page}
              pageSize={pageSize}
              total={total}
              onChange={setPage}
              size="small"
              showSizeChanger={false}
              className="cninfo-reports__pagination"
            />
          </>
        ) : (
          <div className="ad-table-scroll ad-table-sticky">
            <Table
              dataSource={items}
              columns={columns}
              rowKey="id"
              scroll={{ x: 'max-content' }}
              rowClassName={() => 'cninfo-report-row'}
              pagination={{
                current: page,
                pageSize,
                total,
                onChange: setPage,
                showSizeChanger: false,
                showTotal: (t) => `共 ${t} 条`,
              }}
              onRow={(record) => clickableRow(() => handleOpenDetail(record.id))}
            />
          </div>
        )}
      </Panel>

      <CninfoReportDetailDrawer
        open={detailOpen}
        loading={detailLoading}
        report={detail ?? null}
        onClose={handleCloseDetail}
      />
    </PageShell>
  );
}

function CninfoReportDetailDrawer({
  open,
  loading,
  report,
  onClose,
}: {
  open: boolean;
  loading: boolean;
  report: CninfoReportDetail | null;
  onClose: () => void;
}) {
  return (
    <Drawer open={open} onClose={onClose} title="定期报告详情" width="min(560px, 100vw)">
        {loading ? (
          <LoadingBlock size="lg" />
        ) : !report ? (
          <EmptyState title="未能读取报告详情" description="请关闭后重试" />
        ) : (
          <>
            <h3>{report.announcement_title}</h3>
            <Space size="small" wrap>
              <Tag color={ADJUNCT_COLOR[report.adjunct_type] ?? 'default'}>
                {ADJUNCT_LABEL[report.adjunct_type] ?? report.adjunct_type}
              </Tag>
              <InstrumentCodeTag code={report.ts_code} name={report.stock_name} />
              <Link to={'/instruments/' + encodeURIComponent(report.ts_code)}>标的详情</Link>
              <span>{sourceName(report.source)} · {formatDate(report.announcement_time)}</span>
              {['annual', 'semi', 'q1', 'q3'].includes(report.adjunct_type) && (
                <Link to={'/filing-changes?symbol=' + encodeURIComponent(report.ts_code) + '&type=' + report.adjunct_type + '&current=' + report.id}>
                  对比同类报告
                </Link>
              )}
            </Space>

            <p><Link to={'/research-desk?symbol=' + encodeURIComponent(report.ts_code)
              + (report.extracted_text_preview ? '&track=1&report=' + report.id : '')}>
              {report.extracted_text_preview ? '引用原文跟踪经营目标' : '记录研究判断'} →
            </Link></p>
            <Evidence report={report} key={report.id} />
            <Panel variant="minimal" title="正文预览 · 前 500 字"  className="ad-mt-4">
              {report.extracted_text_preview ? (
                <div className="ad-pre-wrap">{report.extracted_text_preview}</div>
              ) : (
                <p>尚无可供对比的正文，请查看上方原件状态。</p>
              )}
            </Panel>
            <details className="ad-mt-4">
              <summary>公告编号与提取状态</summary>
              <p>{report.announcement_id}</p>
              <p>{EXTRACTION_LABEL[report.extraction_status] ?? report.extraction_status}
                {report.file_size ? ' · ' + formatBytes(report.file_size) : ''}
                {report.extracted_at ? ' · ' + formatDate(report.extracted_at) : ''}
              </p>
              {report.adjunct_url && <p className="ad-pre-wrap">{report.adjunct_url}</p>}
            </details>
          </>
        )}
    </Drawer>
  );
}
