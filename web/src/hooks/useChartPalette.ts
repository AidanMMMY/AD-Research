import { useEffect, useState } from 'react';
import { resolveChartColor, subscribeChartThemeCache } from '@/utils/chartColors';

function readPalette() {
  const label = resolveChartColor('--text-secondary');
  const textStyle = {color: resolveChartColor('--text-primary')};
  const stroke = resolveChartColor('--border-default');
  return {
    label, textStyle,
    series: ['--accent', '--chart-series-3', '--chart-series-4', '--chart-series-7'].map(t => resolveChartColor(t)),
    splitLine: {lineStyle: {color: stroke}},
    tooltip: {backgroundColor: resolveChartColor('--bg-elevated'), borderColor: stroke, textStyle},
  };
}

export function useChartPalette() {
  const [palette, setPalette] = useState(readPalette);
  useEffect(() => subscribeChartThemeCache(() => setPalette(readPalette())), []);
  return palette;
}
