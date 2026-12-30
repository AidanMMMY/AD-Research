import { NULL_PLACEHOLDER } from '@/utils/format';

const lots = new Intl.NumberFormat('en-US', { maximumFractionDigits: 4 });
const amounts = new Intl.NumberFormat('en-US', { maximumFractionDigits: 3 });

export function etfUnits(value: number | null, field: 'shares_change' | 'turnover') {
  if (value == null || !Number.isFinite(value)) return NULL_PLACEHOLDER;
  return field === 'shares_change' ? lots.format(value / 10_000) : amounts.format(value);
}
