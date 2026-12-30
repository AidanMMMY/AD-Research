import { analysisHref } from '@/utils/analysisJourney';
import AnalysisOrigin from '@/pages/ReturnComparison/AnalysisOrigin';
import { CandidateBar } from '@/components/workflow/ResearchTools';
import { useAnalysisCodes } from '@/hooks/useAnalysisCodes';
import { useMemo, useState } from 'react';
import { useQueries } from '@tanstack/react-query';
import { Alert, Button, InputNumber, Select } from 'antd';
import { Link, useSearchParams } from 'react-router-dom';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import Panel from '@/components/Panel';
import QueryFailure from '@/components/QueryFailure';
import LoadingBlock from '@/components/LoadingBlock';
import { useEtfOptions } from '@/hooks/useInstrumentList';
import { instrumentApi } from '@/api/instrument';
import { evidenceReason, holdingSource, navBasis } from '@/utils/etfHoldings';
import { analyzeHoldings, commonPeriods } from './calculate';
import './styles.css';

const pct = (v: number) => (v * 100).toFixed(2) + '%';

export default function HoldingsOverlap() {
  const [params] = useSearchParams();
  const options = useEtfOptions();
  const [period, setPeriod] = useState<string>();
  const [parts, setParts] = useState<Record<string, number | null>>({});
  const [sharedOnly, setSharedOnly] = useState(false);
  const choices = useMemo(() => (options.data ?? []).filter(item => item.instrument_type === 'ETF' && item.market === 'A股')
    .map(item => ({ value: item.code, label: item.code + ' · ' + (item.name_zh || item.name) })), [options.data]);
  const {codes, setCodes, excluded} = useAnalysisCodes(5, new Set(choices.map(item => item.value)));
  const periods = useQueries({ queries: codes.map(code => ({
    queryKey: ['overlap-periods', code],
    queryFn: async () => (await instrumentApi.holdingsSnapshots(code)).data.items.map(i => i.holdings_as_of_date),
    staleTime: 600_000,
  })) });
  const dates = commonPeriods(periods.map(p => p.data ?? []));
  const date = period && dates.includes(period) ? period : dates[0];
  const snapshots = useQueries({ queries: codes.map(code => ({
    queryKey: ['overlap-holdings', code, date],
    queryFn: async () => {
      const res = (await instrumentApi.holdings(code, { date })).data;
      if (res.holdings_as_of_date !== date || res.holdings.some(h => h.holdings_as_of_date !== date))
        throw new Error('披露日期不一致');
      return res;
    },
    enabled: !!date && codes.length > 1,
    staleTime: 600_000,
  })) });
  const blocked = snapshots.flatMap(({data}, i) => {
    if (!data) return [];
    const reason = evidenceReason(data.quality_issues) || (!navBasis(data.source)
      ? holdingSource(data.source) + ' 未确认以基金净值为分母，不能换算组合敞口' : '');
    return reason ? [{ code: codes[i], reason }] : [];
  });
  const providers = new Set(snapshots.map(q => q.data?.source).filter(Boolean));
  const analysis = blocked.length || providers.size !== 1 ? null : analyzeHoldings(codes.map((fund, i) => ({
    fund, allocation: parts[fund] === undefined ? 1 : parts[fund] || 0,
    holdings: snapshots[i].data?.holdings ?? [],
  })));
  const incomplete = analysis?.funds.some(f => f.skipped > 0 || f.coverage < 1 - 1e-8);
  const update = (next: string[]) => {
    setCodes(next);
    setPeriod(undefined);
    setSharedOnly(false);
    setParts(Object.fromEntries(next.map(code => [code, parts[code] ?? 1])));
  };
  const failed = [...periods, ...snapshots].find(item => item.isError);
  const rows = analysis?.stocks.filter(s => !sharedOnly || s.contributions.length > 1) ?? [];
  const missing = codes.filter((_, i) => periods[i].data?.length === 0);
  return <PageShell maxWidth="wide" className="rf-work overlap">
    <PageHeader eyebrow="多标的分析" title="持仓重叠体检"
      description="哪些股票被重复持有？按共同报告期核对已披露的基金持仓。收益同步程度请看相关性。"
      extra={<Link to={analysisHref('/comparison',codes,params.get('via'))}>对比已选基金 →</Link>} />
    <AnalysisOrigin />
    {options.data && excluded.length > 0 && <Alert type="info" showIcon
      message="仅支持最多 5 只境内上市 ETF"
      description={'未纳入本次计算（不在可选基金中或超出数量限制）· ' + excluded.join('、')} />}
    <Panel title="选择 2 至 5 只境内上市 ETF" variant="default">
      {options.isError ? <QueryFailure subject="基金列表" retry={options.refetch} /> : <>
        <Select mode="multiple" showSearch allowClear aria-label="选择 ETF" optionFilterProp="label"
          className="ad-w-full" loading={options.isLoading} options={choices} value={codes} maxCount={5}
          onChange={update} placeholder="输入基金代码或名称" />
        <div className="overlap-controls">
          <Button size="small" onClick={() => {update(['510300.SH', '510050.SH', '159919.SZ']); setParts({});}}>试用三只宽基 ETF</Button>
          {codes.length > 1 && <Button size="small" onClick={() => setParts({})}>恢复等权</Button>}
          <span>资金比例只在本页计算，不上传金额或保存组合。</span>
        </div>
        {codes.length > 0 && <div className="overlap-parts">
          {codes.map((code,i) => <div key={code}>
            <Link to={'/instruments/' + encodeURIComponent(code)}>{code}</Link>
            <InputNumber aria-label={code + ' 相对份数'} min={0.01} precision={2} value={parts[code] === undefined ? 1 : parts[code]}
              onChange={n => setParts(prev => ({...prev,[code]: n}))} />
            <span>份 {analysis && '· ' + pct(analysis.funds[i].fraction)}</span>
          </div>)}
        </div>}
      </>}
    </Panel>
    {codes.length > 1 && periods.every(p => p.isSuccess) && <p className="rf-note">
      共有 {dates.length} 个相同报告期 · 各基金最近一期{' '}
      {codes.map((code,i)=>code+' '+(commonPeriods([periods[i].data ?? []])[0] ?? '缺记录')).join('、')}
    </p>}
    {codes.length > 1 && date && (
      <div className="overlap-controls">
        <b>共同报告期</b>
        <Select aria-label="共同报告期" value={date} onChange={setPeriod} options={dates.map(value => ({value, label: value}))} />
        <span>{providers.size === 1 && !snapshots.some(q=>q.isPending || q.isError) && holdingSource(snapshots[0]?.data?.source)+" · "}历史持仓可能已变化。仅使用已确认的净值占比，不将披露持仓放大到 100%。</span>
      </div>
    )}
    {codes.length < 2 ? <p>默认等权。输入相对份数 2、1 即可模拟两只基金按 2∶1 配置。</p>
    : failed ? <QueryFailure subject="同一期持仓" retry={() => [...periods,...snapshots].filter(q => q.isError).forEach(q => void q.refetch())} />
    : periods.some(q => q.isPending) ? <LoadingBlock label="正在匹配披露日期" />
    : !date ? <Alert type="warning" showIcon message={missing.length ? missing.join('、') + ' 缺少披露记录' : '没有共同报告期'} description="移除或更换基金后再对比。不同报告期的数据不会混用。" />
    : snapshots.some(q => q.isPending) ? <LoadingBlock label="正在读取持仓" />
    : blocked.length ? <Alert type="warning" showIcon message="本期暂停计算重叠"
      description={<>{blocked.map(({code, reason}) => <div key={code}>
        <Link to={`/etfs/${code}/holdings-history?date=${date}`}>{code} · 核对原始记录</Link> · {reason}
      </div>)}可另选共同报告期。</>} />
    : providers.size !== 1 ? <Alert type="warning" message="基金来源不一致，暂不合并计算。请另选共同报告期。"
      description={snapshots.map((q,i) => codes[i] + ' · ' + holdingSource(q.data?.source)).join('、')} />
    : !analysis ? <Alert type="warning" message="无法计算。请检查所有份数均为正数，且各基金有有效、合计不超过 100% 的权重。" />
    : <>
      {incomplete && <Alert type="info" showIcon message="持仓披露不完整，仅能计算已知部分的重叠下限。未发现共同持仓不能排除重叠。" />}
      <div className="overlap-summary" aria-live="polite">
        <div><span>组合可确认权重</span><strong>{pct(analysis.coverage)}</strong>其余 {pct(1 - analysis.coverage)} 未穿透</div>
        <div><span>{incomplete ? '已披露部分 · 最大重叠下限' : '重叠最多的一对'}</span>
          {analysis.pairs[0].overlap > 0 ? <><strong>{pct(analysis.pairs[0].overlap)}</strong>
            {analysis.pairs[0].a} × {analysis.pairs[0].b}</> : <strong>{incomplete ? '暂未发现' : '无共同证券'}</strong>}</div>
        <div><span>最大已知单一证券敞口</span><strong>{pct(analysis.stocks[0].exposure)}</strong>{analysis.stocks[0].name || analysis.stocks[0].code}</div>
      </div>
      <CandidateBar rows={codes.map(code=>({code}))} />
      <Panel title="两两重叠下限" variant="default">
        <p>将两只基金中同一证券的较小权重相加。只计算已披露部分，零重叠也可能来自披露不足。</p>
        {analysis.pairs.map(pair => <div className="overlap-row" key={pair.a + ':' + pair.b}>
          <b>{pair.a} × {pair.b}</b><span>{pair.count} 只共同证券</span><strong>{incomplete && !pair.overlap ? '未确认' : pct(pair.overlap)}</strong>
        </div>)}
        <div className="overlap-controls">{analysis.funds.map(f => <span key={f.fund}>{f.fund} · {f.weights.size} 只 · 覆盖 {pct(f.coverage)}{f.skipped > 0 && ` · 去重或跳过 ${f.skipped} 条`}</span>)}</div>
      </Panel>
      <Panel title="穿透到单一证券" variant="default">
        <div className="overlap-controls"><Button size="small" aria-pressed={sharedOnly} onClick={() => setSharedOnly(!sharedOnly)}>{sharedOnly ? '显示全部' : '只看重复持仓'}</Button>
        <span>基金配置比例 × 披露权重，按证券代码汇总。不同上市代码分开统计。</span></div>
        {!rows.length && <p>已披露部分没有共同证券。</p>}
        {rows.map(row => <div key={row.code} className="overlap-row">
          <b>{row.name || row.code} <small>{row.name && row.code}</small></b>
          <span>{row.contributions.map(c => c.fund + ' ' + pct(c.weighted)).join(' + ')}</span>
          <strong>{pct(row.exposure)}</strong>
        </div>)}
      </Panel>
    </>}
  </PageShell>;
}
