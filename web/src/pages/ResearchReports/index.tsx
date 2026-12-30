import LocalPdf from './LocalPdf';
import PrivateCopy from './PrivateCopy';
import './reader.css';
import { ResearchLinks, Retry } from '@/components/workflow/ResearchTools';
import { useAuthStore } from '@/stores/auth';
import { Link, useSearchParams } from 'react-router-dom';
import { useMemo, useRef, useState } from 'react';
import type { CSSProperties } from 'react';
import {
  Table, Input, Select, Button, Space, message, Modal, Popconfirm,
  Pagination,
} from 'antd';
import type { TableProps } from 'antd/es/table';
import { SearchOutlined, ReloadOutlined, ThunderboltOutlined, FileTextOutlined } from '@ant-design/icons';
import PageShell from '@/components/PageShell';
import Panel from '@/components/Panel';
import PageHeader from '@/components/PageHeader';
import FilterToolbar from '@/components/FilterToolbar';
import EmptyState from '@/components/EmptyState';
import ErrorState from '@/components/ErrorState';
import ThemeTag from '@/components/ThemeTag';
import LastUpdated from '@/components/LastUpdated';
import LoadingBlock from '@/components/LoadingBlock';
import { FilterSheetButton } from '@/components/BottomSheet';
import {
  useResearchReportList,
  useResearchReportFacets,
  useResearchReportDetail,
  useRefreshResearchReports,
  useSummarizeResearchReport,
} from '@/api/researchReports';
import type { ResearchReportOut } from '@/api/researchReports';
import { useDebounce } from '@/hooks/useDebounce';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { clickableRow } from '@/utils/a11y';
import { NULL_PLACEHOLDER } from '@/utils/format';

/**
 * Apple Design fixes scoped to this page: rows open a detail modal on
 * click, so they get an affordance cursor and pointer-down feedback
 * (:active highlight on touch-down, not release — Apple's Response
 * principle). Reduced-motion users get no transition.
 */
const RESEARCH_REPORTS_PAGE_STYLE = `
.research-reports-row {
  cursor: pointer;
  transition: background var(--transition-fast, 150ms ease);
}
.research-reports-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 2px var(--space-2);
  color: var(--text-secondary);
  font-size: var(--text-small-size);
}
.report-preview {
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  line-height: 1.6;
  overflow: hidden;
  color: var(--text-secondary);
  font-size: 13px;
  overflow-wrap: anywhere;
  white-space: normal;
}
.report-directory { color: var(--text-secondary); font-size: 13px; word-break: keep-all; }
.report-preview b { font-weight: 600; color: var(--text-primary); }
.research-reports-row td, .research-reports-mrow__main { overflow-wrap: anywhere; }
.research-reports-mrow__side { max-width: 27%; }
.research-reports-row .research-reports-title {
  display: block;
  max-width: 100%;
  padding-inline: 0;
  border-inline: none;
  font-weight: 600;
  color: var(--text-primary);
  height: auto;
  white-space: normal;
  overflow-wrap: anywhere;
  text-align: left;
}
.research-reports-detail-modal .ant-modal-title,
.research-reports-detail-modal .ant-modal-body {
  overflow-wrap: anywhere;
}
.research-reports-row:active {
  background: var(--bg-active) !important;
}
/* Apple "Spatial consistency": the detail modal scales out from the
   row that opened it instead of popping in centered. The
   transform-origin is set inline via CSS variables on the modal
   wrap (modalOriginX/modalOriginY). */
.ant-modal.research-reports-detail-modal .ant-modal-content {
  animation: research-reports-modal-spring var(--transition-spring) both;
  transform-origin: var(--modal-origin-x, 50%) var(--modal-origin-y, 50%);
}
@keyframes research-reports-modal-spring {
  from { opacity: 0; transform: scale(0.95); }
  to   { opacity: 1; transform: scale(1); }
}
@media (prefers-reduced-motion: reduce) {
  .research-reports-row { transition: none; }
  .ant-modal.research-reports-detail-modal .ant-modal-content {
    animation: none;
    transform: none;
  }
}

/* ---- Mobile (≤767px): table → hairline row-list (direction A) ----
   C4（2026-08-03）：筛选条已迁 FilterSheetButton，原横向滚动筛选条
   CSS（.research-reports__filters .filter-toolbar__filters …）随之下线。 */
@media (max-width: 767px) {
  .research-reports-mrow:active {
    background: var(--bg-active);
  }
  .research-reports-mrow__main {
    flex: 1 1 auto;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .research-reports-mrow__title {
    font-size: var(--text-body-size);
    font-weight: 500;
    color: var(--text-primary);
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
  }
  .research-reports-mrow__meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: var(--space-1) var(--space-2);
    font-size: var(--text-small-size);
    color: var(--text-tertiary);
  }
  .research-reports-mrow__side {
    flex-shrink: 0;
    margin-left: auto;
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 2px;
  }
  .research-reports-mrow__guide {
    font-size: var(--text-small-size);
    color: var(--text-secondary);
  }
  .research-reports__pagination {
    display: flex;
    justify-content: center;
    margin-top: var(--space-3);
  }
}
`;

