import './styles.css';

import { useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Table, List, Tabs, Segmented, Select } from 'antd';
import { QueryStatusAlert, readableData } from '@/components/DataFreshnessHint';
import { useInstrumentLink } from '@/hooks/useInstrumentLink';
import type { InstrumentScore } from '@/types/score';
import type { ColumnsType } from 'antd/es/table';
import { useScores, useScoreTemplates } from '@/hooks/useScores';
import { useAIHelp } from '@/hooks/useAIHelp';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { useSettingsStore } from '@/stores/settings';
import SparklineCell from '@/components/SparklineCell';
import PageShell from '@/components/PageShell';
import ResponsiveGrid from '@/components/ResponsiveGrid';
import Panel from '@/components/Panel';
import SectionHeading from '@/components/SectionHeading';
import EmptyState from '@/components/EmptyState';
import HelpTrigger from '@/components/HelpTrigger';
import HelpPopover from '@/components/HelpPopover';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import { FilterSheetButton } from '@/components/BottomSheet';
import ScoreBar from '@/components/ScoreBar';
import TemplateManagement from '@/components/TemplateManagement';
import PageHeader from '@/components/PageHeader';
import LastUpdated from '@/components/LastUpdated';
import { clickableRow } from '@/utils/a11y';
import { buildScoreRankingContext } from '@/utils/helpContext';
import { getQuickQuestions } from '@/utils/helpPrompts';

const SORTS = {
  rank_overall: '当前范围排名', rank_overall_original: '原始排名', rank_category: '分类排名',
  composite_score: '综合评分', score_return: '收益', score_risk: '风险',
  score_sharpe: '夏普', score_liquidity: '流动性', score_trend: '趋势',
};
type SortKey = keyof typeof SORTS;
const PAGE_SIZE = 20;


/** 市场筛选：'all' 不传参；cn_a / us 由后端映射为 A股 / US。数字币暂不纳入排名。 */
type MarketFilter = 'all' | 'cn_a' | 'us';
/** 类型筛选：'all' 不传参；STOCK=个股 / ETF。 */
type TypeFilter = 'all' | 'STOCK' | 'ETF';

const MARKET_OPTIONS: { value: MarketFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'cn_a', label: 'A股' },
  { value: 'us', label: '美股' },
];

const TYPE_OPTIONS: { value: TypeFilter; label: string }[] = [
  { value: 'all', label: '全部' },
  { value: 'STOCK', label: '个股' },
  { value: 'ETF', label: 'ETF' },
];

