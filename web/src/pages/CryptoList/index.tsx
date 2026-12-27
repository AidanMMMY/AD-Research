import { formatCryptoPrice, quoteTimeUtc as formatUtc } from '@/utils/cryptoQuote';
import { useMarketQuery } from '@/hooks/useMarketQuery';
import MarketSummary from '@/components/MarketSummary';
import { breadth, numericOrder } from '@/utils/market';
import './styles.css';

import { useMemo, useState, type ReactNode } from 'react';
import { useNavigate } from 'react-router-dom';
import { Table, Input, Select, List, Button } from 'antd';
import { SearchOutlined } from '@ant-design/icons';
import { useCryptoList } from '@/hooks/useCrypto';
import { useCryptoStore } from '@/stores/crypto';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { useDebounce } from '@/hooks/useDebounce';
import { clickableRow } from '@/utils/a11y';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import FilterToolbar from '@/components/FilterToolbar';
import { FilterSheetButton, InstrumentQuickSheet } from '@/components/BottomSheet';
import Panel from '@/components/Panel';
import LoadingBlock from '@/components/LoadingBlock';
import EmptyState from '@/components/EmptyState';
import ErrorState from '@/components/ErrorState';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import ReturnTagPct from '@/components/ReturnTagPct';
import ThemeTag from '@/components/ThemeTag';

/**
 * Apple-style motion layer (scoped to this page):
 * - Response: feedback lands on pointer-down (:active, 0ms), release springs back.
 * - Springs: critically-damped-ish cubic-bezier; transform-only for frame smoothness.
 * - Typography: size-specific tracking (large tight, small loose).
 * - Reduced motion: cross-fade only, transforms disabled.
 */
const ADX_STYLE = `
.adx-crypto-list {
  /* Critically-damped monotonic curve: y2 ≤ 1, no overshoot. */
  --adx-spring: cubic-bezier(0.32, 0.72, 0, 1);
  --adx-ease-out: cubic-bezier(0.22, 0.9, 0.3, 1);
}
.adx-crypto-list .ant-btn,
.adx-crypto-list .mobile-list-item {
  touch-action: manipulation;
  transition: transform 240ms var(--adx-spring), background-color 140ms var(--adx-ease-out);
}
.adx-crypto-list .ant-btn:active,
.adx-crypto-list .mobile-list-item:active {
  transform: scale(0.97);
  background-color: var(--bg-active);
  transition-duration: 0ms;
}
.adx-crypto-list .ant-table-tbody > tr {
  touch-action: manipulation;
  transition: background-color 140ms var(--adx-ease-out);
}
.adx-crypto-list .ant-table-tbody > tr:active {
  background-color: var(--bg-active);
  transition-duration: 0ms;
}
/* Heading typography: keep inverse leading, but skip the negative
   tracking that would compress CJK glyphs (zh/ja/ko). Negative tracking
   is only meaningful for Latin/numeric runs; headings here are mixed
   CJK so we drop it and rely on inverse leading alone. */
.adx-crypto-list h1,
.adx-crypto-list h2,
.adx-crypto-list .ant-typography h1,
.adx-crypto-list .ant-typography h2 {
  line-height: 1.18;
  letter-spacing: normal;
}
.adx-crypto-list .ad-text-xs,
.adx-crypto-list .ad-text-small {
  letter-spacing: 0.01em;
}
@media (prefers-reduced-motion: reduce) {
  .adx-crypto-list *,
  .adx-crypto-list *::before,
  .adx-crypto-list *::after {
    animation-duration: 0.001ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.001ms !important;
    scroll-behavior: auto !important;
  }
  .adx-crypto-list .ant-btn:active,
  .adx-crypto-list .mobile-list-item:active {
    transform: none;
  }
}
`;

function AdxShell({ children }: { children: ReactNode }) {
  return (
    <div className="adx-crypto-list">
      <style>{ADX_STYLE}</style>
      {children}
    </div>
  );
}

const CATEGORIES = [
  'Layer1', 'L2', 'DeFi', 'Exchange', 'Payments',
  'Oracle', 'Storage', 'Meme',
];

const SORT_OPTIONS = [
  { label: '名称', value: 'name' },
  { label: '价格', value: 'price' },
  { label: '24h 涨跌', value: 'change_24h' },
];

