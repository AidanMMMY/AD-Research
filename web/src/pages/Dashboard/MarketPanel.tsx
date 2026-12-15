import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { GlobalOutlined, RightOutlined, ArrowUpOutlined, ArrowDownOutlined } from '@ant-design/icons';
import { macroApi, useMacroIndicatorDetail, useMacroLatest } from '@/api/macro';
import { codeToRegion } from '@/utils/macroRegion';
import { formatNumber as quoteNumber, formatPercentRaw } from '@/utils/format';
import TrendChart, { historyPoints } from './TrendChart';

const labels = {
  global_shcomp: '上证指数', global_szse: '深证成指', global_hsi: '恒生指数',
  global_n225: '日经 225', global_kospi: '韩国综合', global_sp500: '标普 500',
  global_nasdaq: '纳斯达克', global_dow: '道琼斯', global_ftse: '富时 100',
  global_dax: '德国 DAX', global_cac: '法国 CAC', us_dgs10: '美债 10Y',
  us_t10y3m: '10Y−3M 利差', usd_cny: 'USD/CNY', usd_eur: 'USD/EUR',
};
type Code = keyof typeof labels;
const groups: Record<string, Code[]> = {
  概览: ['global_shcomp', 'global_hsi', 'global_sp500', 'global_nasdaq'],
  亚太: ['global_shcomp', 'global_szse', 'global_hsi', 'global_n225', 'global_kospi'],
  美股: ['global_sp500', 'global_nasdaq', 'global_dow'],
  欧洲: ['global_ftse', 'global_dax', 'global_cac'],
  债汇: ['us_dgs10', 'us_t10y3m', 'usd_cny', 'usd_eur'],
};
const ranges = { '1M': '1个月', '3M': '3个月', '6M': '6个月', '1Y': '1年' };

interface Quote {
  code: string;
  period?: string;
  as_of?: string;
  value: number | null;
  change_pct: number | null;
  prev_value?: number | null;
  prev_close?: number | null;
  freshness_hint?: string | null;
  source?: string;
}

export function latestQuotes(...feeds: (Quote[] | undefined)[]) {
  const quotes = new Map<string, Quote>();
  for (const items of feeds) {
    for (const row of items ?? []) {
      const prev = quotes.get(row.code);
      const period = (row.period || row.as_of || '').slice(0, 10);
      if (!Number.isFinite(row.value) || (prev?.period && prev.period > period)) continue;
      if (prev?.period === period && prev.value === row.value && row.change_pct == null) continue;
      quotes.set(row.code, { ...row, period });
    }
  }
  return quotes;
}

export function tone(value?: number | null) {
  return !value ? '' : value > 0 ? 'desk-rise' : 'desk-fall';
}

function QuoteChange({ quote, rate }: { quote?: Quote; rate: boolean }) {
  const prev = quote?.prev_close ?? quote?.prev_value;
  const value = rate
    ? (prev != null && quote?.value != null ? (quote.value - prev) * 100 : null)
    : quote?.change_pct;
  if (value == null) return <span>—</span>;
  return <span className={tone(value)}>
    {value > 0 ? <ArrowUpOutlined /> : value < 0 ? <ArrowDownOutlined /> : null}
    {rate ? `${value > 0 ? '+' : ''}${value.toFixed(1)} bp` : formatPercentRaw(value)}
  </span>;
}