function GuidePreview({report}:{report:ResearchReportOut}) {
  const preview = report.summary?.trim() || report.key_points?.map(point=>point.trim()).filter(Boolean).join(' · ');
  return <div className="report-preview">{preview?<><b>目录导读</b> {preview}</>:'暂无导读'}</div>;
}

function directorySource(source?:string|null) {
  switch(source?.trim()) {
    case 'eastmoney': return '东方财富';
    case 'tushare_report_rc': return 'Tushare 盈利预测目录';
    default: return '未知';
  }
}

/** 评级 → ThemeTag variant（审计 P1：弃用 antd 预设色 Tag，全部走 token） */
const RATING_VARIANT: Record<string, 'rise' | 'warning' | 'neutral' | 'accent' | 'fall'> = {
  买入: 'rise',
  增持: 'warning',
  中性: 'neutral',
  减持: 'accent',
  卖出: 'fall',
};

function ratingVariant(r: string | null | undefined) {
  return (r && RATING_VARIANT[r]) || 'neutral';
}

function validPdfLink(value: string | undefined | null): value is string {
  if (!value) return false;
  try {
    const url = new URL(value);
    return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password;
  } catch {
    return false;
  }
}

function formatPrice(v: number | null | undefined): string {
  if (v === null || v === undefined) return NULL_PLACEHOLDER;
  return v.toFixed(2);
}

