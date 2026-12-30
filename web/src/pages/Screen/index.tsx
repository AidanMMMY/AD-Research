import { sampleDates, scoreAlignment } from '@/utils/analysisJourney';
import { CandidateBar } from '@/components/workflow/ResearchTools';
import { useMemo } from 'react';
import { useLocation, useSearchParams } from 'react-router-dom';
import { Table, List, Space, Select, InputNumber, Button, Row, Col } from 'antd';
import { InfoCircleOutlined } from '@ant-design/icons';
import type { ColumnsType, TableProps } from 'antd/es/table';
import { useScreenResults, useScreenPresets, useScreenCategories } from '@/hooks/useScreenResults';
import { useScoreTemplates } from '@/hooks/useScores';
import { useInstrumentMarkets } from '@/hooks/useInstrumentList';
import { useInstrumentLink } from '@/hooks/useInstrumentLink';
import type { ScreenFilters } from '@/types/screen';
import { QueryStatusAlert, readableData } from '@/components/DataFreshnessHint';
import { defaultFilters, describeFilters, expandPreset, filterParams, readFilters, sortLabels } from './filters';
import { useScreenStore } from '@/stores/screen';
import { useAIHelp } from '@/hooks/useAIHelp';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { useDebounce } from '@/hooks/useDebounce';
import PageShell from '@/components/PageShell';
import Panel from '@/components/Panel';
import SectionHeading from '@/components/SectionHeading';
import PageHeader from '@/components/PageHeader';
import { FilterSheetButton } from '@/components/BottomSheet';
import EmptyState from '@/components/EmptyState';
import HelpTrigger from '@/components/HelpTrigger';
import HelpPopover from '@/components/HelpPopover';
import { useSettingsStore } from '@/stores/settings';
import ContextHint from '@/components/ContextHint';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import ReturnTag from '@/components/ReturnTag';
import LastUpdated from '@/components/LastUpdated';
import ExportButton from '@/components/ExportButton';
import { buildScreenContext } from '@/utils/helpContext';
import { getQuickQuestions } from '@/utils/helpPrompts';

/** Map market codes to display labels */
const MARKET_LABELS: Record<string, string> = {
  'A股': 'A股',
  'US': '美股',
  'HK': '港股',
  'JP': '日股',
};

interface MinMaxPairProps {
  /** Metric label used for aria-label and placeholder, e.g. `1月收益`. */
  label: string;
  /** Unit suffix shown in parens, e.g. `%`. */
  unit?: string;
  step?: number;
  min?: number;
  max?: number;
  valueMin?: number;
  valueMax?: number;
  onMinChange: (v: number | undefined) => void;
  onMaxChange: (v: number | undefined) => void;
}

/** Paired min/max InputNumber rendered as one compact control — halves the
 *  field count per filter group compared to two standalone inputs. */
function MinMaxPair({
  label,
  unit,
  step,
  min,
  max,
  valueMin,
  valueMax,
  onMinChange,
  onMaxChange,
}: MinMaxPairProps) {
  const suffix = unit ? ` (${unit})` : '';
  return (
    <div role="group" aria-label={label + suffix}>
      <div className="ad-filter-label">{label}{suffix}</div>
      <Space.Compact className="ad-w-full">
        <InputNumber
          aria-label={`${label}最小${suffix}`}
          placeholder="最小"
          style={{ width: '50%' }}
          step={step}
          min={min}
          max={max}
          value={valueMin ?? null}
          onChange={(v) => onMinChange(v ?? undefined)}
        />
        <InputNumber
          aria-label={`${label}最大${suffix}`}
          placeholder="最大"
          style={{ width: '50%' }}
          step={step}
          min={min}
          max={max}
          value={valueMax ?? null}
          onChange={(v) => onMaxChange(v ?? undefined)}
        />
      </Space.Compact>
    </div>
  );
}


