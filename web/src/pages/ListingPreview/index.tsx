import { useState } from 'react';
import {
  Segmented, Table, Input, Select, DatePicker, Button, Space, Tag, message, Row, Col, List,
} from 'antd';
import { SearchOutlined, ReloadOutlined, CalendarOutlined, FileTextOutlined } from '@ant-design/icons';
import dayjs, { type Dayjs } from 'dayjs';
import { useNavigate } from 'react-router-dom';
import PageShell from '@/components/PageShell';
import Panel from '@/components/Panel';
import LoadingBlock from '@/components/LoadingBlock';
import { FilterSheetButton } from '@/components/BottomSheet';
import MarketSummary from '@/components/MarketSummary';
import ErrorState from '@/components/ErrorState';
import { useMarketQuery } from '@/hooks/useMarketQuery';
import { useAuthStore } from '@/stores/auth';
import { ipoFunds, listingPhase, shanghaiDate } from '@/utils/market';
import { formatDateTimeCompact } from '@/utils/datetime';
import PageHeader from '@/components/PageHeader';

import EmptyState from '@/components/EmptyState';
import HelpTrigger from '@/components/HelpTrigger';
import ThemeTag from '@/components/ThemeTag';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import LastUpdated from '@/components/LastUpdated';
import {
  useListingEventList,
  useListingEventFacets,
  useListingEventDetail,
  useRefreshListingEvents,
} from '@/api/listingEvents';
import { useAIHelp } from '@/hooks/useAIHelp';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { clickableRow, clickableProps } from '@/utils/a11y';
import { buildListingPreviewContext } from '@/utils/helpContext';
import { getQuickQuestions } from '@/utils/helpPrompts';
import type { ListingEvent, ListingStatus } from '@/types/listingEvent';
import { STATUS_LABEL } from '@/types/listingEvent';
import { useDebounce } from '@/hooks/useDebounce';
import './styles.css';
import ListingEventDetailModal from './DetailModal';

/**
 * Apple Design fixes scoped to this page (page styles.css is owned by
 * another workstream): rows open a detail modal on click, so they need
 * 1. an affordance cursor, and
 * 2. pointer-down feedback (:active highlight on touch-down, not
 *    release) per Apple's Response principle.
 * Reduced-motion users get no transition at all.
 */
const LISTING_PAGE_STYLE = `
.listing-preview-row {
  cursor: pointer;
  transition: background var(--transition-fast, 150ms ease);
}
.listing-preview-row:active {
  background: var(--bg-active) !important;
}
/* Apple "Spatial consistency": the detail modal scales out from the
   row that opened it. The transform-origin is set inline via the
   modal's wrap style, scoped to the listing-preview dialog so other
   pages' modals are not affected. */
.ant-modal.listing-preview-detail-modal .ant-modal-content {
  transform-origin: var(--listing-modal-origin-x, 50%) var(--listing-modal-origin-y, 50%);
  animation: listing-preview-modal-spring var(--transition-spring) both;
}
@keyframes listing-preview-modal-spring {
  from { opacity: 0.4; transform: scale(0.94); }
  to   { opacity: 1;   transform: scale(1); }
}
@media (prefers-reduced-motion: reduce) {
  .listing-preview-row { transition: none; }
  .ant-modal.listing-preview-detail-modal .ant-modal-content {
    animation: none;
    transform: none;
  }
}
`;

const formatDate = (v: string | null | undefined): string => v ?? '-';

const formatPrice = (v: number | null | undefined): string => {
  if (v == null || v === 0) return '—';
  return v.toFixed(2);
};

const formatPe = (v: number | null | undefined): string => {
  if (v == null || v === 0) return '—';
  return `${v.toFixed(2)} 倍`;
};

