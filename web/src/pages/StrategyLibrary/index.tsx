import { Retry, LocalFilter } from '@/components/workflow/ResearchTools';
import { useMemo, useState } from 'react';
import {
  Button, Form, Input, Modal, Tabs, message, Space,
} from 'antd';
import { BookOutlined, ExperimentOutlined, ThunderboltOutlined } from '@ant-design/icons';
import './styles.css';
import PageShell from '@/components/PageShell';
import StrategyGuide from '@/components/workflow/StrategyGuide';
import PageHeader from '@/components/PageHeader';
import EmptyState from '@/components/EmptyState';
import StrategyCard from '@/components/StrategyCard';
import StrategyParamForm from '@/components/StrategyParamForm';
import InstrumentSelector from '@/components/InstrumentSelector';
import { useStrategyCatalog } from '@/hooks/useStrategyCatalog';
import { useRunStrategy } from '@/hooks/useRunStrategy';
import { useStrategies } from '@/hooks/useStrategies';
import { useIsMobile } from '@/hooks/useBreakpoint';
import type { StrategyCatalogItem, ParamSpec } from '@/types/strategy';
import { useNavigate } from 'react-router-dom';

const FAMILY_TABS = [
  { key: 'all', label: '全部' },
  { key: 'trend_following', label: '趋势跟踪' },
  { key: 'mean_reversion', label: '均值回归' },
  { key: 'momentum', label: '动量' },
  { key: 'volatility', label: '波动率' },
  { key: 'volume', label: '成交量' },
  { key: 'composite', label: '复合因子' },
  { key: 'cross_sectional', label: '横截面' },
  { key: 'event', label: '事件驱动' },
];

