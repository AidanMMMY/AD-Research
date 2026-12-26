import { useState } from 'react';
import './chart-window.css';

export interface Dates { from: string; to: string }

export function ChartWindow({ value, onChange }: {
  value?: Dates;
  onChange: (dates?: Dates) => void;
}) {
  const [open, setOpen] = useState(false);
  const [from, setFrom] = useState(value?.from ?? '');
  const [to, setTo] = useState(value?.to ?? '');
  return (
    <div className="chart-window">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)}>
        {value ? value.from + ' 至 ' + value.to : '自定日期'} {open ? '−' : '+'}
      </button>
      {open && <form onSubmit={event => {
        event.preventDefault();
        if (!from || !to || from > to) return;
        onChange({ from, to });
        setOpen(false);
      }}>
        <input aria-label="起始交易日期" type="date" required value={from} max={to || undefined} onChange={e => setFrom(e.target.value)}/>
        <span>至</span>
        <input aria-label="结束交易日期" type="date" required value={to} min={from || undefined} onChange={e => setTo(e.target.value)}/>
        <button type="submit">应用</button>
        {from && to && from > to && <span role="alert">结束日期不能早于起始日</span>}
      </form>}
      {value && <button type="button" onClick={() => onChange()}>清除日期</button>}
    </div>
  );
}

export function zoomWindow(from: number, to: number, count: number, factor: number) {
  const span = Math.min(count, Math.max(3, (to - from) * factor));
  const left = Math.max(-0.5, Math.min(count - span - 0.5, (from + to - span) / 2));
  return { from: left, to: left + span };
}
