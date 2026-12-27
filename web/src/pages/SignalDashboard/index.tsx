import { CandidateBar } from '@/components/workflow/ResearchTools';
import './styles.css';
import { useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import EventSignals from './EventSignals';
import { Table, Select, Row, Col, Space, Pagination } from 'antd';
import {
  CaretUpOutlined,
  CaretDownOutlined,
  MinusOutlined,
} from '@ant-design/icons';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import FilterToolbar from '@/components/FilterToolbar';
import EmptyState from '@/components/EmptyState';
import ThemeTag, { ThemeTagVariant } from '@/components/ThemeTag';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import HelpTrigger from '@/components/HelpTrigger';
import ContextHint from '@/components/ContextHint';
import LoadingBlock from '@/components/LoadingBlock';
import DataFreshnessHint, { QueryStatusAlert, readableData } from '@/components/DataFreshnessHint';
import SignalDetailDrawer from '@/components/SignalDetailDrawer';
import ExportButton from '@/components/ExportButton';
import { useSignals } from '@/hooks/useSignals';
import { useAIHelp } from '@/hooks/useAIHelp';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { clickableRow, clickableProps } from '@/utils/a11y';
import { buildSignalDashboardContext } from '@/utils/helpContext';
import { getQuickQuestions } from '@/utils/helpPrompts';
import { signalDateSummary, signalDay } from '@/utils/signalEvidence';
import type { Signal } from '@/types/signal';

const SIGNAL_VARIANTS: Record<string, ThemeTagVariant> = {
  BUY: 'rise',
  SELL: 'fall',
  HOLD: 'default',
};

const SIGNAL_LABELS: Record<string, string> = {
  BUY: '买入',
  SELL: '卖出',
  HOLD: '持有',
};

/**
 * WCAG SC 1.4.1 (Use of Color): BUY/SELL/HOLD must not rely on color alone.
 * Each variant gets a distinct icon (up / down / minus) that mirrors the
 * semantic direction; combined with the explicit text label, colorblind
 * users still get the signal from shape + words.
 */
const SIGNAL_ICONS: Record<string, React.ReactNode> = {
  BUY: <CaretUpOutlined aria-hidden="true" className="signal-dashboard__type-icon" />,
  SELL: <CaretDownOutlined aria-hidden="true" className="signal-dashboard__type-icon" />,
  HOLD: <MinusOutlined aria-hidden="true" className="signal-dashboard__type-icon" />,
};

const FAMILY_LABELS: Record<string, string> = {
  trend_following: '趋势跟踪',
  mean_reversion: '均值回归',
  momentum: '动量',
  volatility: '波动率',
  volume: '成交量',
  composite: '复合因子',
  cross_sectional: '横截面',
  event: '事件驱动',
};

export default function SignalDashboard() {
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const signalsQuery = useSignals();
  const { isLoading, dataUpdatedAt } = signalsQuery;
  const signals = readableData(signalsQuery);
  const { open } = useAIHelp();
  const [familyFilter, setFamilyFilter] = useState<string>('all');
  const [typeFilter, setTypeFilter] = useState<string>('all');
  const [selectedSignal, setSelectedSignal] = useState<Signal | null>(null);
  // Client-side pagination state for the mobile row-lists (desktop
  // tables keep their own built-in pagination).
  const [signalPage, setSignalPage] = useState(1);
  const items = useMemo<Signal[]>(() => signals?.items ?? [], [signals]);

  const filteredItems = useMemo(() => {
    if (typeFilter === 'all' && familyFilter === 'all') {
      return items;
    }
    return items.filter((item) => {
      if (typeFilter !== 'all' && item.signal_type !== typeFilter) {
        return false;
      }
      if (familyFilter !== 'all' && (item.strategy_family || item.strategy_type) !== familyFilter) {
        return false;
      }
      return true;
    });
  }, [items, typeFilter, familyFilter]);

  const buyCount = filteredItems.filter((s) => s.signal_type === 'BUY').length;
  const sellCount = filteredItems.filter((s) => s.signal_type === 'SELL').length;
  const holdCount = filteredItems.filter((s) => s.signal_type === 'HOLD').length;

  // Mobile row-lists paginate client-side (desktop tables paginate
  // internally). Clamp the page so filtering can't leave an empty view.
  const MOBILE_PAGE_SIZE = 20;
  const safeSignalPage = Math.min(
    signalPage,
    Math.max(1, Math.ceil(filteredItems.length / MOBILE_PAGE_SIZE)),
  );
  const pagedSignals = filteredItems.slice(
    (safeSignalPage - 1) * MOBILE_PAGE_SIZE,
    safeSignalPage * MOBILE_PAGE_SIZE,
  );
  const columns = [
    {
      title: '策略', dataIndex: 'strategy_id',
      render: (id: number, item: Signal) => (
        <span>{FAMILY_LABELS[item.strategy_family || item.strategy_type || ''] || item.strategy_type} #{id}</span>
      ),
    },
    {
      title: '标的',
      dataIndex: 'etf_code',
      render: (_: string, record: Signal) => (
        /* 行点击是开信号抽屉；chip 语义统一为跳标的详情，
           必须 stopPropagation 否则被 onRow 吃掉。 */
        <span
          className="instrument-code-tag--clickable"
          {...clickableProps(
            (e) => {
              e.stopPropagation();
              navigate(`/instruments/${record.etf_code}`);
            },
            { role: 'link' },
          )}
        >
          <InstrumentCodeTag code={record.etf_code} name={record.etf_name} name_zh={record.name_zh} />
        </span>
      ),
    },
    {
      title: '信号日期', dataIndex: 'trade_date',
      render: (v: unknown) => <span className="tabular-nums">{signalDay(v) ?? '—'}</span>,
    },
    {
      title: '行情截至', key: 'as_of_date',
      render: (_: unknown, record: Signal) => {
        const day = signalDay(record.trade_date);
        const anchor = signalDay(record.extra_data?.as_of_date);
        return (
          <span className="tabular-nums">
            {anchor ?? '未记录'}
            {day && anchor && anchor > day && <ThemeTag variant="warning">日期异常</ThemeTag>}
          </span>
        );
      },
    },
    {
      title: '信号',
      dataIndex: 'signal_type',
      render: (v: string) => (
        <ThemeTag variant={SIGNAL_VARIANTS[v]}>
          {/* WCAG SC 1.4.1: icon + text label so meaning isn't color-only */}
          {SIGNAL_ICONS[v]}
          <span>{SIGNAL_LABELS[v] || v}</span>
        </ThemeTag>
      ),
      width: 80,
    },
    {
      title: '强度',
      dataIndex: 'strength',
      width: 80,
      // Tiered tag mirrors the page hint: strength ≥ 70 counts as a strong signal.
      render: (v: number) => (
        <ThemeTag variant={v >= 70 ? 'accent' : 'neutral'}>
          <span className="tabular-nums">{v ?? '—'}</span>
        </ThemeTag>
      ),
    },
    {
      title: '',
      key: 'view-instrument',
      width: 80,
      render: (_: unknown, record: Signal) => (
        <span
          role="link"
          tabIndex={0}
          className="signal-dashboard__view-link"
          onClick={(e) => {
            e.stopPropagation();
            navigate(`/instruments/${record.etf_code}`);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              e.stopPropagation();
              navigate(`/instruments/${record.etf_code}`);
            }
          }}
        >
          查看标的
        </span>
      ),
    },
  ];

  const handleOpenHelp = () => {
    open({
      pageType: 'signal_dashboard',
      pageTitle: '交易信号',
      contextData: buildSignalDashboardContext(filteredItems, columns),
      quickQuestions: getQuickQuestions('signal_dashboard'),
    });
  };

  const familyOptions = [
    { label: '全部家族', value: 'all' },
    ...Object.entries(FAMILY_LABELS).map(([key, label]) => ({ label, value: key })),
  ];

  const typeOptions = [
    { label: '全部信号', value: 'all' },
    { label: '买入', value: 'BUY' },
    { label: '卖出', value: 'SELL' },
    { label: '持有', value: 'HOLD' },
  ];

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <PageHeader
        eyebrow="交易"
        title="信号看板"
        description="在最近 50 条信号中筛选，点击行可核对行情日期与入库时间。"
        extra={<DataFreshnessHint at={signals ? dataUpdatedAt : undefined} prefix="上次刷新" />}
      />

      <div className="phase5c-kpi-strip phase5c-kpi-strip--cols-3">
        {[
          { title: '买入信号', value: buyCount, color: 'rise' },
          { title: '卖出信号', value: sellCount, color: 'fall' },
          { title: '持有信号', value: holdCount, color: 'primary' },
        ].map((m) => (
          <div key={m.title} className="phase5c-kpi-cell">
            <div className="phase5c-kpi-cell__label">{m.title}</div>
            <div className={`phase5c-kpi-cell__value tabular-nums phase5c-kpi-cell__value--${m.color}`}>
              {signals?.items ? m.value : '—'}
            </div>
          </div>
        ))}
      </div>

      <div data-onboard="signals-panel">
        <Panel
          variant="default"
          title="最新交易信号"
          extra={
            <Space size="small">
              <HelpTrigger tooltip="AI 解释信号含义" onClick={handleOpenHelp} />
              <ExportButton
                rows={filteredItems.map(({ extra_data, ...row }) => ({
                  ...row, as_of_date: signalDay(extra_data?.as_of_date),
                }))}
                filename={`signals-${
                  typeFilter !== 'all' || familyFilter !== 'all'
                    ? `${typeFilter}-${familyFilter}`
                    : 'all'
                }`}
                headers={['strategy_id', 'etf_code', 'etf_name', 'trade_date', 'as_of_date', 'signal_type', 'strength', 'strategy_type', 'strategy_family']}
                successPrefix="已导出信号"
              />
            </Space>
          }
        >
          <ContextHint
            hintId="signal-dashboard-table"
            title="信号怎么读"
            placement="top"
            trigger="click"
            content={
              <>
                行情截至指策略使用的最后一根日线日期。强度达到 70 的信号会高亮，分值不代表获利概率。
              </>
            }
          >
            <FilterToolbar total={signals?.items ? filteredItems.length : undefined} className="signal-dashboard__toolbar">
              <Row gutter={[12, 12]}>
                <Col xs={12} sm={8} md={6}>
                  <Select
                    aria-label="信号类型"
                    value={typeFilter}
                    onChange={value => { setTypeFilter(value); setSignalPage(1); }}
                    options={typeOptions}
                    className="ad-w-full"
                  />
                </Col>
                <Col xs={12} sm={8} md={6}>
                  <Select
                    aria-label="策略家族"
                    value={familyFilter}
                    onChange={value => { setFamilyFilter(value); setSignalPage(1); }}
                    options={familyOptions}
                    placeholder="按策略家族筛选"
                    className="ad-w-full"
                  />
                </Col>
              </Row>
            </FilterToolbar>
          </ContextHint>

          <CandidateBar rows={filteredItems.map(s=>({code:s.etf_code,name:s.etf_name}))} />
          {filteredItems.length > 0 && (
            <p className="rf-note">
              {new Set(filteredItems.map(s => s.etf_code)).size} 只标的 · {signalDateSummary(filteredItems)}
            </p>
          )}
          <QueryStatusAlert label="交易信号" query={signalsQuery} />
          {!signals?.items ? (
            signalsQuery.isPending ? <LoadingBlock size="md" /> : signalsQuery.isError ? null : <span>信号数据未知</span>
          ) : isMobile ? (
            /* Mobile: hairline row-list. Row click opens the same
               SignalDetailDrawer as desktop rows. */
            <>
              <div className="row-list">
                {pagedSignals.map((record) => (
                  <div
                    key={record.id}
                    {...clickableRow(() => setSelectedSignal(record), { role: 'button' })}
                    className="hairline-row hairline-row--clickable signal-dashboard-mrow"
                  >
                    <div className="signal-dashboard-mrow__main">
                      <div className="signal-dashboard-mrow__title">
                        <InstrumentCodeTag
                          code={record.etf_code}
                          name={record.etf_name}
                          name_zh={record.name_zh}
                        />
                      </div>
                      <div className="signal-dashboard-mrow__meta">
                        <span className="tabular-nums">信号 {signalDay(record.trade_date) ?? '—'}</span>
                        <span className="tabular-nums">行情 {signalDay(record.extra_data?.as_of_date) ?? '未记录'}</span>
                        {record.strategy_type && (
                          <span>{FAMILY_LABELS[record.strategy_family || record.strategy_type] ?? record.strategy_type}</span>
                        )}
                      </div>
                    </div>
                    <div className="signal-dashboard-mrow__side">
                      <ThemeTag variant={SIGNAL_VARIANTS[record.signal_type]}>
                        {SIGNAL_ICONS[record.signal_type]}
                        <span>{SIGNAL_LABELS[record.signal_type] || record.signal_type}</span>
                      </ThemeTag>
                      <span className="signal-dashboard-mrow__strength tabular-nums">
                        强度 {record.strength ?? '—'}
                      </span>
                    </div>
                  </div>
                ))}
                {filteredItems.length === 0 && !isLoading && (
                  <EmptyState title="暂无信号" description="当前没有符合条件的交易信号" />
                )}
              </div>
              <Pagination
                current={safeSignalPage}
                pageSize={MOBILE_PAGE_SIZE}
                total={filteredItems.length}
                onChange={setSignalPage}
                size="small"
                showSizeChanger={false}
                className="signal-dashboard__pagination"
              />
            </>
          ) : (
          <div className="ad-table-scroll">
            <Table
              dataSource={filteredItems}
              columns={columns}
              rowKey="id"
              size="small"
              loading={isLoading}
              scroll={{ x: 'max-content' }}
              pagination={{ pageSize: 20 }}
              locale={{
                emptyText: <EmptyState title="暂无信号" description="当前没有符合条件的交易信号" />,
              }}
              // Row click opens the signal detail drawer. To navigate to
              // the underlying instrument detail page, use the explicit
              // "查看标的" link in the right-most column.
              onRow={(record) => clickableRow(() => setSelectedSignal(record))}
            />
          </div>
          )}
        </Panel>
      </div>

      <EventSignals layoutReady={!signalsQuery.isPending} />

      <SignalDetailDrawer
        signal={selectedSignal}
        onClose={() => setSelectedSignal(null)}
      />
    </PageShell>
  );
}
