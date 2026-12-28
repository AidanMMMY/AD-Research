import { expect, it } from 'vitest';
import { exportInstrument, profileEvidence, sizeBasis } from '@/pages/InstrumentList/usProfile';
import type { InstrumentInfo } from '@/types/instrument';

const stock: InstrumentInfo = {
  code:'AAPL.US', name:'Apple', market:'US', instrument_type:'STOCK', market_cap:150,
  quote_date:'2026-12-24', us_profile:{source:'yfinance', kind:'COMMON', issuer:'Apple Inc.',
    observed_at:'2026-12-29T00:10:00Z', quote_at:'2026-12-28T20:45:00Z', price_usd:5,
    market_cap_usd:150, shares_outstanding:30},
};

it('separates US snapshot, regular quote and historical bar dates', () => {
  expect(sizeBasis(stock)).toBe('USD 12-28');
  expect(profileEvidence(stock)).toContain('2026-12-28 19:10');
  expect(profileEvidence(stock)).toContain('2026-12-28 15:45');
  expect(profileEvidence(stock)).toContain('股数生效日未提供');
  expect(exportInstrument(stock)).toMatchObject({shares_outstanding:30,quote_date:'2026-12-24',
    us_observed_at:'2026-12-29T00:10:00Z',us_quote_at:'2026-12-28T20:45:00Z'});
});

it('marks ADS and undated US fund records explicitly', () => {
  const ads: InstrumentInfo = {...stock, market_cap:undefined,
    us_profile:{...stock.us_profile!,kind:'ADS',shares_outstanding:null,market_cap_usd:null}};
  expect(sizeBasis(ads)).toBe('ADS 待核');
  expect(profileEvidence(ads)).toContain('未计算发行人市值');
  expect(sizeBasis({...ads, us_profile:null, instrument_type:'ETF',fund_size:1234})).toBe('日期待核');
});
