import { Button } from 'antd';
import { ExperimentOutlined, PlayCircleOutlined, ThunderboltOutlined } from '@ant-design/icons';
import ThemeTag from '@/components/ThemeTag';
import { useIsMobile } from '@/hooks/useBreakpoint';
import { Link } from 'react-router-dom';
import type { Strategy, StrategyCatalogItem } from '@/types/strategy';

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

/** 卡片上最多展示的参数数，超出折叠为 "+N"
    （2026-08-25：桌面行收紧为 ≤2 组，与移动端一致，缓解行内信息密度） */
const MAX_VISIBLE_PARAMS = 2;
/** 移动端行式变体只内联 ≤2 个参数摘要（参数面板不常驻，详见 components-cleanup.css 移动端段） */
const MAX_VISIBLE_PARAMS_MOBILE = 2;

interface StrategyCardProps {
  strategy: StrategyCatalogItem;
  configs?: Strategy[];
  configState?: 'loading' | 'failed' | 'ready';
  onCreateConfig: (strategy: StrategyCatalogItem) => void;
  onRunStrategy: (strategy: StrategyCatalogItem) => void;
  onBacktest: (strategy: StrategyCatalogItem) => void;
}

export default function StrategyCard({
  strategy,
  onCreateConfig,
  onRunStrategy,
  onBacktest,
  configs = [],
  configState,
}: StrategyCardProps) {
  const isMobile = useIsMobile();
  const paramEntries = Object.entries(strategy.param_specs);
  const visibleParams = paramEntries.slice(
    0,
    isMobile ? MAX_VISIBLE_PARAMS_MOBILE : MAX_VISIBLE_PARAMS,
  );
  const hiddenCount = paramEntries.length - visibleParams.length;

  return (
    <div className="strategy-card">
      <div className="strategy-card__body">
        <div className="strategy-card__header">
          <h3 className="strategy-card__title" title={strategy.name}>
            {strategy.name}
          </h3>
          <ThemeTag variant="accent" className="strategy-card__family">
            {FAMILY_LABELS[strategy.family] || strategy.family}
          </ThemeTag>
        </div>
        <div className="strategy-card__info">
          <p className="strategy-card__description">{strategy.description}</p>
          {configState && <details className="strategy-preview">
            <summary>预览参数与已有配置</summary>
            <p>模板基准 · {strategy.min_bars > 0 ? '至少 '+strategy.min_bars+' 根 K 线，实际需求随参数变化。' : '样本要求未标明。'}</p>
            <p>{paramEntries.map(([key,v]) => (v.label || key)+' '+String(v.default ?? '未设')).join(' · ') || '无可调参数'}</p>
            {configState !== 'ready' ? <p>{configState === 'loading' ? '读取已有配置…' : '配置未加载，请到我的策略重试。'}</p> :
              configs.length === 0 ? <p>暂无已加载的同类配置。先创建配置，再选标的与回测区间。</p> :
              configs.map(c => <div key={c.id}>
                <Link to={'/backtests?strategy_id='+c.id}>{c.name} · 查看已有回测 →</Link>
                <p>{Object.entries(c.params ?? {}).map(([key,v]) =>
                  (strategy.param_specs[key]?.label || key)+' '+String(v ?? '未设')).join(' · ') || '未记录独立参数'}</p>
              </div>)}
          </details>}
        </div>
        {paramEntries.length > 0 && (
          <dl className="strategy-card__params">
            {visibleParams.map(([key, spec]) => (
              <div key={key} className="strategy-card__param">
                <dt className="strategy-card__param-label">{spec.label}</dt>
                <dd className="strategy-card__param-value">{String(spec.default)}</dd>
              </div>
            ))}
            {hiddenCount > 0 && (
              <div className="strategy-card__param strategy-card__param--more">
                <dt className="strategy-card__param-label">更多</dt>
                <dd className="strategy-card__param-value">+{hiddenCount}</dd>
              </div>
            )}
          </dl>
        )}
      </div>
      <div className="strategy-card__actions">
        <Button
          type="link"
          icon={<ExperimentOutlined />}
          onClick={() => onCreateConfig(strategy)}
        >
          创建配置
        </Button>
        <Button
          type="link"
          icon={<ThunderboltOutlined />}
          onClick={() => onRunStrategy(strategy)}
        >
          试算信号
        </Button>
        <Button
          type="link"
          icon={<PlayCircleOutlined />}
          onClick={() => onBacktest(strategy)}
        >
          回测
        </Button>
      </div>
    </div>
  );
}
