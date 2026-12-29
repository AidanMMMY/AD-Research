import client from '@/api/client';
import { Retry } from '@/components/workflow/ResearchTools';
import './styles.css';
import { isAxiosError } from 'axios';
import { useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  Button,
  Dropdown,
  Form,
  Input,
  InputNumber,
  message,
  Modal,
  Popconfirm,
  Select,
  Statistic,
  Table,
} from 'antd';
import {
  PlusOutlined,
  SyncOutlined,
  ThunderboltOutlined,
  DeleteOutlined,
  MoreOutlined,
} from '@ant-design/icons';
import PageShell from '@/components/PageShell';
import StrategyGuide from '@/components/workflow/StrategyGuide';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import LoadingBlock from '@/components/LoadingBlock';
import EmptyState from '@/components/EmptyState';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import ThemeTag from '@/components/ThemeTag';
import HelpPopover from '@/components/HelpPopover';
import { useSettingsStore } from '@/stores/settings';
import { useIsMobile } from '@/hooks/useBreakpoint';
import {
  usePaperAccounts,
  usePaperAccount,
  useCreateAccount,
  useDeleteAccount,
  usePaperOrders,
  usePlaceOrder,
  usePaperPositions,
  usePaperPnL,
  useSyncMarketValues,
  useAutoTrade,
} from '@/hooks/usePaperTrading';
import type { PaperOrder, PaperPosition } from '@/types/trading';

// Keep decimal input as text through submission. NUMERIC(18,8) exceeds JS precision.
const orderNumber = {
  pattern: /^(?=[0-9.]*[1-9])(?:[0-9]{1,10}(?:[.][0-9]{1,8})?|[.][0-9]{1,8})$/,
  message: '请输入正数，整数最多 10 位，小数最多 8 位',
};

/** Provider quotes keep their original unit. The paper ledger performs no FX conversion. */
function fmtAmount(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(Number(v))) return '—';
  return Number(v).toLocaleString('en-US', {minimumFractionDigits:2, maximumFractionDigits:8});
}

function fmtPnL(v: number | null | undefined): { text: string; color: string } {
  if (v == null) return { text: '-', color: 'var(--text-tertiary)' };
  const sign = v >= 0 ? '+' : '';
  return {
    text: `${sign}${fmtAmount(v)}`,
    color: v > 0 ? 'var(--color-rise)' : v < 0 ? 'var(--color-fall)' : 'var(--text-tertiary)',
  };
}

function fmtPercent(v: number | null | undefined): { text: string; color: string } {
  if (v == null) return { text: '-', color: 'var(--text-tertiary)' };
  const sign = v >= 0 ? '+' : '';
  return {
    text: `${sign}${Number(v).toFixed(2)}%`,
    color: v > 0 ? 'var(--color-rise)' : v < 0 ? 'var(--color-fall)' : 'var(--text-tertiary)',
  };
}

function formatDateTime(v: string | null | undefined): string {
  if (!v) return '-';
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return '-';
  return d.toLocaleString('zh-CN');
}

/** 模拟订单状态枚举 → 中文 + ThemeTag variant（与 Portfolio 的 PAPER_STATUS_MAP 同款写法） */
const PAPER_ORDER_STATUS_MAP: Record<
  string,
  { label: string; variant: 'success' | 'accent' | 'neutral' | 'error' }
> = {
  filled: { label: '已成交', variant: 'success' },
  pending: { label: '待成交', variant: 'accent' },
  cancelled: { label: '已撤销', variant: 'neutral' },
  rejected: { label: '已拒绝', variant: 'error' },
};

