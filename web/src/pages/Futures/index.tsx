import { Drawer, Input, Segmented, Table, Tabs } from 'antd';
import type { ColumnsType } from 'antd/es/table';
import { useFuturesDashboard, type FuturesDailyBarOut } from '@/api/futures';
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
import { useMarketQuery } from '@/hooks/useMarketQuery';
import { breadth, numericOrder, relativeMove } from '@/utils/market';
import './styles.css';

type Bar = FuturesDailyBarOut;
const price = (value: string | number | null) => value == null || value === '' ? '—' :
  Number(value).toLocaleString('zh-CN', {maximumFractionDigits: 6});
const closeMove = (b: Bar) => relativeMove(b.close, b.pre_settle);

export default function Futures() {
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
  const active = bars.find(b => b.code === params.get('contract'));
  const sample = (group?.items ?? bars).filter(b => [b.code, b.name].some(v => v?.toLowerCase().includes(target)));
  const move = (b: Bar) => byClose ? closeMove(b) : b.settle_change_pct;
  const metric = (b: Bar) => sort === 'volume' ? b.volume : sort === 'interest' ? b.open_interest : move(b);
  const ordered = [...sample].sort((a,b) => numericOrder(metric(a), metric(b), sort === 'down'));
  const scope = breadth(sample.map(move));
  const ranking = [...sample].filter(b => move(b) != null).sort((a,b) => numericOrder(move(a),move(b)));
  const open = (b: Bar) => update({contract: b.code});
  const leader = (b?: Bar) => b && <button className="market-name" onClick={() => open(b)}>{b.name || b.code}<small><ReturnTagPct value={move(b)}/></small></button>;
  const columns: ColumnsType<Bar> = [
    {title:'合约 / 代码', key:'name', width:114, fixed:'left', render: (_,b) =>
      <button className="market-name" onClick={() => open(b)}>{b.name || b.code}<small>{b.code}</small></button>},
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
  return <PageShell maxWidth="wide">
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
        ]} note={'涨跌均相对昨结，缺少可比值的合约排在末尾。点击名称查看日内区间和量仓。'}/>
        <div className="market-tools">
          <Segmented value={sort} options={[{value:'up',label:'涨幅优先'},{value:'down',label:'跌幅优先'},{value:'volume',label:'成交量'},{value:'interest',label:'持仓量'}]}
            onChange={v => update({sort:v === 'up' ? null : v})}/>
        </div>
        <Table<Bar> className="futures-market" columns={columns} dataSource={ordered} rowKey="code" size="small"
          pagination={false} sticky={{offsetHeader: 0}} scroll={{x:790}} locale={{emptyText:'当前板块没有匹配的合约'}}/>
        <Drawer title={active ? (active.name || '') + ' · ' + active.code : '合约明细'}
          width={436} open={!!params.get('contract')} onClose={() => update({contract:null})}>
          {active ? <>
            <MarketSummary items={[
              {label:'结算 / 较昨结',value:price(active.settle),hint:<ReturnTagPct value={active.settle_change_pct}/>},
              {label:'收盘 / 较昨结',value:price(active.close),hint:<ReturnTagPct value={closeMove(active)}/>},
            ]} note={active.trade_date + ' · 昨结 ' + price(active.pre_settle)}/>
            <dl className="futures-snapshot">{Object.entries({
              开盘:active.open,最高:active.high,最低:active.low,成交量:active.volume,持仓量:active.open_interest,仓单:active.warehouse_receipts,
            }).map(([k,v]) => <div key={k}><dt>{k}</dt><dd>{price(v)}</dd></div>)}</dl>
          </> : <EmptyState title="该合约当日暂无行情"/>}
        </Drawer>
      </>}
  </PageShell>;
}