export default function ScoreRanking() {
  const [params, setParams] = useSearchParams();
  const { open } = useAIHelp();
  const isMobile = useIsMobile();
  const mode = useSettingsStore((s) => s.mode);
  const topTab = params.get('tab') === 'templates' ? 'templates' : 'ranking';
  const template = Number(params.get('template_id'));
  const templateId = Number.isSafeInteger(template) && template > 0 ? template : undefined;
  const marketFilter = MARKET_OPTIONS.find(option => option.value === params.get('market'))?.value ?? 'all';
  const typeFilter = TYPE_OPTIONS.find(option => option.value === params.get('instrument_type'))?.value ?? 'all';
  const sortBy = (Object.keys(SORTS) as SortKey[]).find(key => key === params.get('sort_by'));
  const descending = params.get('sort_order') === 'desc';
  const update = (changes: Record<string, string | undefined>) => {
    const next = new URLSearchParams(params);
    if (!changes.page) next.delete('page');
    Object.entries(changes).forEach(([key, value]) => {
      if (!value || value === 'all') next.delete(key);
      else next.set(key, value);
    });
    setParams(next, { replace: true });
  };
  const scoresQuery = useScores({
    template_id: templateId,
    market: marketFilter === 'all' ? undefined : marketFilter,
    instrument_type: typeFilter === 'all' ? undefined : typeFilter,
    limit: 50,
  });
  const scoresData = readableData(scoresQuery);
  const { dataUpdatedAt: scoresUpdatedAt, isFetching } = scoresQuery;
  const templatesQuery = useScoreTemplates();
  const templates = readableData(templatesQuery);
  const effectiveTemplateId = scoresData?.template_id || templateId || templates?.find(t => t.is_default)?.id;
  const activeTemplate = templates?.find(t => t.id === effectiveTemplateId);
  const activeTemplateKey = String(effectiveTemplateId ?? '');
  const templateName = activeTemplate?.name ?? (effectiveTemplateId ? `#${effectiveTemplateId}` : '未知');
  const link = useInstrumentLink(!!scoresData, effectiveTemplateId);
  const items = useMemo(() => {
    const rows = scoresData?.items ?? [];
    if (!sortBy) return rows;
    return [...rows].sort((a, b) => {
      const left = a[sortBy];
      const right = b[sortBy];
      if (left == null || right == null) return Number(left == null) - Number(right == null);
      return descending ? right - left : left - right;
    });
  }, [scoresData, sortBy, descending]);
  const pagination = {
    current: Math.min(Math.max(1, Math.floor(Number(params.get('page'))) || 1), Math.ceil(items.length / PAGE_SIZE) || 1),
    pageSize: PAGE_SIZE,
    size: 'small' as const,
    showSizeChanger: false,
    hideOnSinglePage: true,
    onChange: (page: number) => update({ page: String(page) }),
  };
  const templateOptions = templates?.map((t) => ({ value: String(t.id), label: t.name })) || [];

  const validScores = items.map(row => row.composite_score).filter(Number.isFinite);
  const avgScore = validScores.length ? validScores.reduce((sum, score) => sum + score, 0) / validScores.length : undefined;

  const handleOpenHelp = () => {
    open({
      pageType: 'score_ranking',
      pageTitle: '评分排名',
      contextData: buildScoreRankingContext(scoresData, activeTemplate?.name, activeTemplate?.id),
      quickQuestions: getQuickQuestions('score_ranking'),
    });
  };

  const tableWrapClass = 'ad-table-scroll ad-table-sticky';

  const columns = useMemo<ColumnsType<InstrumentScore>>(() => {
    const sortable = (field: SortKey) => ({
      dataIndex: field,
      sorter: true,
      sortOrder: field !== sortBy ? null : descending ? 'descend' as const : 'ascend' as const,
    });
    const dimensions: SortKey[] = ['score_return', 'score_risk', 'score_sharpe', 'score_liquidity', 'score_trend'];
    return [
      {
        title: SORTS.rank_overall, width: 148, ...sortable('rank_overall'),
        render: (v: number) => (
          <span className={`tabular-nums score-rank-cell ${v != null && v <= 3 ? 'score-rank-cell--top3' : 'score-rank-cell--normal'}`}>
            {v ?? '—'}
          </span>
        ),
      },
      {
        title: '标的',
        render: (_, record) => <InstrumentCodeTag code={record.etf_code} name={record.etf_name} name_zh={record.name_zh} />,
      },
      { title: '市场', dataIndex: 'market', render: value => value ?? '—' },
      { title: '评分交易日', dataIndex: 'trade_date', render: value => value ?? '—' },
      { title: SORTS.rank_overall_original, ...sortable('rank_overall_original'), render: value => value ?? '—' },
      { title: SORTS.rank_category, ...sortable('rank_category'), render: value => value ?? '—' },
      {
        title: <HelpPopover termKey="composite_score" mode={mode}>综合评分</HelpPopover>,
        ...sortable('composite_score'),
        render: (score: number) => score == null ? '—' : <ScoreBar score={score} />,
        width: 180,
      },
      ...dimensions.map(field => ({
        title: <HelpPopover termKey={field} mode={mode}>{SORTS[field]}</HelpPopover>,
        ...sortable(field),
        width: 90,
        render: (v: number) => <span className="tabular-nums font-mono ad-text-secondary">{v?.toFixed(1) ?? '—'}</span>,
      })),
      {
        title: '近 7 日',
        key: 'sparkline_7d',
        width: 100,
        render: (_, record) => <SparklineCell code={record.etf_code} days={7} />,
      },
    ];
  }, [mode, sortBy, descending]);

  return (
    <PageShell maxWidth="wide">
      {/* Apple Design fixes:
          #1/#10 Response — clickable ranking rows give instant pointer-down
          feedback (background only, no movement).
          #15 Typography — large summary numbers get size-specific negative
          tracking (data figures read tighter at display sizes). The name
          variant keeps default tracking so labels read normally. */}
      <style>{`
        .score-ranking-row--pressable > td { transition: background var(--transition-fast, 150ms ease); }
        .score-ranking-row--pressable:active > td { background: var(--bg-active) !important; }
        /* Scope negative tracking to the numeric large variant only; the
           name/large-text variant keeps default tracking so labels read
           comfortably. */
        .score-summary-card__value:not(.score-summary-card__value--name) { letter-spacing: var(--tracking-data, -0.02em); }
      `}</style>
      <PageHeader
        eyebrow="评分"
        title="评分排名"
        description="按市场、标的类型和评分模板查看排名"
        extra={<LastUpdated at={scoresData ? scoresUpdatedAt : undefined} prefix="榜单刷新于" loading={isFetching && !scoresData} />}
      />
      {/* P1-2 互跳引导（2026-08-02 IA 调整）：评分排名 ↔ 全市场筛选器 */}
      <div className="ad-mb-3" style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
        想自定义区间？<Link to="/screen">全市场筛选器 →</Link>
      </div>

      <Tabs
        activeKey={topTab}
        onChange={(k) => update({ tab: k === 'ranking' ? undefined : k })}
        className="ad-mb-5"
        items={[
          { key: 'ranking', label: '排名' },
          { key: 'templates', label: '模板管理' },
        ]}
      />

      {topTab === 'ranking' && (
        <>
          {scoresData?.items && scoresData.items.length > 0 && (
            <section className="dashboard-section">
              <SectionHeading title="评分总览" />
              <ResponsiveGrid cols={4} gap="md">
                <Panel variant="default" className="score-summary-card">
                  <div className="score-summary-card__label">榜首标的</div>
                  {/* 与表格内同款 chip 行为一致：点击跳标的详情 */}
                  <Link
                    to={link.href(scoresData.items[0].etf_code)}
                    state={link.state}
                    onClick={() => link.remember(scoresData.items[0].etf_code)}
                    className="instrument-code-tag--clickable"
                  >
                    <InstrumentCodeTag code={scoresData.items[0].etf_code} name={scoresData.items[0].etf_name} name_zh={scoresData.items[0].name_zh} />
                  </Link>
                  <div className="tabular-nums score-summary-card__value score-summary-card__value--spaced">
                    {scoresData.items[0].composite_score?.toFixed(1) ?? '—'}
                  </div>
                </Panel>

                <Panel variant="default" className="score-summary-card">
                  <div className="score-summary-card__label">使用模板</div>
                  <div className="score-summary-card__value score-summary-card__value--name">
                    {templateName}
                  </div>
                  <div className="score-summary-card__sub">
                    {activeTemplate ? `${Object.keys(activeTemplate.weights ?? {}).length} 个维度` : '模板信息未知'}
                  </div>
                </Panel>

                <Panel variant="default" className="score-summary-card">
                  <div className="score-summary-card__label">排名数量</div>
                  <div className="tabular-nums score-summary-card__value">
                    {scoresData.items.length}
                  </div>
                  <div className="score-summary-card__sub">
                    当前范围 Top {scoresData.items.length}
                  </div>
                </Panel>

                <Panel variant="default" className="score-summary-card">
                  <div className="score-summary-card__label">平均评分</div>
                  <div className="tabular-nums score-summary-card__value">
                    {avgScore?.toFixed(1) ?? '—'}
                  </div>
                  <div className="score-summary-card__sub">
                    Top {scoresData.items.length} 均值 · 满分 100
                  </div>
                </Panel>
              </ResponsiveGrid>
            </section>
          )}

          <SectionHeading
            title={items.length ? `综合评分 Top ${items.length}` : '综合评分'}
            action={
              isMobile ? (
                /* P3 (方向 C): the template picker moves into a sheet on
                   mobile so the Segmented can never wrap/overflow. The
                   market / type filters live in the same sheet. */
                <FilterSheetButton
                  title="筛选与模板"
                  buttonText="筛选"
                  activeCount={
                    (marketFilter !== 'all' ? 1 : 0) +
                    (typeFilter !== 'all' ? 1 : 0) +
                    (templateId ? 1 : 0)
                  }
                  snaps={['peek', 'half']}
                >
                  <div className="ad-text-small ad-text-tertiary">市场</div>
                  <Select
                    aria-label="市场"
                    className="ad-w-full"
                    value={marketFilter}
                    onChange={(v) => update({ market: String(v) })}
                    options={MARKET_OPTIONS}
                  />
                  <div className="ad-text-small ad-text-tertiary">类型</div>
                  <Select
                    aria-label="类型"
                    className="ad-w-full"
                    value={typeFilter}
                    onChange={(v) => update({ instrument_type: String(v) })}
                    options={TYPE_OPTIONS}
                  />
                  <div className="ad-text-small ad-text-tertiary">评分模板</div>
                  <Select
                    aria-label="评分模板"
                    className="ad-w-full"
                    value={activeTemplateKey}
                    onChange={(key) => update({ template_id: String(key) })}
                    options={templateOptions}
                  />
                  {activeTemplate && (
                    <div className="ad-text-small ad-text-tertiary">
                      {Object.keys(activeTemplate.weights ?? {}).length} 个维度
                    </div>
                  )}
                </FilterSheetButton>
              ) : (
                <div className="ad-flex ad-items-center ad-gap-2 score-ranking-filters">
                  <span className="ad-text-small ad-text-tertiary">市场</span>
                  <Segmented
                    aria-label="市场"
                    value={marketFilter}
                    onChange={(v) => update({ market: String(v) })}
                    options={MARKET_OPTIONS}
                  />
                  <span className="ad-text-small ad-text-tertiary">类型</span>
                  <Segmented
                    aria-label="类型"
                    value={typeFilter}
                    onChange={(v) => update({ instrument_type: String(v) })}
                    options={TYPE_OPTIONS}
                  />
                  <span className="ad-text-small ad-text-tertiary">模板</span>
                  <Segmented
                    aria-label="评分模板"
                    value={activeTemplateKey}
                    onChange={(key) => update({ template_id: String(key) })}
                    options={templateOptions}
                  />
                </div>
              )
            }
          />

          <p className="ad-text-small">
            当前范围排名不含加密资产。原始排名取自同模板的评分批次，可能包含加密资产。
            各市场分别取最新评分交易日，排序仅作用于本榜展示的前 50 项。
          </p>
          <QueryStatusAlert label="评分模板" query={templatesQuery} />
          <QueryStatusAlert label="评分榜单" query={scoresQuery} />
          {isMobile && (
            <Select aria-label="榜单排序" className="ad-w-full ad-mb-3"
              value={sortBy ? `${sortBy}:${descending ? 'desc' : 'asc'}` : ''}
              options={[{ value: '', label: '默认排名' }, ...Object.entries(SORTS).flatMap(([key, label]) => [
                { value: `${key}:asc`, label: `${label}升序` }, { value: `${key}:desc`, label: `${label}降序` },
              ])]}
              onChange={value => {
                const [sort_by, sort_order] = value.split(':');
                update({ sort_by, sort_order });
              }}
            />
          )}
          {!scoresData && scoresQuery.isError ? null : <Panel
            variant="default"
            padding="md"
            extra={
              <HelpTrigger
                tooltip="AI 解释评分逻辑"
                onClick={handleOpenHelp}
              />
            }
          >
            {isMobile ? (
              /* 移动端：hairline 行式列表（density token 几何）。
                 主信息 = 排名 + 代码/名称，右侧 = 近7日 sparkline +
                 综合评分；次行 = 收益/风险/夏普 次级分。整行可点进详情。 */
              <List
                className="ad-list-compact mobile-list"
                dataSource={items}
                loading={scoresQuery.isPending}
                renderItem={(record: InstrumentScore) => (
                  <div
                    data-row-key={record.etf_code}
                    role="button"
                    tabIndex={0}
                    aria-label={`查看 ${record.etf_name || record.etf_code} 详情`}
                    className="mobile-list-item"
                    onClick={() => link.openInstrument(record.etf_code)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' || e.key === ' ') {
                        e.preventDefault();
                        link.openInstrument(record.etf_code);
                      }
                    }}
                  >
                    <div className="mobile-list-item__row">
                      <div className="mobile-list-item__main ad-flex ad-items-center ad-gap-2">
                        <span
                          className={`tabular-nums score-rank-cell ${
                            record.rank_overall <= 3
                              ? 'score-rank-cell--top3'
                              : 'score-rank-cell--normal'
                          }`}
                        >
                          #{record.rank_overall ?? '—'}
                        </span>
                        <InstrumentCodeTag
                          code={record.etf_code}
                          name={record.etf_name}
                          name_zh={record.name_zh}
                        />
                      </div>
                      <div className="mobile-list-item__metrics">
                        <SparklineCell code={record.etf_code} days={7} />
                        <span className="tabular-nums mobile-list-item__value ad-text-accent">
                          {record.composite_score?.toFixed(1) ?? '—'}
                        </span>
                      </div>
                    </div>
                    <div className="mobile-list-item__tags">
                      <span className="mobile-list-item__meta">
                        当前范围排名 {record.rank_overall ?? '—'} · {record.market ?? '—'} · 评分交易日 {record.trade_date ?? '—'} · 原始排名 {record.rank_overall_original ?? '—'}
                      </span>
                      {record.score_return != null && (
                        <span className="tabular-nums mobile-list-item__meta">
                          收益 {record.score_return.toFixed(1)}
                        </span>
                      )}
                      {record.score_risk != null && (
                        <span className="tabular-nums mobile-list-item__meta">
                          风险 {record.score_risk.toFixed(1)}
                        </span>
                      )}
                      {record.score_sharpe != null && (
                        <span className="tabular-nums mobile-list-item__meta">
                          夏普 {record.score_sharpe.toFixed(1)}
                        </span>
                      )}
                      {record.score_liquidity != null && (
                        <span className="tabular-nums mobile-list-item__meta">
                          流动性 {record.score_liquidity.toFixed(1)}
                        </span>
                      )}
                      {record.score_trend != null && (
                        <span className="tabular-nums mobile-list-item__meta">
                          趋势 {record.score_trend.toFixed(1)}
                        </span>
                      )}
                    </div>
                  </div>
                )}
                pagination={{
                  ...pagination,
                  className: 'mobile-list-pagination',
                }}
                locale={{
                  emptyText: <EmptyState title="暂无数据" />,
                }}
              />
            ) : (
            <div className={tableWrapClass}>
              <Table
                dataSource={items}
                loading={scoresQuery.isPending}
                columns={columns}
                rowKey="etf_code"
                size="small"
                rowClassName="score-ranking-row--pressable"
                scroll={{ x: 'max-content' }}
                pagination={pagination}
                onChange={(_, __, sorter, extra) => {
                  if (extra.action !== 'sort') return;
                  const order = Array.isArray(sorter) ? sorter[0] : sorter;
                  update({
                    sort_by: order.order ? String(order.field) : undefined,
                    sort_order: !order.order ? undefined : order.order === 'descend' ? 'desc' : 'asc',
                  });
                }}
                locale={{
                  emptyText: <EmptyState title="暂无数据" />,
                }}
                onRow={(record) => clickableRow(() => link.openInstrument(record.etf_code))}
              />
            </div>
            )}
          </Panel>}
        </>
      )}

      {topTab === 'templates' && <TemplateManagement />}
    </PageShell>
  );
}