export default function Screen() {
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const { open } = useAIHelp();
  const isMobile = useIsMobile();
  const mode = useSettingsStore((s) => s.mode);
  const { saved, save } = useScreenStore();
  const linked = searchParams.size > 0;
  const request = useMemo(() => linked ? readFilters(searchParams) : saved ?? defaultFilters,
    [linked, searchParams, saved]);
  const preset = request.preset;
  const presetsQuery = useScreenPresets();
  const presets = presetsQuery.data;
  const definition = presets?.find(item => item.key === preset);
  // Keep published preset links and pagination intact. Editing materializes
  // the server definition because the preset endpoint ignores all overrides.
  const filters = preset ? expandPreset(definition) ?? request : request;
  const locked = !!filters.preset;
  const pageNumber = Number(searchParams.get('page'));
  const page = Number.isSafeInteger(pageNumber) && pageNumber > 0 ? pageNumber : 1;
  const size = Number(searchParams.get('limit'));
  const pageSize = [20, 50, 100, 200].includes(size) ? size : 50;
  const setPage = (nextPage: number, limit = pageSize) => {
    setSearchParams(filterParams(request, nextPage, limit), { replace: true, state: location.state });
  };
  const setFilters = (next: ScreenFilters, origin = '当前选择', debounce = false) => {
    save(next);
    setSearchParams(filterParams(next, 1, pageSize), { replace: true, state: { origin, debounce } });
  };
  const setFilter = <K extends keyof ScreenFilters>(key: K, value: ScreenFilters[K]) => {
    if (locked) return;
    const next = { ...filters, [key]: value };
    if (key === 'market') delete next.category;
    setFilters(next, '当前选择', key.endsWith('_min') || key.endsWith('_max'));
  };
  const resetFilters = () => setFilters(defaultFilters);
  const applyPreset = (key: string | null) => setFilters(key ? { preset: key } : defaultFilters);

  // Render explicit parameters on the first request. Defer only manual number entry.
  const debounced = useDebounce(request, 250);
  const pendingInput = location.state?.debounce && debounced !== request;
  const resultsQuery = useScreenResults({
    ...request, offset: (page - 1) * pageSize, limit: pageSize,
  }, !pendingInput);
  const results = readableData(resultsQuery);
  const { dataUpdatedAt: resultsUpdatedAt, isFetching: resultsFetching } = resultsQuery;
  const scope = sampleDates(results?.items ?? []);
  const alignment = scoreAlignment(results?.items ?? []);
  const isLoading = pendingInput || resultsQuery.isLoading;
  const { openInstrument } = useInstrumentLink(!!results, filters.template_id);
  const { data: categories } = useScreenCategories({ market: filters.market });
  const { data: markets } = useInstrumentMarkets();
  const { data: scoreTemplates } = useScoreTemplates();

  // Compute whether the category dropdown should be disabled.
  // A market may legitimately have zero ETFs in any category — disable the select
  // and show an explanatory hint instead of presenting an empty list.
  const categoryDisabled = !!(!filters.category && filters.market && categories && categories.length === 0);

  const handleOpenHelp = () => {
    open({
      pageType: 'screen',
      pageTitle: '全市场筛选器',
      contextData: buildScreenContext(filters, preset ?? null, results),
      quickQuestions: getQuickQuestions('screen'),
    });
  };

  // Server-side sorting: the list API paginates on the backend, so a client
  // sorter would only reshuffle the current page. The /screen endpoint
  // accepts sort_by/sort_order (store defaults: composite_score desc), so the
  // table sorter is wired into the store and the query refetches globally
  // sorted results. Guard against no-op changes because onChange also fires
  // on pagination, which owns its own page state.
  const sortOrderFor = (field: string): 'ascend' | 'descend' | null =>
    filters.sort_by === field ? (filters.sort_order === 'asc' ? 'ascend' : 'descend') : null;

  const sortResults = (sortBy: string, sortOrder: 'asc' | 'desc') => {
    if (locked || (sortBy === filters.sort_by && sortOrder === filters.sort_order)) return;
    setFilters({ ...filters, sort_by: sortBy, sort_order: sortOrder });
  };
  const handleTableChange: TableProps<any>['onChange'] = (_pagination, _tableFilters, sorter, extra) => {
    if (extra.action !== 'sort') return;
    const s = Array.isArray(sorter) ? sorter[0] : sorter;
    const sortBy = s?.order ? String(s.field) : 'composite_score';
    const sortOrder = s?.order === 'ascend' ? 'asc' : 'desc';
    sortResults(sortBy, sortOrder);
  };

  const columns: ColumnsType<any> = [
    { title: '代码', dataIndex: 'code', width: 100, fixed: 'left', render: (v: string, r: any) => <InstrumentCodeTag code={v} name={r.name} name_zh={r.name_zh} /> },
    { title: '指标交易日', dataIndex: 'trade_date', width: 115, responsive: ['md'], render: value => value ?? '—' },
    { title: '评分交易日', dataIndex: 'score_trade_date', width: 115, responsive: ['md'],
      render: (value, row) => value ?? (row.composite_score == null ? '—' : '日期未知') },
    { title: '分类', dataIndex: 'category', width: 100, responsive: ['md'], render: (v: string) => v ? <span className="ad-table-text-secondary">{v}</span> : '-' },
    { title: <HelpPopover termKey="composite_score_filter" mode={mode}>评分</HelpPopover>, dataIndex: 'composite_score', width: 80, sorter: !locked, sortOrder: sortOrderFor('composite_score'), render: (v: number) => <span className="font-mono ad-table-accent">{v?.toFixed(1) ?? '—'}</span> },
    { title: <HelpPopover termKey="rsi14" mode={mode}>RSI</HelpPopover>, dataIndex: 'rsi14', width: 70, responsive: ['md'], sorter: !locked, sortOrder: sortOrderFor('rsi14'), render: (v: number) => <span className="font-mono ad-table-mono">{v?.toFixed(1) ?? '—'}</span> },
    { title: <HelpPopover termKey="sharpe_1y" mode={mode}>夏普</HelpPopover>, dataIndex: 'sharpe_1y', sorter: !locked, sortOrder: sortOrderFor('sharpe_1y'), width: 80, responsive: ['md'], render: (v: number) => <span className="font-mono ad-table-mono">{v?.toFixed(2) ?? '—'}</span> },
    { title: <HelpPopover termKey="return_1m" mode={mode}>1月</HelpPopover>, dataIndex: 'return_1m', width: 100, sorter: !locked, sortOrder: sortOrderFor('return_1m'), render: (v: number) => <ReturnTag value={v} /> },
    { title: <HelpPopover termKey="return_3m" mode={mode}>3月</HelpPopover>, dataIndex: 'return_3m', width: 100, responsive: ['md'], sorter: !locked, sortOrder: sortOrderFor('return_3m'), render: (v: number) => <ReturnTag value={v} /> },
    { title: <HelpPopover termKey="return_1y" mode={mode}>1年</HelpPopover>, dataIndex: 'return_1y', width: 100, responsive: ['md'], sorter: !locked, sortOrder: sortOrderFor('return_1y'), render: (v: number) => <ReturnTag value={v} /> },
    { title: <HelpPopover termKey="volatility_20d" mode={mode}>波动率</HelpPopover>, dataIndex: 'volatility_20d', sorter: !locked, sortOrder: sortOrderFor('volatility_20d'), width: 90, responsive: ['md'], render: (v: number) => v != null ? <span className="font-mono ad-table-mono">{(v * 100).toFixed(1)}%</span> : '-' },
  ];

  // Active filter count for the mobile 筛选 badge (P3): every set
  // threshold counts once.
  const activeFilterCount =
    Object.entries(filters).filter(
      ([k, v]) =>
        v !== undefined && v !== '' && k !== 'sort_by' && k !== 'sort_order' && k !== 'limit' && k !== 'preset',
    ).length + (locked ? 1 : 0);

  // Shared filter sections (presets + detailed groups) — inside the
  // 筛选条件 Panel on desktop, inside the BottomSheet on mobile. Kept as
  // a JSX element (not a closure component) so focus survives re-renders.
  const filterSections = (
    <>
        {/* 第一层：快速筛选 */}
        <section className="screen-filter-section" aria-label="快速筛选">
          <div className="screen-filter-section__header">
            <div className="screen-filter-section__title-group">
              <span className="screen-filter-section__title">
                <HelpPopover termKey="screen_presets" mode={mode}>快速筛选</HelpPopover>
              </span>
            </div>
            <span className="screen-filter-section__hint">点击常用预设一键应用条件</span>
          </div>
          <div className="screen-presets">
            {presets?.map((p) => (
              <button
                key={p.key}
                className={`ad-status-chip ${preset === p.key ? 'ad-status-chip--active' : ''}`}
                onClick={() => applyPreset(preset === p.key ? null : p.key)}
                type="button"
                aria-pressed={preset === p.key}
              >
                {p.name}
              </button>
            ))}
          </div>
        </section>

        {/* 第二层：详细筛选条件 — ContextHint anchors on the ⓘ icon next to
            the section title (click-triggered) so it never auto-pops over
            the 评分模板 select below. The result count lives on the right
            side of this header row (was FilterToolbar's floating meta, which
            wrapped onto the 基础 group row and looked like it belonged to
            that group). */}
        {!locked && <section className="screen-filter-section" aria-label="详细筛选">
          <div className="screen-filter-section__header">
            <div className="screen-filter-section__title-group">
              <span className="screen-filter-section__title">详细筛选</span>
              <ContextHint
                hintId="screen-filter"
                title="先选条件再查询"
                placement="bottom"
                trigger="click"
                content={
                  <>
                    修改条件后自动查询。复制当前地址即可分享筛选条件。
                  </>
                }
              >
                <Button
                  type="text"
                  size="small"
                  icon={<InfoCircleOutlined />}
                  aria-label="查看筛选说明"
                />
              </ContextHint>
            </div>
            <span className="screen-filter-section__hint">
              共 {results?.count?.toLocaleString() ?? '—'} 只
            </span>
          </div>
          {/* Plain wrapper, not FilterToolbar: the toolbar's flex meta row
              shrink-wraps the groups block and drops a dangling divider at
              the panel bottom (the result table lives outside this Panel),
              which read as inconsistent spacing above the table header.
              data-onboard is kept for the onboarding tour target. */}
          <div className="screen-filter-groups" data-onboard="filter-toolbar">
              {/* Group 1 — 基础：基础识别 (3 fields) */}
              <div className="screen-filter-group">
                <div className="screen-filter-group__title">基础</div>
                <Row gutter={[12, 12]}>
                  <Col xs={12} sm={8} md={6}>
                    <Select
                      aria-label="市场"
                      placeholder="市场"
                      allowClear
                      className="ad-w-full"
                      value={filters.market}
                      options={(markets || []).map((m: string) => ({
                        label: MARKET_LABELS[m] || m,
                        value: m,
                      }))}
                      onChange={(v) => setFilter('market', v)}
                    />
                  </Col>
                  <Col xs={12} sm={8} md={6}>
                    <Select
                      aria-label="分类"
                      placeholder={categoryDisabled ? '该市场暂无分类' : '分类'}
                      allowClear
                      className="ad-w-full"
                      value={filters.category}
                      disabled={categoryDisabled}
                      notFoundContent={
                        filters.market
                          ? `当前市场（${MARKET_LABELS[filters.market] || filters.market}）下无分类数据`
                          : '暂无可用分类'
                      }
                      options={categories?.map((c: any) => ({ label: `${c.category} (${c.count})`, value: c.category }))}
                      onChange={(v) => setFilter('category', v)}
                    />
                  </Col>
                  {scoreTemplates && scoreTemplates.length > 0 && (
                    <Col xs={12} sm={8} md={6}>
                      <Select
                        aria-label="评分模板"
                        placeholder="评分模板"
                        allowClear
                        className="ad-w-full"
                        value={filters.template_id}
                        options={scoreTemplates.map((t) => ({
                          label: t.is_default ? `${t.name} (默认)` : t.name,
                          value: t.id,
                        }))}
                        onChange={(v) => setFilter('template_id', v)}
                      />
                    </Col>
                  )}
                </Row>
              </div>

              {/* Group 2 — 收益：1m / 3m / 1y 收益区间 (3 range pairs) */}
              <div className="screen-filter-group">
                <div className="screen-filter-group__title">收益</div>
                <Row gutter={[12, 12]}>
                  <Col xs={24} sm={12} md={8}>
                    <MinMaxPair
                      label="1月收益"
                      unit="%"
                      step={1}
                      valueMin={filters.return_1m_min}
                      valueMax={filters.return_1m_max}
                      onMinChange={(v) => setFilter('return_1m_min', v)}
                      onMaxChange={(v) => setFilter('return_1m_max', v)}
                    />
                  </Col>
                  <Col xs={24} sm={12} md={8}>
                    <MinMaxPair
                      label="3月收益"
                      unit="%"
                      step={1}
                      valueMin={filters.return_3m_min}
                      valueMax={filters.return_3m_max}
                      onMinChange={(v) => setFilter('return_3m_min', v)}
                      onMaxChange={(v) => setFilter('return_3m_max', v)}
                    />
                  </Col>
                  <Col xs={24} sm={12} md={8}>
                    <MinMaxPair
                      label="1年收益"
                      unit="%"
                      step={1}
                      valueMin={filters.return_1y_min}
                      valueMax={filters.return_1y_max}
                      onMinChange={(v) => setFilter('return_1y_min', v)}
                      onMaxChange={(v) => setFilter('return_1y_max', v)}
                    />
                  </Col>
                </Row>
              </div>

              {/* Group 3 — 评分：评分 / RSI / 夏普 (3 range pairs) */}
              <div className="screen-filter-group">
                <div className="screen-filter-group__title">评分</div>
                <Row gutter={[12, 12]}>
                  <Col xs={24} sm={12} md={8}>
                    <MinMaxPair
                      label="评分"
                      min={0}
                      max={100}
                      valueMin={filters.score_min}
                      valueMax={filters.score_max}
                      onMinChange={(v) => setFilter('score_min', v)}
                      onMaxChange={(v) => setFilter('score_max', v)}
                    />
                  </Col>
                  <Col xs={24} sm={12} md={8}>
                    <MinMaxPair
                      label="RSI"
                      min={0}
                      max={100}
                      valueMin={filters.rsi_min}
                      valueMax={filters.rsi_max}
                      onMinChange={(v) => setFilter('rsi_min', v)}
                      onMaxChange={(v) => setFilter('rsi_max', v)}
                    />
                  </Col>
                  <Col xs={24} sm={12} md={8}>
                    <MinMaxPair
                      label="夏普"
                      step={0.1}
                      valueMin={filters.sharpe_min}
                      valueMax={filters.sharpe_max}
                      onMinChange={(v) => setFilter('sharpe_min', v)}
                      onMaxChange={(v) => setFilter('sharpe_max', v)}
                    />
                  </Col>
                </Row>
              </div>

              {/* Group 4 — 风险：波动率 / 回撤 (2 range pairs) */}
              <div className="screen-filter-group">
                <div className="screen-filter-group__title">风险</div>
                <Row gutter={[12, 12]}>
                  <Col xs={24} sm={12} md={8}>
                    <MinMaxPair
                      label="波动率"
                      unit="%"
                      min={0}
                      step={0.1}
                      valueMin={filters.volatility_min}
                      valueMax={filters.volatility_max}
                      onMinChange={(v) => setFilter('volatility_min', v)}
                      onMaxChange={(v) => setFilter('volatility_max', v)}
                    />
                  </Col>
                  <Col xs={24} sm={12} md={8}>
                    <MinMaxPair
                      label="回撤1年"
                      unit="%"
                      step={1}
                      valueMin={filters.max_drawdown_1y_min}
                      valueMax={filters.max_drawdown_1y_max}
                      onMinChange={(v) => setFilter('max_drawdown_1y_min', v)}
                      onMaxChange={(v) => setFilter('max_drawdown_1y_max', v)}
                    />
                  </Col>
                </Row>
              </div>
            </div>
        </section>}
    </>
  );

  return (
    <PageShell className="rf-work" maxWidth="wide">
      {/* Apple Design fixes:
          #1/#10 Response — clickable result rows give instant pointer-down
          feedback (background only, no movement).
          #4 Springs + #10 — preset chips keep the existing critically-damped
          (--ease-spring) curve for color/border feedback and rely on the
          global background active state; we deliberately drop the scale
          transform that was labelled "spring" but is in fact a one-shot
          cubic-bezier (no real spring solver running on every frame).
          #14 Reduced motion — chips keep color feedback, drop motion. */}
      <style>{`
        .screen-row--pressable > td { transition: background var(--transition-fast, 150ms ease); }
        .screen-row--pressable:active > td { background: var(--bg-active) !important; }
        .screen-presets .ad-status-chip {
          transition: background var(--transition-spring-fast),
            border-color var(--transition-fast, 150ms ease),
            color var(--transition-fast, 150ms ease);
        }
        @media (prefers-reduced-motion: reduce) {
          .screen-presets .ad-status-chip {
            transition: background var(--transition-fast, 150ms ease),
              border-color var(--transition-fast, 150ms ease),
              color var(--transition-fast, 150ms ease);
          }
        }
      `}</style>
      <PageHeader
        eyebrow="全市场"
        title="全市场筛选器"
        description={isMobile ? undefined : "按各标的最新指标筛选，排序覆盖全部匹配结果。评分和指标可能来自不同交易日。"}
        extra={
          <Space size="middle">
            <LastUpdated prefix="结果刷新于" at={results ? resultsUpdatedAt : undefined} loading={resultsFetching && !results} />
            <HelpTrigger tooltip="AI 解释筛选逻辑" onClick={handleOpenHelp} />
          </Space>
        }
      />
      <Space wrap className="ad-mb-3">
        <span className="ad-text-small">
          {linked ? location.state?.origin ?? '链接条件' : saved ? '上次条件' : '默认条件'}
          {preset && ` · 预设 ${definition?.name ?? preset}`}
          {!locked && ` · ${describeFilters(filters)}`}
          {locked && (presetsQuery.isLoading ? ' · 正在读取条件' : ' · 无法核对条件，暂不可编辑或排序')}
          {preset === 'liquidity_sufficient' && ' · 仅按波动率与收益筛选，不代表实际成交能力'}
        </span>
        {locked && !presetsQuery.isLoading && (
          <Button size="small" loading={presetsQuery.isFetching} onClick={() => void presetsQuery.refetch()}>重试读取预设</Button>
        )}
        {!locked && isMobile && (
          <Select aria-label="结果排序"
            value={`${filters.sort_by}:${filters.sort_order}`}
            options={Object.entries(sortLabels).flatMap(([key, label]) => [
              { value: `${key}:desc`, label: `${label}降序` },
              { value: `${key}:asc`, label: `${label}升序` },
            ])}
            onChange={value => {
              const [field, order] = value.split(':');
              sortResults(field, order === 'asc' ? 'asc' : 'desc');
            }}
          />
        )}
        {linked && saved && !location.state?.origin && (
          <Button size="small" onClick={() => setFilters(saved, '上次条件')}>沿用上次条件</Button>
        )}
      </Space>
      {isMobile ? (
        /* P3 (方向 C): mobile first screen carries zero filter chrome —
           presets + detailed filters live in the half sheet behind 筛选. */
        <div className="mobile-filter-bar">
          <FilterSheetButton
            activeCount={activeFilterCount}
            onReset={resetFilters}
          >
            {filterSections}
          </FilterSheetButton>
          <span className="mobile-filter-bar__meta">
            共 {results?.count?.toLocaleString() ?? '—'} 只
          </span>
        </div>
      ) : (
        <Panel
          title="筛选条件"
          variant="default"
          extra={
            <Button onClick={resetFilters}>
              重置条件
            </Button>
          }
        >
          {filterSections}
        </Panel>
      )}

      <div className="ad-mt-5">
        {/* 与 ScoreRanking 对齐：SectionHeading + Panel(padding=md) 包裹结果区 */}
        {!!results?.items.length && <div className="rf-note">
          <strong>本页 {results.items.length} 只 · 指标日 {scope.label}</strong>
          {' · '}评分与指标同日 {alignment.same} · 跨日 {alignment.different} · 日期待核 {alignment.unknown} · 缺评分 {scope.missingScores}
          <div>无指标记录或缺少所设阈值对应数据的标的无法入选。</div>
        </div>}
        <CandidateBar returnParams={filterParams(request,page,pageSize)} rows={(results?.items ?? []).map(r=>({code:r.code,name:r.name_zh||r.name}))} />
        <SectionHeading
          title="筛选结果"
          action={
            /* Hide export when the result set is empty — nothing to export. */
            (results?.items?.length ?? 0) > 0 ? (
              <ExportButton
                rows={(results?.items || []) as unknown as Record<string, unknown>[]}
                filename={`screen-${
                  [filters.market, filters.category, preset].filter(Boolean).join('-') || 'all'
                }`}
                headers={['code', 'name', 'category', 'trade_date', 'score_trade_date', 'composite_score', 'rsi14', 'sharpe_1y', 'return_1m', 'return_3m', 'return_1y', 'volatility_20d']}
                successPrefix="已导出本页筛选结果"
              />
            ) : undefined
          }
        />
        <Panel variant="default" padding="md">
        <QueryStatusAlert label="筛选结果" query={resultsQuery} />
        {resultsQuery.isError && !results ? null : results?.items && results.items.length === 0 && !isLoading ? (
          <EmptyState
            title="暂无筛选结果"
            description="无指标记录或筛选字段缺测时无法入选。可放宽条件或重置后重试。"
            action={
              <Button onClick={resetFilters}>
                重置条件
              </Button>
            }
          />
        ) : (
          <>
          {isMobile ? (
            /* 移动端：hairline 行式列表（density token 几何）。
               主信息 = 代码+名称，右侧 = 综合评分 + 1月收益；次行放
               分类 / RSI / 夏普等次级指标。整行可点进详情。 */
            <List
              className="ad-list-compact mobile-list"
              dataSource={results?.items || []}
              loading={isLoading}
              renderItem={(record: any) => (
                <div
                  data-row-key={record.code}
                  role="button"
                  tabIndex={0}
                  aria-label={`查看 ${record.name || record.code} 详情`}
                  className="mobile-list-item"
                  onClick={() => openInstrument(record.code)}
                  onKeyDown={(e: React.KeyboardEvent<HTMLElement>) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      openInstrument(record.code);
                    }
                  }}
                >
                  <div className="mobile-list-item__row">
                    <div className="mobile-list-item__main">
                      <InstrumentCodeTag code={record.code} name={record.name} name_zh={record.name_zh} />
                    </div>
                    <div className="mobile-list-item__metrics">
                      <span className="tabular-nums mobile-list-item__value ad-text-accent">
                        {record.composite_score?.toFixed(1) ?? '-'}
                      </span>
                      <ReturnTag value={record.return_1m} />
                    </div>
                  </div>
                  <div className="mobile-list-item__tags">
                    <span className="mobile-list-item__meta">指标 {record.trade_date ?? '日期未知'}</span>
                    <span className="mobile-list-item__meta">{record.composite_score == null ? '缺评分' : '评分 ' + (record.score_trade_date ?? '日期未知')}</span>
                    {record.category && (
                      <span className="mobile-list-item__meta">{record.category}</span>
                    )}
                    {record.rsi14 != null && (
                      <span className="tabular-nums mobile-list-item__meta">
                        RSI {record.rsi14.toFixed(1)}
                      </span>
                    )}
                    {record.sharpe_1y != null && (
                      <span className="tabular-nums mobile-list-item__meta">
                        夏普 {record.sharpe_1y.toFixed(2)}
                      </span>
                    )}
                    {record.return_3m != null && (
                      <span className="mobile-list-item__meta ad-flex ad-items-center ad-gap-1">
                        3月 <ReturnTag value={record.return_3m} />
                      </span>
                    )}
                  </div>
                </div>
              )}
              pagination={{
                current: page,
                pageSize,
                total: results?.count || 0,
                showSizeChanger: false,
                showTotal: (total) => `共 ${total} 只`,
                onChange: (newPage) => setPage(newPage),
                className: 'mobile-list-pagination',
              }}
            />
          ) : (
          <div className="ad-table-scroll ad-table-sticky">
            <Table
              dataSource={results?.items || []}
              columns={columns}
              rowKey="code"
              rowClassName="screen-row--pressable"
              loading={isLoading}
              onChange={handleTableChange}
              pagination={{
                current: page,
                pageSize: pageSize,
                total: results?.count || 0,
                pageSizeOptions: [20, 50, 100, 200],
                showSizeChanger: true,
                showTotal: (total) => `共 ${total} 只`,
                onChange: (newPage, newSize) => {
                  setPage(newSize !== pageSize ? 1 : newPage, newSize);
                },
              }}
              scroll={{ x: 'max-content' }}
              onRow={(record) => ({
                onClick: () => openInstrument(record.code),
                // Apple Design #10 Agency: result rows must be operable by keyboard.
                tabIndex: 0,
                role: 'link',
                onKeyDown: (e: React.KeyboardEvent<HTMLElement>) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    openInstrument(record.code);
                  }
                },
              })}
            />
          </div>
          )}
          </>
        )}
        </Panel>
      </div>
    </PageShell>
  );
}