export default function PaperTrading() {
  const mode = useSettingsStore((s) => s.mode);
  const isMobile = useIsMobile();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { data: accountsData, isLoading: accountsLoading, isError: accountsFailed, refetch: reloadAccounts } = usePaperAccounts();
  const accounts = accountsData?.items || [];

  const requestedAccount = searchParams.get('account');
  const selectedAccountId = requestedAccount == null ? accounts[0]?.id
    : accounts.find(row => row.id === Number(requestedAccount))?.id;
  const setSelectedAccountId = (id?: number) => {
    const params = new URLSearchParams(searchParams);
    params.delete('create');
    if (id == null) params.delete('account');
    else params.set('account', String(id));
    setSearchParams(params, { replace: true });
  };

  const {
    data: account,
    isLoading: accountLoading, isError: accountFailed, refetch: reloadAccount,
  } = usePaperAccount(selectedAccountId);
  const { data: positions, isLoading: positionsLoading, isError: positionsFailed, refetch: reloadPositions } =
    usePaperPositions(selectedAccountId);
  const { data: orders, isLoading: ordersLoading, isError: ordersFailed, refetch: reloadOrders } =
    usePaperOrders(selectedAccountId, 50);
  const { data: pnl, isLoading: pnlLoading, isError: pnlFailed, refetch: reloadPnl } = usePaperPnL(selectedAccountId);

  const createAccount = useCreateAccount();
  const deleteAccount = useDeleteAccount();
  const placeOrder = usePlaceOrder();
  const syncMarket = useSyncMarketValues();
  const autoTrade = useAutoTrade();

  const createModalOpen = searchParams.get('create') === '1';
  const setCreateModalOpen = (open: boolean) => {
    if (createAccount.isPending) return;
    const params = new URLSearchParams(searchParams);
    if (open) params.set('create','1');
    else params.delete('create');
    setSearchParams(params, {replace:true});
  };
  const [orderModalOpen, setOrderModalOpen] = useState(false);
  const [signalAccount, setSignalAccount] = useState<number>();
  const [createForm] = Form.useForm();
  const [orderForm] = Form.useForm();

  // --- Handlers ---
  const handleCreateAccount = async (values: { name: string; currency:string; initial_balance: number }) => {
    try {
      const res = await createAccount.mutateAsync({
        name: values.name,
        initial_balance: values.initial_balance,
        currency: values.currency,
      });
      message.success(`账户 "${res.data.name}" 创建成功`);
      setSelectedAccountId(res.data.id);
      createForm.resetFields();
    } catch {
      message.error('创建账户失败');
    }
  };

  const handlePlaceOrder = async (values: {
    instrument_code: string;
    order_type: 'BUY' | 'SELL';
    quantity: string;
    price?: string;
  }) => {
    if (!selectedAccountId) return;
    try {
      await placeOrder.mutateAsync({
        accountId: selectedAccountId,
        data: {...values, instrument_code: values.instrument_code.trim(), price: values.price || undefined},
      });
      message.success(`${values.order_type === 'BUY' ? '买入' : '卖出'} 订单已成交`);
      setOrderModalOpen(false);
      orderForm.resetFields();
    } catch (err) {
      const response = isAxiosError(err) ? err.response : undefined;
      const detail = response?.data?.detail;
      if (response?.status === 422) message.error('请核对标的代码、数量与限价');
      else if (response?.status === 400 && typeof detail === 'string') message.error(detail);
      else message.error('未能确认模拟成交结果，请先核对订单记录');
    }
  };

  const handleSync = async () => {
    if (!selectedAccountId) return;
    try {
      const res = await syncMarket.mutateAsync(selectedAccountId);
      message.success(`已更新 ${res.data.updated} 个仓位的市值`);
    } catch {
      message.error('同步失败');
    }
  };

  const handleAutoTrade = async () => {
    if (!selectedAccountId || signalAccount !== selectedAccountId || autoTrade.isPending) return;
    try {
      const res = await autoTrade.mutateAsync({ accountId: selectedAccountId });
      message.success(`本次模拟完成，执行了 ${res.data.length} 笔订单`);
    } catch {
      message.error('未能确认模拟执行结果，请先核对订单记录');
    } finally {
      setSignalAccount(undefined);
    }
  };

  const handleDeleteAccount = async (id: number) => {
    try {
      await deleteAccount.mutateAsync(id);
      message.success('账户已归档');
      if (selectedAccountId === id) {
        setSelectedAccountId(undefined);
      }
    } catch {
      message.error('删除失败');
    }
  };

  // --- Position table columns ---
  const positionColumns = [
    {
      title: '标的',
      dataIndex: 'instrument_code',
      key: 'code',
      render: (_: unknown, r: PaperPosition) => (
        // 与订单表一致：统一 InstrumentCodeTag 可点 chip，跳标的详情页
        // （表格无 onRow，无需 stopPropagation）。
        <button
          type="button"
          className="instrument-code-tag--clickable instrument-code-tag--button"
          onClick={() => navigate(`/instruments/${r.instrument_code}`)}
        >
          <InstrumentCodeTag code={r.instrument_code} name={r.instrument_name} />
        </button>
      ),
    },
    {
      title: '持仓量',
      dataIndex: 'quantity',
      key: 'qty',
      render: (v: number) => <span className="font-mono">{v}</span>,
    },
    {
      title: <HelpPopover termKey="avg_cost" mode={mode}>均价</HelpPopover>,
      dataIndex: 'avg_cost',
      key: 'avg',
      responsive: ['md'] as ('md' | 'lg' | 'xl' | 'xxl')[],
      render: (v: number) => <span className="font-mono">{fmtAmount(v)}</span>,
    },
    {
      title: '现价',
      dataIndex: 'current_price',
      key: 'price',
      responsive: ['md'] as ('md' | 'lg' | 'xl' | 'xxl')[],
      render: (v: number | null) => <span className="font-mono">{fmtAmount(v)}</span>,
    },
    {
      title: <HelpPopover termKey="market_value" mode={mode}>市值</HelpPopover>,
      dataIndex: 'market_value',
      key: 'mv',
      render: (v: number | null, row: PaperPosition) => (
        <span className="font-mono ad-font-semibold">{fmtAmount(v)}{v!=null && row.current_price==null && <small> · 旧估值</small>}</span>
      ),
    },
    {
      title: <HelpPopover termKey="unrealized_pnl" mode={mode}>未实现盈亏</HelpPopover>,
      dataIndex: 'unrealized_pnl',
      key: 'upnl',
      render: (v: number | null, r: PaperPosition) => {
        const p = fmtPnL(v);
        const pct = fmtPercent(r.pnl_pct);
        const cls = p.color.includes('--color-rise')
          ? 'paper-pnl--rise'
          : p.color.includes('--color-fall')
            ? 'paper-pnl--fall'
            : 'paper-pnl--neutral';
        return (
          <span className={`font-mono ad-font-semibold ${cls}`}>
            {p.text} ({pct.text})
          </span>
        );
      },
    },
    {
      title: <HelpPopover termKey="realized_pnl" mode={mode}>已实现盈亏</HelpPopover>,
      dataIndex: 'realized_pnl',
      key: 'rpnl',
      responsive: ['md'] as ('md' | 'lg' | 'xl' | 'xxl')[],
      render: (v: number | null) => {
        const p = fmtPnL(v);
        const cls = p.color.includes('--color-rise')
          ? 'paper-pnl--rise'
          : p.color.includes('--color-fall')
            ? 'paper-pnl--fall'
            : 'paper-pnl--neutral';
        return (
          <span className={`font-mono ${cls}`}>{p.text}</span>
        );
      },
    },
  ];

  // --- Order table columns ---
  const orderColumns = [
    {
      title: '时间',
      dataIndex: 'created_at',
      key: 'time',
      responsive: ['md'] as ('md' | 'lg' | 'xl' | 'xxl')[],
      render: (v: string | null) => formatDateTime(v),
    },
    {
      title: '方向',
      dataIndex: 'order_type',
      key: 'type',
      render: (v: string) => (
        <span className={v === 'BUY' ? 'phase5c-order-side--buy' : 'phase5c-order-side--sell'}>
          {v === 'BUY' ? '买入' : '卖出'}
        </span>
      ),
    },
    {
      title: '标的',
      dataIndex: 'instrument_code',
      key: 'code',
      render: (_: string, r: PaperOrder) => (
        <button
          type="button"
          className="instrument-code-tag--clickable instrument-code-tag--button"
          onClick={() => navigate(`/instruments/${r.instrument_code}`)}
        >
          <InstrumentCodeTag code={r.instrument_code} name={r.instrument_name} />
        </button>
      ),
    },
    {
      title: '数量',
      dataIndex: 'quantity',
      key: 'qty',
      render: (v: number) => <span className="font-mono">{v}</span>,
    },
    {
      title: '价格',
      dataIndex: 'price',
      key: 'price',
      render: (v: number | null) => <span className="font-mono">{fmtAmount(v)}</span>,
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      render: (v: string) => {
        // 状态枚举中文化 + ThemeTag（不再裸英文 phase5c-status 色块）
        const meta = PAPER_ORDER_STATUS_MAP[v] ?? { label: v, variant: 'neutral' as const };
        return <ThemeTag variant={meta.variant}>{meta.label}</ThemeTag>;
      },
    },
  ];

  // --- Render ---
  return (
    <PageShell className="rf-work" maxWidth="wide">
      <PageHeader
        eyebrow="模拟账户"
        title="模拟交易"
        description="仅使用虚拟资金。定时执行需按账户单独开启。旧账户的跨币种历史记录未经换汇，不能视为单一币种回报。"
        extra={
          <Button type="primary" icon={<PlusOutlined />} disabled={accountsLoading || accountsFailed} onClick={() => setCreateModalOpen(true)}>
            创建账户
          </Button>
        }
      />
      <StrategyGuide topic="paper" />

      {accountsFailed ? <Retry label="模拟账户" onRetry={reloadAccounts} /> : accountsLoading ? <p role="status">读取账户中…</p> : accounts.length === 0 ? (
        <div className="phase5c-account-selector" data-onboard="paper-account">
          <EmptyState
            title="还没有模拟账户"
            description="先选市场与虚拟本金，创建后可手动模拟下单，再查看持仓与收益。"
            action={
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateModalOpen(true)}>
                创建第一个账户
              </Button>
            }
          />
        </div>
      ) : (
          <div className="phase5c-account-selector paper-account-bar" data-onboard="paper-account">
            {accountsLoading ? (
              <LoadingBlock size="sm" />
            ) : (
              <>
                <Select
                  value={selectedAccountId}
                  placeholder={requestedAccount ? '原账户不可用，请重新选择' : '选择账户'}
                  onChange={setSelectedAccountId}
                  className="phase5c-select--lg"
                  style={isMobile ? { width: '100%' } : undefined}
                  options={accounts.map((a) => ({
                    value: a.id,
                    label: (
                      <span>
                        {a.name} · {a.currency}
                        <span className="font-mono ad-ml-2 ad-text-tertiary">
                          {fmtAmount(a.total_value)}
                        </span>
                      </span>
                    ),
                  }))}
                />
                {account && account.id === selectedAccountId && <Popconfirm
                  title={account.scheduled_since?'关闭每日信号模拟？':'开启每日信号模拟？'}
                  description={account.name+' · '+account.currency+' · 每天北京时间 09:30 按本账户可用的公开及个人买卖信号模拟。可能生成多笔虚拟成交。'}
                  onConfirm={async()=>{
                    try {
                      await client.put('/paper-trading/accounts/'+account.id+'/schedule',null,{params:{enabled:!account.scheduled_since}});
                      await Promise.all([reloadAccounts(),reloadAccount()]);
                    } catch { message.error('未确认定时设置，请刷新检查'); }
                  }}>
                  <Button>每日模拟 · {account.scheduled_since?'已开启':'已关闭'}</Button>
                </Popconfirm>}
                {selectedAccountId && (
                  <div className="paper-account-bar__actions">
                    {isMobile ? (
                      <>
                        <Button
                          icon={<PlusOutlined />}
                          onClick={() => setOrderModalOpen(true)}
                          type="primary"
                        >
                          下单
                        </Button>
                        <Button
                          icon={<SyncOutlined />}
                          onClick={handleSync}
                          loading={syncMarket.isPending}
                          aria-label="刷新市值"
                        />
                        <Button
                          icon={<ThunderboltOutlined />}
                          onClick={() => setSignalAccount(selectedAccountId)}
                          loading={autoTrade.isPending}
                          aria-label="按信号模拟"
                        />
                        <Dropdown
                          trigger={['click']}
                          menu={{
                            items: [
                              {
                                key: 'archive',
                                icon: <DeleteOutlined />,
                                label: '归档账户',
                                danger: true,
                                disabled: deleteAccount.isPending,
                                onClick: () => {
                                  Modal.confirm({
                                    title: '确认归档该账户？',
                                    content:
                                      '归档后账户将不可见，相关持仓与订单记录仍保留。',
                                    okText: '确认归档',
                                    cancelText: '取消',
                                    okButtonProps: { danger: true },
                                    onOk: () => handleDeleteAccount(selectedAccountId),
                                  });
                                },
                              },
                            ],
                          }}
                        >
                          <Button icon={<MoreOutlined />} aria-label="更多操作" />
                        </Dropdown>
                      </>
                    ) : (
                      <>
                        <Button
                          icon={<PlusOutlined />}
                          onClick={() => setOrderModalOpen(true)}
                          type="primary"
                        >
                          手动下单
                        </Button>
                        <Button
                          icon={<SyncOutlined />}
                          onClick={handleSync}
                          loading={syncMarket.isPending}
                        >
                          刷新市值
                        </Button>
                        <Button
                          icon={<ThunderboltOutlined />}
                          onClick={() => setSignalAccount(selectedAccountId)}
                          loading={autoTrade.isPending}
                        >
                          按信号模拟
                        </Button>
                        <Popconfirm
                          title="确认归档该账户？"
                          description="归档后账户将不可见，相关持仓与订单记录仍保留。"
                          onConfirm={() => handleDeleteAccount(selectedAccountId)}
                          okText="确认归档"
                          cancelText="取消"
                        >
                          <Button
                            icon={<DeleteOutlined />}
                            danger
                            loading={deleteAccount.isPending}
                          >
                            归档账户
                          </Button>
                        </Popconfirm>
                      </>
                    )}
                  </div>
                )}
              </>
            )}
          </div>
      )}

      {selectedAccountId && (
        <>
          {/* 桌面去卡片化（2026-07-29）：5 张统计卡合并为一个 KPI strip
              Panel — hairline 分隔的指标行，tabular-nums 大数字，
              卡片容器退场。Panel 间距统一走 .ad-panel+.ad-panel 兄弟规则，
              不再叠加 phase5c-section 的 margin-bottom。 */}
          <Panel title={account?.currency ? '账户概览 · 账本标记 ' + account.currency + '（未换汇）' : '账户概览'}>
            {positions?.some(row=>row.current_price == null) && (
              <p role="status">部分持仓暂无有效报价，汇总可能沿用上次估值。</p>
            )}
            {accountFailed && <Retry label="账户" onRetry={reloadAccount} />}
            {pnlFailed && <Retry label="盈亏" onRetry={reloadPnl} />}
            <div className="kpi-strip paper-kpi-strip">
              <div className="kpi-cell">
                <Statistic
                  title="总权益"
                  value={pnl?.total_equity ?? account?.total_value ?? '—'}
                  precision={2}
                  loading={pnlLoading && accountLoading}
                />
              </div>
              <div className="kpi-cell">
                <Statistic
                  title="可用现金"
                  value={account?.cash ?? '—'}
                  precision={2}
                  loading={accountLoading}
                />
              </div>
              <div className="kpi-cell">
                <Statistic
                  title="持仓市值"
                  value={pnl?.market_value ?? '—'}
                  precision={2}
                  loading={pnlLoading}
                />
              </div>
              <div className="kpi-cell">
                <div className={pnl && pnl.total_pnl > 0 ? 'phase5c-pnl-stat--rise' : pnl && pnl.total_pnl < 0 ? 'phase5c-pnl-stat--fall' : 'phase5c-pnl-stat--neutral'}>
                  <Statistic
                    title="总盈亏"
                    value={pnl?.total_pnl != null ? Math.abs(pnl.total_pnl) : '—'}
                    precision={2}
                    prefix={pnl?.total_pnl == null ? '' : pnl.total_pnl >= 0 ? '+' : '-'}
                    loading={pnlLoading}
                  />
                </div>
                {pnl?.pnl_pct != null && (
                  <div className={pnl.pnl_pct > 0 ? 'phase5c-pnl-pct--rise' : pnl.pnl_pct < 0 ? 'phase5c-pnl-pct--fall' : 'phase5c-pnl-pct--neutral'}>
                    {pnl.pnl_pct >= 0 ? '+' : ''}
                    {Number(pnl.pnl_pct).toFixed(2)}%
                  </div>
                )}
              </div>
              <div className="kpi-cell">
                <Statistic
                  title="交易次数"
                  value={pnl?.trade_count ?? '—'}
                  loading={pnlLoading}
                />
                {pnl?.win_rate != null && (
                  <div className="ad-text-small ad-text-tertiary">
                    胜率: {(pnl.win_rate * 100).toFixed(0)}%
                  </div>
                )}
              </div>
            </div>
          </Panel>

          <Panel title="当前持仓" variant="default" className="phase5c-section">
            <div className="phase5c-table-wrap">
              {positionsFailed ? <Retry label="持仓" onRetry={reloadPositions} /> : positionsLoading ? (
                <LoadingBlock size="md" className="phase5c-skeleton-pad" />
              ) : positions && positions.length > 0 ? (
                <Table
                  columns={positionColumns}
                  dataSource={positions}
                  rowKey="id"
                  pagination={false}
                  size="small"
                  scroll={{ x: 'max-content' }}
                />
              ) : (
                <EmptyState
                  className="empty-state--in-card"
                  title="暂无持仓"
                  description="当前账户没有持仓记录"
                />
              )}
            </div>
          </Panel>

          <Panel title="最近订单" variant="default">
            <div className="phase5c-table-wrap">
              {ordersFailed ? <Retry label="订单" onRetry={reloadOrders} /> : ordersLoading ? (
                <LoadingBlock size="md" className="phase5c-skeleton-pad" />
              ) : orders && orders.items.length > 0 ? (
                <Table
                  columns={orderColumns}
                  dataSource={orders.items}
                  rowKey="id"
                  pagination={{ pageSize: 20, size: 'small' }}
                  size="small"
                  scroll={{ x: 'max-content' }}
                />
              ) : (
                <EmptyState
                  className="empty-state--in-card"
                  title="暂无订单"
                  description="当前账户没有订单记录"
                />
              )}
            </div>
          </Panel>
        </>
      )}

      <Modal
        title="创建模拟账户"
        okText="创建模拟账户"
        open={createModalOpen && !accountsLoading && !accountsFailed}
        onCancel={() => setCreateModalOpen(false)}
        onOk={() => createForm.submit()}
        confirmLoading={createAccount.isPending}
        width={isMobile ? '100%' : 520}
        destroyOnClose
      >
        <Form
          form={createForm} preserve={false} disabled={createAccount.isPending}
          layout="vertical"
          onFinish={handleCreateAccount}
          initialValues={{ name: '', currency:'USD', initial_balance: 10000 }}
        >
          <Form.Item
            name="name"
            label="账户名称"
            rules={[{ required: true, message: '请输入账户名称' }]}
          >
            <Input placeholder="例如：趋势策略练习" />
          </Form.Item>
          <Form.Item name="currency" label="模拟市场与账本" rules={[{required:true}]}>
            <Select options={[{value:'USD',label:'美元 · 美股及 ETF'},{value:'CNY',label:'人民币 · 沪深 ETF'},{value:'USDT',label:'USDT · 数字资产交易对'}]} />
          </Form.Item>
          <Form.Item
            name="initial_balance"
            label="初始模拟资金"
            extra="每个账户独立计价。不跨币种模拟，创建后定时执行默认关闭。"
            rules={[{ required: true, message: '请输入初始资金' }]}
          >
            <InputNumber min={100} max={10000000} className="phase5c-form-input--full" />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="确认按今日信号模拟成交？"
        open={signalAccount != null && signalAccount === selectedAccountId}
        onCancel={() => setSignalAccount(undefined)}
        onOk={handleAutoTrade}
        okText="确认模拟执行"
        cancelText="取消"
        confirmLoading={autoTrade.isPending}
      >
        <p>本次只更新模拟账户「{accounts.find(a=>a.id===signalAccount)?.name}」，不涉及真实资金。</p>
        <p>将尝试处理当日符合条件的信号，忽略看板筛选。买入按强度分配，卖出会尝试清空该标的模拟持仓。</p>
        <p>已成交或待处理的同一信号会跳过，不同信号可能涉及同一标的。请先核对模拟订单。跨币种金额未换汇。</p>
      </Modal>
      <Modal
        title="手动下单"
        okText="提交模拟委托"
        open={orderModalOpen}
        onCancel={() => setOrderModalOpen(false)}
        onOk={() => orderForm.submit()}
        confirmLoading={placeOrder.isPending}
        width={isMobile ? '100%' : 520}
        destroyOnClose
      >
        <Form
          form={orderForm}
          layout="vertical"
          onFinish={handlePlaceOrder}
          initialValues={{ order_type: 'BUY', quantity: '0.01' }}
        >
          <Form.Item
            name="instrument_code"
            label="标的代码"
            extra="美股证券用 .US，沪深目前仅有 ETF 报价。港股暂不支持。请勿用 .US 后缀代指数字货币。"
            rules={[{ required: true, whitespace: true, max: 20, message: '请输入不超过 20 个字符的标的代码' }]}
          >
            <Input placeholder="输入标的库中的完整代码" />
          </Form.Item>
          <Form.Item
            name="order_type"
            label="方向"
            rules={[{ required: true }]}
          >
            <Select
              options={[
                { value: 'BUY', label: '买入' },
                { value: 'SELL', label: '卖出' },
              ]}
            />
          </Form.Item>
          <Form.Item
            name="quantity"
            label="数量"
            rules={[{ required: true, message: '请输入数量' }, orderNumber]}
          >
            <Input inputMode="decimal" autoComplete="off" />
          </Form.Item>
          <Form.Item name="price" label="限价（留空使用市价）" rules={[orderNumber]}
            extra="仅检查本次报价。满足限价时按填写的限价模拟成交，未满足时不会挂单等待。">
            <Input inputMode="decimal" autoComplete="off" placeholder="市价" />
          </Form.Item>
        </Form>
      </Modal>
    </PageShell>
  );
}
