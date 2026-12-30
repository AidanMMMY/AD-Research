import { Retry, LocalFilter } from '@/components/workflow/ResearchTools';
import { useMemo, useRef, useState } from 'react';
import {
  Button, Form, Input, Modal, Select, message, Space,
} from 'antd';
import { ExperimentOutlined, ThunderboltOutlined } from '@ant-design/icons';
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
import { useNavigate, useSearchParams } from 'react-router-dom';

const FAMILIES = [
  { key: 'all', label: '全部类别' },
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
  const [query, setQuery] = useSearchParams();
  const activeFamily = FAMILIES.find(item => item.key === query.get('family'))?.key ?? 'all';
  const setActiveFamily = (family: string) => {
    const next = new URLSearchParams(query);
    if (family === 'all') next.delete('family');
    else next.set('family',family);
    setQuery(next, {replace:true});
  };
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
  const { create, strategies: configs, isLoading: loadingConfigs, isError: configsFailed } = useStrategies();
  const [continueToTest, setContinueToTest] = useState(false);
  const [saved, setSaved] = useState<{id:number; name:string}>();
  const [saving, setSaving] = useState(false);
  const submitting = useRef(false);
  const runStrategy = useRunStrategy();

  const strategies = useMemo(() => (catalog || []).filter(s=>[s.strategy_type,s.name,s.family].some(v=>v?.toLowerCase().includes(term.trim().toLowerCase()))), [catalog,term]);

  const handleCreateConfig = (strategy: StrategyCatalogItem, backtest = false) => {
    setContinueToTest(backtest);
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
    if (!loadingConfigs && !configsFailed && !configs.some(c => c.strategy_type === strategy.strategy_type)) {
      handleCreateConfig(strategy, true);
      return;
    }
    navigate('/backtests?strategy_type=' + encodeURIComponent(strategy.strategy_type) + '&create=1');
  };

  const handleCreateSubmit = async (values: any) => {
    if (submitting.current) return;
    submitting.current = true;
    setSaving(true);
    try {
      const { data } = await create({
        name: values.name,
        description: values.description,
        strategy_type: values.strategy_type,
        params: values.params,
        is_active: values.is_active,
      });
      setCreateModalOpen(false);
      createForm.resetFields();
      if (Number.isSafeInteger(data?.id) && data.id > 0) {
        if (continueToTest) navigate('/backtests?strategy_id=' + data.id + '&create=1');
        else setSaved({id:data.id, name:data.name});
      } else {
        message.info('已提交配置，请到「我的策略」确认保存结果。');
      }
    } catch {
      message.error('未能确认保存结果，请在「我的策略」核对后再试。');
    } finally {
      submitting.current = false;
      setSaving(false);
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
        eyebrow="策略与回测"
        title="策略库"
        description="展开模板查看参数和已有回测。要验证新样本，点「回测」设置标的与日期，再确认运行。"
      />
      <StrategyGuide topic="library" />
      <Modal open={!!saved} title="配置已保存" okText="用这份配置回测" cancelText="留在策略库"
        onCancel={() => setSaved(undefined)}
        onOk={() => saved && navigate('/backtests?strategy_id=' + saved.id + '&create=1')}>
        <p>「{saved?.name}」已加入我的策略。下一步选择标的和日期，确认后才会运行回测。</p>
      </Modal>

      <div className="strategy-library__section">
        <div className="rf-strip strategy-library__filters">
          <Select aria-label="模板类别" value={activeFamily} onChange={setActiveFamily}
            options={FAMILIES.map(item => ({value:item.key,label:item.label}))} />
          <LocalFilter label="搜索策略名、类别或标识" value={term} onChange={setTerm} />
          {!isLoading && !isError && <span>共 {strategies.length} 个策略</span>}
        </div>
        {isError ? <Retry label="策略库" onRetry={refetch} /> : isLoading ? <p role="status">加载策略中…</p> :
        !strategies.length && term ? <Button onClick={()=>setTerm('')}>未匹配，清空搜索</Button> : strategies.length === 0 ? (
          <EmptyState title="暂无策略模板"
            description={activeFamily === 'all' ? '策略库暂时没有可用模板。' : '当前类别暂无模板。'}
            action={activeFamily === 'all' ? <Button onClick={() => refetch()}>刷新模板</Button>
              : <Button onClick={() => setActiveFamily('all')}>查看全部类别</Button>} />
        ) : (
          <div className="strategy-library__list">
            {strategies.map((strategy) => (
              <StrategyCard
                key={strategy.strategy_type}
                strategy={strategy}
                configs={configs.filter(c => c.strategy_type === strategy.strategy_type)}
                configState={loadingConfigs ? 'loading' : configsFailed ? 'failed' : 'ready'}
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
        okText={continueToTest ? '保存并设置回测' : '保存配置'}
        open={createModalOpen}
        confirmLoading={saving}
        onCancel={() => { if (!submitting.current) { setCreateModalOpen(false); createForm.resetFields(); } }}
        onOk={() => createForm.submit()}
        width={isMobile ? '100%' : 600}
        // Apple Design #9 Spatial consistency: keep the form mounted through
        // exit so the close transition can animate symmetrically (zoom-out
        // matches zoom-in). Removed destroyOnClose so the overlay exit frame
        // doesn't snap-pop while form nodes unmount.
      >
        {continueToTest && <p>这个模板还没有配置。先保存一份参数，再选标的和日期。此步不会运行回测。</p>}
        <Form form={createForm} layout="vertical" disabled={saving} onFinish={handleCreateSubmit}>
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
