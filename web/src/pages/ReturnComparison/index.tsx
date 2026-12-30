import AnalysisOrigin from '@/pages/ReturnComparison/AnalysisOrigin';
import { commonEndpoint, ReturnSummary } from '@/components/workflow/Analysis';
import { useAnalysisCodes } from '@/hooks/useAnalysisCodes';
import { useEffect, useMemo, useState } from 'react';
import { Button, Radio, Space } from 'antd';
import { toLocal } from '@/utils/datetime';
import { validCloses, compareReturns } from './returns';
import { useQueries, useQuery } from '@tanstack/react-query';
import { marketApi } from '@/api/market';
import { useChartMotion } from '@/hooks/useChartMotion';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import LoadingBlock from '@/components/LoadingBlock';
import Panel from '@/components/Panel';
import EmptyState from '@/components/EmptyState';
import InstrumentSelector from '@/components/InstrumentSelector';
import ReturnCurve from '@/components/ReturnCurve';
import HelpPopover from '@/components/HelpPopover';
import './styles.css';
import { useSettingsStore } from '@/stores/settings';

const TIME_RANGE_OPTIONS = [
  { label: '1月', value: 1 },
  { label: '3月', value: 3 },
  { label: '6月', value: 6 },
  { label: '1年', value: 12 },
  { label: '全部', value: 0 },
];