export default function MarketPanel() {
  const [group, setGroup] = useState('概览');
  const [active, setActive] = useState<Code>('global_shcomp');
  const [range, setRange] = useState('3M');
  const global = useMacroLatest('global');
  const us = useMacroLatest('us');
  const live = useQuery({
    queryKey: ['macro', 'indices', 'global', 'realtime'],
    queryFn: () => macroApi.getGlobalIndicesRealtime().then(res => res.data),
    staleTime: 60_000,
    retry: false,
  });
  const detail = useMacroIndicatorDetail(active, range);
  const points = historyPoints(detail.data);
  const history = detail.data;
  const quoteMap = latestQuotes(
    history?.latest ? [{ ...history.latest, code: active, source: history.source }] : [],
    global.data?.items, us.data?.items, live.data?.items,
  );
  const failed = [global, us, live].filter(q => q.isError);
  const activeQuote = quoteMap.get(active);
  const last = points[points.length - 1];
  const unit = active.startsWith('us_') ? '%' : active.startsWith('usd_') ? 'fx' : '';
  const source = history?.source;
  return (
    <section className="desk-panel desk-market" aria-label="全球市场">
      <div className="desk-head">
        <h2><GlobalOutlined />全球市场</h2>
        <div className="desk-tabs" role="group" aria-label="市场分组">
          {Object.keys(groups).map(key => <button key={key} aria-pressed={group === key}
            onClick={() => { setGroup(key); setActive(groups[key][0]); }}>{key}</button>)}
        </div>
        <Link to="/global" aria-label="全部市场">全部<RightOutlined /></Link>
      </div>
      {failed.length > 0 && <div className="desk-status" role="status">
        {failed.length === 3 ? '行情快照加载失败' : '部分行情源不可用'}
        <button onClick={() => failed.forEach(q => void q.refetch())}>重试</button>
      </div>}
      <div className="desk-chart-head">
        <Link to={`/global/${active}`}>{labels[active]}<RightOutlined /></Link>
        <div className="desk-tabs" role="group" aria-label="图表周期">
          {Object.entries(ranges).map(([key, text]) => <button key={key} aria-pressed={range === key}
            aria-label={`近${text}`} onClick={() => setRange(key)}>{key}</button>)}
        </div>
      </div>
      <div className="desk-focus">
        <strong>{quoteNumber(activeQuote?.value, unit === 'fx' ? 4 : 2)}{activeQuote && unit === '%' ? '%' : ''}</strong>
        <QuoteChange quote={activeQuote} rate={unit === '%'} />
        <time dateTime={activeQuote?.period}>{activeQuote?.period}</time>
      </div>
      {points.length > 1
        ? <TrendChart key={active + range} points={points} name={labels[active]} unit={unit} />
        : <div className="desk-message desk-chart" role="status">
          {detail.isPending ? '正在加载走势…' : detail.isError ? '历史走势加载失败' : '该区间暂无足够的历史数据'}
          {detail.isError && <button onClick={() => void detail.refetch()}>重试</button>}
        </div>}
      <div className="desk-source">
        <span>{last ? `${source ? source + ' · ' : ''}走势截至 ${last.period}` : activeQuote?.source}</span>
        <Link to={`/macro?region=${codeToRegion(active)}&code=${active}`}>宏观数据<RightOutlined /></Link>
      </div>
      {activeQuote?.freshness_hint && <div className="desk-status">{activeQuote.freshness_hint}</div>}
      <div className="desk-quotes" role="group" aria-label="选择走势" aria-busy={global.isPending || us.isPending || live.isPending}>
        {groups[group].map(code => {
          const quote = quoteMap.get(code);
          const waiting = !quote && (global.isPending || us.isPending || live.isPending);
          const rate = code.startsWith('us_');
          return (
            <button key={code} aria-pressed={active === code} onClick={() => setActive(code)}
              title={[quote?.source, quote?.period, quote?.freshness_hint].filter(Boolean).join(' · ')}>
              <span>{labels[code]}</span>
              <strong>{waiting ? '…' : quoteNumber(quote?.value, code.startsWith('usd_') ? 4 : 2)}{quote && rate ? '%' : ''}</strong>
              <span className="desk-quote-meta"><QuoteChange quote={quote} rate={rate} />
                <time dateTime={quote?.period}>{quote?.period?.slice(5).replace('-', '/')}</time>
              </span>
            </button>
          );
        })}
      </div>
    </section>
  );
}