export default function StrategyLibrary() {
  const navigate = useNavigate();
  const isMobile = useIsMobile();
  const [activeFamily, setActiveFamily] = useState('all');
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [runModalOpen, setRunModalOpen] = useState(false);
  const [selectedStrategy, setSelectedStrategy] = useState<StrategyCatalogItem | null>(null);
  const [createForm] = Form.useForm();
  const [runForm] = Form.useForm();
  const [runCodes, setRunCodes] = useState<string[]>([]);

  const [term,setTerm]=useState('');
  const { data: catalog,isError,isLoading,refetch } = useStrategyCatalog(
    activeFamily === 'all' ? undefined : activeFamily,
  );
  const { create } = useStrategies();
  const runStrategy = useRunStrategy();

  const strategies = useMemo(() => (catalog || []).filter(s=>[s.strategy_type,s.name,s.family].some(v=>v?.toLowerCase().includes(term.trim().toLowerCase()))), [catalog,term]);

  const handleCreateConfig = (strategy: StrategyCatalogItem) => {
    setSelectedStrategy(strategy);
    createForm.resetFields();
    createForm.setFieldsValue({
      name: strategy.name,
      description: strategy.description,
      strategy_type: strategy.strategy_type,
      params: buildDefaultParams(strategy.param_specs),
      is_active: true,
    });
    setCreateModalOpen(true);
  };

  const handleRunStrategy = (strategy: StrategyCatalogItem) => {
    setSelectedStrategy(strategy);
    runForm.resetFields();
    runForm.setFieldsValue({
      strategy_type: strategy.strategy_type,
      params: buildDefaultParams(strategy.param_specs),
    });
    setRunCodes([]);
    setRunModalOpen(true);
  };

  const handleBacktest = (strategy: StrategyCatalogItem) => {
    // create=1：落地回测列表后自动打开新建弹窗并按 strategy_type 预填，
    // 避免从未创建过配置的策略落到空列表（BacktestList 侧处理预填/引导）
    navigate(`/backtests?strategy_type=${strategy.strategy_type}&create=1`);
  };

  const handleCreateSubmit = async (values: any) => {
    try {
      await create({
        name: values.name,
        description: values.description,
        strategy_type: values.strategy_type,
        params: values.params,
        is_active: values.is_active,
      });
      message.success('策略配置创建成功');
      setCreateModalOpen(false);
      createForm.resetFields();
    } catch {
      message.error('创建失败');
    }
  };

  const handleRunSubmit = async (values: any) => {
    if (runCodes.length === 0) {
      message.warning('请至少选择一个标的');
      return;
    }
    try {
      const res = await runStrategy.mutateAsync({
        strategy_type: values.strategy_type,
        params: values.params,
        etf_codes: runCodes,
      });
      message.success(`运行成功，生成 ${res.signal_count} 个信号`);
      setRunModalOpen(false);
      runForm.resetFields();
      setRunCodes([]);
    } catch {
      message.error('运行失败');
    }
  };

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <PageHeader
        eyebrow="策略"
        title="策略库"
        description="先按策略类型选择模板，保存参数后再选择回测区间。"
        extra={
          <Button icon={<BookOutlined />} onClick={() => navigate('/strategies')}>
            策略管理
          </Button>
        }
      />
      <StrategyGuide topic="library" />

      <Tabs
        activeKey={activeFamily}
        onChange={setActiveFamily}
        items={FAMILY_TABS.map((tab) => ({
          key: tab.key,
          label: tab.label,
        }))}
        className="ad-tabs--padded"
      />

      <div className="strategy-library__section">
        <div className="rf-strip"><LocalFilter label="搜索策略名、类别或标识" value={term} onChange={setTerm} />
          共 {strategies.length} 个策略
        </div>
        {isError ? <Retry label="策略库" onRetry={refetch} /> : isLoading ? <p role="status">加载策略中…</p> :
        !strategies.length && term ? <Button onClick={()=>setTerm('')}>未匹配，清空搜索</Button> : strategies.length === 0 ? (
          <EmptyState
            title="暂无策略模板"
            description="策略模板由后端初始化，请稍后刷新页面或检查网络连接"
          />
        ) : (
          <div className="strategy-library__list">
            {strategies.map((strategy) => (
              <StrategyCard
                key={strategy.strategy_type}
                strategy={strategy}
                onCreateConfig={handleCreateConfig}
                onRunStrategy={handleRunStrategy}
                onBacktest={handleBacktest}
              />
            ))}
          </div>
        )}
      </div>

      <Modal
        title={<Space>
          <ExperimentOutlined />
          创建策略配置：{selectedStrategy?.name}
        </Space>}
        okText="保存配置"
        open={createModalOpen}
        onCancel={() => { setCreateModalOpen(false); createForm.resetFields(); }}
        onOk={() => createForm.submit()}
        width={isMobile ? '100%' : 600}
        // Apple Design #9 Spatial consistency: keep the form mounted through
        // exit so the close transition can animate symmetrically (zoom-out
        // matches zoom-in). Removed destroyOnClose so the overlay exit frame
        // doesn't snap-pop while form nodes unmount.
      >
        <Form form={createForm} layout="vertical" onFinish={handleCreateSubmit}>
          <Form.Item name="strategy_type" hidden>
            <Input />
          </Form.Item>
          <Form.Item name="name" label="策略名称" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={2} />
          </Form.Item>
          {selectedStrategy && (
            <StrategyParamForm paramSpecs={selectedStrategy.param_specs} />
          )}
        </Form>
      </Modal>

      <Modal
        title={<Space>
          <ThunderboltOutlined />
          运行策略：{selectedStrategy?.name}
        </Space>}
        okText="试算信号"
        open={runModalOpen}
        onCancel={() => { setRunModalOpen(false); runForm.resetFields(); setRunCodes([]); }}
        onOk={() => runForm.submit()}
        width={isMobile ? '100%' : 720}
        // Apple Design #9 Spatial consistency: keep mounted so exit animates
        // symmetrically with the enter spring (no destroyOnClose snap).
        confirmLoading={runStrategy.isPending}
      >
        <Form form={runForm} layout="vertical" onFinish={handleRunSubmit}>
          <Form.Item name="strategy_type" hidden>
            <Input />
          </Form.Item>
          <Form.Item label="选择标的" required extra="这里只试算信号数量，不会保存策略配置或触发模拟成交。">
            <InstrumentSelector
              value={runCodes}
              onChange={setRunCodes}
              showPresets
              showPoolImport
              showClear
              maxCount={50}
            />
            {runCodes.length === 0 && (
              <div className="ad-error-hint">
                请至少选择一个标的
              </div>
            )}
          </Form.Item>
          {selectedStrategy && (
            <StrategyParamForm paramSpecs={selectedStrategy.param_specs} />
          )}
        </Form>
      </Modal>
    </PageShell>
  );
}

function buildDefaultParams(paramSpecs: Record<string, ParamSpec>): Record<string, any> {
  return Object.fromEntries(
    Object.entries(paramSpecs).map(([key, spec]) => [key, spec.default]),
  );
}
