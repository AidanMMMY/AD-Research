import { useLayoutEffect, useRef } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { Input, Segmented, Table, Tabs } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useFuturesContracts, useFuturesDashboard, type FuturesDailyBarOut } from '@/api/futures';
import PageShell from '@/components/PageShell';
import PageHeader from '@/components/PageHeader';
import LastUpdated from '@/components/LastUpdated';
import MarketSummary from '@/components/MarketSummary';
import EmptyState from '@/components/EmptyState';
import ErrorState from '@/components/ErrorState';
import LoadingBlock from '@/components/LoadingBlock';
import HelpPopover from '@/components/HelpPopover';
import ReturnTagPct from '@/components/ReturnTagPct';
import { useSettingsStore } from '@/stores/settings';
import { marketParams, useMarketQuery } from '@/hooks/useMarketQuery';
import { breadth, numericOrder, relativeMove } from '@/utils/market';
import History from './History';
import { price } from './series';
import './styles.css';

type Bar = FuturesDailyBarOut;
const closeMove = (b: Bar) => relativeMove(b.close, b.pre_settle);

export default function Futures() {
  const location = useLocation();
  const { params } = useMarketQuery();
  const code = params.get('contract')?.trim().toUpperCase();
  const catalog = useFuturesContracts();
  const origin = useRef<{ key: string; href: string; className: string; y: number; top: number; left: number }>();
  const remember = (link: HTMLElement) => {
    origin.current = {
      key: location.key, href: link.getAttribute('href') ?? '', className: link.className, y: window.scrollY,
      top: document.querySelector('.app-layout__content')?.scrollTop ?? 0,
      left: document.querySelector('.futures-market .ant-table-content')?.scrollLeft ?? 0,
    };
  };
  const restore = () => {
    const saved = origin.current;
    if (!saved || saved.key !== location.key) return;
    const parent = document.querySelector('.app-layout__content');
    if (parent) parent.scrollTop = saved.top;
    const table = document.querySelector('.futures-market .ant-table-content');
    if (table) table.scrollLeft = saved.left;
    if (window.scrollY !== saved.y) window.scrollTo({ top: saved.y, behavior: 'instant' });
    const link = Array.from(document.querySelectorAll<HTMLAnchorElement>('.futures-list a'))
      .find(a => a.getAttribute('href') === saved.href && a.className === saved.className);
    link?.focus({ preventScroll: true });
    origin.current = undefined;
  };
  if (code) return <History key={code} code={code} catalog={catalog}/>;
  return <Board catalog={catalog} remember={remember} restore={restore}/>;
}

