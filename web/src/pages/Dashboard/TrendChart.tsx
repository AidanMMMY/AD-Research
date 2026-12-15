import { formatNumber as quoteNumber } from '@/utils/format';
import { useId, useState } from 'react';
import type { MacroIndicatorDetail } from '@/types/macro';

type Point = MacroIndicatorDetail['points'][number];

export function historyPoints(data?: MacroIndicatorDetail): Point[] {
  if (!data) return [];
  const points = data.ohlc?.length
    ? data.ohlc.map(({ date, close }) => ({ period: date, value: close }))
    : data.points ?? [];
  return points.filter(p => p.period && Number.isFinite(p.value))
    .sort((a, b) => a.period.localeCompare(b.period));
}

// Each point occupies one trading session, including across weekends.
export default function TrendChart({ points, name, unit }: {
  points: Point[];
  name: string;
  unit: string;
}) {
  const fill = useId();
  const [cursor, setCursor] = useState<number>();
  const values = points.map(p => p.value);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || Math.abs(min) * 0.01 || 1;
  const step = 10 ** Math.floor(Math.log10(span / 4)) / 5;
  const interval = Math.ceil(span / 4 / step) * step;
  const center = Math.round((min + max) / 2 / (step / 2)) * (step / 2);
  const top = center + interval * 2.3;
  const height = interval * 4.6;
  const digits = Math.max(0, Math.min(5, -Math.floor(Math.log10(step / 2))));
  const last = points.length - 1;
  const idx = Math.min(cursor ?? last, last);
  const selected = points[idx];
  const x = (i: number) => 100 * i / last;
  const y = (v: number) => 100 * (top - v) / height;
  const line = values.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(3)},${y(v).toFixed(3)}`).join(' ');
  const ticks = Math.min(last, 4);
  const label = `${selected.period}  ${quoteNumber(selected.value, unit === 'fx' ? 4 : 2)}${unit === '%' ? '%' : ''}`;

  return (
    <div className="desk-chart">
      <div className="desk-plot">
        {[2, 1, 0, -1, -2].map(i => {
          const value = center + i * interval;
          return <div key={i} className="desk-guide" style={{ top: `${y(value)}%` }}>
            <span>{quoteNumber(value, digits)}</span>
          </div>;
        })}
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <defs>
            <linearGradient id={fill} x1="0" x2="0" y1="0" y2="1">
              <stop stopColor="currentColor" stopOpacity=".32" />
              <stop offset="1" stopColor="currentColor" stopOpacity=".01" />
            </linearGradient>
            <pattern id={`${fill}-lines`} width="1" height="100" patternUnits="userSpaceOnUse">
              <path d="M0 0V100" stroke="currentColor" strokeWidth=".22" />
            </pattern>
          </defs>
          <path d={`${line} L100,100 H0 Z`} fill={`url(#${fill})`} />
          <path d={`${line} L100,100 H0 Z`} fill={`url(#${fill}-lines)`} opacity=".42" />
          <path d={line} stroke="currentColor" strokeWidth="2.3" fill="none"
            vectorEffect="non-scaling-stroke" strokeLinejoin="round" strokeLinecap="round" />
        </svg>
        {Array.from({ length: ticks + 1 }, (_, i) => {
          const n = Math.round(last * i / ticks);
          return <span key={n} className="desk-day" style={{
            left: `${x(n)}%`, transform: `translateX(-${i === ticks ? 100 : i === 0 ? 0 : 50}%)`,
          }}>{points[n].period.slice(5).replace('-', '/')}</span>;
        })}
        {cursor != null && <div className="desk-hair" style={{ left: `${x(idx)}%` }}>
          <span style={{ transform: `translateX(-${x(idx)}%)` }}>{label}</span>
        </div>}
        <span className="desk-point" style={{ left: `${x(idx)}%`, top: `${y(selected.value)}%` }} />
        <input type="range" min={0} max={last} value={idx}
          aria-label={`${name}历史走势，使用方向键逐日查看`} aria-valuetext={label}
          onFocus={() => setCursor(idx)} onBlur={() => setCursor(undefined)}
          onChange={e => setCursor(e.currentTarget.valueAsNumber)}
          onPointerMove={e => {
            const rect = e.currentTarget.getBoundingClientRect();
            setCursor(Math.max(0, Math.min(last, Math.round((e.clientX - rect.left) / rect.width * last))));
          }}
          onPointerLeave={e => { if (e.pointerType === 'mouse') setCursor(undefined); }} />
      </div>
    </div>
  );
}
