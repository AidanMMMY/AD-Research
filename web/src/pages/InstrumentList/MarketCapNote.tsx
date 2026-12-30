import DataScopeNote from '@/components/DataScopeNote';
import type { InstrumentFilterParams, InstrumentInfo } from '@/types/instrument';

export default function MarketCapNote({items, params}: {
  items: InstrumentInfo[];
  params: InstrumentFilterParams;
}) {
  const stocks = items.filter(row => row.market === 'US' && row.instrument_type === 'STOCK');
  const missing = stocks.filter(row => row.market_cap == null);
  const filtered = (params.min_fund_size != null || params.max_fund_size != null)
    && (stocks.length > 0 || (params.market === 'US'
      && (!params.instrument_type || params.instrument_type === 'STOCK')));
  if (!missing.length && !filtered) return null;

  const unavailable = missing.length > 0 && missing.length === stocks.length;
  return <DataScopeNote label={missing.length ? '美股市值不全' : '规模筛选范围'}
    caution={unavailable}
    impact={missing.length
      ? `本页 ${stocks.length} 只美股中有 ${missing.length} 只缺市值。缺值不代表市值低，排名只覆盖有数据的股票。`
      : '缺少规模和市值的股票不会进入结果。清除规模条件可查看这些标的。'}>
    平台分批核对部分美股的证券身份、股本和报价时间。未核实的市值留空，仍可按代码查找并查看已有行情。
    {missing.some(row => row.us_profile?.kind === 'ADS') &&
      '本页含美国存托股（ADS），存托比例与股本范围核实前不换算发行人市值。'}
  </DataScopeNote>;
}
