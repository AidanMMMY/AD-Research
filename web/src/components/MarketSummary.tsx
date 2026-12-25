import type { ReactNode } from 'react';
import './market-summary.css';

type Item = { label: string; value: ReactNode; hint?: ReactNode };
export default function MarketSummary({ items, note }: { items: Item[]; note?: ReactNode }) {
  return <section className="market-summary" aria-label="当前样本与口径">
    <dl>{items.map(({label, value, hint}) => <div key={label}>
      <dt>{label}</dt><dd>{value ?? '—'}</dd>{hint && <dd className="market-detail">{hint}</dd>}
    </div>)}</dl>
    {note && <div className="market-note">{note}</div>}
  </section>;
}