export default function CryptoList() {
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const filters = useCryptoStore();
  const {positive, update} = useMarketQuery();
  const page = positive('page');
  const pageSize = positive('size', 50, 100);
  const setPage = (n: number) => update({page: n === 1 ? null : n});
  // P3 (2026-07-29): mobile row taps open the quick-look half-sheet
  // instead of navigating — list scroll position and filters survive.
  const [quickSel, setQuickSel] = useState<{
    code: string;
    name?: string | null;
    name_zh?: string | null;
    price?: number | null;
    change_pct?: number | null;
    change_24h?: number | null;
    volume_24h?: number | null;
    category?: string | null;
    exchange?: string | null;
  } | null>(null);

  // Shorter debounce: 150ms is below the "feels laggy" threshold while
  // still coalescing burst keystrokes into one network request.
  const debouncedSearch = useDebounce(filters.search, 150);

  // 解构 isError / refetch：接口失败时显示错误态（带重试），不能落入
  // 「没有符合条件的币种」假空态（审计 P1，2026-08-03）。
  const { data, isLoading, isError, refetch } = useCryptoList({
    search: debouncedSearch || undefined,
    category: filters.category,
    sort_by: 'name',
    sort_order: 'asc',
    page,
    page_size: pageSize,
  });

  // Client-side optimistic filter: when the user types faster than the
  // debounced fetch returns, hide rows that obviously don't match so the
  // UI reacts within the same frame as the keystroke.
  const visibleItems = useMemo(() => {
    const asc = filters.sortOrder === 'asc';
    const items = [...(data?.items ?? [])].sort((a,b) => {
      if (filters.sortBy === 'name') return (asc ? 1 : -1) * a.name.localeCompare(b.name);
      if (filters.sortBy === 'price') return numericOrder(a.price, b.price, asc);
      return numericOrder(a.change_pct ?? a.change_24h, b.change_pct ?? b.change_24h, asc);
    });
    const live = filters.search.trim();
    if (!live || live === debouncedSearch) return items;
    const needle = live.toUpperCase();
    return items.filter(
      (it) =>
        it.code?.toUpperCase().includes(needle) ||
        it.name?.toUpperCase().includes(needle) ||
        it.name_zh?.includes(live),
    );
  }, [data?.items, filters.search, filters.sortBy, filters.sortOrder, debouncedSearch]);

  const tableWrapClass = 'ad-table-scroll ad-table-sticky';

  const times = visibleItems.flatMap(i =>
    i.price != null && i.last_updated && formatUtc(i.last_updated) ? [i.last_updated] : [],
  ).sort((a, b) => Date.parse(a) - Date.parse(b));
  const inactive = visibleItems.filter(i => i.spot_last_day).length;
  const scope = breadth(visibleItems.map(i => i.change_pct ?? i.change_24h));
  const sortChange = (order: 'asc' | 'desc') => {
    filters.setSort('change_24h', order);
  };
  const columns = [
    {
      title: '代币',
      render: (_: unknown, record: any) => (
        <InstrumentCodeTag code={record.code} name={record.name} name_zh={record.name_zh} />
      ),
    },
    {
      title: '分类',
      dataIndex: 'category',
      render: (v: string) => v ? <ThemeTag>{v}</ThemeTag> : '-',
    },
    {
      title: '价格 (USDT)',
      dataIndex: 'price',
      width: 140,
      // 桌面和移动端使用统一的 USDT 精度，
      // 与移动端行及 InstrumentQuickSheet 口径一致）。
      render: (v: number, row: { spot_last_day?: string | null }) =>
        row.spot_last_day ? <span title={row.spot_last_day + ' · 最后交易日（UTC）'}>交易对已下架</span> :
        v != null ? (
          <span className="tabular-nums mobile-list-item__value">
            {formatCryptoPrice(v)}
          </span>
        ) : (
          '-'
        ),
    },
    {
      title: '24h 涨跌',
      dataIndex: 'change_pct',
      width: 120,
      render: (_: unknown, record: any) => (
        <ReturnTagPct
          value={record.change_pct ?? record.change_24h}
        />
      ),
    },
    {
      title: '24h 量（原币）',
      dataIndex: 'volume_24h',
      width: 140,
      render: (v: number) =>
        v != null ? (
          <span className="tabular-nums mobile-list-item__meta font-mono">
            {v >= 1e9
              ? `${(v / 1e9).toFixed(1)}B`
              : v >= 1e6
                ? `${(v / 1e6).toFixed(1)}M`
                : v >= 1e3
                  ? `${(v / 1e3).toFixed(1)}K`
                  : v.toFixed(0)}
          </span>
        ) : (
          '-'
        ),
    },
  ];

  // Active filter count for the mobile 筛选 badge (a non-default sort
  // counts as one active filter).
  const activeFilterCount =
    (filters.search ? 1 : 0) +
    (filters.category ? 1 : 0) +
    (filters.sortBy !== 'name' || filters.sortOrder !== 'asc' ? 1 : 0);

  // Shared filter form — inside FilterToolbar on desktop, inside the
  // BottomSheet on mobile. Kept as a JSX element so focus survives
  // re-renders.
  const filterControls = (
    <>
      <Input
        placeholder="搜索币种代码或名称"
        allowClear
        prefix={<SearchOutlined className="ad-icon-tertiary" />}
        value={filters.search}
        onChange={(e) => {
          filters.setSearch(e.target.value);
          setPage(1);
        }}
        style={{ flex: '1 240px' }}
      />
      <Select
        placeholder="分类"
        allowClear
        style={{ width: 160 }}
        value={filters.category}
        onChange={(v) => {
          filters.setCategory(v);
          setPage(1);
        }}
        options={CATEGORIES.map((c) => ({ label: c, value: c }))}
      />
      <Select
        placeholder="排序"
        style={{ width: 160 }}
        value={filters.sortBy}
        onChange={(v) => filters.setSort(v, filters.sortOrder)}
        options={SORT_OPTIONS}
      />
      <Select
        style={{ width: 160 }}
        value={filters.sortOrder}
        onChange={(v) => filters.setSort(filters.sortBy, v)}
        options={[
          { label: '升序', value: 'asc' },
          { label: '降序', value: 'desc' },
        ]}
      />
    </>
  );

  return (
    <AdxShell>
      <PageShell maxWidth="wide">
        <PageHeader
          eyebrow="数字货币"
          title="加密货币"
          description="浏览和分析主流数字货币，数据来源于 Binance"
        />

      {!!visibleItems.length && <MarketSummary items={[
        {label:'本页报价 / 标的', value:visibleItems.filter(i => i.price != null).length + ' / ' + visibleItems.length},
        {label:'24h 上涨 · 平 · 下跌',value:scope.measured ? [scope.up,scope.flat,scope.down].join(' · ') : '—'},
        {label:'本页最新报价',value:times.length ? formatUtc(times[times.length-1]).slice(11,19) + ' UTC' : null,
         hint:times.length ? formatUtc(times[times.length-1]).slice(0,10) : '未提供时间'},
        {label:'可比涨跌', value:scope.measured + ' / ' + scope.total},
      ]} note={'排序与分布仅限本页。价格按 USDT 计，成交量按各自原币计。' + (inactive ? inactive + ' 个已下架交易对只保留历史。' : '') + (times.length !== visibleItems.length ? '时间只统计带时点的有效报价。' : times[0] !== times[times.length - 1] ? '最早报价 ' + formatUtc(times[0]) : '')}/>}
      <div className="market-tools">
        <Button type={filters.sortBy === 'change_24h' && filters.sortOrder === 'desc' ? 'primary' : 'default'} onClick={() => sortChange('desc')}>涨幅优先</Button>
        <Button type={filters.sortBy === 'change_24h' && filters.sortOrder === 'asc' ? 'primary' : 'default'} onClick={() => sortChange('asc')}>跌幅优先</Button>
      </div>
      <Panel variant="default" padding="md">
        {isMobile ? (
          /* P3 (方向 C): mobile first screen carries zero filter chrome. */
          <div className="mobile-filter-bar">
            <FilterSheetButton
              activeCount={activeFilterCount}
              onReset={() => {
                filters.resetFilters();
                setPage(1);
              }}
            >
              {filterControls}
            </FilterSheetButton>
            <span className="mobile-filter-bar__meta">
              共 {data?.total ?? '—'} 只
            </span>
          </div>
        ) : (
          <FilterToolbar total={`共 ${data?.total ?? '—'} 只`}>
            {filterControls}
          </FilterToolbar>
        )}

        {isMobile ? (
          isLoading ? (
            <LoadingBlock size="md" />
          ) : isError ? (
            <ErrorState
              description="行情数据加载失败，请稍后重试"
              onRetry={() => refetch()}
            />
          ) : (data?.items?.length ?? 0) === 0 ? (
            <EmptyState
              title="没有符合条件的币种"
              description="尝试调整上方筛选条件，或清空搜索关键词查看全部"
            />
          ) : (
            <List
              className="ad-list-compact mobile-list"
              dataSource={visibleItems}
              renderItem={(item: any) => (
                <div
                  role="button"
                  tabIndex={0}
                  aria-label={`速览 ${item.name ?? item.code}`}
                  onClick={() => setQuickSel(item)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      setQuickSel(item);
                    }
                  }}
                  className="mobile-list-item"
                >
                  <div className="mobile-list-item__row">
                    <div className="mobile-list-item__main">
                      <InstrumentCodeTag code={item.code} name={item.name} name_zh={item.name_zh} />
                    </div>
                    <div className="mobile-list-item__metrics">
                      <span className="tabular-nums mobile-list-item__value">
                        {item.spot_last_day ? '已下架' : item.price != null ? formatCryptoPrice(item.price) : '—'}
                      </span>
                      <ReturnTagPct value={item.change_pct ?? item.change_24h} />
                    </div>
                  </div>
                  <div className="mobile-list-item__tags">
                    {item.category && <ThemeTag>{item.category}</ThemeTag>}
                    {item.exchange && <ThemeTag>{item.exchange}</ThemeTag>}
                  </div>
                </div>
              )}
              pagination={{
                current: page,
                pageSize,
                total: data?.total ?? 0,
                onChange: setPage,
                size: 'small',
                className: 'mobile-list-pagination',
              }}
            />
          )
        ) : (
          <div className={tableWrapClass}>
            <Table
              columns={columns}
              dataSource={visibleItems}
              rowKey="code"
              loading={isLoading}
              size="small"
              scroll={{ x: 'max-content' }}
              onRow={(record) => ({
                // 2026-08-02 IA 合并（P0-3）：加密详情统一到标的详情页
                ...clickableRow(() => navigate(`/instruments/${encodeURIComponent(record.code)}`, {state:{fromList:'/crypto'}})),
                'aria-label': `查看 ${record.name ?? record.code} 详情`,
              })}
              pagination={{
                current: page,
                pageSize,
                total: data?.total ?? 0,
                onChange: (p, ps) => {
                  update({page:ps === pageSize ? p : null, size:ps});
                },
                showSizeChanger: true,
              }}
              locale={{
                emptyText: isError ? (
                  <ErrorState
                    description="行情数据加载失败，请稍后重试"
                    onRetry={() => refetch()}
                  />
                ) : (
                  <EmptyState title="暂无数据" />
                ),
              }}
            />
          </div>
        )}

        <div className="ad-text-tertiary ad-text-xs ad-mt-3 ad-text-center">
          <div>24h 涨跌以交易所滚动行情为准</div>
        </div>
      </Panel>

      {/* Mobile quick-look (P3): the list payload already carries the
          price snapshot, so the sheet renders with zero extra requests
          (the /etfs detail endpoint does not cover this universe —
          withFundamentals stays off and metrics come from the row). */}
      <InstrumentQuickSheet
        open={isMobile && !!quickSel}
        onClose={() => setQuickSel(null)}
        code={quickSel?.code ?? null}
        name={quickSel?.name}
        nameZh={quickSel?.name_zh}
        price={quickSel?.price ?? null}
        changePct={quickSel ? (quickSel.change_pct ?? quickSel.change_24h ?? null) : null}
        formatPrice={formatCryptoPrice}
        detailPath={quickSel ? `/instruments/${quickSel.code}` : undefined}
        fromList="/crypto"
        withFundamentals={false}
        metrics={
          quickSel
            ? [
                ...(quickSel.category
                  ? [{ label: '分类', value: quickSel.category }]
                  : []),
                ...(quickSel.exchange
                  ? [{ label: '交易所', value: quickSel.exchange }]
                  : []),
                ...(quickSel.volume_24h != null
                  ? [
                      {
                        label: '24h 成交量',
                        value:
                          quickSel.volume_24h >= 1e9
                            ? `${(quickSel.volume_24h / 1e9).toFixed(1)}B`
                            : quickSel.volume_24h >= 1e6
                              ? `${(quickSel.volume_24h / 1e6).toFixed(1)}M`
                              : quickSel.volume_24h >= 1e3
                                ? `${(quickSel.volume_24h / 1e3).toFixed(1)}K`
                                : quickSel.volume_24h.toFixed(0),
                      },
                    ]
                  : []),
              ]
            : undefined
        }
      />
      </PageShell>
    </AdxShell>
  );
}
