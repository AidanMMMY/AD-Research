import MetalCurve from "@/components/MetalCurve";
import { lazy, Suspense, useLayoutEffect, useMemo, useRef } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import { useFuturesHistory, type useFuturesContracts } from '@/api/futures';
import { ChartWindow } from '@/components/ChartWindow';
import EmptyState from '@/components/EmptyState';
import ErrorState from '@/components/ErrorState';
import LoadingBlock from '@/components/LoadingBlock';
import PageHeader from '@/components/PageHeader';
import PageShell from '@/components/PageShell';
import ReturnTagPct from '@/components/ReturnTagPct';
import { marketParams, useMarketQuery } from '@/hooks/useMarketQuery';
import { relativeMove } from '@/utils/market';
import { historySeries, price, ranges, validDay, type Range, type Observations } from './series';

const HistoryChart = lazy(() => import('./HistoryChart'));
const spans = Object.keys(ranges) as Range[];
const chunk = 20;

export default function History({code, catalog}: {
  code: string;
  catalog: ReturnType<typeof useFuturesContracts>;
}) {
  const { params, choice, update, positive } = useMarketQuery();
  const { state } = useLocation();
  const navigate = useNavigate();
  const contract = catalog.data?.items.find(item => item.code === code);
  const back = marketParams(params, {metalAsOf: null, contract: null, from: null, to: null, span: null, date: null, rows: null});
  const from = params.get('from') || '';
  const to = params.get('to') || '';
  const date = params.get('date');
  const custom = !!(from || to);
  const range = choice('span', spans, date ? 'ALL' : '6M');
  const full = custom || range === 'ALL' || range === '5Y';
  const history = useFuturesHistory(code, full);
  const invalid = custom && (!validDay(from) || !validDay(to) || from > to);
  const series = useMemo(() => historySeries(history.data?.items ?? [], range, from, to),
    [history.data, range, from, to]);
  const { points } = series;
  const count = points.length;
  const index = date ? points.findIndex(p => p.bar.trade_date === date) : count - 1;
  const selection = points[index];
  const selected = selection?.bar;
  const latest = history.data?.items.slice(-1)[0]?.trade_date;
  const page = Math.min(positive('rows', Math.max(1, Math.ceil((count - index) / chunk))), Math.ceil(count / chunk));
  const backLink = useRef<HTMLAnchorElement>(null);
  const pick = (day: string) => {
    const i = points.findIndex(p => p.bar.trade_date === day);
    if (i < 0) return;
    update({ metalAsOf: null, date: day, span: custom ? null : range, rows: Math.ceil((count - i) / chunk) });
  };
  const reset = () => update({metalAsOf:null, date:null, span:'ALL', from:null, to:null, rows:null});

  useLayoutEffect(() => {
    backLink.current?.focus({ preventScroll: true });
    const content = document.querySelector('.app-layout__content');
    if (content) content.scrollTop = 0;
    if (window.scrollY) window.scrollTo({ top: 0, behavior: 'instant' });
  }, []);

  return <PageShell className="futures-history">
    <PageHeader compact
      breadcrumb={<Link ref={backLink} to={'/futures' + (back.size ? '?' + back : '')} replace onClick={e => {
        if (state?.fromFutures && e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
          e.preventDefault();
          navigate(-1);
        }
      }}>← 返回商品期货</Link>}
      eyebrow={[contract?.exchange_label || contract?.exchange, contract?.product, '主力连续'].filter(Boolean).join(' / ')}
      title={[contract?.name, code].filter(Boolean).join(' · ')}
      description={'报价单位 ' + (contract?.price_unit || '待核') + ' · 交易日口径，换月可能跳价，主连涨跌不代表持仓收益。'}
      extra={latest && <span>最近交易日 {latest}</span>}
    />
    {catalog.isError && <p role="alert">目录读取失败，单位与映射待核。<button type="button" onClick={() => void catalog.refetch()}>重试</button></p>}
    {contract?.mapping_warning && <p className="futures-warning">{contract.mapping_warning}</p>}
    <div className="futures-range">
      <div role="group" aria-label="行情区间">
        {spans.map(key => <button key={key} type="button" aria-pressed={!custom && key === range}
          onClick={() => update({metalAsOf:null, span:key, date:null, from:null, to:null, rows:null})}>{ranges[key]}</button>)}
      </div>
      <ChartWindow key={from + to} value={!invalid && custom ? {from, to} : undefined}
        onChange={dates => update({metalAsOf:null, from: dates?.from, to: dates?.to, span:'ALL', date:null, rows:null})}/>
    </div>
    {invalid ? <EmptyState title="日期区间无效" action={<button type="button" onClick={reset}>查看全部区间</button>}/>
      : history.isLoading ? <LoadingBlock label="读取历史日行情…"/>
      : history.isError ? <ErrorState title="历史行情读取失败" onRetry={() => void history.refetch()}/>
      : !count ? <EmptyState title={history.data?.items.length ? '该区间没有日行情' : '未找到该品种的历史行情'}
          action={!!history.data?.items.length && <button type="button" onClick={reset}>查看全部区间</button>}/>
      : <>
        {!!history.data?.warnings.length && <p className="futures-warning">{history.data.warnings.join(' ')}</p>}
        {history.data?.hasMore && full && <p role="alert">仍有更早记录未载入，以下仅统计已读取部分。</p>}
        <div className="futures-period">
          <strong>{points[0].bar.trade_date} 至 {points[count - 1].bar.trade_date} · {count} 日</strong>
          <span>有效天数 · 日 K {count - series.missing} · 结算 {series.settled} · 成交量 {series.volume} · 持仓量 {series.interest} · 成交额 {series.turnover}</span>
        </div>
        <div className="futures-workspace">
          <section aria-label="主连行情图">
            <div className="futures-key">
              <strong>日 K</strong><span>结算价</span><span>成交量 · 手</span><span>持仓量 · 手</span>
              {!!series.rollovers && <small>┆ 换月</small>}
            </div>
            <Suspense fallback={<LoadingBlock label="加载行情图…"/>}>
              <HistoryChart points={points} onPick={pick}/>
            </Suspense>
          </section>
          <aside className="futures-readout" aria-label="选中日行情" tabIndex={-1}>
            <h2>交易日明细</h2>
            {!selected ? <EmptyState title="所选日期不在当前行情中"
              action={<>{!full && <button type="button" onClick={() => update({metalAsOf:null, span:'ALL',rows:null})}>查找历史日期</button>}
                <button type="button" onClick={() => pick(points[count-1].bar.trade_date)}>查看区间末日</button></>}/> :
              <>
                <div className="futures-step">
                  <button type="button" aria-label="上一条日行情" disabled={index <= 0} onClick={() => pick(points[index-1].bar.trade_date)}>←</button>
                  <strong aria-live="polite">{selected.trade_date}</strong>
                  <button type="button" aria-label="下一条日行情" disabled={index >= count - 1} onClick={() => pick(points[index+1].bar.trade_date)}>→</button>
                </div>
                <dl>
                  <div><dt>收盘 · 较昨结</dt><dd>{price(selected.close)} <ReturnTagPct value={relativeMove(selected.close, selected.pre_settle)}/></dd></div>
                  <div><dt>结算 · 较昨结</dt><dd>{price(selected.settle)} <ReturnTagPct value={selected.settle_change_pct}/></dd></div>
                  <div><dt>开盘 / 昨结</dt><dd>{price(selected.open)} / {price(selected.pre_settle)}</dd></div>
                  <div><dt>最高 / 最低</dt><dd>{price(selected.high)} / {price(selected.low)}</dd></div>
                  <div><dt>成交量 / 持仓量 · 手</dt><dd>{price(selected.volume)} / {price(selected.open_interest)}</dd></div>
                  <div><dt>成交额</dt><dd>{price(selected.turnover)} {selected.turnover != null && (selected.turnover_unit || '单位待核')}</dd></div>
                  <div><dt>仓单</dt><dd>{price(selected.warehouse_receipts)} {selected.warehouse_receipts != null && '单位待核'}</dd></div>
                  <div><dt>当日月合约</dt><dd>{selected.underlying_instrument || '未记录'}{selected.rollover && ' · 换月'}</dd></div>
                  <div><dt>行情来源</dt><dd>{selected.source || '待核'}</dd></div>
                </dl>
                {selected.rollover && <p>本日换月，跨合约昨结及涨跌留空。</p>}
                {!selection.ohlc && <p>开高低收缺失或矛盾，当日不绘 K 线。</p>}
                {selection.gap && <p>距上一条观测 {selection.gap} 天，间隔原因待核。</p>}
              </>}
          </aside>
        </div>
        <div className="futures-method">
          <p>区间内 {series.mapped} / {count} 日有月合约记录{series.mapped ? '，标记换月 ' + series.rollovers + ' 次' : '，换月日待核'}。
            {contract?.underlying_instrument && !contract.mapping_warning && '目录当前映射 ' + contract.underlying_instrument + '，不用于还原历史。'}</p>
          <p>拖动图底滑块缩放，点击日 K 或逐日行情的日期核对明细。仅绘已收录交易日，间隔超过 14 天共 {series.gaps} 处，未核对逐日休市情况。</p>
        </div>
        {selected && <>
          <MetalCurve code={code} date={selected.trade_date}/>
        </>}
        <DailyRows points={points} page={page} selected={selected?.trade_date} onPick={pick}
          onPage={rows => update({ rows })}/>
      </>}
  </PageShell>;
}