export default function ReturnComparison() {
  const settingsMode = useSettingsStore((s) => s.mode);
  const {codes: selectedCodes, setCodes: setSelectedCodes, excluded} = useAnalysisCodes(10);
  const [timeRange, setTimeRange] = useState<number>(12);
  const [mode, setMode] = useState<'normalized' | 'percentage'>('normalized');
  // Apple Design #14: when the user prefers reduced motion, drop the
  // curve's intro animation so range / mode switches cut to the new data
  // instead of re-animating in.
  const { reducedMotion } = useChartMotion();

  // Fetch display names only for the selected codes (batch snapshot
  // endpoint) instead of pulling the full instrument list; fall back to
  // the bare code when the lookup fails.
  const { data: snapshots } = useQuery({
    queryKey: ['return-comparison-names', selectedCodes],
    queryFn: () => marketApi.snapshot(selectedCodes).then((r) => r.data),
    enabled: selectedCodes.length >= 1,
    staleTime: 60_000,
  });

  const nameMap = useMemo(() => {
    const map = new Map<string, string>();
    snapshots?.items?.forEach((s) => map.set(s.etf_code, s.etf_name || s.etf_code));
    return map;
  }, [snapshots]);

  const [today, setToday] = useState(() => toLocal(Date.now()));
  useEffect(() => {
    const timer = window.setInterval(() => {
      const now = toLocal(Date.now());
      setToday(previous => previous.isSame(now, 'day') ? previous : now);
    }, 60_000);
    return () => window.clearInterval(timer);
  }, []);
  const period = {
    start_date: timeRange ? today.subtract(timeRange, 'month').format('YYYY-MM-DD') : undefined,
    end_date: today.format('YYYY-MM-DD'),
    adjusted: false,
  };
  const queries = useQueries({
    queries: selectedCodes.map(code => ({
      queryKey: ['return-comparison', code, period],
      queryFn: () => marketApi.history(code, period).then(r => r.data.items),
      select: validCloses,
      staleTime: 60_000,
    })),
  });
  const instruments = queries.flatMap(({ data: prices }, i) => {
    if (!prices?.size || (mode === 'percentage' && prices.size < 2)) return [];
    const code = selectedCodes[i];
    const name = nameMap.get(code);
    return [{ name: name && name !== code ? `${code} ${name}` : code, prices }];
  });
  const shared = instruments.length ? [...instruments[0].prices.keys()]
    .filter(day => instruments.every(item=>item.prices.has(day))).sort() : [];
  const comparison = compareReturns(instruments, mode);
  const onlyBase = instruments.length > 1 && mode === 'normalized' && comparison &&
    commonEndpoint(comparison.dates, comparison.series) === 0;
  const pending = queries.some(q => q.isPending);

  return (
    <PageShell className="rf-work" maxWidth="wide">
      <PageHeader
        title="收益对比"
        description="原币未复权收盘价，不含分红再投资。拆并股和汇率变化可能影响解读。"
      />
      <AnalysisOrigin />
      {excluded.length > 0 && <p role="status">收益对比限 10 项，未纳入计算 · {excluded.join('、')}</p>}
      <Panel title="标的与区间" variant="default">
        {/* No FilterToolbar wrapper: the grid owns its own layout, and the
            toolbar's border-bottom would dangle at the panel bottom. */}
        <div className="return-comparison__config-grid">
            <div className="return-comparison__config-cell return-comparison__config-cell--instruments">
              <InstrumentSelector
                value={selectedCodes}
                onChange={setSelectedCodes}
                maxCount={10}
              />
            </div>
            <div className="return-comparison__config-cell return-comparison__config-cell--time-range">
              <div className="ad-filter-label">时间范围</div>
              <Radio.Group
                aria-label="时间范围"
                value={timeRange}
                onChange={(e) => setTimeRange(e.target.value)}
                optionType="button"
                buttonStyle="solid"
              >
                {TIME_RANGE_OPTIONS.map((opt) => (
                  <Radio.Button key={opt.value} value={opt.value}>
                    {opt.label}
                  </Radio.Button>
                ))}
              </Radio.Group>
            </div>
            <div className="return-comparison__config-cell return-comparison__config-cell--display-mode">
              <div className="ad-filter-label">显示模式 · {' '}
                <HelpPopover termKey={mode === 'normalized' ? 'normalized_return' : 'daily_return'}
                  mode={settingsMode} trigger="click">计算口径</HelpPopover>
              </div>
              <Radio.Group
                aria-label="显示模式"
                value={mode}
                onChange={(e) => setMode(e.target.value)}
                optionType="button"
                buttonStyle="solid"
              >
                <Radio.Button value="normalized">
                  归一化
                </Radio.Button>
                <Radio.Button value="percentage">
                  日收益
                </Radio.Button>
              </Radio.Group>
            </div>
          </div>
      </Panel>

      <Panel title={mode === 'normalized' ? '归一化收益曲线' : '相邻报价涨跌'} variant="default">
        <Space wrap size="middle">
          {queries.map((query, i) => {
            const count = query.data?.size ?? 0;
            const status = query.isPending ? '加载中'
              : query.isError ? (query.data ? '刷新失败，使用上次结果' : '加载失败')
              : !count ? '无有效报价'
              : mode === 'percentage' && count < 2 ? '报价不足两日'
              : `${count} 个报价日`;
            return (
              <span className="ad-text-small" key={selectedCodes[i]}>
                {selectedCodes[i]} · {status}
                {query.isError && (
                  <Button size="small" loading={query.isFetching} onClick={() => void query.refetch()}
                    aria-label={`重试 ${selectedCodes[i]}`}>重试</Button>
                )}
              </span>
            );
          })}
        </Space>
        {!pending && selectedCodes.length > 1 && <p className="rf-note">
          入图候选 {instruments.length}/{selectedCodes.length} 只 ·
          {instruments.length < 2 ? '有效标的不足两只，无法横向比较' :
            <>共同报价 {shared.length} 日{shared.length > 0 && '（'+shared[0]+' 至 '+shared[shared.length-1]+'）'}
              {mode === 'percentage' && ' · 各标的起点可能不同，请核对下表日期'}</>}
        </p>}
        {!selectedCodes.length ? (
          <EmptyState title="请选择标的" description="请至少选择 1 只标的" />
        ) : pending && !instruments.length ? (
          <LoadingBlock size="lg" className="ad-spin-center" />
        ) : !comparison ? (
          <EmptyState title="无共同报价日" description="请扩大时间范围或调整标的后再比较" />
        ) : comparison.dates.length > 0 ? (
          <>
            <p className="ad-text-small">
              {comparison.dates[0]} 至 {comparison.dates[comparison.dates.length - 1]} · 未复权收盘价 ·
              {mode === 'normalized' ? '以已加载标的首个共同报价日为起点' : '与各自上一有效报价日比较'}
              {pending && '（加载中，比较区间可能变化）'}
            </p>
            {!pending && (instruments.length === 1 && instruments[0].prices.size < 2
              ? <p className="rf-note">单标的预览 · 仅一个报价，无法计算区间涨跌。</p>
              : onlyBase
              ? <p className="rf-note" role="status">仅起点有共同报价，缺少可比期末。起点归零不代表区间涨跌为零，请扩大时间范围或调整标的。</p>
              : <ReturnSummary key={mode + ':' + timeRange + ':' + instruments.map(item=>item.name).join(',')}
                  prices={instruments.map(item=>item.prices)} {...comparison} daily={mode==='percentage'} />)}
            <div className="return-comparison__chart" data-reduced-motion={reducedMotion ? 'true' : undefined}>
              <ReturnCurve {...comparison} reducedMotion={reducedMotion} />
            </div>
          </>
        ) : !queries.some(q => q.isError) ? (
          <EmptyState title="暂无可比收益" description="请扩大时间范围或调整标的" />
        ) : null}
      </Panel>
    </PageShell>
  );
}
