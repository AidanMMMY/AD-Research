import type { InstrumentInfo } from '@/types/instrument';

const eastern = new Intl.DateTimeFormat('sv-SE', {
  timeZone:'America/New_York', year:'numeric', month:'2-digit', day:'2-digit',
  hour:'2-digit', minute:'2-digit', hourCycle:'h23',
});

export function easternTime(instant:string) {
  const value = new Date(instant);
  return Number.isFinite(value.getTime()) ? eastern.format(value) : '时间待核';
}

export function sizeBasis(item:InstrumentInfo) {
  const observation = item.us_profile;
  if (observation?.kind === 'ADS') return 'ADS 待核';
  if (observation) return 'USD ' + easternTime(observation.observed_at).slice(5,10);
  if (item.market_cap != null) return '市值 ' + (item.currency || '');
  if (item.fund_size != null) return item.market === 'US' ? '日期待核' : '规模 ' + (item.currency || '');
  return '';
}

export function profileEvidence(item:InstrumentInfo) {
  const profile = item.us_profile;
  if (!profile) return '';
  const price = '报价 ' + profile.price_usd + ' USD · ' + easternTime(profile.quote_at);
  const source = 'Yahoo Finance / ' + profile.source + ' · 采集 ' + easternTime(profile.observed_at);
  const basis = profile.kind === 'ADS' ? '美国存托股，换算口径待核，未计算发行人市值。'
    : '发行在外股数 ' + (profile.shares_outstanding?.toLocaleString('zh-CN') ?? '未知')
      + ' 股，股数生效日未提供。市值为来源快照，可能含盘中变动。';
  return source + ' · ' + price + '（均为美东时间）。' + basis;
}

export function exportInstrument(item:InstrumentInfo) {
  const data = item.us_profile;
  return { ...item, us_security:data?.kind, us_profile_source:data?.source,
    us_observed_at:data?.observed_at, us_quote_at:data?.quote_at,
    us_quote_price_usd:data?.price_usd, shares_outstanding:data?.shares_outstanding };
}