export default function ListingPreview() {
  const { open } = useAIHelp();
  const navigate = useNavigate();
  /* 2026-07-29 mobile feed-ification: ≤767px swaps the wide table for
     hairline feed rows (Direction A, same pattern as InstrumentList). */
  const isMobile = useIsMobile();
  const { params, choice, positive, update } = useMarketQuery();
  const isAdmin = useAuthStore(s => s.user?.role === 'admin');
  const today = shanghaiDate();
  const search = params.get('q') ?? '';
  const multi = (key: string) => params.get(key)?.split(',').filter(Boolean) ?? [];
  const statuses = multi('status').filter((v): v is ListingStatus => Object.prototype.hasOwnProperty.call(STATUS_LABEL, v));
  const boards = multi('board');
  const markets = multi('market');
  const industry = params.get('industry') || undefined;
  const dateRange = ['from', 'to'].map(key => {
    const value = params.get(key);
    return value && dayjs(value).format('YYYY-MM-DD') === value ? dayjs(value) : null;
  }) as [Dayjs | null, Dayjs | null];
  const field = choice('field', ['issue_date', 'list_date'], 'issue_date');
  const dir = choice('dir', ['desc', 'asc'], 'desc');
  const page = positive('page');
  const pageSize = 20;
  const setPage = (value: number) => update({ page: value });
  const filter = (fields: Record<string, string | undefined>) => update({ ...fields, page: null });
  const detailId = positive('event', 0, Number.MAX_SAFE_INTEGER) || null;
  /* Anchor for the detail modal (Apple "Spatial consistency") — the
     modal scales out from the row that opened it instead of popping
     in centered. The transform-origin is also passed to <Modal>
     via modalStyles below. */
  const [detailAnchor, setDetailAnchor] = useState<{ x: number; y: number } | null>(null);
  /* Apple "Response": do not refetch the list on every keystroke —
     debounce the typed value (300ms) before it reaches the query. */
  const debouncedSearch = useDebounce(search, 300);

  const { data, isLoading, refetch, dataUpdatedAt, isFetching, isError } = useListingEventList({
    page, page_size: pageSize, boards, markets, statuses, industry,
    start_date: dateRange[0]?.format('YYYY-MM-DD'),
    end_date: dateRange[1]?.format('YYYY-MM-DD'),
    date_field: field, sort_by: field, sort_dir: dir,
    q: debouncedSearch || undefined,
  });
  const { data: facets } = useListingEventFacets();
  const { data: detail, isLoading: detailLoading, isError: detailError, refetch: retryDetail } = useListingEventDetail(detailId);
  const refreshMutation = useRefreshListingEvents();

  const handleReset = () => update({
    q: null, status: null, board: null, market: null, industry: null,
    from: null, to: null, field: null, dir: null, page: null,
  });

  const handleOpenDetail = (id: number, anchorEl?: HTMLElement | null) => {
    if (anchorEl) {
      const rect = anchorEl.getBoundingClientRect();
      // transform-origin is given in viewport units; the modal root
      // covers the whole window so we forward raw client coordinates.
      setDetailAnchor({
        x: rect.left + rect.width / 2,
        y: rect.top + rect.height / 2,
      });
    } else {
      setDetailAnchor(null);
    }
    update({ event: id });
  };

  const handleCloseDetail = () => {
    update({ event: null });
    setDetailAnchor(null);
  };

  const handleRefresh = async () => {
    try {
      const res = await refreshMutation.mutateAsync();
      message.success(`刷新成功：写入 ${res.records} 条记录`);
      refetch();
    } catch (err: any) {
      const detail = err?.response?.data?.detail ?? '刷新失败';
      message.error(detail);
    }
  };

  const handleOpenHelp = () => {
    open({
      pageType: 'listing_preview',
      pageTitle: '上市预告',
      contextData: buildListingPreviewContext({
        items: data?.items ?? [],
        total: data?.total ?? 0,
        filters: { statuses, boards, markets, industry, dateRange, search },
      }),
      quickQuestions: getQuickQuestions('listing_preview'),
    });
  };

  const rowSize = 'small';
  const tableWrapClass = 'ad-table-scroll ad-table-sticky';

  const columns = [
    {
      title: '证券代码',
      dataIndex: 'ts_code',
      width: 110,
      render: (v: string, record: ListingEvent) => !record.instrument_available ? <InstrumentCodeTag variant="static" code={v} /> : (
        /* 平台统一语义：点代码 = 跳标的详情；上市预告弹窗入口交给整行点击。
           stopPropagation 防止冒泡到 onRow 打开弹窗。 */
        <span
          className="instrument-code-tag--clickable"
          {...clickableProps(
            (e) => {
              e.stopPropagation();
              navigate(`/instruments/${encodeURIComponent(v)}`, { state: {fromList:'/listing-preview'} });
            },
            { role: 'link' },
          )}
        >
          <InstrumentCodeTag code={v} />
        </span>
      ),
    },
    {
      title: '简称',
      dataIndex: 'name',
      width: 93,
    },
    {
      title: '日程',
      width: 110,
      render: (_: unknown, item: ListingEvent) => <Tag>{listingPhase(item, today)}</Tag>,
    },
    {
      title: '发行日期',
      dataIndex: 'issue_date',
      width: 120,
      render: formatDate,
    },
    {
      title: '上市日期',
      dataIndex: 'list_date',
      width: 122,
      render: (v: string | null, item: ListingEvent) => v ? v + (item.list_date_source === 'stock_basic' ? ' *' : '') : '待核',
    },
    {
      title: '发行价 (元)',
      align: 'right' as const,
      dataIndex: 'issue_price',
      width: 80,
      render: (v: number | null) => (
        <span className="tabular-nums">{formatPrice(v)}</span>
      ),
    },
    {
      title: '发行市盈率',
      align: 'right' as const,
      dataIndex: 'pe_ratio',
      width: 90,
      render: (v: number | null) => (
        <span className="tabular-nums">{formatPe(v)}</span>
      ),
    },
    {
      title: '募集资金',
      align: 'right' as const,
      dataIndex: 'funds_raised',
      width: 110,
      render: (v: number | null) => (
        <span className="tabular-nums">{ipoFunds(v)}</span>
      ),
    },
    {
      title: '板块',
      dataIndex: 'board',
      width: 90,
      render: (v: string | null) => (v ? <ThemeTag>{v}</ThemeTag> : '-'),
    },
    {
      title: '行业',
      dataIndex: 'industry',
      width: 120,
      render: (v: string | null) => v ?? '-',
    },
    {
      title: '保荐机构',
      dataIndex: 'sponsor',
      width: 180,
      ellipsis: true,
      render: (v: string | null) => v ?? '-',
    },
  ];

  const items = data?.items ?? [];
  const total = data?.total ?? 0;

  const latest = items.flatMap(i => i.fetched_at ? [i.fetched_at] : []).sort().pop();
  const activeFilters = [...boards, ...markets, ...statuses.map(s => '入库标记 ' + STATUS_LABEL[s]), industry,
    params.get('from') && '起 ' + params.get('from'), params.get('to') && '止 ' + params.get('to')].filter(Boolean);
  const activeCount = activeFilters.length;
  const filters = (
        <Row gutter={[12, 8]} className="ad-w-full ad-mb-3">
          <Col xs={12} md={6} lg={4}>
            <Select
              mode="multiple"
              placeholder="入库状态"
              allowClear
              className="ad-w-full"
              value={statuses}
              onChange={v => filter({ status: v.join(',') })}
              options={(['upcoming', 'subscribing', 'listed', 'unknown'] as ListingStatus[]).map((s) => ({
                label: '入库标记 · ' + STATUS_LABEL[s],
                value: s,
              }))}
            />
          </Col>
          <Col xs={12} md={6} lg={4}>
            <Select
              mode="multiple"
              placeholder="板块"
              allowClear
              className="ad-w-full"
              value={boards}
              onChange={v => filter({ board: v.join(',') })}
              options={(facets?.boards ?? []).map((b) => ({ label: b, value: b }))}
            />
          </Col>
          <Col xs={12} md={6} lg={4}>
            <Select
              mode="multiple"
              placeholder="交易所"
              allowClear
              className="ad-w-full"
              value={markets}
              onChange={v => filter({ market: v.join(',') })}
              options={(facets?.markets ?? []).map((m) => ({ label: m, value: m }))}
            />
          </Col>
          <Col xs={12} md={6} lg={4}>
            <Select
              placeholder="行业"
              allowClear
              className="ad-w-full"
              value={industry}
              onChange={v => filter({ industry: v })}
              options={(facets?.industries ?? []).map((i) => ({ label: i, value: i }))}
            />
          </Col>
          <Col xs={24} lg={8}>
            <DatePicker.RangePicker
              value={dateRange as [Dayjs, Dayjs] | null}
              onChange={v => filter({ from: v?.[0]?.format('YYYY-MM-DD'), to: v?.[1]?.format('YYYY-MM-DD') })}
              allowEmpty={[true, true]}
              placeholder={field === 'list_date' ? ['上市起始', '上市截止'] : ['发行起始', '发行截止']}
              suffixIcon={<CalendarOutlined />}
              className="ad-w-full"
            />
          </Col>
        </Row>
  );

  return (
    <PageShell maxWidth="wide">
      <style>{LISTING_PAGE_STYLE}</style>
      <PageHeader
        eyebrow="新股"
        title="上市预告"
        description="按发行或上市日期查找 A 股新股，核对申购条款与来源。"
        extra={
          <Space size="middle">
            <LastUpdated at={dataUpdatedAt} loading={isFetching && !data} />
            <HelpTrigger tooltip="AI 解读上市预告数据" onClick={handleOpenHelp} />
            <Button
              icon={<ReloadOutlined />}
              loading={isAdmin ? refreshMutation.isPending : isFetching}
              onClick={isAdmin ? handleRefresh : () => void refetch()}
            >
              {isAdmin ? '同步来源' : '刷新'}
            </Button>
          </Space>
        }
      />

      {data && <MarketSummary items={[
        { label: '匹配事件', value: total, hint: `本页 ${items.length} 条` },
        { label: '本页已提供上市日', value: `${items.filter(i => i.list_date).length} / ${items.length}` },
        { label: '本页来源', value: [...new Set(items.map(i => i.source))].join(' · ') || '—' },
        { label: '本页最近采集', value: latest ? formatDateTimeCompact(latest) : '—' },
      ]} note="* 上市日由同代码同名的 A 股主数据补充。入库标记可能滞后，零值发行条款待核。"/>}
      <div className="market-tools">
        <Input aria-label="代码或简称" placeholder="搜索代码或简称" allowClear prefix={<SearchOutlined />}
          value={search} onChange={e => filter({ q: e.target.value })} />
        <Segmented value={field} options={[{label:'发行日', value:'issue_date'}, {label:'上市日', value:'list_date'}]}
          onChange={v => filter({field:v})} />
        <Segmented value={dir} options={[{label:'日期降序', value:'desc'}, {label:'日期升序', value:'asc'}]}
          onChange={v => filter({dir:v})} />
        <Button type={params.get('from') === today ? 'primary' : 'default'}
          onClick={() => filter({ from: today, to: undefined, dir:'asc' })}>今日起</Button>
        {isMobile && <FilterSheetButton onReset={handleReset} activeCount={activeCount}>{filters}</FilterSheetButton>}
        {(!isMobile || search || activeCount > 0 || field !== 'issue_date' || dir !== 'desc') && <Button onClick={handleReset}>重置</Button>}
      </div>
      {!isMobile && filters}
      {isMobile && activeCount > 0 && <p className="market-note">{activeFilters.join(' · ')}</p>}

      <Panel variant="default" padding="none" className="listing-table-panel">
        {isError ? <ErrorState title="上市事件读取失败" onRetry={() => void refetch()} /> : isLoading ? (
          <LoadingBlock size="lg" />
        ) : items.length === 0 ? (
          <div className="ad-p-5">
            <EmptyState
              icon={<FileTextOutlined />}
              title="暂无符合条件的上市预告数据"
              description="尝试调整筛选条件或刷新数据"
            />
          </div>
        ) : isMobile ? (
          /* Mobile (≤767px): hairline feed rows — name+code / board·industry /
             date+status. The full field set stays one tap away in the
             detail modal. */
          <List
            className="ad-list-compact listing-mobile-feed"
            dataSource={items}
            renderItem={(item: ListingEvent) => (
              <div
                role="button"
                tabIndex={0}
                aria-label={`查看 ${item.name} 上市详情`}
                onClick={(e) =>
                  handleOpenDetail(
                    item.id,
                    (e.currentTarget as HTMLElement | null) ?? null,
                  )
                }
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    handleOpenDetail(
                      item.id,
                      (e.currentTarget as HTMLElement | null) ?? null,
                    );
                  }
                }}
                className="mobile-list-item"
              >
                <div className="mobile-list-item__row">
                  <div className="mobile-list-item__main">
                    <span className="listing-mobile-feed__name">{item.name}</span>
                    <span className="mobile-list-item__meta tabular-nums listing-mobile-feed__code">
                      {item.ts_code}
                    </span>
                  </div>
                  <div className="mobile-list-item__metrics">
                    <span className="tabular-nums mobile-list-item__value listing-mobile-feed__date">
                      {field === 'issue_date' ? '发行 ' + formatDate(item.issue_date) : '上市 ' + formatDate(item.list_date) + (item.list_date_source === 'stock_basic' ? ' *' : '')}
                    </span>
                    <Tag>{listingPhase(item, today)}</Tag>
                  </div>
                </div>
                <div className="mobile-list-item__tags">
                  {item.board && <ThemeTag>{item.board}</ThemeTag>}
                  {item.industry && (
                    <span className="mobile-list-item__meta">{item.industry}</span>
                  )}
                  {item.issue_price != null && item.issue_price > 0 && (
                    <span className="mobile-list-item__meta tabular-nums">
                      发行价 {formatPrice(item.issue_price)}
                    </span>
                  )}
                  {item.funds_raised != null && item.funds_raised > 0 && (
                    <span className="mobile-list-item__meta tabular-nums">
                      募资 {ipoFunds(item.funds_raised)}
                    </span>
                  )}
                </div>
              </div>
            )}
            pagination={{
              current: page,
              pageSize,
              total,
              onChange: setPage,
              showSizeChanger: false,
              className: 'mobile-list-pagination',
            }}
          />
        ) : (
          <div className={tableWrapClass}>
            <Table
              dataSource={items}
              columns={columns}
              rowKey="id"
              size={rowSize as any}
              scroll={{ x: 'max-content' }}
              rowClassName={() => 'listing-preview-row'}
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

      <ListingEventDetailModal
        open={detailId != null}
        onRetry={detailError ? () => void retryDetail() : undefined}
        loading={detailLoading}
        event={detail ?? null}
        anchor={detailAnchor}
        onClose={handleCloseDetail}
      />
    </PageShell>
  );
}
