import { BacktestReview } from '@/components/workflow/Analysis';
import QueryFailure from '@/components/QueryFailure';
import { useState, useMemo, useEffect } from 'react';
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
  // Apple Design #14: under reduced motion, suppress antd's default zoom
  // keyframe so the modal opens/closes with an instant cut instead.
  const reducedMotion = usePrefersReducedMotion();
  const modalMotionProps = reducedMotion
    ? { transitionName: '', maskTransitionName: '' }
    : {};

  // Deep-link params: /backtests?strategy_id=N (from StrategyList) filters
  // server-side; /backtests?strategy_type=xxx (from StrategyLibrary) has no
  // backend filter, so it is applied client-side via the strategies list.
  const strategyIdParam = Number(searchParams.get('strategy_id')) || undefined;
  const strategyTypeParam = searchParams.get('strategy_type') || undefined;

  const { backtests, isLoading, isError, refetch, create, isCreating } = useBacktests(strategyIdParam);
  const { strategies, isLoading: strategiesLoading } = useStrategies();
  // 2026-08-08：改用轻量 options 端点（page_size=10000 触发后端 422）
  const { data: etfOptionsData, isLoading: etfLoading } = useEtfOptions();

  const strategyNameById = useMemo(
    () => new Map<number, string>((strategies || []).map((s: any) => [s.id, s.name])),
    [strategies]
  );

  const displayedBacktests = useMemo(() => {
    if (!strategyTypeParam) return backtests;
    return backtests.filter(
      (bt) => (strategies || []).some(
        (s: any) => s.id === bt.strategy_id && s.strategy_type === strategyTypeParam
      )
    );
  }, [backtests, strategies, strategyTypeParam]);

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
      message.error('回测失败');
    }
  };

  // A strategy link opens a draft. Submitting a backtest always requires confirmation.
  const requested = searchParams.get('create') === '1';
  const matched = strategyTypeParam ? strategies?.find(s => s.strategy_type === strategyTypeParam) : undefined;
  const presetId = strategyIdParam ?? matched?.id;
  const missing = !!strategyTypeParam && !matched;
  const isModalOpen = manualOpen || (requested && !strategiesLoading && !missing);

  useEffect(() => {
    if (requested && !strategiesLoading && missing) {
      message.warning('该策略类型还没有已保存的配置，请先在策略库创建配置后再回测');
    }
  }, [requested, strategiesLoading, missing]);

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
          <Button size="small" icon={<EyeOutlined />} onClick={() => navigate(`/backtests/${record.id}`)}>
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
            onClick={openCreateModal}
          >
            新建回测
          </Button>
        }
      />
      <StrategyGuide topic="backtests" />

      {(strategyIdParam || strategyTypeParam) && <div className="rf-strip">
        <span>当前策略 · {strategyIdParam ? strategyNameById.get(strategyIdParam) || '#'+strategyIdParam : strategyTypeParam}</span>
        <Button size="small" onClick={()=>{setBtPage(1);setSearchParams({});}}>查看全部回测</Button>
      </div>}
      <BacktestReview rows={displayedBacktests} />
      <FilterToolbar title="回测列表" total={`共 ${displayedBacktests.length} 个`} />


      <Panel variant="default" padding="none">
        {!isLoading && displayedBacktests.length === 0 ? (
          // No rows: skip the empty 10-column header and show a direct CTA.
          <div className="ad-p-5">
            {strategyTypeParam &&
            !(strategies || []).some((s: any) => s.strategy_type === strategyTypeParam) ? (
              /* 从策略库跳入但该策略类型尚无配置：给出去策略库建配置的入口，
                 而不是一个点开也选不到策略的新建弹窗 */
              <EmptyState
                className="empty-state--in-card"
                title="该策略类型还没有已保存的配置"
                description="先到策略库为该策略创建配置，再回来运行回测"
                action={
                  <Button
                    type="primary"
                    icon={<PlusOutlined />}
                    onClick={() => navigate('/strategy-library')}
                  >
                    去策略库创建配置
                  </Button>
                }
              />
            ) : (
            <EmptyState
            className="empty-state--in-card"
              title="暂无回测"
              description="点击「新建回测」创建第一个回测任务"
              action={
                <Button type="primary" icon={<PlusOutlined />} onClick={openCreateModal}>
                  新建回测
                </Button>
              }
            />
            )}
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
                      {...clickableRow(() => navigate(`/backtests/${record.id}`), { role: 'link' })}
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

      <Modal
        title="新建回测"
        okText="运行回测"
        open={isModalOpen}
        onCancel={closeCreateModal}
        onOk={() => form.submit()}
        confirmLoading={isCreating}
        {...modalMotionProps}
      >
        <Form key={presetId ?? 'new'} form={form} layout="vertical" initialValues={{strategy_id:presetId}} onFinish={handleCreate}>
          <Form.Item name="strategy_id" label="选择策略" rules={[{ required: true }]}>
            <Select
              placeholder="选择策略"
              options={strategies?.map((s: any) => ({ label: s.name, value: s.id }))}
            />
          </Form.Item>
          <Form.Item name="etf_code" label="标的代码" rules={[{ required: true }]}>
            <Select
              showSearch
              loading={etfLoading}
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
          <Form.Item name="end_date" label="结束日期" rules={[{ required: true }]} initialValue={dayjs()}>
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