function Board({catalog, remember, restore}: {
  catalog: ReturnType<typeof useFuturesContracts>;
  remember: (link: HTMLElement) => void;
  restore: () => void;
}) {
  const mode = useSettingsStore(s => s.mode);
  const {data, isLoading, isError, dataUpdatedAt, refetch} = useFuturesDashboard();
  const {params, update, choice} = useMarketQuery();
  const groups = data?.sections ?? [];
  const bars = groups.flatMap(g => g.items);
  const group = groups.find(g => g.product === params.get('product'));
  const byClose = params.get('basis') === 'close';
  const sort = choice('sort', ['up','down','volume','interest'] as const, 'up');
  const raw = params.get('q') ?? '';
  const target = raw.trim().toLowerCase();
  const onBoard = new Set(bars.map(b => b.code));
  const extra = catalog.data?.items.filter(c => !onBoard.has(c.code) &&
    (!group || group.product === c.product) &&
    [c.code, c.name].some(v => v.toLowerCase().includes(target))) ?? [];
  useLayoutEffect(() => {
    if (isLoading || catalog.isLoading) return;
    const frame = requestAnimationFrame(restore);
    return () => cancelAnimationFrame(frame);
  }, [isLoading, catalog.isLoading, restore]);
  const sample = (group?.items ?? bars).filter(b => [b.code, b.name].some(v => v?.toLowerCase().includes(target)));
  const move = (b: Bar) => byClose ? closeMove(b) : b.settle_change_pct;
  const metric = (b: Bar) => sort === 'volume' ? b.volume : sort === 'interest' ? b.open_interest : move(b);
  const ordered = [...sample].sort((a,b) => numericOrder(metric(a), metric(b), sort === 'down'));
  const scope = breadth(sample.map(move));
  const ranking = [...sample].filter(b => move(b) != null).sort((a,b) => numericOrder(move(a),move(b)));
  const destination = (code: string) => ({
    to: '?' + marketParams(params, { contract: code }),
    state: { fromFutures: true },
    onClick: (e: React.MouseEvent<HTMLAnchorElement>) => {
      if (e.button === 0 && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) remember(e.currentTarget);
    },
  });
  const leader = (b?: Bar) => b && <Link className="market-name futures-leader" {...destination(b.code)}>{b.name || b.code}<small><ReturnTagPct value={move(b)}/></small></Link>;
  const columns: ColumnsType<Bar> = [
    {title:'主连 / 历史', key:'name', width:124, fixed:'left', render: (_,b) =>
      <Link className="market-name futures-open" {...destination(b.code)}>{b.name || b.code}<small>{b.code} · 日 K 线 →</small></Link>},
    {title:byClose ? '收盘涨跌' : '结算涨跌', key:'move', width:102, align:'right', render:(_,b) => <ReturnTagPct value={move(b)}/>},
    {title:byClose ? '收盘' : <HelpPopover termKey="settle" mode={mode}>结算</HelpPopover>, dataIndex:byClose ? 'close' : 'settle', width:100, align:'right', render:price},
    {title:'昨结', dataIndex:'pre_settle', width:100, align:'right', render:price},
    {title:byClose ? '结算' : '收盘', dataIndex:byClose ? 'settle' : 'close', width:100, align:'right', render:price},
    {title:'开盘', dataIndex:'open', responsive:['xxl'], width:100, align:'right', render:price},
    {title:'最高', dataIndex:'high', responsive:['xxl'], width:100, align:'right', render:price},
    {title:'最低', dataIndex:'low', responsive:['xxl'], width:100, align:'right', render:price},
    {title:'成交量', dataIndex:'volume', width:120, align:'right', render:price},
    {title:'持仓量', dataIndex:'open_interest', width:120, align:'right', render:price},
  ];
  return <PageShell maxWidth="wide" className="futures-list">
    <PageHeader eyebrow="MARKETS  /  主力合约" title="商品期货"
      description={data?.trade_date ? data.trade_date + ' · 当日有行情 ' + bars.length + ' / 登记主力 ' + data.total_contracts + ' 个' : '国内期货主力合约 · 日行情'}
      extra={<LastUpdated at={dataUpdatedAt} loading={isLoading}/>} />
    {isLoading ? <LoadingBlock/> : isError ? <ErrorState title="合约行情读取失败" onRetry={() => void refetch()}/> :
      !bars.length ? <EmptyState title="尚无主力合约日行情"/> : <>
        <Tabs activeKey={group?.product ?? 'all'} onChange={key => update({product:key === 'all' ? null : key})}
          items={[{key:'all', label:'全部 ' + bars.length}, ...groups.map(g => ({key:g.product, label:g.product + ' ' + g.items.length}))]} />
        <div className="market-tools">
          <Segmented value={byClose ? 'close' : 'settle'} options={[{value:'settle',label:'结算价'},{value:'close',label:'收盘价'}]}
            onChange={v => update({basis:v === 'close' ? v : null})}/>
          <Input aria-label="搜索合约" placeholder="合约名或代码" allowClear value={raw} onChange={e => update({q:e.target.value})}/>
        </div>
        <MarketSummary items={[
          {label:'可比 / 筛选结果',value:scope.measured + ' / ' + scope.total},
          {label:'上涨 · 持平 · 下跌',value:scope.measured ? [scope.up,scope.flat,scope.down].join(' · ') : '—'},
          {label:'领涨', value:scope.up ? leader(ranking[0]) : null},
          {label:'领跌', value:scope.down ? leader(ranking[ranking.length - 1]) : null},
        ]} note={'涨跌均相对昨结，缺少可比值的合约排在末尾。点击品种查看历史 K 线、结算与量仓。'}/>
        <div className="market-tools">
          <Segmented value={sort} options={[{value:'up',label:'涨幅优先'},{value:'down',label:'跌幅优先'},{value:'volume',label:'成交量'},{value:'interest',label:'持仓量'}]}
            onChange={v => update({sort:v === 'up' ? null : v})}/>
        </div>
        <Table<Bar> className="futures-market" columns={columns} dataSource={ordered} rowKey="code" size="small"
          pagination={false} sticky={{offsetHeader: 0}} scroll={{x:790}} locale={{emptyText:'当前板块没有匹配的合约'}}/>
      </>}
    {catalog.isError ? <p role="alert">品种目录加载失败。<button type="button" onClick={() => void catalog.refetch()}>重试</button></p>
      : !isLoading && !!extra.length && <section className="futures-extra">
        <h2>{data?.trade_date ? '未列入当日看板' : '登记品种'} · {extra.length}</h2>
        <p>查看各品种最近一次行情与历史记录，不计入当日排名。</p>
        <div>{extra.map(c => <Link key={c.code} {...destination(c.code)}>
          {c.name} · {c.code}<small>{c.latest_trade_date || '日期待核'} →</small>
        </Link>)}</div>
      </section>}
  </PageShell>;
}
