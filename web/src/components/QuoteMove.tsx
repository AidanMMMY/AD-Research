/** Changes are percentage points for yields and percent for prices. */
export default function QuoteMove({ value, rate = false, precise = false }: { value?: number | null; rate?: boolean; precise?: boolean }) {
  if (value == null || !Number.isFinite(value)) return <span className="quote-move">—</span>;
  const change = rate ? value * 100 : value;
  const digits = rate ? 1 : 2;
  const tiny = precise && change !== 0 && Number(change.toFixed(digits)) === 0;
  return <span className="quote-move" data-trend={change > 0 ? 'up' : change < 0 ? 'down' : 'flat'}>
    {change > 0 ? '+' : ''}{change.toFixed(tiny ? digits + 2 : digits)}{rate ? 'bp' : '%'}
  </span>;
}
