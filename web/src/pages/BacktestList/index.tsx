import { BacktestReview } from '@/components/workflow/Analysis';
import { QueryStatusAlert, readableData } from '@/components/DataFreshnessHint';
import QueryFailure from '@/components/QueryFailure';
import { useState, useMemo, useRef } from 'react';
import {
  Table, Button, Modal, Form, Select, DatePicker, InputNumber, Space, message, Pagination,
} from 'antd';
import './styles.css';
import PageShell from '@/components/PageShell';
import StrategyGuide from '@/components/workflow/StrategyGuide';
import PageHeader from '@/components/PageHeader';
import FilterToolbar from '@/components/FilterToolbar';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import LoadingBlock from '@/components/LoadingBlock';
import { useBacktests } from '@/hooks/useBacktests';
import { useStrategies } from '@/hooks/useStrategies';
import { useEtfOptions } from '@/hooks/useInstrumentList';
import { usePrefersReducedMotion } from '@/hooks/usePrefersReducedMotion';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { clickableRow } from '@/utils/a11y';
import { PlusOutlined, EyeOutlined } from '@ant-design/icons';
import { useNavigate, useSearchParams } from 'react-router-dom';
import dayjs from 'dayjs';
import type { BacktestListItem, BacktestMetrics } from '@/types/backtest';
import type { EtfOptionItem } from '@/api/instrument';

