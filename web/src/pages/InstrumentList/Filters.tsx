import { Button, Input, InputNumber, Select } from 'antd';
import {
  useInstrumentBoards, useInstrumentCategories, useInstrumentCountries, useInstrumentCurrencies,
  useInstrumentIndustries, useInstrumentListingMarkets, useInstrumentManagers, useInstrumentSectors,
  useInstrumentSubCategories, useInstrumentUnderlyingIndices,
} from '@/hooks/useInstrumentList';
import { advanced, labels, parseLibrary, type Key } from './library';

type Props = { draft: URLSearchParams; update: (value: URLSearchParams) => void; apply: () => void };

export default function Filters({ draft, update, apply }: Props) {
  const params = parseLibrary(draft);
  const { market, instrument_type: type } = params;
  const filters = { ...params, sort: undefined, page: undefined, page_size: undefined, search: undefined };
  const facets = {
    category: useInstrumentCategories(filters), sector: useInstrumentSectors(filters),
    industry: useInstrumentIndustries(filters), sub_category: useInstrumentSubCategories(filters),
    listing_market: useInstrumentListingMarkets(filters), board: useInstrumentBoards(filters),
    manager: useInstrumentManagers(filters), underlying_index: useInstrumentUnderlyingIndices(filters),
    country: useInstrumentCountries(filters), currency: useInstrumentCurrencies(filters),
  };
  function set(k: Key, value?: string | number | null) {
    const next = new URLSearchParams(draft);
    if (value == null || value === '') next.delete(k);
    else next.set(k, String(value));
    update(next);
  }
  const fields = advanced.filter((k) => {
    if (draft.has(k)) return true;
    if (['manager','underlying_index','is_qdii'].includes(k)) return !type || type === 'ETF';
    if (['listing_market','board'].includes(k)) return !market || market === 'A股';
    if (k.includes('fund_size')) return type !== 'CRYPTO';
    return true;
  });
  const invalid = (params.min_fund_size ?? 0) > (params.max_fund_size ?? Infinity);
  const failed = Object.values(facets).filter(x => x.isError);
  return <section aria-label="更多条件" className="lib-facets">
    <div>{fields.map(k => {
      const value = draft.get(k) ?? undefined;
      const label = labels[k];
      const facet = facets[k as keyof typeof facets];
      return <div key={k}><span>{label}</span>
        {k.includes('fund_size')
          ? <InputNumber aria-label={label} min={0} placeholder="原币单位" value={value ? Number(value) : null}
              onChange={v => set(k, v)} />
          : k === 'exchange'
            ? <Input aria-label={label} placeholder="如 NASDAQ" value={value || ''} allowClear
                onChange={e => set(k, e.target.value.toUpperCase().trim())} />
            : <Select aria-label={label} placeholder={facet?.isError ? '选项未载入' : '不限'} showSearch allowClear
                loading={facet?.isLoading} value={value} optionFilterProp="label"
                options={k === 'is_qdii' ? [{label:'是',value:'true'},{label:'否',value:'false'}]
                  : (facet?.data || []).map(v => ({label:v, value:v}))}
                onChange={v => set(k, v)} />}
      </div>;
    })}</div>
    <footer>
      {failed.length > 0 && <Button onClick={() => failed.forEach(f => f.refetch())}>重试未载入的选项</Button>}
      {invalid && <span role="alert">最小规模不能大于最大规模</span>}
      <Button onClick={() => { const next = new URLSearchParams(draft); advanced.forEach(k => next.delete(k)); update(next); }}>清空更多条件</Button>
      <Button type="primary" disabled={invalid} onClick={apply}>应用筛选</Button>
    </footer>
  </section>;
}