function DailyRows({points, page, selected, onPage, onPick}: {
  points: Observations; page: number; selected?: string;
  onPage: (page: number) => void; onPick: (date: string) => void;
}) {
  const pages = Math.ceil(points.length / chunk);
  const rows = points.slice(Math.max(0, points.length - page * chunk), points.length - (page - 1) * chunk).reverse();
  return <section className="futures-daily">
    <div className="futures-period">
      <h2>逐日行情</h2>
      <div className="futures-step">
        <button type="button" disabled={page <= 1} onClick={() => onPage(page - 1)}>较新</button>
        <span>{page} / {pages}</span>
        <button type="button" disabled={page === pages} onClick={() => onPage(page + 1)}>较早</button>
      </div>
    </div>
    {/* Keyboard users need a focus stop to pan this wide table independently. */}
    {/* eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex */}
    <div className="futures-scroll" role="region" aria-label="原始日行情，可横向滚动" tabIndex={0}>
      <table>
        <thead><tr>{['交易日','月合约','开盘','最高','最低','收盘','昨结','结算','成交量 · 手','持仓量 · 手','成交额','行情来源'].map(k =>
          <th scope="col" key={k}>{k}</th>)}</tr></thead>
        <tbody>{rows.map(({bar:b, gap, ohlc}) => <tr key={b.trade_date} data-picked={selected === b.trade_date}>
          <th scope="row"><button type="button" aria-pressed={selected === b.trade_date}
            onClick={() => {
              onPick(b.trade_date);
              const detail = document.querySelector<HTMLElement>('.futures-readout');
              detail?.focus({preventScroll:true});
              detail?.scrollIntoView({block:'nearest'});
            }}>
            {b.trade_date}</button>
            {!ohlc && ' K 线待核'}{gap && ' 间隔 ' + gap + ' 天'}</th>
          <td>{b.underlying_instrument || '—'}{b.rollover && ' · 换月'}</td>
          {[b.open,b.high,b.low,b.close,b.pre_settle,b.settle,b.volume,b.open_interest].map((v,i) => <td key={i}>{price(v)}</td>)}
          <td>{price(b.turnover)} {b.turnover != null && (b.turnover_unit || '单位待核')}</td>
          <td>{b.source || '待核'}</td>
        </tr>)}</tbody>
      </table>
    </div>
  </section>;
}