export default function BacktestList() {
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const [searchParams, setSearchParams] = useSearchParams();
  const [manualOpen, setManualOpen] = useState(false);
  const [btPage, setBtPage] = useState(1);
  const [form] = Form.useForm();
  const selectedId = Form.useWatch('strategy_id', form);
  const submitting = useRef(false);
  // Apple Design #14: under reduced motion, suppress antd's default zoom
  // keyframe so the modal opens/closes with an instant cut instead.
  const reducedMotion = usePrefersReducedMotion();
  const modalMotionProps = reducedMotion
    ? { transitionName: '', maskTransitionName: '' }
    : {};

  // Deep-link params: /backtests?strategy_id=N (from StrategyList) filters
  // server-side; /backtests?strategy_type=xxx (from StrategyLibrary) has no
  // backend filter, so it is applied client-side via the strategies list.
  const rawId = searchParams.get('strategy_id');
  const strategyIdParam = rawId && /^[1-9]\d*$/.test(rawId) && Number.isSafeInteger(Number(rawId))
    ? Number(rawId) : undefined;
  const invalidId = rawId !== null && !strategyIdParam;
  const strategyTypeParam = searchParams.get('strategy_type') || undefined;

  const { backtests, isLoading, isError, refetch, create, isCreating } = useBacktests(strategyIdParam);
  const {
    strategies, isLoading: strategiesLoading, isError: strategiesError, refetch: reloadStrategies,
  } = useStrategies();
  const choices = strategies.filter(strategy =>
    (!strategyTypeParam || strategy.strategy_type === strategyTypeParam) &&
    (rawId === null || strategy.id === strategyIdParam));
  const selected = choices.find(strategy => strategy.id === selectedId);
  const missing = !strategiesLoading && !strategiesError && !choices.length;
  const ambiguous = !!strategyTypeParam && choices.length > 1;
  const presetId = choices.length === 1 && (strategyTypeParam || strategyIdParam) ? choices[0].id : undefined;
  const requested = searchParams.get('create') === '1';
  const canCreate = !strategiesLoading && !strategiesError && !missing;
  const isModalOpen = canCreate && (manualOpen || requested);
  // 2026-08-08：改用轻量 options 端点（page_size=10000 触发后端 422）
  const optionsQuery = useEtfOptions();
  const etfOptionsData = readableData(optionsQuery);

  const strategyNameById = useMemo(
    () => new Map<number, string>((strategies || []).map((s: any) => [s.id, s.name])),
    [strategies]
  );

  const displayedBacktests = useMemo(() => {
    if (invalidId) return [];
    if (!strategyTypeParam) return strategyIdParam
      ? backtests.filter(row => row.strategy_id === strategyIdParam) : backtests;
    return backtests.filter(
      (bt) => (!strategyIdParam || bt.strategy_id === strategyIdParam) && strategies.some(
        (s: any) => s.id === bt.strategy_id && s.strategy_type === strategyTypeParam
      )
    );
  }, [backtests, strategies, strategyTypeParam, strategyIdParam, invalidId]);

  const etfOptions = (etfOptionsData || []).map((item: EtfOptionItem) => ({
    label: `${item.code} ${item.name}`,
    value: item.code,
  }));

  // Mobile row-list paginates client-side (desktop table paginates
  // internally). Clamp the page so a shrinking list can't strand the view.
  const MOBILE_PAGE_SIZE = 20;
  const safeBtPage = Math.min(
    btPage,
    Math.max(1, Math.ceil(displayedBacktests.length / MOBILE_PAGE_SIZE)),
  );
  const pagedBacktests = displayedBacktests.slice(
    (safeBtPage - 1) * MOBILE_PAGE_SIZE,
    safeBtPage * MOBILE_PAGE_SIZE,
  );

  interface BacktestCreateFormValues {
    strategy_id: number;
    etf_code: string;
    start_date: dayjs.Dayjs;
    end_date: dayjs.Dayjs;
    initial_capital?: number;
    commission_rate?: number;
    slippage_rate?: number;
    position_size?: number;
  }

  const handleCreate = async (values: BacktestCreateFormValues) => {
    if (submitting.current || !isModalOpen || !selected || selected.id !== values.strategy_id) return;
    submitting.current = true;
    try {
      await create({
        strategy_id: values.strategy_id,
        etf_code: values.etf_code,
        start_date: values.start_date.format('YYYY-MM-DD'),
        end_date: values.end_date.format('YYYY-MM-DD'),
        initial_capital: values.initial_capital ?? 100000,
        commission_rate: values.commission_rate ?? 0.001,
        slippage_rate: values.slippage_rate ?? 0.001,
        position_size: values.position_size ?? 1.0,
      });
      message.success('回测完成');
      closeCreateModal();
    } catch {
      message.error('未能确认回测结果，请先核对回测列表再重试');
    } finally {
      submitting.current = false;
    }
  };

  const showDetail = (id: number) => {
    const filters = new URLSearchParams();
    if (strategyIdParam) filters.set('strategy_id', String(strategyIdParam));
    if (strategyTypeParam) filters.set('strategy_type', strategyTypeParam);
    navigate('/backtests/' + id, { state: { backtestFilters: filters.toString() } });
  };
  const openCreateModal = () => setManualOpen(true);
  function closeCreateModal() {
    setManualOpen(false);
    form.resetFields();
    if (requested) {
      const next = new URLSearchParams(searchParams);
      next.delete('create');
      setSearchParams(next, {replace:true});
    }
  }

  const rowSize = 'small';
  const tableWrapClass = 'ad-table-scroll ad-table-sticky';

  const columns = [
    { title: 'ID', dataIndex: 'id', width: 60, render: (v: number) => <span className="tabular-nums">{v}</span> },
    {
      title: '策略',
      dataIndex: 'strategy_id',
      width: 140,
      render: (v: number) => strategyNameById.get(v) || <span className="tabular-nums">#{v}</span>,
    },
    { title: '标的代码', dataIndex: 'etf_code', width: 100, render: (v: string | null) => v || '-' },
    { title: '起始日期', dataIndex: 'start_date' },
    { title: '结束日期', dataIndex: 'end_date' },
    {
      title: '总收益',
      dataIndex: 'metrics',
      // Missing metrics must not masquerade as 0%; colour real values by sign.
      render: (v: BacktestMetrics | undefined) => {
        const r = v?.total_return;
        if (r == null) return <span className="tabular-nums">-</span>;
        const cls = r > 0 ? 'paper-pnl--rise' : r < 0 ? 'paper-pnl--fall' : 'paper-pnl--neutral';
        return <span className={`tabular-nums ${cls}`}>{`${r.toFixed(2)}%`}</span>;
      },
      width: 100,
    },
    {
      title: '最大回撤',
      dataIndex: 'metrics',
      render: (v: BacktestMetrics | undefined) => {
        const d = v?.max_drawdown;
        return <span className="tabular-nums">{d == null ? '-' : `${d.toFixed(2)}%`}</span>;
      },
      width: 100,
    },
    {
      title: '夏普比率',
      dataIndex: 'metrics',
      render: (v: BacktestMetrics | undefined) => <span className="tabular-nums">{v?.sharpe_ratio?.toFixed?.(2) ?? v?.sharpe_ratio ?? '-'}</span>,
      width: 90,
    },
    { title: '交易次数', dataIndex: 'trade_count', width: 90, render: (v: number) => <span className="tabular-nums">{v}</span> },
    {
      title: '操作',
      render: (_: unknown, record: BacktestListItem) => (
        <Space>
          <Button size="small" icon={<EyeOutlined />} onClick={() => showDetail(record.id)}>
            详情
          </Button>
        </Space>
      ),
      width: 100,
    },
  ];

  if (isError) return <PageShell className="rf-work"><QueryFailure subject="回测列表" retry={refetch} /></PageShell>;

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <PageHeader
        eyebrow="回测"
        title="回测管理"
        description="先核对标的、区间和成本，再比较总收益、最大回撤和交易次数。"
        extra={
          <Button
            type="primary"
            icon={<PlusOutlined />}
            disabled={!canCreate}
            onClick={openCreateModal}
          >
            新建回测
          </Button>
        }
      />
      <StrategyGuide topic="backtests" />

      {(rawId !== null || strategyTypeParam) && <div className="rf-strip">
        <span>当前策略 · {strategyIdParam ? strategyNameById.get(strategyIdParam) || '#'+strategyIdParam : invalidId ? '无效配置编号' : strategyTypeParam}</span>
        <Button size="small" onClick={()=>{setBtPage(1);setSearchParams({});}}>查看全部回测</Button>
      </div>}
      {strategyIdParam && canCreate && choices.length === 1 && <details className="config-summary">
        <summary>核对当前参数与历史样本</summary>
        <p>{Object.entries(choices[0].params ?? {}).map(([k,v]) => k+' '+String(v ?? '未设')).join(' · ') || '未记录独立参数'}</p>
        <p>{isLoading ? '正在读取历史记录…' : '已加载 '+displayedBacktests.length+' 条记录，涉及 '+
          new Set(displayedBacktests.map(row => row.etf_code).filter(Boolean)).size+' 个已标识标的。'}
          每次运行的区间见下表，历史参数以当次记录为准。</p>
      </details>}
      {strategiesError && <QueryFailure subject="策略配置" retry={reloadStrategies} />}
      {missing && (
        <EmptyState className="empty-state--in-card"
          title={rawId !== null ? '无法匹配指定的策略配置' : strategyTypeParam
            ? '该策略类型还没有已保存的配置' : '还没有已保存的策略配置'}
          description={rawId !== null ? '请从我的策略重新选择配置。' : '先在策略库保存配置，再选择标的和回测区间。'}
          action={<Button type="primary" onClick={() => navigate(rawId !== null ? '/strategies' : '/strategy-library')}>
            {rawId !== null ? '查看我的策略' : '去策略库创建配置'}
          </Button>}
        />
      )}
      {strategyTypeParam && <p className="rf-note">
        按当前策略类型筛选最近 50 条回测记录。查看单个配置的历史，请从「我的策略」进入。
      </p>}
      {strategyTypeParam && strategiesLoading ? <LoadingBlock size="md" />
        : (strategyTypeParam && strategiesError) || (missing && !displayedBacktests.length) ? null : <>
      <BacktestReview rows={displayedBacktests} />
      <FilterToolbar title="回测列表" total={`共 ${displayedBacktests.length} 个`} />


      <Panel variant="default" padding="none">
        {!isLoading && displayedBacktests.length === 0 ? (
          // No rows: skip the empty 10-column header and show a direct CTA.
          <div className="ad-p-5">
            <EmptyState
              className="empty-state--in-card"
              title={strategyTypeParam ? "最近记录中没有匹配的回测" : "暂无回测"}
              description={canCreate ? "点击「新建回测」核对配置和区间。" : undefined}
              action={
                canCreate && <Button type="primary" icon={<PlusOutlined />} onClick={openCreateModal}>
                  新建回测
                </Button>
              }
            />
          </div>
        ) : isMobile ? (
          /* Mobile: hairline row-list; row click navigates to the same
             backtest detail page as the desktop 详情 button. */
          <>
            {isLoading ? (
              <LoadingBlock size="md" />
            ) : (
              <div className="row-list">
                {pagedBacktests.map((record) => {
                  const r = record.metrics?.total_return;
                  const returnCls =
                    r == null
                      ? 'paper-pnl--neutral'
                      : r > 0
                        ? 'paper-pnl--rise'
                        : r < 0
                          ? 'paper-pnl--fall'
                          : 'paper-pnl--neutral';
                  const dd = record.metrics?.max_drawdown;
                  return (
                    <div
                      key={record.id}
                      {...clickableRow(() => showDetail(record.id), { role: 'link' })}
                      className="hairline-row hairline-row--clickable backtest-mrow"
                    >
                      <div className="backtest-mrow__main">
                        <div className="backtest-mrow__title">
                          {strategyNameById.get(record.strategy_id) || `#${record.strategy_id}`}
                        </div>
                        <div className="backtest-mrow__meta">
                          <span className="tabular-nums">{record.etf_code || '-'}</span>
                          <span className="tabular-nums">
                            {record.start_date} ~ {record.end_date}
                          </span>
                        </div>
                      </div>
                      <div className="backtest-mrow__side">
                        <span className={`tabular-nums backtest-mrow__return ${returnCls}`}>
                          {r == null ? '-' : `${r.toFixed(2)}%`}
                        </span>
                        <span className="tabular-nums backtest-mrow__dd">
                          回撤 {dd == null ? '-' : `${dd.toFixed(2)}%`}
                        </span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
            <Pagination
              current={safeBtPage}
              pageSize={MOBILE_PAGE_SIZE}
              total={displayedBacktests.length}
              onChange={setBtPage}
              size="small"
              showSizeChanger={false}
              className="backtest-list__pagination"
            />
          </>
        ) : (
          <div className={tableWrapClass}>
            <Table
              dataSource={displayedBacktests}
              columns={columns}
              rowKey="id"
              size={rowSize as any}
              loading={isLoading}
              scroll={{ x: 'max-content' }}
              pagination={{ pageSize: 20 }}
            />
          </div>
        )}
      </Panel>
      </>}

      <Modal
        title="新建回测"
        centered
        styles={{body: {maxHeight: 'calc(100dvh - 180px)', overflowY:'auto', paddingInline:4}}}
        okText="运行回测"
        open={isModalOpen}
        onCancel={closeCreateModal}
        closable={!isCreating}
        maskClosable={false}
        keyboard={!isCreating}
        cancelButtonProps={{disabled: isCreating}}
        okButtonProps={{disabled: !selected || !etfOptions.length}}
        onOk={() => form.submit()}
        confirmLoading={isCreating}
        {...modalMotionProps}
      >
        <Form key={presetId ?? 'new'} form={form} preserve={false} layout="vertical" disabled={isCreating} initialValues={{strategy_id:presetId}} onFinish={handleCreate}>
          {ambiguous && <p className="rf-note">该类型有 {choices.length} 份配置，请手动选择并核对参数。</p>}
          <Form.Item name="strategy_id" label="选择策略" rules={[{ required: true, message: '请选择一份策略配置' }]}>
            <Select
              placeholder="选择已保存的配置"
              options={choices.map(s => ({ label: s.name + ' · #' + s.id, value: s.id }))}
            />
          </Form.Item>
          {selected && <p className="rf-note" role="status" style={{overflowWrap:'anywhere'}}>
            {selected.strategy_type} · {Object.entries(selected.params ?? {}).map(([key, value]) =>
              key + ' = ' + JSON.stringify(value)).join(' · ') || '未设置自定义参数'}
          </p>}
          <QueryStatusAlert query={optionsQuery} label="可选标的" />
          {etfOptionsData && !etfOptions.length && <p role="status">暂无可选标的，请稍后重试。</p>}
          <Form.Item name="etf_code" label="标的代码" rules={[{ required: true }]}>
            <Select
              showSearch
              loading={optionsQuery.isLoading}
              placeholder="输入标的代码或名称搜索"
              options={etfOptions}
              filterOption={(input, option) =>
                (option?.label ?? '').toLowerCase().includes(input.toLowerCase())
              }
            />
          </Form.Item>
          <Form.Item name="start_date" label="开始日期" rules={[{ required: true }]} initialValue={dayjs().subtract(1, 'year')}>
            <DatePicker className="ad-form-input--full" />
          </Form.Item>
          <Form.Item name="end_date" label="结束日期" dependencies={['start_date']}
            rules={[{ required: true }, ({getFieldValue}) => ({
              validator(_, value) {
                const start = getFieldValue('start_date');
                return value && start && value.isBefore(start, 'day')
                  ? Promise.reject(new Error('结束日期不能早于开始日期')) : Promise.resolve();
              },
            })]} initialValue={dayjs()}>
            <DatePicker className="ad-form-input--full" />
          </Form.Item>
          <Form.Item name="initial_capital" label="初始资金" initialValue={100000}>
            <InputNumber className="ad-form-input--full" min={10000} step={10000} />
          </Form.Item>
          <Form.Item name="commission_rate" label="交易成本（单边，0.001 即 0.1%）" initialValue={0.001}>
            <InputNumber className="ad-form-input--full" min={0} max={0.5} step={0.0005} precision={4} />
          </Form.Item>
          <Form.Item name="slippage_rate" label="滑点（单边，0.001 即 0.1%）" initialValue={0.001}>
            <InputNumber className="ad-form-input--full" min={0} max={0.5} step={0.0005} precision={4} />
          </Form.Item>
          <Form.Item name="position_size" label="仓位比例（0.5 为半仓，1 为全仓）" initialValue={1.0}>
            <InputNumber className="ad-form-input--full" min={0} max={1} step={0.05} precision={2} />
          </Form.Item>
        </Form>
      </Modal>
    </PageShell>
  );
}