export default function ResearchReports() {
  const isMobile = useIsMobile();
  const isAdmin = useAuthStore(s => s.user?.role === 'admin');
  const [params] = useSearchParams();
  const [search, setSearch] = useState(() => params.get('symbol')?.trim().slice(0, 32) || '');
  const [industry, setIndustry] = useState<string | undefined>();
  const [orgName, setOrgName] = useState<string | undefined>();
  const [rating, setRating] = useState<string | undefined>();
  const [hasSummary, setHasSummary] = useState<'all' | 'yes' | 'no'>('all');
  const [page, setPage] = useState(1);
  const [pageSize] = useState(20);
  // 受控排序（审计 P1）：API 已支持 sort_by/sort_dir，表头 sorter 直接
  // 驱动服务端排序，避免客户端只排当前页的假象。
  const [sortBy, setSortBy] = useState<'publish_date' | 'target_price'>('publish_date');
  const [sortDir, setSortDir] = useState<'asc' | 'desc'>('desc');
  const [detailId, setDetailId] = useState<number | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  /* Apple "Spatial consistency": capture the row position so the
     detail modal scales out from the row that opened it. */
  const [detailAnchor, setDetailAnchor] = useState<{ x: number; y: number } | null>(null);
  const debouncedSearch = useDebounce(search, 300);

  const listParams = useMemo(
    () => ({
      page,
      page_size: pageSize,
      ts_code: debouncedSearch || undefined,
      industry,
      org_name: orgName,
      rating,
      sort_by: sortBy,
      sort_dir: sortDir,
      has_summary: hasSummary === 'all' ? undefined : hasSummary === 'yes',
    }),
    [page, pageSize, debouncedSearch, industry, orgName, rating, sortBy, sortDir, hasSummary],
  );

  // 解构 isError：接口失败时显示错误态（带重试），不能落入假空态（审计 P1）。
  const { data, isLoading, isError, refetch, dataUpdatedAt, isFetching } = useResearchReportList(listParams);
  const { data: facets } = useResearchReportFacets();
  const { data: detail, isLoading: detailLoading, isError:detailFailed, refetch:retryDetail } = useResearchReportDetail(detailId);
  const refreshMutation = useRefreshResearchReports();
  const summarizeMutation = useSummarizeResearchReport();

  const handleReset = () => {
    setSearch('');
    setIndustry(undefined);
    setOrgName(undefined);
    setRating(undefined);
    setHasSummary('all');
    setPage(1);
  };

  const handleOpenDetail = (id: number, anchorEl?: HTMLElement | null) => {
    if (anchorEl) {
      const rect = anchorEl.getBoundingClientRect();
      setDetailAnchor({
        x: rect.left + rect.width / 2,
        y: rect.top + rect.height / 2,
      });
    } else {
      setDetailAnchor(null);
    }
    setDetailId(id);
    setDetailOpen(true);
  };

  const handleCloseDetail = () => {
    setDetailOpen(false);
    setDetailId(null);
    setDetailAnchor(null);
  };

  const handleRefresh = async () => {
    try {
      const res = await refreshMutation.mutateAsync();
      const count = `新增或更新 ${res.records} 条记录`;
      if (res.status === 'partial') message.warning(`部分标的采集失败，${count}。`);
      else message.success(`采集完成，${count}。`);
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? '刷新失败';
      message.error(detail);
    }
  };

  const handleSummarize = async (id: number) => {
    try {
      const res = await summarizeMutation.mutateAsync(id);
      if (res.summary) {
        message.success('目录导读已就绪');
      } else {
        message.info('未生成有效目录导读。');
      }
    } catch (err: unknown) {
      const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? '生成导读失败';
      message.error(detail);
    }
  };

  // 受控服务端排序：表头点击 → sortBy/sortDir → 重新查询（整表排序，
  // 非当前页客户端重排）。onChange 在分页变化时也会触发，需守卫 no-op。
  const handleTableChange: TableProps<ResearchReportOut>['onChange'] = (
    _pagination,
    _filters,
    sorter,
  ) => {
    const s = Array.isArray(sorter) ? sorter[0] : sorter;
    const field = s?.field === 'target_price' ? 'target_price' : 'publish_date';
    const dir = s?.order === 'ascend' ? 'asc' : 'desc';
    if (field === sortBy && dir === sortDir) return;
    setSortBy(field);
    setSortDir(dir);
    setPage(1);
  };

  const sortOrderFor = (field: 'publish_date' | 'target_price') =>
    sortBy === field ? (sortDir === 'asc' ? ('ascend' as const) : ('descend' as const)) : null;

  const items = data?.items ?? [];
  const index = items.findIndex(item => item.id === detailId);
  const heading = useRef<HTMLDivElement>(null);
  const turnTo = (id: number) => {
    const wrap = heading.current?.closest('.research-reports-detail-modal-wrap');
    if (wrap) wrap.scrollTop = 0;
    heading.current?.focus({preventScroll: true});
    setDetailId(id);
  };
  const previous = items[index - 1];
  const next = index >= 0 ? items[index + 1] : undefined;
  const showLegacyPrice = sortBy === 'target_price' || items.some(item => item.target_price != null);
  const columns = [
    {
      title: '研报与标的',
      dataIndex: 'title', width: '30%',
      render: (v: string, record: ResearchReportOut) => (
        <>
          <Button
            type="link"
            size="small"
            onClick={(e) => {
              e.stopPropagation();
              handleOpenDetail(record.id, e.currentTarget);
            }}
            className="ad-text-left research-reports-title"
          >
            {v}
          </Button>
          <div className="research-reports-meta">
            <span className="tabular-nums">{record.ts_code}</span>
            <span>{record.name}</span>
            {record.industry && <span>{record.industry}</span>}
          </div>
        </>
      ),
    },
    {
      title: '机构', dataIndex: 'org_name', width: 116,
      render: (org:string) => org || NULL_PLACEHOLDER,
    },
    {
      title: '评级', dataIndex: 'rating', width: 96,
      render: (rating:string) => rating?<ThemeTag variant={ratingVariant(rating)}>{rating}</ThemeTag>:NULL_PLACEHOLDER,
    },
    {
      title: '内容预览', key: 'guide',
      render: (_:unknown, record:ResearchReportOut) => <GuidePreview report={record}/>,
    },
    {
      title: <span title="研报目录的采集渠道，机构列为发布者。是否有原件请查看详情。">获取来源</span>,
      dataIndex: 'source', width: 116,
      render: (source:string) => <span className="report-directory">{directorySource(source)}</span>,
    },
    {
      title: '发布日期',
      dataIndex: 'publish_date',
      width: 120,
      sorter: true,
      sortOrder: sortOrderFor('publish_date'),
      render: (v: string) => (
        <span className="tabular-nums">{v ?? NULL_PLACEHOLDER}</span>
      ),
    },
    ...(showLegacyPrice ? [{
      title: '目标价（未核验）',
      dataIndex: 'target_price',
      width: 155,
      align: 'right' as const,
      sorter: true,
      sortOrder: sortOrderFor('target_price'),
      render: (v: number | null) => (
        <span className="tabular-nums">{formatPrice(v)}</span>
      ),
    }] : []),
    {
      title: '操作',
      key: 'actions',
      width: 120,
      render: (_: unknown, record: ResearchReportOut) => (
        <Space size="small">
          {validPdfLink(record.pdf_url) ? (
            // 整行 onRow 会开详情弹窗，链接/按钮都要拦冒泡（与代码列对齐）
            <a
              href={record.pdf_url}
              target="_blank"
              rel="noreferrer"
              onClick={(e) => e.stopPropagation()}
            >
              PDF
            </a>
          ) : null}
          <Button
            type="link"
            size="small"
            onClick={(e) => {
              e.stopPropagation();
              handleOpenDetail(record.id, e.currentTarget);
            }}
          >
            {record.summary ? '看导读' : '详情'}
          </Button>
        </Space>
      ),
    },
  ];

  const total = data?.total ?? 0;

  // 筛选控件（桌面 FilterToolbar / 移动端 FilterSheetButton 共用，
  // 保持 JSX 元素形式以保住焦点 — 模板参照 News/index.tsx）。
  const filterControls = (
    <>
      <Input
        placeholder="搜索证券代码"
        allowClear
        prefix={<SearchOutlined />}
        value={search}
        onChange={(e) => {
          setSearch(e.target.value);
          setPage(1);
        }}
        aria-label="搜索证券代码"
        className="ad-w-full"
      />
      <Select
        aria-label="行业" placeholder="行业"
        allowClear
        value={industry}
        onChange={(v) => {
          setIndustry(v);
          setPage(1);
        }}
        options={(facets?.industries ?? []).map((i) => ({ label: i, value: i }))}
        className="ad-w-full"
      />
      <Select
        aria-label="机构" placeholder="机构"
        allowClear
        value={orgName}
        onChange={(v) => {
          setOrgName(v);
          setPage(1);
        }}
        options={(facets?.orgs ?? []).map((o) => ({ label: o, value: o }))}
        className="ad-w-full"
      />
      <Select
        aria-label="评级" placeholder="评级"
        allowClear
        value={rating}
        onChange={(v) => {
          setRating(v);
          setPage(1);
        }}
        options={(facets?.ratings ?? []).map((r) => ({ label: r, value: r }))}
        className="ad-w-full"
      />
      <Select
        aria-label="目录导读状态"
        value={hasSummary}
        onChange={(v) => {
          setHasSummary(v);
          setPage(1);
        }}
        options={[
          { label: '全部', value: 'all' },
          { label: '已有导读', value: 'yes' },
          { label: '未生成', value: 'no' },
        ]}
        className="ad-w-full"
      />
    </>
  );

  // 移动端「筛选」按钮角标：非默认筛选条件个数。
  const activeFilterCount =
    (search.trim() ? 1 : 0) +
    (industry ? 1 : 0) +
    (orgName ? 1 : 0) +
    (rating ? 1 : 0) +
    (hasSummary !== 'all' ? 1 : 0);

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <style>{RESEARCH_REPORTS_PAGE_STYLE}</style>
      <PageHeader
        eyebrow="研究"
        title="券商研报"
        description="按发布日期和机构查找研报。AI 导读依据目录信息，投资观点与估值请核对原文。"
        extra={
          <Space size="small" wrap>
            <LastUpdated prefix="列表读取于" at={dataUpdatedAt} loading={isFetching} />
            <Button icon={<ReloadOutlined />} loading={isFetching} onClick={() => void refetch()}>
              刷新列表
            </Button>
            {isAdmin && (
              <Popconfirm
                title="启动券商研报采集？"
                description="将向上游请求当日轮值的最多 200 只标的，范围与当前筛选无关。"
                okText="开始采集"
                cancelText="取消"
                onConfirm={handleRefresh}
              >
                <Button loading={refreshMutation.isPending}>手动采集</Button>
              </Popconfirm>
            )}
          </Space>
        }
      />

      {isMobile ? (
        /* C4（2026-08-03）：移动端筛选条迁 FilterSheetButton，原横向滚动
           迷你条下线（双月 RangePicker / 多 Select 在窄屏超视口）。 */
        <div className="mobile-filter-bar">
          <FilterSheetButton
            activeCount={activeFilterCount}
            onReset={handleReset}
          >
            {filterControls}
          </FilterSheetButton>
          <span className="mobile-filter-bar__meta">
            共 {total.toLocaleString()} 条
          </span>
        </div>
      ) : (
        /* 审计 P1：total 用服务端 total，而非当前页 items.length（翻页后
           计数不再跳变）；rating 筛选已服务端化，原恒等死过滤同步删除。 */
        <FilterToolbar total={total} className="research-reports__filters">
          {filterControls}
          <Button onClick={handleReset}>重置</Button>
        </FilterToolbar>
      )}

        <ResearchLinks symbol={debouncedSearch} omit="券商研报" />
        {items.length>0 && <div className="rf-strip">
          <span>本页机构 <b>{new Set(items.map(i=>i.org_name).filter(Boolean)).size}</b></span>
          <span>涉及标的 <b>{new Set(items.map(i=>i.ts_code).filter(Boolean)).size}</b></span>
          <span>本页最新发布 <b>{items.map(i=>i.publish_date).filter(Boolean).sort().pop() || '—'}</b></span>
        </div>}
      <Panel variant="default" padding="none">
        {isLoading ? (
          <LoadingBlock size="lg" />
        ) : isError ? (
          <ErrorState
            description="研报列表加载失败，请稍后重试"
            onRetry={() => refetch()}
          />
        ) : items.length === 0 ? (
          <EmptyState
            icon={<FileTextOutlined />}
            title="暂无符合条件的研报"
            description="尝试调整筛选条件或刷新数据"
          />
        ) : isMobile ? (
          /* Mobile: hairline row-list; row click opens the same detail
             modal (with the row-anchored spring) as desktop rows. */
          <>
            <div className="row-list">
              {items.map((it) => (
                <div
                  key={it.id}
                  {...clickableRow(
                    (e) =>
                      handleOpenDetail(
                        it.id,
                        (e.currentTarget as HTMLElement | null) ?? null,
                      ),
                    { role: 'button' },
                  )}
                  className="hairline-row hairline-row--clickable research-reports-mrow"
                >
                  <div className="research-reports-mrow__main">
                    <div className="research-reports-mrow__title">{it.title}</div>
                    <div className="research-reports-mrow__meta">
                      <span className="tabular-nums">{it.ts_code}</span>
                      <span>{it.name}</span>
                      <span>{it.org_name}</span>
                      <span>获取来源 · {directorySource(it.source)}</span>
                      <span className="tabular-nums">{it.publish_date ?? NULL_PLACEHOLDER}</span>
                    </div>
                    <GuidePreview report={it}/>
                  </div>
                  <div className="research-reports-mrow__side">
                    {it.rating ? <ThemeTag variant={ratingVariant(it.rating)}>{it.rating}</ThemeTag> : null}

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
              className="research-reports__pagination"
            />
          </>
        ) : (
          <div className="ad-table-scroll ad-table-sticky">
            <Table
              dataSource={items}
              sortDirections={["descend","ascend","descend"]}
              tableLayout="fixed" scroll={{ x: showLegacyPrice ? 1320 : 1140 }}
              columns={columns}
              rowKey="id"
              rowClassName={() => 'research-reports-row'}
              onChange={handleTableChange}
              pagination={{
                current: page,
                pageSize,
                total,
                onChange: setPage,
                showSizeChanger: false,
                showTotal: (t) => `共 ${t} 条`,
              }}
              onRow={(record) => clickableRow((e) =>
                handleOpenDetail(
                  record.id,
                  (e.currentTarget as HTMLElement | null) ?? null,
                ),
              )}
            />
          </div>
        )}
      </Panel>

      <Modal
        open={detailOpen}
        title={<div className="sellside-title" ref={heading} tabIndex={-1} aria-live="polite">{detail?.title ?? '研报详情'}</div>}
        onCancel={handleCloseDetail}
        afterClose={() => setDetailAnchor(null)}
        width={isMobile ? '100%' : 820}
        className="research-reports-detail-modal"
        wrapClassName="research-reports-detail-modal-wrap"
        style={
          detailAnchor
            ? ({
                ['--modal-origin-x' as string]: `${detailAnchor.x}px`,
                ['--modal-origin-y' as string]: `${detailAnchor.y}px`,
              } as CSSProperties)
            : undefined
        }
        footer={[
          index >= 0 && <nav key="turn" className="sellside-turn" aria-label="本页研报">
            <Button disabled={!previous} onClick={() => previous && turnTo(previous.id)}>上一篇</Button>
            <span>本页 {index + 1} / {items.length}</span>
            <Button disabled={!next} onClick={() => next && turnTo(next.id)}>下一篇</Button>
          </nav>,
          detail && !detail.summary && !detail.key_points?.length ? (
            <Button
              key="summarize"
              type="primary"
              icon={<ThunderboltOutlined />}
              loading={summarizeMutation.isPending && summarizeMutation.variables === detail.id}
              onClick={() => handleSummarize(detail.id)}
            >
              生成目录导读
            </Button>
          ) : null,
          <Button key="close" onClick={handleCloseDetail}>
            关闭
          </Button>,
        ].filter(Boolean)}
      >
        {detailFailed ? <Retry label="研报详情" onRetry={retryDetail} /> : detailLoading || !detail ? (
          <LoadingBlock size="sm" />
        ) : (
          <article key={detail.id} className="sellside-reader">
            <header className="sellside-byline">
              <strong>{detail.org_name || '机构未提供'}</strong>
              <time>{detail.publish_date}</time>
              <span>{detail.name} · {detail.ts_code}</span>
              {detail.industry && <span>{detail.industry}</span>}
              {detail.rating && <ThemeTag variant={ratingVariant(detail.rating)}>{detail.rating}</ThemeTag>}
            </header>
            <div className="sellside-actions">
              {validPdfLink(detail.pdf_url) ? (
                <Button type="primary" href={detail.pdf_url} target="_blank" rel="noopener noreferrer">
                  打开研报原文 ↗
                </Button>
              ) : <strong>暂无可用原文链接</strong>}
              <span>获取来源 · {directorySource(detail.source)}（研报目录）</span>
            </div>
            {/^[0-9]{6}\.(SH|SZ)$/.test(detail.ts_code) && <div className="sellside-actions">
              <Link to={'/cninfo-reports?symbol='+encodeURIComponent(detail.ts_code)}>对照公司披露 →</Link>
              <Link to={'/instruments/'+encodeURIComponent(detail.ts_code)}>查看标的与行情 →</Link>
            </div>}
            {detailOpen && <PrivateCopy reportId={detail.id}/>}
            <section>
              <h3>AI 目录导读</h3>
              {detail.summary && <p>{detail.summary}</p>}
              {!!detail.key_points?.length && <ol>
                {detail.key_points.map((point, i) => <li key={i}>{point}</li>)}
              </ol>}
              <small>{detail.summary || detail.key_points?.length
                ? '导读与要点未经原文核验，请勿直接引用为券商观点。'
                : '暂无导读。生成时仅使用标题、机构和评级等目录信息，不读取 PDF 正文。'}</small>
            </section>
            {(detail.target_price != null || detail.current_price_at_publish != null) &&
              <dl className="sellside-byline">
                {detail.target_price != null && <><dt>历史目标价（未核验）</dt><dd>{formatPrice(detail.target_price)}</dd></>}
                {detail.current_price_at_publish != null && <><dt>发布时价格</dt><dd>{formatPrice(detail.current_price_at_publish)}</dd></>}
              </dl>}
            <LocalPdf />
            <ResearchLinks symbol={detail.ts_code} omit="券商研报" separate />
          </article>
        )}
      </Modal>
    </PageShell>
  );
}
