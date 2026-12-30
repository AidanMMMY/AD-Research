import AnalysisOrigin from '@/pages/ReturnComparison/AnalysisOrigin';
import { PairSummary } from '@/components/workflow/Analysis';
import { useAnalysisCodes } from '@/hooks/useAnalysisCodes';
import { useState } from 'react';
import './styles.css';
import { Select } from 'antd';
import { useQuery } from '@tanstack/react-query';
import { analysisApi } from '@/api/analysis';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import LoadingBlock from '@/components/LoadingBlock';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import InstrumentSelector from '@/components/InstrumentSelector';
import CorrelationHeatmap from '@/components/CorrelationHeatmap';
import HelpPopover from '@/components/HelpPopover';
import { useSettingsStore } from '@/stores/settings';

const WINDOW_OPTIONS = [
  { label: '30 段', value: 30 },
  { label: '60 段', value: 60 },
  { label: '120 段', value: 120 },
  { label: '250 段', value: 250 },
];

const METHOD_OPTIONS = [
  { label: 'Pearson', value: 'pearson' },
  { label: 'Spearman', value: 'spearman' },
];

export default function CorrelationAnalysis() {
  const mode = useSettingsStore((s) => s.mode);
  const {codes: selectedCodes, setCodes: setSelectedCodes} = useAnalysisCodes(20);
  const [window, setWindow] = useState<number>(60);
  const [method, setMethod] = useState<'pearson' | 'spearman'>('pearson');

  const { data: correlationData, isLoading, error } = useQuery({
    queryKey: ['correlation', selectedCodes, window, method],
    queryFn: () =>
      analysisApi.correlation(selectedCodes, window, method).then((r) => r.data),
    enabled: selectedCodes.length >= 2,
    staleTime: 60_000,
  });

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <PageHeader
        title="相关性分析"
        description="衡量收益是否同步波动。每只标的取最近若干段报价，实际配对数可能更少。基金是否持有相同股票请看持仓重叠。"
      />
      <AnalysisOrigin />
      <Panel title="标的与算法" variant="default">
        {/* No FilterToolbar here: the config grid has no toolbar meta, and
            the toolbar's border-bottom would dangle at the panel bottom
            (the heatmap lives in the next Panel). */}
        <div className="correlation-controls">
          <div>
            <InstrumentSelector
              value={selectedCodes}
              onChange={setSelectedCodes}
              maxCount={20}
            />
          </div>
          <div>
            <div className="correlation-analysis__filter-group">
              <div className="correlation-analysis__filter-label">
                <HelpPopover termKey="time_range" mode={mode}>窗口期</HelpPopover>
              </div>
              <Select
                value={window}
                onChange={setWindow}
                options={WINDOW_OPTIONS}
                className="correlation-analysis__filter-select ad-w-full"
              />
            </div>
          </div>
          <div>
            <div className="correlation-analysis__filter-group">
              <div className="correlation-analysis__filter-label">
                <HelpPopover termKey="correlation_method" mode={mode}>计算方法</HelpPopover>
              </div>
              <Select
                value={method}
                onChange={setMethod}
                options={METHOD_OPTIONS.map((opt) => ({
                  ...opt,
                  label: (
                    <HelpPopover termKey={opt.value === 'pearson' ? 'pearson' : 'spearman'} mode={mode}>
                      {opt.label}
                    </HelpPopover>
                  ),
                }))}
                className="correlation-analysis__filter-select ad-w-full"
              />
            </div>
          </div>
        </div>
      </Panel>

      <Panel title="相关性热力图" variant="default">
        {selectedCodes.length < 2 ? (
          <EmptyState
            title="请选择标的"
            description="请至少选择2只标的进行分析"
          />
        ) : isLoading ? (
          <LoadingBlock size="lg" className="ad-spin-center" />
        ) : error ? (
          <EmptyState
            title="加载失败"
            description="相关性数据加载失败，请稍后重试"
          />
        ) : correlationData ? (
          <><PairSummary {...correlationData} /><div className="correlation-analysis__heatmap-container">
            <CorrelationHeatmap codes={correlationData.codes} matrix={correlationData.matrix} />
          </div></>
        ) : null}
      </Panel>
    </PageShell>
  );
}
