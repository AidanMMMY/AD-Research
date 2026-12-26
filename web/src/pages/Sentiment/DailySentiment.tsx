import { Tooltip } from 'antd';
import type { SentimentAggregateItem } from '@/types/news';

/** Gaps break the series. A lone observation is a point, never a flat trend. */
export default function DailySentiment({ points }: { points: SentimentAggregateItem['daily_scores'] }) {
  if (!points?.length) return <span className="ad-text-tertiary">无分日记录</span>;
  const step = 112 / Math.max(points.length - 1, 1);
  const samples = points.flatMap(([day, average, count], index) =>
    average == null || count <= 0 ? [] : [{
      index, x: 4 + step * index, y: 18 - 14 * average, average,
      label: day.slice(5) + ' · ' + average.toFixed(2) + '（' + count + ' 条）',
    }]);
  if (!samples.length) return <span className="ad-text-tertiary">无样本</span>;
  return (
    <Tooltip trigger={['click', 'hover', 'focus']} title={<div style={{maxHeight: 240, overflowY: 'auto'}}>
      {samples.map(s => <div key={s.index}>{s.label}</div>)}
    </div>}>
      <svg role="img" tabIndex={0} aria-label={'每日均分，北京时间，' + samples.map(s => s.label).join('，')}
        width={120} height={36} viewBox="0 0 120 36">
        <line x1="1" y1="18" x2="119" y2="18" stroke="var(--text-tertiary)" strokeDasharray="2 3" />
        {samples.map((s, i) => {
          const prior = samples[i - 1];
          const color = s.average > 0 ? 'var(--color-rise)' : s.average < 0 ? 'var(--color-fall)' : 'currentColor';
          return <g key={s.index}>
            {prior && prior.index + 1 === s.index && <line x1={prior.x} y1={prior.y} x2={s.x} y2={s.y}
              stroke="var(--text-secondary)" strokeWidth="1.4" />}
            <circle cx={s.x} cy={s.y} r={points.length > 20 ? 1.7 : 2.5} fill={color} />
          </g>;
        })}
      </svg>
    </Tooltip>
  );
}
