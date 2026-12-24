/** Changes are percentage points for yields and percent for prices. */
export default function QuoteMove({ value, rate = false }: { value?: number | null; rate?: boolean }) {
  if (value == null || !Number.isFinite(value)) return <span className="quote-move">—</span>;
  const change = rate ? value * 100 : value;
  return <span className="quote-move" data-trend={change > 0 ? 'up' : change < 0 ? 'down' : 'flat'}>
    {change > 0 ? '+' : ''}{change.toFixed(rate ? 1 : 2)}{rate ? 'bp' : '%'}
  </span>;
}
