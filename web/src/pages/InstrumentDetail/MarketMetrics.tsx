import HelpPopover from '@/components/HelpPopover';
import { useSettingsStore } from '@/stores/settings';
import type { IndicatorData } from '@/types/instrument';
import { getReturnColor } from '@/utils/color';

const groups = [
  ['区间收益', [
    ['return_1w', '近 1 周'], ['return_1m', '近 1 月'], ['return_3m', '近 3 月'],
    ['return_6m', '近 6 月'], ['return_1y', '近 1 年'],
  ]],
  ['风险与回报', [
    ['volatility_20d', '20 日波动率'], ['max_drawdown_1y', '1 年最大回撤'], ['sharpe_1y', '1 年夏普'],
  ]],
  ['技术指标', [
    ['rsi14', 'RSI 14'], ['ma5', 'MA 5'], ['ma20', 'MA 20'], ['ma60', 'MA 60'],
  ]],
] as const;

export function metricText(key: string, value: number | null | undefined, precision: number) {
  if (value == null || !Number.isFinite(value)) return '—';
  if (key.startsWith('return_') || key === 'volatility_20d' || key === 'max_drawdown_1y') {
    return (key.startsWith('return_') && value > 0 ? '+' : '') + (value * 100).toFixed(2) + '%';
  }
  return value.toFixed(/^ma\d/.test(key) ? precision : 2);
}

export default function MarketMetrics({data, quoteDate, precision}:{
  data: IndicatorData; quoteDate?: string; precision: number;
}) {
  const mode = useSettingsStore(s => s.mode);
  const mismatch = quoteDate && data.trade_date !== quoteDate;
  return <div className="detail-metrics">
    <div className="metric-asof" data-mismatch={!!mismatch}>
      指标日 {data.trade_date || '未知'}{mismatch ? ' · 与行情日期不同' : ' · 日线口径'}
    </div>
    {groups.map(([title, fields]) => <section key={title}>
      <h3>{title}</h3>
      <dl>{fields.map(([key, label]) => {
        const value = data[key];
        const directional = key.startsWith('return_') || key === 'max_drawdown_1y';
        return <div key={key}>
          <dt><HelpPopover termKey={key} mode={mode}>{label}</HelpPopover></dt>
          <dd style={{color: directional && value ? getReturnColor(value) : undefined}}>
            {metricText(key, value, precision)}
          </dd>
        </div>;
      })}</dl>
    </section>)}
  </div>;
}
